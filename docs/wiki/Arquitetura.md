# Arquitetura e decisões

## Arquitetura

### Local (docker-compose)

```mermaid
flowchart LR
    U[Navegador] -->|:8080| W[web<br/>React + nginx]
    W -->|/api| A[api<br/>FastAPI x4 workers]
    L[locust<br/>gerador de carga] -->|HTTP| A
    A -->|transação única:<br/>chave + ledger + auditoria| P[(Postgres)]
    A -->|rate limit /<br/>throttle| R[(Redis)]
    O[oracle<br/>worker] -->|lê audit_log<br/>como outbox| P
    O -->|THROTTLE<br/>automático| R
    O -->|propõe BLOCK<br/>para humano| P
```

### AWS (esboço em [`infra/terraform`](infra/terraform))

```mermaid
flowchart TB
    Internet((Internet)) -->|443 apenas<br/>TLS 1.3 + ML-KEM híbrido| WAF[AWS WAF<br/>regras gerenciadas + rate limit]
    WAF --> ALB[Application Load Balancer<br/>subnets públicas]
    subgraph VPC[VPC sem NAT]
      subgraph Priv[Subnets privadas, sem rota para a internet]
        API[ECS Fargate: api]
        WEB[ECS Fargate: web]
        ORA[ECS Fargate: oracle]
        RDS[(RDS Postgres<br/>KMS + force_ssl)]
        RED[(ElastiCache Redis<br/>TLS + KMS)]
        VPCE[VPC endpoints:<br/>ECR, Logs, Secrets Manager,<br/>KMS, SSM, ssmmessages]
      end
    end
    ALB --> API & WEB
    API & ORA --> RDS & RED
    API & ORA -.-> VPCE
    Dev[Pessoa da equipe] -->|aws ecs execute-command<br/>IAM + sessão gravada| SSM[SSM Session Manager]
    SSM -.-> VPCE
    KMS[KMS: AES-256 em repouso<br/>ML-DSA para assinar auditoria] -.-> VPCE
```

**Não existe porta 22 em lugar nenhum.** Nenhum security group libera SSH, não há bastion e nenhuma tarefa tem IP público. Para inspecionar um container em produção usa-se `aws ecs execute-command`, que passa pelo SSM: a permissão é dada por IAM (e pode exigir MFA), a sessão é criptografada com KMS e gravada no CloudWatch. Não há chave SSH para vazar, rotacionar ou esquecer no notebook de alguém.

## Decisões técnicas

| Decisão | Alternativa descartada | Por quê |
|---|---|---|
| Postgres como fonte da verdade da idempotência | Redis `SETNX` | Redis não participa da transação do dinheiro; uma queda entre "gravar chave" e "mover dinheiro" deixa estado inconsistente |
| SQL explícito (SQLAlchemy Core + `text`) | ORM | Em código financeiro, quero ver cada `FOR UPDATE` e cada `UPDATE` |
| Centavos em `BIGINT` | `float`/`NUMERIC` | Sem erro de arredondamento, aritmética exata e rápida |
| Saldo materializado + ledger | Só ledger (saldo = soma) | Saldo O(1) com `CHECK (balance >= 0)`; o ledger guarda `balance_after` para auditoria |
| Advisory lock só no fim da transação para a cadeia de hash | Cadeia por conta | Simples e ordenado por commit. Custo: serializa o trecho final; para escalar, cadeias por partição (ver roadmap) |
| Redis fail-open | Fail-closed | Se o Redis cair, perdemos só rate limit por alguns segundos; consistência do dinheiro continua no Postgres |
| Sem NAT Gateway na AWS | NAT | Menos custo e menos superfície: as tarefas só falam com a AWS via VPC endpoints |

