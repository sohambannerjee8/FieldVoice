import { getIdToken } from "./auth";

export type Issue = { field: string; code: string; message: string; blocking: boolean; options: string[] };
export type Workflow = {
  workflow_id: string; state: string; version: number; customer_display: string | null;
  amount_minor: number | null; reminder_at: string | null; action_types: string[]; issues: Issue[];
  canonical_hash: string | null; fields: Record<string, unknown>;
  challenge?: { challenge_id: string; version: number; canonical_hash: string; expires_at: string; readback_spoken: boolean };
};
export type ReceiptAction = {
  action: string; state: string; verified: boolean; external_ref: string | null; attempts: number;
  error: string | null; mode: string; note: string | null;
};
export type Receipt = {
  workflow_id: string; state: string; approved: boolean; actions: ReceiptAction[];
  confirm_method?: string; voice_armed?: boolean; approved_at?: string;
};

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const token = await getIdToken();
  const res = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : {};
  if (!res.ok) throw new ApiError(res.status, data?.detail?.message || data?.detail || res.statusText, data?.detail?.code);
  return data as T;
}

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) { super(message); }
}

export const api = {
  publicConfig: () => fetch("/api/public-config").then((r) => r.json()),
  createSession: (workflow_id?: string) => req<{ session_id: string; ws_ticket: string; hold_duration_ms: number; max_session_seconds: number }>("POST", "/api/sessions", { workflow_id }),
  createDraft: (patch: Record<string, unknown>) => req<Workflow>("POST", "/api/workflows", { patch, source: "ui" }),
  getWorkflow: (id: string) => req<Workflow>("GET", `/api/workflows/${id}`),
  updateDraft: (id: string, patch: Record<string, unknown>, expected_version?: number) =>
    req<Workflow>("PATCH", `/api/workflows/${id}/draft`, { patch, expected_version }),
  readback: (id: string) => req<{ workflow: Workflow; readback: { text: string; lines: string[]; actions: string[]; challenge_id: string; version: number; canonical_hash: string } }>("POST", `/api/workflows/${id}/readback`),
  confirm: (id: string, challenge_id: string, version: number, canonical_hash: string, method: "hold" | "accessible") =>
    req<{ created: boolean; receipt: Receipt }>("POST", `/api/workflows/${id}/confirm`, { challenge_id, version, canonical_hash, method }),
  cancel: (id: string) => req<Workflow>("POST", `/api/workflows/${id}/cancel`),
  retry: (id: string) => req<Receipt>("POST", `/api/workflows/${id}/retry`),
  receipt: (id: string) => req<Receipt>("GET", `/api/workflows/${id}/receipt`),
  managerList: () => req<{ workflows: (Workflow & { receipt: Receipt; owner_uid: string; updated_at: string })[] }>("GET", "/api/manager/workflows"),
  managerAudit: (id: string) => req<{ events: { kind: string; at: string; detail: Record<string, unknown> }[] }>("GET", `/api/manager/audit/${id}`),
};
