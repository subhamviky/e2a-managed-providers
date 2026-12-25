#!/usr/bin/env bash
# Owner-run: build, push and deploy the JWT-authenticated A2A specialist to Cloud Run.
# Hands-on example on synthetic data, not production. Zero-spend settings:
# min 0 / max 1 instances, request-based CPU, no load balancer, no static IP.
# Usage: PROJECT_ID=... REGION=... ./deploy.sh      (see README.md first)
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

preflight() {
  log "pre-flight (best effort; a check that cannot run is reported, not assumed)"
  command -v gcloud >/dev/null || { echo "gcloud not found"; exit 1; }
  command -v docker >/dev/null || { echo "docker not found"; exit 1; }
  command -v openssl >/dev/null || { echo "openssl not found"; exit 1; }
  docker info >/dev/null 2>&1 || { echo "docker daemon not running"; exit 1; }
  [ -n "$(gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null)" ] \
    || { echo "no active gcloud account: run gcloud auth login"; exit 1; }
  gc projects describe "$PROJECT_ID" --format='value(projectId)' >/dev/null \
    || { echo "project $PROJECT_ID not found or not accessible"; exit 1; }
  log "billing enabled: $(gc billing projects describe "$PROJECT_ID" --format='value(billingEnabled)' 2>/dev/null || echo 'could not check')"
  local found=0 out
  check() {  # $1 = description, rest = gcloud args; lists hourly-billed resources
    local what="$1"; shift
    if out="$(gc "$@" --format='value(name)' 2>/dev/null)"; then
      if [ -n "$out" ]; then echo "  FOUND $what:"; printf '    %s\n' "${out//$'\n'/$'\n    '}"; found=1
      else echo "  none: $what"; fi
    else echo "  not checked (API disabled or no permission): $what"; fi
  }
  check "static IP addresses" compute addresses list
  check "load balancer forwarding rules" compute forwarding-rules list
  check "GKE clusters" container clusters list
  check "Cloud SQL instances" sql instances list
  check "Compute Engine VMs" compute instances list
  # Same rule as check() above: a refused list is "not checked", never
  # silently clean (EMP-013).
  if out="$(gc run services list --format='value(metadata.name,spec.template.metadata.annotations."autoscaling.knative.dev/minScale")' 2>/dev/null)"; then
    if echo "$out" | awk '$2 != "" && $2 != "0" {bad=1} END {exit !bad}'; then
      echo "  FOUND Cloud Run services with min instances > 0:"; printf '    %s\n' "${out//$'\n'/$'\n    '}"; found=1
    else echo "  none: Cloud Run services with min instances > 0"; fi
  else echo "  not checked (API disabled or no permission): Cloud Run services with min instances > 0"; fi
  if [ "$found" = 1 ]; then
    echo "pre-flight found resources that bill while idle; resolve them before deploying"; exit 1
  fi
}

keys() {
  if [ ! -f "$PRIVATE_KEY" ]; then
    log "generating a local RS256 key pair in $LOCAL_DIR (gitignored; the private key never leaves this machine)"
    mkdir -p "$LOCAL_DIR"; chmod 700 "$LOCAL_DIR"
    (umask 077; openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "$PRIVATE_KEY" 2>/dev/null)
    openssl pkey -in "$PRIVATE_KEY" -pubout -out "$PUBLIC_KEY"
  fi
}

preflight
read -r -p "Deploy $SERVICE to project $PROJECT_ID in $REGION (public URL, JWT-gated)? Type yes: " answer
[ "$answer" = "yes" ] || { echo "aborted"; exit 1; }
keys

log "enabling APIs"
gc services enable run.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com iam.googleapis.com

log "Artifact Registry repository $AR_REPO"
gc artifacts repositories describe "$AR_REPO" --location "$REGION" >/dev/null 2>&1 \
  || gc artifacts repositories create "$AR_REPO" --repository-format=docker --location "$REGION" \
       --description="concrete-a2a hands-on example; delete with teardown.sh"

