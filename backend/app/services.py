"""Regras de negócio: transferências Pix, ledger de dupla entrada e devoluções (MED)."""
import secrets
import string
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.engine import Connection

from . import audit
from .config import settings
from .errors import BusinessError

ISPB = "99999999"  # ISPB fictício da nossa "instituição"
MED_WINDOW = timedelta(days=80)  # prazo para pedir devolução no MED
_ALPHABET = string.ascii_letters + string.digits


def new_end_to_end_id(now: datetime | None = None) -> str:
    """Identificador fim-a-fim no formato do Pix: E + ISPB + AAAAMMDDHHmm + 11 aleatórios."""
    now = now or datetime.now(timezone.utc)
    suffix = "".join(secrets.choice(_ALPHABET) for _ in range(11))
    return f"E{ISPB}{now:%Y%m%d%H%M}{suffix}"


def _lock_accounts(conn: Connection, *account_ids: int) -> dict[int, dict]:
    """Trava as contas SEMPRE em ordem crescente de id para evitar deadlock."""
    rows = conn.execute(
        text("SELECT * FROM accounts WHERE id = ANY(:ids) ORDER BY id FOR UPDATE"),
        {"ids": sorted(set(account_ids))},
    ).mappings()
    return {row["id"]: dict(row) for row in rows}


def _post_double_entry(
    conn: Connection,
    *,
    kind: str,
    payer: dict,
    payee: dict,
    amount: int,
    description: str | None,
    reverses_transfer_id: int | None = None,
    from_blocked: bool = False,
) -> dict:
    """Move dinheiro: 1 débito + 1 crédito, mesma transação, saldos atualizados."""
    e2e = new_end_to_end_id()
    transfer = conn.execute(
        text(
            "INSERT INTO transfers (end_to_end_id, kind, from_account_id, to_account_id, amount_cents, "
            "description, reverses_transfer_id) VALUES (:e2e, :kind, :f, :t, :a, :d, :r) RETURNING *"
        ),
        {"e2e": e2e, "kind": kind, "f": payer["id"], "t": payee["id"], "a": amount, "d": description,
         "r": reverses_transfer_id},
    ).mappings().one()

    payer_balance = conn.execute(
        text(
            "UPDATE accounts SET balance_cents = balance_cents - :a, "
            "blocked_cents = blocked_cents - :b WHERE id = :id RETURNING balance_cents"
        ),
        {"a": amount, "b": amount if from_blocked else 0, "id": payer["id"]},
    ).scalar_one()
    payee_balance = conn.execute(
        text("UPDATE accounts SET balance_cents = balance_cents + :a WHERE id = :id RETURNING balance_cents"),
        {"a": amount, "id": payee["id"]},
    ).scalar_one()

    conn.execute(
        text(
            "INSERT INTO ledger_entries (transfer_id, account_id, direction, amount_cents, balance_after_cents) "
            "VALUES (:t, :payer, 'D', :a, :pb), (:t, :payee, 'C', :a, :rb)"
        ),
        {"t": transfer["id"], "payer": payer["id"], "payee": payee["id"], "a": amount,
         "pb": payer_balance, "rb": payee_balance},
    )
    return dict(transfer)


def transfer_view(t: dict) -> dict:
    return {
        "id": t["id"],
        "end_to_end_id": t["end_to_end_id"],
        "kind": t["kind"],
        "from_account_id": t["from_account_id"],
        "to_account_id": t["to_account_id"],
        "amount_cents": t["amount_cents"],
        "description": t["description"],
        "reverses_transfer_id": t["reverses_transfer_id"],
        "refunded_cents": t.get("refunded_cents", 0),
        "created_at": t["created_at"].isoformat(),
    }


