# Design Document

## Overview

FieldVoice is a voice-first delivery-update workflow for field workers who speak Hindi, English or Hinglish. A Worker speaks a delivery report; the Voice_Agent (Gemini Live via ADK, hosted by the Backend) grounds the report against synthetic Master_Data, asks targeted clarification questions and reads back a validated Draft. The Backend owns validation, session identity, approval, execution and Receipts. No business write occurs until a Worker performs explicit two-stage human authorization (a spoken affirmative that only *arms* the workflow, then a hold-to-confirm or accessible confirm that authorizes execution). A successful authenticated confirmation creates an immutable Approved_Action_Plan; from it, the Executor runs up to four idempotent Business_Actions (update_ledger in Google Sheets, log_visit in Firestore, raise_claim in the Demo_Claims_Adapter when damage > 0, set_reminder in Google Calendar), verifies each external outcome by read-back and returns a truthful per-action Receipt with an immutable audit trail for the Manager.

This document rewrites the superseded single-stage design to match the owner decisions D0–D9 in `docs/decision-log.md`: the two-stage approval state machine (D4), `gemini-3.8-live` in `asia-south1` (D1, D2), Firebase Auth / Identity Platform (D3), the draft-capable, execution-restricted Gemini Enterprise adapter (D5), the budget/evidence rules (D6) and the 2 Dec 2026 targeted corrections (D7: two-phase preflight, approved-action-plan execution authority, fenced leases, EXPIRED recovery, trusted Enterprise identity, UID allowlist and Cloud Run invoker, project-scoped gross-usage budget), the Owner authorizations (D8) and the implementation decisions made during the build (D9). It preserves the valuable technical content of the prior design: one same-origin container, ADK run_live on Cloud Run, deterministic action keys `hash(workflow_id:version:action_type)`, Sheets reserved-row fixed-range RAW update with read-back, deterministic base32hex Calendar event IDs, Cloud Tasks OIDC worker, no external API calls inside Firestore transactions, money in integer paise and an injected server clock.

**Scope guard.** One delivery workflow, synthetic data only, one deployable UI/API container, no extra databases or agents beyond the required Enterprise adapter. FieldVoice is not integrated with a real ERP and settles no payments or claims.

**Verification note.** Exact ADK/SDK import names, ADK 2.x live APIs, `custom_vocabulary` support, Agent Runtime bidirectional streaming and Gemini Enterprise licensing are **not asserted as fact here**; each is marked "verify in spike" and gated by the two-phase preflight (Requirement 1) and the model spike (Requirement 2, A01). Model, SDK and region facts were checked against official docs on 2 Dec 2026 and must be re-verified during preflight because availability changes.

## Architecture

```mermaid
flowchart TD
  subgraph Browser["React TS PWA (same-origin)"]
    UI[Speak / Confirm / Receipt / Manager screens]
    AW[AudioWorklet 16kHz capture / 24kHz playback]
  end
  subgraph CR["Cloud Run container (asia-south1)"]
    API[FastAPI REST + WS]
    AUTH[Auth_Service: Firebase Admin verify, roles, ownership]
    VOICE[Voice session: ADK run_live bridge]
    WF[Workflow_Engine: validation, state, Canonical_Hash]
    APPR[Approval_Service: arm, challenge, confirm]
    EXE[Executor: action dispatch + verify]
    AUD[Audit + Receipt]
  end
  L[Gemini Live gemini-3.8-live via Vertex/Agent Platform ADC]
  F[(Firestore: workflows, approvals, actions, audit, visits, claims, reservations, counters)]
  Q[Cloud Tasks queue - OIDC worker]
  S[Google Sheets ledger - fixed row]
  C[Google Calendar - dedicated test calendar]
  ENT[Gemini Enterprise app - global]
  RT[Registered ADK adapter on Agent Runtime]

  UI <-->|HTTPS + WSS, Firebase ID token / WS ticket| API
  AW <-->|PCM frames| API
  API --> AUTH
  API --> VOICE
  VOICE <-->|run_live bidi audio + tool calls| L
  VOICE --> WF
  API --> WF
  WF --> APPR
  APPR --> EXE
  EXE -->|/internal/tasks/execute OIDC| Q
  Q -->|OIDC call back| EXE
  WF --> F
  APPR --> F
  EXE --> F
  EXE --> S
  EXE --> C
  AUD --> F
  ENT --> RT
  RT -->|/internal/enterprise/* OIDC, draft-only, no approve/execute| API
```

**Key principles.**
- **Server is the authority.** The Voice_Agent and the Enterprise_Adapter may look up data, propose/update Drafts, request clarification and read back. They may never arm, confirm, execute, retry or supply identity/role. All such checks run in the Backend independent of any model output (Req 8, 9.6, 15.4).
- **One same-origin container.** The PWA static assets and the FastAPI API ship in a single Cloud Run service so the browser speaks to the same origin for HTTPS, WSS and auth (Req 18.1). Write credentials live only server-side (Req 15.8).
- **Durable state, not conversation memory.** The Draft and its version are persisted in Firestore; a dropped Live session is reconnected or restarted and the same Draft is rehydrated (Req 4).
- **Fail closed.** Missing/malformed config, auth errors, ambiguous approvals and malformed data stop the workflow rather than guessing (Req 16.3, steering).

### Model and region configuration

