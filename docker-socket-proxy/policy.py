"""
policy.py -- request-level allow/deny rules for the Docker socket proxy.

#265: docker.sock is RW-mounted into the workbench container (and every
service dispatching real plugin/workflow Docker jobs). Anything that can
write to it can ask the real host daemon for a --privileged container
with a host-root bind mount -- an unrestricted container-escape path for
any process running inside that container, not just the code that's
*supposed* to use docker.sock.

This module is deliberately pure: no sockets, no I/O. It answers one
question -- "is this specific request (method, path, and, for container
creation, its JSON body) allowed through to the real daemon?" -- so it
can be unit-tested exhaustively without a running Docker daemon at all.
The proxy (proxy.py) is the thin I/O layer that calls this and relays
bytes.

Design intentionally kept to what's actually needed by this codebase's
real docker.sock consumers (grepped and confirmed, see the #265 PR
description): omnibioai/plugin_executor/ml_utils.py's `docker run --rm
-v ... <image> ...` (subprocess "docker" CLI) for ~50 ML plugin
executors, and plugins/workflow_runner/views.py's own `docker run ...`
dispatch. Neither ever needs EXEC, SWARM, SECRETS, PLUGINS, NETWORKS
management, VOLUMES management, BUILD, or COMMIT -- those stay blocked
outright. Both need CONTAINERS create/start/wait/logs/stop/remove and
IMAGES read/pull -- those are allowed, but /containers/create's JSON
body is validated so it can't be used to request the exact capabilities
(--privileged, arbitrary host bind mounts, host networking, added
capabilities) that would turn "create a container" into "escape to the
host" -- the actual mechanism #265 is about, not just an API-shape
allowlist.

Two gaps were caught and closed in review, before this ever merged
(both confirmed exploitable against a real Docker daemon, not just
reasoned about):
  1. Bind-mount source validation was a naive string-prefix check --
     '/app/work/../../../etc' passes it (literally starts with the
     allowed prefix string) but the real daemon resolves '..'
     components, so the effective mount is /etc. Fixed with
     posixpath.normpath() before comparison (_path_is_allowed).
  2. HostConfig.Mounts entries weren't restricted to Type="bind" --
     Type="volume" with an inline VolumeOptions.DriverConfig can
     create an ephemeral bind-backed volume with the dangerous host
     path in DriverConfig.Options.device, not in Source, bypassing the
     Source-based check and never touching the /volumes/create
     endpoint this proxy already blocks. Fixed by requiring every
     Mounts entry to be Type="bind" (check_create_body). Devices,
     SecurityOpt (seccomp/apparmor/no-new-privileges disabling), and
     UsernsMode=host are also validated for the same reason: none of
     this codebase's real consumers need them, so blocking them costs
     no real functionality.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str = ""
    # Set only when an allowed request must be forwarded with a rewritten
    # body (read-only bind prefixes); None means forward the original bytes.
    body: Optional[bytes] = None

    @staticmethod
    def allow() -> "Decision":
        return Decision(True, "")

    @staticmethod
    def deny(reason: str) -> "Decision":
        return Decision(False, reason)


# ---------------------------------------------------------------------------
# Endpoint allowlist
# ---------------------------------------------------------------------------
# (method, compiled path regex) pairs. The Docker Engine API is versioned
# via an optional /vX.YZ prefix (e.g. /v1.43/containers/json) -- the
# real `docker` CLI always sends one. Patterns tolerate an optional
# version prefix so either form matches.

_V = r"(?:/v[0-9]+\.[0-9]+)?"

_ALLOWED_ENDPOINTS = [
    ("GET",    re.compile(rf"^{_V}/_ping$")),
    ("HEAD",   re.compile(rf"^{_V}/_ping$")),
    ("GET",    re.compile(rf"^{_V}/version$")),
    ("GET",    re.compile(rf"^{_V}/info$")),
    ("GET",    re.compile(rf"^{_V}/containers/json$")),
    ("POST",   re.compile(rf"^{_V}/containers/create$")),
    ("GET",    re.compile(rf"^{_V}/containers/[^/]+/json$")),
    ("GET",    re.compile(rf"^{_V}/containers/[^/]+/logs$")),
    ("POST",   re.compile(rf"^{_V}/containers/[^/]+/start$")),
    ("POST",   re.compile(rf"^{_V}/containers/[^/]+/stop$")),
    ("POST",   re.compile(rf"^{_V}/containers/[^/]+/restart$")),
    ("POST",   re.compile(rf"^{_V}/containers/[^/]+/kill$")),
    ("POST",   re.compile(rf"^{_V}/containers/[^/]+/wait$")),
    ("POST",   re.compile(rf"^{_V}/containers/[^/]+/attach$")),
    ("DELETE", re.compile(rf"^{_V}/containers/[^/]+$")),
    ("GET",    re.compile(rf"^{_V}/images/json$")),
    ("GET",    re.compile(rf"^{_V}/images/[^/]+/json$")),
    ("POST",   re.compile(rf"^{_V}/images/create$")),  # `docker pull`
]

# Explicitly enumerated (not just "everything else") so the deny reason
# is legible and intentional, and so a new Docker API surface added in a
# future engine version defaults to DENIED, not silently allowed.
_EXPLICITLY_DENIED_PREFIXES = [
    "/exec", "/containers/prune",
    "/networks", "/volumes", "/secrets", "/configs", "/swarm", "/services",
    "/nodes", "/plugins", "/build", "/commit", "/distribution", "/tasks",
    "/system",  # beyond /info above -- system/df, system/events, etc.
]


def _strip_version_prefix(path: str) -> str:
    return re.sub(r"^/v[0-9]+\.[0-9]+", "", path)


def check_endpoint(method: str, path: str) -> Decision:
    method = method.upper()
    path = path.split("?", 1)[0]  # ignore query string for matching

    bare = _strip_version_prefix(path)
    for prefix in _EXPLICITLY_DENIED_PREFIXES:
        if bare == prefix or bare.startswith(prefix + "/"):
            return Decision.deny(f"endpoint '{method} {path}' is not on the allowlist (explicitly denied category)")

    for allowed_method, pattern in _ALLOWED_ENDPOINTS:
        if method == allowed_method and pattern.match(path):
            return Decision.allow()

    return Decision.deny(f"endpoint '{method} {path}' is not on the allowlist")


# ---------------------------------------------------------------------------
# /containers/create body validation
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CreatePolicy:
    """Configurable so the allowed bind-mount prefixes match this
    deployment's real WORK_DIR/cache paths, not hardcoded here."""

    allowed_bind_prefixes: tuple = field(default_factory=tuple)
    # Shared input data (the NAS test-data tree) containers may read but
    # never write. A bind whose source is under one of these prefixes, as
    # written or after symlink resolution, is allowed and rewritten to
    # read-only. Resolution matters: ${MACHINE_DIR}/data is a read-write
    # prefix and data/test-data is a symlink into this tree.
    readonly_bind_prefixes: tuple = field(default_factory=tuple)
    # #54: exact-match allowlist of pre-existing Docker *named volumes*
    # (never host paths) a Binds entry may reference by name -- see
    # _is_allowed_named_volume's own docstring for why this is a
    # different, narrower risk than allowed_bind_prefixes and must stay
    # an exact match, never a prefix.
    allowed_named_volumes: tuple = field(default_factory=tuple)
    # Resolves a host path as the proxy sees it. The real default follows
    # symlinks inside the allowed directories the proxy has mounted
    # read-only at their host paths (docker-compose.yml); tests inject
    # their own. Used only by the daemon-socket check, never by the prefix
    # check: the prefixes are written as the host spells them (data/work is
    # itself a symlink to the NAS), so resolving them would deny today's
    # legitimate binds.
    resolve_path: Callable[[str], str] = field(default=os.path.realpath, compare=False)


