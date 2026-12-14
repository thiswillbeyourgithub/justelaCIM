#!/usr/bin/env zsh
# Start the WHO ICD-API container locally, for `scripts/fetch_who.py icd11 --local`
# to read ICD-11 MMS (titles, definitions, index terms, inclusions, exclusions,
# postcoordination) in French and English without an account or a rate limit.
#
# This is the optional path: by default fetch_who.py uses the online WHO API with
# the ICD_CLIENT_ID / ICD_CLIENT_SECRET of the root .env. The container is useful
# when the online API is down or slow, since the walk visits every entity of the
# linearization (tens of thousands of requests). It serves the same API.
#
# Facts that matter (https://icd.who.int/docs/icd-api/ICDAPI-DockerContainer/):
# - it serves ICD-11 only. ICD-10 comes from the ATIH ClaML instead (fetch_cim10_fr.py);
# - `include` picks release and languages. French is only shipped in the
#   `en-es-fr` bundle, so Spanish comes along and is simply not read;
# - it needs internet on its first start (it downloads the release), not afterwards;
# - saveAnalytics=false: nothing about our requests is sent to the WHO.
#
# It is bound to 127.0.0.1 only. Stop and remove it once the fetch is done:
#   sudo docker rm -f justelacim-icd-api
#
# Usage: zsh scripts/run_icd_api.sh   (needs sudo for docker)
# The output also goes to /tmp/justelacim_icd_api.log so the agent can follow it.
set -euo pipefail

RELEASE="${ICD_RELEASE:-2026-01}"
PORT="${ICD_API_PORT:-8382}"
NAME="justelacim-icd-api"
LOG=/tmp/justelacim_icd_api.log

{
  echo "== $(date -Is) starting $NAME (release $RELEASE, port 127.0.0.1:$PORT)"
  sudo docker rm -f "$NAME" 2>/dev/null || true
  sudo docker pull whoicd/icd-api:latest
  sudo docker run -d --name "$NAME" \
    -p "127.0.0.1:${PORT}:80" \
    -e "include=${RELEASE}_en-es-fr" \
    -e acceptLicense=true \
    -e saveAnalytics=false \
    whoicd/icd-api:latest
  # The first start downloads and indexes the release: wait until the API answers.
  for i in {1..120}; do
    if curl -fsS -o /dev/null -H 'API-Version: v2' -H 'Accept: application/json' \
         "http://127.0.0.1:${PORT}/icd/release/11/${RELEASE}/mms"; then
      echo "== $(date -Is) READY: http://127.0.0.1:${PORT}"
      exit 0
    fi
    sleep 10
  done
  echo "== $(date -Is) NOT READY after 20 min, last container logs:"
  sudo docker logs --tail 50 "$NAME"
  exit 1
} 2>&1 | tee "$LOG"
