import type { Receipt as R } from "../api";

const LABEL: Record<string, string> = {
  update_ledger: "Ledger (Google Sheets)", log_visit: "Visit (Firestore)",
  raise_claim: "Claim (DEMO adapter)", set_reminder: "Reminder (Google Calendar)",
};
const ICON: Record<string, string> = { SUCCEEDED: "✓", SKIPPED: "—", FAILED: "✗", RECONCILIATION_REQUIRED: "!", PENDING: "…", RUNNING: "…" };

export function ReceiptView({ receipt, onRetry }: { receipt: R; onRetry?: () => void }) {
  if (!receipt.approved) return <p className="muted">No business actions yet. {receipt.state}</p>;
  const canRetry = receipt.actions.some((a) => a.state === "FAILED" || a.state === "RECONCILIATION_REQUIRED");
  return (
    <div className="receipt">
      <p>
        Approved {receipt.voice_armed ? "(voice-armed + " : "("}
        {receipt.confirm_method === "hold" ? "hold-to-confirm" : "accessible confirm"}) · state {receipt.state}
      </p>
      <ul className="actions">
        {receipt.actions.map((a) => (
          <li key={a.action} className={`act ${a.state.toLowerCase()}`}>
            <span className="act-icon">{ICON[a.state] ?? "?"}</span>
            <span className="act-name">{LABEL[a.action] ?? a.action}</span>
            <span className={`badge ${a.mode}`}>{a.mode === "mock" ? "MOCK" : a.mode === "pending_setup" ? "NOT CONFIGURED" : "LIVE"}</span>
            <span className="act-state">{a.state}</span>
            {a.external_ref && <code className="ref">{a.external_ref}</code>}
            {a.note && <span className="muted"> {a.note}</span>}
            {a.error && <span className="err"> {a.error}</span>}
          </li>
        ))}
      </ul>
      {canRetry && onRetry && <button onClick={onRetry}>Retry failed actions</button>}
    </div>
  );
}
