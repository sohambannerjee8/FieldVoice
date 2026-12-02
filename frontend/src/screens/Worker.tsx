import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type Receipt, type Workflow } from "../api";
import { HoldToConfirm } from "../components/HoldToConfirm";
import { ReceiptView } from "../components/Receipt";
import { VoiceClient, type VoiceEvent } from "../voiceClient";

type Line = { role: "user" | "agent" | "system"; text: string };
type Approval = { challenge_id: string; version: number; canonical_hash: string; readback: string; actions: string[] };

export function Worker({ mock, initialWorkflowId }: { mock: boolean; initialWorkflowId?: string }) {
  const [wf, setWf] = useState<Workflow | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [approval, setApproval] = useState<Approval | null>(null);
  const [armed, setArmed] = useState(false);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [connected, setConnected] = useState(false);
  const [muted, setMuted] = useState(false);
  const [err, setErr] = useState("");
  const [holdMs, setHoldMs] = useState(1500);
  const [textInput, setTextInput] = useState("");
  const vc = useRef<VoiceClient | null>(null);

  const say = (role: Line["role"], text: string) => setLines((l) => [...l.slice(-40), { role, text }]);

  const refresh = useCallback(async (id: string) => {
    const w = await api.getWorkflow(id); setWf(w); return w;
  }, []);

  useEffect(() => {
    if (initialWorkflowId) refresh(initialWorkflowId).catch(() => setErr("Could not open that workflow."));
  }, [initialWorkflowId, refresh]);

  const onEvent = useCallback((e: VoiceEvent) => {
    if (e.type === "transcript") {
      setLines((l) => {
        const last = l[l.length - 1] as (Line & { open?: boolean }) | undefined;
        const open = last && last.role === e.role && last.open;
        if (e.final) {  // final text replaces the streamed partials of this turn
          const base = open ? l.slice(0, -1) : l;
          return [...base.slice(-40), { role: e.role, text: e.text }];
        }
        if (open) return [...l.slice(0, -1), { role: e.role, text: last!.text + e.text, open: true } as Line];
        return [...l.slice(-40), { role: e.role, text: e.text, open: true } as Line];
      });
    } else if (e.type === "draft") { refresh(e.workflow_id).catch(() => {}); }
    else if (e.type === "approval_required") {
      setApproval({ challenge_id: e.challenge_id, version: e.version, canonical_hash: e.canonical_hash, readback: e.readback, actions: e.actions });
      setArmed(false); refresh(e.workflow_id).catch(() => {});
      say("system", "Read-back ready. Say yes to arm, then hold Confirm — or just hold Confirm.");
    } else if (e.type === "arm_state") { setArmed(e.armed); say("system", e.message); }
    else if (e.type === "interrupted") { vc.current?.audio.flushPlayback(); }
    else if (e.type === "error") { setConnected(false); if (e.code !== "closed") setErr(e.message); }
  }, [refresh]);

  async function startVoice() {
    setErr("");
    try {
      const cfg = await api.publicConfig();
      setHoldMs(cfg.hold_duration_ms ?? 1500);
      const client = new VoiceClient(onEvent);
      vc.current = client;
      await client.connect(wf?.workflow_id);
      setConnected(true);
      say("system", "Listening. Describe the delivery.");
    } catch (x) {
      setErr(x instanceof ApiError ? x.message : "Microphone or network error. You can type instead.");
    }
  }
  function stopVoice() { vc.current?.disconnect(); vc.current = null; setConnected(false); }
  function toggleMute() { const m = !muted; setMuted(m); vc.current?.setMuted(m); }

  async function sendText() {
    const t = textInput.trim(); if (!t) return;
    setTextInput("");
    if (connected) { vc.current?.sendText(t); vc.current?.endTurn(); say("user", t); return; }
    // text-only fallback without a live session: create/patch a draft from a simple form is below
  }

  async function doConfirm(method: "hold" | "accessible") {
    if (!wf || !approval) return;
    try {
      const r = await api.confirm(wf.workflow_id, approval.challenge_id, approval.version, approval.canonical_hash, method);
      setReceipt(r.receipt); setApproval(null); stopVoice();
      // Execution is dispatched (Cloud Tasks); poll until every action has a verified outcome.
      for (let i = 0; i < 30; i++) {
        const rc = await api.receipt(wf.workflow_id);
        setReceipt(rc);
        if (!rc.actions.some((a) => a.state === "PENDING" || a.state === "RUNNING")) break;
        await new Promise((res) => setTimeout(res, 1500));
      }
      refresh(wf.workflow_id).catch(() => {});
    } catch (x) {
      setErr(x instanceof ApiError ? `${x.message}` : "Confirmation failed.");
      if (wf) refresh(wf.workflow_id).catch(() => {});
    }
  }

  async function manualReadback() {
    if (!wf) return;
    try {
      const r = await api.readback(wf.workflow_id);
      setApproval({ challenge_id: r.readback.challenge_id, version: r.readback.version, canonical_hash: r.readback.canonical_hash, readback: r.readback.text, actions: r.readback.actions });
      setWf(r.workflow);
    } catch (x) { setErr(x instanceof ApiError ? x.message : "Could not present read-back."); }
  }

  return (
    <div className="worker">
      {mock && <div className="mock-banner">MOCK MODE — no real Sheets/Calendar writes</div>}
      <section className="card">
        <div className="row">
          {!connected
            ? <button className="primary" onClick={startVoice}>🎤 Speak</button>
            : <>
                <button onClick={stopVoice}>Stop</button>
                <button onClick={toggleMute}>{muted ? "Unmute" : "Mute"}</button>
                <span className={`dot ${connected ? "on" : ""}`} /> live
              </>}
        </div>
        <div className="transcript" aria-live="polite">
          {lines.map((l, i) => <div key={i} className={`line ${l.role}`}><b>{l.role}:</b> {l.text}</div>)}
          {!lines.length && <p className="muted">Tap Speak and describe the delivery (Hindi, English or Hinglish), e.g. “Sharma Traders ko 12 cartons deliver kiya, ek damaged hai, payment Friday ko due hai.”</p>}
        </div>
        <div className="row">
          <input placeholder="Type instead (fallback)…" value={textInput}
                 onChange={(e) => setTextInput(e.target.value)} onKeyDown={(e) => e.key === "Enter" && sendText()} />
          <button onClick={sendText}>Send</button>
        </div>
        {err && <p className="err" role="alert">{err}</p>}
      </section>

      {wf && (
        <section className="card">
          <h2>Draft · v{wf.version} · {wf.state}</h2>
          <DraftView wf={wf} onEdit={async (patch) => { try { setWf(await api.updateDraft(wf.workflow_id, patch, wf.version)); setApproval(null); setArmed(false); } catch (x) { setErr(x instanceof ApiError ? x.message : "Edit failed."); } }} />
          {wf.issues.filter((i) => i.blocking).map((i) => <p key={i.field} className="clarify">❓ {i.message}</p>)}
          {!approval && ["VALIDATED", "AWAITING_CONFIRMATION", "ARMED", "EXPIRED"].includes(wf.state) &&
            <button onClick={manualReadback}>Review &amp; read back</button>}
          {wf.state !== "CONFIRMED" && wf.state !== "EXECUTING" && wf.state !== "COMPLETED" &&
            <button className="ghost" onClick={() => api.cancel(wf.workflow_id).then(setWf).catch(() => {})}>Cancel</button>}
        </section>
      )}

      {approval && (
        <section className="card approval">
          <h2>Confirm these actions</h2>
          <p className="readback">{approval.readback}</p>
          <p className={`arm ${armed ? "armed" : ""}`}>{armed ? "● Armed by voice" : "○ Not armed — hold Confirm, or say yes after the read-back"}</p>
          <HoldToConfirm holdMs={holdMs} disabled={false} onConfirm={doConfirm} />
          <p className="muted small">A spoken “yes” only arms. Holding Confirm (or the accessible Confirm button) authorizes the writes. The server verifies a single-use code; the hold itself is not identity.</p>
        </section>
      )}

      {receipt && (
        <section className="card">
          <h2>Receipt</h2>
          <ReceiptView receipt={receipt} onRetry={() => wf && api.retry(wf.workflow_id).then(setReceipt).catch(() => {})} />
        </section>
      )}
    </div>
  );
}

