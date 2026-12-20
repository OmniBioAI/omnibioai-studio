"""Static check: Ollama's host port 11434 is published only on loopback.

Purely static (no live services, no docker daemon) -- parses every
docker-compose*.yml in the repo root, same approach as
test_compose_auth_port_loopback.py.

Clients of Ollama:
- services on the Docker network (workbench, celery-worker, rag, dev-hub)
  use http://ollama:11434 -- no host port needed;
- tools on the host use http://localhost:11434 / 127.0.0.1:11434.

So the only host address allowed for 11434 in this repo is 127.0.0.1. These
compose files also ship in the installers (Docker Desktop, Mac/Windows dev),
where any other fixed address may not exist. A host-specific extra binding
belongs in a tenant-release overlay.
Every other form -- no host IP (0.0.0.0), ${HOST_IP}, a LAN/VPN/bridge address,
172.17.0.1, [::], long syntax without host_ip, or a port range covering 11434
-- fails.
"""
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILES = sorted(REPO_ROOT.glob("docker-compose*.yml"))
OLLAMA_PORT = 11434
# Loopback only; host-specific extras go in tenant-release overlays.
ALLOWED_HOST_IPS = {"127.0.0.1"}
FILES_PUBLISHING_OLLAMA = {
    "docker-compose.yml", "docker-compose.release.yml", "docker-compose-release.yml",
    "docker-compose.dgx-production.yml",
}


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
    if text.startswith("${"):  # ${HOST_IP:-0.0.0.0}:11434:11434 -- the variable holds a colon
        host_ip, _, rest = text.partition("}:")
        parts = [host_ip + "}"] + rest.split(":")
    elif text.startswith("["):  # [::]:11434:11434
        host_ip, _, rest = text[1:].partition("]:")
        parts = [host_ip] + rest.split(":")
    else:
        parts = text.split(":")
    if len(parts) == 3:
        return parts[0], parts[1]
    if len(parts) == 2:
        return "", parts[0]
    return None  # container port only: Docker picks a random host port


def _covers_ollama_port(published):
    low, _, high = published.partition("-")
    try:
        return int(low) <= OLLAMA_PORT <= int(high or low)
    except ValueError:
        return False  # an unresolved variable as the port: not 11434 as written


def ollama_port_bindings(paths):
    """(file, service, host_ip) for every published host port that is or covers 11434."""
    out = []
    for path in paths:
        with open(path) as f:
            data = yaml.load(f, Loader=_ComposeLoader) or {}
        for name, service in (data.get("services") or {}).items():
            for entry in (service or {}).get("ports") or []:
                bound = _published(entry)
                if bound and _covers_ollama_port(bound[1]):
                    out.append((Path(path).name, name, bound[0]))
    return out


def violations(paths):
    return [b for b in ollama_port_bindings(paths) if b[2] not in ALLOWED_HOST_IPS]


def test_compose_files_found():
    names = {p.name for p in COMPOSE_FILES}
    assert FILES_PUBLISHING_OLLAMA <= names


def test_no_compose_file_publishes_11434_beyond_loopback():
    assert violations(COMPOSE_FILES) == []


@pytest.mark.parametrize("file_name", sorted(FILES_PUBLISHING_OLLAMA))
def test_ollama_publishes_loopback_only(file_name):
    # Also guards the parser: if it stopped seeing the bindings, the
    # no-violation test above would pass vacuously.
    ips = {ip for f, svc, ip in ollama_port_bindings(COMPOSE_FILES) if f == file_name and svc == "ollama"}
    assert ips == ALLOWED_HOST_IPS


MUTATIONS = [
    "11434:11434",
    "11434:11434/tcp",
    "0.0.0.0:11434:11434",
    "${HOST_IP:-0.0.0.0}:11434:11434",
    "${HOST_IP}:11434:11434",
    "192.168.86.28:11434:11434",
    "100.121.140.108:11434:11434",
    "172.18.0.1:11434:11434",
    "172.17.0.1:11434:11434",
    "[::]:11434:11434",
    "11434:9000",
    {"target": 11434, "published": 11434},
    {"target": 11434, "published": "11434", "host_ip": "0.0.0.0"},
    "0.0.0.0:11433-11435:11433-11435",
]


def _write_compose(path, ports):
    path.write_text(yaml.safe_dump({"services": {"ollama": {"image": "x", "ports": ports}}}))
    return path


@pytest.mark.parametrize("entry", MUTATIONS, ids=[str(m) for m in MUTATIONS])
def test_every_other_form_is_a_violation(tmp_path, entry):
    path = _write_compose(tmp_path / "docker-compose.mutation.yml", ["127.0.0.1:11434:11434", entry])
    assert len(violations([path])) == 1


def test_port_range_covering_11434_in_an_extra_file_is_a_violation(tmp_path):
    good = _write_compose(tmp_path / "docker-compose.yml", ["127.0.0.1:11434:11434"])
    extra = _write_compose(tmp_path / "docker-compose.extra.yml", ["11433-11435:11433-11435"])
    assert violations([good]) == []
    assert violations([good, extra]) == [("docker-compose.extra.yml", "ollama", "")]


def test_allowed_forms_pass(tmp_path):
    path = _write_compose(tmp_path / "docker-compose.ok.yml", [
        "127.0.0.1:11434:11434", "127.0.0.1:11434:11434/tcp",
        {"target": 11434, "published": 11434, "host_ip": "127.0.0.1"}, "9000:9000", "11434",
    ])
    assert violations([path]) == []
