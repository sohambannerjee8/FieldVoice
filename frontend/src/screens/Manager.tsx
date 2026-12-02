import { useEffect, useState } from "react";
import { api, type Receipt, type Workflow } from "../api";
import { ReceiptView } from "../components/Receipt";

type Row = Workflow & { receipt: Receipt; owner_uid: string; updated_at: string };

export function Manager() {
  const [rows, setRows] = useState<Row[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [audit, setAudit] = useState<{ kind: string; at: string; detail: Record<string, unknown> }[]>([]);
  const [err, setErr] = useState("");

  useEffect(() => { api.managerList().then((d) => setRows(d.workflows)).catch(() => setErr("Could not load workflows.")); }, []);

  async function show(id: string) {
    setOpen(id);
    setAudit((await api.managerAudit(id)).events);
  }

  return (
    <div className="manager">
      <h1>Manager audit</h1>
      {err && <p className="err">{err}</p>}
      <table className="audit-table">
        <thead><tr><th>Workflow</th><th>Customer</th><th>Invoice</th><th>State</th><th>Updated</th><th></th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.workflow_id}>
              <td><code>{r.workflow_id.slice(0, 8)}</code></td>
              <td>{r.customer_display ?? "—"}</td>
              <td>{String(r.fields?.invoice_id ?? "—")}</td>
              <td><span className={`state ${r.state.toLowerCase()}`}>{r.state}</span></td>
              <td>{new Date(r.updated_at).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" })}</td>
              <td><button onClick={() => show(r.workflow_id)}>Details</button></td>
            </tr>
          ))}
          {!rows.length && <tr><td colSpan={6} className="muted">No workflows yet.</td></tr>}
        </tbody>
      </table>

      {open && (
        <div className="card">
          <h2>Workflow {open.slice(0, 8)}</h2>
          <ReceiptView receipt={rows.find((r) => r.workflow_id === open)!.receipt} />
          <h3>Audit trail</h3>
          <ol className="audit-trail">
            {audit.map((e, i) => (
              <li key={i}><code>{new Date(e.at).toLocaleTimeString("en-IN", { timeZone: "Asia/Kolkata" })}</code> <b>{e.kind}</b> {summarize(e.detail)}</li>
            ))}
          </ol>
        </div>
      )}
    </div>
  );
}

function summarize(d: Record<string, unknown>): string {
  const keys = ["reason", "state", "action", "version", "method", "voice_armed", "external_ref"];
  return keys.filter((k) => d[k] !== undefined).map((k) => `${k}=${d[k]}`).join(" ");
}
