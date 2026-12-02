# Requirements Document

## Introduction

FieldVoice (AgentForge, solo owner Soham Banerjee, submission deadline 6 Dec 2026 subject to the portal cutoff) is a voice-first delivery update for field workers speaking Hindi, English or Hinglish. The Worker reports a delivery; FieldVoice grounds customer and invoice against synthetic Master_Data, asks targeted clarification questions, reads back the validated record and requires explicit human authorization before any financial or operational write. After confirmation FieldVoice executes up to four Business_Actions (update_ledger in Google Sheets, log_visit in Firestore, raise_claim in the Demo_Claims_Adapter when damage is greater than zero, set_reminder in Google Calendar), verifies each external outcome and returns a truthful per-action Receipt with audit history for a Manager.

Scope is one delivery workflow with synthetic data only. FieldVoice is not integrated with a real ERP and does not settle payments or claims. Optional features are a supervisor alert to a test destination and a static service-worker shell. Gemini Enterprise registration is a separate gate subject to account access; blocked access is recorded as BLOCKED, not as a pass.

Hero case: "Sharma Traders ko 12 cartons deliver kiya, ek damaged hai, payment Friday ko due hai." FieldVoice asks for the invoice, the Worker replies "INV-2291", FieldVoice grounds customer C001 and, with the clock set to 2 Dec 2026, resolves Friday to 4 Dec 2026 with a default reminder of 09:00 Asia/Kolkata offered for consent.

Each acceptance criterion cites acceptance IDs (A01–A30) from `docs/acceptance-tests.md`. Owner decisions D0–D9 are recorded in `docs/decision-log.md`; D7 records the 2 Dec 2026 targeted corrections and the P0/P1/P2 priority, D8 the Owner authorizations and D9 the implementation decisions made during the build.

## Glossary