_DENIED_BIND_EXACT = {"/", ""}

# Container network modes a client may request: Docker's own default
# (unset, "default" or "bridge") or no network at all ("none", which
# workbench's plugin executors use). Everything else -- "container:<id>"
# (joins another container's network namespace, e.g. the router's, which
# can reach the IDEs) and any named network (e.g. the IDE network or the
# Studio project network) -- is denied. "host" keeps its own explicit
# deny above.
_ALLOWED_NETWORK_MODES = {"", "default", "bridge", "none"}

# Docker/containerd/podman control sockets. Binding one hands the container
# the daemon itself (root on the host), whatever the allowed prefixes say.
_DAEMON_SOCKET_NAME = re.compile(r"(?:^|/)(?:docker|containerd|podman)\.sock$")
_DAEMON_SOCKET_PATHS = (
    "/var/run/docker.sock",
    "/run/docker.sock",
    "/run/containerd/containerd.sock",
    "/var/run/containerd/containerd.sock",
    "/run/docker/containerd/containerd.sock",
    "/var/run/docker/containerd/containerd.sock",
    "/run/podman/podman.sock",
)
# Daemon state directories: hold every container's filesystem and config.
_DAEMON_STATE_DIRS = ("/var/lib/docker", "/var/lib/containerd")


def _reaches_daemon_socket(host_path: str, resolve: Callable[[str], str]) -> bool:
    """True if binding host_path would expose a daemon socket or daemon
    state: the path, lexically normalized or symlink-resolved, is a daemon
    socket, an ancestor directory of one (e.g. /run, /var/run), or inside
    a daemon state directory. Resolution covers a symlink planted inside an
    allowed directory (allowed_dir/x -> /var/run/docker.sock), which the
    daemon follows on the host when it performs the bind."""
    candidates = {posixpath.normpath(host_path)}
    try:
        candidates.add(posixpath.normpath(resolve(host_path)))
    except (OSError, ValueError):
        pass
    for path in candidates:
        if _DAEMON_SOCKET_NAME.search(path):
            return True
        for sock in _DAEMON_SOCKET_PATHS:
            if path == sock or sock.startswith(path.rstrip("/") + "/"):
                return True
        for state in _DAEMON_STATE_DIRS:
            if path == state or path.startswith(state + "/"):
                return True
    return False


def _bind_source(bind_entry: str) -> Optional[str]:
    """A Binds entry is 'host_path:container_path[:mode]'. Returns the
    host_path, or None if the entry doesn't parse as expected."""
    if not isinstance(bind_entry, str) or not bind_entry:
        return None
    parts = bind_entry.split(":")
    if len(parts) < 2:
        return None
    return parts[0]


def _bind_mode(bind_entry: str) -> Optional[str]:
    """Returns the mode segment of a 'host:container[:mode]' Binds
    entry (e.g. 'ro', 'rw', 'ro,Z'), or None if no mode segment is
    present at all -- Docker then defaults to rw."""
    parts = bind_entry.split(":")
    if len(parts) < 3:
        return None
    return parts[2]


