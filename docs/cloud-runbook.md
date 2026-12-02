# Google Cloud setup and deployment — owner approval required
## First preflight (read-only except local auth)
Preflight has two phases. Phase A (this section, before any cloud work): auth/ADC, credited billing, project, permissions, regions and Gemini Enterprise eligibility. Phase B (after owner-approved provisioning): required APIs and infrastructure. Each item is PASS, FAIL, PENDING_SETUP or BLOCKED; a disabled API or not-yet-created resource is PENDING_SETUP, not FAIL. Gemini Enterprise access failure is BLOCKED and blocks only A25/A30, not authorized Live API work.
Run in terminal; owner performs login, MFA and console choices. Do not paste tokens or billing identifiers into chat or commit them.
```bash
gcloud version
gcloud auth login
gcloud auth application-default login
gcloud projects list
# Owner chooses dedicated project, then:
export PROJECT_ID='YOUR_DEDICATED_PROJECT_ID'
gcloud config set project "$PROJECT_ID"
gcloud billing projects describe "$PROJECT_ID"
gcloud services list --enabled --project "$PROJECT_ID"
# Optional after ADC creation, if permission allows:
gcloud auth application-default set-quota-project "$PROJECT_ID"
```
Check https://console.cloud.google.com/billing for credit balance, expiry, eligible SKUs and project linkage. Do not create another paid billing account. Check https://console.cloud.google.com/gemini-enterprise for app/subscription/admin access; trial terms and separate licensing are not assumed covered. Confirm region availability for `gemini-3.8-live` (Standard PayGo listed for asia-south1, us-central1, us, eu — re-verify), Firestore, Agent Runtime and Cloud Run; core region is `asia-south1` (Mumbai), the Gemini Enterprise app is `global`, and only the Enterprise adapter Runtime moves to `us-central1` if Enterprise access is US-restricted. Keep regional endpoints compatible; if existing Firestore location is immutable, don't delete it. Record selection in STATUS.md. Check owner portal instructions and exact deadline.

## Enable services and create infrastructure only after owner review
Use explicit project flags. Required API candidates: aiplatform.googleapis.com, discoveryengine.googleapis.com (Gemini Enterprise registration), run.googleapis.com, firestore.googleapis.com, cloudtasks.googleapis.com, sheets.googleapis.com, calendar-json.googleapis.com, artifactregistry.googleapis.com, cloudbuild.googleapis.com, secretmanager.googleapis.com, logging.googleapis.com, iamcredentials.googleapis.com and identitytoolkit.googleapis.com (Firebase Authentication / Identity Platform). Check official docs for current service names and required Runtime/Enterprise APIs. Only enable necessary ones, optional Gmail/Chat disabled. Kiro generates a reviewed `infra/setup.sh` with dry-run/print mode, no default destructive actions, verifies each API before use. Avoid broad editor/owner roles.