- **FieldVoice**: The complete system: PWA, Backend, Voice_Agent and Enterprise_Adapter.
- **PWA**: The React TypeScript progressive web app used by the Worker and the Manager, served same-origin with the Backend.
- **Backend**: The Python FastAPI service on Cloud Run that owns validation, session identity, approval, execution and Receipts.
- **Voice_Agent**: The ADK agent hosted by the Backend and connected to the Live_Model; permitted to look up data, propose and update Drafts, request clarification and read back.
- **Live_Model**: The Gemini Live model selected by environment configuration; primary model `gemini-3.8-live` in `asia-south1` through Google Cloud Vertex AI / Agent Platform authentication with ADC.
- **Fallback_Model**: `gemini-live-2.5-flash-native-audio` in `us-central1`, usable only with recorded Owner approval and retiring 13 Dec 2026.
- **Workflow_Engine**: The Backend component that holds the workflow state machine, validation rules and Canonical_Hash, shared by the Voice_Agent and the Enterprise_Adapter.
- **Approval_Service**: The Backend component that arms, confirms and validates Approval_Tokens.
- **Executor**: The Backend component that runs and verifies Business_Actions of an Approved_Action_Plan, dispatched in-process from the Firestore outbox (P0) or through Cloud Tasks (P1).
- **Approved_Action_Plan**: The immutable record, identified by an action plan ID, that a successful authenticated confirmation creates; bound to workflow ID, Draft version, Canonical_Hash and the approved Business_Action set. It is the only authority for business writes.
- **Dispatch_Intent**: The Firestore outbox record requesting execution of one Approved_Action_Plan, written in the same transaction as the Approved_Action_Plan.
- **Execution_Lease**: A time-bounded claim on one Business_Action carrying a per-action monotonic fence token; Action_State writes carrying a stale fence token are rejected.
- **Enterprise_Adapter**: The draft-capable, execution-restricted ADK agent deployed on Agent Runtime and registered in a Gemini Enterprise app, restricted to the operations listed in Requirement 17.
- **Trusted_Invocation_Context**: The end-user identity supplied by the platform at invocation (for example ADK session/user context provided by Agent Runtime / Gemini Enterprise; exact mechanism verified in the Enterprise spike), never by the Live_Model, an LLM-generated tool argument or a non-adapter caller.
- **Auth_Service**: The Backend component that validates Firebase ID tokens, service identities and roles.
- **Preflight_Check**: The documented two-phase verification. Phase A covers authentication, ADC, the credited billing account, project, permissions, available regions and Gemini Enterprise eligibility; Phase B covers required APIs and infrastructure after Owner-approved provisioning. Each item reports PASS, FAIL, PENDING_SETUP or BLOCKED.
- **Worker**: The authenticated field-worker test account, identified by immutable Firebase UID.
- **Manager**: The authenticated manager test account, identified by immutable Firebase UID.
- **Owner**: Soham Banerjee, the only person who approves billable, IAM, sharing, public and destructive operations.
- **Master_Data**: Synthetic customers and invoices, including C001 Sharma Traders with invoice INV-2291 (12 cartons, example outstanding amount) and C002 Mehta Stores with a separate invoice for negative tests.
- **Draft**: The versioned delivery record identified by a server-generated workflow ID; fields include customer_id, invoice_id, delivered_qty, damaged_qty, payment_due_date, reminder_at with timezone, amount_minor from the invoice, currency INR and the intended Business_Actions.
- **Canonical_Hash**: The hash of the normalized Draft content and approved Business_Action set for one Draft version.
- **Read_Back**: The spoken and visual presentation of the complete validated Draft and intended Business_Actions.
- **Arming_Window**: The period after a Read_Back finishes playing during which a spoken affirmative can move the workflow to ARMED.
- **Hold_To_Confirm**: The physical press-and-hold control in the PWA that authorizes execution after the configured hold duration.
- **Accessible_Confirm**: The keyboard and screen-reader operable explicit confirmation control equivalent to Hold_To_Confirm.
- **Approval_Token**: The server-generated, single-use, expiring token bound to actor, workflow ID, Draft version and Canonical_Hash.
- **Workflow_State**: One of DRAFT, VALIDATED, AWAITING_CONFIRMATION, ARMED, CONFIRMED, EXECUTING, COMPLETED, PARTIAL_FAILURE, CANCELLED, EXPIRED.
- **Business_Action**: One of update_ledger, log_visit, raise_claim, set_reminder.
- **Action_State**: One of PENDING, IN_PROGRESS, SUCCEEDED, SKIPPED, FAILED, RECONCILIATION_REQUIRED.
- **Action_Key**: The stable identifier derived from workflow ID, Draft version and Business_Action type.
- **Demo_Claims_Adapter**: The Firestore-backed demo claims REST adapter, labeled as demo and not connected to any real insurer or ERP.
- **Tool_Response**: The structured result of a Voice_Agent or Enterprise_Adapter tool, containing status, retryable and message fields.
- **Receipt**: The per-action outcome summary derived from verified external results.
- **Audit_Event**: An immutable record of a workflow transition, approval, action attempt or authorization denial.
- **Manager_View**: The PWA screen showing audit history and failed actions to the Manager.
- **Mock_Mode**: The local mode using fake connectors, visibly labeled MOCK.
- **Cloud_Mode**: The mode using real Google Cloud services on the credited project.
- **Evidence_Status**: One of implemented, mock-tested, live-tested, deployed, simulated, blocked.
- **Evidence_Ledger**: `STATUS.md` and `docs/acceptance-tests.md` records of commands, environments, results and evidence paths.

## Requirements

### Requirement 1: Cloud preflight

**User Story:** As the Owner, I want account, billing and permission checks to pass before any cloud work, so that FieldVoice runs on the correct credited project without surprise costs.

#### Acceptance Criteria

1. WHEN cloud work is about to start, THE Preflight_Check SHALL run Phase A and verify a valid gcloud login, Application Default Credentials, a dedicated FieldVoice project, a linked credited billing account with remaining balance and expiry, required IAM permissions, available regions and Gemini Enterprise eligibility (precondition for A01, A25, A26).
2. IF any Phase A item other than Gemini Enterprise eligibility is FAIL, THEN THE FieldVoice SHALL limit work to Mock_Mode and local tasks and record the failing item and required Owner action in the Evidence_Ledger.
3. WHEN the Preflight_Check runs, THE Preflight_Check SHALL record the locations of existing resources and the availability of `asia-south1` for each required service before any provisioning.
4. WHEN Phase A runs, THE Preflight_Check SHALL record whether Gemini Enterprise app access, the Gemini Enterprise Admin role and the Discovery Engine API are available, and IF any is unavailable, THEN THE Preflight_Check SHALL record Enterprise as BLOCKED with the exact error, blocking only Enterprise acceptance (A25, A30) and not Owner-authorized Live API development (A01).
5. THE Evidence_Ledger SHALL record project ID, region, model ID and SDK versions without secrets, tokens or credentials.
6. WHEN the Owner has approved provisioning, THE Preflight_Check SHALL run Phase B and verify the required APIs and infrastructure (precondition for A15, A26).
7. THE Preflight_Check SHALL report each item as PASS, FAIL, PENDING_SETUP or BLOCKED, and SHALL report a disabled API or a not-yet-created resource as PENDING_SETUP, not FAIL.