def _bind_is_readonly(bind_entry: str) -> bool:
    """#54 follow-up: True only if the mode segment is present AND
    explicitly requests 'ro' without also requesting 'rw' (Docker
    accepts comma-separated options like 'ro,Z' for SELinux
    relabeling). No mode segment at all means Docker's own default of
    rw -- NOT treated as read-only here, since an omitted mode is
    exactly what let the pre-fix exploit through (a plain `-v
    docker-proxy-socket:/x` with no third segment)."""
    mode = _bind_mode(bind_entry)
    if mode is None:
        return False
    opts = set(mode.split(","))
    return "ro" in opts and "rw" not in opts


def _path_is_allowed(host_path: str, allowed_prefixes: tuple) -> bool:
    """Caught in review, before this PR merged: a naive rstrip-only
    comparison passes a source like '/app/work/../../../etc' because it
    literally STARTS WITH the allowed prefix string -- but the real
    daemon (via the underlying mount(2) call) resolves '..' components
    exactly like a shell `cd` would, so the *effective* mount source is
    '/etc', well outside the allowed directory. Confirmed live: a proxy
    running the pre-fix version of this function let `docker run -v
    <allowed_dir>/../../etc:/hostetc` through, and it really did mount
    the host's real /etc. posixpath.normpath() lexically collapses '..'
    /'.'/redundant slashes (pure string manipulation, no filesystem
    access -- exactly right here, since this proxy never has the real
    host filesystem mounted to do a true realpath resolution) BEFORE the
    prefix comparison, closing that specific bypass.

    Deliberately NOT closed by this (or any purely lexical check): a
    symlink already present *inside* an allowed directory pointing
    somewhere outside it (e.g. an attacker who already has some other
    write primitive into WORK_DIR plants allowed_dir/evil -> /etc, then
    requests a bind of allowed_dir/evil). Lexical normalization can't
    see that without resolving symlinks against the real host
    filesystem, which this proxy intentionally doesn't have access to.
    That's a real, harder residual risk, not silently unclosed --
    tracked in #54 alongside this proxy's other documented gaps. For
    now it depends on the allowed directories (WORK_DIR, the ML cache
    dir, the model registry root) only ever being written to by
    trusted, first-party code, not attacker-controlled input.

    #54: named-volume references ('-v name:/path', no leading '/') are
    NOT paths at all and never reach this function -- check_create_body
    routes them to _is_allowed_named_volume's own, separate exact-match
    allowlist instead. See that function's docstring for why.
    """
    if host_path in _DENIED_BIND_EXACT:
        return False
    if not host_path.startswith("/"):
        return False
    normalized = posixpath.normpath(host_path)
    if normalized == "/":
        return False
    for prefix in allowed_prefixes:
        prefix_norm = posixpath.normpath(prefix)
        if normalized == prefix_norm or normalized.startswith(prefix_norm + "/"):
            return True
    return False


def _is_readonly_source(src: str, policy: "CreatePolicy") -> bool:
    """True if src lies under a read-only prefix, lexically or once
    symlinks are resolved (the daemon follows them when it binds)."""
    if not policy.readonly_bind_prefixes:
        return False
    candidates = [src]
    try:
        candidates.append(policy.resolve_path(src))
    except (OSError, ValueError):
        pass
    return any(_path_is_allowed(c, policy.readonly_bind_prefixes) for c in candidates)


def _readonly_bind_entry(bind_entry: str) -> str:
    """'src:dst[:opts]' with any 'rw'/'ro' dropped and 'ro' put first."""
    parts = bind_entry.split(":")
    opts = parts[2].split(",") if len(parts) > 2 and parts[2] else []
    opts = [o for o in opts if o not in ("rw", "ro")]
    return ":".join(parts[:2] + [",".join(["ro"] + opts)])


def _is_allowed_named_volume(source: str, allowed_volumes: tuple) -> bool:
    """#54: a Binds entry whose source does NOT start with '/' is
    Docker's own legacy `-v name:/path` syntax for a *named volume*
    reference, not a host bind mount -- the daemon itself distinguishes
    purely by this string shape (a leading '/' means bind, anything else
    means volume-by-name, auto-creating it with the default local driver
    and no options if it doesn't already exist).

    This is a materially different, narrower risk than an arbitrary host
    path: a plain named-volume reference (no DriverConfig override --
    the legacy `-v`/Binds syntax has no way to express one; only the
    newer `Mounts`/`--mount` syntax can, and that path is untouched by
    this function, still gated by check_create_body's own Type='bind'-
    only rule below) is backed by Docker-managed storage under
    /var/lib/docker/volumes/<name>/_data, a location the CALLER never
    controls. Referencing one of THIS deployment's own pre-existing,
    compose-created volumes by its exact, known name (e.g. this proxy's
    own exposed socket, so a sibling container spawned by this
    codebase's nested Docker-in-Docker dispatch can reach the proxy the
    same way its parent container already does -- see docker-compose.
    yml's workflow_runner comment) is not the "arbitrary host path"
    escape allowed_bind_prefixes exists to close.

    Deliberately an EXACT-match allowlist, not a prefix/pattern match
    (unlike allowed_bind_prefixes, which legitimately covers many real
    subpaths under one real directory): each entry here names one
    specific, operator-provisioned volume with a known-safe, reviewed
    purpose. There is no legitimate reason for a real consumer of this
    proxy to reference a DIFFERENT named volume through this path, and
    a prefix/pattern match would risk matching a volume this policy was
    never reviewed against -- e.g. a volume some other, unrelated
    compose service happens to create later.
    """
    return source in allowed_volumes


