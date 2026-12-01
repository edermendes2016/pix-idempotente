# Oráculo

## O Oráculo

Inspirado no Oráculo de Matrix: ele não controla o sistema, ele **vê** o que está para acontecer e aconselha. Quem decide é um humano.

Ele lê a trilha de auditoria como um *outbox transacional* (cursor, alertas e registro de auditoria no mesmo commit, então cada evento gera alertas exatamente uma vez) e aplica regras em janelas deslizantes:

| Regra | Dispara quando | Ação |
|---|---|---|
| `VELOCITY` | conta envia mais de 30 Pix em 10 s | **THROTTLE** automático (2/s por 60 s, expira sozinho) |
| `REJECTION_BURST` | 10 recusas por saldo em 1 min (sondagem) | THROTTLE automático |
| `RETRY_STORM` | cliente faz mais de 100 retentativas em 10 s | Alerta informativo (a idempotência absorveu, mas o backoff do cliente está errado) |
| `IDEMPOTENCY_KEY_REUSE` | chave reutilizada com outro payload | WARN; a partir de 3x em 1 min vira CRITICAL e **propõe bloqueio** |
| `MULE_SUSPECT` | mesma conta recebe 2+ pedidos de devolução em 24 h | **Propõe bloqueio** (perfil de conta laranja) |
| `LARGE_AMOUNT` | Pix acima de R$ 5.000 | Informativo |

Ações reversíveis (limitar velocidade) ele aplica sozinho, com prazo de validade. Ações destrutivas (bloquear conta) ficam `PENDING_APPROVAL` até alguém clicar em "Aprovar bloqueio", e essa decisão também entra na trilha de auditoria.

![Oráculo](docs/img/oraculo.png)

As regras são funções puras com testes unitários ([`backend/app/oracle/rules.py`](backend/app/oracle/rules.py)). Próximo passo opcional: um LLM que lê os alertas e escreve um resumo para o analista, **sem** poder executar ações.