### Requirement 2: Live model and region configuration

**User Story:** As the Owner, I want the verified Live_Model and regions to be explicit and configurable, so that voice behavior is reproducible and never silently degraded.

#### Acceptance Criteria

1. WHEN the Live_Model spike runs, THE Backend SHALL verify real bidirectional audio, input transcription, output transcription and a harmless function call with `gemini-3.8-live` in `asia-south1` using google-adk 2.x, and record model, region, SDK versions and observed latency (A01).
2. THE Backend SHALL read Live_Model ID and location from environment configuration.
3. IF the configured Live_Model or location is unavailable, THEN THE Backend SHALL fail closed with a configuration error and keep the configured model and region unchanged.
4. WHERE the Owner has recorded approval for the Fallback_Model, THE Backend SHALL use the Fallback_Model in `us-central1` and THE Evidence_Ledger SHALL label all affected evidence as Fallback_Model with the 13 Dec 2026 retirement date (A01).
5. THE Voice_Agent SHALL return every tool result as a Tool_Response with status, retryable and message fields (A01).
6. WHERE custom vocabulary support is verified for the Live_Model, THE Voice_Agent SHALL configure custom vocabulary with Master_Data customer names and invoice IDs.
7. THE FieldVoice SHALL deploy the Live_Model session, Cloud Run, Firestore, Cloud Tasks, Artifact Registry and Agent Runtime in `asia-south1` and the Gemini Enterprise app in `global` (A26).
8. IF Gemini Enterprise access is restricted to US locations, THEN THE FieldVoice SHALL move only the Enterprise_Adapter Agent Runtime to `us-central1` and THE Evidence_Ledger SHALL document cross-region communication, latency, data residency and cost (A25).

### Requirement 3: Voice interaction

**User Story:** As a Worker, I want to speak my delivery update in Hindi, English or Hinglish and hear replies, so that I can report without typing.

#### Acceptance Criteria

1. WHEN an authenticated Worker grants microphone permission, THE PWA SHALL stream audio to the Backend, display the transcript and play the Voice_Agent audio reply (A02).
2. THE Voice_Agent SHALL accept English, Hindi and mixed Hindi-English speech and produce the correct Draft fields for each language in the acceptance cases (A02, A03).
3. WHEN the hero Hinglish input is spoken, THE Voice_Agent SHALL extract customer Sharma Traders, 12 delivered and 1 damaged, and ask for the invoice (A03).
4. THE PWA SHALL provide stop, mute and text-input fallback controls.
5. IF microphone permission is denied or the network fails, THEN THE PWA SHALL display the specific error and offer the text-input fallback.
6. WHILE a voice session is open, THE Backend SHALL end the session at the configured session limit (default 5 minutes) and capture audio only while the Worker has the microphone active.

### Requirement 4: Interruption and reconnect

**User Story:** As a Worker, I want an interrupted call to resume my existing record, so that I do not lose work or create duplicates.

#### Acceptance Criteria

1. THE Workflow_Engine SHALL persist the Draft and Draft version server-side, independent of Live_Model conversation memory (A04).
2. WHEN a voice connection drops, THE Backend SHALL reconnect or restart the Live_Model session and rehydrate the same Draft from persisted state (A04).
3. WHEN a reconnect occurs, THE PWA SHALL clear stale audio playback (A04).
4. WHEN a reconnect occurs, THE Workflow_Engine SHALL keep exactly one Draft and zero additional Business_Actions for the workflow (A04).

### Requirement 5: Grounded extraction

**User Story:** As a Worker, I want my update matched to the right customer and invoice, so that the record is correct.

#### Acceptance Criteria

1. WHEN a Worker reports a delivery, THE Voice_Agent SHALL propose a Draft containing customer, invoice, delivered quantity, damaged quantity, payment due date, timezone and requested workflow (A05).
2. WHEN a Draft references an invoice, THE Workflow_Engine SHALL take amount_minor in integer paise and currency INR from the matching Master_Data invoice (A05).
3. WHEN invoice INV-2291 is provided for Sharma Traders, THE Workflow_Engine SHALL match customer C001 and the Master_Data outstanding amount (A05).
4. THE Workflow_Engine SHALL derive payment amount from the invoice only, and SHALL record no payment as received.
5. IF the same invoice already has a logged delivery, THEN THE Voice_Agent SHALL warn the Worker and ask whether the report is a new delivery.