# ---------------------------------------------------------------------------
# Strict /containers/create body parsing
# ---------------------------------------------------------------------------
# Field names must be exact and unique: the body is accepted only if no
# object repeats a key and every key of every Docker struct object matches a
# Docker field name exactly (Engine API v1.43+), so the checks below see the
# body exactly as the daemon will apply it. Free-form maps (labels, ports,
# log options, ...) keep arbitrary keys; their values are still checked when
# they are Docker structs.

class _MapOf:
    def __init__(self, value=None):
        self.value = value


class _ListOf:
    def __init__(self, value=None):
        self.value = value


_PORT_BINDING = {"HostIp": None, "HostPort": None}
_THROTTLE_DEVICE = {"Path": None, "Rate": None}
_WEIGHT_DEVICE = {"Path": None, "Weight": None}
_ENDPOINT_SETTINGS = {
    "IPAMConfig": {"IPv4Address": None, "IPv6Address": None, "LinkLocalIPs": None},
    "Links": None, "Aliases": None, "MacAddress": None, "DriverOpts": _MapOf(), "GwPriority": None,
    "NetworkID": None, "EndpointID": None, "Gateway": None, "IPAddress": None, "IPPrefixLen": None,
    "IPv6Gateway": None, "GlobalIPv6Address": None, "GlobalIPv6PrefixLen": None, "DNSNames": None,
}
_MOUNT = {
    "Type": None, "Source": None, "Target": None, "ReadOnly": None, "Consistency": None,
    "BindOptions": {"Propagation": None, "NonRecursive": None, "CreateMountpoint": None,
                    "ReadOnlyNonRecursive": None, "ReadOnlyForceRecursive": None},
    "VolumeOptions": {"NoCopy": None, "Labels": _MapOf(), "Subpath": None,
                      "DriverConfig": {"Name": None, "Options": _MapOf()}},
    "ImageOptions": {"Subpath": None},
    "TmpfsOptions": {"SizeBytes": None, "Mode": None, "Options": None},
}
_HOST_CONFIG = {
    "Binds": None, "ContainerIDFile": None, "LogConfig": {"Type": None, "Config": _MapOf()},
    "NetworkMode": None, "PortBindings": _MapOf(_ListOf(_PORT_BINDING)),
    "RestartPolicy": {"Name": None, "MaximumRetryCount": None}, "AutoRemove": None, "VolumeDriver": None,
    "VolumesFrom": None, "ConsoleSize": None, "Annotations": _MapOf(), "CapAdd": None, "CapDrop": None,
    "CgroupnsMode": None, "Dns": None, "DnsOptions": None, "DnsSearch": None, "ExtraHosts": None,
    "GroupAdd": None, "IpcMode": None, "Cgroup": None, "Links": None, "OomScoreAdj": None, "PidMode": None,
    "Privileged": None, "PublishAllPorts": None, "ReadonlyRootfs": None, "SecurityOpt": None,
    "StorageOpt": _MapOf(), "Tmpfs": _MapOf(), "UTSMode": None, "UsernsMode": None, "ShmSize": None,
    "Sysctls": _MapOf(), "Runtime": None, "Isolation": None,
    # Resources (inline in HostConfig)
    "CpuShares": None, "Memory": None, "NanoCpus": None, "CgroupParent": None, "BlkioWeight": None,
    "BlkioWeightDevice": _ListOf(_WEIGHT_DEVICE), "BlkioDeviceReadBps": _ListOf(_THROTTLE_DEVICE),
    "BlkioDeviceWriteBps": _ListOf(_THROTTLE_DEVICE), "BlkioDeviceReadIOps": _ListOf(_THROTTLE_DEVICE),
    "BlkioDeviceWriteIOps": _ListOf(_THROTTLE_DEVICE), "CpuPeriod": None, "CpuQuota": None,
    "CpuRealtimePeriod": None, "CpuRealtimeRuntime": None, "CpusetCpus": None, "CpusetMems": None,
    "Devices": _ListOf({"PathOnHost": None, "PathInContainer": None, "CgroupPermissions": None}),
    "DeviceCgroupRules": None,
    "DeviceRequests": _ListOf({"Driver": None, "Count": None, "DeviceIDs": None, "Capabilities": None,
                               "Options": _MapOf()}),
    "KernelMemory": None, "KernelMemoryTCP": None, "MemoryReservation": None, "MemorySwap": None,
    "MemorySwappiness": None, "OomKillDisable": None, "PidsLimit": None,
    "Ulimits": _ListOf({"Name": None, "Soft": None, "Hard": None}), "CpuCount": None, "CpuPercent": None,
    "IOMaximumIOps": None, "IOMaximumBandwidth": None,
    "Mounts": _ListOf(_MOUNT), "MaskedPaths": None, "ReadonlyPaths": None, "Init": None,
}
_CREATE_BODY = {
    "Hostname": None, "Domainname": None, "User": None, "AttachStdin": None, "AttachStdout": None,
    "AttachStderr": None, "ExposedPorts": _MapOf(), "Tty": None, "OpenStdin": None, "StdinOnce": None,
    "Env": None, "Cmd": None,
    "Healthcheck": {"Test": None, "Interval": None, "Timeout": None, "StartPeriod": None,
                    "StartInterval": None, "Retries": None},
    "ArgsEscaped": None, "Image": None, "Volumes": _MapOf(), "WorkingDir": None, "Entrypoint": None,
    "NetworkDisabled": None, "MacAddress": None, "OnBuild": None, "Labels": _MapOf(), "StopSignal": None,
    "StopTimeout": None, "Shell": None,
    "HostConfig": _HOST_CONFIG,
    "NetworkingConfig": {"EndpointsConfig": _MapOf(_ENDPOINT_SETTINGS)},
}


