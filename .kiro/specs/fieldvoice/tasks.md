# Implementation Plan: FieldVoice

## Overview

This plan implements the approved FieldVoice design (`design.md`) against `requirements.md` and owner decisions D0–D9 in `docs/decision-log.md`. Work is ordered by owner priority: read-only two-phase cloud preflight and budget scripts first, then the `gemini-3.8-live` spike, then the Gemini Enterprise / Agent Runtime spike, then the local foundation, the shared Workflow_Engine, business integrations, voice, frontend, the full Enterprise_Adapter, and finally deployment and delivery scripts.

Implementation language is Python 3.12 (FastAPI, Pydantic, google-adk 2.x, Hypothesis, pytest) for the Backend, spikes and Enterprise_Adapter, and TypeScript (React, Vite, Vitest, Playwright) for the PWA. Shell scripts are POSIX/bash with `set -euo pipefail`.

Every coding task is completable locally. Any step that provisions billable resources, changes IAM, deploys publicly, shares externally or registers with Gemini Enterprise is written as a reviewable script that defaults to dry-run and refuses `--apply` without a recorded Owner approval reference. Negative tests are written before the code they test. Each design Correctness Property has its own Hypothesis sub-task annotated with its property number.

## Tasks

- [ ] 1. Cloud preflight and budget scripts (read-only / dry-run)
  - [ ] 1.1 Write `scripts/preflight.sh --phase a|b` (read-only)
    - Check only with read verbs (`list`, `describe`, `get-iam-policy`, `print-*` existence checks); per-item status is one of PASS, FAIL, PENDING_SETUP, BLOCKED
    - `--phase a` (before any cloud work): active gcloud account, ADC present (never print the token), dedicated FieldVoice project, linked credited billing account, required IAM permissions via `testIamPermissions`, `asia-south1` availability per required service, existing resource locations (including any existing Firestore database location), and Gemini Enterprise eligibility (app access, Gemini Enterprise Admin role, Discovery Engine API status)
    - `--phase b` (after Owner-approved provisioning): required APIs enabled and infrastructure present (Firestore database, queue, Artifact Registry repo, service accounts, Sheet, test calendar); a disabled API or not-yet-created resource is PENDING_SETUP, not FAIL
    - Gemini Enterprise access failure is BLOCKED with the exact error and blocks only A25/A30; it does not block authorized Live API development (A01)
    - Prompt the Owner to enter credit balance and expiry (not readable by API) and record them as owner-entered
    - Write `evidence/preflight-<phase>-<UTC timestamp>.md` with project ID, regions, per-item status and required Owner action; redact emails except the two test accounts, never write tokens or keys
    - Exit non-zero only on FAIL and print "limit work to Mock_Mode and local tasks"; PENDING_SETUP and BLOCKED exit zero with a summary
    - The script performs no mutation; the Owner runs it under their own gcloud login
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 15.9_
  - [ ] 1.2 Write `scripts/lib/owner_gate.sh` and `infra/budget.sh` (dry-run default)
    - `owner_gate.sh`: shared functions `require_owner_approval` (requires `--apply` plus `OWNER_APPROVAL_REF` naming a dated decision-log or STATUS.md entry) and `require_spend_below_pause` (requires `OBSERVED_SPEND_INR`, the observed gross usage before promotional credits, < 6600, or `SPEND_CONTINUE_APPROVAL_REF` when ≥ 6600; INR 6,600 = 75% of the INR 8,800 budget); every billable/IAM/deploy script in this plan sources it
    - `infra/budget.sh`: prints the exact `gcloud billing budgets create` command for an INR 8,800 budget (billing account currency INR; about US$100) scoped to project `fieldvoice-agentforge` (`--filter-projects=projects/683025029361`), gross usage with credits excluded (`--credit-types-treatment=exclude-all-credits`, i.e. `EXCLUDE_ALL_CREDITS`) and thresholds 25%/50%/75%/90%; executes only after `require_owner_approval`; output states that budget alerts are not spend caps and that billing data may lag by hours up to about one day
    - Append the observed gross usage, Owner-entered remaining credit balance and timestamp to `evidence/spend.log` on every gated run
    - _Requirements: 19.1, 19.2, 19.3, 19.4_
  - [ ] 1.3 Write shell tests `scripts/tests/test_preflight_budget.sh`
    - Put a stub `gcloud` first on `PATH` that logs every invocation; assert `preflight.sh` issues no mutating verb (`create`, `delete`, `update`, `add-iam-policy-binding`, `set-iam-policy`, `enable`, `deploy`)
    - Assert `budget.sh` without `--apply` makes zero stub calls that create resources, refuses `--apply` without `OWNER_APPROVAL_REF`, and refuses when `OBSERVED_SPEND_INR=6600` without `SPEND_CONTINUE_APPROVAL_REF`
    - Assert the preflight evidence file contains no string matching token/key patterns
    - Assert `--phase b` with a stub reporting a disabled API or missing resource records PENDING_SETUP (not FAIL) and exits zero; a stub Enterprise access failure records BLOCKED with the stub's exact error and does not fail Phase A; a missing `--phase` is refused
    - Assert the printed budget command contains `--filter-projects`, `--credit-types-treatment=exclude-all-credits`, `--budget-amount=8800INR` and the four thresholds
    - _Requirements: 1.2, 1.4, 1.5, 1.7, 19.1, 19.2, 19.3_

- [ ] 2. gemini-3.8-live audio and function-calling spike
  - [ ] 2.1 Create the isolated spike project `spikes/pyproject.toml` with `uv.lock` (Python 3.12)
    - Pin `google-adk` 2.15.1 and `google-genai` 2.34.0 (google-adk 2.15.1 requires `google-genai` < 3, so 3.6.1 is not used; D9) and record the resolved versions in the lockfile
    - Add `spikes/fixtures/README.md` describing provenance of synthetic 16 kHz mono PCM16LE clips for English, Hindi and the Hinglish hero sentence (Owner-recorded or generated; no real customer data)
    - _Requirements: 2.1, 15.9_
  - [ ] 2.2 Write `spikes/live_smoke.py` using ADK 2.x live streaming
    - Read `GOOGLE_CLOUD_PROJECT`, `LIVE_MODEL` (default `gemini-3.8-live`) and `LIVE_LOCATION` (default `asia-south1`) from env; fail closed with a configuration error if missing or if the model/location is rejected, never switching model or region
    - Refuse to contact the cloud unless `--live` is passed and the latest `evidence/preflight-a-*.md` has no FAIL item (Enterprise BLOCKED does not block this spike); the real run is billable and Owner-approved via `owner_gate.sh` semantics (`OWNER_APPROVAL_REF`)
    - Configure AUDIO response modality with `input_audio_transcription` and `output_audio_transcription`, a system instruction capping consecutive tool calls at two, no legacy `enable_affective_dialog`/`proactivity` flags, and one harmless tool `get_server_time` returning `{status, retryable, message, ...}`
    - Stream each fixture clip, collect input/output transcripts, tool-call events and audio bytes; measure time-to-first-audio and time-to-final-transcript
    - Optional `--probe-custom-vocabulary` records whether `custom_vocabulary` is accepted by the selected model as `verified`/`unsupported`
    - `--fallback --fallback-approval-ref <ref>` is the only way to select `gemini-live-2.5-flash-native-audio` in `us-central1`; evidence is labeled fallback with retirement date 13 Dec 2026
    - Write `evidence/a01-live-smoke-<UTC timestamp>.json` with model ID, location, SDK versions, latencies, transcripts and tool-call result; no raw audio, tokens or credentials
    - Exact ADK `run_live` / Gen AI SDK import names are verified against the pinned packages while writing this file
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 3.2, 3.3_
  - [ ] 2.3 Write offline unit tests `spikes/tests/test_live_smoke.py`
    - Negative first: missing env fails closed; `--live` without passing preflight evidence exits before any network call; `--fallback` without approval ref is refused; rejected model/location keeps configured values
    - Tool handler always returns a dict with `status`, `retryable`, `message`
    - Evidence writer output contains no raw audio bytes or token-like strings, and fallback evidence carries the 13 Dec 2026 retirement label
    - _Requirements: 2.2, 2.3, 2.4, 2.5, 1.5_

