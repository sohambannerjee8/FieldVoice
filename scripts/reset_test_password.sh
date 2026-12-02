#!/usr/bin/env bash
# Owner-only: rotate the password of a FieldVoice test account and store it in Secret Manager.
# The new password is never printed. Usage: scripts/reset_test_password.sh worker|manager
set -euo pipefail
ROLE="${1:?worker or manager}"; P="${GOOGLE_CLOUD_PROJECT:-fieldvoice-agentforge}"
case "$ROLE" in
  worker) UID_="${WORKER_UID:?set WORKER_UID (Firebase UID of the worker test account)}" ;;
  manager) UID_="${MANAGER_UID:?set MANAGER_UID (Firebase UID of the manager test account)}" ;;
  *) echo "role must be worker or manager"; exit 2 ;;
esac
PW="$(python3 -c 'import secrets;print(secrets.token_urlsafe(18))')"
TOKEN="$(gcloud auth print-access-token)"
python3 - "$P" "$UID_" "$PW" "$TOKEN" <<'EOF'
import json, sys, urllib.request
p, uid, pw, tok = sys.argv[1:]
req = urllib.request.Request(f"https://identitytoolkit.googleapis.com/v1/projects/{p}/accounts:update",
    data=json.dumps({"localId": uid, "password": pw}).encode(), method="POST",
    headers={"Authorization": f"Bearer {tok}", "x-goog-user-project": p, "Content-Type": "application/json"})
r = json.load(urllib.request.urlopen(req))
print("password updated for", r.get("email"))
EOF
printf "%s" "$PW" | gcloud secrets versions add "fv-${ROLE}-password" --data-file=- --project="$P" --format="value(name)"
unset PW TOKEN
echo "Retrieve with: gcloud secrets versions access latest --secret=fv-${ROLE}-password --project=$P"