### Requirement 6: Validation and clarification

**User Story:** As a Worker, I want targeted follow-up questions instead of guesses, so that invalid data never reaches business systems.

#### Acceptance Criteria

1. IF a required Draft field is missing, THEN THE Voice_Agent SHALL ask a targeted question for that field and THE Workflow_Engine SHALL keep the workflow out of AWAITING_CONFIRMATION (A06).
2. IF the invoice belongs to a different customer, THEN THE Workflow_Engine SHALL reject the Draft field with an explanation and perform zero writes (A07).
3. IF a quantity is negative or non-integer, damaged quantity exceeds delivered quantity, or delivered quantity exceeds the invoice quantity, THEN THE Workflow_Engine SHALL reject the value with an explanation and THE Voice_Agent SHALL ask for a correction (A07).
4. WHEN a relative date is spoken, THE Workflow_Engine SHALL resolve the date against the injected server clock in Asia/Kolkata and display the explicit date; with the clock at 2 Dec 2026, "Friday" SHALL resolve to 4 Dec 2026 (A08).
5. IF a relative date is ambiguous or invalid, THEN THE Voice_Agent SHALL ask the Worker for an explicit date (A08).
6. WHEN all required fields pass validation, THE Workflow_Engine SHALL move the workflow from DRAFT to VALIDATED.

### Requirement 7: Read-back

**User Story:** As a Worker, I want to hear and see the exact record and actions before confirming, so that I authorize only what I intend.

#### Acceptance Criteria

1. WHEN a workflow reaches VALIDATED, THE Voice_Agent SHALL speak and THE PWA SHALL display the Read_Back of normalized values, explicit dates in Asia/Kolkata, invoice-derived amount and intended Business_Actions, and THE Workflow_Engine SHALL move the workflow to AWAITING_CONFIRMATION (A09).
2. WHEN a payment due date is present, THE Voice_Agent SHALL propose a reminder at 09:00 Asia/Kolkata and THE PWA SHALL show the reminder time with its source marked as default until the Worker consents or changes the time (A09).
3. THE Read_Back SHALL state that FieldVoice performs no payment or claim settlement and that raise_claim targets the Demo_Claims_Adapter (A09).

### Requirement 8: Write protection before confirmation

**User Story:** As the Owner, I want every business-write path blocked until confirmation, so that model output cannot cause side effects.

#### Acceptance Criteria

1. IF a Business_Action request has no matching Approved_Action_Plan, or the workflow is not CONFIRMED, EXECUTING or in authorized PARTIAL_FAILURE recovery, THEN THE Backend SHALL reject the request, including direct tool calls from the Voice_Agent or Enterprise_Adapter, and record an Audit_Event for each rejection (A10).
2. WHILE no Approved_Action_Plan exists for a workflow, THE Backend SHALL permit only read lookups, Draft persistence and Audit_Event persistence (A10).
3. IF a Business_Action is requested before confirmation, THEN THE Backend SHALL leave the Sheet, Firestore visit, Demo_Claims_Adapter and Calendar destinations unchanged (A10).
4. THE Executor SHALL execute a Business_Action only when it matches the Approved_Action_Plan's workflow ID, Draft version, Canonical_Hash and action plan ID, and SHALL never authorize execution based solely on the Workflow_State name (A10, A21).

### Requirement 9: Two-stage human approval

**User Story:** As a Worker, I want to say yes by voice and then physically confirm, so that the product stays voice-first while writes require explicit human authorization.

#### Acceptance Criteria