- [ ] 3. Gemini Enterprise access and Agent Runtime registration spike
  - [ ] 3.1 Create the minimal adapter skeleton `enterprise/`
    - `enterprise/pyproject.toml` + `uv.lock` pinned to the same google-adk version as the spike
    - `enterprise/agent.py`: ADK agent with a single harmless `ping` tool returning a Tool_Response; no business tools yet
    - _Requirements: 17.1, 2.5_
  - [ ] 3.2 Write `enterprise/deploy.sh` and `enterprise/teardown.sh` (dry-run default)
    - Print the exact Agent Runtime deploy command (region `ADAPTER_RUNTIME_LOCATION`, default `asia-south1`) and the Gemini Enterprise registration steps for an app in `global`, per the official registration guide; verify current command syntax while writing
    - `--apply` requires `require_owner_approval` and `require_spend_below_pause`; it creates a dedicated adapter service account only with no business-write or approval roles
    - If `ADAPTER_RUNTIME_LOCATION=us-central1`, require `CROSS_REGION_REASON` and write a cross-region note (communication path, latency placeholder to be measured, data residency, cost) into the evidence file
    - Capture full stderr of any failed step and write `evidence/a25-enterprise-spike-<UTC timestamp>.md` with status `blocked` and the exact error; never write `registered` unless registration and an invocation both succeed
    - Record in the spike evidence the exact platform mechanism that supplies the end-user identity to the adapter (Trusted_Invocation_Context, e.g. ADK session/user context; VERIFY IN ENTERPRISE SPIKE) and print the reasoning-engine IAM binding that restricts direct invocation to the Owner and the Gemini Enterprise service agent
    - `teardown.sh` lists disposable spike resources and deletes only with `--apply` and Owner approval
    - _Requirements: 1.4, 2.7, 2.8, 17.1, 17.4, 17.5, 17.8, 17.10, 19.3_
  - [ ] 3.3 Write shell tests `enterprise/tests/test_deploy_scripts.sh`
    - With a stub `gcloud` that fails registration, assert the evidence file status is `blocked`, contains the stub's exact error text and never contains `registered`
    - Assert dry-run makes no mutating stub call and `--apply` without approval ref is refused; assert `us-central1` without `CROSS_REGION_REASON` is refused
    - _Requirements: 17.8, 2.8, 19.3_

- [ ] 4. Checkpoint - Preflight and spikes
  - Ensure all tests pass, ask the user if questions arise. Record preflight/spike evidence status (implemented vs live-tested vs blocked) and pinned SDK versions in STATUS.md.

- [ ] 5. Foundation scaffold
  - [ ] 5.1 Initialize the repository and secret hygiene
    - `git init`; create the design's layout (`frontend/`, `backend/app/`, `backend/tests/{unit,pbt,integration,cloud}`, `enterprise/`, `infra/`, `scripts/`, `evidence/`)
    - `.gitignore` covering `.env*` (except `.env.example`), ADC/`application_default_credentials.json`, `*-key.json`, `node_modules`, build output, and any audio under `evidence/`
    - `.env.example` listing every config key with safe placeholder values only
    - Add a secret scan (`detect-secrets` baseline or `gitleaks` config) runnable as `make secret-scan`
    - _Requirements: 15.9, 20.1_
  - [ ] 5.2 Create `backend/pyproject.toml` with `uv.lock` (Python 3.12)
    - FastAPI, Pydantic v2, pydantic-settings, firebase-admin, google-cloud-firestore, google-cloud-tasks, google-api-python-client, google-auth, and google-adk/google-genai at the versions verified in task 2
    - Dev: pytest, pytest-asyncio, hypothesis, httpx, ruff, mypy; pytest markers `emulator` and `cloud` (both skipped by default)
    - `Makefile` targets: `lint`, `test`, `test-emulator`, `test-cloud`, `secret-scan`
    - _Requirements: 20.1, 16.5_
  - [ ] 5.3 Create `frontend/` with Vite + React + TypeScript and `package-lock.json`
    - ESLint, Vitest with jsdom, Playwright config (Chromium with fake media device flags) and the Firebase JS SDK pinned
    - Dev proxy to the backend so the app stays same-origin
    - _Requirements: 20.1, 18.1_
  - [ ] 5.4 Write failing config and health tests first `backend/tests/unit/test_config.py`
    - Cloud_Mode with any required key missing or malformed → `/readyz` returns 503 and business execution is refused
    - Fallback model selected without `FALLBACK_APPROVAL_REF` → startup config error; unknown `APP_MODE` → error
    - `/healthz` and `/readyz` bodies contain no credential, project-secret or token fields
    - _Requirements: 2.2, 2.3, 2.4, 16.3, 16.4_
  - [ ] 5.5 Implement `backend/app/config.py` and `backend/app/main.py`
    - Pydantic Settings: `APP_MODE` (`local_mock`|`cloud`), `LIVE_MODEL`, `LIVE_LOCATION`, `FALLBACK_APPROVAL_REF`, `MAX_VOICE_SESSION_SECONDS=300`, `CHALLENGE_TTL_SECONDS=120`, `ARM_WINDOW_SECONDS=30`, `HOLD_DURATION_MS=1500`, body/audio/rate limits, allowed origins, OIDC audiences and service-account allowlists, Sheet/calendar IDs, `WORKER_UIDS`, `MANAGER_UIDS` (immutable Firebase UIDs; email display only)
    - Validate fail-closed; `/healthz`, `/readyz`, and `GET /api/config` returning only `{app_mode, hold_duration_ms}`
    - _Requirements: 2.2, 2.3, 2.4, 16.3, 16.4_
  - [ ] 5.6 Implement `frontend/src/components/MockBanner.tsx` with a Vitest test
    - Fetch `/api/config`; render a persistent, high-contrast "MOCK — not real ERP, fake connectors" banner whenever `app_mode` is `local_mock`; test both modes
    - _Requirements: 16.1_
  - [ ] 5.7 Write the single same-origin `Dockerfile` and static serving
    - Multi-stage: build frontend, then a Python 3.12 slim runtime installing from `uv.lock`, non-root user, serving built assets from FastAPI and the API on one port
    - Update `backend/app/main.py` to mount static assets after API routes; add `backend/tests/unit/test_static.py` asserting `/` serves the PWA and `/api/*` is not shadowed
    - _Requirements: 18.1, 15.8_

- [ ] 6. Checkpoint - Foundation
  - Ensure all tests pass, ask the user if questions arise. Record lint/test commands and counts in STATUS.md.