def create_pix(conn: Connection, *, from_account_id: int, to_pix_key: str, amount_cents: int,
               description: str | None) -> tuple[int, dict]:
    if amount_cents > settings.max_transfer_cents:
        raise BusinessError(422, "AMOUNT_ABOVE_LIMIT", "Valor acima do limite por transação.")
    payee_id = conn.execute(text("SELECT id FROM accounts WHERE pix_key = :k"), {"k": to_pix_key}).scalar()
    if payee_id is None:
        raise BusinessError(404, "PIX_KEY_NOT_FOUND", "Chave Pix de destino não encontrada.")
    if payee_id == from_account_id:
        raise BusinessError(422, "SAME_ACCOUNT", "Origem e destino são a mesma conta.")

    accounts = _lock_accounts(conn, from_account_id, payee_id)
    payer = accounts.get(from_account_id)
    if payer is None:
        raise BusinessError(404, "ACCOUNT_NOT_FOUND", "Conta de origem não encontrada.")
    if payer["status"] != "ACTIVE":
        raise BusinessError(403, "ACCOUNT_BLOCKED", "Conta de origem bloqueada.")
    available = payer["balance_cents"] - payer["blocked_cents"]
    if available < amount_cents:
        raise BusinessError(422, "INSUFFICIENT_FUNDS", "Saldo disponível insuficiente.")

    t = _post_double_entry(conn, kind="PIX", payer=payer, payee=accounts[payee_id],
                           amount=amount_cents, description=description)
    view = transfer_view(t)
    audit.append(conn, "PIX_SENT", view)
    return 201, view


# ----------------------------------------------------------------- devoluções (MED)

def refund_view(r: dict) -> dict:
    return {
        "id": r["id"],
        "transfer_id": r["transfer_id"],
        "reason": r["reason"],
        "details": r["details"],
        "status": r["status"],
        "requested_cents": r["requested_cents"],
        "blocked_cents": r["blocked_cents"],
        "refunded_cents": r["refunded_cents"],
        "refund_transfer_id": r["refund_transfer_id"],
        "analyst": r["analyst"],
        "created_at": r["created_at"].isoformat(),
        "decided_at": r["decided_at"].isoformat() if r["decided_at"] else None,
    }


def request_refund(conn: Connection, *, transfer_id: int, reason: str, details: str | None) -> tuple[int, dict]:
    """Passo 1: abre a solicitação e bloqueia cautelarmente o valor na conta de quem recebeu."""
    t = conn.execute(text("SELECT * FROM transfers WHERE id = :id FOR UPDATE"), {"id": transfer_id}).mappings().first()
    if t is None:
        raise BusinessError(404, "TRANSFER_NOT_FOUND", "Transferência não encontrada.")
    if t["kind"] != "PIX":
        raise BusinessError(422, "NOT_REFUNDABLE", "Só transferências Pix originais podem ser devolvidas.")
    if datetime.now(timezone.utc) - t["created_at"] > MED_WINDOW:
        raise BusinessError(422, "MED_WINDOW_EXPIRED", "Prazo de 80 dias para devolução expirado.")
    remaining = t["amount_cents"] - t["refunded_cents"]
    if remaining <= 0:
        raise BusinessError(422, "ALREADY_REFUNDED", "Transferência já devolvida integralmente.")
    open_exists = conn.execute(
        text("SELECT 1 FROM refund_requests WHERE transfer_id = :id AND status = 'OPEN'"), {"id": transfer_id}
    ).first()
    if open_exists:
        raise BusinessError(409, "REFUND_ALREADY_OPEN", "Já existe uma solicitação aberta para esta transferência.")

    payee = _lock_accounts(conn, t["to_account_id"])[t["to_account_id"]]
    available = payee["balance_cents"] - payee["blocked_cents"]
    to_block = max(0, min(remaining, available))
    if to_block:
        conn.execute(
            text("UPDATE accounts SET blocked_cents = blocked_cents + :b WHERE id = :id"),
            {"b": to_block, "id": payee["id"]},
        )
    r = conn.execute(
        text(
            "INSERT INTO refund_requests (transfer_id, reason, details, requested_cents, blocked_cents) "
            "VALUES (:t, :r, :d, :req, :b) RETURNING *"
        ),
        {"t": transfer_id, "r": reason, "d": details, "req": remaining, "b": to_block},
    ).mappings().one()
    view = refund_view(r)
    audit.append(conn, "REFUND_REQUESTED", {**view, "payee_account_id": payee["id"],
                                            "payer_account_id": t["from_account_id"]})
    return 201, view


