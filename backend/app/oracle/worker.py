"""Processo do Oráculo: lê a trilha de auditoria como um outbox transacional.

Cursor, alertas e o próprio registro na auditoria são gravados na mesma transação,
então cada evento gera alertas exatamente uma vez, mesmo se o worker reiniciar.
(O estado das janelas deslizantes fica em memória: após um restart ele recomeça
"frio", o que é aceitável para regras de curto prazo.)
"""
import json
import logging
import time

from sqlalchemy import text

from .. import audit, guard
from ..db import init_schema, transaction
from .rules import Alert, Oracle

log = logging.getLogger("oracle")
BATCH = 1000


def apply_auto_action(alert: Alert, oracle: Oracle) -> None:
    if alert.action == "THROTTLE" and alert.account_id is not None:
        try:
            guard.redis_client().setex(guard.THROTTLE_KEY.format(account=alert.account_id),
                                       oracle.t.throttle_ttl_seconds, oracle.t.throttle_per_second)
        except Exception as exc:  # pragma: no cover
            log.warning("não consegui aplicar throttle: %s", exc)


def run_once(oracle: Oracle) -> int:
    with transaction() as conn:
        cursor = conn.execute(text("SELECT last_seq FROM oracle_cursor WHERE id = 1 FOR UPDATE")).scalar_one()
        events = conn.execute(text(
            "SELECT seq, event_type, payload, created_at FROM audit_log WHERE seq > :c ORDER BY seq LIMIT :n"
        ), {"c": cursor, "n": BATCH}).all()
        if not events:
            return 0
        alerts: list[Alert] = []
        for ev in events:
            alerts.extend(oracle.observe(ev.event_type, ev.payload, ev.created_at))
        for a in alerts:
            alert_id = conn.execute(text(
                "INSERT INTO oracle_alerts (rule, severity, account_id, message, evidence, action, action_status) "
                "VALUES (:r, :s, :a, :m, CAST(:e AS JSONB), :act, :st) RETURNING id"
            ), {"r": a.rule, "s": a.severity, "a": a.account_id, "m": a.message,
                "e": json.dumps(a.evidence), "act": a.action, "st": a.action_status}).scalar_one()
            audit.append(conn, "ORACLE_ALERT", {"alert_id": alert_id, "rule": a.rule, "severity": a.severity,
                                                "account_id": a.account_id, "action": a.action})
            log.warning("[%s] %s: %s", a.severity, a.rule, a.message)
        conn.execute(text("UPDATE oracle_cursor SET last_seq = :s WHERE id = 1"), {"s": events[-1].seq})
    for a in alerts:
        apply_auto_action(a, oracle)
    return len(events)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s oracle %(message)s")
    for attempt in range(30):
        try:
            init_schema()
            break
        except Exception as exc:
            log.info("aguardando banco (%s)...", exc.__class__.__name__)
            time.sleep(2)
    oracle = Oracle()
    log.info("O Oráculo está observando. Você já sabe o que vai acontecer; a questão é entender por quê.")
    while True:
        processed = run_once(oracle)
        if processed < BATCH:
            time.sleep(0.5)


if __name__ == "__main__":
    main()
