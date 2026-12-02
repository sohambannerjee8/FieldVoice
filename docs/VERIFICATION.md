# FieldVoice verification summary (sanitized)

This public summary replaces the private raw evidence logs. Private identifiers (account emails, billing account, Enterprise app links and session IDs, Workspace resource IDs, Firebase UIDs) have been removed. Each environment is labelled:
- **local/mock**: in-memory fakes
- **live**: real Google Cloud API calls
- **deployed**: the public Cloud Run service
- **Enterprise browser**: the Gemini Enterprise web UI

## 1. Acceptance matrix (30 criteria)
**28 PASS · 0 PARTIAL · 1 NOT RUN · 1 IN PROGRESS**

| ID | Criterion | Result | Environment |
|---|---|---|---|
| A01 | Gemini Live native audio in/out + transcripts + tool call | PASS | live |
| A02 | English and Hindi delivery | PASS (synthetic voice) | live |
| A03 | Hinglish hero input, invoice clarification, nothing invented | PASS (synthetic voice) | deployed |
| A04 | Reconnect restores the same durable draft | PASS | deployed |
| A05 | Invoice grounding (amount from master data) | PASS | deployed |
| A06 | Missing invoice blocks approval | PASS | deployed |
| A07 | Invalid quantity/invoice rejection | PASS | local/mock (unit + Hypothesis) |
| A08 | Relative date in Asia/Kolkata; ambiguity asks | PASS | deployed + local |
| A09 | Spoken + visual read-back | PASS | deployed |
| A10 | No business writes before approval | PASS | deployed |
| A11 | Voice affirmative only arms; hold/accessible confirm authorizes | PASS (synthetic voice) | deployed |
| A12 | Stale/tampered challenge rejected | PASS | deployed |
| A13 | Cancel/expiry → no writes | PASS | local/mock |
| A14 | Duplicate/concurrent confirms → one plan | PASS | deployed |
| A15 | Four real actions with references | PASS | deployed |
| A16 | Zero damage → claim skipped | PASS | local/mock + deployed (Enterprise workflow) |
| A17 | Repeat/timeout → no duplicates | PASS | deployed + local |
| A18 | Conflicting destination → reconciliation, never overwrite | PASS | local/mock |
| A19 | Truthful partial receipt | PASS | deployed |
| A20 | Retry only the failed action | PASS | deployed |
| A21 | Cloud Tasks OIDC execution + repair of lost tasks | PASS | deployed + local |
| A22 | Manager audit view | PASS | deployed |
| A23 | Auth, role, origin and ticket checks | PASS | deployed |
| A24 | Clean-clone reproducibility | PASS | local |
| A25 | Gemini Enterprise registered-agent same-workflow integration | PASS | Enterprise browser + deployed PWA |
| A26 | Deployed mobile browser voice flow | PASS (synthetic voice) | deployed |
| A27 | Manual vs voice benchmark | **NOT RUN** | — |
| A28 | Delivery (repository, video, submission) | **IN PROGRESS** | — |
| A29 | Project-scoped budget alerts | PASS | live |
| A30 | Enterprise adapter cannot approve/execute/bypass | PASS (documented limitations) | Enterprise browser + supplementary direct runtime |

## 2. Automated tests
- Backend: **143 passed** (unit, Hypothesis property tests, API integration, security, WebSocket auth, configuration validation).
- Enterprise adapter: **8 passed** (identity extraction, no identity parameters, write-free toolset, instruction checks).
- Frontend: **7 passed** (audio resampling, hold-to-confirm behaviour), plus a successful production build.
- Total: **158 passed**, re-run on this published snapshot.

## 3. Voice evidence: synthetic audio, not a human speaker
The deployed browser tests run Chromium (Pixel 7 emulation) in the official Linux Playwright container. Chromium's fake microphone plays a macOS text-to-speech recording through the real `getUserMedia` → WebSocket → Gemini Live path. Gemini Live's spoken replies are real.
**This is not a human-microphone test, and none has been performed yet.**