- [ ] 7. Domain models, validation and date resolution
  - [ ] 7.1 Write failing negative validation tests first `backend/tests/unit/test_validation_negative.py`
    - Missing invoice keeps workflow in DRAFT with a clarification target; invoice of C002 used with C001 rejected; negative, non-integer, damaged > delivered, delivered > invoice quantity rejected with explanations; ambiguous or invalid relative date yields no date plus clarification; no repository write occurs on any rejection
    - _Requirements: 6.1, 6.2, 6.3, 6.5_
  - [ ] 7.2 Implement `backend/app/schemas.py` and `backend/app/clock.py`
    - Pydantic models: Customer, Invoice, Draft (fields per design, `amount_minor` int paise, `currency="INR"`, `reminder_at` with source `default|worker`), Workflow_State (including EXPIRED) and Action_State enums, Business_Action enum, ApprovalToken, ApprovedActionPlan (immutable, plan ID), DispatchIntent, ActionRecord (with action_plan_id and fence_token), AuditEvent, Receipt, ToolResponse `{status, retryable, message, ...}`
    - `Clock` protocol with `SystemClock` and `FixedClock`, always Asia/Kolkata
    - _Requirements: 2.5, 4.1, 5.1, 5.2, 12.1, 14.3_
  - [ ] 7.3 Implement the Canonical_Hash in `backend/app/workflow.py`
    - `canonical_json` sorts keys and the action set, normalizes whitespace and number formats; `canonical_hash = SHA-256(canonical_json(normalized_fields, sorted_actions))`
    - _Requirements: 10.1, 10.2_
  - [ ] 7.4 Write property test for the Canonical_Hash `backend/tests/pbt/test_p01_canonical_hash.py`
    - **Property 1: Canonical hash is order-independent and change-sensitive**
    - **Validates: Requirements 10.1, 10.2**
  - [ ] 7.5 Implement grounding, validation and Read_Back builder in `backend/app/workflow.py`
    - Match customer and invoice against Master_Data; take `amount_minor` and INR from the invoice only; never record payment received
    - Enforce quantity and invoice-ownership rules from 7.1; flag an existing logged delivery for the same invoice so the Voice_Agent asks whether it is new
    - Move DRAFT → VALIDATED when all required fields pass; build the Read_Back structure (normalized values, explicit Asia/Kolkata dates, amount, intended actions, no-settlement and Demo_Claims_Adapter statement)
    - _Requirements: 5.2, 5.3, 5.4, 5.5, 6.1, 6.2, 6.3, 6.6, 7.1, 7.3_
  - [ ] 7.6 Write property test for validation `backend/tests/pbt/test_p02_validation.py`
    - **Property 2: Validation rejects invalid quantities and mismatched invoices**
    - **Validates: Requirements 6.1, 6.2, 6.3**
  - [ ] 7.7 Implement relative date resolution and default reminder in `backend/app/dates.py`
    - Resolve supported English/Hindi/Hinglish relative expressions forward from the injected clock in Asia/Kolkata; ambiguous/invalid → `None` plus clarification reason
    - Default `reminder_at` = 09:00 Asia/Kolkata on the due date with source `default`
    - _Requirements: 6.4, 6.5, 7.2_
  - [ ] 7.8 Write property test for date resolution `backend/tests/pbt/test_p03_dates.py`
    - **Property 3: Relative dates resolve against the injected clock**
    - Include the fixed example: clock 2 Dec 2026, "Friday" → 4 Dec 2026
    - **Validates: Requirements 6.4, 6.5**
  - [ ] 7.9 Implement synthetic Master_Data seed `backend/app/seed_data.py` and `scripts/seed.py`
    - C001 Sharma Traders with INV-2291 (12 cartons, `amount_minor=1200000`, labeled example), C002 Mehta Stores with a separate invoice; idempotent seeding into the repository by deterministic IDs
    - _Requirements: 5.3, 16.5_
  - [ ] 7.10 Write unit tests for the hero grounding and Read_Back `backend/tests/unit/test_hero_readback.py`
    - INV-2291 grounds C001 with the seeded amount; Read_Back contains explicit 4 Dec 2026, 09:00 Asia/Kolkata marked default, four intended actions and the no-settlement statement
    - _Requirements: 5.3, 7.1, 7.2, 7.3_

- [ ] 8. Firestore repository and fake
  - [ ] 8.1 Implement `backend/app/repository.py`
    - Repository interface for customers, invoices, workflows, approvals, action_plans, dispatch_intents, actions, audit_events, visits, claims, ledger_row_reservations, counters, ws_tickets
    - In-memory fake with real transaction semantics (optimistic concurrency, retry on conflict) and a Firestore implementation using `@firestore.transactional`
    - Draft version CAS writes; immutable Audit_Event IDs; redaction guard rejecting fields named or shaped like tokens, passwords, secrets or raw audio
    - Transaction callbacks receive only the repository handle, so external connectors cannot be called inside a transaction
    - _Requirements: 4.1, 14.3, 14.4, 14.5, 16.2_
  - [ ] 8.2 Write repository contract tests `backend/tests/integration/test_repository_contract.py`
    - Same test suite parametrized over the fake and the Firestore emulator (`emulator` marker, `firebase.json` + `scripts/start_emulator.sh`)
    - Version CAS conflict, concurrent transactional increments, audit immutability, redaction guard rejection
    - _Requirements: 4.1, 14.3, 14.4, 16.2, 16.5_

- [ ] 9. Two-stage confirmation state machine and Approval_Service
  - [ ] 9.1 Write failing negative state/approval tests first `backend/tests/unit/test_approval_negative.py`
    - Confirm with stale version, mismatched hash, expired token, consumed token or foreign actor → rejected with Audit_Event and fresh Read_Back required
    - Business_Action requested in every state without a matching Approved_Action_Plan (including EXPIRED) → rejected with Audit_Event, fake destinations unchanged; an action in CONFIRMED/EXECUTING whose workflow ID, version, hash or plan ID mismatches the approved plan → rejected
    - Cancel then confirm → rejected, zero writes; edit after CONFIRMED → rejected (amendment required)
    - TTL elapsed → EXPIRED with zero writes; old challenge rejected after EXPIRED → VALIDATED → fresh read-back; edit from AWAITING_CONFIRMATION, ARMED or EXPIRED → DRAFT with every previous challenge/arm rejected
    - Duplicate confirm after a successful approval → existing approved result returned, no second plan, workflow unchanged
    - Arming with negation ("nahi", "no", "mat karo"), ambiguity, partial transcript, model output, echo, or outside the window → stays unarmed; arming never reaches CONFIRMED; ARMED without an explicit confirm request never executes; arm window elapsed → AWAITING_CONFIRMATION
    - _Requirements: 8.1, 8.3, 8.4, 9.1, 9.2, 9.5, 9.9, 9.10, 10.2, 10.3, 10.4, 10.6, 10.7, 10.8, 10.9_
  - [ ] 9.2 Implement the Workflow_State machine in `backend/app/workflow.py`
    - Explicit transition table from the design (DRAFT, VALIDATED, AWAITING_CONFIRMATION, ARMED, CONFIRMED, EXECUTING, COMPLETED, PARTIAL_FAILURE, CANCELLED, EXPIRED); illegal transitions raise
    - Draft edit in AWAITING_CONFIRMATION/ARMED/EXPIRED → DRAFT, version++, hash recomputed, every previous token and arming invalidated; edit after CONFIRMED rejected; cancel → CANCELLED; TTL elapsed → EXPIRED; arm window elapsed → ARMED → AWAITING_CONFIRMATION; EXPIRED re-validation → VALIDATED → (fresh read-back) AWAITING_CONFIRMATION with a new challenge
    - Every transition writes an Audit_Event in the same transaction
    - _Requirements: 6.6, 7.1, 9.10, 10.2, 10.4, 10.6, 10.8, 10.9, 14.3_
  - [ ] 9.3 Write property test for edit invalidation `backend/tests/pbt/test_p05_edit_invalidation.py`
    - **Property 5: Any draft edit invalidates outstanding approval and arming**
    - **Validates: Requirements 10.2**
  - [ ] 9.4 Implement the arming grammar in `backend/app/approval.py`
    - Conservative English/Hindi/Hinglish affirmative allowlist and negation token list; accept only final input transcriptions of a fresh user turn whose turn ID postdates the Read_Back, received inside `ARM_WINDOW_SECONDS`, not overlapping assistant playback and not matching recent output transcription
    - Returns ARMED or a clarification reason; never confirms or executes
    - _Requirements: 9.1, 9.5, 9.6_
  - [ ] 9.5 Write property test for the arming grammar `backend/tests/pbt/test_p07_arming.py`
    - **Property 7: Voice affirmative only arms and rejects negation/ambiguity**
    - **Validates: Requirements 9.1, 9.2, 9.5**
  - [ ] 9.6 Implement challenge issue and confirm transaction in `backend/app/approval.py`
    - Issue Approval_Token at Read_Back bound to actor, workflow ID, version, Canonical_Hash, approved action set and expiry (`CHALLENGE_TTL_SECONDS`)
    - `confirm()` checks all bindings, then in ONE Firestore transaction consumes the token, persists the immutable Approved_Action_Plan (new plan ID), its per-action records and its Dispatch_Intent outbox record, and moves to CONFIRMED from AWAITING_CONFIRMATION or ARMED; confirm payload requires a `hold_completed`/`accessible_confirm` method flag and an early-release event leaves state unchanged
    - A duplicate confirm after a successful approval returns the existing approved result idempotently without modifying the workflow or creating another plan
    - _Requirements: 9.2, 9.3, 9.4, 9.8, 10.1, 10.3, 10.5, 10.7_
  - [ ] 9.7 Write property test for stale/foreign approvals `backend/tests/pbt/test_p08_stale_approvals.py`
    - **Property 8: Stale, foreign, expired or consumed approvals are rejected**
    - **Validates: Requirements 10.3, 15.5**
  - [ ] 9.8 Write property test for confirmation concurrency `backend/tests/pbt/test_p06_concurrency.py`
    - **Property 6: Confirmation is single-use under concurrency**
    - Run concurrent confirms against the transactional fake; add one emulator-marked case
    - **Validates: Requirements 10.5, 14.3**
  - [ ] 9.9 Implement the execution write guard in `backend/app/execution.py`
    - Single entry point `execute_action(action_plan_id, action_key)` that loads the immutable Approved_Action_Plan created by a successful authenticated confirmation and refuses unless the action matches its workflow ID, Draft version, Canonical_Hash and plan ID and the workflow is CONFIRMED, EXECUTING or in authorized PARTIAL_FAILURE recovery; the Workflow_State name alone never authorizes; rejection writes an Audit_Event
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 10.3_
  - [ ] 9.10 Write property test for the write guard `backend/tests/pbt/test_p04_write_guard.py`
    - **Property 4: No business write without a matching immutable approved action plan**
    - Generate random request sequences (including forged plan IDs and state-only requests) against recording fake connectors
    - **Validates: Requirements 8.1, 8.3, 8.4, 10.3**

