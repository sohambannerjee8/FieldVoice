# Demo storyboard and narration (target 105–115 s)

Record the real deployed app on a phone with your own voice. Don't splice in the automated synthetic-TTS
test runs, and don't show any number that isn't in `evidence/`. Blocked items are labelled on screen.

| Time | Screen | Narration (spoken by owner) |
|---|---|---|
| 0–12 s | Title card: FieldVoice · AgentForge · PS02. Then four app icons (Sheets, CRM, claims, calendar) | "A delivery worker updates four systems after every drop: ledger, visit log, damage claim and payment reminder. FieldVoice does that from one spoken sentence, in Hindi, English or Hinglish." |
| 12–30 s | Phone: sign in as worker, tap Speak, say the hero sentence; live transcript appears | (say) "Sharma Traders ko 12 cartons deliver kiya, ek damaged hai, payment Friday ko due hai." |
| 30–42 s | Agent asks for the invoice; answer; agent asks about the reminder; answer | "It grounds the customer in master data and asks only for what's missing: the invoice, and whether to set a reminder." |
| 42–58 s | Agent speaks the read-back; confirm panel shows exact date, quantities, INR 13,500 *from the invoice*, four actions | "Gemini Live reads back the normalized record: exact date in IST, amount from the invoice, and the four actions. Nothing has been written yet." |
| 58–68 s | Say "Haan, confirm karo" → "● Armed by voice"; then press and hold Confirm | "My spoken yes only arms it. The hold authorizes it, and the server checks a single-use code tied to this exact version of the record. The model can never approve." |
| 68–85 s | Receipt with four ✓ LIVE rows and references; quick cuts to the Sheet row, Calendar event and Firestore visit/claim docs | "Four verified actions with real references: Google Sheets, Firestore visit, the demo claims service (labelled demo) and Google Calendar. A repeat confirm duplicates nothing." |
| 85–100 s | Gemini Enterprise: FieldVoice agent creates a draft and returns the PWA link; open it on the phone; after approval, ask Enterprise for the receipt | Only if A25 is PASS: "The same workflow from Gemini Enterprise: it can draft and check status, but approval stays with the worker in the app." If A25 is still blocked, show the Agent Runtime adapter and say "Registration in Gemini Enterprise is pending a licence." |
| 100–113 s | Manager audit trail; numbers card | "Every step is audited. Measured: [insert median manual vs voice from scripts/measure.py report, with n] and a 1.5 to 3.3 second voice response time. Synthetic demo data; not a production study." |

## Measured numbers you may use
- Gemini Live time to first audio after the end of speech: 1.5–3.3 s, from 3 synthetic clips (`evidence/a01-live-smoke-*.json`).
- Deployed API workflow, draft creation to verified receipt: 9.0 s, 1 run (`evidence/cloud-e2e-hero-*.json`).
- Manual vs voice: **not measured yet**. Run `scripts/measure.py` before recording, or drop the claim.

## Recording instructions
1. Use a quiet room and phone screen recording (iOS Control Centre, or Android's screen recorder with mic audio on). Do a test run first using INV-2305.
2. Before the take, check `/readyz` shows `"mock":false`, the Sheet is configured, and there is no MOCK banner.
3. Use invoice **INV-2418** only for the final take (`docs/owner-testing.md`).
4. Capture the Sheet, Calendar and Firestore views on desktop right after the take. Mask emails, UIDs and IDs if you prefer.
5. Edit only to trim dead air, and say on screen that pauses were trimmed. Keep the cut between 105 and 115 s.
6. Keep a backup MP4 and the script PDF. Don't show passwords, the Secret Manager page or tokens.
