---
title: "Como garantir que um Pix nunca seja enviado duas vezes (e como desfazer quando ele vai para a pessoa errada)"
date: 2026-12-01
tags: [python, fastapi, postgres, aws, pagamentos, idempotencia, seguranca]
cover: docs/img/dashboard.png
---

Você aperta "Pagar", o app fica girando e a tela trava. Você aperta de novo. Saiu um Pix ou saíram dois?

Essa pergunta parece boba, mas é um dos problemas mais clássicos de sistemas de pagamento. Resolvi construir um projeto do zero para entender de verdade como ele é resolvido, e acabei indo além: devolução de dinheiro enviado por engano, trilha de auditoria à prova de adulteração, infraestrutura na AWS sem nenhuma porta SSH aberta e um "agente Oráculo" que vigia tudo.

O código está no GitHub: **[pix-idempotente](https://github.com/edermendes2016/pix-idempotente)**. Neste post eu conto as decisões e o que aprendi.

## 1. O problema: a rede mente

Entre o seu celular e o banco, uma requisição pode:

- chegar, ser processada, e a **resposta** se perder no caminho;
- ser reenviada automaticamente pela biblioteca HTTP;
- ser disparada duas vezes por um clique duplo.

Do lado do servidor, isso tudo parece igual: "chegou um pedido de Pix". Se o servidor simplesmente obedece, o cliente paga duas vezes.

## 2. A solução: Idempotency-Key

A ideia é simples: o cliente gera um identificador único para a **intenção** de pagar (um UUID) e manda no header `Idempotency-Key`. Se o mesmo identificador chegar de novo, o servidor não faz nada novo: devolve a resposta que já deu.

O detalhe que separa uma implementação de brinquedo de uma confiável é **onde** e **quando** essa chave é gravada. Minha primeira ideia foi usar o Redis (`SETNX`). Funciona no caminho feliz, mas pense no que acontece se o servidor cair depois de gravar a chave no Redis e antes de mover o dinheiro no banco: a chave diz "já processei", o dinheiro diz "não".

A solução que adotei foi gravar a chave **no Postgres, na mesma transação** que move o dinheiro:

```sql
BEGIN;
INSERT INTO idempotency_keys (client_id, key, request_hash, ...)
  ON CONFLICT (client_id, key) DO NOTHING RETURNING key;
-- se inseriu: trava contas, debita, credita, grava ledger e auditoria
-- grava a resposta na linha da chave
COMMIT;
```

Ou tudo acontece, ou nada acontece. E tem um bônus: se duas requisições com a mesma chave chegam **ao mesmo tempo**, o índice único faz a segunda esperar a primeira terminar. Não precisei escrever nenhum lock na mão. Tenho um teste que dispara 30 requisições idênticas em paralelo e confere que exatamente uma moveu dinheiro.

Mais dois cuidados:

- **Guardo o hash do corpo.** Se alguém reusar a chave com outro valor (bug no app ou tentativa de fraude), recebe `422`.
- **Erros também são idempotentes.** Se o primeiro pedido falhou por saldo insuficiente, a retentativa recebe o mesmo erro, mesmo que o saldo tenha mudado depois. Senão, a mesma "intenção" teria dois resultados diferentes.

## 3. Colocando pressão: 850 requisições por segundo

Testar idempotência com um cliente bem-comportado não prova nada. Escrevi um teste de carga com Locust que imita usuários reais e problemáticos: reenvio após timeout, rajadas de cinco cliques iguais, apps que reusam a chave errada, pedidos de devolução.

Em 45 segundos com 200 usuários simulados: **38 mil requisições**, 2 mil retentativas absorvidas, 121 reusos de chave recusados, e no final um script confere que a soma de todos os saldos é **exatamente** a mesma do início, centavo por centavo.

Esse teste encontrou dois bugs reais que os testes unitários não pegaram: uma corrida na criação das contas iniciais quando vários processos sobem juntos, e um pool de conexões maior do que o Postgres aceitava. É para isso que teste de carga serve.

## 4. Mandei para a pessoa errada. E agora?

No Pix real existe o MED (Mecanismo Especial de Devolução). Implementei uma versão simplificada:

1. **Pedido:** o valor disponível na conta de quem recebeu é **bloqueado** cautelarmente.
2. **Análise:** um analista aprova ou rejeita.
3. **Aprovado:** o dinheiro volta como um **novo lançamento** (`REFUND`). O lançamento original nunca é editado nem apagado.
4. **Rejeitado:** o bloqueio é liberado.

A regra de ouro de sistemas financeiros: **você não apaga o passado, você registra uma correção**. Para garantir isso, o banco tem um trigger que proíbe `UPDATE` e `DELETE` no ledger. Nem eu, com acesso direto ao banco, consigo alterar um lançamento sem desligar o trigger.

## 5. E se alguém desligar o trigger?

Aí entra a trilha de auditoria encadeada. Cada evento guarda o hash do anterior:

```
hash_n = SHA3-256(hash_(n-1) | tipo | JSON do evento)
```

Se alguém alterar um evento antigo, todos os hashes seguintes deixam de bater. Tenho um teste que simula exatamente isso: um "insider" desliga o trigger, muda o valor de um Pix antigo, liga de novo. O endpoint `/v1/audit/verify` aponta o registro adulterado na hora.

## 6. "Criptografia que nem computador quântico quebra"?

Essa era uma ideia minha no começo, e vale ser honesto: não existe garantia absoluta. O que existe é saber **o que** um computador quântico ameaça:

- **Hashes e AES-256 aguentam bem.** O ataque quântico conhecido (Grover) só reduz a segurança pela metade, e 128 bits efetivos continua inviável. Por isso a cadeia usa SHA3-256.
- **RSA e curvas elípticas não aguentam** (algoritmo de Shor). Por isso, na AWS, o load balancer usa uma política TLS com troca de chaves **híbrida pós-quântica** (X25519 + ML-KEM), e as assinaturas da auditoria usam **ML-DSA** via AWS KMS, ambos padronizados pelo NIST.

## 7. Nenhuma porta aberta, nenhuma chave SSH

O jeito tradicional de acessar um servidor é abrir a porta 22 e distribuir chaves SSH. Isso cria problemas: a porta fica exposta, as chaves vazam, ninguém lembra de removê-las quando alguém sai da equipe.

Na infraestrutura (Terraform) deste projeto:

- os containers rodam no **ECS Fargate** em subnets privadas, **sem IP público e sem rota para a internet**;
- a comunicação com serviços da AWS é feita por **VPC endpoints**;
- a única coisa exposta é o load balancer, na porta **443**, atrás de um **WAF**;
- para entrar num container, usa-se `aws ecs execute-command`, que passa pelo **SSM Session Manager**: permissão via IAM, sessão criptografada e gravada.

Não existe porta 22 em nenhum security group. Não existe chave SSH no projeto.

## 8. O Oráculo

A última peça é um agente que observa tudo, inspirado no Oráculo de Matrix: ele não controla nada, ele **vê** e **aconselha**.

Ele lê a trilha de auditoria e aplica regras: conta enviando Pix rápido demais, cliente reusando chaves, conta recebendo vários pedidos de devolução (perfil clássico de "conta laranja").

A decisão mais importante foi separar dois tipos de ação:

- **reversíveis** (limitar uma conta a 2 Pix por segundo por um minuto): o Oráculo aplica sozinho, e expira sozinho;
- **destrutivas** (bloquear uma conta): o Oráculo só **propõe**. Um humano clica em "Aprovar bloqueio", e essa decisão também vai para a auditoria.

Durante o teste de carga, ele identificou e limitou automaticamente as 50 contas que estavam disparando rápido demais, e deixou 50 suspeitas de conta laranja esperando decisão humana.

## O que eu aprendi

1. Idempotência não é um `if` antes de processar: é sobre **onde está a fronteira da transação**.
2. Dinheiro se guarda em centavos inteiros e nunca se apaga: se corrige com um novo lançamento.
3. Teste de carga encontra bugs que teste unitário não encontra.
4. Segurança boa é a que **remove** coisas: portas, chaves, acessos permanentes.
5. Automação para o que é reversível; humano para o que não é.

## Próximos passos

Quero simular a chamada ao SPI do Banco Central (que não pode participar da transação do banco), o que exige transformar a idempotência numa máquina de estados com reconciliação. Esse é assunto para o próximo post.

O código completo, com instruções para rodar com um único `docker compose up`, está em **[github.com/edermendes2016/pix-idempotente](https://github.com/edermendes2016/pix-idempotente)**.
