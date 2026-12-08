"""
proxy.py -- I/O layer for the #265 docker-socket-proxy.

Listens on a unix socket (PROXY_LISTEN_SOCKET). For each client
connection: reads one HTTP request's request-line + headers (and, for
POST /containers/create, its full JSON body -- needed to evaluate the
request), asks policy.evaluate_request() whether it's allowed, and:
  - if denied: writes back a synthetic 403 JSON response, closes the
    connection. Nothing ever reaches the real daemon.
  - if allowed: opens a connection to the real docker.sock
    (DOCKER_SOCK_PATH), forwards the already-buffered request bytes,
    then relays the response back to the client with correct HTTP
    framing (Content-Length / chunked / 101-Switching-Protocols hijack
    / close-delimited) and CLOSES the connection once that one
    request/response (or hijacked stream) completes.

Deliberately does not support keep-alive/connection reuse across
multiple logical requests on one client connection: each request gets
its own fresh upstream connection and its own independent policy
decision, so there is no way for one allowed request to smuggle a
second, unvalidated request through on a persistent connection. The
`docker` CLI (Go's net/http, like any HTTP/1.1 client) transparently
opens a new connection when a previous one is closed -- this costs a
unix-socket connect() per API call, negligible for this use case, in
exchange for that being a provable, not just believed, property.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Dict, Optional, Tuple

from policy import (
    CreatePolicy,
    _strip_version_prefix,
    evaluate_request,
    IDE_OPERATIONS,
    container_operation,
    framing_error,
    ide_gpu_fields,
    in_project,
    is_ide_container,
    is_owned,
    label_create_body,
    owned_container_id,
    project_inspect,
    project_list_entry,
    project_filters_allowed,
    project_list_path,
    redact_inspect,
    scope_list_path,
)

logging.basicConfig(
    level=os.environ.get("PROXY_LOG_LEVEL", "INFO"),
    format="%(asctime)s proxy %(levelname)s %(message)s",
)
log = logging.getLogger("docker-socket-proxy")

LISTEN_SOCKET = os.environ.get("PROXY_LISTEN_SOCKET", "/var/run/docker-proxy.sock")
UPSTREAM_SOCKET = os.environ.get("DOCKER_SOCK_PATH", "/var/run/docker-real.sock")

_ALLOWED_BIND_PREFIXES = tuple(
    p for p in os.environ.get("PROXY_ALLOWED_BIND_PREFIXES", "").split(",") if p
)
# #54: separate, exact-match allowlist for named-volume Binds sources --
# see policy.py's _is_allowed_named_volume for why this is deliberately
# not folded into PROXY_ALLOWED_BIND_PREFIXES.
_ALLOWED_NAMED_VOLUMES = tuple(
    v for v in os.environ.get("PROXY_ALLOWED_NAMED_VOLUMES", "").split(",") if v
)
# Shared input data containers may read but never write: binds under these
# prefixes are allowed and rewritten to read-only (policy.py).
_READONLY_BIND_PREFIXES = tuple(
    p for p in os.environ.get("PROXY_READONLY_BIND_PREFIXES", "").split(",") if p
)
# Containers created through this proxy carry org.omnibioai.owner=<this value>
# (policy.OWNER_LABEL); only those can be inspected, followed, stopped,
# killed, waited on, attached to or removed through it, and listings show
# only them.
OWNER = os.environ.get("PROXY_OWNER_LABEL_VALUE", "omnibioai-studio-docker-socket-proxy")
# Containers of this compose project (exact com.docker.compose.project match) are visible
# read-only: listed and inspected as a fixed projection (policy.project_inspect), nothing else.
# Empty disables the view.
# Read-only view of this compose project's containers; set to an empty value to turn it off.
PROJECT = os.environ.get("PROXY_READONLY_COMPOSE_PROJECT", "omnibioai-studio")
# Compose services of PROJECT the launcher may start, stop and restart (exact service-label match);
# set to an empty value to turn it off.
IDE_SERVICES = frozenset(
    s.strip() for s in os.environ.get("PROXY_IDE_SERVICES", "jupyter,rstudio,vscode").split(",") if s.strip())
_VERSION_PREFIX = re.compile(r"^/v[0-9]+\.[0-9]+")
_INSPECT_PATH = re.compile(r"^/containers/[^/]+/json$")

_POLICY = CreatePolicy(
    allowed_bind_prefixes=_ALLOWED_BIND_PREFIXES,
    allowed_named_volumes=_ALLOWED_NAMED_VOLUMES,
    readonly_bind_prefixes=_READONLY_BIND_PREFIXES,
)


# ---------------------------------------------------------------------------
# Minimal HTTP/1.1 message-prefix reading (request line + headers)
# ---------------------------------------------------------------------------

async def _read_headers(reader: asyncio.StreamReader) -> Tuple[bytes, str, Dict[str, str]]:
    """Reads bytes up to and including the blank line that ends HTTP
    headers. Returns (raw_bytes_incl_terminator, first_line, headers)."""
    raw = await reader.readuntil(b"\r\n\r\n")
    text = raw.decode("iso-8859-1")
    lines = text.split("\r\n")
    first_line = lines[0]
    headers: Dict[str, str] = {}
    for line in lines[1:]:
        if not line:
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return raw, first_line, headers


async def _read_exact(reader: asyncio.StreamReader, n: int) -> bytes:
    if n <= 0:
        return b""
    return await reader.readexactly(n)


def _with_content_length(raw_headers: bytes, length: int) -> bytes:
    """raw_headers with its Content-Length set to length (the body the
    policy rewrote has a different size from the one the client sent)."""
    lines = raw_headers.decode("iso-8859-1").split("\r\n")
    out = [lines[0]] + [
        f"Content-Length: {length}" if line.lower().startswith("content-length:") else line
        for line in lines[1:]
    ]
    return "\r\n".join(out).encode("iso-8859-1")


def _not_found_response(container: str) -> bytes:
    """What the daemon answers for a missing container; also used for one
    this proxy did not create, so the two cases look the same."""
    body = json.dumps({"message": f"No such container: {container}"}).encode()
    return (
        b"HTTP/1.1 404 Not Found\r\n"
        b"Content-Type: application/json\r\n"
        b"Connection: close\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\n"
        b"\r\n" + body
    )


def _with_request_target(raw_headers: bytes, target: str) -> bytes:
    """raw_headers with the request line's target replaced."""
    text = raw_headers.decode("iso-8859-1")
    first, _, rest = text.partition("\r\n")
    method, _, tail = first.partition(" ")
    version = tail.rsplit(" ", 1)[-1]
    return f"{method} {target} {version}\r\n{rest}".encode("iso-8859-1")