1. WHEN a fresh final Worker input transcription inside the Arming_Window matches the conservative affirmative grammar with no negation, THE Approval_Service SHALL move the workflow from AWAITING_CONFIRMATION to ARMED (A11).
2. WHEN a workflow becomes ARMED, THE Approval_Service SHALL leave all Business_Actions unexecuted until a Hold_To_Confirm or Accessible_Confirm is received (A11).
3. WHEN the Worker completes Hold_To_Confirm or Accessible_Confirm with a valid Approval_Token on a workflow in AWAITING_CONFIRMATION or ARMED, THE Approval_Service SHALL, in one Firestore transaction, consume the Approval_Token, persist the Approved_Action_Plan, its per-action records and its Dispatch_Intent, and move the workflow to CONFIRMED (A11, A14).
4. IF the Worker releases Hold_To_Confirm before the configured hold duration, THEN THE Approval_Service SHALL keep the workflow in its current Workflow_State.
5. IF an arming utterance is a partial transcript, Live_Model output, assistant-playback echo, ambiguous, negated or received outside the Arming_Window, THEN THE Approval_Service SHALL keep the workflow unarmed and THE Voice_Agent SHALL ask for clarification (A11).
6. THE Approval_Service SHALL perform all arming and confirmation checks in the Backend, independent of any Live_Model or Enterprise_Adapter output (A11, A23).
7. THE PWA SHALL state that voice arming provides no speaker identification, that the Backend cannot verify a physical hold, and that Hold_To_Confirm or Accessible_Confirm authorizes execution (A11).
8. THE Approval_Service SHALL enforce as the security boundary the authenticated identity, an explicit confirmation request, a single-use server challenge, the Draft version, the Canonical_Hash and the expiry, and SHALL treat speech arming and hold duration as UX safeguards, not biometric authentication (A11).
9. WHILE a workflow is ARMED without an explicit confirmation request, THE Approval_Service SHALL execute no Business_Action, so that background or echoed audio never independently authorizes execution (A11).
10. WHEN the Arming_Window elapses while a workflow is ARMED and no confirmation has arrived, THE Approval_Service SHALL move the workflow from ARMED to AWAITING_CONFIRMATION (A11).

### Requirement 10: Approval binding, invalidation and concurrency

**User Story:** As the Owner, I want approvals bound to one exact record version, so that stale, foreign or repeated confirmations never execute.

#### Acceptance Criteria

1. WHEN an Approval_Token is issued, THE Approval_Service SHALL bind the Approval_Token to the authenticated actor, workflow ID, Draft version, Canonical_Hash, approved Business_Action set and expiry time (A11).
2. WHEN a Draft changes after Read_Back, including in AWAITING_CONFIRMATION, ARMED or EXPIRED, THE Workflow_Engine SHALL move the workflow to DRAFT, increment the Draft version, recompute the Canonical_Hash, invalidate every previously issued Approval_Token and arming, and require a fresh Read_Back (A12).
3. IF a confirmation carries a stale version, mismatched Canonical_Hash, expired or consumed Approval_Token, or an actor other than the workflow owner, THEN THE Approval_Service SHALL reject the confirmation, record an Audit_Event and require a fresh Read_Back (A12, A13, A14).
4. WHEN the Worker cancels before confirmation, THE Workflow_Engine SHALL move the workflow to CANCELLED with zero business writes (A13).
5. WHEN duplicate or concurrent confirmations arrive for one workflow version, THE Approval_Service SHALL consume the Approval_Token, create exactly one Approved_Action_Plan with its per-action records and record its Dispatch_Intent atomically in one Firestore transaction (A14).
6. IF a Draft edit arrives after the workflow reaches CONFIRMED, THEN THE Workflow_Engine SHALL reject the edit and require a separate amendment workflow (A14).
7. WHEN a duplicate confirmation arrives after a successful approval, THE Approval_Service SHALL return the existing approved result idempotently, without changing the approved workflow or creating another Approved_Action_Plan (A14).
8. WHEN the Approval_Token expires before confirmation, THE Workflow_Engine SHALL move the workflow from AWAITING_CONFIRMATION or ARMED to EXPIRED with zero business writes (A13).
9. WHEN the current Draft of an EXPIRED workflow is re-validated, THE Workflow_Engine SHALL move the workflow to VALIDATED and, after a fresh Read_Back, to AWAITING_CONFIRMATION with a new Approval_Token, and THE Approval_Service SHALL keep every previous Approval_Token invalid (A13).

### Requirement 11: Action derivation

**User Story:** As a Worker, I want the system to perform only the actions my record calls for, so that receipts match reality.

#### Acceptance Criteria

1. WHEN a workflow becomes CONFIRMED, THE Workflow_Engine SHALL derive the action plan from validated fields: update_ledger, log_visit, raise_claim when damaged_qty is greater than 0, and set_reminder when a payment due date is present (A15).
2. WHEN the hero workflow is confirmed, THE Executor SHALL produce exactly one verified Sheet row, one visit document, one claim document and one Calendar event with real external references (A15).
3. IF damaged_qty equals 0, THEN THE Workflow_Engine SHALL mark raise_claim as SKIPPED and THE Receipt SHALL show raise_claim as not applicable (A16).
4. THE Demo_Claims_Adapter SHALL create claims with status OPEN and the label demo.

