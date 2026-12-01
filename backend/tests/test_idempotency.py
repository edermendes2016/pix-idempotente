from concurrent.futures import ThreadPoolExecutor

from .conftest import balance, new_key, pix


def test_retry_with_same_key_moves_money_once(client):
    key = new_key()
    before_alice, before_bob = balance(client, 1), balance(client, 2)

    first = pix(client, key, amount=2500)
    second = pix(client, key, amount=2500)
    third = pix(client, key, amount=2500)

    assert first.status_code == 201
    assert first.headers["Idempotent-Replayed"] == "false"
    assert second.status_code == third.status_code == 201
    assert second.headers["Idempotent-Replayed"] == "true"
    assert first.json() == second.json() == third.json()  # mesma resposta, mesmo end_to_end_id
    assert balance(client, 1) == before_alice - 2500
    assert balance(client, 2) == before_bob + 2500
    assert client.get("/v1/stats").json()["transfers"] == 1


def test_different_keys_are_different_payments(client):
    assert pix(client, new_key()).status_code == 201
    assert pix(client, new_key()).status_code == 201
    assert client.get("/v1/stats").json()["transfers"] == 2


def test_same_key_different_payload_is_rejected(client):
    key = new_key()
    assert pix(client, key, amount=1000).status_code == 201
    conflict = pix(client, key, amount=9999)
    assert conflict.status_code == 422
    assert conflict.json()["error"] == "IDEMPOTENCY_KEY_REUSED"
    assert client.get("/v1/stats").json()["transfers"] == 1


def test_keys_are_scoped_per_client(client):
    key = new_key()
    assert pix(client, key, client_id="app-a").headers["Idempotent-Replayed"] == "false"
    assert pix(client, key, client_id="app-b").headers["Idempotent-Replayed"] == "false"
    assert client.get("/v1/stats").json()["transfers"] == 2


def test_business_errors_are_also_replayed(client):
    key = new_key()
    first = pix(client, key, amount=999_999_999)  # acima do limite por transação
    again = pix(client, key, amount=999_999_999)
    assert first.status_code == again.status_code == 422
    assert first.json() == again.json()
    assert again.headers["Idempotent-Replayed"] == "true"


def test_insufficient_funds_does_not_move_money(client):
    key = new_key()
    before = balance(client, 1)
    resp = pix(client, key, amount=before + 1)
    assert resp.status_code == 422
    assert resp.json()["error"] == "INSUFFICIENT_FUNDS"
    assert balance(client, 1) == before


def test_concurrent_duplicates_create_exactly_one_transfer(client):
    """30 requisições simultâneas com a MESMA chave: só uma move dinheiro."""
    key = new_key()
    before = balance(client, 1)
    with ThreadPoolExecutor(max_workers=30) as pool:
        responses = list(pool.map(lambda _: pix(client, key, amount=700), range(30)))

    assert {r.status_code for r in responses} == {201}
    assert len({r.json()["end_to_end_id"] for r in responses}) == 1
    assert sum(r.headers["Idempotent-Replayed"] == "false" for r in responses) == 1
    assert balance(client, 1) == before - 700


def test_concurrent_random_load_conserves_money(client):
    """Muitas transferências cruzadas em paralelo: sem deadlock e sem criar/sumir dinheiro."""
    keys = range(200)

    def send(i):
        frm = 6 + (i % 10)
        to = f"cliente{(i * 7 + 3) % 10:03d}@pix.dev"
        return pix(client, f"load-test-{i:05d}", amount=100 + i, frm=frm, to=to, client_id=f"app-{i % 5}")

    with ThreadPoolExecutor(max_workers=25) as pool:
        responses = list(pool.map(send, keys))

    assert all(r.status_code in (201, 422) for r in responses)
    stats = client.get("/v1/stats").json()
    assert stats["money_conserved"] and stats["ledger_balanced"]


def test_missing_or_bad_key(client):
    no_key = client.post("/v1/pix/transfers", json={"from_account_id": 1, "to_pix_key": "bob@pix.dev",
                                                   "amount_cents": 1}, headers={"X-Client-Id": "x"})
    assert no_key.status_code == 422
    bad = pix(client, "curta")
    assert bad.status_code == 400


def test_contract_rejects_unknown_fields(client):
    resp = client.post("/v1/pix/transfers",
                       json={"from_account_id": 1, "to_pix_key": "bob@pix.dev", "amount_cents": 1, "valor": 2},
                       headers={"Idempotency-Key": new_key(), "X-Client-Id": "x"})
    assert resp.status_code == 422
