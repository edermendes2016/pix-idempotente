.PHONY: up down test load check logs

up:        ## sobe API, Oráculo, painel, Postgres e Redis
	docker compose up --build -d
	@echo "Painel: http://localhost:8080   API: http://localhost:8000/docs"

down:
	docker compose down -v

test:      ## roda os testes de integração contra Postgres/Redis do compose
	docker compose up -d postgres redis
	docker compose run --rm --user root -e DATABASE_URL=postgresql+psycopg://pix:pix-dev-only@postgres:5432/pix_test \
	  -e REDIS_URL=redis://redis:6379/15 -v $(PWD)/backend:/app --entrypoint sh api \
	  -c "pip install -q -r requirements-dev.txt && pytest -q"

load:      ## 1 minuto de carga headless com 200 usuários, depois confere invariantes
	docker compose --profile load run --rm locust -f /mnt/locust/locustfile.py --host http://api:8000 \
	  --headless -u 200 -r 50 -t 1m
	python3 scripts/check_invariants.py

logs:
	docker compose logs -f oracle
