"""
The launcher's workspace IDE containers through proxy.py, against a fake upstream daemon.

For a container of the configured compose project whose compose service is one of the
configured IDE services (exact label match, never by container name), the proxy forwards
start, stop and restart by the checked Id, and its inspect projection also carries the GPU
request fields the launcher's GPU check reads. Every other call on it stays as for any other
project container (inspect projection only), and every other container is unaffected.

The request bytes below were recorded from the launcher's own dockerRequest()
(omnibioai-launcher server.js, Node 22) and replayed verbatim.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import proxy  # noqa: E402
from policy import COMPOSE_PROJECT_LABEL, COMPOSE_SERVICE_LABEL, OWNER_LABEL  # noqa: E402

PROJECT = "omnibioai-studio"
IDE_SERVICES = frozenset({"jupyter", "rstudio", "vscode"})
SECRET = "ide-secret-value"


def _container(n, name, labels, device_requests=None):
    return {"Id": f"{n}" * 64, "Name": f"/{name}", "Labels": labels, "DeviceRequests": device_requests}


GPU_REQUEST = {"Driver": "", "Count": 1, "DeviceIDs": None, "Capabilities": [["gpu"]], "Options": {SECRET: SECRET}}
PINNED_GPUS = {"Driver": "nvidia", "Count": 0, "DeviceIDs": ["GPU-" + SECRET, "GPU-1"],
               "Capabilities": [["gpu", "utility"]], "Options": {}}

JUPYTER = _container(1, "omnibioai-jupyter", {COMPOSE_PROJECT_LABEL: PROJECT, COMPOSE_SERVICE_LABEL: "jupyter"})
RSTUDIO = _container(2, "omnibioai-rstudio", {COMPOSE_PROJECT_LABEL: PROJECT, COMPOSE_SERVICE_LABEL: "rstudio"},
                     [PINNED_GPUS])
VSCODE = _container(3, "omnibioai-vscode", {COMPOSE_PROJECT_LABEL: PROJECT, COMPOSE_SERVICE_LABEL: "vscode"},
                    [GPU_REQUEST])
# The right names, the wrong labels: none of these is an IDE container.
NAME_ONLY = _container(4, "omnibioai-jupyter-copy", {COMPOSE_PROJECT_LABEL: PROJECT, COMPOSE_SERVICE_LABEL: "opa"})
OTHER_PROJECT_IDE = _container(5, "elsewhere-jupyter-1", {COMPOSE_PROJECT_LABEL: "elsewhere",
                                                         COMPOSE_SERVICE_LABEL: "jupyter"})
NEAR_MISS = _container(6, "near-miss-1", {COMPOSE_PROJECT_LABEL: PROJECT, COMPOSE_SERVICE_LABEL: "Jupyter"})
NO_PROJECT = _container(7, "no-project-1", {COMPOSE_SERVICE_LABEL: "jupyter"})
OPA = _container(8, "omnibioai-studio-opa-1", {COMPOSE_PROJECT_LABEL: PROJECT, COMPOSE_SERVICE_LABEL: "opa"},
                 [GPU_REQUEST])
OWNED = _container(9, "nxf-task-1", {OWNER_LABEL: proxy.OWNER})
ALL = [JUPYTER, RSTUDIO, VSCODE, NAME_ONLY, OTHER_PROJECT_IDE, NEAR_MISS, NO_PROJECT, OPA, OWNED]


def _inspect_doc(c):
    return {"Id": c["Id"], "Name": c["Name"], "Created": "2026-12-07T00:00:00Z", "Image": "sha256:" + "a" * 64,
            "State": {"Status": "exited", "Running": False, "StartedAt": "s", "FinishedAt": "f", "Pid": 0},
            "Config": {"Image": "ghcr.io/omnibioai/omnibioai-jupyter:1.0", "Env": [f"TOKEN={SECRET}"],
                       "Cmd": [SECRET], "Labels": c["Labels"]},
            "HostConfig": {"Binds": [f"/{SECRET}:/home"], "DeviceRequests": c["DeviceRequests"],
                           "NanoCpus": 1, "Memory": 1, "Privileged": False},
            "Mounts": [{"Source": f"/{SECRET}"}], "NetworkSettings": {"Networks": {SECRET: {}}}}


class FakeDaemon:
    def __init__(self):
        self.requests = []

    async def handle(self, reader, writer):
        _, line, headers = await proxy._read_headers(reader)
        await proxy._read_exact(reader, int(headers.get("content-length") or 0))
        method, target = line.split(" ")[:2]
        self.requests.append((method, target))
        path = proxy._strip_version_prefix(target.split("?", 1)[0])
        parts = path.split("/")
        c = next((c for c in ALL if len(parts) > 2 and parts[2] in (c["Id"], c["Name"].lstrip("/"))), None)
        if c is None:
            status, reason, payload = 404, "Not Found", b'{"message":"No such container"}'
        elif path.endswith("/json"):
            status, reason, payload = 200, "OK", json.dumps(_inspect_doc(c)).encode()
        else:
            status, reason, payload = 204, "No Content", b""
        writer.write(f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\n"
                     f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
        await writer.drain()
        writer.close()

    def forwarded(self):
        """Requests other than the proxy's own lookups."""
        return [r for r in self.requests if not r[1].split("?")[0].endswith("/json")]


