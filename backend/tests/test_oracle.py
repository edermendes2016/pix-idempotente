from datetime import datetime, timedelta, timezone

from app.oracle import worker
from app.oracle.rules import Oracle, Thresholds

from .conftest import new_key, pix

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def pix_event(i, frm=1, amount=100):
    return {"id": i, "from_account_id": frm, "to_account_id": 2, "amount_cents": amount}


def test_velocity_triggers_throttle_once():
    o = Oracle(Thresholds(velocity_count=5))
    alerts = []
    for i in range(20):
        alerts += o.observe("PIX_SENT", pix_event(i), T0 + timedelta(milliseconds=100 * i))
    assert [a.rule for a in alerts] == ["VELOCITY"]  # cooldown evita spam
    assert alerts[0].action == "THROTTLE" and alerts[0].action_status == "AUTO_APPLIED"


def test_slow_sender_is_fine():
    o = Oracle(Thresholds(velocity_count=5))
    alerts = []
    for i in range(20):
        alerts += o.observe("PIX_SENT", pix_event(i), T0 + timedelta(seconds=5 * i))
    assert alerts == []


def test_mule_needs_human_approval():
    o = Oracle()
    e = {"payee_account_id": 5, "payer_account_id": 1}
    assert o.observe("REFUND_REQUESTED", {**e, "transfer_id": 10}, T0) == []
    alerts = o.observe("REFUND_REQUESTED", {**e, "transfer_id": 11}, T0 + timedelta(hours=1))
    assert alerts[0].rule == "MULE_SUSPECT"
    assert alerts[0].action == "BLOCK_ACCOUNT" and alerts[0].action_status == "PENDING_APPROVAL"


def test_key_reuse_escalates_to_critical():
    o = Oracle()
    ev = {"client_id": "evil", "key": "k", "account_hint": 3}
    sev = [a.severity for i in range(3) for a in o.observe("IDEMPOTENCY_CONFLICT", ev, T0 + timedelta(seconds=i))]
    assert sev == ["WARN", "CRITICAL"]


def test_worker_end_to_end_and_human_block(client):
    """Golpista recebe 2 Pix contestados -> Oráculo propõe bloqueio -> humano aprova -> conta bloqueada."""
    for frm in (1, 2):
        t = pix(client, new_key(), amount=1000, frm=frm, to="laranja@pix.dev", client_id=f"c{frm}").json()
        client.post(f"/v1/pix/transfers/{t['id']}/refund-requests", json={"reason": "FRAUD"},
                    headers={"Idempotency-Key": new_key(), "X-Client-Id": "banco"})
    assert worker.run_once(Oracle()) > 0

    alerts = client.get("/v1/oracle/alerts").json()
    mule = next(a for a in alerts if a["rule"] == "MULE_SUSPECT")
    assert mule["account_id"] == 5 and mule["action_status"] == "PENDING_APPROVAL"

    decision = client.post(f"/v1/oracle/alerts/{mule['id']}/decision", json={"approver": "gerente", "approve": True})
    assert decision.json()["action_status"] == "APPROVED"
    blocked = pix(client, new_key(), amount=10, frm=5, to="alice@pix.dev", client_id="golpista")
    assert blocked.status_code == 403 and blocked.json()["error"] == "ACCOUNT_BLOCKED"
    assert client.get("/v1/audit/verify").json()["valid"] is True


def test_throttle_is_enforced_by_api(client):
    from app import guard
    guard.redis_client().setex(guard.THROTTLE_KEY.format(account=1), 60, 2)
    codes = [pix(client, new_key(), amount=1).status_code for _ in range(6)]
    assert 429 in codes and codes.count(201) <= 4
