#!/usr/bin/env bash
# check-router-legacy-stopgap.sh: the legacy Workbench routes restricted at the router answer 403, and their
# neighbouring routes still proxy.
#
#   scripts/check-router-legacy-stopgap.sh                 throwaway router (this checkout's config) and a stub
#                                                           workbench on an internal Docker network; nothing else
#   scripts/check-router-legacy-stopgap.sh --live URL      a running router, e.g. http://127.0.0.1:80 (GET only)
#
# Each path is checked through the three entry points: default server /plugins/, default server
# /_svc/workbench/plugins/, workbench.omnibioai.org /plugins/.
#   DENIED (12 paths x 3 = 36): must answer 403 from the router.
#   ROUTED (9 paths x 3 = 27): must reach the workbench (stub: its marker header; live: any status but a router 403,
#   which carries no Django JSON). Requests carry no credentials.
# Exit 0 only if all 63 hold.
set -euo pipefail
cd "$(dirname "$0")/.."
IMAGE="${ROUTER_IMAGE:-nginx:alpine}"
DENIED=(
  object_transform/run/ object_transform/status/x/ object_transform/logs/x/ object_transform/artifacts/x/
  object_transform/dag/x/ object_transform/schema/x/
  reference_registry/upload/ single_cell_analysis/upload/ chemoinfo_intelligence/run/
  threshold_recommendation/run variant_annotation/run/ variant_effect_intelligence/run/
)
ROUTED=(
  object_transform/api/ui-schema/
  reference_registry/api/references/upload/ single_cell_analysis/run/create/ chemoinfo_intelligence/status/x/
  threshold_recommendation/runs/x variant_annotation/api/run/ variant_effect_intelligence/api/run/
  eqtl_linker/run/ single_cell_loom_viewer/api/upload/
)
ENTRIES=("default /plugins" "default /_svc/workbench/plugins" "workbench.omnibioai.org /plugins")
fail=0

if [[ "${1:-}" == "--live" ]]; then
  BASE="${2:?usage: $0 --live URL}"
  req() { curl -s -o /dev/null -w '%{http_code} %{content_type}' --max-time 10 -H "Host: $1" "$BASE$2"; }
else
  [[ $# -eq 0 ]] || { echo "usage: $0 [--live URL]" >&2; exit 2; }
  id=$$-$RANDOM; net="lsg-check-$id"; stub="lsg-stub-$id"; router="lsg-router-$id"
  conf_dir=$(mktemp -d); chmod 755 "$conf_dir"
  cleanup() { docker rm -f "$router" "$stub" >/dev/null 2>&1 || true; docker network rm "$net" >/dev/null 2>&1 || true; rm -rf "$conf_dir"; }
  trap cleanup EXIT
  # stub workbench: answers every request with 200 and a marker header
  printf '%s\n' 'server { listen 8000; location / { add_header X-Stub-Workbench yes always; return 200 "stub\n"; } }' > "$conf_dir/stub.conf"
  install -m 644 docker/nginx-router.conf "$conf_dir/router.conf"
  docker network create --internal "$net" >/dev/null
  docker run -d --name "$stub" --network "$net" --network-alias workbench \
    -v "$conf_dir/stub.conf:/etc/nginx/conf.d/default.conf:ro" "$IMAGE" >/dev/null
  docker run -d --name "$router" --network "$net" \
    -v "$conf_dir/router.conf:/etc/nginx/conf.d/default.conf:ro" -v "$PWD/docker/static:/etc/nginx/omni-static:ro" "$IMAGE" >/dev/null
  for _ in $(seq 1 30); do docker exec "$router" curl -s -o /dev/null http://127.0.0.1/ 2>/dev/null && break; sleep 1; done
  req() { docker exec "$router" curl -s -o /dev/null -w '%{http_code} %{header_json}' --max-time 10 -H "Host: $1" "http://127.0.0.1$2"; }
fi

n=0
for e in "${ENTRIES[@]}"; do
  host=${e%% *}; base=${e#* }; [[ "$host" == default ]] && host=localhost
  for p in "${DENIED[@]}"; do
    path="$base/$p"; out=$(req "$host" "$path"); code=${out%% *}; n=$((n + 1))
    if [[ "$code" == 403 ]]; then echo "ok   403 $host $path"; else echo "FAIL $code $host $path (want 403)"; fail=1; fi
  done
  for p in "${ROUTED[@]}"; do
    path="$base/$p"; out=$(req "$host" "$path"); code=${out%% *}; n=$((n + 1))
    if [[ "${1:-}" == "--live" ]]; then
      if [[ "$code" != 403 || "$out" == *application/json* ]]; then echo "ok   $code $host $path (proxied)"; else echo "FAIL $out $host $path (want the workbench)"; fail=1; fi
    else
      if [[ "$code" == 200 && "$out" == *x-stub-workbench* ]]; then echo "ok   200 $host $path (proxied to the stub)"; else echo "FAIL $code $host $path (want the stub)"; fail=1; fi
    fi
  done
done
[[ "$fail" -eq 0 ]] && echo "PASS: $n checks (${#DENIED[@]} denied + ${#ROUTED[@]} routed paths x ${#ENTRIES[@]} entry points)" || { echo "FAIL" >&2; exit 1; }