async def _read_body(reader: asyncio.StreamReader, headers: Dict[str, str]) -> bytes:
    """One HTTP message body (Content-Length, chunked, or close-delimited)."""
    length = _int_header(headers, "content-length")
    if length is not None:
        return await _read_exact(reader, length)
    if "chunked" in headers.get("transfer-encoding", "").lower():
        out = b""
        while True:
            size = int((await reader.readline()).split(b";", 1)[0].strip() or b"0", 16)
            if size == 0:
                while (await reader.readline()) not in (b"\r\n", b"\n", b""):
                    pass
                return out
            out += await _read_exact(reader, size)
            await _read_exact(reader, 2)
    return await reader.read()


async def _upstream_get_json(target: str):
    """(status, parsed JSON or None) of a GET to the daemon; (None, None) if unreachable."""
    writer = None
    try:
        reader, writer = await asyncio.open_unix_connection(UPSTREAM_SOCKET)
        writer.write(f"GET {target} HTTP/1.1\r\nHost: docker\r\nConnection: close\r\n\r\n".encode("iso-8859-1"))
        await writer.drain()
        _, status_line, headers = await _read_headers(reader)
        body = await _read_body(reader, headers)
        try:
            doc = json.loads(body)
        except ValueError:
            doc = None
        return _status_code(status_line), doc
    except (OSError, asyncio.IncompleteReadError):
        return None, None
    finally:
        if writer is not None:
            writer.close()


async def _inspect_container(version_prefix: str, container: str) -> Optional[dict]:
    """The daemon's inspect document for the container, if it exists and carries a full Id;
    None otherwise (missing, unreachable or unreadable)."""
    status, doc = await _upstream_get_json(f"{version_prefix}/containers/{container}/json")
    if status != 200 or not isinstance(doc, dict):
        return None
    cid = doc.get("Id")
    return doc if isinstance(cid, str) and re.fullmatch(r"[0-9a-f]{64}", cid) else None


def _json_response(status: int, reason_phrase: str, obj) -> bytes:
    body = json.dumps(obj).encode()
    return (
        f"HTTP/1.1 {status} {reason_phrase}\r\n".encode()
        + b"Content-Type: application/json\r\n"
        b"Connection: close\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\n"
        b"\r\n" + body
    )


