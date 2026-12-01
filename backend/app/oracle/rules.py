"""O Oráculo: regras simples, determinísticas e testáveis sobre o fluxo de eventos.

Ele "vê" tudo o que passa pela trilha de auditoria e decide:
- ações reversíveis (THROTTLE) ele mesmo aplica, com prazo de validade;
- ações destrutivas (BLOCK_ACCOUNT) ele só PROPÕE: um humano precisa aprovar.
"""
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass
class Alert:
    rule: str
    severity: str  # INFO | WARN | CRITICAL
    account_id: int | None
    message: str
    evidence: dict = field(default_factory=dict)
    action: str = "NONE"  # NONE | THROTTLE | BLOCK_ACCOUNT

    @property
    def action_status(self) -> str:
        return {"NONE": "NOT_REQUIRED", "THROTTLE": "AUTO_APPLIED", "BLOCK_ACCOUNT": "PENDING_APPROVAL"}[self.action]


@dataclass
class Thresholds:
    velocity_count: int = 30            # Pix enviados pela mesma conta...
    velocity_window: timedelta = timedelta(seconds=10)  # ...nesta janela
    throttle_per_second: int = 2
    throttle_ttl_seconds: int = 60
    retry_storm_count: int = 100        # replays do mesmo cliente na janela
    retry_window: timedelta = timedelta(seconds=10)
    large_amount_cents: int = 500_000   # R$ 5.000,00
    conflict_critical_count: int = 3
    conflict_window: timedelta = timedelta(minutes=1)
    rejections_count: int = 10
    rejections_window: timedelta = timedelta(minutes=1)
    mule_refund_count: int = 2          # pedidos de devolução contra o mesmo recebedor
    mule_window: timedelta = timedelta(hours=24)
    cooldown: timedelta = timedelta(seconds=60)


class Oracle:
    IGNORED = {"ORACLE_ALERT", "ORACLE_DECISION", "SEED"}

    def __init__(self, thresholds: Thresholds | None = None):
        self.t = thresholds or Thresholds()
        self._windows: dict[tuple, deque] = defaultdict(deque)
        self._last_alert: dict[tuple, datetime] = {}

    # --------------------------------------------------------------- utilidades
    def _hit(self, key: tuple, now: datetime, window: timedelta, value=None) -> deque:
        q = self._windows[key]
        q.append((now, value))
        while q and now - q[0][0] > window:
            q.popleft()
        return q

    def _cooldown_ok(self, key: tuple, now: datetime) -> bool:
        last = self._last_alert.get(key)
        if last and now - last < self.t.cooldown:
            return False
        self._last_alert[key] = now
        return True

    # ------------------------------------------------------------------ regras
    def observe(self, event_type: str, payload: dict, now: datetime) -> list[Alert]:
        if event_type in self.IGNORED:
            return []
        handler = getattr(self, f"_on_{event_type.lower()}", None)
        return handler(payload, now) if handler else []

    def _on_pix_sent(self, p: dict, now: datetime) -> list[Alert]:
        alerts = []
        acct = p["from_account_id"]
        q = self._hit(("velocity", acct), now, self.t.velocity_window)
        if len(q) > self.t.velocity_count and self._cooldown_ok(("velocity", acct), now):
            alerts.append(Alert(
                "VELOCITY", "WARN", acct,
                f"Conta {acct} enviou {len(q)} Pix em {self.t.velocity_window.seconds}s. "
                f"Limitando a {self.t.throttle_per_second}/s por {self.t.throttle_ttl_seconds}s.",
                {"count": len(q)}, action="THROTTLE"))
        if p["amount_cents"] >= self.t.large_amount_cents and self._cooldown_ok(("large", p["id"]), now):
            alerts.append(Alert(
                "LARGE_AMOUNT", "INFO", acct,
                f"Pix de R$ {p['amount_cents'] / 100:,.2f} da conta {acct} para a conta {p['to_account_id']}.",
                {"transfer_id": p["id"], "amount_cents": p["amount_cents"]}))
        return alerts

    def _on_request_replayed(self, p: dict, now: datetime) -> list[Alert]:
        client = p["client_id"]
        q = self._hit(("replay", client), now, self.t.retry_window)
        if len(q) > self.t.retry_storm_count and self._cooldown_ok(("replay", client), now):
            return [Alert("RETRY_STORM", "INFO", p.get("account_hint"),
                          f"Cliente '{client}' fez {len(q)} retentativas em {self.t.retry_window.seconds}s. "
                          "A idempotência absorveu todas (nenhum dinheiro duplicado); verifique o backoff do cliente.",
                          {"client_id": client, "count": len(q)})]
        return []

    def _on_idempotency_conflict(self, p: dict, now: datetime) -> list[Alert]:
        client = p["client_id"]
        q = self._hit(("conflict", client), now, self.t.conflict_window)
        critical = len(q) >= self.t.conflict_critical_count
        if not self._cooldown_ok(("conflict", client, critical), now):
            return []
        account = p.get("account_hint")
        return [Alert(
            "IDEMPOTENCY_KEY_REUSE", "CRITICAL" if critical else "WARN", account,
            f"Cliente '{client}' reutilizou Idempotency-Key com payload diferente ({len(q)}x em 1 min). "
            + ("Padrão de adulteração: sugiro bloquear a conta de origem." if critical else "Pode ser bug no cliente."),
            {"client_id": client, "key": p["key"], "count": len(q)},
            action="BLOCK_ACCOUNT" if critical and account else "NONE")]

    def _on_request_rejected(self, p: dict, now: datetime) -> list[Alert]:
        if p.get("error") != "INSUFFICIENT_FUNDS" or p.get("account_hint") is None:
            return []
        acct = p["account_hint"]
        q = self._hit(("rejected", acct), now, self.t.rejections_window)
        if len(q) >= self.t.rejections_count and self._cooldown_ok(("rejected", acct), now):
            return [Alert("REJECTION_BURST", "WARN", acct,
                          f"Conta {acct} teve {len(q)} Pix recusados por saldo em 1 min (sondagem de saldo?).",
                          {"count": len(q)}, action="THROTTLE")]
        return []

    def _on_refund_requested(self, p: dict, now: datetime) -> list[Alert]:
        payee = p["payee_account_id"]
        q = self._hit(("mule", payee), now, self.t.mule_window, p["transfer_id"])
        if len(q) >= self.t.mule_refund_count and self._cooldown_ok(("mule", payee), now):
            return [Alert("MULE_SUSPECT", "CRITICAL", payee,
                          f"Conta {payee} recebeu {len(q)} pedidos de devolução em 24h: perfil de conta laranja. "
                          "Sugiro bloquear (precisa de aprovação humana).",
                          {"transfer_ids": [v for _, v in q]}, action="BLOCK_ACCOUNT")]
        return []