- [ ] 10. Authentication, authorization and REST API
  - [ ] 10.1 Write failing negative auth tests first `backend/tests/unit/test_auth_negative.py`
    - Missing, expired, forged or wrong-project Firebase ID token on REST and WS → denied; UID outside `WORKER_UIDS`/`MANAGER_UIDS` → denied even when its email matches a test account's display email
    - A Firebase ID token presented on `/internal/*`, or a Google OIDC token presented on `/api/*` → denied (separate verifiers)
    - Frontend-supplied or tool-argument role/user ID ignored; cross-owner workflow access and missing Manager role → denied with Audit_Event
    - Bad Origin on REST (CORS) and WS; oversize body; rate limit exceeded; WS ticket reused, expired or bound to another session → denied
    - `/internal/tasks/execute` without OIDC, with wrong audience or wrong service account → rejected
    - _Requirements: 15.1, 15.2, 15.3, 15.4, 15.5, 15.6, 15.7_
  - [ ] 10.2 Implement `backend/app/auth.py`
    - Firebase Admin `verify_id_token` (check revoked) behind a `TokenVerifier` interface; a test verifier exists only for tests and Mock_Mode and is refused in Cloud_Mode
    - Allow only UIDs in `WORKER_UIDS`/`MANAGER_UIDS` (email used for display only); roles from custom claims or the server UID allowlist; `Actor` dependency injected into every protected route; ownership check helper that writes denial Audit_Events
    - _Requirements: 15.1, 15.2, 15.3, 15.4, 15.5_
  - [ ] 10.3 Implement WS tickets and request limits
    - `POST /api/sessions` verifies the ID token and mints a single-use ticket (≤60 s) bound to actor and session, stored hashed in the repository; consumed at WS connect
    - Middleware for strict CORS allowlist, body-size limit and per-actor rate limit in `backend/app/main.py`; tickets never logged
    - _Requirements: 15.1, 15.6_
  - [ ] 10.4 Implement internal caller OIDC verification `backend/app/internal_auth.py`
    - Verify Google-signed ID tokens with expected audience and a service-account email allowlist, in a verifier independent of the Firebase verifier; separate dependencies for the Cloud Tasks identity and the Enterprise_Adapter identity
    - _Requirements: 15.7, 17.6_
  - [ ] 10.5 Implement workflow REST routes `backend/app/api/workflows.py`
    - `GET /api/workflows/{id}`, `PATCH /api/workflows/{id}/draft` (expected version), `POST .../arm`, `POST .../confirm` (challenge + version + hash + method), `POST .../cancel`; all owner-checked and returning sanitized errors; register in `main.py`
    - _Requirements: 8.2, 9.3, 9.6, 10.2, 10.3, 10.4, 15.5_
  - [ ] 10.6 Write API integration tests `backend/tests/integration/test_api_workflows.py`
    - End-to-end over TestClient with the fake verifier and repository: draft → validated → read-back → arm → confirm; hold-to-confirm without arming; cancel; stale and cross-user confirm; plus emulator-marked variants
    - _Requirements: 9.2, 9.3, 10.3, 10.4, 10.5, 15.5_
  - [ ] 10.7 Write the automated route-auth inventory test `backend/tests/integration/test_route_auth_inventory.py`
    - Enumerate every registered REST and WS route from the FastAPI app; assert each route other than `/livez`, `/healthz` and `/readyz` rejects an unauthenticated request (Cloud Run reserves `/healthz`, so deployed liveness is `/livez`; D9); fail when a new route lacks an auth dependency; re-run as later route groups land
    - _Requirements: 15.1, 15.10_

- [ ] 11. Enterprise internal API (draft-capable, execution-restricted)
  - [ ] 11.1 Write failing negative Enterprise API tests first `backend/tests/unit/test_enterprise_negative.py`
    - Any approve, confirm, execute, retry, ledger, claim or reminder path under `/internal/enterprise/` → 404 and Audit_Event; non-adapter caller → rejected; missing or unmapped trusted end-user identity → rejected; draft owned by another actor → denied; update of a CONFIRMED draft → rejected
    - Forged email and forged user ID in tool arguments/request body → ignored as identity evidence with Audit_Event; identity headers sent by a non-adapter caller → rejected
    - _Requirements: 17.3, 17.5, 17.6, 17.9, 10.6_
  - [ ] 11.2 Implement `backend/app/api/enterprise.py`
    - Router with exactly eight operations: search customers, look up invoice, get context, create draft, update unconfirmed draft, get status, get receipt, get PWA deep link (path to the workflow behind PWA login; no token in the link)
    - Adapter OIDC dependency from 10.4, then map the trusted invocation-context identity forwarded by the adapter to a fixed Firebase UID through the server allowlist (`ENTERPRISE_USER_MAP`, `email=UID`) and apply ownership; never read identity from tool arguments; reuse the same Workflow_Engine and repository; register in `main.py`
    - _Requirements: 17.1, 17.2, 17.5, 17.6, 17.9_
  - [ ] 11.3 Write property test for adapter and identity boundaries `backend/tests/pbt/test_p15_enterprise_boundary.py`
    - **Property 15: Enterprise adapter and supplied identity cannot reach write/approve paths**
    - **Validates: Requirements 17.3, 17.4, 15.4, 15.5**

