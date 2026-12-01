-- Esquema do Pix idempotente. Valores SEMPRE em centavos (BIGINT), nunca float.

CREATE TABLE IF NOT EXISTS accounts (
    id            BIGSERIAL PRIMARY KEY,
    owner_name    TEXT        NOT NULL,
    pix_key       TEXT        NOT NULL UNIQUE,
    balance_cents BIGINT      NOT NULL DEFAULT 0,
    -- valor bloqueado cautelarmente (ex.: durante uma análise de MED)
    blocked_cents BIGINT      NOT NULL DEFAULT 0,
    status        TEXT        NOT NULL DEFAULT 'ACTIVE',  -- ACTIVE | BLOCKED
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT balance_non_negative CHECK (balance_cents >= 0),
    CONSTRAINT blocked_within_balance CHECK (blocked_cents >= 0 AND blocked_cents <= balance_cents)
);

CREATE TABLE IF NOT EXISTS transfers (
    id                  BIGSERIAL PRIMARY KEY,
    end_to_end_id       TEXT        NOT NULL UNIQUE,
    kind                TEXT        NOT NULL,        -- PIX | REFUND
    from_account_id     BIGINT      NOT NULL REFERENCES accounts(id),
    to_account_id       BIGINT      NOT NULL REFERENCES accounts(id),
    amount_cents        BIGINT      NOT NULL CHECK (amount_cents > 0),
    description         TEXT,
    reverses_transfer_id BIGINT     REFERENCES transfers(id),
    refunded_cents      BIGINT      NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT distinct_accounts CHECK (from_account_id <> to_account_id)
);

-- Ledger de dupla entrada: cada transferência gera exatamente 1 débito e 1 crédito.
-- É append-only: UPDATE e DELETE são proibidos por trigger.
CREATE TABLE IF NOT EXISTS ledger_entries (
    id                  BIGSERIAL PRIMARY KEY,
    transfer_id         BIGINT      NOT NULL REFERENCES transfers(id),
    account_id          BIGINT      NOT NULL REFERENCES accounts(id),
    direction           CHAR(1)     NOT NULL CHECK (direction IN ('D', 'C')),
    amount_cents        BIGINT      NOT NULL CHECK (amount_cents > 0),
    balance_after_cents BIGINT      NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ledger_account_idx ON ledger_entries (account_id, id);

-- Chaves de idempotência: (client_id, key) é único. Guardamos o hash do corpo
-- para detectar reutilização da mesma chave com payload diferente, e a resposta
-- original para devolvê-la byte a byte nas retentativas.
CREATE TABLE IF NOT EXISTS idempotency_keys (
    client_id      TEXT        NOT NULL,
    key            TEXT        NOT NULL,
    request_hash   TEXT        NOT NULL,
    endpoint       TEXT        NOT NULL,
    response_code  INT         NOT NULL,
    response_body  JSONB       NOT NULL,
    replay_count   INT         NOT NULL DEFAULT 0,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, key)
);

-- Solicitações de devolução no estilo MED (Mecanismo Especial de Devolução).
CREATE TABLE IF NOT EXISTS refund_requests (
    id                 BIGSERIAL PRIMARY KEY,
    transfer_id        BIGINT      NOT NULL REFERENCES transfers(id),
    reason             TEXT        NOT NULL,       -- FRAUD | OPERATIONAL_ERROR | WRONG_RECIPIENT
    details            TEXT,
    requested_cents    BIGINT      NOT NULL,
    blocked_cents      BIGINT      NOT NULL DEFAULT 0,
    refunded_cents     BIGINT      NOT NULL DEFAULT 0,
    status             TEXT        NOT NULL DEFAULT 'OPEN',  -- OPEN | APPROVED | REJECTED
    refund_transfer_id BIGINT      REFERENCES transfers(id),
    analyst            TEXT,
    decided_at         TIMESTAMPTZ,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Só pode existir uma solicitação aberta por transferência.
CREATE UNIQUE INDEX IF NOT EXISTS one_open_refund_per_transfer
    ON refund_requests (transfer_id) WHERE status = 'OPEN';

-- Trilha de auditoria encadeada por hash (estilo blockchain, sem a blockchain):
-- hash_n = SHA3-256(prev_hash || JSON canônico do evento). Alterar qualquer
-- registro antigo quebra todos os hashes seguintes. Cada registro também é
-- assinado (HMAC-SHA3-256 local; ML-DSA via AWS KMS na nuvem).
-- O Oráculo lê esta tabela como um "outbox" transacional.
CREATE TABLE IF NOT EXISTS audit_log (
    seq        BIGSERIAL PRIMARY KEY,
    event_type TEXT        NOT NULL,
    payload    JSONB       NOT NULL,
    prev_hash  TEXT        NOT NULL,
    hash       TEXT        NOT NULL UNIQUE,
    signature  TEXT        NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Alertas e ações propostas pelo agente Oráculo.
CREATE TABLE IF NOT EXISTS oracle_alerts (
    id          BIGSERIAL PRIMARY KEY,
    rule        TEXT        NOT NULL,
    severity    TEXT        NOT NULL,          -- INFO | WARN | CRITICAL
    account_id  BIGINT,
    message     TEXT        NOT NULL,
    evidence    JSONB       NOT NULL DEFAULT '{}'::jsonb,
    -- ação sugerida: NONE | THROTTLE (automática, reversível) | BLOCK_ACCOUNT (precisa de humano)
    action      TEXT        NOT NULL DEFAULT 'NONE',
    action_status TEXT      NOT NULL DEFAULT 'NOT_REQUIRED', -- NOT_REQUIRED | AUTO_APPLIED | PENDING_APPROVAL | APPROVED | DISMISSED
    decided_by  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS oracle_alerts_created_idx ON oracle_alerts (id DESC);

CREATE TABLE IF NOT EXISTS oracle_cursor (
    id       INT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    last_seq BIGINT NOT NULL DEFAULT 0
);
INSERT INTO oracle_cursor (id, last_seq) VALUES (1, 0) ON CONFLICT DO NOTHING;

-- Imutabilidade: ledger e auditoria não aceitam UPDATE nem DELETE.
CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'tabela % é append-only: % não permitido', TG_TABLE_NAME, TG_OP;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS ledger_immutable ON ledger_entries;
CREATE TRIGGER ledger_immutable BEFORE UPDATE OR DELETE ON ledger_entries
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

DROP TRIGGER IF EXISTS audit_immutable ON audit_log;
CREATE TRIGGER audit_immutable BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
