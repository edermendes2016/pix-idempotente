"""Simulação de alta demanda de Pix, com o comportamento feio de clientes reais.

Cenários (pesos entre parênteses):
- (10) Pix normal, chave nova.
- ( 4) "Timeout no celular": o cliente reenvia a MESMA requisição 1-3 vezes.
- ( 2) Rajada concorrente: 5 requisições idênticas disparadas ao mesmo tempo.
- ( 1) Cliente bugado/malicioso: reusa a chave com outro valor (espera 422).
- ( 1) Pede devolução (MED) de um Pix que acabou de enviar.

Rodar:  docker compose --profile load up locust  ->  http://localhost:8089
Ou headless: locust -f loadtest/locustfile.py --headless -u 200 -r 50 -t 1m --host http://localhost:8000
"""
import random
import uuid

import gevent
from locust import FastHttpUser, between, task

N_ACCOUNTS = 50          # SEED_ACCOUNTS da API
FIRST_CLIENT_ID = 6      # ids 1-5 são Alice, Bob, Carol, Dave e Golpista


def random_pix() -> dict:
    frm = random.randint(FIRST_CLIENT_ID, FIRST_CLIENT_ID + N_ACCOUNTS - 1)
    to = random.randint(0, N_ACCOUNTS - 1)
    if FIRST_CLIENT_ID + to == frm:
        to = (to + 1) % N_ACCOUNTS
    return {"from_account_id": frm, "to_pix_key": f"cliente{to:03d}@pix.dev",
            "amount_cents": random.randint(100, 50_000), "description": "carga"}


class PixClient(FastHttpUser):
    wait_time = between(0.05, 0.5)

    def on_start(self):
        self.client_id = f"locust-{uuid.uuid4().hex[:8]}"

    def _send(self, body: dict, key: str, name: str, ok=(201, 422, 429)):
        with self.client.post("/v1/pix/transfers", json=body, name=name, catch_response=True,
                              headers={"Idempotency-Key": key, "X-Client-Id": self.client_id}) as r:
            if r.status_code in ok:
                r.success()
            else:
                r.failure(f"{r.status_code} {(r.text or '')[:100]}")
            return r

    @task(10)
    def normal_pix(self):
        self._send(random_pix(), f"lc-{uuid.uuid4()}", "pix: novo")

    @task(4)
    def retry_after_timeout(self):
        body, key = random_pix(), f"lc-{uuid.uuid4()}"
        first = self._send(body, key, "pix: novo")
        for _ in range(random.randint(1, 3)):
            r = self._send(body, key, "pix: retentativa")
            if first.status_code == 201 and r.status_code == 201 and r.json() != first.json():
                r.failure("retentativa devolveu resposta diferente!")

    @task(2)
    def concurrent_duplicates(self):
        body, key = random_pix(), f"lc-{uuid.uuid4()}"
        # greenlets (não threads): o Locust roda sobre gevent
        gevent.joinall([gevent.spawn(self._send, body, key, "pix: rajada duplicada") for _ in range(5)])

    @task(1)
    def buggy_client_reuses_key(self):
        body, key = random_pix(), f"lc-{uuid.uuid4()}"
        self._send(body, key, "pix: novo")
        self._send({**body, "amount_cents": body["amount_cents"] + 1}, key, "pix: chave reutilizada")

    @task(1)
    def oops_wrong_recipient(self):
        r = self._send(random_pix(), f"lc-{uuid.uuid4()}", "pix: novo")
        if r.status_code == 201:
            self.client.post(f"/v1/pix/transfers/{r.json()['id']}/refund-requests",
                             json={"reason": "WRONG_RECIPIENT", "details": "carga"}, name="med: solicitar",
                             headers={"Idempotency-Key": f"lc-{uuid.uuid4()}", "X-Client-Id": self.client_id})
