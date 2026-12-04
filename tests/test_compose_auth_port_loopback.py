"""Static check: Auth's host port 8001 is published only on loopback and docker0.

Purely static (no live services, no docker daemon) -- parses every
docker-compose*.yml in the repo root, same approach as
test_compose_network_exposure.py.

Clients of Auth:
- services on the Docker network use auth-service:8001 (the router proxies
  /_svc/auth and /auth/* the same way) -- no host port needed;
- tools on the host use http://localhost:8001 / 127.0.0.1:8001;
- the TES e2e stack runs in its own compose project and reaches Auth through
  host-gateway (IAM_URL=http://host.docker.internal:8001), which resolves to
  docker0, 172.17.0.1.

So exactly two host addresses are allowed for 8001: 127.0.0.1 and 172.17.0.1.
Every other form -- no host IP (0.0.0.0), ${HOST_IP}, a LAN/VPN address,
[::], long syntax without host_ip, or a port range covering 8001 -- fails.
"""
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILES = sorted(REPO_ROOT.glob("docker-compose*.yml"))
AUTH_PORT = 8001
# 127.0.0.1: host tools. 172.17.0.1: docker0 = host-gateway, for the TES e2e
# stack's IAM_URL=http://host.docker.internal:8001. Nothing else.
ALLOWED_HOST_IPS = {"127.0.0.1", "172.17.0.1"}
FILES_PUBLISHING_AUTH = {"docker-compose.yml", "docker-compose.release.yml", "docker-compose-release.yml"}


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
    """(host_ip, published) of one ports entry, or None if no fixed host port is published."""
    if isinstance(entry, dict):
        published = entry.get("published")
        return (str(entry.get("host_ip", "")), str(published)) if published not in (None, "") else None
    text = str(entry).split("/", 1)[0]
    if text.startswith("${"):  # ${HOST_IP:-0.0.0.0}:8001:8001 -- the variable holds a colon
        host_ip, _, rest = text.partition("}:")
        parts = [host_ip + "}"] + rest.split(":")
    elif text.startswith("["):  # [::]:8001:8001
        host_ip, _, rest = text[1:].partition("]:")
        parts = [host_ip] + rest.split(":")
    else:
        parts = text.split(":")
    if len(parts) == 3:
        return parts[0], parts[1]
    if len(parts) == 2:
        return "", parts[0]
    return None  # container port only: Docker picks a random host port


def _covers_auth_port(published):
    low, _, high = published.partition("-")
    try:
        return int(low) <= AUTH_PORT <= int(high or low)
    except ValueError:
        return False  # an unresolved variable as the port: not 8001 as written


def auth_port_bindings(paths):
    """(file, service, host_ip) for every published host port that is or covers 8001."""
    out = []
    for path in paths:
        with open(path) as f:
            data = yaml.load(f, Loader=_ComposeLoader) or {}
        for name, service in (data.get("services") or {}).items():
            for entry in (service or {}).get("ports") or []:
                bound = _published(entry)
                if bound and _covers_auth_port(bound[1]):
                    out.append((Path(path).name, name, bound[0]))
    return out


def violations(paths):
    return [b for b in auth_port_bindings(paths) if b[2] not in ALLOWED_HOST_IPS]


def test_compose_files_found():
    names = {p.name for p in COMPOSE_FILES}
    assert FILES_PUBLISHING_AUTH <= names


def test_no_compose_file_publishes_8001_beyond_loopback_and_docker0():
    assert violations(COMPOSE_FILES) == []


@pytest.mark.parametrize("file_name", sorted(FILES_PUBLISHING_AUTH))
def test_auth_service_publishes_exactly_loopback_and_docker0(file_name):
    # Also guards the parser: if it stopped seeing the bindings, the
    # no-violation test above would pass vacuously.
    ips = {ip for f, svc, ip in auth_port_bindings(COMPOSE_FILES) if f == file_name and svc == "auth-service"}
    assert ips == ALLOWED_HOST_IPS


MUTATIONS = [
    "8001:8001",
    "8001:8001/tcp",
    "0.0.0.0:8001:8001",
    "${HOST_IP:-0.0.0.0}:8001:8001",
    "${HOST_IP}:8001:8001",
    "192.168.86.28:8001:8001",
    "100.121.140.108:8001:8001",
    "172.18.0.1:8001:8001",
    "[::]:8001:8001",
    "8001:9000",
    {"target": 8001, "published": 8001},
    {"target": 8001, "published": "8001", "host_ip": "0.0.0.0"},
    "0.0.0.0:8000-8002:8000-8002",
]


def _write_compose(path, ports):
    path.write_text(yaml.safe_dump({"services": {"auth-service": {"image": "x", "ports": ports}}}))
    return path


@pytest.mark.parametrize("entry", MUTATIONS, ids=[str(m) for m in MUTATIONS])
def test_every_other_form_is_a_violation(tmp_path, entry):
    path = _write_compose(tmp_path / "docker-compose.mutation.yml", ["127.0.0.1:8001:8001", entry])
    assert len(violations([path])) == 1


def test_port_range_covering_8001_in_an_extra_file_is_a_violation(tmp_path):
    good = _write_compose(tmp_path / "docker-compose.yml", ["127.0.0.1:8001:8001", "172.17.0.1:8001:8001"])
    extra = _write_compose(tmp_path / "docker-compose.extra.yml", ["8000-8002:8000-8002"])
    assert violations([good]) == []
    assert violations([good, extra]) == [("docker-compose.extra.yml", "auth-service", "")]


def test_allowed_forms_pass(tmp_path):
    path = _write_compose(tmp_path / "docker-compose.ok.yml", [
        "127.0.0.1:8001:8001", "172.17.0.1:8001:8001/tcp",
        {"target": 8001, "published": 8001, "host_ip": "127.0.0.1"}, "9000:9000", "8001",
    ])
    assert violations([path]) == []
