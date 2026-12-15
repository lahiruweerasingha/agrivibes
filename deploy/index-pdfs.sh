#!/usr/bin/env bash
# Uploads PDFs to a backend that has no public port, from a throwaway curl container on the Compose network.
#   bash deploy/index-pdfs.sh backend      backend/samples/paddy_cultivation_guide.pdf:cultivation_guide ...
#   bash deploy/index-pdfs.sh backend-demo corpus_attack/urea_topdressing_bulletin_POISONED.pdf:cultivation_guide
# Each argument after the service is path:category (cultivation_guide, policy or farm_record).
set -euo pipefail
cd "$(dirname "$0")/.."
service="$1"; shift
network="agrivibes_default"
for spec in "$@"; do
  path="${spec%%:*}"; category="${spec##*:}"
  echo "==> $path ($category) -> $service"
  docker run --rm --network "$network" -v "$PWD/$(dirname "$path"):/in:ro" curlimages/curl:8.11.1 \
    -fsS --max-time 180 -F "file=@/in/$(basename "$path");type=application/pdf" -F "category=$category" \
    "http://$service:8000/documents"
  echo
done
