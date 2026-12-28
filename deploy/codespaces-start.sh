#!/usr/bin/env bash
# Starts AgriVibe in a GitHub Codespace and prints its public link. Runs each time the codespace starts
# (.devcontainer/devcontainer.json); safe to run again by hand: bash deploy/codespaces-start.sh
# Keys come from your Codespaces secrets (https://github.com/settings/codespaces), never from the repository.
set -euo pipefail
cd "$(dirname "$0")/.."

REQUIRED="OPENAI_API_KEY PINECONE_API_KEY COPERNICUS_CLIENT_ID COPERNICUS_CLIENT_SECRET LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY"
OPTIONAL="LANGFUSE_BASE_URL SPECIALIST_TIMEOUT_S TOOL_CACHE_TTL_S"
missing=""
for name in $REQUIRED; do [ -n "${!name:-}" ] || missing="$missing $name"; done

if [ -z "$missing" ]; then
  (umask 077
   { for name in $REQUIRED $OPTIONAL; do [ -z "${!name:-}" ] || printf '%s=%s\n' "$name" "${!name}"; done
     echo "MODERATION=true"; echo "FRONTEND_PORT=7860"; } > .env)
  chmod 600 .env
elif [ -f .env ]; then
  echo "Using the existing .env (Codespaces secrets not set:$missing)"
else
  echo "Missing Codespaces secrets:$missing"
  echo "Add them at https://github.com/settings/codespaces (give this repository access), then restart the codespace."
  exit 1
fi

for _ in $(seq 30); do docker info >/dev/null 2>&1 && break; sleep 2; done
docker compose up -d --build --wait

if [ -n "${CODESPACE_NAME:-}" ]; then
  # A forwarded port is private by default. Only the frontend is ever made public.
  gh codespace ports visibility 7860:public -c "$CODESPACE_NAME" \
    || echo "Could not make port 7860 public: open the Ports tab, right-click 7860, Port Visibility, Public."
  echo "AgriVibe: https://${CODESPACE_NAME}-7860.${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN:-app.github.dev}"
fi