function DraftView({ wf, onEdit }: { wf: Workflow; onEdit: (p: Record<string, unknown>) => void }) {
  const f = wf.fields as Record<string, unknown>;
  const amount = wf.amount_minor != null ? `INR ${(wf.amount_minor / 100).toLocaleString("en-IN")}` : "—";
  return (
    <table className="draft">
      <tbody>
        <tr><td>Customer</td><td>{wf.customer_display ?? String(f.customer_id ?? "—")}</td></tr>
        <tr><td>Invoice</td><td>{String(f.invoice_id ?? "—")} <span className="muted">(outstanding {amount}; no payment recorded)</span></td></tr>
        <tr><td>Delivered</td><td>{String(f.delivered_qty ?? "—")}</td></tr>
        <tr><td>Damaged</td><td>{String(f.damaged_qty ?? "—")}</td></tr>
        <tr><td>Payment due</td><td>{String(f.payment_due_date ?? f.payment_due_text ?? "—")}</td></tr>
        <tr><td>Reminder</td><td>{wf.reminder_at ? new Date(wf.reminder_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" }) : "—"}</td></tr>
        <tr><td>Actions</td><td>{wf.action_types.join(", ") || "—"}</td></tr>
      </tbody>
      <tfoot>
        <tr><td colSpan={2}><EditRow onEdit={onEdit} /></td></tr>
      </tfoot>
    </table>
  );
}

function EditRow({ onEdit }: { onEdit: (p: Record<string, unknown>) => void }) {
  const [field, setField] = useState("delivered_qty");
  const [val, setVal] = useState("");
  return (
    <div className="row">
      <select value={field} onChange={(e) => setField(e.target.value)}>
        <option value="delivered_qty">delivered_qty</option>
        <option value="damaged_qty">damaged_qty</option>
        <option value="invoice_id">invoice_id</option>
        <option value="customer_id">customer_id</option>
        <option value="payment_due_text">payment_due_text</option>
        <option value="reminder_time">reminder_time</option>
      </select>
      <input value={val} onChange={(e) => setVal(e.target.value)} placeholder="new value" />
      <button onClick={() => { const num = field.endsWith("_qty"); onEdit({ [field]: num ? Number(val) : val }); setVal(""); }}>Edit</button>
    </div>
  );
}
