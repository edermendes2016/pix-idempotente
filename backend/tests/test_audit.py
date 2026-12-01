from sqlalchemy import text

from app import audit
from app.db import transaction

from .conftest import new_key, pix


def test_chain_is_valid_after_operations(client):
    for _ in range(5):
        pix(client, new_key(), amount=100)
    result = client.get("/v1/audit/verify").json()
    assert result["valid"] is True and result["checked"] >= 6


def test_tampering_is_detected(client):
    pix(client, new_key(), amount=100)
    pix(client, new_key(), amount=200)
    # Um "insider" com acesso ao banco desliga o trigger e altera o valor de um evento antigo.
    with transaction() as conn:
        conn.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_immutable"))
        conn.execute(text(
            "UPDATE audit_log SET payload = jsonb_set(payload, '{amount_cents}', '1') "
            "WHERE event_type = 'PIX_SENT' AND seq = (SELECT min(seq) FROM audit_log WHERE event_type='PIX_SENT')"))
        conn.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_immutable"))
    result = client.get("/v1/audit/verify").json()
    assert result["valid"] is False and result["reason"] == "hash mismatch"


def test_hash_is_deterministic_and_sha3():
    h1 = audit.chain_hash(audit.GENESIS_HASH, "X", {"b": 1, "a": 2})
    h2 = audit.chain_hash(audit.GENESIS_HASH, "X", {"a": 2, "b": 1})
    assert h1 == h2 and len(h1) == 64


def test_request_signature():
    from app.security import compute_signature
    s1 = compute_signature("k", "1700000000", "post", "/v1/pix/transfers", b'{"a":1}')
    s2 = compute_signature("k", "1700000000", "POST", "/v1/pix/transfers", b'{"a":2}')
    assert s1 != s2 and len(s1) == 64