`gemini-3.8-live` is reached through Vertex AI / Agent Platform with ADC on the credited project. Model ID and location come from environment configuration (`LIVE_MODEL`, `LIVE_LOCATION`); the Backend never silently downgrades or changes region. If the configured model or location is unavailable the Backend fails closed with a configuration error (Req 2.3). `gemini-3.8-live` Standard PayGo is listed for `asia-south1`, `us-central1`, `us` and `eu`; confirm in preflight ([model page](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-8-live)). The Fallback_Model `gemini-live-2.5-flash-native-audio` in `us-central1` is used only with recorded Owner approval and all affected evidence is labeled fallback with the 13 Dec 2026 retirement date (Req 2.4).

3.8 Live conventions that the design adopts ([developer guide](https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/guides/gemini-3-8-live)):
- Every tool handler returns a structured Tool_Response `{status, retryable, message, ...}`; never `{}` or `None` (Req 2.5).
- The `system_instruction` caps consecutive tool calls (no more than two without speaking) to bound retries and cost.
- Audio is 16 kHz mono PCM little-endian input, 24 kHz PCM output; transcripts require `output_audio_transcription` / `input_audio_transcription` in session config (`response_modalities` does not accept TEXT).
- Legacy `enable_affective_dialog` and `proactivity` flags are not passed (default-on in 3.8 Live).
- `custom_vocabulary` (customer names, invoice IDs) is configured **only if verified** for the selected model in the spike (Req 2.6).
- Exact ADK 2.x `run_live` surface and Gen AI SDK import names: **verify in spike** before feature work depends on them.

| Component | Region | Notes |
|---|---|---|
| Gemini Live session, Cloud Run, Firestore, Cloud Tasks, Artifact Registry, core Agent Runtime | `asia-south1` (Mumbai) | India-based workers and synthetic data; lower voice latency, residency (Req 2.7, D2) |
| Gemini Enterprise app | `global` | Enterprise apps are created in a multi-region location (Req 2.7) |
| Enterprise_Adapter Agent Runtime | `asia-south1`, moved to `us-central1` **only if** Enterprise access is restricted to US | Cross-region path documents communication, observed latency, data residency and cost in the Evidence_Ledger (Req 2.8, D2) |

Existing resource locations (for example an immutable Firestore database location) are recorded during preflight before any provisioning and never deleted to force a region (Req 1.3).

### Two-phase preflight

`scripts/preflight.sh --phase a|b` is read-only and reports each item as PASS, FAIL, PENDING_SETUP or BLOCKED (Req 1).
- **Phase A** (before any cloud work): gcloud login, ADC, dedicated project, linked credited billing account (balance/expiry Owner-entered), IAM permissions, available regions and Gemini Enterprise eligibility (app access, Admin role, Discovery Engine API). A FAIL limits work to Mock_Mode (Req 1.2).
- **Phase B** (after Owner-approved provisioning): required APIs and infrastructure (Firestore database, queue, registry, service accounts, Sheet, calendar). A disabled API or not-yet-created resource is PENDING_SETUP, not FAIL (Req 1.6, 1.7).
- **Enterprise scope.** Missing Enterprise access is BLOCKED with the exact error and blocks only A25/A30; Owner-authorized Live API development (A01) proceeds (Req 1.4).

## Components and Interfaces

### PWA (React + TypeScript, Vite)

Three Worker screens (Speak/Clarify, Confirm/Edit with Read_Back, Receipt) plus a Manager_View. An AudioWorklet resamples mic input to 16 kHz PCM and plays ordered 24 kHz output buffers, flushing stale audio on reconnect (Req 3, 4.3). Controls: stop, mute, text-input fallback, Hold_To_Confirm and an equivalent keyboard/screen-reader Accessible_Confirm (Req 3.4, 9.3). A visible MOCK banner shows whenever `APP_MODE=local_mock` (Req 16.1). The PWA states plainly that voice arming gives no speaker identification and that Hold_To_Confirm/Accessible_Confirm authorizes execution (Req 9.7). An optional static service worker caches static assets only, never API/auth/audio responses (Req 18.4).

### Auth_Service