- [ ] 12. Checkpoint - Shared workflow engine
  - Ensure all tests pass, ask the user if questions arise. Record unit, PBT and emulator test counts in STATUS.md; label results mock-tested.

- [ ] 13. Business integrations and execution
  - [ ] 13.1 Implement action plan and deterministic IDs `backend/app/actions.py`
    - Derive plan on CONFIRMED: update_ledger, log_visit, raise_claim iff `damaged_qty > 0` (else SKIPPED, not applicable), set_reminder iff due date present
    - `action_key = sha256(workflow_id:version:action_type)`; derived Firestore doc IDs, ledger reservation key and base32hex Calendar event ID (lowercase a–v, 0–9, length 5–1024)
    - _Requirements: 11.1, 11.3, 12.1, 12.3, 12.4_
  - [ ] 13.2 Write property test for claim derivation `backend/tests/pbt/test_p13_claim_iff_damage.py`
    - **Property 13: Claim action is present iff damage is positive**
    - **Validates: Requirements 11.1, 11.3**
  - [ ] 13.3 Write property test for deterministic IDs `backend/tests/pbt/test_p09_deterministic_ids.py`
    - **Property 9: Action keys and destination IDs are deterministic and stable across retries**
    - **Validates: Requirements 12.2, 12.3, 12.4, 12.5**
  - [ ] 13.4 Write property test for Calendar ID validity `backend/tests/pbt/test_p10_calendar_ids.py`
    - **Property 10: Calendar event IDs are always valid base32hex**
    - **Validates: Requirements 12.4**
  - [ ] 13.5 Implement the connector interface and fake connectors `backend/app/integrations/base.py`, `backend/app/integrations/fakes.py`
    - Interface per action: `read(dest_id)`, `write(dest_id, payload)`, `verify(stored, approved)` with typed outcomes (ok, transient, permanent, unknown, conflict)
    - In-memory fakes labeled MOCK with failure injection: timeout-after-success, 429, 5xx, permanent 4xx, foreign record at destination
    - _Requirements: 12.5, 12.6, 13.3, 13.4, 16.1_
  - [ ] 13.6 Implement the Sheets ledger connector `backend/app/integrations/sheets.py`
    - Reserve a unique row in a repository transaction, then `values.update` the fixed range with `valueInputOption=RAW` (workflow ID, invoice, delivered, damaged, due date, `amount_minor`); read the row back and compare; foreign workflow ID in the row → conflict; retries target the same row only
    - _Requirements: 12.2, 12.5, 12.6_
  - [ ] 13.7 Implement the visit record and Demo_Claims_Adapter `backend/app/integrations/firestore_records.py`, `backend/app/api/demo_claims.py`
    - Visit and claim documents at Action_Key-derived IDs with payload comparison; claims have status OPEN and label `demo`
    - Demo claims REST routes callable only by the Executor's server identity (not the browser); register in `main.py`
    - _Requirements: 11.4, 12.3, 12.5, 12.6_
  - [ ] 13.8 Implement the Calendar reminder connector `backend/app/integrations/calendar.py`
    - GET by deterministic event ID first; if absent, `events.insert` with that ID on the dedicated test calendar, no attendees, workflow key in private extended properties; read back and verify key and time; 409 or mismatch → reconcile, never create a second ID
    - _Requirements: 12.4, 12.5, 12.6_
  - [ ] 13.9 Implement the Executor in `backend/app/execution.py`
    - For each planned action: pass the 9.9 guard (match approved workflow ID, version, canonical hash and action plan ID), acquire a fenced lease in a transaction (monotonic per-action fence token), call the connector outside the transaction, verify by independent read-back, persist Action_State, attempts, external reference, result digest and sanitized error with a transactional fence-token compare that rejects stale lease holders
    - Classify transient (429, 5xx, network) for bounded backoff retry and permanent 4xx → FAILED; unknown outcome → read and reconcile before any retry write
    - Set workflow COMPLETED when all applicable actions are SUCCEEDED/SKIPPED, else PARTIAL_FAILURE; Audit_Event per attempt
    - P0 dispatch: in-process dispatcher consuming the Dispatch_Intent outbox plus an authenticated manual repair command, labeled "Cloud Tasks dispatch deferred" in evidence until 13.12 lands
    - _Requirements: 8.4, 12.1, 12.5, 12.6, 12.7, 12.8, 13.1, 13.2, 13.3, 13.4, 13.7, 14.3_
  - [ ] 13.10 Write property test for idempotent re-execution `backend/tests/pbt/test_p14_idempotency.py`
    - **Property 14: Idempotent re-execution never creates a second record**
    - **Validates: Requirements 12.5, 12.6**
  - [ ] 13.11 Write property test for verified receipts `backend/tests/pbt/test_p12_verified_receipts.py`
    - **Property 12: Receipt status derives only from verified outcomes**
    - **Validates: Requirements 12.7, 13.1**
  - [ ] 13.12 (P1) Implement Cloud Tasks dispatch, worker and repair path `backend/app/dispatch.py`, `backend/app/api/internal_tasks.py`
    - Enqueue one task per action with OIDC token for the dedicated Cloud Tasks identity and expected audience; `POST /internal/tasks/execute` uses the 10.4 dependency
    - Firestore-transaction outbox dispatch when Cloud Tasks is unavailable, with a status flag that the Evidence_Ledger reports as "Cloud Tasks dispatch deferred"
    - Authenticated repair endpoint that resumes unfinished actions from the existing approved plan after restart, enqueue failure or lease expiry, without re-approval; register routes in `main.py`
    - _Requirements: 13.6, 13.7, 15.7_
  - [ ] 13.13 Implement retry-failed-only in `backend/app/api/workflows.py`
    - `POST /api/workflows/{id}/retry` for owner or Manager: reconcile unknown outcomes first, then re-run only FAILED/RECONCILIATION_REQUIRED actions; SUCCEEDED actions untouched
    - _Requirements: 13.5, 15.5_
  - [ ] 13.14 Write property test for partial retry `backend/tests/pbt/test_p11_partial_retry.py`
    - **Property 11: Retry re-runs only non-completed actions**
    - **Validates: Requirements 13.5**
  - [ ] 13.15 Implement receipts, audit and Manager API `backend/app/audit.py`, `backend/app/api/receipts.py`, `backend/app/api/manager.py`
    - `GET /api/workflows/{id}/receipt` built only from verified action records, labeled MOCK in Mock_Mode, raise_claim shown not applicable when SKIPPED
    - `GET /api/manager/workflows` (Manager role) returning approved snapshot, actor, versions, outcomes, attempts, timestamps; transcripts only as minimized Draft summary; register in `main.py`
    - _Requirements: 12.7, 13.1, 14.2, 14.3, 14.4, 14.5, 16.1_
  - [ ] 13.16 Write execution integration tests `backend/tests/integration/test_execution.py`
    - With fake connectors and emulator-marked variants: hero plan produces exactly one of each record (A15 mock), zero-damage skip (A16), repeat and timeout-after-success (A17), foreign record conflict (A18), claim failure partial receipt (A19), retry-failed-only and permanent 4xx stop (A20), crash/enqueue failure/lease expiry repair and stale lease holder write rejected (A21), disconnect during EXECUTING still completes (A26 logic)
    - _Requirements: 11.2, 11.3, 12.5, 12.6, 12.8, 13.1, 13.4, 13.5, 13.6, 13.8_
  - [ ] 13.17 Write `infra/setup.sh` for demo cloud resources (dry-run default)
    - Prints commands to enable required APIs, create the Firestore database in `asia-south1` only if none exists (never deletes or recreates one), the Cloud Tasks queue, Artifact Registry repo, and separate least-privilege service accounts for Cloud Run, Cloud Tasks and the adapter with minimal role bindings
    - Prints Owner steps for the dedicated Sheet and test calendar shared only with the Cloud Run service account, for creating the two Firebase test accounts with custom claims and recording their UIDs in `WORKER_UIDS`/`MANAGER_UIDS`, and for disabling end-user self sign-up at the Identity Platform level (verified on 2 Dec 2026: a `signUp` call returns `ADMIN_ONLY_OPERATION`)
    - `--apply` gated by `owner_gate.sh`; add stub-gcloud tests in `scripts/tests/test_setup.sh`
    - _Requirements: 2.7, 15.2, 15.8, 19.3_
  - [ ] 13.18 Write opt-in real cloud smoke tests `backend/tests/cloud/test_cloud_actions.py`
    - Marker `cloud`; skipped unless `APP_MODE=cloud` and `CLOUD_SMOKE_APPROVAL_REF` set (Owner-approved, billable); dedicated synthetic IDs only
    - Run the hero plan against real Sheets, Firestore, Demo_Claims_Adapter and Calendar, independently read back each destination, repeat execution to prove no duplicates, and write redacted references to `evidence/a15-a17-<UTC timestamp>.json`
    - _Requirements: 11.2, 12.2, 12.3, 12.4, 12.5, 12.7, 16.6_
  - [ ]* 13.19 (P2) Implement optional supervisor alert `backend/app/integrations/alerts.py`
    - Disabled by default; sends failed-action alerts only to the configured test destination when `SUPERVISOR_ALERT_APPROVAL_REF` is set; hook into the Executor's PARTIAL_FAILURE transition
    - _Requirements: 13.9_
  - [ ] 13.20 Write property test for fenced leases `backend/tests/pbt/test_p16_fenced_leases.py`
    - **Property 16: Fenced leases: a stale lease holder cannot overwrite action status**
    - Generate interleavings of lease acquire/expire/re-acquire and status writes against the transactional fake; add one emulator-marked case
    - **Validates: Requirements 12.8**