## Identity and Workspace integration
- Use separate least-privilege service identities: (1) **Cloud Run runtime SA** with Firestore read/write, Live model access, Cloud Tasks enqueue, act-as for the task caller and restricted secret access; (2) **Cloud Tasks caller SA** used by the authenticated queue, validated at `/internal/tasks/execute` by OIDC issuer, audience and authorized identity; (3) **Enterprise adapter Runtime SA** with permission only to invoke the shared backend `/internal/enterprise/*`, holding **no** Firestore/Sheets/Calendar/Tasks or approval permissions; plus the **Agent Runtime service agent** as the platform requires. `ENTERPRISE_ADAPTER_SA` and `TASK_CALLER_SERVICE_ACCOUNT` are email-allowlisted and their OIDC audience (`INTERNAL_AUDIENCE` = the service URL) is checked by a verifier independent of Firebase. The draft-capable, execution-restricted Enterprise adapter takes end-user identity only from the trusted platform invocation context, never from LLM output or tool arguments, and the backend maps it to a fixed Firebase UID through `ENTERPRISE_USER_MAP`; direct Agent Runtime invocation is restricted by reasoning-engine IAM to the owner and the Gemini Enterprise service agent. Registration per the official admin guide (needs the Gemini Enterprise Admin role, the Discovery Engine API and an existing Enterprise app; Enterprise forwards the end-user email to the adapter). Exact predefined roles verified against current docs, not guessed. No exported service account key. Local ADC should use the same scoped identity/impersonation or authorized test credentials, not personal data.
- Owner creates dedicated Google Sheet (header row + protected/controlled ledger rows) and secondary test Calendar, shares only with connector identity with needed edit access. As done on 2 Dec 2026 (D8, D9): the owner created the Sheet "FieldVoice Demo Ledger" and shared it only with the `fv-run` SA, because a service-account-created Sheet fails with PERMISSION_DENIED (the SA cannot create Drive files); the Calendar "FieldVoice Payment Reminders" was created by `fv-run` and shared read-only to the owner. No domain-wide delegation, no SA keys. Until `SHEETS_SPREADSHEET_ID` / `CALENDAR_ID` are configured, those connectors report PENDING_SETUP as FAILED, never success. Verify service-account tokens have Workspace API scopes, not just cloud-platform scope. Workspace admin policy may block sharing; fallback is explicitly consented OAuth user auth to test account with narrowly scoped tokens in Secret Manager, not domain-wide delegation. Prove read/write on test resources before integration. No real client names or payments. No event attendees or emails in demo.
- Owner creates the two dedicated Firebase Authentication / Identity Platform email/password test accounts (Worker, Manager) in the Firebase/Identity Platform console and sets roles via a Firebase Admin custom claim or the immutable-UID server allowlists `WORKER_UIDS` / `MANAGER_UIDS` (email is display only); self sign-up is disabled at the Identity Platform level (verified: `signUp` returns `ADMIN_ONLY_OPERATION`). The backend verifies the Firebase ID token with the Firebase Admin SDK on every protected REST endpoint and at WS connect (WS uses a short-lived one-use ticket minted from a verified ID token). Reviewer access coordinated separately; never publicly expose unprotected mutation endpoints or debug failure injection.

## Configuration contract (.env.example to generate)
Backend Cloud Run env contract as implemented (`backend/app/config.py`):
```
APP_MODE=cloud                      # local_mock for the labeled MOCK mode
GOOGLE_CLOUD_PROJECT=
FIREBASE_PROJECT_ID=
FIREBASE_WEB_API_KEY=               # restricted browser key; not a secret
WORKER_UIDS=                        # immutable Firebase UIDs, comma-separated
MANAGER_UIDS=                       # immutable Firebase UIDs, comma-separated
ALLOWED_ORIGINS=                    # strict CORS / WS Origin allowlist
PWA_BASE_URL=                       # base for Enterprise deep links
INTERNAL_AUDIENCE=                  # OIDC audience = the Cloud Run service URL
ENTERPRISE_ADAPTER_SA=              # allowlisted adapter SA email(s)
ENTERPRISE_USER_MAP=                # email=UID entries; UID must be in WORKER_UIDS
TASK_CALLER_SERVICE_ACCOUNT=        # fv-tasks SA email
TASKS_QUEUE=fv-actions
TASKS_LOCATION=asia-south1
SHEETS_SPREADSHEET_ID=
SHEETS_LEDGER_TAB=Ledger
CALENDAR_ID=
LIVE_MODEL=gemini-3.8-live
LIVE_LOCATION=asia-south1
MAX_VOICE_SESSION_SECONDS=300
CHALLENGE_TTL_SECONDS=120
ARM_WINDOW_SECONDS=30
HOLD_DURATION_MS=1500
# Test only, never set in the deployed demo:
FAULT_INJECT=                       # e.g. raise_claim:1; honoured only with FAULT_INJECTION_ALLOWED=true
FAULT_INJECTION_ALLOWED=false
```
Cloud_Mode readiness fails if any of `GOOGLE_CLOUD_PROJECT`, `FIREBASE_PROJECT_ID`, `WORKER_UIDS`, `MANAGER_UIDS`, `ALLOWED_ORIGINS`, `INTERNAL_AUDIENCE`, `LIVE_MODEL`, `LIVE_LOCATION` is missing, if the two UID lists overlap, or if `FAULT_INJECT` is set without `FAULT_INJECTION_ALLOWED`. The Enterprise adapter Runtime uses its own env (`GOOGLE_CLOUD_LOCATION=global` for `gemini-3.8-flash` model calls; D9). Liveness is `/livez` because Cloud Run reserves `/healthz` at its frontend.
Fallback model only with recorded owner approval: `LIVE_MODEL=gemini-live-2.5-flash-native-audio`, `LIVE_LOCATION=us-central1` (retires 13 Dec 2026, label evidence as fallback).
Never store secrets in committed .env, client env, logs, ZIP or screenshots. Use ADC/Secret Manager. Actual names may be adjusted to match implementation; document differences.

