#!/usr/bin/env bash
# Read-only Grafana check with the "claude" service account token
# (observability/grafana-claude-token). Prints, as run annotations: the
# dashboards Grafana has, whether each uid the UI links to opens, the dashboard
# ConfigMaps, and the dashboard sidecar's recent log. Prints no secrets.
set -uo pipefail

NS=observability
SVC=kube-prometheus-stack-grafana
PORT=3301
UIDS="shipzen-overview shipzen-app shipzen-deploys shipzen-internals"

note() {  # note <title> <text>
  local body="${2//'%'/'%25'}"; body="${body//$'\n'/'%0A'}"
  echo "::notice title=$1::$body"
}

token=$(kubectl -n "$NS" get secret grafana-claude-token -o jsonpath='{.data.token}' | base64 -d)
echo "::add-mask::$token"
kubectl -n "$NS" port-forward svc/"$SVC" "$PORT":80 >/tmp/grafana-pf2.log 2>&1 &
PF=$!
trap 'kill $PF 2>/dev/null || true' EXIT
for _ in $(seq 1 30); do curl -fsS "http://localhost:$PORT/api/health" >/dev/null 2>&1 && break; sleep 2; done

get() { curl -sS -K - -w '\n%{http_code}' "http://localhost:$PORT$1" <<<"header = \"Authorization: Bearer $token\""; }

me=$(get /api/search?limit=1 | tail -n1)
note "Service account token" "GET /api/search with the claude token: HTTP $me"

list=$(get '/api/search?type=dash-db&limit=500' | sed '$d' | jq -r '.[] | "\(.uid)  |  \(.folderTitle // "General")  |  \(.title)"' 2>&1)
note "Dashboards in Grafana (uid | folder | title)" "${list:-none}"

res=""
fail=0
for u in $UIDS; do
  out=$(get "/api/dashboards/uid/$u"); code=$(tail -n1 <<<"$out")
  title=$(sed '$d' <<<"$out" | jq -r '.dashboard.title // .message // ""' 2>/dev/null)
  res+="$u: HTTP $code $title"$'\n'
  [ "$code" = 200 ] || fail=1
done
out=$(get /api/dashboards/home); code=$(tail -n1 <<<"$out")
home=$(sed '$d' <<<"$out" | jq -r '.dashboard.uid // .redirectUri // .message // ""' 2>/dev/null)
res+="home: HTTP $code $home"$'\n'
[ "$code" = 200 ] || fail=1
note "Dashboards the UI links to" "$res"

note "Dashboard ConfigMaps (label grafana_dashboard)" "$(kubectl get cm -A -l grafana_dashboard -o custom-columns=NS:.metadata.namespace,NAME:.metadata.name,FOLDER:.metadata.annotations.grafana_folder 2>&1)"

pod=$(kubectl -n "$NS" get pod -l app.kubernetes.io/name=grafana -o jsonpath='{.items[0].metadata.name}')
note "Grafana pod containers" "$(kubectl -n "$NS" get pod "$pod" -o jsonpath='{range .spec.containers[*]}{.name}{"\n"}{end}')"
note "Dashboard sidecar log (last 30 lines)" "$(kubectl -n "$NS" logs "$pod" -c grafana-sc-dashboard --tail=30 2>&1 | cut -c1-300)"
note "Grafana log, dashboard lines (last 20)" "$(kubectl -n "$NS" logs "$pod" -c grafana --tail=2000 2>&1 | grep -i 'dashboard\|provision' | tail -n 20 | cut -c1-300)"

if [ "$fail" = 1 ]; then echo "::error::A dashboard the UI links to is missing"; exit 1; fi