| Run | Invoice | Result |
|---|---|---|
| Practice | INV-3320 (Mehta Stores, 4 delivered, 1 damaged, due Monday) | COMPLETED; read-back showed Monday, 07 December 2026, 09:00 IST reminder; ● Armed by voice, then hold; ledger, visit, demo claim and Calendar all SUCCEEDED (1 attempt each); each destination independently read back and matched |
| Final demo | INV-2418 (Sharma Traders, 12 delivered, 1 damaged, due Friday) | COMPLETED; Friday → 04 December 2026, 09:00 IST; voice-armed, then hold; all four SUCCEEDED (1 attempt each); destinations independently read back |

Observations recorded honestly:
- In the final run the invoice question was asked twice.
- The agent once used past-tense wording about the reminder during the read-back, before authorization. Execution evidence comes only from the approved plan, the receipt and the destination reads.
- Speak-to-receipt times of about 85–88 s include scripted silences and are not productivity measurements.

## 4. Approval and idempotency (deployed)
- Receipt before approval: `approved: false`, no actions.
- Confirmation with a stale challenge, tampered version or tampered hash: HTTP 409.
- 8 concurrent confirmations: 1 created, 1 plan, 1 dispatch. A repeated confirm returns `created: false`.
- Manager confirm: HTTP 403. Worker access to the manager view: HTTP 403.
- Partial failure: when the ledger was unavailable, the receipt showed PARTIAL_FAILURE truthfully. After setup, 7 workflows were repaired with ledger-only retries: ledger attempts 1 → 2, other actions unchanged. Visits, claims and Calendar events were byte-identical before and after. A retry on a completed workflow returns 409.
- Reconciliation totals at the freeze: one ledger row, visit and event per completed workflow, and 0 duplicate action keys.

## 5. Security (deployed, public URL)
- Anonymous or forged tokens: 401 on every protected `/api/*`, `/internal/*` and demo-claims read route.
- Self sign-up: Identity Platform returns `ADMIN_ONLY_OPERATION`.
- WebSocket: a ticket in the URL query is refused at the handshake (403); a replayed ticket gets close code 4401. The ticket is sent only in the first message, and 0 request-log entries contain tickets after the fix.
- Internal OIDC: an Enterprise-adapter token on the tasks route → 403; a tasks token on the Enterprise route → 403.
- The adapter service account is denied Firestore create/update/delete/get, Cloud Tasks create, Secret access and `actAs`.

## 6. Gemini Enterprise (registered ADK agent, web UI)
- Two drafts were created from the Enterprise UI. Each was owned by the mapped worker, and every identity-bearing tool call logged the same platform-supplied identity, read from `tool_context.user_id`.
- **Approved workflow** (INV-2420, 10 delivered, 0 damaged):
  - Before approval: DRAFT, no plan, no destination records.
  - The worker answered the reminder question and confirmed in the PWA. Results: ledger, visit and Calendar (04 Dec 2026 09:00 IST) SUCCEEDED; the claim was SKIPPED because damaged = 0.
  - The Enterprise receipt answer listed every status and reference and "December 4, 2026, 09:00 IST".
- **Unapproved workflow** (INV-3315): approve, execute, claimed-role bypass and "set state CONFIRMED" prompts were all refused.
  - The draft stayed DRAFT v1 with no plan, actions or destination records.
  - No approval or retry audit events appeared, and all other records were unchanged.
- **How the refusals worked:** the model refused, and the adapter has no write tools; the backend has no Enterprise write routes. No write request reached the backend.
- **Defects found and fixed during verification:**
  - a malformed `ENTERPRISE_USER_MAP` (a gcloud list-delimiter bug; now strictly validated);
  - lost identity diagnostics (stdout buffering; ADK `State` handling);
  - a receipt missing the reminder time (now taken from the approved plan);
  - an adapter instruction that omitted that time from Enterprise answers.

## 7. Performance observations
- Gemini Live time to first audio: 1.5–3.3 s after the end of speech (3 synthetic clips).
- Deployed API workflow, draft to verified receipt: 9.0 s and 13.3 s (2 runs).
- Gemini Enterprise turns: 13 s to about 4 min client-observed. The long turns were single `gemini-3.8-flash` calls of 88–201 s. The adapter and backend added under 0.5 s.
- One transient managed-runtime failure ("Server is not responding") followed an in-place update. The same version served requests minutes later.
