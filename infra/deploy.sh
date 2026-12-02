#!/usr/bin/env bash
# Build and deploy FieldVoice to Cloud Run (asia-south1). Dry-run by default; prints every command.
# Usage: infra/deploy.sh [--apply] [--tag vN]
# Requires: gcloud auth as the project owner; project resources from docs/cloud-runbook.md.
set -euo pipefail

APPLY=0; TAG="v$(date +%Y%m%d%H%M)"
while [[ $# -gt 0 ]]; do case "$1" in --apply) APPLY=1;; --tag) TAG="$2"; shift;; *) echo "unknown arg $1"; exit 2;; esac; shift; done

P="${GOOGLE_CLOUD_PROJECT:-fieldvoice-agentforge}"
R="${REGION:-asia-south1}"
IMG="${R}-docker.pkg.dev/${P}/fieldvoice/app:${TAG}"
URL="${SERVICE_URL:-https://fieldvoice-683025029361.asia-south1.run.app}"

# Non-secret configuration. UIDs/IDs are identifiers, not credentials. No passwords or keys here.
ENV_VARS=(
  "APP_MODE=cloud" "GOOGLE_CLOUD_PROJECT=${P}" "FIREBASE_PROJECT_ID=${P}"
  "LIVE_MODEL=${LIVE_MODEL:-gemini-3.8-live}" "LIVE_LOCATION=${LIVE_LOCATION:-asia-south1}"
  "WORKER_UIDS=${WORKER_UIDS:?set WORKER_UIDS}" "MANAGER_UIDS=${MANAGER_UIDS:?set MANAGER_UIDS}"
  "ALLOWED_ORIGINS=${URL}" "PWA_BASE_URL=${URL}" "INTERNAL_AUDIENCE=${URL}"
  "FIREBASE_WEB_API_KEY=${FIREBASE_WEB_API_KEY:?set FIREBASE_WEB_API_KEY (restricted browser key)}"
  "ENTERPRISE_ADAPTER_SA=fv-adapter@${P}.iam.gserviceaccount.com"
  "ENTERPRISE_USER_MAP=${ENTERPRISE_USER_MAP:?set ENTERPRISE_USER_MAP email=uid}"
  "TASK_CALLER_SERVICE_ACCOUNT=fv-tasks@${P}.iam.gserviceaccount.com" "TASKS_QUEUE=fv-actions" "TASKS_LOCATION=${R}"
  "SHEETS_SPREADSHEET_ID=${SHEETS_SPREADSHEET_ID:-}" "SHEETS_LEDGER_TAB=Ledger" "CALENDAR_ID=${CALENDAR_ID:-}"
  "MAX_VOICE_SESSION_SECONDS=300" "CHALLENGE_TTL_SECONDS=120" "ARM_WINDOW_SECONDS=30" "HOLD_DURATION_MS=1500"
)
ENV_JOINED="$(IFS="|"; echo "${ENV_VARS[*]}")"

run() { echo "+ $*"; if [[ $APPLY -eq 1 ]]; then "$@"; fi; }

echo "Project ${P} region ${R} image ${IMG} (apply=${APPLY})"
run gcloud builds submit --tag "${IMG}" --project="${P}" --region="${R}"
run gcloud run deploy fieldvoice --image="${IMG}" --region="${R}" --project="${P}" \
  --service-account="fv-run@${P}.iam.gserviceaccount.com" \
  --min-instances=0 --max-instances=2 --concurrency=20 --timeout=600 --memory=1Gi --cpu=1 \
  --set-env-vars="^|^${ENV_JOINED}"
echo "Public invoker (owner-approved 2 Dec 2026; app-level auth on every protected route):"
run gcloud run services add-iam-policy-binding fieldvoice --region="${R}" --project="${P}" \
  --member=allUsers --role=roles/run.invoker
[[ $APPLY -eq 1 ]] && curl -fsS "${URL}/readyz" && echo
[[ $APPLY -eq 0 ]] && echo "DRY RUN only. Re-run with --apply."
