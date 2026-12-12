#!/usr/bin/env bash
# Make sure Grafana has the "claude" service account (Editor by default) and that
# a working token for it is stored in the Kubernetes Secret
# observability/grafana-claude-token (key "token"). Automated checks (Grafana
# Check workflow) use that token instead of the admin login.
#
# Safe to rerun: it reuses the account and keeps the stored token while it still
# works. Grafana's data lives on the cluster, so every rebuild gets a fresh account
# and token (Deploy Platform Infra runs this). Nothing secret is printed.
#
# Needs kubectl pointed at the cluster. Usage: grafana-service-account.sh
set -euo pipefail

NS=observability
SVC=kube-prometheus-stack-grafana
SECRET=grafana-claude-token
SA_NAME="${GRAFANA_SA_NAME:-claude}"
ROLE="${GRAFANA_SA_ROLE:-Editor}"
PORT=3300

kubectl -n "$NS" rollout status deploy/"$SVC" --timeout=300s >/dev/null
kubectl -n "$NS" port-forward svc/"$SVC" "$PORT":80 >/tmp/grafana-pf.log 2>&1 &
PF=$!
trap 'kill $PF 2>/dev/null || true' EXIT
for _ in $(seq 1 30); do
  curl -fsS "http://localhost:$PORT/api/health" >/dev/null 2>&1 && break
  sleep 2
done

admin_user=$(kubectl -n "$NS" get secret "$SVC" -o jsonpath='{.data.admin-user}' | base64 -d)
admin_pass=$(kubectl -n "$NS" get secret "$SVC" -o jsonpath='{.data.admin-password}' | base64 -d)
[ -n "${GITHUB_ACTIONS:-}" ] && echo "::add-mask::$admin_pass"

esc() { local v=${1//\\/\\\\}; printf '%s' "${v//\"/\\\"}"; }  # quote for a curl config line

api() {  # api PATH [curl args...]: admin call to Grafana's HTTP API
  local path="$1"; shift
  curl -fsS -K - "http://localhost:$PORT$path" -H 'Content-Type: application/json' "$@" <<<"user = \"$(esc "$admin_user:$admin_pass")\""
}

id=$(api "/api/serviceaccounts/search?query=$SA_NAME" | jq -r --arg n "$SA_NAME" '.serviceAccounts[] | select(.name == $n) | .id' | head -n1)
if [ -z "$id" ]; then
  id=$(api /api/serviceaccounts -X POST -d "$(jq -cn --arg n "$SA_NAME" --arg r "$ROLE" '{name: $n, role: $r}')" | jq -r .id)
  echo "Created Grafana service account '$SA_NAME' ($ROLE)."
else
  api "/api/serviceaccounts/$id" -X PATCH -d "$(jq -cn --arg r "$ROLE" '{role: $r}')" >/dev/null
  echo "Grafana service account '$SA_NAME' exists; role set to $ROLE."
fi

token=$(kubectl -n "$NS" get secret "$SECRET" -o jsonpath='{.data.token}' 2>/dev/null | base64 -d || true)
if [ -n "$token" ] && curl -fsS -K - "http://localhost:$PORT/api/search?limit=1" >/dev/null 2>&1 <<<"header = \"Authorization: Bearer $token\""; then
  echo "Stored token still works; keeping it."
  exit 0
fi

token=$(api "/api/serviceaccounts/$id/tokens" -X POST -d "$(jq -cn --arg n "$SA_NAME-$(date -u +%Y%m%d%H%M%S)" '{name: $n}')" | jq -r .key)
[ -n "${GITHUB_ACTIONS:-}" ] && echo "::add-mask::$token"
[ -n "$token" ] && [ "$token" != null ] || { echo "::error::Grafana returned no token"; exit 1; }
printf '%s' "$token" | kubectl -n "$NS" create secret generic "$SECRET" --from-file=token=/dev/stdin \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null
echo "New token stored in Secret $NS/$SECRET."
