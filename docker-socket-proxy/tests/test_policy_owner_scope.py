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
    body = json.loads(label_create_body(json.dumps({"Image": "x", "Labels": {OWNER_LABEL: "other", "a": "b"}}).encode(), OWNER))
    assert body["Labels"] == {OWNER_LABEL: OWNER, "a": "b"}
    assert json.loads(label_create_body(b'{"Image": "x"}', OWNER))["Labels"] == {OWNER_LABEL: OWNER}


def _filters(path):
    return json.loads(parse_qs(urlsplit(path).query)["filters"][0])


def test_listing_is_filtered_to_owned_containers():
    assert _filters(scope_list_path("/v1.43/containers/json?all=1", OWNER))["label"] == [f"{OWNER_LABEL}={OWNER}"]
    f = _filters(scope_list_path('/containers/json?filters={"name":["nxf"],"label":["x=1"]}', OWNER))
    assert f["name"] == ["nxf"] and f["label"] == ["x=1", f"{OWNER_LABEL}={OWNER}"]
    assert parse_qs(urlsplit(scope_list_path("/containers/json?all=1", OWNER)).query)["all"] == ["1"]


def test_listing_filter_keeps_the_callers_filter_form():
    """The docker CLI sends {"name": {"x": true}}; the daemon refuses a mix of that and list form."""
    f = _filters(scope_list_path('/containers/json?all=1&filters={"name":{"nxf":true}}', OWNER))
    assert f == {"name": {"nxf": True}, "label": {f"{OWNER_LABEL}={OWNER}": True}}
    f = _filters(scope_list_path('/containers/json?filters={"label":{"x=1":true}}', OWNER))
    assert f == {"label": {"x=1": True, f"{OWNER_LABEL}={OWNER}": True}}
    f = _filters(scope_list_path('/containers/json?filters={"status":["running"]}', OWNER))
    assert f == {"status": ["running"], "label": [f"{OWNER_LABEL}={OWNER}"]}


def test_inspect_never_returns_env():
    raw = json.dumps({"Config": {"Env": ["SECRET=1"], "Labels": {}}, "State": {"Running": True}}).encode()
    doc = json.loads(redact_inspect(raw))
    assert doc["Config"]["Env"] == [] and doc["State"] == {"Running": True}
    for bad in (b"not json", b"[]", b'"x"'):
        try:
            redact_inspect(bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} was relayed unredacted")


# ── strict create-body parsing ───────────────────────────────────────────────

from policy import CreatePolicy, check_create_body  # noqa: E402

_POLICY = CreatePolicy(allowed_bind_prefixes=("/app/work",))


def _create(text: str):
    return check_create_body(text.encode(), _POLICY)


def test_a_field_name_that_is_not_exact_is_refused():
    d = _create('{"Image":"alpine","hostconfig":{"NetworkMode":"none"}}')
    assert not d.allowed and "'hostconfig' is not a Docker field name" in d.reason


def test_a_repeated_field_is_refused():
    d = _create('{"Image":"alpine","Hostname":"a","Hostname":"b"}')
    assert not d.allowed and "repeats the key 'Hostname'" in d.reason


def test_the_owner_label_cannot_be_replaced_through_label_fields():
    d = _create('{"Image":"alpine","Labels":{},"labels":{"%s":"other"}}' % OWNER_LABEL)
    assert not d.allowed and "'labels'" in d.reason
    d = _create('{"Image":"alpine","Labels":{"%s":"a"},"Labels":{"%s":"b"}}' % (OWNER_LABEL, OWNER_LABEL))
    assert not d.allowed and "repeats the key 'Labels'" in d.reason


def test_field_names_are_checked_at_every_level():
    for body, field in [
        ('{"Image":"a","HostConfig":{"privileged":true}}', "HostConfig.privileged"),
        ('{"Image":"a","HostConfig":{"Mounts":[{"type":"volume","Source":"x","Target":"/x"}]}}', "HostConfig.Mounts[0].type"),
        ('{"Image":"a","HostConfig":{"LogConfig":{"type":"json-file"}}}', "HostConfig.LogConfig.type"),
        ('{"Image":"a","NetworkingConfig":{"EndpointsConfig":{"bridge":{"ipamconfig":{}}}}}', "ipamconfig"),
        ('{"Image":"a","SomethingNew":1}', "SomethingNew"),
    ]:
        d = _create(body)
        assert not d.allowed and field in d.reason, (body, d.reason)


def test_duplicates_inside_free_form_maps_are_refused_too():
    d = _create('{"Image":"a","Labels":{"x":"1","x":"2"}}')
    assert not d.allowed and "repeats the key 'x'" in d.reason


