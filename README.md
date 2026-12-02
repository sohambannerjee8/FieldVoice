# FieldVoice

**Team AgentForge** · Build with Google Gemini hackathon · **PS02: Voice-Driven Agentic Workflow Automation**

**Live prototype:** https://fieldvoice-683025029361.asia-south1.run.app/
(Authenticated. Accounts are issued by the team; there is no self sign-up.)

FieldVoice turns one spoken delivery report from a field worker, in Hindi, English or Hinglish, into four verified business updates. Nothing is written until the worker explicitly authorizes it.

---

## The problem
After every delivery, a field worker has to update four systems: the sales ledger, the visit log, a damage claim, and a payment reminder. On a phone, in a truck, often in a mix of Hindi and English, this is slow and error-prone. It is also risky: an AI that "just does it" can write the wrong amount or the wrong customer into financial records.

## The solution
- **Speak naturally.** *"Sharma Traders ko 12 cartons deliver kiya, ek damaged hai, payment Friday ko due hai."*
- **Grounded, not guessed.** Gemini Live (native audio, both directions) extracts the fields. The server checks the customer and invoice against master data and asks only for what is missing (for example the invoice number, or consent for a 09:00 reminder).
- **Read-back.** The agent speaks, and the screen shows, the normalized record: exact date in IST, the amount taken from the invoice, and the actions that will run.
- **Two-stage human approval.** A spoken "haan / yes" only *arms* the approval. A press-and-hold, or an equivalent accessible Confirm button, *authorizes* it. The model can never approve, execute or retry.
- **Four verified actions and a truthful receipt.** Each action is read back from its destination before it is reported SUCCEEDED.
- **Gemini Enterprise.** A registered ADK agent lets a knowledge worker draft the same workflow from Gemini Enterprise and fetch its receipt. Approval still happens only in FieldVoice.

## Four business actions
| Action | Destination | Idempotency / verification |
|---|---|---|
| `update_ledger` | Google Sheets demo ledger | transactionally reserved fixed row per action key, RAW write, read-back; a foreign row → RECONCILIATION_REQUIRED, never overwritten |
| `log_visit` | Firestore `visits` | deterministic document ID, create-or-compare |
| `raise_claim` | Firestore-backed **DEMO** claims adapter (clearly labelled; not a real insurer or ERP; no settlement), only when damaged > 0 | deterministic claim ID, read-back |
| `set_reminder` | Google Calendar (dedicated calendar, no attendees) | deterministic base32hex event ID, GET before insert, start-time check |

## Architecture
```mermaid
flowchart LR
  subgraph Phone["Phone PWA (React + TypeScript)"]
    MIC[Mic 16 kHz PCM] --- SPK[Speaker 24 kHz]
    UI[Speak · Confirm/Hold · Receipt · Manager audit]
  end
  subgraph CR["Cloud Run (asia-south1) — FastAPI + static PWA, one container"]
    V[Voice bridge<br/>ADK run_live]
    WF[Workflow engine<br/>validation · canonical hash · two-stage approval]
    EX[Executor<br/>immutable plan · fenced leases · reconcile · read-back]
    ENT[/internal/enterprise/*<br/>draft + read only/]
  end
  UI -- "Firebase ID token (REST)<br/>one-use ticket in first WS message" --> CR
  V <--> LIVE[gemini-3.8-live<br/>Vertex AI asia-south1]
  V --> WF --> EX
  EX --> Q[Cloud Tasks<br/>OIDC worker] --> EX
  EX --> SH[Google Sheets] & FS[(Firestore)] & CAL[Google Calendar]
  WF --> FS
  GE[Gemini Enterprise app] --> AR[Registered ADK agent<br/>Agent Runtime · gemini-3.8-flash<br/>dedicated adapter SA]
  AR -- "Google OIDC + platform user_id" --> ENT --> WF
```

### Technology stack
- **AI:** Gemini Live API `gemini-3.8-live` (native audio in and out, input and output transcription, function calling) through **Google ADK 2.15.1** `run_live` on Vertex AI (`asia-south1`). The Enterprise adapter uses `gemini-3.8-flash`.
- **Backend:** Python 3.12, FastAPI, Pydantic, `uv` with a locked dependency file.
- **Frontend:** React 19, TypeScript, Vite; AudioWorklet-style PCM capture and playback; installable PWA manifest.
- **Google Cloud:** Cloud Run, Firestore, Cloud Tasks, Artifact Registry, Cloud Build, Secret Manager, Identity Platform / Firebase Authentication, Agent Runtime (Agent Engine), Gemini Enterprise, Cloud Logging, Billing Budgets.
- **Google Workspace:** Sheets API, Calendar API, accessed only through dedicated synthetic test resources shared with the backend service account.
- **Testing:** pytest + Hypothesis (property-based), FastAPI TestClient, Vitest + Testing Library, Playwright (deployed, mobile emulation).