def _run(daemon, raw_requests, ide_services=IDE_SERVICES):
    tmp = tempfile.mkdtemp(prefix="sp")
    upstream, listen = f"{tmp}/up.sock", f"{tmp}/p.sock"

    async def main():
        up = await asyncio.start_unix_server(daemon.handle, path=upstream)
        old = (proxy.UPSTREAM_SOCKET, proxy.PROJECT, proxy.IDE_SERVICES)
        proxy.UPSTREAM_SOCKET, proxy.PROJECT, proxy.IDE_SERVICES = upstream, PROJECT, ide_services
        srv = await asyncio.start_unix_server(proxy.handle_client, path=listen)
        out = []
        try:
            for raw in raw_requests:
                reader, writer = await asyncio.open_unix_connection(listen)
                writer.write(raw)
                await writer.drain()
                data = await asyncio.wait_for(reader.read(), 10)
                head, _, body = data.partition(b"\r\n\r\n")
                out.append((int(head.split(b" ")[1]), body))
                writer.close()
        finally:
            proxy.UPSTREAM_SOCKET, proxy.PROJECT, proxy.IDE_SERVICES = old
            srv.close()
            up.close()
        return out

    try:
        return asyncio.run(main())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# Recorded from the launcher's dockerRequest() (GET status / inspect, POST start / stop).
def launcher_get(name):
    return (f"GET /containers/{name}/json HTTP/1.1\r\nContent-Type: application/json\r\n"
            "Host: localhost\r\nConnection: keep-alive\r\n\r\n").encode()


def launcher_post(name, action):
    return (f"POST /containers/{name}/{action} HTTP/1.1\r\nContent-Type: application/json\r\n"
            "Host: localhost\r\nConnection: keep-alive\r\nContent-Length: 0\r\n\r\n").encode()


def _req(method, target):
    return f"{method} {target} HTTP/1.1\r\nHost: docker\r\nContent-Length: 0\r\n\r\n".encode()


def allocated_gpu_count(doc):
    """The launcher's allocatedGpuCount(), in Python."""
    total = 0
    for r in (doc.get("HostConfig") or {}).get("DeviceRequests") or []:
        caps = [c for group in (r.get("Capabilities") or []) for c in group]
        if "gpu" not in caps:
            continue
        ids = r.get("DeviceIDs")
        total += len(ids) if isinstance(ids, list) and ids else (r["Count"] if isinstance(r.get("Count"), int)
                                                                 and r["Count"] > 0 else 0)
    return total


@pytest.mark.parametrize("ide", [JUPYTER, RSTUDIO, VSCODE], ids=lambda c: c["Name"])
def test_launcher_status_start_stop_replayed(ide):
    name = ide["Name"].lstrip("/")
    daemon = FakeDaemon()
    results = _run(daemon, [launcher_get(name), launcher_post(name, "start"), launcher_post(name, "stop")])
    assert [s for s, _ in results] == [200, 204, 204]
    assert json.loads(results[0][1])["State"]["Status"] == "exited"
    # forwarded by the full Id that was checked, never by the name
    assert daemon.forwarded() == [("POST", f"/containers/{ide['Id']}/start"),
                                  ("POST", f"/containers/{ide['Id']}/stop")]


def test_restart_is_allowed_for_an_ide_container():
    daemon = FakeDaemon()
    [(status, _)] = _run(daemon, [_req("POST", "/v1.55/containers/omnibioai-vscode/restart?t=10")])
    assert status == 204 and daemon.forwarded() == [("POST", f"/v1.55/containers/{VSCODE['Id']}/restart?t=10")]


