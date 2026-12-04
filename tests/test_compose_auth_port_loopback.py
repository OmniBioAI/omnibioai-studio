"""Static check: no compose file publishes Auth's port 8001 beyond loopback.

Purely static (no live services, no docker daemon) -- parses every
docker-compose*.yml in the repo root, same approach as
test_compose_network_exposure.py.

Every client of host port 8001 is on the host itself (local tools and the
Electron/web-ui dev builds use http://localhost:8001). Services reach Auth
over the Docker network as auth-service:8001, and the router proxies
/_svc/auth and /auth/* the same way, so nothing needs 8001 on a LAN or VPN
interface. A host IP from ${HOST_IP} counts as non-loopback: it is the
interface variable the other published ports use.
"""
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILES = sorted(REPO_ROOT.glob("docker-compose*.yml"))
AUTH_PORT = 8001
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


class _ComposeLoader(yaml.SafeLoader):
    """SafeLoader that accepts the compose merge tags (!override, !reset)."""


def _tagged(loader, node):
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    return loader.construct_scalar(node)


for _tag in ("!override", "!reset"):
    _ComposeLoader.add_constructor(_tag, _tagged)


def _published(entry):
    """(host_ip, published_port) of one ports entry, or None if nothing is published."""
    if isinstance(entry, dict):
        published = entry.get("published")
        return (str(entry.get("host_ip", "")), str(published)) if published is not None else None
    text = str(entry).split("/", 1)[0]
    if text.startswith("${"):  # ${HOST_IP:-0.0.0.0}:8001:8001 -- the variable holds a colon
        host_ip, _, rest = text.partition("}:")
        parts = [host_ip + "}"] + rest.split(":")
    elif text.startswith("["):  # [::1]:8001:8001
        host_ip, _, rest = text[1:].partition("]:")
        parts = [host_ip] + rest.split(":")
    else:
        parts = text.split(":")
    if len(parts) == 3:
        return parts[0], parts[1]
    if len(parts) == 2:
        return "", parts[0]
    return None  # container port only: not published to a fixed host port


def _auth_port_bindings():
    out = []
    for path in COMPOSE_FILES:
        with open(path) as f:
            data = yaml.load(f, Loader=_ComposeLoader) or {}
        for name, service in (data.get("services") or {}).items():
            for entry in (service or {}).get("ports") or []:
                bound = _published(entry)
                if bound and bound[1] == str(AUTH_PORT):
                    out.append((path.name, name, bound[0]))
    return out


def test_compose_files_found():
    assert any(p.name == "docker-compose.yml" for p in COMPOSE_FILES)
    assert any(p.name == "docker-compose.release.yml" for p in COMPOSE_FILES)


def test_auth_port_is_published_somewhere():
    # Guards the test itself: if the parser stopped seeing the binding, the
    # loopback assertion below would pass vacuously.
    files = {f for f, _, _ in _auth_port_bindings()}
    assert {"docker-compose.yml", "docker-compose.release.yml", "docker-compose-release.yml"} <= files


@pytest.mark.parametrize("file_name,service,host_ip", _auth_port_bindings())
def test_port_8001_binds_loopback_only(file_name, service, host_ip):
    assert host_ip in LOOPBACK, (
        f"{file_name}: service {service} publishes {AUTH_PORT} on {host_ip or '0.0.0.0'}; "
        f"bind it to 127.0.0.1:{AUTH_PORT}"
    )