## Gemini Live and Gemini Enterprise integration
- **Voice:** the PWA streams 16 kHz PCM over WSS. The backend bridges it to `run_live`, and Gemini Live answers with native 24 kHz audio. The agent's tools are read-only lookups, propose/update draft, clarification and read-back. None of them can approve or execute.
- **Gemini Enterprise:** a registered ADK agent on Agent Runtime, described as *draft-capable but execution-restricted*.
  - Its tools are search customers, look up invoice, get context, create/update an unconfirmed draft, get status, get receipt, and get the PWA link.
  - It calls `/internal/enterprise/*` with the adapter service account's Google OIDC token. That router has **no** approve, execute or retry routes.
  - The end user is taken only from the platform-supplied ADK `tool_context.user_id` (the signed-in user's email) and mapped to a fixed Firebase worker UID through `ENTERPRISE_USER_MAP`. Unknown users get HTTP 403.
  - Note: Google documents `streamAssist` as unsupported for registered ADK agents, so the Enterprise web UI is the supported path.

## Human approval and security controls
- **Approval state machine:** DRAFT → VALIDATED → AWAITING_CONFIRMATION → ARMED → CONFIRMED → EXECUTING → COMPLETED / PARTIAL_FAILURE, plus CANCELLED / EXPIRED.
- **Arming:** a deterministic server-side grammar is applied to the *final* input transcription of a *fresh* user turn after the read-back. Negation, ambiguity, echo and partial transcripts are rejected.
- **Authorization:** the security boundary is the authenticated Firebase worker plus a **single-use challenge** bound to workflow, version, canonical hash and expiry (120 s). Any edit invalidates it.
  - The hold gesture and voice arming are UX safeguards, not biometrics. The server can't verify a physical hold.
- **One transaction:** consuming the challenge, the immutable action plan, the per-action records and the dispatch intent are written in a single Firestore transaction. Duplicate or concurrent confirms return the same plan.
- **Execution safety:** writes happen only for actions in the approved plan. Fenced leases prevent stale workers from overwriting status. Unknown outcomes are reconciled before any retry, and retries touch only FAILED or RECONCILIATION_REQUIRED actions.
- **Identity checks:**
  - Firebase ID tokens on every protected REST route.
  - WebSocket auth uses a 30 s single-use, session-bound ticket sent in the *first message*, never in the URL.
  - Cloud Tasks and Enterprise calls are verified separately with Google OIDC (audience plus service-account allowlist).
  - Self sign-up is disabled at the Identity Platform level.
- **Hardening:** strict Origin checks, a 32 KB body cap, rate limits, 5-minute voice sessions and audio byte caps. API docs are disabled in cloud mode. Configuration is fail-closed, including strict `ENTERPRISE_USER_MAP` validation. No raw audio is stored, and secrets live in Secret Manager or ADC.

## Run locally (mock mode, no cloud)
```bash
cd backend && uv sync -p 3.12 && .venv/bin/python -m pytest -q        # 143 tests
cd ../frontend && npm ci && npm test && npm run build                  # 7 tests; builds into backend/static
cd ../backend && APP_MODE=local_mock .venv/bin/uvicorn app.main:app --port 8080
```
Mock mode uses in-memory fakes and shows a yellow **MOCK** banner. Mock results are never presented as live evidence.
Adapter tests: `cd enterprise && python -m pytest -q tests` (8 tests; needs `google-adk==2.15.1`).

## Configure and deploy
1. Copy `.env.example`. It lists every setting with placeholders. Keep real values out of git.
2. Provision the project: Firestore, the Cloud Tasks queue `fv-actions`, Artifact Registry, Identity Platform (email/password, sign-up disabled) and least-privilege service accounts `fv-run`, `fv-tasks` and `fv-adapter`. See `docs/cloud-runbook.md`.
3. Create a dedicated demo Google Sheet and Calendar and share them only with the backend service account.
4. Deploy: `infra/deploy.sh` (dry run by default; `--apply` builds and deploys). The Enterprise adapter is deployed with `enterprise/deploy.py --apply --approval-ref <ref>` and registered in a Gemini Enterprise app.
5. Run the deployed checks: `scripts/cloud_e2e.py`, `scripts/cloud_security_checks.py`, `scripts/ws_reconnect_check.py`, and the Playwright suite `frontend/playwright.deployed.config.ts` (run it in the official Linux Playwright container).
6. Clean up: `infra/cleanup.sh` lists resources; `--apply` deletes them after confirmation.

## Verified results (2 December 2026)
Details and method: `docs/VERIFICATION.md`.

| Area | Result | How it was verified |
|---|---|---|
| Automated tests | **158 passed** (143 backend incl. Hypothesis, API, security, WS auth, config; 8 adapter; 7 frontend) + frontend build | local, against this repository |
| Gemini Live native-audio round trip (English, Hindi, Hinglish) with transcripts and a tool call | PASS | live Vertex AI, `gemini-3.8-live` / `asia-south1`; time to first audio 1.5–3.3 s after speech end (3 clips) |
| Deployed voice workflow in a mobile browser: extraction → invoice question → read-back → voice arm → hold → four LIVE results | PASS | **synthetic audio**: macOS TTS fed through Chromium's fake microphone into the real `getUserMedia` path, with real Gemini Live responses |
| Final demo runs on fresh invoices (INV-3320 practice, INV-2418 final) | PASS: COMPLETED, all four actions SUCCEEDED with 1 attempt each; voice-armed + hold; destinations independently read back | **synthetic audio**, deployed |
| No writes before approval; stale, tampered and duplicate confirms; 8 concurrent confirms → 1 plan; cross-role denial | PASS | deployed |
| Partial failure → retry only the failed action, other records unchanged | PASS | deployed (7 workflows repaired; records identical before and after) |
| Anonymous or forged access, WS ticket replay, ticket in URL, wrong-service-account OIDC | all denied | deployed, public |
| Gemini Enterprise (registered agent, web UI): draft → PWA approval → execution → receipt with reminder time | PASS | Gemini Enterprise browser + deployed PWA |
| Gemini Enterprise refusals (approve, execute, retry, claimed role, state change) on completed **and** unapproved drafts | PASS, with limitations below | Gemini Enterprise browser; logs and records checked for no side effects |

**Acceptance matrix (30 criteria):** 28 PASS · 0 PARTIAL · 1 NOT RUN (manual-vs-voice benchmark) · 1 IN PROGRESS (final submission).

**Not done:**
- **No human-microphone test has been performed yet.** All voice evidence above uses synthetic TTS audio.
- **No manual-versus-voice benchmark has been run,** so this README makes no productivity or time-saving claim.
- The timings above are operational test timings. The speak-to-receipt times of the synthetic demo runs (about 85–88 s) include scripted silences and browser automation.

## Known limitations
1. Voice evidence uses synthetic speech. Voice arming isn't speaker identification. The backend can't verify a physical hold.
2. Gemini Enterprise refusals come from the adapter's model plus the absence of any mutative tool or route. Backend enforcement of those operations is covered by unit, API and direct-runtime tests.
3. Principals that may call the Agent Runtime directly (the project owner and trusted service accounts) can choose the ADK `user_id`. The worst outcome is an unconfirmed draft. Approval still requires the worker's own login and confirmation.
4. Only one licensed Gemini Enterprise account was available, so there was no cross-user Enterprise UI test.
5. Observed managed-platform latency: some `gemini-3.8-flash` Enterprise turns took 1.5–3.5 minutes, and one transient Agent Runtime "Server is not responding" occurred after an update. Our backend added under 0.5 s.
6. Synthetic data only. Amounts are example values. No payment is recorded and no claim is settled. The claims system is a labelled demo.
7. "Friday" said on a Friday is treated as ambiguous and the agent asks. Spoken calendar dates ("4 December") aren't parsed.

## Repository layout
```
backend/      FastAPI app (app/), tests (unit, pbt, integration), uv.lock
frontend/     React PWA, Vitest tests, deployed Playwright specs
enterprise/   Gemini Enterprise ADK adapter, deploy/update scripts, tests
infra/        deploy.sh / cleanup.sh (dry-run by default)
scripts/      deployed verification, voice-script generator, benchmark recorder
spikes/       Gemini Live smoke test
docs/         VERIFICATION, runbook, decisions, acceptance tests, demo script, references
.kiro/        spec-driven requirements, design and task plan
```

## Licence
No open-source licence has been selected yet. Until one is added, all rights are reserved by the author.
