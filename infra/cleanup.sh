#!/usr/bin/env bash
# List (default) or delete FieldVoice demo resources in project fieldvoice-agentforge ONLY.
# Deletion requires --apply AND typing the project ID. Never touches the billing account,
# other projects, or the Firestore database itself (location is immutable; data cleanup is separate).
set -euo pipefail
P="${GOOGLE_CLOUD_PROJECT:-fieldvoice-agentforge}"; R=asia-south1; APPLY=0
[[ "${1:-}" == "--apply" ]] && APPLY=1

echo "== Resources in ${P} (listing)"
gcloud run services list --project="$P" --region="$R" --format="value(metadata.name)" || true
gcloud tasks queues list --project="$P" --location="$R" --format="value(name)" || true
gcloud artifacts repositories list --project="$P" --location="$R" --format="value(name)" || true
gcloud storage buckets list --project="$P" --format="value(name)" | grep agentstaging || true
gcloud secrets list --project="$P" --format="value(name)" | grep -E "^fv-" || true
gcloud iam service-accounts list --project="$P" --format="value(email)" | grep -E "^fv-" || true
echo "Agent Runtime engines (asia-south1):"
curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://${R}-aiplatform.googleapis.com/v1/projects/${P}/locations/${R}/reasoningEngines" \
  | python3 -c "import sys,json;[print(' ',e['name'],e.get('displayName')) for e in json.load(sys.stdin).get('reasoningEngines',[])]"
echo "Gemini Enterprise app: projects/${P}/locations/global/collections/default_collection/engines/${ENTERPRISE_APP_ID:-<your-enterprise-app-id>}"

if [[ $APPLY -ne 1 ]]; then echo "LIST ONLY. Re-run with --apply to delete (asks for confirmation)."; exit 0; fi
read -r -p "Type the project ID (${P}) to delete the resources above: " ans
[[ "$ans" == "$P" ]] || { echo "aborted"; exit 1; }
gcloud run services delete fieldvoice --region="$R" --project="$P" --quiet || true
gcloud tasks queues delete fv-actions --location="$R" --project="$P" --quiet || true
for e in $(curl -s -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://${R}-aiplatform.googleapis.com/v1/projects/${P}/locations/${R}/reasoningEngines" \
  | python3 -c "import sys,json;[print(e['name']) for e in json.load(sys.stdin).get('reasoningEngines',[]) if e.get('displayName')=='FieldVoice Enterprise adapter']"); do
  curl -s -X DELETE -H "Authorization: Bearer $(gcloud auth print-access-token)" "https://${R}-aiplatform.googleapis.com/v1/${e}?force=true" >/dev/null && echo "deleted $e"
done
gcloud artifacts repositories delete fieldvoice --location="$R" --project="$P" --quiet || true
gcloud storage rm -r "gs://${P}-agentstaging-${R}" || true
echo "Done. Budget, project, Identity Platform users, Firestore data, Sheet and Calendar are left for manual review."