class _DuplicateKey(ValueError):
    pass


def _no_duplicate_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise _DuplicateKey(key)
        out[key] = value
    return out


def _key_error(value, schema, path: str) -> Optional[str]:
    """The first key that is not an exact Docker field name, or None."""
    if schema is None or value is None:
        return None
    if isinstance(schema, _MapOf):
        if not isinstance(value, dict):
            return None
        for k, v in value.items():
            err = _key_error(v, schema.value, f"{path}[{k!r}]")
            if err:
                return err
        return None
    if isinstance(schema, _ListOf):
        if not isinstance(value, list):
            return None
        for i, v in enumerate(value):
            err = _key_error(v, schema.value, f"{path}[{i}]")
            if err:
                return err
        return None
    if not isinstance(value, dict):
        return None
    for k, v in value.items():
        if k not in schema:
            return f"{path + '.' if path else ''}{k}"
        err = _key_error(v, schema[k], f"{path + '.' if path else ''}{k}")
        if err:
            return err
    return None


def parse_create_body(raw_body: bytes):
    """(payload, None) for an acceptable body, else (None, reason)."""
    try:
        payload = json.loads(raw_body, object_pairs_hook=_no_duplicate_keys)
    except _DuplicateKey as exc:
        return None, f"/containers/create body repeats the key {exc.args[0]!r}"
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, "/containers/create body is not valid JSON"
    if not isinstance(payload, dict):
        return None, "/containers/create body must be a JSON object"
    bad = _key_error(payload, _CREATE_BODY, "")
    if bad:
        return None, f"/containers/create body field {bad!r} is not a Docker field name (exact spelling required)"
    return payload, None



