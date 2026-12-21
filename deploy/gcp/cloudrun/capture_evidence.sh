#!/usr/bin/env bash
# Owner-run: capture redacted deployment evidence into evidence/ (gitignored).
# Usage: OPERATOR=<your name> PROJECT_ID=... REGION=... ./capture_evidence.sh
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
: "${OPERATOR:?set OPERATOR (who captured this evidence)}"
[ -f "$DEPLOYMENT_ENV" ] || { echo "no $DEPLOYMENT_ENV: run deploy.sh first"; exit 1; }
# shellcheck disable=SC1090
source "$DEPLOYMENT_ENV"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$EVIDENCE_DIR/$STAMP"
mkdir -p "$OUT"
PROJECT_NUMBER="$(gc projects describe "$PROJECT_ID" --format='value(projectNumber)')"

redact() {  # project id/number, then redact.sed: bearer tokens, IP addresses, e-mail addresses
  sed -E -e "s/${PROJECT_ID}/<PROJECT_ID>/g" -e "s/${PROJECT_NUMBER}/<PROJECT_NUMBER>/g" \
    -f "$HERE/redact.sed"
}

gc run services describe "$SERVICE" --region "$REGION" --format=yaml | redact > "$OUT/service.yaml"
gc run revisions list --service "$SERVICE" --region "$REGION" \
  --format='table(metadata.name,status.conditions[0].status,metadata.creationTimestamp)' | redact > "$OUT/revisions.txt"
gc logging read "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"$SERVICE\"" \
  --freshness=6h --limit=100 \
  --format='table(timestamp,httpRequest.requestMethod,httpRequest.status,httpRequest.latency,textPayload)' \
  | redact > "$OUT/logs.txt"
for f in "$EVIDENCE_DIR"/smoke-*.json; do
  # shellcheck disable=SC2094  # reads $f, writes a different file under $OUT
  [ -e "$f" ] && redact < "$f" > "$OUT/$(basename "$f")"
done
cat > "$OUT/metadata.json" <<JSON
{"captured_by": "$OPERATOR", "captured_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
 "git_sha": "$(git -C "$REPO_ROOT" rev-parse HEAD)", "region": "$REGION", "service": "$SERVICE",
 "image": "$(echo "$IMAGE" | redact)", "deployed_at": "${DEPLOYED_AT:-unknown}",
 "note": "Hands-on example on synthetic data; not production. Redacted: project id/number, tokens, IPs."}
JSON
ACCOUNT="$(gcloud config get-value account 2>/dev/null || true)"
if grep -rqsE -e "$PROJECT_ID" -e "BEGIN .*PRIVATE KEY" -e "[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}" \
     ${ACCOUNT:+-e "$ACCOUNT"} "$OUT"; then
  echo "redaction check failed: review $OUT before sharing"; exit 1
fi
log "evidence written to $OUT (gitignored). Review it before copying anything into the repo."
