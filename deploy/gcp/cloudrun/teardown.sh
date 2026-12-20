#!/usr/bin/env bash
# Owner-run, idempotent: delete the service, the Artifact Registry repository (and its
# images), the secret and the runtime service account. Safe to run repeatedly.
# DELETE_LOCAL_KEYS=1 also removes the local key pair and deployment.env.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

if gc run services describe "$SERVICE" --region "$REGION" >/dev/null 2>&1; then
  log "deleting Cloud Run service $SERVICE"; gc run services delete "$SERVICE" --region "$REGION"
else log "service $SERVICE: already absent"; fi

if gc artifacts repositories describe "$AR_REPO" --location "$REGION" >/dev/null 2>&1; then
  log "deleting Artifact Registry repository $AR_REPO and its images"
  gc artifacts repositories delete "$AR_REPO" --location "$REGION"
else log "repository $AR_REPO: already absent"; fi

if gc secrets describe "$SECRET" >/dev/null 2>&1; then
  log "deleting secret $SECRET"; gc secrets delete "$SECRET"
else log "secret $SECRET: already absent"; fi

if gc iam service-accounts describe "$SA_EMAIL" >/dev/null 2>&1; then
  log "deleting service account $SA_EMAIL"; gc iam service-accounts delete "$SA_EMAIL"
else log "service account $SA_NAME: already absent"; fi

if command -v docker >/dev/null 2>&1; then
  docker image ls --format '{{.Repository}}:{{.Tag}}' | grep "^${IMAGE}:" | xargs -r docker image rm >/dev/null || true
fi
if [ "${DELETE_LOCAL_KEYS:-0}" = 1 ]; then
  rm -f "$PRIVATE_KEY" "$PUBLIC_KEY" "$DEPLOYMENT_ENV"; log "local keys removed"
fi
log "teardown complete. Remaining: the project itself (delete it when the trial ends)."