## Deployment sequence
1. Verify local real model smoke before deployment. Build container, run unit tests and browser smoke. Build/registry resources need approval. Deploy Cloud Run from reviewed script (region/project/service identity explicit, min instances 0, max initially 1–2, bounded concurrency, e.g. request timeout 600 seconds; adjust for voice session and current limits). Cloud Run WSS reconnect is required; Firestore durable state, not memory only. No anonymous access unless explicitly approved and app-layer auth enforced (owner approved `allUsers` `roles/run.invoker` on the `fieldvoice` service only on 2 Dec 2026, D8; `--ingress=all`; app-level auth on every protected route); document how browser auth works under selected Cloud Run ingress. Configure secrets and queue targets after deployment. Verify actual health and authenticated app URL.
2. Run Firestore synthetic seed, Sheets headers and Calendar smoke with owner approval. Avoid overwriting existing data. Real tests use distinct workflow IDs and dedicated resources. Execute all four actions and independently read back.
3. Follow official Agent Runtime ADK quickstart; deploy shared workflow adapter with dedicated identity; verify invocation. Follow Enterprise registration admin guide, capture actual registered agent view and invocation. Verify BIDI runtime option only if current supported model/region/ADK combination passes. If text adapter needed, explicitly disclose UI difference and actual scope. Enterprise license unavailable = escalation to organizer, not automatic paid subscription; the owner approved the Gemini Enterprise free trial only (no paid commitment or auto-conversion, D8). The adapter Runtime runs as the `fv-adapter` SA; obsolete FieldVoice spike resources are removed only when positively identified (D8). No separate agent merely for scoring.
4. Generate `infra/cleanup.sh` listing exact resources first, owner-confirmed deletion only; never delete billing account or shared project blindly. Remove demo data/test events after contest when authorized. Keep evidence and stop unused Runtime/Cloud Run resources as applicable.

## Budget controls
The deck budget is $50–80 planning only (model $25–40, Cloud Run $5–10, Runtime $0–5, Firestore/Tasks/Logging $5–10, buffer ~$15; total approx $50–80). Runtime line assumes limited active hours, not quote or guaranteed free usage. Verify current pricing, quotas and license eligibility. The billing account currency is INR, so the budget is INR 8,800 (~US$100), scoped to project `fieldvoice-agentforge` (`projects/683025029361`) and measuring gross usage before promotional credits (`creditTypesTreatment=EXCLUDE_ALL_CREDITS`). Alerts at 25/50/75/90%; alerts can lag up to ~1 day and are **not** caps. Owner-approved step (owner runs; needs `roles/billing.admin` on the billing account, and `gcloud services enable billingbudgets.googleapis.com`):

```bash
# OWNER APPROVAL REQUIRED. Replace BILLING_ACCOUNT_ID; verify current flags with: gcloud billing budgets create --help
gcloud billing budgets create \
  --billing-account="BILLING_ACCOUNT_ID" \
  --display-name="FieldVoice credit" \
  --budget-amount=8800INR \
  --filter-projects=projects/683025029361 \
  --credit-types-treatment=exclude-all-credits \
  --threshold-rule=percent=0.25 \
  --threshold-rule=percent=0.50 \
  --threshold-rule=percent=0.75 \
  --threshold-rule=percent=0.90
```
See https://cloud.google.com/billing/docs/how-to/budgets . Restrict model sessions, maximum instances/concurrency, request size, retry attempts, logging volume. Pause *new* billable work at observed gross usage of INR 6,600 (75%) pending owner review; inspect billing daily, avoid idle dedicated resources, do not spend remainder unnecessarily. No GPU or other services not required.