- Validates a Firebase ID token (Identity Platform / Firebase Authentication email/password) with the Firebase Admin SDK on every protected REST endpoint and at WebSocket connection (Req 15.1). See [verify ID tokens](https://firebase.google.com/docs/auth/admin/verify-id-tokens).
- Accepts only the two dedicated test accounts (Worker, Manager), allowlisted by immutable Firebase UID (`WORKER_UIDS`, `MANAGER_UIDS`); email is used only for display, never as authority. End-user self sign-up is disabled at the Identity Platform level (verified: a `signUp` call returns `ADMIN_ONLY_OPERATION`) and the PWA has no sign-up flow (Req 15.2).
- Roles come from Firebase Admin custom claims or the trusted server UID allowlist (`MANAGER_UIDS`); any role/user ID supplied by the frontend or by a model tool argument is ignored in favour of the authenticated identity (Req 15.3, 15.4).
- An automated route-auth inventory test enumerates every registered FastAPI/WS route and asserts that each route other than the health/readiness routes (`/livez`, `/healthz`, `/readyz`) requires authentication (Req 15.10). Cloud Run reserves `/healthz` at its frontend, so deployed liveness is exposed at `/livez` (D9).
- Denies cross-owner workflow access and missing-role access, recording an Audit_Event (Req 15.5).
- Enforces strict CORS and WebSocket Origin checks and configured limits on request body size, audio stream size, session duration and request rate (Req 15.6).
- **WebSocket auth.** The browser cannot set Authorization headers on a WS handshake, so `POST /api/sessions` verifies the Firebase ID token and mints a short-lived (≤60 s), single-use WS ticket bound to actor + session. `WS /ws/voice/{session}` accepts that ticket, re-checks Origin and the session owner, and never carries a long-lived token in the URL or logs (Req 15.1, 15.6). The ticket travels as a URL query parameter and therefore appears in Cloud Run request logs; this is mitigated by the 60 s TTL and single use, and the uvicorn access log is disabled (D9).
- Rejects `/internal/tasks/*` calls lacking a valid OIDC token for the dedicated Cloud Tasks service identity (`TASK_CALLER_SERVICE_ACCOUNT`) and expected audience (`INTERNAL_AUDIENCE` = service URL) (Req 15.7).
- Rejects `/internal/enterprise/*` calls not authenticated as the Enterprise_Adapter service identity (OIDC audience = service URL + `ENTERPRISE_ADAPTER_SA` email allowlist) (Req 17.6).
- Cloud Tasks and Enterprise OIDC tokens are checked by a separate Google-ID-token verifier, independent of the Firebase verifier; a Firebase token is never accepted on `/internal/*`, and an OIDC token is never accepted on `/api/*` (Req 15.7).

### Voice session / Voice_Agent

Bridges the WS audio stream to `run_live` (ADK) / `client.aio.live.connect` against `gemini-3.8-live` — **exact surface verified in spike**. Tools exposed to the model are read-only lookups, propose/update Draft and request-clarification only; no tool can arm, confirm or execute. The `propose_draft` tool carries `reminder_consent` and `separate_new_delivery` fields, without which the hero Draft (default reminder needing consent, duplicate-invoice warning on INV-2291) could not become valid by voice (D9). The session ends at the configured limit (`MAX_VOICE_SESSION_SECONDS`, default 300 s) and captures audio only while the Worker holds the mic active (Req 3.6). Server-side Draft state is the source of truth, independent of Live conversation memory (Req 4.1).

### Workflow_Engine

Owns the state machine, validation rules, the injected server clock (Asia/Kolkata) and the Canonical_Hash. Derives `amount_minor` (integer paise) and currency INR from the matched Master_Data invoice only, never from quantity, and never records payment received (Req 5.2, 5.4). Resolves relative dates against the injected clock and renders explicit dates (Req 6.4). On any edit from AWAITING_CONFIRMATION, ARMED or EXPIRED it returns the workflow to DRAFT, increments the Draft version and recomputes the Canonical_Hash, invalidating every previously issued Approval_Token and arming (Req 10.2). Re-validating the current Draft of an EXPIRED workflow moves it to VALIDATED; a fresh Read_Back then moves it to AWAITING_CONFIRMATION with a new challenge (Req 10.9). Derives the action plan inside the confirmation transaction (Req 11.1).

### Approval_Service

Arms, issues challenges/Approval_Tokens, and confirms. Arming is a deterministic server-side check (see Data Models → arming grammar). If the arm window elapses without a confirmation, ARMED returns to AWAITING_CONFIRMATION (Req 9.10). Confirmation checks actor, workflow, version, Canonical_Hash and expiry, then in **one Firestore transaction** consumes the single-use Approval_Token, writes the immutable Approved_Action_Plan (new action plan ID), its per-action records and its Dispatch_Intent outbox record, and moves the workflow to CONFIRMED (Req 9.3, 10.5). A duplicate confirmation after a successful approval returns the existing approved result idempotently; it never changes the approved workflow or creates another plan (Req 10.7). Configurable defaults: `CHALLENGE_TTL_SECONDS=120`, `ARM_WINDOW_SECONDS=30`, `HOLD_DURATION_MS=1500`.

> **Honest limitation.** The server cannot verify a *physical* press-and-hold. `HOLD_DURATION_MS` is a client-side UX safeguard against accidental taps. The security boundary is the authenticated identity + an explicit confirmation request + a single-use server challenge bound to Draft version, Canonical_Hash and expiry. Speech arming and hold duration are UX safeguards, not biometric authentication. Arming alone never executes, so background or echoed audio can never independently authorize execution (Req 9.8, 9.9). The PWA states this (Req 9.7).

### Executor

Executes only from an immutable Approved_Action_Plan. Execution is permitted in CONFIRMED, EXECUTING and authorized recovery (PARTIAL_FAILURE retry by owner/Manager), and never on the Workflow_State name alone: every action must match the approved workflow ID, Draft version, Canonical_Hash and action plan ID, otherwise it is rejected with an Audit_Event (Req 8.1, 8.4). It verifies every external outcome by independent read-back before reporting SUCCEEDED (Req 12). Each Business_Action persists its Action_Key, action plan ID, Action_State, lease expiry, fence token, attempt count, external reference, result digest and sanitized error (Req 12.1).

- **Fenced leases.** Acquiring an Execution_Lease increments a per-action monotonic fence token in a transaction; every Action_State write is a transactional compare on that token, so a stale lease holder (for example a worker whose lease expired and was re-acquired) cannot overwrite action status (Req 12.8).
- **Reconcile before retry.** An unknown outcome is read from the deterministic destination and reconciled before any retry write (Req 12.5, 13.5).
- **Dispatch.** The P0 baseline is an in-process dispatcher that consumes the Dispatch_Intent outbox plus an authenticated manual repair path, labeled "Cloud Tasks dispatch deferred" in evidence when Cloud Tasks is not used (Req 13.7). As built (D9), Cloud_Mode enqueues one Cloud Task per plan with OIDC as the `fv-tasks` service account (audience = service URL) and the deterministic task name `plan-<plan_id>` (a duplicate enqueue is rejected), calling `/internal/tasks/execute`; if enqueue fails the plan executes inline once (labeled), and `/internal/tasks/repair` resumes Dispatch_Intents left unfinished by a crash or lost task. Mock_Mode dispatches inline only.
- No external API call is ever made inside a Firestore transaction.

### Enterprise_Adapter (draft-capable, execution-restricted)

An ADK agent deployed on Agent Runtime and registered in a Gemini Enterprise app ([registration guide](https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent)). It calls the same Workflow_Engine, validation and Firestore records as the Voice_Agent. Its tool surface is exactly: `search_customers`, `lookup_invoice`, `get_context`, `create_draft`, `update_draft` (unconfirmed only), `get_status`, `get_receipt`, `get_pwa_link` (an authenticated deep link that opens the workflow behind PWA login) (Req 17.2).

- It reaches the Backend only through `/internal/enterprise/*`, which **physically has no approve/execute/retry routes** — those handlers do not exist on that router (Req 17.3).
- The adapter's service account holds **no** Firestore/Sheets/Calendar/Cloud Tasks or approval IAM permissions (Req 17.4, A30).
- **End-user identity** comes only from the Trusted_Invocation_Context supplied by the platform (for example the ADK session/user context provided by Agent Runtime / Gemini Enterprise; **exact mechanism VERIFY IN ENTERPRISE SPIKE**). An email, user ID or role generated by the LLM or passed as a tool argument is never identity evidence. The adapter forwards the trusted identity to the Backend, which accepts it **only** when the call is authenticated as the adapter SA, maps it to a **fixed Firebase UID** through the server allowlist (`ENTERPRISE_USER_MAP`, entries `email=UID`; the UID must also be in `WORKER_UIDS`), and applies ownership checks. A missing or unmapped identity, a forged email/user ID in tool arguments, or identity headers from a non-adapter caller are rejected with an Audit_Event (Req 17.5, 17.6, 17.9).
- Direct Agent Runtime invocation is restricted by IAM on the reasoning engine to the Owner and the Gemini Enterprise service agent (Req 17.10).
- **Text reasoning model (D9).** The adapter's text model is `gemini-3.8-flash`, which is served only from the `global` endpoint (it returns 404 in `asia-south1`). The adapter Runtime stays in `asia-south1` and sets `GOOGLE_CLOUD_LOCATION=global` for model calls; this cross-endpoint path is documented in evidence. Agent Runtime deploy pickles the agent by value, so adapter configuration is read at call time, not import time.
- If Enterprise access, licensing or registration is unavailable, A25 is recorded **BLOCKED** with the exact error; no developer-API, Agent-Platform-only or Mock_Mode result is ever labeled as registered Gemini Enterprise (Req 17.8, D5).

### API contract (refined in OpenAPI)

| Method / path | Auth | Purpose |
|---|---|---|
| `POST /api/sessions` | Firebase ID token | Create/resume session; mint short-lived WS ticket |
| `WS /ws/voice/{session}` | WS ticket + Origin | Bidi audio; events: transcript delta/final, audio, draft, read_back, arm_state, confirm_required, action_status, receipt, error |
| `GET /api/workflows/{id}` | Firebase, owner | Fetch Draft + state |
| `PATCH /api/workflows/{id}/draft` | Firebase, owner | Edit Draft with expected version; bumps version, invalidates tokens |
| `POST /api/workflows/{id}/arm` | Firebase, owner | Record a voice-affirmative arm attempt (server re-evaluates grammar on final input transcription) |
| `POST /api/workflows/{id}/confirm` | Firebase, owner | Hold/accessible confirm event carrying challenge + version + hash; consumes token in one transaction |
| `POST /api/workflows/{id}/cancel` | Firebase, owner | CANCELLED before confirmation, zero writes |
| `POST /api/workflows/{id}/retry` | Firebase, owner/manager | Re-run only FAILED/RECONCILIATION_REQUIRED actions after reconcile |
| `GET /api/manager/workflows` | Firebase, manager | Manager_View audit history |
| `GET /livez`, `GET /healthz`, `GET /readyz` | none | No credential details; `/readyz` fails if Cloud_Mode config missing; Cloud Run reserves `/healthz` at its frontend, so deployed liveness uses `/livez` |
| `POST /internal/tasks/execute` | Cloud Tasks OIDC (separate verifier: audience + SA) | Executor worker callback for one approved plan |
| `POST /internal/tasks/repair` | Cloud Tasks OIDC (separate verifier: audience + SA) | Resume unfinished Dispatch_Intents from existing approved plans |
| `/internal/enterprise/*` | Adapter SA OIDC (separate verifier: audience + SA allowlist) | Draft-capable adapter ops only; no approve/execute/retry route exists |

**Cloud Run ingress and invoker.** Ingress is set explicitly to `--ingress=all`. Browser login needs a public invoker (`allUsers` with `roles/run.invoker`, or `--no-invoker-iam-check`), enabled only with Owner approval (granted 2 Dec 2026 for `allUsers` `roles/run.invoker` on the `fieldvoice` service only, D8), so that the Firebase-authenticated browser and the Google-signed OIDC internal callers (Cloud Tasks, adapter) can reach the service. The container enforces app-level auth on every protected route, and the route-auth inventory test plus a deployed smoke test verify it (Req 15.10, 18.5). The documented alternative is Cloud Run IAM-restricted ingress with an internal load balancer, rejected for the demo because it complicates browser mic access; the choice is recorded in evidence. The WS request timeout is set finite and bounded (Cloud Run WS requests are long-running HTTP, default 5 min, max 60 min; [docs](https://docs.cloud.google.com/run/docs/triggering/websockets)) (Req 18.2).

## Data Models

### Repository layout (preserved)

```
frontend/   React + TS + Vite, audio worklets, UI, Playwright e2e
backend/app/{main,config,auth,voice,agent,schemas,workflow,approval,repository,execution,integrations,audit}.py
backend/tests/   unit, PBT (Hypothesis), integration (Firestore emulator)
enterprise/   ADK Runtime adapter + registration instructions
infra/   reviewable setup/deploy/cleanup scripts (dry-run default)
scripts/   seed, smoke, measure
Dockerfile, .env.example, .gitignore, README.md, STATUS.md
```

Dependency lockfiles are pinned to the versions verified live: `google-adk` 2.15.1 with `google-genai` 2.34.0 (google-adk 2.15.1 requires `google-genai` < 3, so 3.6.1 is not used) and `fastapi` >= 0.133 as required by ADK (D9).

### Draft and Canonical_Hash

`Draft` (Pydantic): `workflow_id` (server UUID), `actor_id` (from auth), `version` (int, increments on edit), `customer_id`, `customer_display`, `invoice_id`, `delivered_qty` (int ≥ 0), `damaged_qty` (int ≥ 0), `payment_due_date` (ISO date, Asia/Kolkata), `reminder_at` (ISO datetime + zone, source flag `default|worker`), `amount_minor` (int paise, from invoice), `currency="INR"`, `action_types` (derived), `canonical_hash`, timestamps.

`Canonical_Hash = SHA-256(canonical_json(normalized_draft_fields, sorted_action_set))`. Canonicalization sorts object keys and the action set, normalizes whitespace/number formats, so the hash is independent of key order and changes iff any normalized field or the action set changes.

### Firestore collections (preserved)

`customers`, `invoices`, `workflows`, `approvals`, `action_plans`, `dispatch_intents`, `actions`, `audit_events`, `visits`, `claims`, `ledger_row_reservations`, `counters`.

- Per-action document ID = `Action_Key = hash(workflow_id ":" version ":" action_type)`; fields: action_plan_id, Action_State, lease_expiry, fence_token, attempts, external_reference, result_digest, sanitized_error, timestamps (Req 12.1).
- `action_plans` documents are immutable once written and bound to workflow ID, version, Canonical_Hash and approved action set; `dispatch_intents` is the outbox.
- Transactions are used for Draft version/CAS, approval consumption + Approved_Action_Plan + per-action records + Dispatch_Intent (a single transaction), action init, Sheets row reservation, visit/claim creation and fenced worker lease. No external API call runs inside a transaction.
- Audit_Events have immutable IDs for every state transition, approval, action attempt and authorization denial (Req 14.3).
- No bearer tokens, raw audio, passwords or secrets are stored; transcripts are kept only as a minimized Draft summary and approval evidence, with Manager-restricted access (Req 14.4, 14.5).

### Synthetic Master_Data seed

Customer C001 Sharma Traders, invoice INV-2291 (12 cartons, example outstanding `amount_minor` = 1200000 paise = INR 12,000, example only); C002 Mehta Stores with a separate invoice for negative tests. Seed script is reproducible from a clean clone (Req 16.5).

### Workflow state machine

```mermaid
stateDiagram-v2
  [*] --> DRAFT
  DRAFT --> DRAFT: missing/invalid field (clarify)
  DRAFT --> VALIDATED: all required fields valid
  VALIDATED --> AWAITING_CONFIRMATION: read-back spoken+shown
  AWAITING_CONFIRMATION --> ARMED: fresh affirmative in arm window
  AWAITING_CONFIRMATION --> CONFIRMED: hold/accessible confirm + valid token
  ARMED --> CONFIRMED: hold/accessible confirm + valid token
  ARMED --> AWAITING_CONFIRMATION: arm window expires (no confirm)
  AWAITING_CONFIRMATION --> DRAFT: draft edit (version++)
  ARMED --> DRAFT: draft edit (version++)
  EXPIRED --> DRAFT: draft edit (version++)
  AWAITING_CONFIRMATION --> CANCELLED: cancel
  ARMED --> CANCELLED: cancel
  AWAITING_CONFIRMATION --> EXPIRED: challenge TTL elapsed
  ARMED --> EXPIRED: challenge TTL elapsed
  EXPIRED --> VALIDATED: re-validate current draft (new challenge at next read-back)
  CONFIRMED --> EXECUTING: dispatch intent picked up, approved plan matches
  EXECUTING --> COMPLETED: all applicable actions SUCCEEDED/SKIPPED
  EXECUTING --> PARTIAL_FAILURE: any action FAILED/RECONCILIATION_REQUIRED
  PARTIAL_FAILURE --> EXECUTING: authorized retry, approved plan matches, reconcile first
  CANCELLED --> [*]
  EXPIRED --> [*]: abandoned
  COMPLETED --> [*]
```

| From | Event | Guard | To |
|---|---|---|---|
| DRAFT | validate | all required fields pass | VALIDATED |
| DRAFT | field missing/invalid | — | DRAFT (clarify, stays out of AWAITING_CONFIRMATION) |
| VALIDATED | read-back delivered | — | AWAITING_CONFIRMATION (new challenge issued) |
| AWAITING_CONFIRMATION | voice affirmative | fresh final user turn, in arm window, grammar match, no negation | ARMED |
| AWAITING_CONFIRMATION / ARMED | confirm | valid single-use token: actor+workflow+version+hash+not expired | CONFIRMED; token consumed, Approved_Action_Plan + per-action records + Dispatch_Intent written in one transaction |
| ARMED | hold released early | — | unchanged (stays ARMED) |
| ARMED | arm window elapsed | no confirmation received | AWAITING_CONFIRMATION (arming cleared) |
| AWAITING_CONFIRMATION / ARMED / EXPIRED | draft edit | — | DRAFT, version++, hash recomputed, every previous challenge and arm invalidated |
| AWAITING_CONFIRMATION / ARMED | cancel | before confirmation | CANCELLED (zero writes) |
| AWAITING_CONFIRMATION / ARMED | challenge TTL elapsed | — | EXPIRED (zero writes; old challenge permanently invalid) |
| EXPIRED | re-validate current draft | all required fields pass | VALIDATED (fresh read-back then issues a NEW challenge) |
| CONFIRMED / EXECUTING / COMPLETED / PARTIAL_FAILURE | duplicate confirm | prior approval succeeded | unchanged; existing approved result returned idempotently, no new plan |
| CONFIRMED | dispatch intent picked up | action matches approved workflow ID, version, hash, plan ID | EXECUTING |
| EXECUTING | all applicable done | SUCCEEDED or SKIPPED | COMPLETED |
| EXECUTING | any failure | FAILED or RECONCILIATION_REQUIRED | PARTIAL_FAILURE |
| PARTIAL_FAILURE | authorized retry | owner/Manager, approved plan matches, reconcile unknown first | EXECUTING (non-completed only) |
| CONFIRMED+ | draft edit | — | rejected; separate amendment workflow |

**Arming grammar.** A conservative allowlist of affirmative phrases (English/Hindi/Hinglish, e.g. "yes", "haan", "confirm", "theek hai") evaluated server-side on the **final** input transcription of a **fresh** user turn received **inside** the arm window. Any negation token, ambiguity, partial transcript, model/assistant-playback echo, or utterance outside the window leaves the workflow unarmed and triggers clarification. Arming never confirms and never executes (Req 9.1, 9.5). The Devanagari danda "।" is treated as punctuation; it broke voice arming in the first deployed run and is covered by a regression test (D9).

### Approval_Token

Issued at read-back; bound to `{actor_id, workflow_id, version, canonical_hash, approved_action_set, expiry}`; single-use, consumed atomically together with the Approved_Action_Plan, per-action record and Dispatch_Intent writes (Req 10.1, 10.5). Each fresh read-back issues a new token; a token from an earlier read-back, version or expiry is never revalidated (Req 10.9).

### Action derivation and connectors (preserved)

On CONFIRMED the plan is: `update_ledger`, `log_visit`, `raise_claim` iff `damaged_qty > 0`, `set_reminder` iff a payment due date is present (Req 11.1). If `damaged_qty == 0`, `raise_claim` is SKIPPED and the Receipt shows it not applicable (Req 11.3).

| Action | Implementation | Verification / retry |
|---|---|---|
| update_ledger | Transaction reserves a unique row in the dedicated locked-down demo Sheet; write the fixed range with RAW input (workflow ID, invoice, delivered/damaged, due date, `amount_minor`). No manual row reorder during demo. | Read the exact row back and compare; retry same row only; mismatch → RECONCILIATION_REQUIRED, never overwrite a foreign workflow ID ([Sheets values.update](https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/update)) |
| log_visit | Firestore doc at ID derived from Action_Key | Compare stored payload with approved payload; conflicting payload fails closed |
| raise_claim | Firestore-backed Demo_Claims_Adapter, deterministic claim ID, status OPEN, label `demo`, no real insurer | Read-back; only when `damaged_qty > 0` (Req 11.3, 11.4) |
| set_reminder | Calendar `events.insert` with a **deterministic base32hex event ID** (lowercase a–v + 0–9, length 5–1024 per Calendar rules) derived from Action_Key, on the dedicated test calendar, no attendees | GET the event ID first; verify workflow key + time; conflict/timeout → reconcile; never create a second ID ([Calendar insert](https://developers.google.com/workspace/calendar/api/v3/reference/events/insert)) |

Cloud Tasks retries only transient 429/5xx/network with bounded attempts and backoff; a permanent 4xx marks the action FAILED with a sanitized reason and stops (Req 13.3, 13.4). Unknown outcomes are read and reconciled before any retry write (Req 12.5, 13.5). Receipt status is derived only from verified external outcomes (Req 12.7).

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

These properties target the pure, deterministic Backend logic (validation, hashing, date resolution, state machine, action derivation, ID derivation, grammar) and are implemented with property-based testing (Python Hypothesis; fast-check optional for frontend reducers). External I/O (Live API, Sheets, Calendar, Firestore, Cloud Tasks, Enterprise registration) is exercised by integration and smoke tests, not PBT, and is mocked where PBT touches the logic layer.

### Property 1: Canonical hash is order-independent and change-sensitive

*For any* Draft, reordering object keys or the action set produces an identical Canonical_Hash, and changing any normalized field value or the action set produces a different Canonical_Hash.

**Validates: Requirements 10.1, 10.2**

### Property 2: Validation rejects invalid quantities and mismatched invoices

*For any* Draft where a quantity is negative or non-integer, `damaged_qty > delivered_qty`, `delivered_qty` exceeds the invoice quantity, or the invoice belongs to a different customer, the Workflow_Engine rejects the value, performs zero writes, and does not reach AWAITING_CONFIRMATION.

**Validates: Requirements 6.2, 6.3, 6.1**

### Property 3: Relative dates resolve against the injected clock

*For any* injected server date and supported relative expression, the resolved date is the correct forward-looking date in Asia/Kolkata and is rendered explicitly; with the clock at 2 Dec 2026, "Friday" resolves to 4 Dec 2026; ambiguous/invalid expressions resolve to no date and raise a clarification.

**Validates: Requirements 6.4, 6.5**

### Property 4: No business write without a matching immutable approved action plan

*For any* sequence of requests, a Business_Action executes only when an immutable Approved_Action_Plan, created by a successful authenticated confirmation, matches the action's workflow ID, Draft version, Canonical_Hash and action plan ID, and the workflow is CONFIRMED, EXECUTING or in authorized PARTIAL_FAILURE recovery; a matching state name alone never suffices, and otherwise all four destinations remain unchanged.

**Validates: Requirements 8.1, 8.3, 8.4, 10.3**

### Property 5: Any draft edit invalidates outstanding approval and arming

*For any* Draft edit after read-back (from AWAITING_CONFIRMATION, ARMED or EXPIRED), the workflow returns to DRAFT, the version increments, the Canonical_Hash is recomputed, and every previously issued Approval_Token and arming state is invalidated, including after a later re-validation and fresh read-back.

**Validates: Requirements 10.2, 10.9**

### Property 6: Confirmation is single-use under concurrency

*For any* set of duplicate or concurrent confirmations for one workflow version, exactly one Approval_Token is consumed and exactly one Approved_Action_Plan, its per-action records and one Dispatch_Intent are created in the same transaction; a duplicate after success returns the existing approved result unchanged.

**Validates: Requirements 10.5, 10.7, 14.3**

### Property 7: Voice affirmative only arms and rejects negation/ambiguity

*For any* final input transcription, the arming grammar transitions AWAITING_CONFIRMATION to at most ARMED (never to CONFIRMED or EXECUTING), and any negated, ambiguous, partial, echoed or out-of-window utterance leaves the workflow unarmed.

**Validates: Requirements 9.1, 9.2, 9.5**

### Property 8: Stale, foreign, expired or consumed approvals are rejected

*For any* confirmation carrying a stale version, mismatched hash, expired or already-consumed token, or an actor other than the workflow owner, the Approval_Service rejects it, records an Audit_Event and requires a fresh read-back.

**Validates: Requirements 10.3, 15.5**

### Property 9: Action keys and destination IDs are deterministic and stable across retries

*For any* workflow, version and action type, the Action_Key and the derived Sheets row, Firestore doc ID and base32hex Calendar event ID are a pure function of those inputs, so repeated executions target the same destination.

**Validates: Requirements 12.2, 12.3, 12.4, 12.5**

### Property 10: Calendar event IDs are always valid base32hex

*For any* Action_Key, the derived Calendar event ID uses only lowercase a–v and digits 0–9 and has length between 5 and 1024.

**Validates: Requirements 12.4**

### Property 11: Retry re-runs only non-completed actions

*For any* workflow in PARTIAL_FAILURE, an authorized retry re-runs only FAILED/RECONCILIATION_REQUIRED actions after reconciliation and leaves SUCCEEDED actions unchanged.

**Validates: Requirements 13.5**

### Property 12: Receipt status derives only from verified outcomes

*For any* executed action, the Receipt reports SUCCEEDED only after an independent read-back confirms the stored external values match the approved payload.

**Validates: Requirements 12.7, 13.1**

### Property 13: Claim action is present iff damage is positive

*For any* confirmed Draft, `raise_claim` is in the action plan iff `damaged_qty > 0`; otherwise it is SKIPPED and reported not applicable.

**Validates: Requirements 11.1, 11.3**

### Property 14: Idempotent re-execution never creates a second record

*For any* action repeated after an external success or timeout, the Executor reads the deterministic destination first and records SUCCEEDED without a second write when stored values match; a conflicting foreign record yields RECONCILIATION_REQUIRED and leaves the existing record unmodified.

**Validates: Requirements 12.5, 12.6**

### Property 15: Enterprise adapter and supplied identity cannot reach write/approve paths

*For any* adapter request, only the eight allowed read/draft operations resolve; approve/execute/retry/ledger/claim/reminder requests are denied with an Audit_Event; any role, email or user ID supplied by the frontend, a model tool argument or a non-adapter caller's header is ignored in favour of the authenticated identity; and an Enterprise call resolves to a fixed Firebase UID only from the Trusted_Invocation_Context.

**Validates: Requirements 17.3, 17.4, 17.5, 17.9, 15.4, 15.5**

### Property 16: Fenced leases: a stale lease holder cannot overwrite action status

*For any* interleaving of lease acquisitions, expiries and status writes on one Business_Action, each acquisition receives a strictly greater fence token, and any Action_State write carrying a fence token lower than the current one is rejected and leaves the stored Action_State unchanged.

**Validates: Requirements 12.8**

## Error Handling

**Fail-closed defaults.** Ambiguous approvals, authorization errors, malformed data and missing/malformed required config all stop the workflow rather than proceeding (steering; Req 16.3). `/readyz` fails and business execution is refused when Cloud_Mode config is missing or malformed (Req 16.3).

| Condition | Handling |
|---|---|
| Mic denied / network fails | PWA shows the specific error and offers text-input fallback (Req 3.5) |
| Live session drops | Reconnect or restart the Live session, rehydrate the same Draft from Firestore, clear stale audio, keep exactly one Draft and zero extra actions (Req 4) |
| Configured model/region unavailable | Fail closed with a configuration error; model/region unchanged (Req 2.3) |
| Missing/invalid Draft field | Targeted clarification question; workflow held out of AWAITING_CONFIRMATION (Req 6.1) |
| Invalid quantity / mismatched invoice | Reject with explanation, zero writes (Req 6.2, 6.3) |
| Business_Action without a matching Approved_Action_Plan (any state) | Reject, Audit_Event, destinations unchanged (Req 8) |
| Stale/foreign/expired/consumed approval | Reject, Audit_Event, fresh read-back required (Req 10.3) |
| Duplicate confirm after successful approval | Return existing approved result; no new plan, workflow unchanged (Req 10.7) |
| Stale lease holder writes action status | Rejected by fence-token compare; stored status unchanged (Req 12.8) |
| Forged Enterprise email/user ID, or identity header from non-adapter caller | Reject, Audit_Event (Req 17.9) |
| Preflight API disabled / resource not yet created | PENDING_SETUP, not FAIL; Enterprise access missing → BLOCKED for A25/A30 only (Req 1.4, 1.7) |
| Transient 429/5xx/network | Bounded retry with backoff (Req 13.3) |
| Permanent 4xx | Mark FAILED with sanitized reason, stop retrying (Req 13.4) |
| Reserved row/doc/event holds a different workflow ID | RECONCILIATION_REQUIRED, existing record untouched (Req 12.6) |
| Executor restart / enqueue fail / lease expiry | Resume via authenticated repair path using the existing approved plan (Req 13.6) |
| Cloud Tasks unavailable or deferred (P1) | In-process dispatch from the Dispatch_Intent outbox with explicit manual repair path, labeled deferred (Req 13.7) |
| Voice disconnect during EXECUTING | Execution continues; PWA recovers the Receipt on reconnect (Req 13.8) |
| Enterprise access/license/registration missing | A25 recorded BLOCKED with exact error; nothing mislabeled as registered (Req 17.8) |
| Sheets or Calendar connector not configured in Cloud_Mode | Action reports PENDING_SETUP as FAILED (never success) until configured; Firestore visit and demo claim still execute (D9) |

Logs, Audit_Events and Firestore records exclude raw audio, bearer tokens, passwords and secrets; errors surfaced to clients are sanitized (Req 14.4).

## Testing Strategy

Negative cases are written first (steering). PBT applies to the pure Backend logic; infrastructure and external services use integration and smoke tests.

**Unit tests** — concrete examples and edge cases: hero Hinglish extraction (A03), English/Hindi cases (A02), damaged=0 skip (A16), specific read-back formatting (A09), auth denials (A23).

**Property-based tests (Hypothesis, ≥100 iterations each)** — one test per correctness property above. Each test is tagged `Feature: fieldvoice, Property {n}: {property text}` and references the validated requirements. A chosen PBT library is used; properties are not hand-rolled. External dependencies are mocked at the logic boundary so iteration cost stays low.

**Integration tests (Firestore emulator)** — transactional drafts, atomic approval consumption + plan + dispatch intent, concurrent/duplicate/expired confirmations, EXPIRED → VALIDATED → AWAITING_CONFIRMATION with a new challenge, and edits (A12–A14); Executor reconciliation, fenced leases and repair paths (A18, A21); internal OIDC auth on `/internal/tasks/execute` and `/internal/enterprise/*` via the separate verifier, forged Enterprise email/user ID (A23, A30); route-auth inventory asserting every non-health route requires auth (A23).

**Browser tests (Playwright)** — mic capture, transcript display, read-back, voice-arm then Hold_To_Confirm/Accessible_Confirm, cancel, reconnect receipt recovery, MOCK banner (A02, A09, A11, A24, A26).

**Opt-in real cloud smoke tests** — gated by Owner approval and `APP_MODE=cloud` with dedicated synthetic IDs: the A01 Live spike (bidi audio, input+output transcription, a harmless function call returning `{status,retryable,message}`, ADK 2.x compatibility, recording model/region/SDK/latency); the four real actions with independent read-back (A15, A17); deployed Cloud Run browser/mobile mic + WSS reconnect, plus the ingress/invoker configuration and app-level denial of unauthenticated requests on every protected route (A23, A26); registered Enterprise adapter demo flow (A25) or BLOCKED with exact error.

**Evidence labeling.** Every acceptance ID gets exactly one Evidence_Status (implemented / mock-tested / live-tested / deployed / simulated / blocked). Mock_Mode results count only as mock-tested, never live-tested or deployed (Req 16.6). Commands and actual results are recorded in `docs/acceptance-tests.md` and `STATUS.md`, not claims.

**Budget boundary.** Real cloud tests are billable and run only after the Owner approves provisioning. The INR 8,800 budget (billing account currency INR; about US$100) is scoped to project `fieldvoice-agentforge` (`projects/683025029361`) and measures gross usage before promotional credits (`creditTypesTreatment=EXCLUDE_ALL_CREDITS`), with alerts at 25%/50%/75%/90% noted as alerts, not caps; remaining credit balance is tracked separately. Work pauses new billable operations when observed gross usage reaches INR 6,600 (75%) pending Owner approval, allowing for billing data delayed by hours up to about one day (Req 19, D6, D7).

**Deployed browser voice tests (D9).** macOS headless Chromium hangs on `getUserMedia` with fake devices, so deployed browser voice tests run in the official Linux Playwright container (`mcr.microsoft.com/playwright:v1.65.2-noble`) with a Chromium fake microphone playing synthetic macOS TTS speech. This exercises a real browser mic path and real `gemini-3.8-live`, but it is not a human voice; the Owner's live microphone run is still required for the demo.
