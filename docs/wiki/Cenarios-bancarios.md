# Cenários bancários e como o mundo real já resolveu

Eu nunca trabalhei em banco, então cada cenário abaixo começa com uma pergunta de curiosidade e termina com a solução que já existe lá fora. A referência ao Matrix aparece quando ela combina com a ideia.

## 1. "O app reenviou e agora são dois Pix"

Como resolve: chave de idempotência gravada na mesma transação do débito. Os padrões parecidos existem em APIs de pagamento como a do Stripe, que usa o header `Idempotency-Key`.

Aqui no projeto: `backend/app/idempotency.py`.

Matrix: a repetição é como o déjà vu do Neo. A chave diz "isso já aconteceu" e o sistema só lembra, não refaz.

## 2. "Quem garante que o saldo fecha no fim do dia?"

Como resolve: partidas dobradas. A técnica tem mais de 500 anos e aparece no livro de Luca Pacioli (1494). Cada movimento tem um débito e um crédito de mesmo valor, então a soma total é sempre zero.

Aqui no projeto: tabela `ledger_entries` e a checagem `ledger_balanced` em `/v1/stats`.

Matrix: a Matrix só funciona enquanto as regras fecham. Quando não fecham, o Neo percebe o erro no código.

## 3. "Dinheiro enviado por engano: como desfazer?"

Como resolve: no Pix real, o MED. O projeto imita a ideia: bloqueio cautelar, análise e um estorno como lançamento novo. Nada é apagado.

Aqui no projeto: `services.request_refund` e `services.approve_refund`.

Matrix: a Matrix não apaga o passado, ela reescreve o presente. Aqui a gente faz o mesmo: registra uma correção em vez de editar a história.

## 4. "Como saber se alguém mexeu no histórico?"

Como resolve: cadeia de hash, o mesmo princípio de blockchain e de logs à prova de adulteração. Cada registro carrega o hash do anterior. Mudou um, quebra tudo depois.

Aqui no projeto: `backend/app/audit.py` e o teste `test_tampering_is_detected`.

Matrix: o Agente Smith é o exemplo de quem altera o sistema por dentro. A cadeia é o jeito de pegar isso.

## 5. "Como gravar a mudança e a mensagem sem perder uma delas?"

Como resolve: padrão outbox transacional. O evento é gravado na mesma transação da mudança, e um processo separado lê os eventos depois. Isso aparece em muitos sistemas que usam Kafka ou filas.

Aqui no projeto: o Oráculo lê `audit_log` com um cursor, e alertas e cursor avançam na mesma transação.

Matrix: o Oráculo é o único que "vê" o fluxo inteiro, como na Matrix.

## 6. "Quem decide quando uma conta é bloqueada?"

Como resolve: separação entre detecção automática e ação destrutiva. Sistemas antifraude costumam limitar automaticamente e deixar o bloqueio para análise humana, com o motivo registrado.

Aqui no projeto: `THROTTLE` é automático e expira sozinho. `BLOCK_ACCOUNT` fica como `PENDING_APPROVAL` até uma pessoa aprovar.

Matrix: a escolha da pílula vermelha ou azul. O Oráculo mostra o caminho, mas quem escolhe é a pessoa.

## 7. "Conciliação: como saber se o banco e a gente batem?"

Como resolve: reconciliação com o banco central ou com o parceiro. Isso exige máquina de estados, porque a chamada externa pode demorar ou falhar no meio.

Aqui no projeto: ainda não está implementado. Está no [Roadmap](Roadmap) como próximo passo.

Matrix: a gente ainda não sabe o que está do outro lado da porta. Conciliar é checar o outro lado.

## 8. "Dá para confiar em criptografia que dura para sempre?"

Como resolve: escolha de algoritmos com cuidado. Hashes e AES-256 aguentam bem. RSA e curvas elípticas precisam de substituição pós-quântica. Veja [Arquitetura](Arquitetura).

Matrix: nenhuma senha é eterna. Ninguém no filme acha que a Matrix é segura só porque é bonita.
