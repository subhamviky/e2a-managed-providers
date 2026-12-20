#!/usr/bin/env bash
# Owner-run: smoke the deployed service with a locally minted 5-minute JWT through the
# official A2A SDK client. Expects 401 without a token and rejection for a wrong tenant.
# Needs a local Python with deploy/gcp/cloudrun/requirements.txt installed.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
[ -f "$DEPLOYMENT_ENV" ] || { echo "no $DEPLOYMENT_ENV: run deploy.sh first"; exit 1; }
# shellcheck disable=SC1090
source "$DEPLOYMENT_ENV"
mkdir -p "$EVIDENCE_DIR"
TRANSCRIPT="$EVIDENCE_DIR/smoke-$(date -u +%Y%m%dT%H%M%SZ).json"
cd "$REPO_ROOT"
python -m examples.concrete_agents.a2a_cloud_run_smoke --url "$URL" \
  --private-key-file "$PRIVATE_KEY" --issuer "$ISSUER" --audience "$AUDIENCE" \
  --transcript "$TRANSCRIPT"
log "redacted transcript: $TRANSCRIPT"