def test_free_form_map_keys_and_a_typical_cli_body_are_accepted():
    body = {
        "Hostname": "", "Domainname": "", "User": "", "AttachStdin": False, "AttachStdout": True,
        "AttachStderr": True, "ExposedPorts": {"80/tcp": {}}, "Tty": False, "OpenStdin": False, "StdinOnce": False,
        "Env": ["A=1"], "Cmd": ["true"], "Image": "alpine:latest", "Volumes": {"/data": {}}, "WorkingDir": "",
        "Entrypoint": None, "OnBuild": None, "Labels": {"com.example.any-Key": "v"},
        "HostConfig": {"Binds": ["/app/work/run:/work"], "ContainerIDFile": "", "LogConfig": {"Type": "", "Config": {"max-size": "1m"}},
                       "NetworkMode": "none", "PortBindings": {"80/tcp": [{"HostIp": "", "HostPort": ""}]},
                       "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0}, "AutoRemove": True, "VolumeDriver": "",
                       "VolumesFrom": None, "ConsoleSize": [0, 0], "CapAdd": None, "CapDrop": None, "CgroupnsMode": "",
                       "Dns": [], "DnsOptions": [], "DnsSearch": [], "ExtraHosts": None, "GroupAdd": None, "IpcMode": "",
                       "Cgroup": "", "Links": None, "OomScoreAdj": 0, "PidMode": "",
                       "PublishAllPorts": False, "ReadonlyRootfs": False, "SecurityOpt": None, "UTSMode": "",
                       "UsernsMode": "", "ShmSize": 0, "Isolation": "", "CpuShares": 0, "Memory": 0, "NanoCpus": 0,
                       "CgroupParent": "", "BlkioWeight": 0, "BlkioWeightDevice": [], "BlkioDeviceReadBps": [],
                       "BlkioDeviceWriteBps": [], "BlkioDeviceReadIOps": [], "BlkioDeviceWriteIOps": [],
                       "CpuPeriod": 0, "CpuQuota": 0, "CpuRealtimePeriod": 0, "CpuRealtimeRuntime": 0,
                       "CpusetCpus": "", "CpusetMems": "", "Devices": [], "DeviceCgroupRules": None,
                       "DeviceRequests": None, "MemoryReservation": 0, "MemorySwap": 0, "MemorySwappiness": None,
                       "OomKillDisable": None, "PidsLimit": None, "Ulimits": [{"Name": "nofile", "Soft": 1, "Hard": 2}],
                       "CpuCount": 0, "CpuPercent": 0, "IOMaximumIOps": 0, "IOMaximumBandwidth": 0,
                       "MaskedPaths": None, "ReadonlyPaths": None},
        "NetworkingConfig": {"EndpointsConfig": {"none": {}}},
    }
    assert _create(json.dumps(body)).allowed


# ── read-only compose-project view ───────────────────────────────────────────

from policy import COMPOSE_PROJECT_LABEL, in_project, project_inspect, project_list_entry  # noqa: E402


def test_project_match_is_exact():
    assert in_project({COMPOSE_PROJECT_LABEL: "omnibioai-studio"}, "omnibioai-studio")
    for labels, project in [({COMPOSE_PROJECT_LABEL: "omnibioai-studio-x"}, "omnibioai-studio"),
                            ({COMPOSE_PROJECT_LABEL: "omnibioai"}, "omnibioai-studio"),
                            ({}, "omnibioai-studio"), ({COMPOSE_PROJECT_LABEL: ""}, ""), (None, "omnibioai-studio")]:
        assert not in_project(labels, project), (labels, project)


def test_projections_keep_only_the_allowed_fields():
    doc = {"Id": "i", "Name": "/n", "Image": "sha256:1", "Created": "c", "Args": ["x"], "Mounts": [1],
           "HostConfig": {"Binds": ["x"]}, "NetworkSettings": {"a": 1}, "Path": "/bin/x",
           "State": {"Status": "running", "Running": True, "StartedAt": "s", "FinishedAt": "f", "Pid": 1,
                     "Health": {"Status": "healthy", "Log": ["x"]}},
           "Config": {"Image": "img", "Env": ["A=1"], "Cmd": ["x"], "Entrypoint": ["y"],
                      "Labels": {"com.docker.compose.service": "s", "org.opencontainers.image.version": "1",
                                 "other": "z"}}}
    out = project_inspect(doc)
    assert out == {"Id": "i", "Name": "/n", "Image": "sha256:1", "Created": "c",
                   "State": {"Status": "running", "Running": True, "StartedAt": "s", "FinishedAt": "f",
                             "Health": {"Status": "healthy"}},
                   "Config": {"Image": "img", "Labels": {"com.docker.compose.service": "s",
                                                         "org.opencontainers.image.version": "1"}}}
    entry = project_list_entry({"Id": "i", "Names": ["/n"], "Image": "img", "ImageID": "sha256:1", "Created": 1,
                                "State": "running", "Status": "Up", "Command": "x", "Mounts": [1], "Ports": [1],
                                "Labels": {"other": "z"}, "HostConfig": {}, "NetworkSettings": {}})
    assert set(entry) == {"Id", "Names", "Image", "ImageID", "Created", "State", "Status", "Labels"}
    assert entry["Labels"] == {}


def test_create_bodies_may_not_carry_compose_labels():
    from policy import evaluate_request
    policy = CreatePolicy(allowed_bind_prefixes=("/work",))
    ok = json.dumps({"Image": "a", "Labels": {"org.example": "1"}, "HostConfig": {"NetworkMode": "none"}}).encode()
    assert evaluate_request("POST", "/v1.43/containers/create", ok, policy).allowed
    for key in ("com.docker.compose.project", "com.docker.compose.service", "com.docker.compose.oneoff"):
        bad = json.dumps({"Image": "a", "Labels": {key: "x"}, "HostConfig": {"NetworkMode": "none"}}).encode()
        decision = evaluate_request("POST", "/v1.43/containers/create", bad, policy)
        assert not decision.allowed and "com.docker.compose." in decision.reason