### Requirement 12: Idempotent execution and verification

**User Story:** As the Owner, I want each action to land exactly once at a deterministic destination, so that retries never duplicate business records.

#### Acceptance Criteria

1. THE Executor SHALL persist each Business_Action with its Action_Key, action plan ID, Action_State, lease expiry, fence token, attempt count, external reference, result digest and sanitized error (A17).
2. WHEN update_ledger runs, THE Executor SHALL reserve a unique row transactionally, write the fixed range with RAW input and read the row back to compare values (A17).
3. WHEN log_visit or raise_claim runs, THE Executor SHALL create the Firestore document at the ID derived from the Action_Key and compare the stored payload with the approved payload (A17).
4. WHEN set_reminder runs, THE Executor SHALL insert the Calendar event with the deterministic event ID derived from the Action_Key on the dedicated test calendar with no attendees, and read the event back (A17).
5. WHEN a Business_Action is repeated or a timeout follows external success, THE Executor SHALL read the deterministic destination first and record SUCCEEDED without a second write when the stored values match (A17).
6. IF a reserved row, event or document holds a different workflow ID or conflicting payload, THEN THE Executor SHALL set the Business_Action to RECONCILIATION_REQUIRED and leave the existing record unmodified (A18).
7. THE Receipt SHALL report SUCCEEDED for a Business_Action only after independent read-back verification (A15, A17).
8. WHEN the Executor acquires an Execution_Lease, THE Executor SHALL issue a fence token greater than any previous token for that Business_Action, and IF a status write carries a stale fence token, THEN THE Executor SHALL reject the write and leave the Action_State unchanged (A21).

### Requirement 13: Failure, partial receipt and retry

**User Story:** As a Worker or Manager, I want failures shown truthfully and retried safely, so that completed actions are never replayed.

#### Acceptance Criteria

1. IF any Business_Action ends FAILED or RECONCILIATION_REQUIRED, THEN THE Workflow_Engine SHALL set the workflow to PARTIAL_FAILURE and THE Receipt SHALL show each verified successful action alongside each failed action (A19).
2. WHEN every applicable Business_Action is SUCCEEDED or SKIPPED, THE Workflow_Engine SHALL set the workflow to COMPLETED.
3. WHEN a transient error (HTTP 429, HTTP 5xx or network failure) occurs, THE Executor SHALL retry with bounded attempts and backoff (A20).
4. IF a permanent 4xx error occurs, THEN THE Executor SHALL mark the Business_Action FAILED with the sanitized reason and stop retrying (A20).
5. WHEN an authorized Worker or Manager retries a workflow, THE Executor SHALL re-run only FAILED actions after reconciling unknown outcomes and leave SUCCEEDED actions unchanged (A20).
6. WHEN the Executor restarts, a Cloud Tasks enqueue fails or a lease expires, THE Executor SHALL resume the approved actions through the authenticated repair path using the existing approved action plan (A21).
7. IF Cloud Tasks is unavailable or not yet implemented (P1), THEN THE Executor SHALL dispatch in-process from the Firestore Dispatch_Intent outbox with the explicit manual repair path and THE Evidence_Ledger SHALL label Cloud Tasks dispatch as deferred (A21).
8. WHEN a voice session disconnects during EXECUTING, THE Executor SHALL continue execution and THE PWA SHALL recover the Receipt on reconnect (A26).
9. WHERE the supervisor alert option is enabled with Owner approval, THE Backend SHALL send failed-action alerts only to the configured test destination.

### Requirement 14: Receipt, audit and Manager_View

**User Story:** As a Manager, I want authenticated audit history and failed actions, so that I can supervise outcomes.

#### Acceptance Criteria

1. THE PWA SHALL provide Speak/Clarify, Confirm/Edit and Receipt screens for the Worker, with per-action status, external references and retry control (A22).
2. WHEN a Manager opens the Manager_View, THE PWA SHALL show approved snapshot, actor, Draft versions, action outcomes, attempts and timestamps for demo workflows (A22).
3. THE Backend SHALL write Audit_Events with immutable IDs for every Workflow_State transition, approval, action attempt and authorization denial (A22).
4. THE Backend SHALL exclude raw audio, bearer tokens, passwords and secrets from logs, Audit_Events and Firestore records (A22).
5. THE Backend SHALL store transcripts only as minimized Draft summary and approval evidence.

