"""Configuração via variáveis de ambiente (12-factor). Nada de segredo no código."""
import os
from dataclasses import dataclass, field


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _database_url() -> str:
    """Local: DATABASE_URL. Na AWS: DB_HOST + DB_PASSWORD injetados pelo ECS a partir
    do Secrets Manager (a senha nunca aparece em variável de ambiente do Terraform)."""
    if host := os.environ.get("DB_HOST"):
        from urllib.parse import quote

        user, name = _env("DB_USER", "pix"), _env("DB_NAME", "pix")
        password = quote(os.environ["DB_PASSWORD"], safe="")
        return f"postgresql+psycopg://{user}:{password}@{host}:5432/{name}?sslmode=require"
    return _env("DATABASE_URL", "postgresql+psycopg://pix:pix@localhost:5432/pix")


@dataclass(frozen=True)
class Settings:
    database_url: str = field(default_factory=_database_url)
    redis_url: str = field(default_factory=lambda: _env("REDIS_URL", "redis://localhost:6379/0"))
    # Chave usada para assinar (HMAC-SHA3-256) cada registro da trilha de auditoria.
    # Em produção vem do AWS Secrets Manager / KMS. O default só serve para dev local.
    audit_signing_key: str = field(default_factory=lambda: _env("AUDIT_SIGNING_KEY", "dev-only-audit-key"))
    # Se definido, toda requisição de escrita precisa do header X-Signature (HMAC do corpo).
    request_signing_key: str = field(default_factory=lambda: _env("REQUEST_SIGNING_KEY", ""))
    # Limite global de requisições por cliente por segundo (Redis, janela fixa).
    rate_limit_per_second: int = field(default_factory=lambda: int(_env("RATE_LIMIT_PER_SECOND", "1000")))
    # Conexões por processo. Regra: workers x (pool + overflow) < max_connections do Postgres.
    db_pool_size: int = field(default_factory=lambda: int(_env("DB_POOL_SIZE", "10")))
    db_max_overflow: int = field(default_factory=lambda: int(_env("DB_MAX_OVERFLOW", "5")))
    seed_accounts: int = field(default_factory=lambda: int(_env("SEED_ACCOUNTS", "50")))
    max_transfer_cents: int = field(default_factory=lambda: int(_env("MAX_TRANSFER_CENTS", "10000000")))


settings = Settings()