async def _merged_listing(path: str) -> bytes:
    """GET /containers/json answer: containers this proxy created, plus a read-only
    projection of the configured compose project's other containers."""
    owned_status, owned = await _upstream_get_json(scope_list_path(path, OWNER))
    if project_filters_allowed(path):
        proj_status, proj = await _upstream_get_json(project_list_path(path, PROJECT))
    else:
        proj_status, proj = 200, []
    for status, doc in ((owned_status, owned), (proj_status, proj)):
        if status != 200:
            if status is not None and isinstance(doc, dict) and isinstance(doc.get("message"), str):
                return _json_response(status, "Error", {"message": doc["message"]})
            return _error_response(502, "Bad Gateway", "container listing could not be read")
        if not isinstance(doc, list):
            return _error_response(502, "Bad Gateway", "container listing could not be read")
    seen = {e.get("Id") for e in owned if isinstance(e, dict)}
    merged = [e for e in owned if isinstance(e, dict)] + [
        project_list_entry(e) for e in proj
        if isinstance(e, dict) and e.get("Id") not in seen and not is_owned({"Config": {"Labels": e.get("Labels")}}, OWNER)
    ]
    merged.sort(key=lambda e: e.get("Created") or 0, reverse=True)
    from urllib.parse import parse_qs
    limit = parse_qs(path.partition("?")[2]).get("limit", [""])[0]
    if limit.isdigit() and int(limit) > 0:
        merged = merged[: int(limit)]
    return _json_response(200, "OK", merged)


