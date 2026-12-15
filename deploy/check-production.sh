#!/usr/bin/env bash
# Checks the running stack against the project's production rules (docs/deployment.md). Run on the server.
set -uo pipefail
cd "$(dirname "$0")/.."
fail=0
ok()  { echo "  OK   $1"; }
bad() { echo "  FAIL $1"; fail=1; }

echo "==> Containers"
docker compose ps --format 'table {{.Service}}\t{{.State}}\t{{.Health}}\t{{.Ports}}'

echo "==> Rules"
[ -f .env ] && ok ".env exists on the server" || bad ".env is missing"
if [ -f .env ]; then
  perms=$(stat -c %a .env); [ "$perms" = "600" ] && ok ".env is private (600)" || bad ".env permissions are $perms, run: chmod 600 .env"
  git check-ignore -q .env && ok ".env is git-ignored" || bad ".env is NOT git-ignored"
fi

public=$(docker compose ps --format '{{.Service}} {{.Ports}}' | grep -E '0\.0\.0\.0:|\[::\]:' | awk '{print $1}' | sort -u)
[ "$public" = "frontend" ] && ok "only the frontend publishes a public port" || bad "public ports on: ${public:-none}"

env=$(docker compose exec -T backend printenv LANGFUSE_ENVIRONMENT 2>/dev/null)
[ "$env" = "production" ] && ok "LANGFUSE_ENVIRONMENT=production" || bad "LANGFUSE_ENVIRONMENT is '${env}'"

cmd=$(docker compose exec -T backend cat /proc/1/cmdline 2>/dev/null | tr '\0' ' ')
echo "$cmd" | grep -q -- "--reload" && bad "backend runs with --reload" || ok "backend runs without --reload"

timeout=$(docker compose exec -T frontend printenv AGRIVIBE_TIMEOUT 2>/dev/null)
[ "${timeout%.*}" -ge 180 ] 2>/dev/null && ok "frontend timeout ${timeout}s (>= 180)" || bad "frontend timeout is '${timeout}'"

docker compose exec -T backend python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" \
  && ok "backend /health answers" || bad "backend /health does not answer"
curl -fsS -o /dev/null http://127.0.0.1:${FRONTEND_PORT:-7860}/ && ok "frontend answers on ${FRONTEND_PORT:-7860}" || bad "frontend does not answer"

exit $fail
