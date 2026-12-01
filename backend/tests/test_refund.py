from sqlalchemy import text
import pytest
from sqlalchemy.exc import DBAPIError

from app.db import transaction

from .conftest import balance, new_key, pix


def headers(client_id="banco-analise"):
    return {"Idempotency-Key": new_key(), "X-Client-Id": client_id}


def open_refund(client, transfer_id, reason="WRONG_RECIPIENT", key=None):
    h = headers()
    if key:
        h["Idempotency-Key"] = key
    return client.post(f"/v1/pix/transfers/{transfer_id}/refund-requests",
                       json={"reason": reason, "details": "digitei a chave errada"}, headers=h)


def test_full_med_flow_returns_money_without_touching_original(client):
    a0, b0 = balance(client, 1), balance(client, 2)
    t = pix(client, new_key(), amount=5000).json()

    r = open_refund(client, t["id"]).json()
    assert r["status"] == "OPEN" and r["blocked_cents"] == 5000
    bob = next(a for a in client.get("/v1/accounts").json() if a["id"] == 2)
    assert bob["blocked_cents"] == 5000 and bob["available_cents"] == b0  # dinheiro travado

    approved = client.post(f"/v1/refund-requests/{r['id']}/approve", json={"analyst": "ana"}, headers=headers())
    assert approved.status_code == 200
    body = approved.json()
    assert body["status"] == "APPROVED" and body["refunded_cents"] == 5000

    assert balance(client, 1) == a0 and balance(client, 2) == b0
    detail = client.get(f"/v1/pix/transfers/{t['id']}").json()
    assert detail["amount_cents"] == 5000  # original intacto
    assert detail["refunded_cents"] == 5000
    refund_tx = client.get(f"/v1/pix/transfers/{body['refund_transfer_id']}").json()
    assert refund_tx["kind"] == "REFUND" and refund_tx["reverses_transfer_id"] == t["id"]

    stats = client.get("/v1/stats").json()
    assert stats["money_conserved"] and stats["ledger_balanced"]


def test_approve_is_idempotent_and_cannot_double_refund(client):
    t = pix(client, new_key(), amount=3000).json()
    r = open_refund(client, t["id"]).json()
    h = headers()
    first = client.post(f"/v1/refund-requests/{r['id']}/approve", json={"analyst": "ana"}, headers=h)
    replay = client.post(f"/v1/refund-requests/{r['id']}/approve", json={"analyst": "ana"}, headers=h)
    assert replay.headers["Idempotent-Replayed"] == "true" and replay.json() == first.json()
    other_key = client.post(f"/v1/refund-requests/{r['id']}/approve", json={"analyst": "ana"}, headers=headers())
    assert other_key.status_code == 409  # nova chave, mas a máquina de estados impede devolver 2x
    assert client.get("/v1/stats").json()["transfers"] == 2


def test_partial_refund_when_receiver_already_spent(client):
    t = pix(client, new_key(), amount=8000, to="laranja@pix.dev").json()
    golpista = 5
    gone = balance(client, golpista) - 3000  # golpista gasta quase tudo, sobra R$ 30,00
    pix(client, new_key(), amount=gone, frm=golpista, to="dave@pix.dev", client_id="app-golpista")

    r = open_refund(client, t["id"], reason="FRAUD").json()
    assert r["requested_cents"] == 8000 and r["blocked_cents"] == 3000
    done = client.post(f"/v1/refund-requests/{r['id']}/approve", json={"analyst": "ana"}, headers=headers()).json()
    assert done["refunded_cents"] == 3000
    # ainda dá para abrir nova solicitação pelo restante
    second = open_refund(client, t["id"], reason="FRAUD").json()
    assert second["requested_cents"] == 5000


def test_reject_releases_block(client):
    t = pix(client, new_key(), amount=1500).json()
    r = open_refund(client, t["id"]).json()
    rejected = client.post(f"/v1/refund-requests/{r['id']}/reject", json={"analyst": "ana"}, headers=headers())
    assert rejected.json()["status"] == "REJECTED"
    bob = next(a for a in client.get("/v1/accounts").json() if a["id"] == 2)
    assert bob["blocked_cents"] == 0


def test_only_one_open_request_per_transfer(client):
    t = pix(client, new_key(), amount=1500).json()
    assert open_refund(client, t["id"]).status_code == 201
    assert open_refund(client, t["id"]).status_code == 409


def test_blocked_funds_cannot_be_spent(client):
    t = pix(client, new_key(), amount=1_000_000, frm=3).json()  # Carol envia R$ 10.000 para Bob
    bob_total = balance(client, 2)
    open_refund(client, t["id"])
    spend_all = pix(client, new_key(), amount=bob_total, frm=2, to="alice@pix.dev", client_id="app-bob")
    assert spend_all.status_code == 422 and spend_all.json()["error"] == "INSUFFICIENT_FUNDS"


def test_ledger_is_append_only(client):
    pix(client, new_key(), amount=100)
    with pytest.raises(DBAPIError, match="append-only"):
        with transaction() as conn:
            conn.execute(text("UPDATE ledger_entries SET amount_cents = 1"))
    with pytest.raises(DBAPIError, match="append-only"):
        with transaction() as conn:
            conn.execute(text("DELETE FROM audit_log"))
