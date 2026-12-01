# Roadmap

## Roadmap

- [x] **Etapa 1:** API + Postgres + Redis + testes de idempotência
- [x] **Etapa 2:** ledger imutável, devolução estilo MED, trilha de auditoria encadeada
- [x] **Etapa 3:** Oráculo com regras, throttle automático e bloqueio com aprovação humana
- [x] **Etapa 4:** painel React, teste de carga, CI
- [x] **Etapa 5:** esboço Terraform sem portas abertas
- [ ] Máquina de estados para chamada externa simulada (SPI) com reconciliação
- [ ] Assinatura da auditoria com ML-DSA via KMS também no código (hoje só na infra)
- [ ] Cadeias de auditoria particionadas + âncora periódica (Merkle root) para escalar
- [ ] Autenticação real (OAuth2 / mTLS por cliente) e autorização por conta
- [ ] Oráculo com resumo em linguagem natural por LLM (somente leitura)
- [ ] Deploy real com GitHub Actions + OIDC (sem chaves de acesso da AWS no repositório)

> ⚠️ Projeto educacional. Não é um sistema do Banco Central nem de nenhuma instituição, e não deve processar dinheiro real.

---

