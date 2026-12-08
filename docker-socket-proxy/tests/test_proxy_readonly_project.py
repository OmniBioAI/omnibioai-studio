"""
Read-only view of the deployment's own compose project, end to end against a fake daemon.

The request lines below were recorded from the real callers (docker CLI 29.6.2 for Control
Center, TES and Workbench; raw HTTP for the launcher) through this proxy against a staging
daemon, and are replayed here exactly.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import proxy  # noqa: E402
from policy import COMPOSE_PROJECT_LABEL, OWNER_LABEL  # noqa: E402

PROJECT = "omnibioai-studio"
SECRET = "do-not-show-1234"

OWNED = {"Id": "a" * 64, "Name": "/proxy-live-tes-1", "Labels": {OWNER_LABEL: proxy.OWNER}}
IN_PROJECT = {"Id": "b" * 64, "Name": "/omnibioai-studio-opa-1",
              "Labels": {COMPOSE_PROJECT_LABEL: PROJECT, "com.docker.compose.service": "opa",
                         "org.opencontainers.image.revision": "abc123", "other.label": SECRET}}
LAUNCHER_IDE = {"Id": "c" * 64, "Name": "/omnibioai-jupyter",
                "Labels": {COMPOSE_PROJECT_LABEL: PROJECT, "com.docker.compose.service": "jupyter"}}
OTHER_PROJECT = {"Id": "d" * 64, "Name": "/elsewhere-web-1", "Labels": {COMPOSE_PROJECT_LABEL: "elsewhere"}}
DIRECT = {"Id": "e" * 64, "Name": "/omnibioai-full-mac-dev-v1", "Labels": {}}
ALL = [OWNED, IN_PROJECT, LAUNCHER_IDE, OTHER_PROJECT, DIRECT]


def _inspect_doc(c):
    return {"Id": c["Id"], "Name": c["Name"], "Created": "2026-12-07T00:00:00Z", "Image": "sha256:" + "1" * 64,
            "State": {"Status": "running", "Running": True, "StartedAt": "s", "FinishedAt": "f",
                      "Pid": 4242, "Health": {"Status": "healthy", "Log": [{"Output": SECRET}]}},
            "Config": {"Image": "img:1", "Env": [f"TOKEN={SECRET}"], "Cmd": [SECRET], "Entrypoint": [SECRET],
                       "Labels": c["Labels"]},
            "Mounts": [{"Source": f"/{SECRET}"}], "HostConfig": {"Binds": [f"/{SECRET}:/x"]},
            "NetworkSettings": {"Networks": {SECRET: {}}}, "Args": [SECRET]}


def _summary(c):
    return {"Id": c["Id"], "Names": [c["Name"]], "Image": "img:1", "ImageID": "sha256:" + "1" * 64,
            "Command": SECRET, "Created": 1700000000 + ALL.index(c), "Ports": [{"PrivatePort": 1}],
            "Labels": c["Labels"], "State": "running", "Status": "Up 1 hour", "SizeRw": 1,
            "HostConfig": {"NetworkMode": SECRET}, "NetworkSettings": {"Networks": {SECRET: {}}},
            "Mounts": [{"Source": f"/{SECRET}"}]}


def _matches(labels, filters):
    want = filters.get("label") or []
    want = [k for k, on in want.items() if on] if isinstance(want, dict) else want
    for item in want:
        key, _, value = item.partition("=")
        if key not in labels or (value and labels[key] != value):
            return False
    return True


class FakeDaemon:
    def __init__(self, list_error=None):
        self.requests = []
        self.list_error = list_error

    async def handle(self, reader, writer):
        _, line, headers = await proxy._read_headers(reader)
        await proxy._read_exact(reader, int(headers.get("content-length") or 0))
        method, target = line.split(" ")[:2]
        self.requests.append((method, target))
        path = proxy._strip_version_prefix(target.split("?", 1)[0])
        status, payload = 200, b"{}"
        if path == "/containers/json":
            raw = parse_qs(urlsplit(target).query).get("filters", ["{}"])[0]
            filters = json.loads(raw)
            forms = {isinstance(v, dict) for v in filters.values()}
            if self.list_error:
                status, payload = self.list_error
            elif len(forms) > 1:  # the daemon refuses a mix of map and list forms
                status, payload = 400, b'{"message":"invalid filter"}'
            else:
                payload = json.dumps([_summary(c) for c in ALL if _matches(c["Labels"], filters)]).encode()
        elif path.startswith("/containers/") and path.endswith("/json"):
            ref = path.split("/")[2]
            c = next((c for c in ALL if ref in (c["Id"], c["Name"].lstrip("/"))), None)
            status, payload = (200, json.dumps(_inspect_doc(c)).encode()) if c else (404, b'{"message":"No such container"}')
        reason = {200: "OK", 400: "Bad Request", 404: "Not Found"}.get(status, "X")
        writer.write(f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\n"
                     f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
        await writer.drain()
        writer.close()

    def forwarded(self):
        """Requests other than lookups and listings the proxy makes itself."""
        return [r for r in self.requests if not r[1].split("?")[0].endswith("/json")]


def _run(daemon, raw_requests, project=PROJECT):
    tmp = tempfile.mkdtemp(prefix="sp")
    upstream, listen = f"{tmp}/up.sock", f"{tmp}/p.sock"

    async def main():
        up = await asyncio.start_unix_server(daemon.handle, path=upstream)
        old = (proxy.UPSTREAM_SOCKET, proxy.PROJECT)
        proxy.UPSTREAM_SOCKET, proxy.PROJECT = upstream, project
        srv = await asyncio.start_unix_server(proxy.handle_client, path=listen)
        out = []
        try:
            for raw in raw_requests:
                r, w = await asyncio.open_unix_connection(listen)
                w.write(raw)
                await w.drain()
                data = await asyncio.wait_for(r.read(), 10)
                head, _, body = data.partition(b"\r\n\r\n")
                out.append((int(head.split(b" ")[1]), body))
                w.close()
        finally:
            proxy.UPSTREAM_SOCKET, proxy.PROJECT = old
            srv.close()
            up.close()
        return out

    try:
        return asyncio.run(main())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _req(method, target):
    return f"{method} {target} HTTP/1.1\r\nHost: docker\r\n\r\n".encode()


INSPECT_KEYS = {"Id", "Name", "Image", "Created", "State", "Config"}
LIST_KEYS = {"Id", "Names", "Image", "ImageID", "Created", "State", "Status", "Labels"}

# Recorded request lines (docker CLI 29.6.2 / launcher server.js), replayed verbatim.
CC_PS_JSON = "/v1.55/containers/json?size=1"
CC_PS_STOPPED = ("/v1.55/containers/json?all=1&filters=%7B%22status%22%3A%7B%22created%22%3Atrue%2C%22dead%22"
                 "%3Atrue%2C%22exited%22%3Atrue%2C%22paused%22%3Atrue%7D%7D")
CC_FRESHNESS = "/v1.55/containers/omnibioai-studio-opa-1/json"
LAUNCHER_STATUS = "/containers/omnibioai-jupyter/json"


def test_control_center_listing_shows_owned_and_project_containers_projected():
    daemon = FakeDaemon()
    [(status, body)] = _run(daemon, [_req("GET", CC_PS_JSON)])
    rows = json.loads(body)
    by_id = {r["Id"]: r for r in rows}
    assert status == 200 and set(by_id) == {OWNED["Id"], IN_PROJECT["Id"], LAUNCHER_IDE["Id"]}
    project_row = by_id[IN_PROJECT["Id"]]
    assert set(project_row) == LIST_KEYS
    assert project_row["Labels"] == {COMPOSE_PROJECT_LABEL: PROJECT, "com.docker.compose.service": "opa",
                                     "org.opencontainers.image.revision": "abc123"}
    # neither the other project's container nor the direct one is listed
    assert OTHER_PROJECT["Id"] not in by_id and DIRECT["Id"] not in by_id
    assert all(SECRET not in json.dumps(r) for r in rows if r["Id"] != OWNED["Id"])
    assert rows == sorted(rows, key=lambda r: r["Created"], reverse=True)


def test_control_center_stopped_count_query_keeps_the_filter_form():
    daemon = FakeDaemon()
    [(status, body)] = _run(daemon, [_req("GET", CC_PS_STOPPED)])
    assert status == 200 and isinstance(json.loads(body), list)
    sent = [json.loads(parse_qs(urlsplit(t).query)["filters"][0]) for m, t in daemon.requests if "/containers/json" in t]
    assert len(sent) == 2 and all(isinstance(f["label"], dict) and "created" in f["status"] for f in sent)


@pytest.mark.parametrize("target", [CC_FRESHNESS, LAUNCHER_STATUS])
def test_project_container_inspect_is_a_projection(target):
    daemon = FakeDaemon()
    [(status, body)] = _run(daemon, [_req("GET", target)])
    doc = json.loads(body)
    # an IDE container's projection also carries its GPU requests (test_proxy_ide_lifecycle.py)
    host = doc.pop("HostConfig", {"DeviceRequests": []}) if target == LAUNCHER_STATUS else {"DeviceRequests": []}
    assert status == 200 and set(doc) == INSPECT_KEYS and host == {"DeviceRequests": []}
    assert doc["Image"].startswith("sha256:") and doc["State"] == {
        "Status": "running", "Running": True, "StartedAt": "s", "FinishedAt": "f", "Health": {"Status": "healthy"}}
    assert set(doc["Config"]) == {"Image", "Labels"}
    assert SECRET not in body.decode()
    assert daemon.forwarded() == [] and len(daemon.requests) == 1  # answered from the lookup


@pytest.mark.parametrize("method,template", [
    ("GET", "/v1.55/containers/{c}/logs?stderr=1&stdout=1"), ("POST", "/containers/{c}/start"),
    ("POST", "/containers/{c}/stop"), ("POST", "/v1.55/containers/{c}/stop?t=10"),
    ("POST", "/v1.55/containers/{c}/kill"), ("POST", "/v1.55/containers/{c}/wait?condition=next-exit"),
    ("POST", "/v1.55/containers/{c}/attach?stream=1"), ("DELETE", "/v1.55/containers/{c}?force=1"),
    ("POST", "/v1.55/containers/{c}/exec"),
])
# (the launcher IDE containers are covered in test_proxy_ide_lifecycle.py)
@pytest.mark.parametrize("name", ["omnibioai-studio-opa-1", "b" * 64])
def test_everything_but_inspect_on_project_containers_is_denied(method, template, name):
    daemon = FakeDaemon()
    [(status, _)] = _run(daemon, [_req(method, template.format(c=name))])
    assert status in (403, 404) and daemon.forwarded() == []


@pytest.mark.parametrize("name", ["elsewhere-web-1", "omnibioai-full-mac-dev-v1", "missing-1"])
def test_other_unowned_containers_stay_invisible(name):
    daemon = FakeDaemon()
    [(status, body)] = _run(daemon, [_req("GET", f"/v1.55/containers/{name}/json")])
    assert status == 404 and SECRET not in body.decode()


def test_owned_containers_keep_full_access_redacted_and_by_id():
    daemon = FakeDaemon()
    results = _run(daemon, [_req("GET", "/v1.55/containers/proxy-live-tes-1/json"),
                            _req("POST", "/v1.55/containers/proxy-live-tes-1/stop?t=10")])
    (s1, body), (s2, _) = results
    assert s1 == 200 and json.loads(body)["Config"]["Env"] == [] and "Mounts" in json.loads(body)
    assert s2 == 200 and ("POST", f"/v1.55/containers/{OWNED['Id']}/stop?t=10") in daemon.requests


def test_view_disabled_without_a_configured_project():
    daemon = FakeDaemon()
    (s1, _), (s2, body) = _run(daemon, [_req("GET", CC_FRESHNESS), _req("GET", CC_PS_JSON)], project="")
    assert s1 == 404 and s2 == 200
    assert [r["Id"] for r in json.loads(body)] == [OWNED["Id"]]


def test_listing_limit_and_upstream_errors():
    (status, body), = _run(FakeDaemon(), [_req("GET", "/v1.55/containers/json?limit=1")])
    assert status == 200 and len(json.loads(body)) == 1
    (status, body), = _run(FakeDaemon(list_error=(400, b'{"message":"bad parameter"}')), [_req("GET", CC_PS_JSON)])
    assert status == 400 and json.loads(body)["message"] == "bad parameter"
    (status, _), = _run(FakeDaemon(list_error=(200, b"not json")), [_req("GET", CC_PS_JSON)])
    assert status == 502


def test_view_is_on_by_default_with_no_environment():
    """The live compose sets neither variable: the view must default to the Studio project."""
    import os
    import subprocess
    code = "import sys; sys.path.insert(0, sys.argv[1]); import proxy; print(proxy.PROJECT, proxy.OWNER)"
    env = {k: v for k, v in os.environ.items()
           if k not in ("PROXY_READONLY_COMPOSE_PROJECT", "PROXY_OWNER_LABEL_VALUE")}
    out = subprocess.run([sys.executable, "-I", "-c", code, str(Path(proxy.__file__).parent)],
                         env=env, capture_output=True, text=True, check=True).stdout.split()
    assert out == ["omnibioai-studio", "omnibioai-studio-docker-socket-proxy"]


def _filters_target(filters):
    from urllib.parse import quote
    return "/v1.55/containers/json?all=1&filters=" + quote(json.dumps(filters))


@pytest.mark.parametrize("filters", [
    {"status": ["running"]}, {"status": {"exited": True}}, {"name": ["omnibioai"]}, {"id": ["b"]},
    {"before": ["omnibioai-studio-opa-1"]}, {"since": ["omnibioai-studio-opa-1"]},
    {"label": ["com.docker.compose.service=opa"]}, {"label": {"com.docker.compose.service": True}},
    {"label": ["org.opencontainers.image.revision=abc123"]},
])
def test_project_listing_accepts_only_answerable_filters(filters):
    daemon = FakeDaemon()
    [(status, _)] = _run(daemon, [_req("GET", _filters_target(filters))])
    queried = [json.loads(parse_qs(urlsplit(t).query)["filters"][0]) for _, t in daemon.requests]
    assert status == 200 and any(f"{COMPOSE_PROJECT_LABEL}={PROJECT}" in f["label"] for f in queried)


@pytest.mark.parametrize("filters", [
    {"volume": ["data"]}, {"network": ["bridge"]}, {"publish": ["8080"]}, {"expose": ["80"]},
    {"ancestor": ["img:1"]}, {"health": ["healthy"]}, {"isolation": ["default"]}, {"is-task": ["true"]},
    {"exited": ["0"]}, {"label!": ["com.docker.compose.service=opa"]},
    {"label": ["maintainer"]}, {"label": ["owner-secret=x"]}, {"label": {"org.example.hidden=1": True}},
    {"status": ["running"], "volume": ["data"]}, {"label": ["com.docker.compose.service=opa", "hidden"]},
])
def test_project_listing_with_any_other_filter_returns_no_project_entries(filters):
    daemon = FakeDaemon()
    [(status, body)] = _run(daemon, [_req("GET", _filters_target(filters))])
    rows = json.loads(body)
    assert status == 200 and all(r["Id"] == OWNED["Id"] for r in rows)
    # the project listing is not even asked for; only the owned listing reaches the daemon
    queried = [t for _, t in daemon.requests]
    assert len(queried) == 1 and COMPOSE_PROJECT_LABEL not in queried[0]


def test_project_listing_with_unreadable_filters_returns_no_project_entries():
    daemon = FakeDaemon()
    [(status, body)] = _run(daemon, [_req("GET", "/v1.55/containers/json?filters=not-json")])
    assert status == 200 and all(r["Id"] == OWNED["Id"] for r in json.loads(body))
