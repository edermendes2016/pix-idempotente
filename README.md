# Pix Idempotente

Projeto de portfólio: um sistema estilo Pix em que retentativas não duplicam dinheiro, erros podem ser devolvidos (estilo MED) e toda movimentação fica numa trilha auditável. Tem um agente, o Oráculo, que observa o tráfego e propõe ações para um humano aprovar.

**Stack:** Python 3.13 · FastAPI · Postgres · Redis · React · Docker · Terraform (AWS)

## Rodar

```bash
docker compose up --build
```

- Painel: http://localhost:8080
- API (OpenAPI): http://localhost:8000/docs

## Testes

```bash
make test
```

## Wiki

Arquitetura, decisões técnicas, detalhes de idempotência, devolução, Oráculo e teste de carga estão na [wiki](../../wiki).

## Post

A história por trás do projeto está no blog: [Um Pix que não duplica](https://edermendes2016.github.io/portfolio/blog/posts/pix-idempotente.html).

## Licença

[MIT](LICENSE)