- [ ] 14. Checkpoint - Business integrations
  - Ensure all tests pass, ask the user if questions arise. Record which actions are mock-tested vs live-tested and observed spend in STATUS.md.

- [ ] 15. Voice: ADK Live adapter and audio
  - [ ] 15.1 Write failing negative voice tests first `backend/tests/unit/test_voice_negative.py`
    - The registered tool set contains no arm, confirm, execute, retry or write tool; a tool call carrying actor/role arguments is ignored in favour of the session actor
    - Output (model) transcription never reaches the arming grammar; text-fallback input never arms
    - Every tool handler returns `{status, retryable, message}` on success and on error; system instruction includes the consecutive tool-call cap
    - _Requirements: 2.5, 8.1, 9.5, 9.6, 15.4_
  - [ ] 15.2 Implement the Voice_Agent `backend/app/agent.py`
    - ADK agent with tools: lookup_customer, lookup_invoice, propose_draft, update_draft, request_clarification, read_back; each calls the Workflow_Engine with the session's authenticated actor
    - Multilingual system instruction (Hindi/English/Hinglish), duplicate-delivery prompt, explicit-date clarification, two-call cap; `custom_vocabulary` with Master_Data names and invoice IDs only when the A01 evidence records it as verified
    - _Requirements: 2.5, 2.6, 3.2, 3.3, 5.1, 5.5, 6.1, 6.5, 7.1_
  - [ ] 15.3 Implement the WS voice bridge `backend/app/voice.py`
    - `WS /ws/voice/{session}`: consume ticket, check Origin and owner, open ADK `run_live` with the configured model/location and transcription enabled; forward PCM16 16 kHz frames up and 24 kHz audio down
    - Emit events: transcript delta/final, audio, draft, read_back, arm_state, confirm_required, action_status, receipt, error; route only final input transcriptions of fresh user turns to the arming grammar
    - Accept text-fallback messages as user text; enforce `MAX_VOICE_SESSION_SECONDS` and audio stream size limit; accept audio only while the client reports mic active; never persist or log raw audio; register in `main.py`
    - _Requirements: 3.1, 3.4, 3.6, 9.1, 9.5, 14.4, 14.5, 15.1, 15.6_
  - [ ] 15.4 Implement reconnect and rehydration in `backend/app/voice.py`
    - On Live session drop or WS reconnect with a new ticket, restart the Live session seeded with the persisted Draft summary and version; keep exactly one Draft; send a `flush_audio` event; execution in progress continues and the receipt is pushed after reconnect
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 13.8_
  - [ ] 15.5 Write voice bridge tests `backend/tests/integration/test_voice_bridge.py`
    - Fake Live session: drop and reconnect rehydrates the same workflow ID and version with zero new actions; session limit closes the socket; ticket reuse rejected; echo of the read-back is not armed
    - _Requirements: 3.6, 4.2, 4.4, 9.5, 15.1_
  - [ ] 15.6 Implement audio worklets `frontend/src/audio/`
    - Capture worklet: downmix and resample mic input to 16 kHz mono PCM16LE frames; playback worklet: ordered 24 kHz PCM queue with `flush()` on reconnect, interrupt or `flush_audio`
    - _Requirements: 3.1, 4.3_
  - [ ] 15.7 Write Vitest tests for audio processing `frontend/src/audio/__tests__/`
    - Resampler output rate and length, PCM16LE encoding and clipping, playback queue order and flush
    - _Requirements: 3.1, 4.3_
  - [ ] 15.8 Write opt-in live language tests `backend/tests/cloud/test_live_languages.py`
    - Marker `cloud`, gated by `CLOUD_SMOKE_APPROVAL_REF` (Owner-approved, billable); stream the English, Hindi and Hinglish hero fixtures through the bridge and assert Draft fields (Sharma Traders, 12 delivered, 1 damaged, invoice asked); record mistakes and model/region/SDK in `evidence/a02-a03-<UTC timestamp>.json`
    - _Requirements: 3.2, 3.3, 2.1_

