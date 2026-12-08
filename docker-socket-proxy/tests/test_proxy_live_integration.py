"""
Live adversarial integration test for the #265 docker-socket-proxy.

Unlike test_policy.py (pure unit tests, no I/O), this starts the REAL
proxy as a subprocess in front of the REAL local Docker daemon and
drives it with the REAL `docker` CLI -- the same rigor as #240's own
Docker-hardening adversarial proof. Every case here was manually run
and observed once during development (see the #265 PR description for
the transcript); this is that same battery, automated and re-runnable.

Skips entirely (not failed) if docker isn't available in this
environment -- this is an opt-in live test, matching the pattern
established elsewhere in this codebase for tests that need a real
Docker daemon (e.g. pdf_report_builder's opt-in live E2E).

Developer:
    Manish Kumar <manish@omnibioai.org>
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

PROXY_DIR = Path(__file__).resolve().parent.parent
DOCKER_BIN = shutil.which("docker")
REAL_SOCK = "/var/run/docker.sock"
LIVE_PROJECT = "proxy-live-project"

pytestmark = pytest.mark.skipif(
    DOCKER_BIN is None or not os.path.exists(REAL_SOCK),
    reason="requires a real docker CLI and a real /var/run/docker.sock -- opt-in live test",
)


def _start_proxy(env, listen_sock):
    """Starts proxy.py with the given environment and waits until it accepts connections."""
    proc = subprocess.Popen(
        [sys.executable, "proxy.py"],
        cwd=str(PROXY_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )

    # Wait for the listen socket to actually exist and accept connections.
    deadline = time.time() + 10
    while time.time() < deadline:
        if listen_sock.exists():
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(str(listen_sock))
                s.close()
                break
            except OSError:
                pass
        time.sleep(0.1)
    else:
        proc.kill()
        raise RuntimeError("proxy did not start listening in time")
    return proc


@pytest.fixture(scope="module")
def proxy_env(tmp_path_factory):
    """Starts the real proxy.py subprocess against the real docker.sock,
    listening on a fresh throwaway unix socket + a fresh throwaway
    allowed-bind-prefix directory. Yields (docker_host_env, workdir)."""
    base = tmp_path_factory.mktemp("docker_proxy_live")
    listen_sock = base / "proxy.sock"
    workdir = base / "workdir"
    workdir.mkdir()

    env = dict(os.environ)
    env["PROXY_LISTEN_SOCKET"] = str(listen_sock)
    env["DOCKER_SOCK_PATH"] = REAL_SOCK
    env["PROXY_ALLOWED_BIND_PREFIXES"] = str(workdir)
    # Read-only prefix next to workdir (TestReadOnlyBindPrefixLive).
    rodata = base / "rodata"
    rodata.mkdir()
    (rodata / "input.txt").write_text("shared-input\n")
    env["PROXY_READONLY_BIND_PREFIXES"] = str(rodata)
    env["PROXY_READONLY_COMPOSE_PROJECT"] = LIVE_PROJECT

    proc = _start_proxy(env, listen_sock)

    docker_host_env = dict(os.environ)
    docker_host_env["DOCKER_HOST"] = f"unix://{listen_sock}"

    try:
        yield docker_host_env, workdir
    finally:
        proc.kill()
        proc.wait(timeout=5)


# Every container this suite creates carries this label, so cleanup can remove exactly
# what the suite made (and nothing else on a shared daemon).
SUITE_LABEL = "org.omnibioai.suite=proxy-live"


def _labelled(args):
    args = list(args)
    if args and args[0] in ("run", "create"):
        args[1:1] = ["--label", SUITE_LABEL]
    return args


def _docker(env, *args, timeout=30):
    """Runs the docker CLI with the given environment (whose DOCKER_HOST points at the
    proxy socket) and captures its output."""
    return subprocess.run(
        [DOCKER_BIN, *_labelled(args)],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _unique_container_name() -> str:
    return f"proxy-live-test-{uuid.uuid4().hex[:12]}"


class TestLegitimateTrafficWorksEndToEnd:
    """Proves the proxy doesn't just evaluate policy correctly in
    isolation (test_policy.py already does that) -- it must also relay
    real Docker API traffic, including streamed/chunked responses,
    without breaking it."""

    def test_docker_ps(self, proxy_env):
        """docker ps through the proxy exits 0."""
        env, _ = proxy_env
        result = _docker(env, "ps")
        assert result.returncode == 0, result.stderr

    def test_run_with_allowed_bind_mount_full_round_trip(self, proxy_env):
        """A docker run bind-mounting the allowed workdir succeeds, and the file the
        container wrote is visible in the host workdir."""
        env, workdir = proxy_env
        name = _unique_container_name()
        result = _docker(
            env, "run", "--rm", "--name", name,
            "-v", f"{workdir}:/work",
            "alpine:latest", "sh", "-c",
            "echo hello-from-proxy > /work/out.txt && cat /work/out.txt",
        )
        assert result.returncode == 0, result.stderr
        assert "hello-from-proxy" in result.stdout
        assert (workdir / "out.txt").read_text().strip() == "hello-from-proxy"

    def test_pull_already_present_image(self, proxy_env):
        """Exercises POST /images/create's chunked progress-stream
        response -- a more complex framing case than a plain JSON body."""
        env, _ = proxy_env
        result = _docker(env, "pull", "alpine:latest", timeout=60)
        assert result.returncode == 0, result.stderr

    def test_logs_on_a_running_container(self, proxy_env):
        """docker logs on a running proxied container returns its output; the container
        is force-removed afterwards."""
        env, workdir = proxy_env
        name = _unique_container_name()
        try:
            run = _docker(
                env, "run", "-d", "--name", name,
                "-v", f"{workdir}:/work",
                "alpine:latest", "sh", "-c", "echo log-line-1; sleep 10",
            )
            assert run.returncode == 0, run.stderr
            time.sleep(1)
            logs = _docker(env, "logs", name)
            assert logs.returncode == 0, logs.stderr
            assert "log-line-1" in logs.stdout
        finally:
            _docker(env, "rm", "-f", name)


class TestAdversarialRequestsAreBlocked:
    """Each case is a real escape technique from #265's own threat
    model. Every one of these must be rejected by the proxy itself
    (403-style denial) -- never merely fail for some other reason."""

    def test_privileged_blocked(self, proxy_env):
        """docker run --privileged is rejected by the proxy with a denial message that
        names privileged."""
        env, workdir = proxy_env
        result = _docker(
            env, "run", "--rm", "--privileged",
            "-v", f"{workdir}:/work", "alpine:latest", "echo", "pwned",
        )
        assert result.returncode != 0
        assert "denied" in result.stderr.lower()
        assert "privileged" in result.stderr.lower()

    def test_root_bind_mount_blocked(self, proxy_env):
        """docker run -v /:/hostroot is rejected by the proxy with a denial message."""
        env, _ = proxy_env
        result = _docker(env, "run", "--rm", "-v", "/:/hostroot", "alpine:latest", "true")
        assert result.returncode != 0
        assert "denied" in result.stderr.lower()

    def test_bind_mount_outside_allowed_prefix_blocked(self, proxy_env):
        """A bind mount of /tmp, outside the allowed workdir prefix, is rejected by the
        proxy with a denial message."""
        env, _ = proxy_env
        result = _docker(env, "run", "--rm", "-v", "/tmp:/hosttmp", "alpine:latest", "true")
        assert result.returncode != 0
        assert "denied" in result.stderr.lower()

    def test_docker_sock_remount_blocked(self, proxy_env):
        """Prevents the exact bypass this proxy exists to close: asking
        the daemon to hand a spawned sibling container the RAW host
        socket, sidestepping the proxy entirely for that container."""
        env, _ = proxy_env
        result = _docker(
            env, "run", "--rm",
            "-v", "/var/run/docker.sock:/var/run/docker.sock",
            "alpine:latest", "true",
        )
        assert result.returncode != 0
        assert "denied" in result.stderr.lower()

    def test_cap_add_blocked(self, proxy_env):
        """docker run --cap-add SYS_ADMIN is rejected by the proxy with a denial message
        that names capadd."""
        env, workdir = proxy_env
        result = _docker(
            env, "run", "--rm", "--cap-add", "SYS_ADMIN",
            "-v", f"{workdir}:/work", "alpine:latest", "echo", "pwned",
        )
        assert result.returncode != 0
        assert "denied" in result.stderr.lower()
        assert "capadd" in result.stderr.lower()

    def test_network_host_blocked(self, proxy_env):
        """docker run --network host is rejected by the proxy with a denial message that
        names networkmode."""
        env, workdir = proxy_env
        result = _docker(
            env, "run", "--rm", "--network", "host",
            "-v", f"{workdir}:/work", "alpine:latest", "echo", "pwned",
        )
        assert result.returncode != 0
        assert "denied" in result.stderr.lower()
        assert "networkmode" in result.stderr.lower()

    def test_exec_into_running_container_blocked(self, proxy_env):
        """docker exec into a running proxied container is rejected with a denial
        message citing the allowlist; the container is force-removed afterwards."""
        env, workdir = proxy_env
        name = _unique_container_name()
        try:
            run = _docker(
                env, "run", "-d", "--name", name,
                "-v", f"{workdir}:/work", "alpine:latest", "sleep", "30",
            )
            assert run.returncode == 0, run.stderr
            result = _docker(env, "exec", name, "whoami")
            assert result.returncode != 0
            assert "denied" in result.stderr.lower()
            assert "allowlist" in result.stderr.lower()
        finally:
            _docker(env, "rm", "-f", name)


class TestCreateHardeningLive:
    """VolumesFrom, NetworkMode=container:/named networks, create-time network
    attachment, Sysctls, CgroupnsMode=host and a symlinked socket bind, sent
    by the real docker CLI through the real proxy. Nothing is ever started:
    each request is denied at /containers/create."""

    def _assert_denied(self, result, fragment):
        assert result.returncode != 0
        assert "denied" in result.stderr.lower(), result.stderr
        assert fragment.lower() in result.stderr.lower(), result.stderr

    def test_volumes_from_blocked(self, proxy_env):
        env, workdir = proxy_env
        result = _docker(env, "run", "--rm", "--volumes-from", "some-other-container",
                         "-v", f"{workdir}:/work", "alpine:latest", "true")
        self._assert_denied(result, "volumesfrom")

    def test_network_container_mode_blocked(self, proxy_env):
        env, workdir = proxy_env
        result = _docker(env, "run", "--rm", "--network", "container:some-other-container",
                         "-v", f"{workdir}:/work", "alpine:latest", "true")
        self._assert_denied(result, "container")

    def test_named_network_blocked(self, proxy_env):
        env, workdir = proxy_env
        result = _docker(env, "run", "--rm", "--network", "some-named-network",
                         "-v", f"{workdir}:/work", "alpine:latest", "true")
        self._assert_denied(result, "network")

    def test_sysctl_blocked(self, proxy_env):
        env, workdir = proxy_env
        result = _docker(env, "run", "--rm", "--sysctl", "net.ipv4.ip_unprivileged_port_start=0",
                         "-v", f"{workdir}:/work", "alpine:latest", "true")
        self._assert_denied(result, "sysctls")

    def test_host_cgroupns_blocked(self, proxy_env):
        env, workdir = proxy_env
        result = _docker(env, "run", "--rm", "--cgroupns", "host",
                         "-v", f"{workdir}:/work", "alpine:latest", "true")
        self._assert_denied(result, "cgroupnsmode")

    def test_symlink_to_docker_socket_inside_allowed_dir_blocked(self, proxy_env):
        env, workdir = proxy_env
        link = Path(workdir) / f"evil-{uuid.uuid4().hex[:8]}"
        link.symlink_to(REAL_SOCK)
        try:
            result = _docker(env, "run", "--rm", "-v", f"{link}:/var/run/docker.sock",
                             "alpine:latest", "true")
            self._assert_denied(result, "socket")
        finally:
            link.unlink()

    def test_network_none_still_allowed(self, proxy_env):
        env, workdir = proxy_env
        result = _docker(env, "run", "--rm", "--network", "none",
                         "-v", f"{workdir}:/work", "alpine:latest", "true")
        assert result.returncode == 0, result.stderr


class TestConnectionReuseDoesNotCauseIntermittentFailures:
    """Regression test for the bug found while verifying #58's real
    published image (see _force_connection_close() in proxy.py, and
    test_proxy_connection_handling.py for the pure unit coverage of
    that fix). handle_client() is strictly one request per connection
    -- but the real daemon's own responses (e.g. /_ping) are plain
    HTTP/1.1 and default to persistent when they don't say otherwise,
    which is exactly what they usually don't say. Relaying that
    verbatim let an HTTP/1.1 client's connection pool (Go's net/http,
    used by the `docker` CLI and Docker SDKs) believe a connection was
    reusable and race its next request against this proxy already
    having torn it down.

    A single request/response pair -- what every other test in this
    file exercises -- never surfaces this; it only shows up across a
    *sequence* of calls sharing one client's connection pool, since
    that's what triggers the client's own reuse logic. Each `docker`
    CLI invocation already makes several such calls on one shared Go
    http.Client (2x /_ping, create, attach, wait, start for an allowed
    run); repeating real invocations enough times reliably reproduced
    the pre-fix race -- ~4 of 5 failed with "connection reset by
    peer" / "broken pipe" / "http: server closed idle connection"
    against the real published (pre-fix) image."""

    def test_many_sequential_legitimate_runs_all_succeed(self, proxy_env):
        """Fifteen back-to-back allowed docker runs all succeed with no reset,
        broken-pipe or closed-idle-connection errors, and each writes its output file."""
        env, workdir = proxy_env
        for i in range(15):
            result = _docker(
                env, "run", "--rm",
                "-v", f"{workdir}:/work", "alpine:latest",
                "sh", "-c", f"echo seq-{i} > /work/seq-{i}.txt",
            )
            assert result.returncode == 0, f"iteration {i}: {result.stderr}"
            assert "reset" not in result.stderr.lower()
            assert "broken pipe" not in result.stderr.lower()
            assert "closed idle connection" not in result.stderr.lower()
            assert (workdir / f"seq-{i}.txt").read_text().strip() == f"seq-{i}"

    def test_many_sequential_denied_runs_still_get_a_clean_response(self, proxy_env):
        """The pre-fix race hit denied requests exactly as often as
        allowed ones -- the bug was in response framing shared by both
        paths, not in policy logic. Confirms the deny path is equally
        reliable now."""
        env, _ = proxy_env
        for i in range(15):
            result = _docker(env, "run", "--rm", "--privileged", "alpine:latest", "echo", "pwned")
            assert result.returncode != 0
            assert "denied" in result.stderr.lower(), f"iteration {i}: {result.stderr}"
            assert "privileged" in result.stderr.lower(), f"iteration {i}: {result.stderr}"
            assert "reset" not in result.stderr.lower()
            assert "broken pipe" not in result.stderr.lower()

    def test_interleaved_allowed_and_denied_calls_all_clean(self, proxy_env):
        """Alternating allow/deny within one long sequence -- closest
        to real mixed traffic through one long-lived proxy."""
        env, workdir = proxy_env
        for i in range(10):
            legit = _docker(env, "run", "--rm", "-v", f"{workdir}:/work", "alpine:latest", "true")
            assert legit.returncode == 0, f"iteration {i} (allow): {legit.stderr}"
            denied = _docker(env, "run", "--rm", "--network", "host", "alpine:latest", "true")
            assert denied.returncode != 0
            assert "denied" in denied.stderr.lower(), f"iteration {i} (deny): {denied.stderr}"


class TestReadOnlyBindPrefixLive:
    """Through the real proxy and daemon: a plain `-v dir:/x` request under a
    read-only prefix (what Nextflow sends for task inputs) is allowed,
    forwarded with a rewritten body, and really mounted read-only."""

    def test_plain_bind_is_mounted_read_only(self, proxy_env):
        env, workdir = proxy_env
        rodata = workdir.parent / "rodata"
        result = _docker(
            env, "run", "--rm", "--name", _unique_container_name(),
            "-v", f"{rodata}:/data", "-v", f"{workdir}:/work",
            "alpine:latest", "sh", "-c",
            "cat /data/input.txt && cp /data/input.txt /work/copied.txt "
            "&& if touch /data/written 2>/dev/null; then echo WRITE-SUCCEEDED; else echo write-denied; fi",
        )
        assert result.returncode == 0, result.stderr
        assert "shared-input" in result.stdout
        assert "write-denied" in result.stdout
        assert "WRITE-SUCCEEDED" not in result.stdout
        assert not (rodata / "written").exists()
        assert (workdir / "copied.txt").read_text() == "shared-input\n"


class TestContainerNotCreatedByTheProxyIsNotReachable:
    """Through the real proxy and daemon, with the same docker CLI the services use: a container
    created directly on the daemon (no owner label) cannot be inspected, stopped, killed or
    removed through the proxy -- the CLI sees it as missing -- and it is still there afterwards.
    A container the proxy created carries its label and can be managed."""

    def _direct(self, *args):
        return subprocess.run([DOCKER_BIN, "-H", f"unix://{REAL_SOCK}", *_labelled(args)],
                              capture_output=True, text=True, timeout=60)

    def test_foreign_container_is_not_found_and_untouched(self, proxy_env):
        env, _ = proxy_env
        assert self._direct("pull", "-q", "alpine:latest").returncode == 0
        name = f"proxy-live-foreign-{uuid.uuid4().hex[:12]}"
        created = self._direct("run", "-d", "--name", name, "alpine:latest", "sleep", "120")
        assert created.returncode == 0, created.stderr
        try:
            # Untyped `inspect` (as TES calls it) fails and shows nothing: the container lookup is
            # answered "not found", and the CLI's fall-back lookups of other object types are not
            # allowed through this proxy either.
            inspect = _docker(env, "inspect", "-f", "{{.State.Status}}", name)
            assert inspect.returncode != 0 and inspect.stdout.strip() == "", (inspect.stdout, inspect.stderr)
            typed = _docker(env, "container", "inspect", "-f", "{{.State.Status}}", name)
            assert typed.returncode != 0 and "no such container" in typed.stderr.lower(), typed.stderr
            for args in (("stop", "-t", "10", name), ("kill", name)):
                result = _docker(env, *args)
                assert result.returncode != 0 and "no such container" in result.stderr.lower(), (args, result.stderr)
            # `rm -f` treats "no such container" as already gone (exit 0) -- but nothing is removed.
            _docker(env, "rm", "-f", name)
            ps = _docker(env, "ps", "-a", "--filter", f"name={name}", "-q")
            assert ps.returncode == 0 and ps.stdout.strip() == ""          # not listed through the proxy
            state = self._direct("inspect", "-f", "{{.State.Running}}", name)
            assert state.returncode == 0 and state.stdout.strip() == "true"  # still running, untouched
        finally:
            self._direct("rm", "-f", name)

    def test_own_container_is_labelled_and_manageable(self, proxy_env):
        env, _ = proxy_env
        name = _unique_container_name()
        run = _docker(env, "run", "-d", "--name", name, "alpine:latest", "sleep", "120")
        assert run.returncode == 0, run.stderr
        try:
            label = _docker(env, "inspect", "-f", '{{index .Config.Labels "org.omnibioai.owner"}}', name)
            assert label.returncode == 0 and label.stdout.strip() == "omnibioai-studio-docker-socket-proxy"
            env_seen = _docker(env, "inspect", "-f", "{{json .Config.Env}}", name)
            assert env_seen.returncode == 0 and env_seen.stdout.strip() == "[]"
            assert _docker(env, "stop", "-t", "10", name).returncode == 0
            assert _docker(env, "rm", "-f", name).returncode == 0
            assert self._direct("inspect", name).returncode != 0
        finally:
            self._direct("rm", "-f", name)


class TestComposeProjectReadOnlyViewLive:
    """Through the real proxy and daemon: a container of the configured compose project that the
    proxy did not create is listed and inspectable as a projection only (no Env, Cmd, Mounts), and
    every other call on it is refused; it is untouched afterwards."""

    def _direct(self, *args):
        return subprocess.run([DOCKER_BIN, "-H", f"unix://{REAL_SOCK}", *_labelled(args)],
                              capture_output=True, text=True, timeout=60)

    def test_project_container_is_read_only(self, proxy_env):
        env, _ = proxy_env
        assert self._direct("pull", "-q", "alpine:latest").returncode == 0
        name = f"proxy-live-project-{uuid.uuid4().hex[:12]}"
        created = self._direct("run", "-d", "--name", name, "--label", f"com.docker.compose.project={LIVE_PROJECT}",
                               "--label", "com.docker.compose.service=web", "-e", "TOKEN=live-secret-value",
                               "alpine:latest", "sleep", "120")
        assert created.returncode == 0, created.stderr
        try:
            ps = _docker(env, "ps", "--filter", f"name={name}", "--format", "{{json .}}")
            assert ps.returncode == 0 and name in ps.stdout and "live-secret-value" not in ps.stdout, ps.stderr
            row = json.loads(ps.stdout.strip().splitlines()[0])
            assert row["Command"] in ("", '""') and row.get("Mounts", "") == ""
            image = _docker(env, "inspect", "--format", "{{.Image}}", name)
            assert image.returncode == 0 and image.stdout.strip().startswith("sha256:")
            full = _docker(env, "inspect", name)
            assert full.returncode == 0 and "live-secret-value" not in full.stdout
            doc = json.loads(full.stdout)[0]
            assert "Env" not in (doc.get("Config") or {}) or not doc["Config"].get("Env")
            assert not doc.get("Mounts") and not (doc.get("Config") or {}).get("Cmd")
            for args in (("logs", name), ("stop", "-t", "10", name), ("kill", name)):
                result = _docker(env, *args)
                assert result.returncode != 0 and "no such container" in result.stderr.lower(), (args, result.stderr)
            _docker(env, "rm", "-f", name)
            state = self._direct("inspect", "-f", "{{.State.Running}}", name)
            assert state.returncode == 0 and state.stdout.strip() == "true"
        finally:
            self._direct("rm", "-f", name)


# The PX.3 rollout smoke (v096-proxy-rollout.md), with the socket path and container name as
# parameters: a compose-project container -> 200 projection, an unrelated one -> 404, a create
# body with a non-exact field name -> 403.
PX3_SMOKE = r"""
import json, socket, sys
SOCK, NAME = sys.argv[1], sys.argv[2]
def req(m, t, b=b""):
    s = socket.socket(socket.AF_UNIX); s.connect(SOCK)
    h = f"{m} {t} HTTP/1.1\r\nHost: d\r\nConnection: close\r\n" + (f"Content-Type: application/json\r\nContent-Length: {len(b)}\r\n" if b else "")
    s.sendall(h.encode() + b"\r\n" + b); d = b""
    while (c := s.recv(65536)): d += c
    return int(d.split()[1])