def check_create_body(raw_body: bytes, policy: CreatePolicy) -> Decision:
    if not raw_body:
        return Decision.allow()  # a create call must have a body in practice; nothing to inspect

    payload, problem = parse_create_body(raw_body)
    if problem:
        return Decision.deny(problem)

    host_config = payload.get("HostConfig") or {}
    if not isinstance(host_config, dict):
        return Decision.deny("HostConfig must be an object")

    if host_config.get("Privileged"):
        return Decision.deny("Privileged containers are not allowed")

    cap_add = host_config.get("CapAdd") or []
    if cap_add:
        return Decision.deny(f"CapAdd is not allowed (requested: {cap_add})")

    network_mode = str(host_config.get("NetworkMode") or "").lower()
    if network_mode == "host":
        return Decision.deny("NetworkMode=host is not allowed")
    if network_mode.startswith("container:"):
        return Decision.deny("NetworkMode=container:<id> (joining another container's network namespace) is not allowed")
    if network_mode not in _ALLOWED_NETWORK_MODES:
        return Decision.deny(f"NetworkMode={network_mode!r} is not allowed (only the default bridge or none)")

    # Network attachment at create time (`docker run --network X`,
    # `docker create --network ...`) arrives as NetworkingConfig.
    # EndpointsConfig keys. Only the same default/none networks.
    networking = payload.get("NetworkingConfig") or {}
    if not isinstance(networking, dict):
        return Decision.deny("NetworkingConfig must be an object")
    endpoints = networking.get("EndpointsConfig") or {}
    if not isinstance(endpoints, dict):
        return Decision.deny("NetworkingConfig.EndpointsConfig must be an object")
    for net_name in endpoints:
        if str(net_name).lower() not in _ALLOWED_NETWORK_MODES:
            return Decision.deny(f"attaching network {net_name!r} at create time is not allowed (only the default bridge or none)")

    if host_config.get("VolumesFrom"):
        return Decision.deny(f"VolumesFrom is not allowed (requested: {host_config['VolumesFrom']})")

    if host_config.get("Sysctls"):
        return Decision.deny("Sysctls is not allowed")

    if str(host_config.get("CgroupnsMode") or "").lower() == "host":
        return Decision.deny("CgroupnsMode=host is not allowed")

    pid_mode = str(host_config.get("PidMode") or "").lower()
    if pid_mode == "host":
        return Decision.deny("PidMode=host is not allowed")

    ipc_mode = str(host_config.get("IpcMode") or "").lower()
    if ipc_mode == "host":
        return Decision.deny("IpcMode=host is not allowed")

    rewritten = False
    if host_config.get("Binds"):
        binds = list(host_config["Binds"])
        for i, entry in enumerate(binds):
            src = _bind_source(entry)
            if src is None:
                return Decision.deny(f"unparseable Binds entry: {entry!r}")
            if src.startswith("/"):
                readonly = _is_readonly_source(src, policy)
                if readonly:
                    binds[i] = _readonly_bind_entry(entry)
                    rewritten = rewritten or binds[i] != entry
                elif not _path_is_allowed(src, policy.allowed_bind_prefixes):
                    return Decision.deny(
                        f"bind mount source '{src}' is outside the allowed prefixes {policy.allowed_bind_prefixes}"
                    )
                # Independent of the prefixes: a socket under an allowed
                # directory, or a symlink to one, is still the daemon.
                if _reaches_daemon_socket(src, policy.resolve_path):
                    return Decision.deny(f"bind source '{src}' is or reaches a Docker/containerd socket or daemon state")
            elif not _is_allowed_named_volume(src, policy.allowed_named_volumes):
                # #54: not a host path (doesn't start with '/') and not
                # on the exact-match named-volume allowlist either --
                # deny rather than silently treating an unrecognized
                # string as either shape. See _is_allowed_named_volume's
                # own docstring for why named volumes get a separate,
                # narrower check than host paths.
                return Decision.deny(
                    f"named volume '{src}' is not on the allowed volume list {policy.allowed_named_volumes}"
                )
            elif not _bind_is_readonly(entry):
                # #54 follow-up: allowed named volumes (docker-proxy-socket
                # today) exist so a spawned container can CONNECT to this
                # proxy's own exposed socket -- nothing legitimate ever
                # needs to WRITE to the socket file itself, only dial it.
                # Without this, ANY client of this proxy (or anything IT
                # spawns -- e.g. a WDL/Nextflow task shelling out to
                # `docker run -v docker-proxy-socket:/x ...` via
                # docker-shim.sh) could request this volume read-write and
                # delete/replace docker.sock out from under every other
                # consumer of this shared proxy. Confirmed exploitable
                # live before this check existed: a plain `-v
                # docker-proxy-socket:/x` (rw by Docker's own default --
                # no mode segment at all) was ALLOWED and gave full
                # read-write access to the real live socket file from a
                # container spawned by an already-running, legitimately
                # proxied container. Enforced HERE, centrally, rather than
                # left to each client's own docker_cmd construction --
                # workflow_runner's own outer mount already says :ro, but
                # that only protects its own request; this is what
                # actually stops everyone else, including anything a
                # compromised or malicious task spawns of its own accord.
                return Decision.deny(
                    f"named volume '{src}' must be mounted read-only (:ro): {entry!r}"
                )

    if rewritten:
        host_config["Binds"] = binds

    mounts = host_config.get("Mounts") or []
    for m in mounts:
        if not isinstance(m, dict):
            return Decision.deny(f"unparseable Mounts entry: {m!r}")
        mount_type = str(m.get("Type") or "bind").lower()
        if mount_type != "bind":
            # Caught in review: Type="volume" with an inline
            # VolumeOptions.DriverConfig (Name="local", Options={type:
            # none, o: bind, device: <host_path>}) can create an
            # ephemeral bind-backed volume in a single /containers/create
            # call, entirely bypassing the /volumes/create endpoint this
            # proxy already blocks -- and the DANGEROUS host path lives
            # in DriverConfig.Options.device, not in Source, so the
            # Source-based prefix check below wouldn't even see it. In
            # practice a Source that passes the prefix check (must look
            # like an absolute path under an allowed prefix) is always
            # rejected by the real daemon anyway for Type=volume (it
            # requires Source to be a bare volume *name*, no slashes --
            # confirmed live) -- but that's the daemon's incidental
            # behavior, not a guarantee this policy should lean on.
            # ml_utils.py's real docker run never uses anything but
            # plain bind mounts, so there's no real functionality this
            # costs: every Mounts entry must be Type="bind" (or the
            # field omitted, which Docker treats as bind's default).
            return Decision.deny(f"Mounts Type={mount_type!r} is not allowed (only bind mounts are)")
        src = m.get("Source", "")
        if _is_readonly_source(src, policy):
            if m.get("ReadOnly") is not True:
                m["ReadOnly"] = True
                rewritten = True
        elif not _path_is_allowed(src, policy.allowed_bind_prefixes):
            return Decision.deny(
                f"mount source '{src}' is outside the allowed prefixes {policy.allowed_bind_prefixes}"
            )
        if _reaches_daemon_socket(src, policy.resolve_path):
            return Decision.deny(f"mount source '{src}' is or reaches a Docker/containerd socket or daemon state")

    devices = host_config.get("Devices") or []
    if devices:
        return Decision.deny(f"Devices is not allowed (requested: {devices})")

    security_opt = host_config.get("SecurityOpt") or []
    for opt in security_opt:
        opt_str = str(opt).lower()
        if "seccomp=unconfined" in opt_str or "apparmor=unconfined" in opt_str or "no-new-privileges=false" in opt_str:
            return Decision.deny(f"SecurityOpt entry '{opt}' is not allowed")

    userns_mode = str(host_config.get("UsernsMode") or "").lower()
    if userns_mode == "host":
        return Decision.deny("UsernsMode=host is not allowed")

    if rewritten:
        payload["HostConfig"] = host_config
        return Decision(True, "", json.dumps(payload).encode())
    return Decision.allow()


def evaluate_request(
    method: str,
    path: str,
    body: bytes,
    policy: CreatePolicy,
) -> Decision:
    """Single entry point the proxy calls per request."""
    endpoint_decision = check_endpoint(method, path)
    if not endpoint_decision.allowed:
        return endpoint_decision

    bare_path = _strip_version_prefix(path.split("?", 1)[0])
    if method.upper() == "POST" and bare_path == "/containers/create":
        decision = check_create_body(body, policy)
        if decision.allowed:
            labels = (json.loads(decision.body if decision.body is not None else body) or {}).get("Labels")
            if isinstance(labels, dict) and any(isinstance(k, str) and k.startswith(COMPOSE_LABEL_PREFIX) for k in labels):
                return Decision.deny(f"labels starting with {COMPOSE_LABEL_PREFIX} are not allowed on created containers")
        return decision

    return Decision.allow()


# ---------------------------------------------------------------------------
# Container ownership scoping (v0.9.6)
# ---------------------------------------------------------------------------
# Every container created through this proxy gets an owner label; the
# per-container endpoints only reach containers carrying it, container
# listings are filtered to them, and inspect responses never carry
# Config.Env. The proxy (I/O layer) performs the ownership lookup upstream
# using is_owned() and answers "No such container" (404) otherwise, the same
# answer as for a container that does not exist.