### Requirement 15: Authentication and authorization

**User Story:** As the Owner, I want every request authenticated and role-checked by the server, so that only the right identity can view or change a workflow.

#### Acceptance Criteria

1. THE Auth_Service SHALL validate a Firebase ID token from Identity Platform / Firebase Authentication email/password on every protected REST endpoint and WebSocket connection (A23).
2. THE Auth_Service SHALL accept only the two dedicated test accounts (Worker and Manager), identified by immutable Firebase UID in the `WORKER_UIDS` and `MANAGER_UIDS` server allowlists with email used only for display; end-user self sign-up SHALL be disabled at the Identity Platform level, verified by a sign-up attempt returning `ADMIN_ONLY_OPERATION`, and THE PWA SHALL offer no self-registration (A23).
3. THE Auth_Service SHALL determine roles from trusted server configuration or Firebase Admin custom claims only (A23).
4. IF a role, actor or user ID is supplied by the frontend or by a Live_Model or Enterprise_Adapter tool argument, THEN THE Auth_Service SHALL ignore the supplied value and use the authenticated identity (A23).
5. IF a request targets a workflow owned by another actor or requires a role the caller lacks, THEN THE Auth_Service SHALL deny the request and record an Audit_Event (A23).
6. THE Backend SHALL enforce strict CORS and WebSocket Origin checks and configured limits on request body size, audio stream size, session duration and request rate (A23).
7. IF a call to the internal task endpoint lacks a valid OIDC token for the dedicated Cloud Tasks service identity and expected audience, THEN THE Auth_Service SHALL reject the call; Cloud Tasks and Enterprise_Adapter OIDC tokens SHALL be validated by a verifier separate from Firebase ID token verification, checking that the audience is the service URL and that the caller service-account email is on the allowlist (A23).
8. THE FieldVoice SHALL use separate least-privilege service identities for Cloud Run, Agent Runtime and Cloud Tasks, and hold write credentials only server-side (A23, A26).
9. THE repository SHALL contain no credentials, passwords, keys or ADC files (A28).
10. THE Backend SHALL require authentication on every route other than health and readiness, verified by an automated route-auth inventory test (A23).

### Requirement 16: Modes, persistence and evidence labeling

**User Story:** As the Owner, I want mock and cloud results clearly separated, so that evidence is never overstated.

#### Acceptance Criteria

1. WHILE FieldVoice runs in Mock_Mode, THE PWA SHALL display a visible MOCK banner and every Receipt SHALL be labeled MOCK (A24).
2. WHILE FieldVoice runs in Cloud_Mode, THE Backend SHALL persist workflows, approvals, actions and Audit_Events in Firestore (A24).
3. IF required Cloud_Mode configuration is missing or malformed, THEN THE Backend SHALL fail readiness and refuse business execution (A24).
4. THE Backend SHALL expose health and readiness endpoints that return no credential details (A24).
5. THE repository SHALL provide a reproducible seed script for Master_Data and tests runnable from a clean clone (A24).
6. THE Evidence_Ledger SHALL assign each acceptance ID one Evidence_Status and SHALL count Mock_Mode results only as mock-tested, never as live-tested or deployed (A24, A28).

### Requirement 17: Gemini Enterprise adapter

**User Story:** As the Owner, I want a registered Gemini Enterprise agent that shares the same workflow, so that the submission demonstrates Enterprise use without bypassing PWA confirmation.

#### Acceptance Criteria

