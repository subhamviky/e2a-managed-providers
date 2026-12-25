#!/usr/bin/env bash
# Owner-run, idempotent: delete the service, the Artifact Registry repository (and its
# images), the secret and the runtime service account. Safe to run repeatedly.
# DELETE_LOCAL_KEYS=1 also removes the local key pair and deployment.env.
# A resource counts as absent only when gcloud answers NOT_FOUND. Any other
# failure (expired login, no permission, wrong project) stops the teardown
# with an error before anything is reported deleted or local keys are removed:
# "could not check" must never read as "already absent" (EMP-013).
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

# exists LABEL GCLOUD-ARGS...: returns 0 if the resource exists, 1 if gcloud
# definitively reports it absent, and exits the script on any other error.
exists() {
  local label="$1" err
  shift
  if err="$(gc "$@" 2>&1 >/dev/null)"; then return 0; fi
  case "$err" in
    *PERMISSION_DENIED*|*UNAUTHENTICATED*|*Reauthentication*|*"permission denied"*)
      echo "error: could not check $label: $err" >&2; exit 1 ;;
    *NOT_FOUND*|*"not found"*|*"Not found"*|*"does not exist"*)
      return 1 ;;
    *)
      echo "error: could not check $label: $err" >&2; exit 1 ;;
  esac
}

# A wrong PROJECT_ID would make every check below answer NOT_FOUND, so verify
# the project itself first; the same error handling applies.
if ! exists "project $PROJECT_ID" projects describe "$PROJECT_ID" --format='value(projectId)'; then
  echo "error: project $PROJECT_ID not found; refusing to report a teardown" >&2; exit 1
fi

if exists "service $SERVICE" run services describe "$SERVICE" --region "$REGION"; then
  log "deleting Cloud Run service $SERVICE"; gc run services delete "$SERVICE" --region "$REGION"
else log "service $SERVICE: already absent"; fi

if exists "repository $AR_REPO" artifacts repositories describe "$AR_REPO" --location "$REGION"; then
  log "deleting Artifact Registry repository $AR_REPO and its images"
  gc artifacts repositories delete "$AR_REPO" --location "$REGION"
else log "repository $AR_REPO: already absent"; fi

if exists "secret $SECRET" secrets describe "$SECRET"; then
  log "deleting secret $SECRET"; gc secrets delete "$SECRET"
else log "secret $SECRET: already absent"; fi

if exists "service account $SA_NAME" iam service-accounts describe "$SA_EMAIL"; then
  log "deleting service account $SA_EMAIL"; gc iam service-accounts delete "$SA_EMAIL"
else log "service account $SA_NAME: already absent"; fi

if command -v docker >/dev/null 2>&1; then
  docker image ls --format '{{.Repository}}:{{.Tag}}' | grep "^${IMAGE}:" | xargs -r docker image rm >/dev/null || true
fi
if [ "${DELETE_LOCAL_KEYS:-0}" = 1 ]; then
  rm -f "$PRIVATE_KEY" "$PUBLIC_KEY" "$DEPLOYMENT_ENV"; log "local keys removed"
fi
log "teardown complete. Remaining: the project itself (delete it when the trial ends)."