OWNER_LABEL = "org.omnibioai.owner"

_OWNED_CONTAINER_ENDPOINT = re.compile(
    r"^/containers/(?P<id>[^/]+)(?:/(?P<op>json|logs|start|stop|restart|kill|wait|attach))?$"
)


def owned_container_id(method: str, path: str) -> Optional[str]:
    """The container id/name a request acts on, when that request must be
    limited to owned containers; None for any other request."""
    bare = _strip_version_prefix(path.split("?", 1)[0])
    if bare in ("/containers/json", "/containers/create"):
        return None
    m = _OWNED_CONTAINER_ENDPOINT.match(bare)
    if not m:
        return None
    op = m.group("op")
    if op is None and method.upper() != "DELETE":
        return None
    return m.group("id")


def is_owned(inspect: object, owner: str) -> bool:
    """True if a container inspect document carries this proxy's owner label."""
    if not isinstance(inspect, dict):
        return False
    labels = ((inspect.get("Config") or {}).get("Labels")) or {}
    return isinstance(labels, dict) and labels.get(OWNER_LABEL) == owner


def label_create_body(raw_body: bytes, owner: str) -> bytes:
    """The create body with the owner label set (a client-supplied value is
    overwritten). Call after check_create_body allowed the request."""
    payload = json.loads(raw_body) if raw_body else {}
    labels = payload.get("Labels")
    if not isinstance(labels, dict):
        labels = {}
    labels[OWNER_LABEL] = owner
    payload["Labels"] = labels
    return json.dumps(payload).encode()


def _add_label_filter(path: str, wanted: str) -> str:
    """GET /containers/json with a label filter added to the caller's filters
    (Docker ANDs label filters)."""
    from urllib.parse import parse_qsl, quote, urlencode

    base, _, query = path.partition("?")
    pairs = parse_qsl(query, keep_blank_values=True)
    params = [(k, v) for k, v in pairs if k != "filters"]
    filters: dict = {}
    for k, v in pairs:
        if k == "filters" and v:
            try:
                parsed = json.loads(v)
            except ValueError:
                parsed = {}
            if isinstance(parsed, dict):
                filters = parsed
    # The daemon accepts filters either as {"key": ["v", ...]} or as {"key": {"v": true}} (the form
    # the docker CLI sends), but not a mix of both, so the label is added in the caller's form.
    label = filters.get("label")
    if any(isinstance(v, dict) for v in filters.values()):
        labels = dict(label) if isinstance(label, dict) else {x: True for x in (label or []) if isinstance(x, str)}
        labels[wanted] = True
    else:
        labels = [x for x in (label or []) if isinstance(x, str)]
        if wanted not in labels:
            labels.append(wanted)
    filters["label"] = labels
    params.append(("filters", json.dumps(filters, separators=(",", ":"))))
    return base + "?" + urlencode(params, quote_via=quote)


def scope_list_path(path: str, owner: str) -> str:
    """GET /containers/json limited to containers carrying the owner label."""
    return _add_label_filter(path, f"{OWNER_LABEL}={owner}")


def redact_inspect(raw_body: bytes) -> bytes:
    """A container inspect response with Config.Env emptied. Raises
    ValueError for a body that is not a JSON object (the proxy answers 502
    instead of relaying something it could not redact)."""
    doc = json.loads(raw_body)
    if not isinstance(doc, dict):
        raise ValueError("container inspect response is not a JSON object")
    if isinstance(doc.get("Config"), dict) and "Env" in doc["Config"]:
        doc["Config"]["Env"] = []
    return json.dumps(doc).encode()


def framing_error(raw_headers: bytes) -> Optional[str]:
    """Why a request's framing is refused, or None. Only a single, plain
    Content-Length is accepted: Transfer-Encoding (in any form) and repeated
    or non-numeric Content-Length headers could make this proxy and the
    daemon read different request bodies."""
    lengths = []
    for line in raw_headers.decode("iso-8859-1").split("\r\n")[1:]:
        name, sep, value = line.partition(":")
        if not sep:
            continue
        name = name.strip().lower()
        if name == "transfer-encoding":
            return "Transfer-Encoding is not accepted on requests"
        if name == "content-length":
            lengths.append(value.strip())
    if len(lengths) > 1:
        return "more than one Content-Length header"
    if lengths and not re.fullmatch(r"[0-9]{1,12}", lengths[0]):
        return f"invalid Content-Length {lengths[0]!r}"
    return None


# ---------------------------------------------------------------------------
# Read-only view of this deployment's own compose project
# ---------------------------------------------------------------------------
# Containers of the configured compose project (exact match on the
# com.docker.compose.project label) that this proxy did not create can be
# listed and inspected, but only as a fixed projection: identity, image,
# state and selected labels. Nothing else of theirs is returned, and every
# other call on them (logs, start, stop, kill, wait, attach, remove, exec)
# gets "No such container", like any other container this proxy did not
# create.

COMPOSE_PROJECT_LABEL = "com.docker.compose.project"
COMPOSE_LABEL_PREFIX = "com.docker.compose."
_VISIBLE_LABEL_PREFIXES = ("com.docker.compose.",)
# Image build metadata the deployment-drift view reads; not secrets.
_VISIBLE_LABELS = frozenset({
    "org.opencontainers.image.revision",
    "org.opencontainers.image.source",
    "org.opencontainers.image.version",
})


