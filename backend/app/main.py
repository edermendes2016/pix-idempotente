"""API Pix idempotente."""
import logging
import re
from contextlib import asynccontextmanager
from typing import Annotated, Callable

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.engine import Connection

from . import audit, guard, services
from .config import settings
from .db import init_schema, transaction
from .errors import BusinessError
from .idempotency import run_idempotent
from .schemas import (ErrorOut, OracleDecisionIn, PixTransferIn, RefundDecisionIn, RefundOut,
                      RefundRequestIn, TransferOut)
from .security import verify_request_signature

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
KEY_PATTERN = re.compile(r"^[A-Za-z0-9_\-]{8,128}$")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_schema()
    with transaction() as conn:
        services.seed(conn, settings.seed_accounts)
    yield


app = FastAPI(
    title="Pix Idempotente",
    version="1.0.0",
    description="Transferências estilo Pix com Idempotency-Key, ledger de dupla entrada imutável, "
                "devolução estilo MED e trilha de auditoria encadeada por hash.",
    lifespan=lifespan,
)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"],
                   allow_headers=["*"], expose_headers=["Idempotent-Replayed"])


@app.exception_handler(BusinessError)
async def business_error_handler(_: Request, exc: BusinessError):
    return JSONResponse(status_code=exc.status_code, content=exc.body())


ERRORS = {code: {"model": ErrorOut} for code in (401, 403, 404, 409, 422, 429)}
IdemKey = Annotated[str, Header(alias="Idempotency-Key", description="Chave única por intenção de pagamento")]
ClientId = Annotated[str, Header(alias="X-Client-Id", min_length=1, max_length=64)]


def _idempotent(client_id: str, key: str, endpoint: str, payload: dict,
                operation: Callable[[Connection], tuple[int, dict]]) -> JSONResponse:
    if not KEY_PATTERN.match(key):
        raise BusinessError(400, "BAD_IDEMPOTENCY_KEY", "Idempotency-Key deve ter 8-128 caracteres [A-Za-z0-9_-].")
    with transaction() as conn:
        result = run_idempotent(conn, client_id=client_id, key=key, endpoint=endpoint,
                                payload=payload, operation=operation)
    headers = {"Idempotent-Replayed": "true" if result.replayed else "false"}
    return JSONResponse(status_code=result.status_code, content=result.body, headers=headers)


# ------------------------------------------------------------------------ saúde

@app.get("/health", tags=["infra"])
def health():
    with transaction() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}


# ------------------------------------------------------------------------ contas

@app.get("/v1/accounts", tags=["contas"])
def list_accounts(limit: int = Query(20, le=500)):
    with transaction() as conn:
        rows = conn.execute(text(
            "SELECT id, owner_name, pix_key, balance_cents, blocked_cents, "
            "balance_cents - blocked_cents AS available_cents, status FROM accounts ORDER BY id LIMIT :l"
        ), {"l": limit}).mappings().all()
    return [dict(r) for r in rows]


@app.get("/v1/accounts/{account_id}/statement", tags=["contas"])
def statement(account_id: int, limit: int = Query(50, le=500)):
    """Extrato legível, montado a partir do ledger imutável."""
    with transaction() as conn:
        rows = conn.execute(text(
            "SELECT l.id, l.direction, l.amount_cents, l.balance_after_cents, l.created_at, "
            "t.id AS transfer_id, t.end_to_end_id, t.kind, t.description, "
            "CASE WHEN l.direction = 'D' THEN tgt.owner_name ELSE src.owner_name END AS counterparty "
            "FROM ledger_entries l JOIN transfers t ON t.id = l.transfer_id "
            "JOIN accounts src ON src.id = t.from_account_id JOIN accounts tgt ON tgt.id = t.to_account_id "
            "WHERE l.account_id = :a ORDER BY l.id DESC LIMIT :l"
        ), {"a": account_id, "l": limit}).mappings().all()
    return [{**r, "created_at": r["created_at"].isoformat()} for r in rows]


# --------------------------------------------------------------------------- pix

@app.post("/v1/pix/transfers", status_code=201, response_model=TransferOut, responses=ERRORS, tags=["pix"],
          dependencies=[Depends(verify_request_signature)])
