#!/usr/bin/env bash
# check-router-legacy-stopgap.sh: legacy plugin endpoints restricted at the router answer 403, and the
# neighbouring routes still proxy.
#
#   scripts/check-router-legacy-stopgap.sh                 throwaway router (this checkout's config) and a stub
#                                                           upstream on an internal Docker network; nothing else
#   scripts/check-router-legacy-stopgap.sh --live URL      a running router, e.g. http://127.0.0.1:80
#
# Every path is checked through the three entry points: default server /plugins/, default server
# /_svc/workbench/plugins/, workbench.omnibioai.org /plugins/.
#   DENIED      GET must answer 403 from the router.
#   ROUTED      GET must reach the upstream (stub: its marker header; live: any status but a router 403).
#   GET_ONLY    GET and HEAD reach the upstream; POST answers 403 (POST: throwaway router only).
# --live sends GET/HEAD only. It first probes one harmless denied path and stops unless that answers 403, and it
# never requests the paths in THROWAWAY_ONLY; those are checked against the throwaway router only.
set -euo pipefail
cd "$(dirname "$0")/.."
IMAGE="${ROUTER_IMAGE:-nginx:alpine}"
DENIED=(
  object_transform/run/ object_transform/status/x/ object_transform/logs/x/ object_transform/artifacts/x/
  object_transform/dag/x/ object_transform/schema/x/
  reference_registry/upload/ single_cell_analysis/upload/ chemoinfo_intelligence/run/
  threshold_recommendation/run variant_annotation/run/ qc_plots/run
)
ROUTED=(
  object_transform/api/ui-schema/
  reference_registry/api/references/upload/ single_cell_analysis/run/create/ chemoinfo_intelligence/status/x/
  threshold_recommendation/runs/x variant_annotation/api/run/ variant_effect_intelligence/run/
  variant_effect_intelligence/api/run/ qc_plots/runs/x qc_plots/api/run/
  eqtl_linker/run/ single_cell_loom_viewer/api/upload/
)
GET_ONLY=(variant_annotation/)
THROWAWAY_ONLY=(object_transform/run/)
LIVE_PROBE=chemoinfo_intelligence/run/
ENTRIES=("default /plugins" "default /_svc/workbench/plugins" "workbench.omnibioai.org /plugins")
LIVE=0; fail=0; n=0; skipped=0

if [[ "${1:-}" == "--live" ]]; then
  LIVE=1; BASE="${2:?usage: $0 --live URL}"
  # curl prints 000 when it cannot connect; never let set -e stop the run on a transport error
  req() { curl -s -o /dev/null -w '%{http_code} %{content_type}' --max-time 10 -X "$1" -H "Host: $2" "$BASE$3" || true; }
  head_req() { curl -s -o /dev/null -w '%{http_code} %{content_type}' --max-time 10 -I -H "Host: $1" "$BASE$2" || true; }
  probe=$(req GET localhost "/plugins/$LIVE_PROBE"); probe=${probe%% *}
  if [[ "$probe" != 403 ]]; then echo "ABORT: probe /plugins/$LIVE_PROBE answered $probe, not 403 (stopgap not live); nothing else sent" >&2; exit 3; fi
  echo "probe  403 /plugins/$LIVE_PROBE (stopgap live)"
else
  [[ $# -eq 0 ]] || { echo "usage: $0 [--live URL]" >&2; exit 2; }
  id=$$-$RANDOM; net="lsg-check-$id"; stub="lsg-stub-$id"; router="lsg-router-$id"
  conf_dir=$(mktemp -d); chmod 755 "$conf_dir"
  cleanup() { docker rm -f "$router" "$stub" >/dev/null 2>&1 || true; docker network rm "$net" >/dev/null 2>&1 || true; rm -rf "$conf_dir"; }
  trap cleanup EXIT
  # stub upstream: answers every request with 200 and a marker header
  printf '%s\n' 'server { listen 8000; location / { add_header X-Stub-Workbench yes always; return 200 "stub\n"; } }' > "$conf_dir/stub.conf"
  install -m 644 docker/nginx-router.conf "$conf_dir/router.conf"
  docker network create --internal "$net" >/dev/null
  docker run -d --name "$stub" --network "$net" --network-alias workbench \
    -v "$conf_dir/stub.conf:/etc/nginx/conf.d/default.conf:ro" "$IMAGE" >/dev/null
  docker run -d --name "$router" --network "$net" \
    -v "$conf_dir/router.conf:/etc/nginx/conf.d/default.conf:ro" -v "$PWD/docker/static:/etc/nginx/omni-static:ro" "$IMAGE" >/dev/null
  for _ in $(seq 1 30); do docker exec "$router" curl -s -o /dev/null http://127.0.0.1/ 2>/dev/null && break; sleep 1; done
  req() { docker exec "$router" curl -s -o /dev/null -w '%{http_code} %{header_json}' --max-time 10 -X "$1" -H "Host: $2" "http://127.0.0.1$3"; }
  head_req() { docker exec "$router" curl -s -o /dev/null -w '%{http_code} %{header_json}' --max-time 10 -I -H "Host: $1" "http://127.0.0.1$2"; }
fi

proxied() {  # OUT -> 0 when the response came from the upstream
  local out=$1 code=${1%% *}
  if (( LIVE )); then [[ "$code" != 403 || "$out" == *application/json* ]]; else [[ "$code" == 200 && "$out" == *x-stub-workbench* ]]; fi
}
throwaway_only() { local p; for p in "${THROWAWAY_ONLY[@]}"; do [[ "$1" == "$p" ]] && return 0; done; return 1; }

for e in "${ENTRIES[@]}"; do
  host=${e%% *}; base=${e#* }; [[ "$host" == default ]] && host=localhost
  for p in "${DENIED[@]}"; do
    path="$base/$p"
    if (( LIVE )) && throwaway_only "$p"; then echo "skip (throwaway only) $host $path"; skipped=$((skipped + 1)); continue; fi
    out=$(req GET "$host" "$path"); code=${out%% *}; n=$((n + 1))
    if [[ "$code" == 403 ]]; then echo "ok   403 GET $host $path"; else echo "FAIL $code GET $host $path (want 403)"; fail=1; fi
  done
  for p in "${ROUTED[@]}"; do
    path="$base/$p"; out=$(req GET "$host" "$path"); n=$((n + 1))
    if proxied "$out"; then echo "ok   ${out%% *} GET $host $path (proxied)"; else echo "FAIL $out GET $host $path (want the upstream)"; fail=1; fi
  done
  for p in "${GET_ONLY[@]}"; do
    path="$base/$p"
    out=$(req GET "$host" "$path"); n=$((n + 1))
    if proxied "$out"; then echo "ok   ${out%% *} GET $host $path (proxied)"; else echo "FAIL $out GET $host $path (want the upstream)"; fail=1; fi
    out=$(head_req "$host" "$path"); n=$((n + 1))
    if proxied "$out"; then echo "ok   ${out%% *} HEAD $host $path (proxied)"; else echo "FAIL $out HEAD $host $path (want the upstream)"; fail=1; fi
    if (( LIVE )); then echo "skip (throwaway only) POST $host $path"; skipped=$((skipped + 1)); continue; fi
    out=$(req POST "$host" "$path"); code=${out%% *}; n=$((n + 1))
    if [[ "$code" == 403 ]]; then echo "ok   403 POST $host $path"; else echo "FAIL $code POST $host $path (want 403)"; fail=1; fi
  done
done
[[ "$fail" -eq 0 ]] && echo "PASS: $n checks, $skipped skipped (live: throwaway-only)" || { echo "FAIL" >&2; exit 1; }