def _visible_labels(labels: object) -> dict:
    if not isinstance(labels, dict):
        return {}
    return {k: v for k, v in labels.items()
            if isinstance(k, str) and (k.startswith(_VISIBLE_LABEL_PREFIXES) or k in _VISIBLE_LABELS)}


def in_project(labels: object, project: str) -> bool:
    """True if a container's labels put it in the configured compose project."""
    return bool(project) and isinstance(labels, dict) and labels.get(COMPOSE_PROJECT_LABEL) == project


def project_inspect(doc: dict) -> dict:
    """The read-only inspect projection of a compose-project container."""
    state = doc.get("State") if isinstance(doc.get("State"), dict) else {}
    health = state.get("Health") if isinstance(state.get("Health"), dict) else None
    config = doc.get("Config") if isinstance(doc.get("Config"), dict) else {}
    out_state = {k: state.get(k) for k in ("Status", "Running", "StartedAt", "FinishedAt")}
    if health is not None:
        out_state["Health"] = {"Status": health.get("Status")}
    return {
        "Id": doc.get("Id"),
        "Name": doc.get("Name"),
        "Image": doc.get("Image"),
        "Created": doc.get("Created"),
        "State": out_state,
        "Config": {"Image": config.get("Image"), "Labels": _visible_labels(config.get("Labels"))},
    }


def project_list_entry(entry: dict) -> dict:
    """The read-only listing projection of a compose-project container."""
    return {
        "Id": entry.get("Id"),
        "Names": entry.get("Names"),
        "Image": entry.get("Image"),
        "ImageID": entry.get("ImageID"),
        "Created": entry.get("Created"),
        "State": entry.get("State"),
        "Status": entry.get("Status"),
        "Labels": _visible_labels(entry.get("Labels")),
    }


# Listing filters a caller may combine with the read-only project view. Any other filter key
# (volume, network, publish, ancestor, ...) or a label filter on a label the view does not show
# returns no project entries, so filters cannot reveal what the projection leaves out.
_PROJECT_FILTER_KEYS = frozenset({"status", "name", "id", "before", "since", "label"})


def project_filters_allowed(path: str) -> bool:
    """True if the listing's filters only use keys (and label keys) the project view may answer."""
    from urllib.parse import parse_qsl

    for k, v in parse_qsl(path.partition("?")[2], keep_blank_values=True):
        if k != "filters" or not v:
            continue
        try:
            filters = json.loads(v)
        except ValueError:
            return False
        if not isinstance(filters, dict) or not set(filters) <= _PROJECT_FILTER_KEYS:
            return False
        label = filters.get("label")
        if label is None:
            continue
        if isinstance(label, dict):
            label = list(label)
        if not isinstance(label, list):
            return False
        for item in label:
            if not isinstance(item, str):
                return False
            key = item.split("=", 1)[0]
            if not (key.startswith(_VISIBLE_LABEL_PREFIXES) or key in _VISIBLE_LABELS):
                return False
    return True


def project_list_path(path: str, project: str) -> str:
    """GET /containers/json limited to the configured compose project."""
    return _add_label_filter(path, f"{COMPOSE_PROJECT_LABEL}={project}")


# ---------------------------------------------------------------------------
# Workspace IDE containers of the compose project
# ---------------------------------------------------------------------------
# The launcher starts, stops and restarts the workspace IDE containers. For
# containers of the configured compose project whose compose service is one of
# the configured IDE services (exact match on both labels, never by name),
# exactly those three calls are allowed; everything else on them stays as for
# any other project container. Their inspect projection additionally carries
# the GPU request fields the launcher's GPU check reads, and nothing else of
# HostConfig.

COMPOSE_SERVICE_LABEL = "com.docker.compose.service"
IDE_OPERATIONS = frozenset({"start", "stop", "restart"})


def container_operation(path: str) -> Optional[str]:
    """'start', 'stop', 'json', ... for a per-container path; None for anything else."""
    bare = _strip_version_prefix(path.split("?", 1)[0])
    m = _OWNED_CONTAINER_ENDPOINT.match(bare)
    return m.group("op") if m else None


def is_ide_container(labels: object, project: str, ide_services: frozenset) -> bool:
    """True for a container of the configured project whose compose service is a configured IDE."""
    return (in_project(labels, project) and isinstance(labels, dict)
            and labels.get(COMPOSE_SERVICE_LABEL) in ide_services)


def ide_gpu_fields(doc: dict) -> dict:
    """{"HostConfig": {"DeviceRequests": [...]}} with only Driver, Count, Capabilities and the
    number of DeviceIDs (as placeholders) of each request."""
    host = doc.get("HostConfig") if isinstance(doc.get("HostConfig"), dict) else {}
    requests = host.get("DeviceRequests") if isinstance(host.get("DeviceRequests"), list) else []
    out = []
    for r in requests:
        if not isinstance(r, dict):
            continue
        ids = r.get("DeviceIDs") if isinstance(r.get("DeviceIDs"), list) else []
        caps = r.get("Capabilities") if isinstance(r.get("Capabilities"), list) else []
        out.append({
            "Driver": r.get("Driver") if isinstance(r.get("Driver"), str) else "",
            "Count": r.get("Count") if isinstance(r.get("Count"), int) else 0,
            "Capabilities": [[c for c in group if isinstance(c, str)] for group in caps if isinstance(group, list)],
            "DeviceIDs": ["*"] * len(ids),
        })
    return {"HostConfig": {"DeviceRequests": out}}
