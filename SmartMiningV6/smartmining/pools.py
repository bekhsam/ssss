"""Suivi des soldes et versements des pools (lecture seule, adresse publique uniquement).

Adaptateurs :
 * "2miners"  : API publique documentee des pools 2Miners  GET https://<coin>.2miners.com/api/accounts/<adresse>
                (stats.balance, stats.immature, stats.paid, payments[{amount, timestamp, tx}])
 * "generic"  : n'importe quelle API JSON, chemins configurables (ex. "stats.balance").
Les montants des API de pool sont en unites entieres (ex. 1e8 ou 1e9) : `amount_divisor` doit etre
renseigne et verifie en comparant une fois avec le site du pool (commande diagnose --pools).
Aucun transfert, aucune vente : le bot ne fait que LIRE.
"""
from __future__ import annotations

import logging
import time

from .profit import http_json

log = logging.getLogger("smartmining.pools")


def _get(obj, path: str):
    cur = obj
    for part in path.split("."):
        if part == "":
            continue
        if isinstance(cur, list):
            cur = cur[int(part)]
        else:
            cur = cur[part]
    return cur


def parse_2miners(data: dict, divisor: float) -> dict:
    st = data.get("stats") or {}
    pays = []
    for p in data.get("payments") or []:
        if p.get("tx"):
            pays.append({"txid": str(p["tx"]), "amount": float(p.get("amount", 0)) / divisor,
                         "ts": float(p.get("timestamp", 0))})
    return {"balance": float(st.get("balance", 0)) / divisor, "immature": float(st.get("immature", 0)) / divisor,
            "paid_total": float(st.get("paid", 0)) / divisor, "payments": pays,
            "pool_hashrate": data.get("currentHashrate")}


def parse_generic(data, spec: dict, divisor: float) -> dict:
    out = {"balance": None, "immature": None, "paid_total": None, "payments": []}
    for k in ("balance", "immature", "paid_total"):
        if spec.get(k):
            try:
                out[k] = float(_get(data, spec[k])) / divisor
            except (KeyError, IndexError, ValueError, TypeError):
                pass
    if spec.get("payments"):
        try:
            for p in _get(data, spec["payments"]):
                tx = p.get(spec.get("tx_field", "tx"))
                if tx:
                    out["payments"].append({"txid": str(tx), "amount": float(p.get(spec.get("amount_field", "amount"), 0)) / divisor,
                                            "ts": float(p.get(spec.get("ts_field", "timestamp"), 0))})
        except (KeyError, IndexError, TypeError, AttributeError):
            pass
    return out


def fetch_account(payout: dict, wallet: str, ua: str, fetch=http_json) -> dict:
    url = payout["url"].replace("{wallet}", wallet)
    if not url.startswith("https://"):
        raise ValueError("URL de pool non HTTPS refusee")
    data = fetch(url, ua)
    div = float(payout.get("amount_divisor") or 0)
    if div <= 0:
        raise ValueError("amount_divisor manquant : a verifier sur le site du pool")
    if payout.get("type") == "2miners":
        return parse_2miners(data, div)
    return parse_generic(data, payout.get("paths", {}), div)


def record(store, coin: str, pool: str, acct: dict, threshold: float | None) -> list[dict]:
    """Enregistre solde + nouveaux versements ; renvoie les versements jamais vus (a notifier)."""
    store.execute("insert into balances(ts,coin,pool,balance,immature,paid_total,threshold) values(?,?,?,?,?,?,?)",
                  (time.time(), coin, pool, acct.get("balance"), acct.get("immature"), acct.get("paid_total"), threshold))
    new = []
    for p in acct.get("payments", []):
        cur = store.execute("insert or ignore into payouts(txid,coin,pool,amount,ts,seen) values(?,?,?,?,?,?)",
                            (p["txid"], coin, pool, p["amount"], p["ts"], time.time()))
        if cur.rowcount:
            new.append(p)
    return new


def first_sync(store, coin: str) -> bool:
    """Au premier releve d'un pool, l'historique existant n'est pas notifie (eviter un flot de messages)."""
    return store.query("select count(*) from balances where coin=?", (coin,))[0][0] == 0
