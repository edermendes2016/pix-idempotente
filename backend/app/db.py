"""Conexão com o Postgres e criação do esquema."""
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection

from .config import settings

engine = create_engine(
    settings.database_url,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_timeout=10,
    pool_pre_ping=True,
)

SCHEMA_LOCK_ID = 4242


def init_schema() -> None:
    sql = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
    with engine.begin() as conn:
        # Evita corrida quando API e Oráculo sobem ao mesmo tempo.
        conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": SCHEMA_LOCK_ID})
        # Executa o script direto no driver (sem parsing de placeholders do SQLAlchemy).
        conn.connection.driver_connection.execute(sql)


@contextmanager
def transaction() -> Iterator[Connection]:
    """Uma transação READ COMMITTED; commit no sucesso, rollback em exceção."""
    with engine.begin() as conn:
        yield conn