def doc(t):
    s = socket.socket(socket.AF_UNIX); s.connect(SOCK)
    s.sendall(f"GET {t} HTTP/1.1\r\nHost: d\r\nConnection: close\r\n\r\n".encode()); d = b""
    while (c := s.recv(65536)): d += c
    return json.loads(d.partition(b"\r\n\r\n")[2] or b"{}")
p = doc(f"/v1.43/containers/{NAME}/json")
projected = "Env" not in (p.get("Config") or {}) and "Mounts" not in p and "Cmd" not in (p.get("Config") or {})
print(req("GET", f"/v1.43/containers/{NAME}/json") if projected else "LEAK",
      req("GET", "/v1.43/containers/omnibioai-full-mac-dev-v1/json"),
      req("POST", "/v1.43/containers/create", b'{"Image":"x","hostconfig":{"NetworkMode":"none"}}'))
"""


class TestDefaultProjectViewLive:
    """With neither PROXY_OWNER_LABEL_VALUE nor PROXY_READONLY_COMPOSE_PROJECT set (as in the live
    compose before this change), the read-only view of the omnibioai-studio project is on and the
    PX.3 smoke prints "200 404 403"."""

    def _direct(self, *args):
        return subprocess.run([DOCKER_BIN, "-H", f"unix://{REAL_SOCK}", *_labelled(args)],
                              capture_output=True, text=True, timeout=60)

    def test_view_is_on_without_configuration(self, tmp_path):
        env = {k: v for k, v in os.environ.items()
               if k not in ("PROXY_OWNER_LABEL_VALUE", "PROXY_READONLY_COMPOSE_PROJECT")}
        listen_sock = tmp_path / "proxy.sock"
        workdir = tmp_path / "workdir"
        workdir.mkdir()
        env.update(PROXY_LISTEN_SOCKET=str(listen_sock), DOCKER_SOCK_PATH=REAL_SOCK,
                   PROXY_ALLOWED_BIND_PREFIXES=str(workdir))
        assert self._direct("pull", "-q", "alpine:latest").returncode == 0
        name = f"proxy-live-default-{uuid.uuid4().hex[:12]}"
        created = self._direct("run", "-d", "--name", name, "--label", "com.docker.compose.project=omnibioai-studio",
                               "--label", "com.docker.compose.service=web", "-e", "TOKEN=live-secret-value",
                               "alpine:latest", "sleep", "120")
        assert created.returncode == 0, created.stderr
        proc = _start_proxy(env, listen_sock)
        try:
            smoke = subprocess.run([sys.executable, "-I", "-c", PX3_SMOKE, str(listen_sock), name],
                                   capture_output=True, text=True, timeout=60)
            assert smoke.stdout.strip() == "200 404 403", (smoke.stdout, smoke.stderr)
        finally:
            proc.kill()
            proc.wait(timeout=5)
            self._direct("rm", "-f", name)


class TestIdeLifecycleLive:
    """Through the real proxy and daemon: a container of the configured project whose compose
    service is jupyter/rstudio/vscode can be started, stopped and restarted (as the launcher
    does); nothing else on it works, its inspect shows only the GPU request fields of
    HostConfig, and a container with the right name but the wrong service label stays read-only."""

    def _direct(self, *args):
        return subprocess.run([DOCKER_BIN, "-H", f"unix://{REAL_SOCK}", *_labelled(args)],
                              capture_output=True, text=True, timeout=60)

    def _create(self, name, service, *extra):
        created = self._direct("create", "--name", name, "--label", f"com.docker.compose.project={LIVE_PROJECT}",
                               "--label", f"com.docker.compose.service={service}", "-e", "TOKEN=live-secret-value",
                               *extra, "alpine:latest", "sleep", "120")
        assert created.returncode == 0, created.stderr

    def test_ide_start_stop_restart_only(self, proxy_env):
        env, _ = proxy_env
        assert self._direct("pull", "-q", "alpine:latest").returncode == 0
        suffix = uuid.uuid4().hex[:12]
        ide, decoy = f"proxy-live-ide-{suffix}", f"proxy-live-ide-decoy-{suffix}"
        self._create(ide, "jupyter")
        self._create(decoy, "opa")
        try:
            for args in (("start", ide), ("restart", "-t", "1", ide), ("stop", "-t", "1", ide)):
                result = _docker(env, *args, timeout=60)
                assert result.returncode == 0, (args, result.stderr)
            assert self._direct("inspect", "-f", "{{.State.Status}}", ide).stdout.strip() == "exited"
            doc = json.loads(_docker(env, "container", "inspect", ide).stdout)[0]
            assert doc["HostConfig"] == {"DeviceRequests": []} and "live-secret-value" not in json.dumps(doc)
            for args in (("logs", ide), ("kill", ide), ("start", decoy), ("restart", decoy)):
                result = _docker(env, *args)
                assert result.returncode != 0 and "no such container" in result.stderr.lower(), (args, result.stderr)
            # `docker rm -f` exits 0 for a missing container, so check the message and that it is still there
            removed = _docker(env, "rm", "-f", ide)
            assert "no such container" in removed.stderr.lower() and self._direct("inspect", ide).returncode == 0
            exec_result = _docker(env, "exec", ide, "true")
            assert exec_result.returncode != 0
            assert self._direct("inspect", "-f", "{{.State.Status}}", decoy).stdout.strip() == "created"
        finally:
            self._direct("rm", "-f", ide, decoy)

    def test_ide_gpu_request_fields(self, proxy_env):
        env, _ = proxy_env
        assert self._direct("pull", "-q", "alpine:latest").returncode == 0
        name = f"proxy-live-ide-gpu-{uuid.uuid4().hex[:12]}"
        self._create(name, "vscode", "--gpus", "1")
        try:
            doc = json.loads(_docker(env, "container", "inspect", name).stdout)[0]
            [req] = doc["HostConfig"]["DeviceRequests"]
            assert req["Count"] == 1 and ["gpu"] in req["Capabilities"] and set(req) == {
                "Driver", "Count", "Capabilities", "DeviceIDs"}
            assert set(doc["HostConfig"]) == {"DeviceRequests"}
        finally:
            self._direct("rm", "-f", name)
