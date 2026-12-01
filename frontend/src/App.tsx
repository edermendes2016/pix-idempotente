import { useCallback, useEffect, useState } from "react";
import {
  Account, Alert, AuditEvent, Refund, Stats, Transfer, brl, get, newKey, post,
} from "./api";

type Log = { at: string; text: string; tone: "ok" | "warn" | "err" };

function usePolling<T>(path: string, ms = 2000): [T | null, () => void] {
  const [data, setData] = useState<T | null>(null);
  const load = useCallback(() => { get<T>(path).then(setData).catch(() => undefined); }, [path]);
  useEffect(() => { load(); const id = setInterval(load, ms); return () => clearInterval(id); }, [load, ms]);
  return [data, load];
}

export default function App() {
  const [accounts, reloadAccounts] = usePolling<Account[]>("/v1/accounts?limit=12");
  const [transfers, reloadTransfers] = usePolling<Transfer[]>("/v1/pix/transfers?limit=12");
  const [refunds, reloadRefunds] = usePolling<Refund[]>("/v1/refund-requests");
  const [alerts, reloadAlerts] = usePolling<Alert[]>("/v1/oracle/alerts?limit=15");
  const [auditLog] = usePolling<AuditEvent[]>("/v1/audit?limit=10");
  const [stats] = usePolling<Stats>("/v1/stats");
  const [chain] = usePolling<{ valid: boolean; checked: number }>("/v1/audit/verify", 5000);
  const [logs, setLogs] = useState<Log[]>([]);

  const log = (text: string, tone: Log["tone"] = "ok") =>
    setLogs((l) => [{ at: new Date().toLocaleTimeString("pt-BR"), text, tone }, ...l].slice(0, 12));
  const reloadAll = () => { reloadAccounts(); reloadTransfers(); reloadRefunds(); reloadAlerts(); };

  return (
    <div className="page">
      <header>
        <div>
          <h1>Pix <span>Idempotente</span></h1>
          <p className="sub">Retentativas não duplicam dinheiro. Erros podem ser devolvidos. Tudo fica registrado.</p>
        </div>
        <div className="badges">
          <Badge ok={stats?.money_conserved} label="Dinheiro conservado" />
          <Badge ok={stats?.ledger_balanced} label="Ledger D = C" />
          <Badge ok={chain?.valid} label={`Cadeia de hash (${chain?.checked ?? 0})`} />
        </div>
      </header>

      <section className="kpis">
        <Kpi label="Transferências" value={stats?.transfers ?? "–"} />
        <Kpi label="Retentativas absorvidas" value={stats?.replays ?? "–"} />
        <Kpi label="Chaves reutilizadas" value={stats?.key_conflicts ?? "–"} />
        <Kpi label="Alertas do Oráculo" value={stats?.oracle_alerts ?? "–"} />
      </section>

      <main className="grid">
        <SendPix accounts={accounts ?? []} onDone={reloadAll} log={log} />
        <Panel title="Console">
          <ul className="console">
            {logs.length === 0 && <li className="muted">Envie um Pix e depois clique em “Reenviar mesma chave”.</li>}
            {logs.map((l, i) => <li key={i} className={l.tone}><time>{l.at}</time> {l.text}</li>)}
          </ul>
        </Panel>

        <Panel title="Contas">
          <table>
            <thead><tr><th>#</th><th>Titular</th><th>Saldo</th><th>Bloqueado</th><th /></tr></thead>
            <tbody>
              {accounts?.map((a) => (
                <tr key={a.id}>
                  <td>{a.id}</td><td>{a.owner_name}<small>{a.pix_key}</small></td>
                  <td className="num">{brl(a.balance_cents)}</td>
                  <td className="num">{a.blocked_cents ? brl(a.blocked_cents) : "–"}</td>
                  <td>{a.status === "BLOCKED" && <span className="tag err">bloqueada</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>

        <Panel title="Transferências recentes">
          <table>
            <thead><tr><th>E2E</th><th>De → Para</th><th>Valor</th><th /></tr></thead>
            <tbody>
              {transfers?.map((t) => (
                <tr key={t.id}>
                  <td className="mono">{t.end_to_end_id.slice(-11)}</td>
                  <td>{t.from_name} → {t.to_name}{t.kind === "REFUND" && <span className="tag">estorno</span>}</td>
                  <td className="num">{brl(t.amount_cents)}</td>
                  <td>
                    {t.kind === "PIX" && t.refunded_cents < t.amount_cents && (
                      <button className="ghost" onClick={async () => {
                        const r = await post<Refund>(`/v1/pix/transfers/${t.id}/refund-requests`,
                          { reason: "WRONG_RECIPIENT", details: "Enviado por engano" }, newKey());
                        log(r.status === 201 ? `MED aberto #${(r.body as Refund).id}: ${brl((r.body as Refund).blocked_cents)} bloqueados`
                          : `MED: ${JSON.stringify(r.body)}`, r.status === 201 ? "warn" : "err");
                        reloadAll();
                      }}>Contestar</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>

        <Panel title="Devoluções (MED)">
          <table>
            <thead><tr><th>#</th><th>Pix</th><th>Bloqueado</th><th>Status</th><th /></tr></thead>
            <tbody>
              {refunds?.slice(0, 10).map((r) => (
                <tr key={r.id}>
                  <td>{r.id}</td><td>#{r.transfer_id}</td><td className="num">{brl(r.blocked_cents)}</td>
                  <td><span className={`tag ${r.status === "APPROVED" ? "ok" : r.status === "OPEN" ? "warn" : ""}`}>{r.status}</span></td>
                  <td>
                    {r.status === "OPEN" && (["approve", "reject"] as const).map((d) => (
                      <button key={d} className={d === "approve" ? "" : "ghost"} onClick={async () => {
                        const res = await post<Refund>(`/v1/refund-requests/${r.id}/${d}`, { analyst: "analista.web" }, newKey());
                        log(`Devolução #${r.id} ${d === "approve" ? "aprovada" : "rejeitada"} (${res.status})`);
                        reloadAll();
                      }}>{d === "approve" ? "Devolver" : "Rejeitar"}</button>
                    ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>

        <Panel title="Oráculo" className="oracle">
          <ul className="alerts">
            {alerts?.length === 0 && <li className="muted">Nenhuma anomalia. Por enquanto.</li>}
            {alerts?.map((a) => (
              <li key={a.id} className={a.severity.toLowerCase()}>
                <div><b>{a.rule}</b> <span className="tag">{a.action_status}</span></div>
                <p>{a.message}</p>
                {a.action_status === "PENDING_APPROVAL" && (
                  <div className="row">
                    {[true, false].map((approve) => (
                      <button key={String(approve)} className={approve ? "danger" : "ghost"} onClick={async () => {
                        await post(`/v1/oracle/alerts/${a.id}/decision`, { approver: "humano.web", approve });
                        log(`Oráculo: ação ${a.action} ${approve ? "aprovada" : "descartada"}`, approve ? "warn" : "ok");
                        reloadAll();
                      }}>{approve ? "Aprovar bloqueio" : "Descartar"}</button>
                    ))}
                  </div>
                )}
              </li>
            ))}
          </ul>
        </Panel>

        <Panel title="Trilha de auditoria (SHA3-256 encadeado)">
          <ul className="audit">
            {auditLog?.map((e) => (
              <li key={e.seq}>
                <span className="seq">#{e.seq}</span> <b>{e.event_type}</b>
                <code>{e.prev_hash.slice(0, 8)}… → {e.hash.slice(0, 8)}…</code>
              </li>
            ))}
          </ul>
        </Panel>
      </main>
      <footer>FastAPI · Postgres · Redis · React · Terraform/AWS. Projeto de estudo, não é um banco de verdade.</footer>
    </div>
  );
}

function SendPix({ accounts, onDone, log }: { accounts: Account[]; onDone: () => void; log: (t: string, tone?: Log["tone"]) => void }) {
  const [from, setFrom] = useState(1);
  const [to, setTo] = useState("bob@pix.dev");
  const [amount, setAmount] = useState("25,00");
  const [key, setKey] = useState(newKey());
  const cents = Math.round(parseFloat(amount.replace(".", "").replace(",", ".")) * 100) || 0;
  const body = { from_account_id: from, to_pix_key: to, amount_cents: cents, description: "Pix pelo painel" };

  const send = async (k: string, label: string) => {
    const r = await post<Transfer & { error?: string }>("/v1/pix/transfers", body, k);
    if (r.status === 201) {
      log(`${label}: ${r.replayed ? "REPLAY (nada debitado de novo)" : "Pix criado"} · E2E …${r.body.end_to_end_id.slice(-11)}`,
        r.replayed ? "warn" : "ok");
    } else {
      log(`${label}: ${r.status} ${r.body.error}`, "err");
    }
    onDone();
    return r;
  };

  const burst = async () => {
    const k = newKey();
    setKey(k);
    const results = await Promise.all(Array.from({ length: 10 }, () =>
      post<Transfer>("/v1/pix/transfers", body, k)));
    const created = results.filter((r) => r.status === 201 && !r.replayed).length;
    log(`Rajada de 10 cliques com a mesma chave: ${created} criado, ${10 - created} replays`, "warn");
    onDone();
  };

  return (
    <Panel title="Enviar Pix">
      <div className="form">
        <label>De
          <select value={from} onChange={(e) => setFrom(Number(e.target.value))}>
            {accounts.map((a) => <option key={a.id} value={a.id}>{a.owner_name} ({brl(a.available_cents)})</option>)}
          </select>
        </label>
        <label>Chave Pix destino
          <input list="keys" value={to} onChange={(e) => setTo(e.target.value)} />
          <datalist id="keys">{accounts.map((a) => <option key={a.id} value={a.pix_key} />)}</datalist>
        </label>
        <label>Valor (R$)
          <input value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="decimal" />
        </label>
        <label>Idempotency-Key <code className="key">{key}</code></label>
        <div className="row">
          <button onClick={async () => { const k = newKey(); setKey(k); await send(k, "Envio"); }}>Enviar (nova chave)</button>
          <button className="ghost" onClick={() => send(key, "Reenvio")}>Reenviar mesma chave</button>
          <button className="ghost" onClick={burst}>Rajada ×10</button>
        </div>
      </div>
    </Panel>
  );
}

function Panel({ title, children, className = "" }: { title: string; children: React.ReactNode; className?: string }) {
  return <section className={`panel ${className}`}><h2>{title}</h2>{children}</section>;
}
function Kpi({ label, value }: { label: string; value: number | string }) {
  return <div className="kpi"><span>{label}</span><b>{value}</b></div>;
}
function Badge({ ok, label }: { ok?: boolean; label: string }) {
  return <span className={`badge ${ok === undefined ? "" : ok ? "ok" : "err"}`}>{ok === false ? "✕" : "✓"} {label}</span>;
}