async def _relay_redacted_inspect(upstream_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
    """Relays a container inspect response with Config.Env removed."""
    raw_headers, status_line, headers = await _read_headers(upstream_reader)
    body = await _read_body(upstream_reader, headers)
    if _status_code(status_line) == 200:
        try:
            body = redact_inspect(body)
        except ValueError:
            # Fail closed: never relay an inspect answer that could not be redacted.
            log.warning("container inspect response could not be redacted; answering 502")
            client_writer.write(_error_response(502, "Bad Gateway", "container inspect response could not be read"))
            await client_writer.drain()
            return
    lines = [line for line in raw_headers.decode("iso-8859-1").split("\r\n")[1:]
             if line and not line.lower().startswith(("content-length:", "transfer-encoding:", "connection:"))]
    head = "\r\n".join([status_line, *lines, f"Content-Length: {len(body)}", "Connection: close", "", ""])
    client_writer.write(head.encode("iso-8859-1") + body)
    await client_writer.drain()


def _error_response(status: int, reason_phrase: str, message: str) -> bytes:
    body = json.dumps({"message": f"docker-socket-proxy: {message}"}).encode()
    return (
        f"HTTP/1.1 {status} {reason_phrase}\r\n".encode()
        + b"Content-Type: application/json\r\n"
        b"Connection: close\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\n"
        b"\r\n" + body
    )


def _deny_response(reason: str) -> bytes:
    body = json.dumps({"message": f"docker-socket-proxy: denied -- {reason}"}).encode()
    return (
        b"HTTP/1.1 403 Forbidden\r\n"
        b"Content-Type: application/json\r\n"
        b"Connection: close\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\n"
        b"\r\n" + body
    )


def _force_connection_close(raw_headers: bytes) -> bytes:
    """Rewrites a raw HTTP status-line+headers block (as returned by
    _read_headers -- always ending in the blank-line terminator) so its
    `Connection` header reads exactly `close`, overriding whatever the
    upstream response actually sent -- including sending none at all,
    HTTP/1.1's default-persistent case. See _relay_response()'s call
    site for why every non-101 response must carry this."""
    text = raw_headers.decode("iso-8859-1")
    lines = text.split("\r\n")
    status_line = lines[0]
    kept = [
        line for line in lines[1:]
        if line and not line.lower().startswith("connection:")
    ]
    kept.append("Connection: close")
    rebuilt = "\r\n".join([status_line, *kept, "", ""])
    return rebuilt.encode("iso-8859-1")


# ---------------------------------------------------------------------------
# Response relaying with correct HTTP framing
# ---------------------------------------------------------------------------

async def _relay_response(
    upstream_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    upstream_writer: asyncio.StreamWriter,
    client_reader: asyncio.StreamReader,
) -> None:
    """Reads exactly one HTTP response from upstream, writes it to the
    client with correct framing, then closes both sides -- UNLESS the
    response is 101 Switching Protocols, in which case it becomes a raw
    bidirectional relay (docker attach/logs-follow-style hijack) until
    either side closes."""
    try:
        raw_headers, status_line, headers = await _read_headers(upstream_reader)
    except (asyncio.IncompleteReadError, ConnectionError):
        return

    status_code = _status_code(status_line)

    if status_code != 101:
        # handle_client() is strictly one request per connection -- it
        # always closes both sides once this response completes (see
        # its docstring). The real daemon's own responses (e.g.
        # /_ping) are plain HTTP/1.1 and default to persistent when
        # they don't say otherwise, which is exactly what they usually
        # don't say. Relaying that verbatim let an HTTP/1.1 client's
        # connection pool (Go's net/http, used by the `docker` CLI and
        # Docker SDKs; Python's `requests` Session; etc.) believe the
        # socket was reusable and race its next request against this
        # proxy already having torn the connection down -- observed as
        # intermittent "connection reset by peer" / "broken pipe" /
        # "server closed idle connection" failures on otherwise-
        # legitimate traffic, not just adversarial requests. Forcing
        # `Connection: close` here removes any basis for that
        # assumption. Left untouched for 101 Switching Protocols below:
        # its `Connection: Upgrade` is part of the hijack handshake
        # itself, not a keep-alive signal.
        raw_headers = _force_connection_close(raw_headers)

    client_writer.write(raw_headers)
    await client_writer.drain()

    if status_code == 101:
        # Hijacked stream (attach/exec-style raw duplex). No more HTTP
        # framing on this connection -- relay raw bytes both ways.
        await _bidirectional_relay(client_reader, client_writer, upstream_reader, upstream_writer)
        return

    content_length = _int_header(headers, "content-length")
    transfer_encoding = headers.get("transfer-encoding", "").lower()

    if content_length is not None:
        body = await _read_exact(upstream_reader, content_length)
        client_writer.write(body)
        await client_writer.drain()
    elif "chunked" in transfer_encoding:
        await _relay_chunked(upstream_reader, client_writer)
    else:
        # Close-delimited: relay until upstream closes.
        while True:
            chunk = await upstream_reader.read(65536)
            if not chunk:
                break
            client_writer.write(chunk)
            await client_writer.drain()


async def _relay_chunked(upstream_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
    while True:
        size_line = await upstream_reader.readline()
        client_writer.write(size_line)
        size_str = size_line.split(b";", 1)[0].strip()
        try:
            size = int(size_str, 16)
        except ValueError:
            break
        if size == 0:
            # Terminal chunk. Optional trailer header lines follow,
            # terminated by a blank line -- readline() already consumed
            # only up to "0\r\n", so read line-by-line (not a fixed
            # byte pattern) until that blank line, which correctly
            # handles both the common no-trailers case (blank line
            # immediately) and the rarer case of real trailer headers.
            while True:
                trailer_line = await upstream_reader.readline()
                client_writer.write(trailer_line)
                if trailer_line in (b"\r\n", b"\n", b""):
                    break
            await client_writer.drain()
            break
        data = await _read_exact(upstream_reader, size)
        crlf = await _read_exact(upstream_reader, 2)  # trailing \r\n after chunk data
        client_writer.write(data + crlf)
        await client_writer.drain()


async def _bidirectional_relay(
    a_reader: asyncio.StreamReader, a_writer: asyncio.StreamWriter,
    b_reader: asyncio.StreamReader, b_writer: asyncio.StreamWriter,
) -> None:
    async def pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            while True:
                chunk = await reader.read(65536)
                if not chunk:
                    break
                writer.write(chunk)
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            try:
                writer.write_eof()
            except Exception:
                pass

    await asyncio.gather(
        pump(a_reader, b_writer),
        pump(b_reader, a_writer),
        return_exceptions=True,
    )


def _status_code(status_line: str) -> Optional[int]:
    m = re.match(r"HTTP/\d\.\d\s+(\d+)", status_line)
    return int(m.group(1)) if m else None


def _int_header(headers: Dict[str, str], name: str) -> Optional[int]:
    v = headers.get(name)
    if v is None:
        return None
    try:
        return int(v)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Connection handling
# ---------------------------------------------------------------------------

async def handle_client(client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
    upstream_writer: Optional[asyncio.StreamWriter] = None
    try:
        try:
            raw_headers, request_line, headers = await _read_headers(client_reader)
        except (asyncio.IncompleteReadError, ConnectionError):
            return

        parts = request_line.split(" ")
        if len(parts) < 2:
            client_writer.write(_deny_response("malformed request line"))
            await client_writer.drain()
            return
        method, path = parts[0], parts[1]

        problem = framing_error(raw_headers)
        if problem:
            log.warning("DENY %s %s -- %s", method, path, problem)
            client_writer.write(_error_response(400, "Bad Request", f"denied -- {problem}"))
            await client_writer.drain()
            return

        content_length = _int_header(headers, "content-length") or 0
        try:
            body = await _read_exact(client_reader, content_length)
        except (asyncio.IncompleteReadError, ConnectionError):
            return

        decision = evaluate_request(method, path, body, _POLICY)
        if not decision.allowed:
            log.warning("DENY %s %s -- %s", method, path, decision.reason)
            client_writer.write(_deny_response(decision.reason))
            await client_writer.drain()
            return

        bare = _strip_version_prefix(path.split("?", 1)[0])
        m = _VERSION_PREFIX.match(path)
        version_prefix = m.group(0) if m else ""
        container = owned_container_id(method, path)
        if container is not None:
            doc = await _inspect_container(version_prefix, container)
            labels = ((doc or {}).get("Config") or {}).get("Labels")
            ide = doc is not None and not is_owned(doc, OWNER) and is_ide_container(labels, PROJECT, IDE_SERVICES)
            if ide and method.upper() == "POST" and container_operation(path) in IDE_OPERATIONS:
                # Launcher: start / stop / restart a workspace IDE container, forwarded by the checked Id.
                # These calls take only query parameters; a request body is refused.
                if body:
                    log.warning("DENY %s %s -- request body not allowed", method, path)
                    client_writer.write(_deny_response("request body not allowed on this call"))
                    await client_writer.drain()
                    return
                path = path.replace(f"/containers/{container}", f"/containers/{doc['Id']}", 1)
                raw_headers = _with_request_target(raw_headers, path)
            elif ide and method.upper() == "GET" and _INSPECT_PATH.match(bare):
                log.info("ALLOW %s %s (read-only projection + GPU requests)", method, path)
                client_writer.write(_json_response(200, "OK", {**project_inspect(doc), **ide_gpu_fields(doc)}))
                await client_writer.drain()
                return
            elif doc is not None and is_owned(doc, OWNER) and container_operation(path) != "restart":
                # Forward by the Id that was checked, so a name re-used by another
                # container between the check and the call cannot redirect it.
                path = path.replace(f"/containers/{container}", f"/containers/{doc['Id']}", 1)
                raw_headers = _with_request_target(raw_headers, path)
            elif doc is not None and in_project(labels, PROJECT) and method.upper() == "GET" and _INSPECT_PATH.match(bare):
                # Read-only view of this deployment's own compose project, answered from the lookup.
                log.info("ALLOW %s %s (read-only projection)", method, path)
                client_writer.write(_json_response(200, "OK", project_inspect(doc)))
                await client_writer.drain()
                return
            else:
                log.warning("DENY %s %s -- not a container this proxy manages (or missing)", method, path)
                client_writer.write(_not_found_response(container))
                await client_writer.drain()
                return

        if decision.body is not None:
            body = decision.body
        if method.upper() == "POST" and bare == "/containers/create":
            body = label_create_body(body, OWNER)
        if body or decision.body is not None:
            raw_headers = _with_content_length(raw_headers, len(body))
        if method.upper() == "GET" and bare == "/containers/json":
            if PROJECT:
                log.info("ALLOW %s %s (owned + read-only project listing)", method, path)
                client_writer.write(await _merged_listing(path))
                await client_writer.drain()
                return
            path = scope_list_path(path, OWNER)
            raw_headers = _with_request_target(raw_headers, path)

        log.info("ALLOW %s %s", method, path)
        try:
            upstream_reader, upstream_writer = await asyncio.open_unix_connection(UPSTREAM_SOCKET)
        except OSError as e:
            client_writer.write(_deny_response(f"cannot reach real docker socket: {e}"))
            await client_writer.drain()
            return

        upstream_writer.write(raw_headers + body)
        await upstream_writer.drain()

        if method.upper() == "GET" and _INSPECT_PATH.match(bare):
            await _relay_redacted_inspect(upstream_reader, client_writer)
        else:
            await _relay_response(upstream_reader, client_writer, upstream_writer, client_reader)

    except (ConnectionError, asyncio.IncompleteReadError):
        pass
    finally:
        for w in (upstream_writer, client_writer):
            if w is not None:
                try:
                    w.close()
                except Exception:
                    pass


async def main() -> None:
    if os.path.exists(LISTEN_SOCKET):
        os.remove(LISTEN_SOCKET)
    server = await asyncio.start_unix_server(handle_client, path=LISTEN_SOCKET)
    os.chmod(LISTEN_SOCKET, 0o666)
    log.info("docker-socket-proxy listening on %s -> %s", LISTEN_SOCKET, UPSTREAM_SOCKET)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