@pytest.mark.parametrize("method,template", [
    ("GET", "/v1.55/containers/{c}/logs?stdout=1"), ("POST", "/v1.55/containers/{c}/kill"),
    ("POST", "/v1.55/containers/{c}/wait"), ("POST", "/v1.55/containers/{c}/attach?stream=1"),
    ("DELETE", "/v1.55/containers/{c}?force=1"), ("POST", "/v1.55/containers/{c}/exec"),
    ("POST", "/containers/{c}/update"), ("POST", "/v1.55/containers/{c}/pause"),
    ("POST", "/v1.55/containers/{c}/rename?name=x"), ("GET", "/v1.55/containers/{c}/export"),
    ("GET", "/v1.55/containers/{c}/archive?path=/"), ("GET", "/v1.55/containers/{c}/top"),
    ("GET", "/containers/{c}/start"),
])
@pytest.mark.parametrize("name", ["omnibioai-jupyter", "omnibioai-rstudio", "omnibioai-vscode", "3" * 64])
def test_nothing_else_on_ide_containers(method, template, name):
    daemon = FakeDaemon()
    [(status, _)] = _run(daemon, [_req(method, template.format(c=name))])
    assert status in (403, 404) and daemon.forwarded() == []


@pytest.mark.parametrize("other", [NAME_ONLY, OTHER_PROJECT_IDE, NEAR_MISS, NO_PROJECT, OPA], ids=lambda c: c["Name"])
@pytest.mark.parametrize("action", ["start", "stop", "restart"])
def test_lifecycle_needs_the_exact_project_and_service_labels(other, action):
    daemon = FakeDaemon()
    [(status, _)] = _run(daemon, [launcher_post(other["Name"].lstrip("/"), action)])
    assert status == 404 and daemon.forwarded() == []


def test_restart_stays_closed_for_proxy_created_containers():
    daemon = FakeDaemon()
    (s1, _), (s2, _) = _run(daemon, [_req("POST", "/v1.55/containers/nxf-task-1/restart"),
                                     _req("POST", "/v1.55/containers/nxf-task-1/stop")])
    assert s1 == 404 and s2 == 204
    assert daemon.forwarded() == [("POST", f"/v1.55/containers/{OWNED['Id']}/stop")]


def test_ide_inspect_carries_only_the_gpu_request_fields():
    daemon = FakeDaemon()
    results = _run(daemon, [launcher_get(n) for n in ("omnibioai-jupyter", "omnibioai-rstudio", "omnibioai-vscode")])
    jupyter, rstudio, vscode = (json.loads(b) for _, b in results)
    for doc in (jupyter, rstudio, vscode):
        assert set(doc["HostConfig"]) == {"DeviceRequests"}
        assert "Env" not in doc["Config"] and "Mounts" not in doc and "NetworkSettings" not in doc
    assert jupyter["HostConfig"]["DeviceRequests"] == []
    assert rstudio["HostConfig"]["DeviceRequests"] == [
        {"Driver": "nvidia", "Count": 0, "Capabilities": [["gpu", "utility"]], "DeviceIDs": ["*", "*"]}]
    assert vscode["HostConfig"]["DeviceRequests"] == [
        {"Driver": "", "Count": 1, "Capabilities": [["gpu"]], "DeviceIDs": []}]
    assert [allocated_gpu_count(d) for d in (jupyter, rstudio, vscode)] == [0, 2, 1]
    assert all(SECRET not in b.decode() for _, b in results)


def test_other_project_containers_get_no_host_config():
    daemon = FakeDaemon()
    [(status, body)] = _run(daemon, [_req("GET", "/v1.55/containers/omnibioai-studio-opa-1/json")])
    assert status == 200 and "HostConfig" not in json.loads(body)


def test_ide_lifecycle_off_with_no_ide_services():
    daemon = FakeDaemon()
    (s1, _), (s2, body) = _run(daemon, [launcher_post("omnibioai-jupyter", "start"),
                                        launcher_get("omnibioai-vscode")], ide_services=frozenset())
    assert s1 == 404 and s2 == 200 and "HostConfig" not in json.loads(body) and daemon.forwarded() == []


def test_ide_services_default_with_no_environment():
    code = "import sys; sys.path.insert(0, sys.argv[1]); import proxy; print(sorted(proxy.IDE_SERVICES))"
    env = {k: v for k, v in os.environ.items() if k != "PROXY_IDE_SERVICES"}
    out = subprocess.run([sys.executable, "-I", "-c", code, str(Path(proxy.__file__).parent)],
                         env=env, capture_output=True, text=True, check=True).stdout.strip()
    assert out == "['jupyter', 'rstudio', 'vscode']"


@pytest.mark.parametrize("action", ["start", "stop", "restart"])
@pytest.mark.parametrize("body", [b"{}", b'{"Detach":true}', b" "])
def test_ide_lifecycle_with_a_request_body_is_refused(action, body):
    daemon = FakeDaemon()
    raw = (f"POST /containers/omnibioai-jupyter/{action} HTTP/1.1\r\nContent-Type: application/json\r\n"
           f"Host: localhost\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body
    [(status, _)] = _run(daemon, [raw])
    assert status == 403 and daemon.forwarded() == []
