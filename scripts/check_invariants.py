"""Confere, depois da carga, que nenhum centavo foi criado ou perdido.

uso: python scripts/check_invariants.py [http://localhost:8000]
"""
import json
import sys
import urllib.request

base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"


def get(path):
    with urllib.request.urlopen(base + path) as r:
        return json.load(r)


stats, chain = get("/v1/stats"), get("/v1/audit/verify")
print(json.dumps({"stats": stats, "audit_chain": chain}, indent=2, ensure_ascii=False))
ok = stats["money_conserved"] and stats["ledger_balanced"] and chain["valid"]
print("\nOK: dinheiro conservado, ledger balanceado e cadeia de auditoria íntegra." if ok else "\nFALHOU!")
sys.exit(0 if ok else 1)
