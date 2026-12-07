"""
End-to-end tests for container ownership scoping in proxy.py, against a fake
upstream daemon on a unix socket (no real Docker needed).

The proxy labels every container it creates, only lets per-container calls
(inspect, logs, start, stop, kill, wait, attach, remove) reach containers
carrying its label, filters listings to them, and never returns Config.Env.
A container it did not create (e.g. a production service container) looks
exactly like a missing one: 404 "No such container", and the request never
reaches the daemon.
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
from policy import OWNER_LABEL  # noqa: E402

@pytest.fixture(autouse=True)
def _project_view_off(monkeypatch):
    """These tests cover owner scoping alone; test_proxy_readonly_project.py covers the
    read-only compose-project view, which is on by default."""
    monkeypatch.setattr(proxy, "PROJECT", "")


OWNED = "nxf-task-1"
PRODUCTION = "omnibioai-studio-workbench-1"
OWNED_ID = "a" * 64
PRODUCTION_ID = "b" * 64


class FakeDaemon:
    """Answers inspect for two containers and records every request it receives."""

    def __init__(self, chunked_inspect: bool = False):
        self.requests: list = []
        self.after_lookup = None
        self.chunked_inspect = chunked_inspect
        self.containers = {
            OWNED: {"Id": OWNED_ID, "Name": f"/{OWNED}", "Config": {"Env": ["TOKEN=owned-secret"],
                                                    "Labels": {OWNER_LABEL: proxy.OWNER}},
                    "State": {"Running": True, "ExitCode": 0}},
            PRODUCTION: {"Id": PRODUCTION_ID, "Name": f"/{PRODUCTION}", "Config": {"Env": ["DJANGO_SECRET_KEY=prod-secret"],
                                                              "Labels": {"com.docker.compose.project": "omnibioai-studio"}},
                         "State": {"Running": True, "ExitCode": 0}},
        }

    async def handle(self, reader, writer):
        raw, line, headers = await proxy._read_headers(reader)
        body = await proxy._read_exact(reader, int(headers.get("content-length") or 0))
        method, target = line.split(" ")[:2]
        self.requests.append((method, target, body))
        path = proxy._strip_version_prefix(target.split("?", 1)[0])
        status, payload = 200, b"{}"
        if path.startswith("/containers/") and path.endswith("/json") and path != "/containers/json":
            ref = path.split("/")[2]
            doc = self.containers.get(ref) or next(
                (d for d in self.containers.values() if isinstance(d, dict) and d.get("Id") == ref), None)
            if isinstance(doc, str):  # a deliberately unreadable answer
                status, payload = 200, doc.encode()
            elif doc is None:
                status, payload = 404, b'{"message":"No such container"}'
            else:
                status, payload = 200, json.dumps(doc).encode()
            if self.after_lookup:
                self.after_lookup(self)
                self.after_lookup = None
            status, payload = (200, json.dumps(doc).encode()) if doc else (404, b'{"message":"No such container"}')
        elif path == "/containers/json":
            payload = b"[]"
        reason = {200: "OK", 404: "Not Found"}[status]
        if self.chunked_inspect and status == 200 and path.endswith("/json"):
            half = len(payload) // 2
            chunks = b"".join(f"{len(p):x}\r\n".encode() + p + b"\r\n" for p in (payload[:half], payload[half:]))
            writer.write(f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\n"
                         f"Transfer-Encoding: chunked\r\n\r\n".encode() + chunks + b"0\r\n\r\n")
        else:
            writer.write(f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\n"
                         f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
        await writer.drain()
        writer.close()



def _run(daemon: FakeDaemon, requests: list) -> list:
    """Sends each raw request to a fresh proxy connection; returns (status, body) per request."""
    tmp = tempfile.mkdtemp(prefix="sp")
    upstream, listen = f"{tmp}/up.sock", f"{tmp}/proxy.sock"

    async def main():
        up = await asyncio.start_unix_server(daemon.handle, path=upstream)
        old = proxy.UPSTREAM_SOCKET
        proxy.UPSTREAM_SOCKET = upstream
        srv = await asyncio.start_unix_server(proxy.handle_client, path=listen)
        out = []
        try:
            for raw in requests:
                reader, writer = await asyncio.open_unix_connection(listen)
                writer.write(raw)
                await writer.drain()
                data = await asyncio.wait_for(reader.read(), 10)
                head, _, body = data.partition(b"\r\n\r\n")
                status = int(head.split(b" ")[1])
                if b"transfer-encoding: chunked" in head.lower():
                    decoded, rest = b"", body
                    while True:
                        size_line, _, rest = rest.partition(b"\r\n")
                        size = int(size_line, 16)
                        if size == 0:
                            break
                        decoded, rest = decoded + rest[:size], rest[size + 2:]
                    body = decoded
                out.append((status, body))
                writer.close()
        finally:
            proxy.UPSTREAM_SOCKET = old
            srv.close()
            up.close()
        return out

    try:
        return asyncio.run(main())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _req(method: str, target: str, body: bytes = b"") -> bytes:
    head = f"{method} {target} HTTP/1.1\r\nHost: docker\r\n"
    if body:
        head += f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n"
    return head.encode() + b"\r\n" + body


LIFECYCLE = [("GET", "/v1.43/containers/{c}/json"), ("GET", "/v1.43/containers/{c}/logs?stdout=1"),
             ("POST", "/v1.43/containers/{c}/start"), ("POST", "/v1.43/containers/{c}/stop?t=10"),
             ("POST", "/v1.43/containers/{c}/kill"), ("POST", "/v1.43/containers/{c}/wait?condition=removed"),
             ("POST", "/v1.43/containers/{c}/attach?stream=1"), ("DELETE", "/v1.43/containers/{c}?force=1")]


@pytest.mark.parametrize("method,template", LIFECYCLE)
def test_production_container_is_not_found_and_never_reached(method, template):
    daemon = FakeDaemon()
    target = template.format(c=PRODUCTION)
    [(status, body)] = _run(daemon, [_req(method, target)])
    assert status == 404 and json.loads(body)["message"] == f"No such container: {PRODUCTION}"
    # only the proxy's own ownership lookup reached the daemon
    assert daemon.requests == [("GET", f"/v1.43/containers/{PRODUCTION}/json", b"")]
    assert b"prod-secret" not in body


@pytest.mark.parametrize("method,template", LIFECYCLE)
def test_owned_container_requests_are_forwarded(method, template):
    daemon = FakeDaemon()
    target = template.format(c=OWNED)
    [(status, _)] = _run(daemon, [_req(method, target)])
    assert status == 200
    assert daemon.requests[0] == ("GET", f"/v1.43/containers/{OWNED}/json", b"")
    # forwarded by the full Id that was checked, not by the name
    assert daemon.requests[-1][:2] == (method, template.format(c=OWNED_ID))


def test_missing_container_is_not_found():
    daemon = FakeDaemon()
    [(status, _)] = _run(daemon, [_req("DELETE", "/containers/gone?force=1")])
    assert status == 404 and len(daemon.requests) == 1


@pytest.mark.parametrize("chunked", [False, True])
def test_inspect_of_an_owned_container_never_returns_env(chunked):
    daemon = FakeDaemon(chunked_inspect=chunked)
    [(status, body)] = _run(daemon, [_req("GET", f"/v1.43/containers/{OWNED}/json")])
    doc = json.loads(body)
    assert status == 200 and doc["Config"]["Env"] == [] and b"owned-secret" not in body
    assert doc["State"]["Running"] is True and doc["Config"]["Labels"][OWNER_LABEL] == proxy.OWNER


def test_listing_is_filtered_to_owned_containers():
    daemon = FakeDaemon()
    [(status, _)] = _run(daemon, [_req("GET", '/v1.43/containers/json?all=1&filters={"name":["nxf"]}')])
    method, target, _ = daemon.requests[0]
    filters = json.loads(parse_qs(urlsplit(target).query)["filters"][0])
    assert status == 200 and filters == {"name": ["nxf"], "label": [f"{OWNER_LABEL}={proxy.OWNER}"]}
    assert parse_qs(urlsplit(target).query)["all"] == ["1"]


def test_create_is_labelled_and_a_client_label_is_overwritten():
    daemon = FakeDaemon()
    body = json.dumps({"Image": "alpine", "Labels": {OWNER_LABEL: "other"},
                       "HostConfig": {"NetworkMode": "none"}}).encode()
    [(status, _)] = _run(daemon, [_req("POST", "/v1.43/containers/create?name=nxf-1", body)])
    method, target, sent = daemon.requests[0]
    assert status == 200 and target == "/v1.43/containers/create?name=nxf-1"
    assert json.loads(sent)["Labels"] == {OWNER_LABEL: proxy.OWNER}


def test_create_rules_still_apply_before_labelling():
    daemon = FakeDaemon()
    body = json.dumps({"Image": "alpine", "HostConfig": {"NetworkMode": "some-named-network"}}).encode()
    [(status, _)] = _run(daemon, [_req("POST", "/containers/create", body)])
    assert status == 403 and daemon.requests == []


def test_exec_stays_denied_even_on_an_owned_container():
    daemon = FakeDaemon()
    [(status, _)] = _run(daemon, [_req("POST", f"/v1.43/containers/{OWNED}/exec", b'{"Cmd":["env"]}')])
    assert status == 403 and daemon.requests == []


def test_unreadable_lookup_fails_closed():
    daemon = FakeDaemon()
    daemon.containers[OWNED] = "not a document"
    [(status, _)] = _run(daemon, [_req("POST", f"/containers/{OWNED}/stop")])
    assert status == 404 and len(daemon.requests) == 1


def test_a_name_reused_after_the_check_cannot_redirect_the_call():
    """The name is re-pointed at a production container right after the ownership lookup; the
    forwarded stop still targets the Id that was checked."""
    daemon = FakeDaemon()

    def swap(d):
        d.containers[OWNED] = d.containers[PRODUCTION]
    daemon.after_lookup = swap
    [(status, _)] = _run(daemon, [_req("POST", f"/v1.43/containers/{OWNED}/stop")])
    assert status == 200
    assert daemon.requests[-1][:2] == ("POST", f"/v1.43/containers/{OWNED_ID}/stop")
    assert all(PRODUCTION not in t and PRODUCTION_ID not in t for _, t, _ in daemon.requests)


def test_an_unreadable_inspect_answer_is_a_502_not_relayed():
    daemon = FakeDaemon()
    real_handle = daemon.handle
    calls = {"n": 0}

    async def handle(reader, writer):
        calls["n"] += 1
        if calls["n"] == 2:  # the forwarded inspect (the first call is the ownership lookup)
            await proxy._read_headers(reader)
            body = b"TOKEN=owned-secret not json"
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
            await writer.drain()
            writer.close()
            return
        await real_handle(reader, writer)
    daemon.handle = handle
    [(status, body)] = _run(daemon, [_req("GET", f"/v1.43/containers/{OWNED}/json")])
    assert status == 502 and b"owned-secret" not in body


@pytest.mark.parametrize("headers", [
    "Transfer-Encoding: chunked\r\n",
    "Transfer-Encoding: identity\r\nContent-Length: 2\r\n",
    "Content-Length: 2\r\nContent-Length: 2\r\n",
    "Content-Length: 2, 2\r\n",
    "Content-Length: +2\r\n",
    "Content-Length: abc\r\n",
])
def test_ambiguous_request_framing_is_refused(headers):
    daemon = FakeDaemon()
    raw = f"POST /v1.43/containers/create HTTP/1.1\r\nHost: docker\r\n{headers}\r\n{{}}".encode()
    [(status, body)] = _run(daemon, [raw])
    assert status == 400 and b"denied" in body and daemon.requests == []


@pytest.mark.parametrize("labels", [{"com.docker.compose.project": "omnibioai-studio"},
                                    {"com.docker.compose.service": "workbench"},
                                    {"com.docker.compose.anything": ""}])
def test_create_with_compose_labels_is_refused(labels):
    daemon = FakeDaemon()
    body = json.dumps({"Image": "alpine", "Labels": labels, "HostConfig": {"NetworkMode": "none"}}).encode()
    [(status, resp)] = _run(daemon, [_req("POST", "/v1.43/containers/create?name=nxf-1", body)])
    assert status == 403 and b"com.docker.compose." in resp and daemon.requests == []