def _lock_open_refund(conn: Connection, refund_id: int) -> dict:
    r = conn.execute(text("SELECT * FROM refund_requests WHERE id = :id FOR UPDATE"), {"id": refund_id}).mappings().first()
    if r is None:
        raise BusinessError(404, "REFUND_NOT_FOUND", "Solicitação de devolução não encontrada.")
    if r["status"] != "OPEN":
        raise BusinessError(409, "REFUND_ALREADY_DECIDED", f"Solicitação já está {r['status']}.")
    return dict(r)


def approve_refund(conn: Connection, *, refund_id: int, analyst: str) -> tuple[int, dict]:
    """Passo 2a: analista aprova. O dinheiro bloqueado volta para quem pagou por um
    NOVO lançamento (estorno). O lançamento original nunca é alterado."""
    r = _lock_open_refund(conn, refund_id)
    t = conn.execute(text("SELECT * FROM transfers WHERE id = :id FOR UPDATE"), {"id": r["transfer_id"]}).mappings().one()
    refund_transfer_id = None
    amount = r["blocked_cents"]
    if amount > 0:
        accounts = _lock_accounts(conn, t["from_account_id"], t["to_account_id"])
        refund = _post_double_entry(
            conn, kind="REFUND", payer=accounts[t["to_account_id"]], payee=accounts[t["from_account_id"]],
            amount=amount, description=f"Devolução MED #{refund_id} ({r['reason']})",
            reverses_transfer_id=t["id"], from_blocked=True,
        )
        refund_transfer_id = refund["id"]
        conn.execute(text("UPDATE transfers SET refunded_cents = refunded_cents + :a WHERE id = :id"),
                     {"a": amount, "id": t["id"]})
    updated = conn.execute(
        text(
            "UPDATE refund_requests SET status = 'APPROVED', refunded_cents = :a, refund_transfer_id = :rt, "
            "analyst = :an, decided_at = now() WHERE id = :id RETURNING *"
        ),
        {"a": amount, "rt": refund_transfer_id, "an": analyst, "id": refund_id},
    ).mappings().one()
    view = refund_view(updated)
    audit.append(conn, "REFUND_APPROVED", view)
    return 200, view


def reject_refund(conn: Connection, *, refund_id: int, analyst: str) -> tuple[int, dict]:
    """Passo 2b: analista rejeita. O bloqueio cautelar é liberado."""
    r = _lock_open_refund(conn, refund_id)
    t = conn.execute(text("SELECT to_account_id FROM transfers WHERE id = :id"), {"id": r["transfer_id"]}).one()
    if r["blocked_cents"]:
        _lock_accounts(conn, t.to_account_id)
        conn.execute(text("UPDATE accounts SET blocked_cents = blocked_cents - :b WHERE id = :id"),
                     {"b": r["blocked_cents"], "id": t.to_account_id})
    updated = conn.execute(
        text("UPDATE refund_requests SET status = 'REJECTED', analyst = :an, decided_at = now() "
             "WHERE id = :id RETURNING *"),
        {"an": analyst, "id": refund_id},
    ).mappings().one()
    view = refund_view(updated)
    audit.append(conn, "REFUND_REJECTED", view)
    return 200, view


def seed(conn: Connection, n: int) -> None:
    """Cria contas de demonstração se o banco estiver vazio.
    O advisory lock impede que vários workers do uvicorn semeiem ao mesmo tempo."""
    conn.execute(text("SELECT pg_advisory_xact_lock(4243)"))
    if conn.execute(text("SELECT count(*) FROM accounts")).scalar():
        return
    named = [("Alice", "alice@pix.dev"), ("Bob", "bob@pix.dev"), ("Carol", "carol@pix.dev"),
             ("Dave", "dave@pix.dev"), ("Golpista", "laranja@pix.dev")]
    rows = [{"o": o, "k": k, "b": 1_000_000} for o, k in named]
    rows += [{"o": f"Cliente {i:03d}", "k": f"cliente{i:03d}@pix.dev", "b": 10_000_000} for i in range(n)]
    conn.execute(text("INSERT INTO accounts (owner_name, pix_key, balance_cents) VALUES (:o, :k, :b)"), rows)
    audit.append(conn, "SEED", {"accounts": len(rows),
                                "total_cents": sum(r["b"] for r in rows)})
