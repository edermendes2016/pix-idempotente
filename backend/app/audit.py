"""Trilha de auditoria encadeada por hash e assinada.

Por que SHA3-256? Funções de hash resistem bem a computadores quânticos: o melhor
ataque conhecido (algoritmo de Grover) só reduz a segurança de 256 para ~128 bits,
o que continua inviável. O que os quânticos quebram de verdade são RSA e curvas
elípticas (algoritmo de Shor); por isso, na AWS, a assinatura deste registro usa
ML-DSA (FIPS 204) via KMS. Localmente usamos HMAC-SHA3-256 com chave simétrica,
que também não é afetado por Shor.
"""
import hashlib
import hmac
import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from .config import settings

GENESIS_HASH = "0" * 64
AUDIT_CHAIN_LOCK_ID = 7777


def canonical_json(data: Any) -> str:
    """JSON determinístico: mesma entrada, mesmos bytes, mesmo hash."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def chain_hash(prev_hash: str, event_type: str, payload: dict) -> str:
    material = f"{prev_hash}|{event_type}|{canonical_json(payload)}".encode()
    return hashlib.sha3_256(material).hexdigest()


def sign(record_hash: str, key: str | None = None) -> str:
    secret = (key or settings.audit_signing_key).encode()
    return hmac.new(secret, record_hash.encode(), hashlib.sha3_256).hexdigest()


def append(conn: Connection, event_type: str, payload: dict) -> str:
    """Adiciona um evento à cadeia dentro da transação corrente.

    O advisory lock serializa só este trecho final (e é liberado no commit), então
    a ordem de `seq` é a ordem de commit: ninguém observa um buraco na cadeia.
    Chame no FIM da transação para segurar o lock o mínimo possível.
    """
    conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": AUDIT_CHAIN_LOCK_ID})
    prev = conn.execute(text("SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1")).scalar()
    prev_hash = prev or GENESIS_HASH
    record_hash = chain_hash(prev_hash, event_type, payload)
    conn.execute(
        text(
            "INSERT INTO audit_log (event_type, payload, prev_hash, hash, signature) "
            "VALUES (:t, CAST(:p AS JSONB), :prev, :h, :s)"
        ),
        {"t": event_type, "p": canonical_json(payload), "prev": prev_hash, "h": record_hash, "s": sign(record_hash)},
    )
    return record_hash


def verify_chain(conn: Connection) -> dict:
    """Recalcula toda a cadeia. Retorna o primeiro registro inválido, se houver."""
    prev_hash = GENESIS_HASH
    count = 0
    rows = conn.execute(text("SELECT seq, event_type, payload, prev_hash, hash, signature FROM audit_log ORDER BY seq"))
    for row in rows:
        expected = chain_hash(prev_hash, row.event_type, row.payload)
        if row.prev_hash != prev_hash or row.hash != expected:
            return {"valid": False, "checked": count, "broken_at_seq": row.seq, "reason": "hash mismatch"}
        if not hmac.compare_digest(row.signature, sign(row.hash)):
            return {"valid": False, "checked": count, "broken_at_seq": row.seq, "reason": "bad signature"}
        prev_hash = row.hash
        count += 1
    return {"valid": True, "checked": count, "head": prev_hash}
