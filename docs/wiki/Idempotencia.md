# Idempotência

## Como a idempotência funciona

```mermaid
sequenceDiagram
    participant C as Cliente
    participant API
    participant DB as Postgres
    C->>API: POST /v1/pix/transfers<br/>Idempotency-Key: abc
    API->>DB: BEGIN
    API->>DB: INSERT idempotency_keys (abc) ON CONFLICT DO NOTHING
    alt chave nova
        API->>DB: SELECT contas FOR UPDATE (ordem por id)
        API->>DB: UPDATE saldos + INSERT ledger (D e C)
        API->>DB: INSERT audit_log (hash encadeado)
        API->>DB: UPDATE idempotency_keys SET resposta
        API->>DB: COMMIT
        API-->>C: 201 + Idempotent-Replayed: false
    else chave já usada, mesmo payload
        API->>DB: SELECT resposta guardada
        API-->>C: mesma resposta + Idempotent-Replayed: true
    else chave já usada, outro payload
        API-->>C: 422 IDEMPOTENCY_KEY_REUSED
    end
```

Pontos que fazem diferença:

1. **Chave e dinheiro no mesmo commit.** Não existe o estado "dinheiro saiu, mas não guardei a resposta" (nem o contrário). Se algo explode no meio, o rollback desfaz os dois e a retentativa é segura.
2. **Concorrência resolvida pelo banco.** Se duas requisições com a mesma chave chegam juntas, o `INSERT ... ON CONFLICT` da segunda espera a primeira terminar. O teste `test_concurrent_duplicates_create_exactly_one_transfer` dispara 30 em paralelo e confere que só uma move dinheiro.
3. **Erros de negócio também são idempotentes.** "Saldo insuficiente" fica guardado: a retentativa recebe o mesmo 422, mesmo que o saldo tenha mudado depois. Um savepoint garante que o erro desfaz só a operação, não a chave.
4. **O hash do corpo é comparado.** Reutilizar a chave com outro valor é recusado e vira evento de auditoria, que o Oráculo observa.
5. **Escopo por cliente.** A chave é única por `(X-Client-Id, Idempotency-Key)`.
6. **Deadlock evitado** travando contas sempre em ordem crescente de id.

> **Limite honesto:** aqui toda a operação cabe numa transação do Postgres. No Pix de verdade existe uma chamada externa (o SPI do Banco Central) no meio, que não pode participar da transação. Aí a idempotência vira uma máquina de estados (`PENDING → SENT → CONFIRMED/FAILED`) com reconciliação. Esse é o próximo passo natural do projeto.

