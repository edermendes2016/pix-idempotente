"""Idempotência apoiada no Postgres.

Algoritmo (tudo em UMA transação):
1. INSERT da chave com ON CONFLICT DO NOTHING.
   - Se outra requisição com a mesma chave está em andamento, o Postgres faz esta
     esperar no índice único até a primeira terminar (commit ou rollback).
2. Se inseriu: somos donos da chave -> executamos a operação, gravamos a resposta
   na mesma linha e fazemos commit junto com o movimento de dinheiro.
3. Se não inseriu: a chave já foi concluída -> comparamos o hash do corpo:
   - igual: devolvemos a resposta original (replay);
   - diferente: 422, a chave foi reutilizada com outro payload.
4. Se a operação explode (erro inesperado), o rollback desfaz também a chave,
   e o cliente pode tentar de novo com segurança.

Não existe estado "em processamento" preso, porque chave e dinheiro são
commitados atomicamente. (Se houvesse uma chamada externa, como o SPI do Banco
Central, precisaríamos de uma máquina de estados com recuperação; ver README.)
"""
import hashlib
from dataclasses import dataclass
from typing import Callable

from sqlalchemy import text
from sqlalchemy.engine import Connection

from . import audit
from .audit import canonical_json
from .errors import BusinessError


@dataclass
class IdempotentResult:
    status_code: int
    body: dict
    replayed: bool


def request_fingerprint(endpoint: str, payload: dict) -> str:
    return hashlib.sha256(f"{endpoint}|{canonical_json(payload)}".encode()).hexdigest()


def run_idempotent(
    conn: Connection,
    *,
    client_id: str,
    key: str,
    endpoint: str,
    payload: dict,
    operation: Callable[[Connection], tuple[int, dict]],
) -> IdempotentResult:
    fingerprint = request_fingerprint(endpoint, payload)
    inserted = conn.execute(
        text(
            "INSERT INTO idempotency_keys (client_id, key, request_hash, endpoint, response_code, response_body) "
            "VALUES (:c, :k, :h, :e, 0, '{}'::jsonb) ON CONFLICT (client_id, key) DO NOTHING RETURNING key"
        ),
        {"c": client_id, "k": key, "h": fingerprint, "e": endpoint},
    ).scalar()

    if inserted is None:
        row = conn.execute(
            text(
                "UPDATE idempotency_keys SET replay_count = replay_count + 1 "
                "WHERE client_id = :c AND key = :k "
                "RETURNING request_hash, response_code, response_body"
            ),
            {"c": client_id, "k": key},
        ).one()
        meta = {"client_id": client_id, "key": key, "endpoint": endpoint, "account_hint": payload.get("from_account_id")}
        if row.request_hash != fingerprint:
            err = BusinessError(
                422,
                "IDEMPOTENCY_KEY_REUSED",
                "Esta Idempotency-Key já foi usada com um payload diferente.",
            )
            audit.append(conn, "IDEMPOTENCY_CONFLICT", meta)
            return IdempotentResult(err.status_code, err.body(), replayed=False)
        audit.append(conn, "REQUEST_REPLAYED", meta)
        return IdempotentResult(row.response_code, row.response_body, replayed=True)

    try:
        with conn.begin_nested():  # savepoint: erro de negócio não desfaz a chave
            status_code, body = operation(conn)
    except BusinessError as exc:
        status_code, body = exc.status_code, exc.body()
        audit.append(
            conn,
            "REQUEST_REJECTED",
            {"client_id": client_id, "key": key, "endpoint": endpoint, "error": exc.code,
             "account_hint": payload.get("from_account_id")},
        )

    conn.execute(
        text(
            "UPDATE idempotency_keys SET response_code = :rc, response_body = CAST(:rb AS JSONB) "
            "WHERE client_id = :c AND key = :k"
        ),
        {"rc": status_code, "rb": canonical_json(body), "c": client_id, "k": key},
    )
    return IdempotentResult(status_code, body, replayed=False)