def create_transfer(body: PixTransferIn, idempotency_key: IdemKey, client_id: ClientId):
    guard.check(client_id, body.from_account_id)
    payload = body.model_dump()
    return _idempotent(client_id, idempotency_key, "POST /v1/pix/transfers", payload,
                       lambda conn: services.create_pix(conn, **payload))


@app.get("/v1/pix/transfers", tags=["pix"])
def list_transfers(limit: int = Query(20, le=200)):
    with transaction() as conn:
        rows = conn.execute(text(
            "SELECT t.*, src.owner_name AS from_name, tgt.owner_name AS to_name FROM transfers t "
            "JOIN accounts src ON src.id = t.from_account_id JOIN accounts tgt ON tgt.id = t.to_account_id "
            "ORDER BY t.id DESC LIMIT :l"), {"l": limit}).mappings().all()
    return [{**services.transfer_view(r), "from_name": r["from_name"], "to_name": r["to_name"]} for r in rows]


@app.get("/v1/pix/transfers/{transfer_id}", tags=["pix"])
def get_transfer(transfer_id: int):
    with transaction() as conn:
        t = conn.execute(text("SELECT * FROM transfers WHERE id = :id"), {"id": transfer_id}).mappings().first()
        if t is None:
            raise BusinessError(404, "TRANSFER_NOT_FOUND", "Transferência não encontrada.")
        entries = conn.execute(text(
            "SELECT account_id, direction, amount_cents, balance_after_cents FROM ledger_entries "
            "WHERE transfer_id = :id ORDER BY id"), {"id": transfer_id}).mappings().all()
        refunds = conn.execute(text("SELECT * FROM refund_requests WHERE transfer_id = :id ORDER BY id"),
                               {"id": transfer_id}).mappings().all()
    return {**services.transfer_view(t), "ledger": [dict(e) for e in entries],
            "refund_requests": [services.refund_view(r) for r in refunds]}


# ------------------------------------------------------------- devoluções (MED)

@app.post("/v1/pix/transfers/{transfer_id}/refund-requests", status_code=201, response_model=RefundOut,
          responses=ERRORS, tags=["devolução"], dependencies=[Depends(verify_request_signature)])
def request_refund(transfer_id: int, body: RefundRequestIn, idempotency_key: IdemKey, client_id: ClientId):
    payload = {"transfer_id": transfer_id, "reason": body.reason.value, "details": body.details}
    return _idempotent(client_id, idempotency_key, "POST refund-requests", payload,
                       lambda conn: services.request_refund(conn, **payload))


@app.get("/v1/refund-requests", tags=["devolução"])
def list_refunds(status: str | None = None):
    with transaction() as conn:
        rows = conn.execute(text(
            "SELECT * FROM refund_requests WHERE (CAST(:s AS TEXT) IS NULL OR status = :s) ORDER BY id DESC LIMIT 100"
        ), {"s": status}).mappings().all()
    return [services.refund_view(r) for r in rows]


@app.post("/v1/refund-requests/{refund_id}/approve", response_model=RefundOut, responses=ERRORS,
          tags=["devolução"], dependencies=[Depends(verify_request_signature)])
def approve_refund(refund_id: int, body: RefundDecisionIn, idempotency_key: IdemKey, client_id: ClientId):
    payload = {"refund_id": refund_id, "analyst": body.analyst}
    return _idempotent(client_id, idempotency_key, "POST refund approve", payload,
                       lambda conn: services.approve_refund(conn, **payload))


@app.post("/v1/refund-requests/{refund_id}/reject", response_model=RefundOut, responses=ERRORS,
          tags=["devolução"], dependencies=[Depends(verify_request_signature)])
def reject_refund(refund_id: int, body: RefundDecisionIn, idempotency_key: IdemKey, client_id: ClientId):
    payload = {"refund_id": refund_id, "analyst": body.analyst}
    return _idempotent(client_id, idempotency_key, "POST refund reject", payload,
                       lambda conn: services.reject_refund(conn, **payload))


# -------------------------------------------------------------------- auditoria

@app.get("/v1/audit", tags=["auditoria"])
def list_audit(after_seq: int = 0, limit: int = Query(50, le=500)):
    with transaction() as conn:
        rows = conn.execute(text(
            "SELECT seq, event_type, payload, prev_hash, hash, signature, created_at FROM audit_log "
            "WHERE seq > :a ORDER BY seq DESC LIMIT :l"), {"a": after_seq, "l": limit}).mappings().all()
    return [{**r, "created_at": r["created_at"].isoformat()} for r in rows]


