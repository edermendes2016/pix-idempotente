# Devolução (MED), ledger e auditoria

## Devolução (estilo MED)

```mermaid
stateDiagram-v2
    [*] --> OPEN: pedido de devolução<br/>(bloqueio cautelar do valor disponível no recebedor)
    OPEN --> APPROVED: analista aprova<br/>(novo lançamento REFUND, original intocado)
    OPEN --> REJECTED: analista rejeita<br/>(bloqueio liberado)
    APPROVED --> [*]
    REJECTED --> [*]
```

- O lançamento original **nunca é alterado nem apagado**: o estorno é uma nova transferência `kind=REFUND` com `reverses_transfer_id`. Um trigger no Postgres impede `UPDATE`/`DELETE` em `ledger_entries` e `audit_log`.
- Se o recebedor já gastou parte do dinheiro, só o que está disponível é bloqueado e devolvido (devolução parcial); dá para abrir nova solicitação pelo restante.
- Aprovar duas vezes é impossível: a mesma chave devolve a mesma resposta e uma chave nova bate na máquina de estados (`409`).
- Prazo de 80 dias, como no MED.

## Legibilidade: contratos, ledger e auditoria

- **Contratos de API:** modelos Pydantic com `extra="forbid"` (campo desconhecido é erro, nada de surpresa) geram o OpenAPI em `/docs`. Valores são sempre inteiros em centavos.
- **Extrato legível:** `GET /v1/accounts/{id}/statement` monta o extrato a partir do ledger, com contraparte e saldo após cada lançamento.
- **Trilha de auditoria encadeada:** cada evento guarda `hash = SHA3-256(prev_hash | tipo | JSON canônico)` e uma assinatura. Alterar um evento antigo quebra todos os hashes seguintes. `GET /v1/audit/verify` recalcula a cadeia inteira; o teste `test_tampering_is_detected` desliga o trigger, adultera um valor e prova que a verificação pega.
- **Assinatura:** localmente HMAC-SHA3-256. Na AWS, a chave KMS `ML_DSA_65` (assinatura pós-quântica, FIPS 204) permite que qualquer auditor verifique com a chave pública, sem poder forjar.

## Criptografia e computação quântica (sem exagero)

Não existe "hash que nem computador quântico quebra" como garantia absoluta: segurança é sempre "inviável com o melhor ataque conhecido". O que sabemos hoje:

- **Hashes (SHA-256, SHA3-256)** e **cifras simétricas (AES-256)** resistem bem. O algoritmo de Grover só reduz a segurança efetiva pela metade (256 → ~128 bits), o que continua inviável. Por isso a cadeia de auditoria usa SHA3-256 e os dados em repouso usam AES-256 via KMS.
- **RSA e curvas elípticas** são o que um computador quântico grande quebraria (algoritmo de Shor). Daí a importância de:
  - **Troca de chaves TLS híbrida** (`X25519MLKEM768`): o ALB usa a política `ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09`. Mesmo que alguém grave o tráfego hoje para decifrar no futuro ("harvest now, decrypt later"), a parte ML-KEM protege.
  - **Assinaturas pós-quânticas** (ML-DSA) para os registros de auditoria, via AWS KMS.
- **Assinatura de requisições** (opcional, `REQUEST_SIGNING_KEY`): o cliente manda `X-Timestamp` e `X-Signature = HMAC-SHA3-256(timestamp.método.path.corpo)`. Protege contra adulteração e replay fora da janela de 5 minutos. Para clientes institucionais, mTLS no ALB/API Gateway.

