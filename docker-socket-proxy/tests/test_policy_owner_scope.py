"""Container ownership scoping: label on create, per-container endpoints limited to owned containers,
listing filtered, Config.Env never returned. Production-named containers are not owned."""
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from policy import OWNER_LABEL, is_owned, label_create_body, owned_container_id, redact_inspect, scope_list_path  # noqa: E402

OWNER = "omnibioai-studio-docker-socket-proxy"


def test_per_container_endpoints_need_ownership():
    for method, path in [("GET", "/v1.43/containers/omnibioai-studio-workbench-1/json"),
                         ("GET", "/containers/abc/logs?follow=1"), ("POST", "/containers/abc/start"),
                         ("POST", "/containers/abc/stop"), ("POST", "/containers/abc/kill"),
                         ("POST", "/containers/abc/wait?condition=removed"), ("POST", "/containers/abc/attach"),
                         ("DELETE", "/containers/abc?force=1")]:
        assert owned_container_id(method, path) is not None, (method, path)
    assert owned_container_id("GET", "/v1.43/containers/omnibioai-studio-workbench-1/json") == "omnibioai-studio-workbench-1"


def test_other_requests_need_no_lookup():
    for method, path in [("GET", "/containers/json"), ("POST", "/containers/create"), ("GET", "/_ping"),
                         ("GET", "/images/json"), ("GET", "/containers/abc")]:
        assert owned_container_id(method, path) is None, (method, path)


def test_is_owned_only_with_this_owner():
    assert is_owned({"Config": {"Labels": {OWNER_LABEL: OWNER}}}, OWNER)
    for doc in [{"Config": {"Labels": {}}}, {"Config": {"Labels": {OWNER_LABEL: "other"}}}, {"Config": {}}, {}, None,
                {"Name": "/omnibioai-studio-auth-1", "Config": {"Labels": {"com.docker.compose.project": "omnibioai-studio"}}}]:
        assert not is_owned(doc, OWNER)


def test_create_gets_the_owner_label_and_a_client_value_is_overwritten():
    body = json.loads(label_create_body(json.dumps({"Image": "x", "Labels": {OWNER_LABEL: "spoof", "a": "b"}}).encode(), OWNER))
    assert body["Labels"] == {OWNER_LABEL: OWNER, "a": "b"}
    assert json.loads(label_create_body(b'{"Image": "x"}', OWNER))["Labels"] == {OWNER_LABEL: OWNER}


def _filters(path):
    return json.loads(parse_qs(urlsplit(path).query)["filters"][0])


def test_listing_is_filtered_to_owned_containers():
    assert _filters(scope_list_path("/v1.43/containers/json?all=1", OWNER))["label"] == [f"{OWNER_LABEL}={OWNER}"]
    f = _filters(scope_list_path('/containers/json?filters={"name":["nxf"],"label":["x=1"]}', OWNER))
    assert f["name"] == ["nxf"] and f["label"] == ["x=1", f"{OWNER_LABEL}={OWNER}"]
    assert parse_qs(urlsplit(scope_list_path("/containers/json?all=1", OWNER)).query)["all"] == ["1"]


def test_inspect_never_returns_env():
    raw = json.dumps({"Config": {"Env": ["SECRET=1"], "Labels": {}}, "State": {"Running": True}}).encode()
    doc = json.loads(redact_inspect(raw))
    assert doc["Config"]["Env"] == [] and doc["State"] == {"Running": True}
    assert redact_inspect(b"not json") == b"not json"