@app.get("/v1/audit/verify", tags=["auditoria"])
def verify_audit():
    """Recalcula a cadeia de hashes inteira e confere as assinaturas."""
    with transaction() as conn:
        return audit.verify_chain(conn)


@app.get("/v1/stats", tags=["auditoria"])
def stats():
    """Invariantes que devem valer sempre, inclusive sob carga."""
    with transaction() as conn:
        row = conn.execute(text(
            "SELECT (SELECT COALESCE(SUM(balance_cents),0) FROM accounts) AS total_balance_cents, "
            "(SELECT (payload->>'total_cents')::bigint FROM audit_log WHERE event_type='SEED' ORDER BY seq LIMIT 1) "
            "  AS seeded_cents, "
            "(SELECT count(*) FROM transfers) AS transfers, "
            "(SELECT COALESCE(SUM(replay_count),0) FROM idempotency_keys) AS replays, "
            "(SELECT count(*) FROM audit_log WHERE event_type='IDEMPOTENCY_CONFLICT') AS key_conflicts, "
            "(SELECT COALESCE(SUM(CASE direction WHEN 'D' THEN amount_cents ELSE -amount_cents END),0) "
            "   FROM ledger_entries) AS ledger_imbalance_cents, "
            "(SELECT count(*) FROM oracle_alerts) AS oracle_alerts")).mappings().one()
    data = dict(row)
    data["money_conserved"] = data["total_balance_cents"] == data["seeded_cents"]
    data["ledger_balanced"] = data["ledger_imbalance_cents"] == 0
    return data


# ----------------------------------------------------------------------- oráculo

@app.get("/v1/oracle/alerts", tags=["oráculo"])
def list_alerts(limit: int = Query(50, le=200)):
    with transaction() as conn:
        rows = conn.execute(text("SELECT * FROM oracle_alerts ORDER BY id DESC LIMIT :l"),
                            {"l": limit}).mappings().all()
    return [{**r, "created_at": r["created_at"].isoformat()} for r in rows]


@app.post("/v1/oracle/alerts/{alert_id}/decision", tags=["oráculo"], responses=ERRORS)
def decide_alert(alert_id: int, body: OracleDecisionIn):
    """O Oráculo sugere; um humano decide. Só aqui uma conta pode ser bloqueada."""
    with transaction() as conn:
        alert = conn.execute(text("SELECT * FROM oracle_alerts WHERE id = :id FOR UPDATE"),
                             {"id": alert_id}).mappings().first()
        if alert is None:
            raise BusinessError(404, "ALERT_NOT_FOUND", "Alerta não encontrado.")
        if alert["action_status"] != "PENDING_APPROVAL":
            raise BusinessError(409, "NOTHING_TO_DECIDE", f"Alerta está {alert['action_status']}.")
        new_status = "APPROVED" if body.approve else "DISMISSED"
        conn.execute(text("UPDATE oracle_alerts SET action_status = :s, decided_by = :d WHERE id = :id"),
                     {"s": new_status, "d": body.approver, "id": alert_id})
        if body.approve and alert["action"] == "BLOCK_ACCOUNT" and alert["account_id"]:
            conn.execute(text("UPDATE accounts SET status = 'BLOCKED' WHERE id = :id"), {"id": alert["account_id"]})
        audit.append(conn, "ORACLE_DECISION", {"alert_id": alert_id, "action": alert["action"],
                                               "account_id": alert["account_id"], "status": new_status,
                                               "approver": body.approver})
    return {"alert_id": alert_id, "action_status": new_status}


@app.post("/v1/accounts/{account_id}/unblock", tags=["oráculo"])
def unblock_account(account_id: int, body: RefundDecisionIn):
    with transaction() as conn:
        updated = conn.execute(text("UPDATE accounts SET status = 'ACTIVE' WHERE id = :id RETURNING id"),
                               {"id": account_id}).scalar()
        if updated is None:
            raise BusinessError(404, "ACCOUNT_NOT_FOUND", "Conta não encontrada.")
        audit.append(conn, "ACCOUNT_UNBLOCKED", {"account_id": account_id, "by": body.analyst})
    return {"account_id": account_id, "status": "ACTIVE"}