log "building and pushing the image (local docker build, linux/amd64)"
TAG="$(git -C "$REPO_ROOT" rev-parse --short HEAD)"
gcloud auth configure-docker "${REGION}-docker.pkg.dev" --quiet
docker build --platform linux/amd64 -f "$HERE/Dockerfile" -t "$IMAGE:$TAG" "$REPO_ROOT"
# Pushes from Cloud Shell to Artifact Registry were refused at the TCP level on two owner runs
# ("dial tcp ...:443: connect: connection refused") and succeeded on a later attempt. Retry a few times.
for attempt in 1 2 3 4 5; do
  docker push "$IMAGE:$TAG" && break
  [ "$attempt" = 5 ] && { echo "docker push failed 5 times; re-run deploy.sh later"; exit 1; }
  log "docker push failed; retrying in 20 s (attempt $attempt of 5)"
  sleep 20
done
DIGEST_REF="$(docker inspect --format='{{index .RepoDigests 0}}' "$IMAGE:$TAG")"

log "Secret Manager: public key only"
gc secrets describe "$SECRET" >/dev/null 2>&1 \
  || gc secrets create "$SECRET" --replication-policy=automatic
if ! gc secrets versions access latest --secret "$SECRET" 2>/dev/null | cmp -s - "$PUBLIC_KEY"; then
  gc secrets versions add "$SECRET" --data-file="$PUBLIC_KEY"
fi

log "runtime service account with secretAccessor on this secret only"
gc iam service-accounts describe "$SA_EMAIL" >/dev/null 2>&1 \
  || gc iam service-accounts create "$SA_NAME" --display-name="concrete-a2a Cloud Run runtime"
# A new service account can take a few seconds to be visible to Secret Manager (seen on an owner run:
# "Service account ... does not exist"). Retry the binding a few times before giving up.
for attempt in 1 2 3 4 5 6; do
  if gc secrets add-iam-policy-binding "$SECRET" \
       --member="serviceAccount:$SA_EMAIL" --role=roles/secretmanager.secretAccessor >/dev/null; then
    break
  fi
  [ "$attempt" = 6 ] && { echo "could not grant secretAccessor to $SA_EMAIL"; exit 1; }
  log "service account not visible yet; retrying in 10 s (attempt $attempt of 6)"
  sleep 10
done

# Cloud Run's deterministic URL format; checked against status.url after deploy.
PROJECT_NUMBER="$(gc projects describe "$PROJECT_ID" --format='value(projectNumber)')"
PUBLIC_URL="https://${SERVICE}-${PROJECT_NUMBER}.${REGION}.run.app"

# CONCRETE_A2A_LIMIT_CONCURRENCY (16) stays above --concurrency (8): uvicorn
# counts idle keep-alive connections too and 503s at its limit (EMP-015).
log "deploying $SERVICE (min 0, max 1, concurrency 8, uvicorn limit 16, request-based CPU)"
gc run deploy "$SERVICE" --region "$REGION" --image "$DIGEST_REF" \
  --service-account "$SA_EMAIL" --port 8080 \
  --min-instances 0 --max-instances 1 --concurrency 8 \
  --cpu 1 --memory 512Mi --timeout 30 --cpu-throttling --no-cpu-boost \
  --ingress all --allow-unauthenticated \
  --set-secrets "CONCRETE_A2A_JWT_PUBLIC_KEY=${SECRET}:latest" \
  --set-env-vars "CONCRETE_A2A_PUBLIC_URL=${PUBLIC_URL},CONCRETE_A2A_JWT_ISSUER=${ISSUER},CONCRETE_A2A_JWT_AUDIENCE=${PUBLIC_URL},CONCRETE_A2A_LIMIT_CONCURRENCY=16"

ACTUAL_URL="$(gc run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')"
if [ "$ACTUAL_URL" != "$PUBLIC_URL" ]; then
  log "service URL is $ACTUAL_URL, not the predicted $PUBLIC_URL: updating the card URL and audience"
  PUBLIC_URL="$ACTUAL_URL"
  gc run services update "$SERVICE" --region "$REGION" \
    --update-env-vars "CONCRETE_A2A_PUBLIC_URL=${PUBLIC_URL},CONCRETE_A2A_JWT_AUDIENCE=${PUBLIC_URL}"
fi

umask 077
cat > "$DEPLOYMENT_ENV" <<ENV
URL=$PUBLIC_URL
AUDIENCE=$PUBLIC_URL
ISSUER=$ISSUER
IMAGE=$DIGEST_REF
DEPLOYED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
ENV
log "deployed: $PUBLIC_URL"
log "next: ./smoke.sh, then ./capture_evidence.sh, then ./teardown.sh (keep it up only for hours)"
