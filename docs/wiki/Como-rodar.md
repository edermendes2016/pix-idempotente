# Como rodar, testes e carga

## Rodando em um comando

Pré-requisito: Docker com Compose v2.

```bash
git clone https://github.com/edermendes2016/pix-idempotente.git
cd pix-idempotente
docker compose up --build
```

- Painel: http://localhost:8080
- API e contratos (OpenAPI/Swagger): http://localhost:8000/docs
- Logs do Oráculo: `docker compose logs -f oracle`

O banco sobe com 5 personagens (Alice, Bob, Carol, Dave e a conta "Golpista") e 50 contas de carga.

### Testes

```bash
make test          # 27 testes de integração contra Postgres e Redis reais
```

Ou sem Docker, com Postgres e Redis locais: `cd backend && pip install -r requirements-dev.txt && pytest -q`.

### Teste de carga

```bash
docker compose --profile load up locust   # UI em http://localhost:8089
make load                                 # 1 min headless com 200 usuários + checagem de invariantes
```

O gerador de carga ([`loadtest/locustfile.py`](loadtest/locustfile.py)) imita clientes reais e mal-comportados: retentativas após timeout, rajadas de 5 requisições idênticas simultâneas, chaves reutilizadas com outro valor e pedidos de devolução.

Resultado numa VM de desenvolvimento (4 workers uvicorn, 200 usuários, 45 s):

| Métrica | Valor |
|---|---|
| Requisições | 38.113 (~850 req/s) |
| Falhas | 0,01% (2 conexões do próprio Locust) |
| Retentativas absorvidas pela idempotência | 2.012 |
| Chaves reutilizadas com payload diferente | 121 (todas recusadas) |
| Soma dos saldos antes = depois | ✅ R$ 5.050.000,00 |
| Ledger débitos = créditos | ✅ |
| Cadeia de auditoria (7.447 eventos) | ✅ íntegra |
| Oráculo | 50 contas limitadas por velocidade, 50 suspeitas de conta laranja aguardando humano |

`scripts/check_invariants.py` falha o build se um único centavo for criado ou perdido.


## Estrutura

```
.
├── backend/                 FastAPI + Oráculo (mesma imagem)
│   ├── app/
│   │   ├── main.py          rotas e contratos HTTP
│   │   ├── idempotency.py   o coração do projeto
│   │   ├── services.py      Pix, ledger de dupla entrada, MED
│   │   ├── audit.py         cadeia SHA3-256 + assinatura
│   │   ├── guard.py         rate limit e throttle (Redis)
│   │   ├── security.py      assinatura de requisições
│   │   ├── schema.sql       tabelas, constraints e triggers de imutabilidade
│   │   └── oracle/          regras e worker do Oráculo
│   └── tests/               27 testes de integração
├── frontend/                React 19 + Vite (painel)
├── loadtest/                Locust: carga com retentativas e duplicatas
├── infra/terraform/         esboço AWS: VPC sem NAT, ECS Fargate, RDS, WAF, KMS, SSM
├── scripts/                 checagem de invariantes
├── docs/                    imagens e rascunho do post
└── docker-compose.yml
```

