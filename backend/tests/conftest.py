import os
import uuid

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://pix:pix@localhost:5432/pix_test")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
os.environ.setdefault("SEED_ACCOUNTS", "10")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import guard, services  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import init_schema, transaction  # noqa: E402
from app.main import app  # noqa: E402

TABLES = "oracle_alerts, audit_log, refund_requests, ledger_entries, transfers, idempotency_keys, accounts"


@pytest.fixture(scope="session", autouse=True)
def _schema():
    init_schema()


@pytest.fixture(autouse=True)
def clean_db():
    with transaction() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
        conn.execute(text("UPDATE oracle_cursor SET last_seq = 0"))
        services.seed(conn, settings.seed_accounts)
    guard.redis_client().flushdb()
    yield


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def new_key() -> str:
    return f"test-{uuid.uuid4()}"


def balance(client, account_id: int) -> int:
    accounts = {a["id"]: a for a in client.get("/v1/accounts?limit=500").json()}
    return accounts[account_id]["balance_cents"]


def pix(client, key: str, amount: int = 1000, frm: int = 1, to: str = "bob@pix.dev", client_id: str = "app-alice"):
    return client.post(
        "/v1/pix/transfers",
        json={"from_account_id": frm, "to_pix_key": to, "amount_cents": amount, "description": "teste"},
        headers={"Idempotency-Key": key, "X-Client-Id": client_id},
    )
