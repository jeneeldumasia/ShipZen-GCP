#!/usr/bin/env bash
# ShipZen API smoke test against a local API.
#
#   docker compose up --build        # API + Postgres + Redis (stub auth on)
#   bash scripts/test-api.sh
#
# Uses the local stub token (needs ENABLE_LOCAL_STUB_AUTH=true and
# ENVIRONMENT=development on the API, as docker-compose.yml sets). Nothing here
# talks to GitHub or GCP: the deploy is only queued, no worker builds it.
# Requires: curl, jq.
set -euo pipefail

BASE="${BASE:-http://localhost:8000}"
AUTH="Authorization: Bearer stub-token"
PASS=0
FAIL=0
NS="smoke-$(date +%s)"

green() { echo -e "\033[32m✓ $*\033[0m"; }
red()   { echo -e "\033[31m✗ $*\033[0m"; }

# call <label> <expected status> <method> <path> [json body]
call() {
  local label="$1" expected="$2" method="$3" path="$4" body="${5:-}"
  local args=(-s -o /tmp/shipzen_smoke_body -w "%{http_code}" -X "$method" -H "$AUTH")
  [ -n "$body" ] && args+=(-H "Content-Type: application/json" -d "$body")
  local status
  status=$(curl "${args[@]}" "$BASE$path")
  if [ "$status" = "$expected" ]; then
    green "$label (HTTP $status)"; PASS=$((PASS+1))
  else
    red "$label: expected HTTP $expected, got $status"; echo "  Body: $(cat /tmp/shipzen_smoke_body)"; FAIL=$((FAIL+1))
  fi
}
body() { cat /tmp/shipzen_smoke_body; }

echo "── Health and identity"
status=$(curl -s -o /dev/null -w "%{http_code}" "$BASE/healthz")
[ "$status" = 200 ] && { green "GET /healthz (HTTP 200)"; PASS=$((PASS+1)); } || { red "GET /healthz: $status"; FAIL=$((FAIL+1)); }
call "GET /users/me" 200 GET /users/me
call "GET /platform/status" 200 GET /platform/status

echo "── Projects"
call "POST /projects" 201 POST /projects "{\"name\": \"Smoke Test\", \"namespace\": \"$NS\"}"
PID=$(body | jq -r .id)
call "GET /projects" 200 GET /projects
call "GET /projects/{id}" 200 GET "/projects/$PID"
call "POST /projects reserved namespace" 422 POST /projects '{"name": "x", "namespace": "kube-system"}'

echo "── Deployments (queued only)"
# The controller would mark the project Ready; deploys are also allowed while Provisioning.
call "POST deployment" 202 POST "/projects/$PID/deployments" '{"repo_url": "https://gitlab.com/example/app", "branch": "main", "port": 3000}'
DID=$(body | jq -r .deployment_id)
call "POST deployment while one is in flight" 409 POST "/projects/$PID/deployments" '{"repo_url": "https://gitlab.com/example/app"}'
call "POST deployment with a bad branch" 422 POST "/projects/$PID/deployments" '{"repo_url": "https://gitlab.com/example/app", "branch": "a..b"}'
call "GET deployments" 200 GET "/projects/$PID/deployments"
call "GET deployment" 200 GET "/projects/$PID/deployments/$DID"

echo "── Audit and cleanup"
call "GET project audit" 200 GET "/projects/$PID/audit"
call "DELETE project" 202 DELETE "/projects/$PID"

echo ""
echo "Passed: $PASS  Failed: $FAIL"
[ "$FAIL" -eq 0 ]