- [ ] 16. Frontend PWA and Manager_View
  - [ ] 16.1 Implement login, API client and routing `frontend/src/auth/`, `frontend/src/api/client.ts`, `frontend/src/App.tsx`
    - Firebase email/password sign-in only, no sign-up or password-reset-to-create flow; ID token attached to REST calls; `POST /api/sessions` for WS tickets; routes for Speak, Confirm, Receipt and Manager with role-aware navigation
    - _Requirements: 15.1, 15.2_
  - [ ] 16.2 Implement the Speak/Clarify screen `frontend/src/screens/Speak.tsx`
    - Mic start/stop, mute, live transcript, agent audio playback, clarification prompts, text-input fallback; specific messages for mic-permission denied and network failure that open the text fallback
    - _Requirements: 3.1, 3.4, 3.5_
  - [ ] 16.3 Implement the Confirm/Edit screen `frontend/src/screens/Confirm.tsx`, `frontend/src/components/HoldToConfirm.tsx`
    - Read_Back display with explicit dates, amount, intended actions, reminder time with source marked default until consent/change, no-settlement statement
    - Edit form sending expected version; arm-state indicator; HoldToConfirm using `hold_duration_ms` (early release sends nothing); Accessible_Confirm button operable by keyboard and screen reader with an explicit label; cancel button
    - Visible statement that voice arming provides no speaker identification, that the server cannot verify a physical hold, and that hold/accessible confirm authorizes execution
    - _Requirements: 7.1, 7.2, 7.3, 9.3, 9.4, 9.7, 10.2, 10.4_
  - [ ] 16.4 Implement the Receipt screen `frontend/src/screens/Receipt.tsx`
    - Per-action status, external references, not-applicable claim, PARTIAL_FAILURE display, retry control, MOCK label in Mock_Mode, receipt recovery after reconnect
    - _Requirements: 11.3, 13.1, 13.8, 14.1, 16.1_
  - [ ] 16.5 (P1) Implement the Manager_View `frontend/src/screens/Manager.tsx`
    - Workflow list with approved snapshot, actor, versions, action outcomes, attempts, timestamps and failed-action retry
    - _Requirements: 14.2, 13.5_
  - [ ] 16.6 Write Vitest component tests `frontend/src/__tests__/`
    - HoldToConfirm: early release sends no confirm, full hold sends challenge + version + hash; Accessible_Confirm via keyboard; disclaimers rendered; no sign-up link on login
    - _Requirements: 9.3, 9.4, 9.7, 15.2_
  - [ ] 16.7 Write Playwright e2e tests in Mock_Mode `frontend/e2e/`
    - Backend in `local_mock` with a scripted fake Live session and Chromium fake media device: MOCK banner visible, hero flow read-back, voice arm then hold-to-confirm, hold without arming, accessible confirm, early release, cancel, edit invalidates confirm, reconnect recovers the receipt, mic-denied shows text fallback
    - _Requirements: 3.5, 4.3, 7.1, 9.3, 9.4, 10.2, 10.4, 13.8, 16.1_
  - [ ]* 16.8 (P2) Implement optional static service worker `frontend/src/sw.ts`
    - Cache static build assets only; explicit bypass for `/api/`, `/ws/`, `/internal/`, Firebase auth and audio; Vitest test of the route filter
    - _Requirements: 18.4_

- [ ] 17. Checkpoint - Voice and frontend
  - Ensure all tests pass, ask the user if questions arise. Record Vitest and Playwright counts and which flows are mock-tested vs live-tested in STATUS.md.

- [ ] 18. Enterprise adapter tools, registration and same-workflow evidence
  - [ ] 18.1 Implement the full adapter `enterprise/agent.py`, `enterprise/client.py`
    - Exactly eight tools mapped to `/internal/enterprise/*`; HTTP client mints a Google ID token for the backend audience from the adapter runtime identity and forwards the end-user identity only from the Trusted_Invocation_Context (mechanism recorded in task 3 evidence), never from LLM-generated tool arguments; tool schemas carry no email/user ID/role parameter; every tool returns a Tool_Response
    - _Requirements: 17.1, 17.2, 17.5, 17.9, 2.5_
  - [ ] 18.2 Write adapter tests `enterprise/tests/test_adapter.py`
    - Tool inventory equals the eight allowed operations and contains no approve/execute/retry/write tool; client against the FastAPI TestClient returns Tool_Responses; backend denial surfaces as `status=error, retryable=false`
    - A forged email or user ID injected into tool arguments is not forwarded as identity; a missing trusted context yields `status=error, retryable=false`
    - _Requirements: 17.2, 17.3, 17.9, 2.5_
  - [ ] 18.3 Extend `enterprise/deploy.sh` for the full adapter and registration
    - Deploy to Agent Runtime and register in the Gemini Enterprise app (`global`); grant the adapter SA only permission to invoke the backend; restrict invoke IAM on the reasoning engine to the Owner and the Gemini Enterprise service agent; record resource names; on any failure write A25 `blocked` with the exact error
    - Real deploy, IAM binding and registration require Owner approval via `owner_gate.sh`; dry-run default
    - _Requirements: 17.1, 17.4, 17.8, 17.10, 2.8, 19.3_
  - [ ] 18.4 Write Enterprise evidence scripts `scripts/check_adapter_iam.sh`, `scripts/enterprise_e2e_evidence.py`
    - `check_adapter_iam.sh` (read-only): list roles held by the adapter SA and fail if any grants Firestore, Sheets, Calendar, Cloud Tasks or approval capability; read the reasoning-engine IAM policy and fail if any principal other than the Owner and the Gemini Enterprise service agent can invoke it
    - `enterprise_e2e_evidence.py` (opt-in, Owner-approved): given a workflow ID created through the registered adapter, read Firestore to prove the PWA-confirmed workflow, approved plan and receipt are the same records, call each prohibited operation through the adapter path and assert denial + Audit_Event with destinations unchanged; write `evidence/a25-a30-<UTC timestamp>.json`
    - _Requirements: 17.3, 17.4, 17.7, 17.8, 17.10_

- [ ] 19. Deployment, measurement and delivery
  - [ ] 19.1 Write `infra/deploy.sh` (dry-run default)
    - Build and push the image to Artifact Registry in `asia-south1`; `gcloud run deploy` with the Cloud Run service account, min instances 0, `MAX_INSTANCES` required from env, finite `--timeout` for WebSockets, env config with no secrets; explicit `--ingress=all`; public invoker (`allUsers` with `roles/run.invoker` or `--no-invoker-iam-check`) only with a separate `PUBLIC_ACCESS_APPROVAL_REF` (the Owner approved `allUsers` `roles/run.invoker` for the `fieldvoice` service only on 2 Dec 2026, D8)
    - `--apply` gated by `owner_gate.sh`; print the deployed URL, ingress and invoker configuration and write `evidence/a26-deploy-<UTC timestamp>.md`
    - _Requirements: 18.1, 18.2, 18.5, 2.7, 15.8, 19.3_
  - [ ] 19.2 Write `infra/cleanup.sh` (dry-run default)
    - List FieldVoice Cloud Run services, images, queues, Agent Runtime deployments, budgets and service accounts with estimated impact; delete only with `--apply` and Owner approval; never delete the Firestore database or the Sheet/calendar unless a separate explicit flag and approval ref are given
    - _Requirements: 19.3, 20.1_
  - [ ] 19.3 Write stub-gcloud tests `scripts/tests/test_deploy_cleanup.sh`
    - Dry-run makes no mutating call; missing approval refs refused; `--ingress=all` present; `allUsers` invoker binding and `--no-invoker-iam-check` absent without `PUBLIC_ACCESS_APPROVAL_REF`; min instances 0 and finite timeout present in the printed command; cleanup never targets Firestore without the extra flag
    - _Requirements: 18.2, 18.5, 19.3_
  - [ ] 19.4 Write opt-in deployed smoke tests `frontend/playwright.deployed.config.ts`, `frontend/e2e/deployed/`
    - Skipped unless `DEPLOYED_URL` and `CLOUD_SMOKE_APPROVAL_REF` are set; desktop and mobile emulation; record the observed ingress/invoker configuration; unauthenticated requests to every protected route from the 10.7 inventory denied by the app, login, mic capture, WSS session, reconnect then verified receipt; screenshots and redacted logs to `evidence/a26-*`
    - _Requirements: 18.3, 18.5, 15.1, 15.10, 13.8_
  - [ ] 19.5 Write the measurement script `scripts/measure.py`
    - Record per-trial manual and voice durations for identical synthetic cases, field correctness, completion status; output CSV and a summary with sample sizes, successful and failed trials separated; no extrapolated claims
    - _Requirements: 20.2_
  - [ ] 19.6 Write the evidence checker `scripts/check_evidence.py`
    - Parse `docs/acceptance-tests.md` status rows and `STATUS.md`; fail if any A01–A30 has zero or multiple Evidence_Statuses, if a mock-environment row is labeled live-tested or deployed, or if A25 is `registered` without an evidence file showing a successful invocation; wire into `make verify` with lint, tests and secret scan
    - _Requirements: 16.6, 17.8, 15.9, 20.3_
  - [ ] 19.7 Write `README.md`, deploy/cleanup runbook updates and the demo script
    - Clean-clone setup, seed, mock run, test commands, architecture, security limits (including the hold-gesture limitation), known gaps, owner-gated cloud steps, cleanup; update `docs/cloud-runbook.md` and `docs/demo-submission.md` with the 1–2 minute demo storyboard (Enterprise draft → PWA confirm → receipt in Enterprise) and placeholders for video link and verified portal cutoff
    - _Requirements: 20.1, 20.3, 16.5_

