// Cliente HTTP mínimo. Toda escrita leva Idempotency-Key e X-Client-Id.
export type Account = {
  id: number; owner_name: string; pix_key: string; balance_cents: number;
  blocked_cents: number; available_cents: number; status: string;
};
export type Transfer = {
  id: number; end_to_end_id: string; kind: string; from_account_id: number; to_account_id: number;
  amount_cents: number; description: string | null; reverses_transfer_id: number | null;
  refunded_cents: number; created_at: string; from_name?: string; to_name?: string;
};
export type Refund = {
  id: number; transfer_id: number; reason: string; status: string; requested_cents: number;
  blocked_cents: number; refunded_cents: number; analyst: string | null;
};
export type Alert = {
  id: number; rule: string; severity: string; account_id: number | null; message: string;
  action: string; action_status: string; decided_by: string | null; created_at: string;
};
export type AuditEvent = { seq: number; event_type: string; hash: string; prev_hash: string; created_at: string };
export type Stats = {
  total_balance_cents: number; seeded_cents: number; transfers: number; replays: number;
  key_conflicts: number; money_conserved: boolean; ledger_balanced: boolean; oracle_alerts: number;
};
export type ApiResult<T> = { status: number; replayed: boolean; body: T };

const CLIENT_ID = "web-dashboard";
const BASE = "/api";

export const newKey = () => `web-${crypto.randomUUID()}`;
export const brl = (cents: number) =>
  (cents / 100).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });

export async function get<T>(path: string): Promise<T> {
  const r = await fetch(BASE + path);
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
}

export async function post<T>(path: string, body: unknown, idempotencyKey?: string): Promise<ApiResult<T>> {
  const headers: Record<string, string> = { "Content-Type": "application/json", "X-Client-Id": CLIENT_ID };
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;
  const r = await fetch(BASE + path, { method: "POST", headers, body: JSON.stringify(body) });
  return { status: r.status, replayed: r.headers.get("Idempotent-Replayed") === "true", body: await r.json() };
}
