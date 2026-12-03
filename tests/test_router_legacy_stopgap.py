"""Static router regressions: legacy plugin endpoints restricted at the router pending a Workbench fix.

Restricted (one-line 403) on the default server (/plugins/ and /_svc/workbench/plugins/) and on the
workbench.omnibioai.org server, before the generic route each shadows. The plugins' other routes stay routed.
Behavioural check: scripts/check-router-legacy-stopgap.sh.
"""
import re
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
ROUTER = REPO_ROOT / "docker" / "nginx-router.conf"
SVC = "/_svc/workbench/plugins/"
PUBLIC = "/plugins/"
# (location modifier, path under the plugin mount)
RESTRICTED = (
    ("^~", "object_transform/run/"),
    ("^~", "object_transform/status/"),
    ("^~", "object_transform/logs/"),
    ("^~", "object_transform/artifacts/"),
    ("^~", "object_transform/dag/"),
    ("^~", "object_transform/schema/"),
    ("^~", "reference_registry/upload/"),
    ("^~", "single_cell_analysis/upload/"),
    ("^~", "chemoinfo_intelligence/run/"),
    ("=", "threshold_recommendation/run"),
    ("^~", "variant_annotation/run/"),
    ("=", "qc_plots/run"),
)
# exact locations that stay routed for GET/HEAD and answer 403 to every other method
GET_ONLY = ("variant_annotation/",)
PLUGINS = sorted({p.split("/")[0] for _, p in RESTRICTED} | {"variant_effect_intelligence"})
# routes that must stay on the generic routes
KEPT = (
    "object_transform/", "object_transform/api/", "object_transform/api/ui-schema/", "object_transform/api/ui-run/",
    "reference_registry/api/references/upload/", "reference_registry/api/run/",
    "single_cell_analysis/run/", "single_cell_analysis/run/create/",
    "chemoinfo_intelligence/api/run/", "chemoinfo_intelligence/status/",
    "threshold_recommendation/runs/", "threshold_recommendation/api/run/",
    "variant_annotation/api/run/", "variant_effect_intelligence/run/", "variant_effect_intelligence/api/run/",
    "qc_plots/", "qc_plots/runs/", "qc_plots/api/run/",
    "eqtl_linker/run/", "single_cell_loom_viewer/api/upload/", "single_cell_loom_viewer/api/annotations/export/",
)


def _starts(text, mod, path):
    return [m.start() for m in re.finditer(re.escape(f"location {mod} {path} "), text)]


def _bodies(text, mod, path):
    return re.findall(r"location " + re.escape(mod) + " " + re.escape(path) + r" \{ ([^\n]*) \}\n", text)


def test_every_restricted_path_is_denied():
    text = ROUTER.read_text()
    for base in (SVC, PUBLIC):
        for mod, p in RESTRICTED:
            bodies = _bodies(text, mod, base + p)
            assert bodies, base + p
            assert all(b.strip() == "return 403;" for b in bodies), base + p


def test_svc_on_default_server_public_on_both_servers():
    text = ROUTER.read_text()
    host = text.index("server_name workbench.omnibioai.org;")
    for mod, p in RESTRICTED:
        svc = _starts(text, mod, SVC + p)
        assert len(svc) == 1 and svc[0] < host, p
        public = _starts(text, mod, PUBLIC + p)
        assert len(public) == 2, p
        assert any(pos < host for pos in public) and any(pos > host for pos in public), p


def test_blocks_precede_the_generic_routes_they_shadow():
    text = ROUTER.read_text()
    host = text.index("server_name workbench.omnibioai.org;")
    svc_generic = text.index("location ^~ /_svc/workbench   {")
    public_generic = text.index("location ^~ /plugins/   {")
    host_generic = text.index("    location / {", host)
    for mod, p in RESTRICTED:
        assert _starts(text, mod, SVC + p)[0] < svc_generic, p
        default_pub, host_pub = sorted(_starts(text, mod, PUBLIC + p))
        assert default_pub < public_generic, p
        assert host < host_pub < host_generic, p


def test_run_without_slash_is_an_exact_match():
    """A ^~ prefix on <plugin>/run would also shadow the plugin's runs/<id> pages."""
    text = ROUTER.read_text()
    for base in (SVC, PUBLIC):
        for p in ("threshold_recommendation/run", "qc_plots/run"):
            assert "location ^~ " + base + p not in text


def test_get_only_locations_proxy_get_and_deny_other_methods():
    text = ROUTER.read_text()
    host = text.index("server_name workbench.omnibioai.org;")
    for p in GET_ONLY:
        svc = _bodies(text, "=", SVC + p)
        public = _bodies(text, "=", PUBLIC + p)
        assert len(svc) == 1 and len(public) == 2, p
        for body in svc + public:
            assert body.startswith("limit_except GET { deny all; } "), body
            assert body.endswith("proxy_pass http://$workbench_upstream;"), body
        assert "rewrite ^/_svc/workbench(/.*)$" in svc[0] and "$control_authorization" in svc[0]
        pubs = sorted(_starts(text, "=", PUBLIC + p))
        assert pubs[0] < host < pubs[1]


def test_only_the_restricted_paths_are_restricted():
    text = ROUTER.read_text()
    for base in (SVC, PUBLIC):
        for sub in KEPT:
            assert "location ^~ " + base + sub + " " not in text, base + sub
            assert "location = " + base + sub + " " not in text, base + sub
    plugin_re = "|".join(re.escape(p) for p in PLUGINS + ["eqtl_linker", "single_cell_loom_viewer"])
    found = set(re.findall(r"location (\^~|=) (?:/_svc/workbench)?/plugins/((?:" + plugin_re + r")/[^ ]*) ", text))
    assert found == set(RESTRICTED) | {("=", p) for p in GET_ONLY}