1. THE Enterprise_Adapter SHALL be a draft-capable, execution-restricted ADK agent deployed on Agent Runtime and registered in a Gemini Enterprise app, calling the same Workflow_Engine, validation and Firestore records as the Voice_Agent (A25).
2. THE Enterprise_Adapter SHALL offer only these operations: search customers, look up invoices, retrieve business context, create Drafts, update unconfirmed Drafts, get workflow status, get Receipts and provide a deep link that opens the workflow in the PWA behind PWA login (A25).
3. IF the Enterprise_Adapter requests approval, execution, ledger update, claim creation, reminder scheduling, retry or any PWA confirmation bypass, THEN THE Backend SHALL deny the request and record an Audit_Event (A30).
4. THE Enterprise_Adapter service identity SHALL hold no business-write or approval permissions (A30).
5. WHEN a call authenticated as the Enterprise_Adapter service identity carries an end-user identity from the Trusted_Invocation_Context, THE Auth_Service SHALL map that identity to a fixed Firebase UID through the server allowlist (`ENTERPRISE_USER_MAP`, entries `email=UID`) and apply ownership checks (A25, A23).
6. IF the end-user identity is absent from the Trusted_Invocation_Context or unmapped, or the call is not authenticated as the Enterprise_Adapter service identity, THEN THE Auth_Service SHALL reject the call (A23).
7. WHEN the demo runs, THE FieldVoice SHALL show a Draft created from the registered Enterprise_Adapter, the same Draft opened and confirmed in the PWA, execution, and the Receipt retrieved through Gemini Enterprise (A25).
8. IF Gemini Enterprise access, licensing or registration is unavailable, THEN THE Evidence_Ledger SHALL record A25 as blocked with the exact error, and SHALL label no developer API, Agent Platform-only or Mock_Mode result as registered Gemini Enterprise (A25).
9. IF an email, user ID or role is supplied by the Live_Model, by an LLM-generated tool argument, or in a header from a caller other than the Enterprise_Adapter service identity, THEN THE Auth_Service SHALL reject it as identity evidence and record an Audit_Event (A23, A30).
10. THE FieldVoice SHALL restrict direct Agent Runtime invocation of the Enterprise_Adapter (IAM on the reasoning engine) to the Owner and the Gemini Enterprise service agent (A30).

### Requirement 18: Cloud Run deployment

**User Story:** As the Owner, I want the PWA and API deployed securely on Cloud Run, so that judges can use a real HTTPS app.

#### Acceptance Criteria

1. WHEN the Owner approves deployment, THE FieldVoice SHALL deploy the PWA and Backend as one same-origin container on Cloud Run in `asia-south1` over HTTPS with WSS (A26).
2. THE deployment SHALL set Cloud Run minimum instances to 0, an Owner-approved maximum instance count and a finite WebSocket request timeout (A26).
3. WHEN deployed, THE PWA SHALL capture microphone audio on desktop and mobile browsers, require authentication, and recover a verified Receipt after reconnect (A26).
4. WHERE the static service-worker option is enabled, THE PWA SHALL cache static assets only and exclude API, authentication and audio responses.
5. THE deployment SHALL set and document Cloud Run ingress `--ingress=all` and the invoker configuration, and WHERE browser login requires public invoker access (`allUsers` with `roles/run.invoker` or `--no-invoker-iam-check`), THE FieldVoice SHALL enable it only with recorded Owner approval while keeping app-level authentication on every protected route, verified by a deployed test (A23, A26). The Owner approved public invoker access (`allUsers` `roles/run.invoker`) for the `fieldvoice` service only on 2 Dec 2026 (D8).

### Requirement 19: Budget and cost control

**User Story:** As the Owner, I want spend bounded within the credit (about US$100), so that development stays below the 75% pause point without unapproved charges.

#### Acceptance Criteria

1. WHEN billing is verified, THE Owner SHALL have an INR 8,800 budget (the billing account currency is INR; about US$100) scoped to the dedicated FieldVoice project `fieldvoice-agentforge` (`projects/683025029361`, `--filter-projects`) that measures gross usage before promotional credits (`creditTypesTreatment=EXCLUDE_ALL_CREDITS`), with alert thresholds at 25%, 50%, 75% and 90%, and THE Evidence_Ledger SHALL note that alerts are not spend caps and that billing data may be delayed by hours up to about one day (A29).
2. WHEN observed gross usage reaches INR 6,600 (75% of the budget), THE FieldVoice project work SHALL pause new billable operations until the Owner records approval to continue (A29).
3. THE FieldVoice SHALL perform billable provisioning, IAM changes, public deployment, external sharing, subscriptions or paid capacity only after explicit Owner approval (A26, A29).
4. THE Evidence_Ledger SHALL record observed gross usage and remaining credit balance at each milestone (A29).

### Requirement 20: Delivery and measurement

**User Story:** As the Owner, I want a tested repository, honest measurements and a demo plan, so that the submission is complete and reproducible.

#### Acceptance Criteria

1. THE repository SHALL include source, dependency lockfiles, README, configuration template, deploy and cleanup scripts, evidence matrix and demo script (A28).
2. WHEN impact is measured, THE Evidence_Ledger SHALL record same-case manual and voice durations, field correctness, completion status and sample sizes, separating successful and failed trials (A27).
3. WHEN the submission is prepared, THE Evidence_Ledger SHALL record a 1–2 minute demo video link, verified link permissions, tested reviewer access and the verified portal cutoff (A28).