- [ ] 20. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise. Run `make verify`, update STATUS.md with commit, test counts, actual cloud resources, observed spend and unresolved blockers, and leave each acceptance ID at its true Evidence_Status.

## Notes

- Only truly optional polish is marked with `*`: the supervisor alert (13.19) and the static service worker (16.8). All test sub-tasks, including every Hypothesis property test (Properties 1–16, at least 100 examples each), are required.
- **Priority (owner, 2 Dec 2026, D7).** Untagged tasks are P0; tagged tasks carry `(P1)` or `(P2)` in the title, and numbering is unchanged.
  - **P0:** cloud access + live smoke; Enterprise access + registration smoke; shared workflow engine; hi/en/Hinglish voice; grounding; extraction + follow-ups; explicit confirmation; the four actions with real Sheets/Firestore/Calendar and labeled demo claims; auth/authz/duplicate prevention; mobile UI + truthful receipt; basic audit; Cloud Run deploy; genuine Enterprise same-workflow integration; E2E evidence, README and demo.
  - **P1:** advanced Manager dashboard (16.5); full Cloud Tasks orchestration and repair (13.12), where P0 uses in-process dispatch from the Firestore outbox plus manual repair (13.9), labeled "Cloud Tasks dispatch deferred"; extended PBT/concurrency beyond Properties 1–16; advanced reconnection beyond the basic rehydration in 15.4.
  - **P2:** `custom_vocabulary` optimization (beyond the A01 probe), supervisor notifications (13.19), static offline shell (16.8), UI polish.
  - Security and correctness checks (authz, idempotency, external result verification, fenced leases, route-auth inventory) are never deferred.
  - **P1/P2 items present in the code (2 Dec 2026; existence only, checkboxes and Evidence_Status unchanged):**
    - (P1, 13.12) Cloud Tasks dispatch exists: `backend/app/dispatch.py` enqueues task `plan-<plan_id>` with OIDC as `fv-tasks`, falls back to inline execution on enqueue failure, and `backend/app/api/tasks.py` exposes `/internal/tasks/execute` and `/internal/tasks/repair` (D9).
    - (P1, 16.5) A basic Manager screen exists (`frontend/src/screens/Manager.tsx`, backed by `GET /api/manager/workflows` and `GET /api/manager/audit/{wf_id}`); the advanced dashboard does not.
    - (P2) `custom_vocabulary` is configured on input transcription in `backend/app/voice.py`; the A01 probe accepted it without errors (`evidence/a01-live-smoke-20261202T085338Z.json`). No further optimization was done.
    - (P1, reconnect) `backend/app/voice.py` enables Live `session_resumption`; it has not been assessed against the advanced-reconnection item.
    - Not present: extended PBT/concurrency (Hypothesis currently covers only Properties 1, 2, 3, 7, 9, 10 and 13 in `backend/tests/pbt/test_properties.py`), supervisor notifications (13.19) and the static offline shell (16.8).
- Preflight runs in two phases (`scripts/preflight.sh --phase a|b`): PENDING_SETUP is not FAIL, and Enterprise BLOCKED blocks only A25/A30.
- Negative tests come first in each group (5.4, 7.1, 9.1, 10.1, 11.1, 15.1) and are expected to fail until the following sub-tasks land.
- Every billable, IAM, public-deployment, sharing or registration step is a dry-run-default script gated by `scripts/lib/owner_gate.sh` (`--apply` + `OWNER_APPROVAL_REF`, spend pause at observed gross usage of INR 6,600, 75% of the INR 8,800 budget). The coding work is complete when the script and its stub tests pass; running `--apply` is an Owner action and is recorded separately.
- Writing a script or scaffold does not make an acceptance ID pass. Evidence_Status follows the actual run: implemented, mock-tested, live-tested, deployed, simulated or blocked. Mock_Mode results never count as live-tested or deployed.
- A25 stays `blocked` with the exact error if Gemini Enterprise access, licensing or registration is unavailable; local work continues.
- Exact ADK 2.x live APIs, `custom_vocabulary` support and the Enterprise trusted end-user identity mechanism (Trusted_Invocation_Context) are verified in tasks 2 and 3 before later tasks depend on them.
- Update STATUS.md at each checkpoint with commit, test counts, actual cloud resources, observed spend and blockers.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.2", "2.1", "3.1"] },
    { "id": 1, "tasks": ["1.3", "2.2", "3.2"] },
    { "id": 2, "tasks": ["2.3", "3.3"] },
    { "id": 3, "tasks": ["4"] },
    { "id": 4, "tasks": ["5.1"] },
    { "id": 5, "tasks": ["5.2", "5.3"] },
    { "id": 6, "tasks": ["5.4"] },
    { "id": 7, "tasks": ["5.5", "5.6"] },
    { "id": 8, "tasks": ["5.7"] },
    { "id": 9, "tasks": ["6"] },
    { "id": 10, "tasks": ["7.1"] },
    { "id": 11, "tasks": ["7.2"] },
    { "id": 12, "tasks": ["7.3", "7.7", "7.9", "8.1"] },
    { "id": 13, "tasks": ["7.4", "7.5", "7.8", "8.2"] },
    { "id": 14, "tasks": ["7.6", "7.10", "9.1"] },
    { "id": 15, "tasks": ["9.2", "9.4"] },
    { "id": 16, "tasks": ["9.3", "9.5", "9.6"] },
    { "id": 17, "tasks": ["9.7", "9.8", "9.9"] },
    { "id": 18, "tasks": ["9.10", "10.1"] },
    { "id": 19, "tasks": ["10.2", "10.4"] },
    { "id": 20, "tasks": ["10.3", "11.1"] },
    { "id": 21, "tasks": ["10.5"] },
    { "id": 22, "tasks": ["10.6", "10.7", "11.2"] },
    { "id": 23, "tasks": ["11.3"] },
    { "id": 24, "tasks": ["12"] },
    { "id": 25, "tasks": ["13.1", "13.5", "13.17"] },
    { "id": 26, "tasks": ["13.2", "13.3", "13.4", "13.6", "13.8"] },
    { "id": 27, "tasks": ["13.7"] },
    { "id": 28, "tasks": ["13.9"] },
    { "id": 29, "tasks": ["13.10", "13.11", "13.12", "13.20"] },
    { "id": 30, "tasks": ["13.13"] },
    { "id": 31, "tasks": ["13.14", "13.15"] },
    { "id": 32, "tasks": ["13.16", "13.19"] },
    { "id": 33, "tasks": ["13.18"] },
    { "id": 34, "tasks": ["14"] },
    { "id": 35, "tasks": ["15.1", "15.6"] },
    { "id": 36, "tasks": ["15.2", "15.7"] },
    { "id": 37, "tasks": ["15.3"] },
    { "id": 38, "tasks": ["15.4", "16.1"] },
    { "id": 39, "tasks": ["15.5", "15.8", "16.2", "16.3", "16.4", "16.5"] },
    { "id": 40, "tasks": ["16.6", "16.7", "16.8"] },
    { "id": 41, "tasks": ["17"] },
    { "id": 42, "tasks": ["18.1", "19.1", "19.2", "19.5", "19.6"] },
    { "id": 43, "tasks": ["18.2", "18.3", "18.4", "19.3", "19.4"] },
    { "id": 44, "tasks": ["19.7"] },
    { "id": 45, "tasks": ["20"] }
  ]
}
```
