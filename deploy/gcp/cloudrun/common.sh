# Shared settings for the owner-run Cloud Run scripts. Source it; do not run it.
# Nothing here is hard-coded to a project: PROJECT_ID and REGION must be set.
# shellcheck disable=SC2034  # variables are used by the scripts that source this file
set -euo pipefail

: "${PROJECT_ID:?set PROJECT_ID (your Google Cloud project id)}"
: "${REGION:?set REGION (for example us-central1)}"
SERVICE="${SERVICE:-concrete-a2a}"
AR_REPO="${AR_REPO:-concrete-a2a}"
SECRET="${SECRET:-concrete-a2a-jwt-public-key}"
SA_NAME="${SA_NAME:-concrete-a2a-run}"
ISSUER="${ISSUER:-concrete-a2a-owner-local}"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${AR_REPO}/${SERVICE}"

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$HERE/../../.." && pwd)"
LOCAL_DIR="$HERE/.local"          # private key and deployment.env; gitignored
EVIDENCE_DIR="$HERE/evidence"     # captured evidence; gitignored
PRIVATE_KEY="$LOCAL_DIR/jwt-private.pem"
PUBLIC_KEY="$LOCAL_DIR/jwt-public.pem"
DEPLOYMENT_ENV="$LOCAL_DIR/deployment.env"

gc() { gcloud --project "$PROJECT_ID" --quiet "$@"; }
log() { printf '[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
