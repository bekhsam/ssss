"""Profit Switching Engine : cotations reelles, calcul de revenu, classement, decision de bascule.

Source principale : WhatToMine coins.json (lecture seule, sans cle). Le revenu n'est PAS lu
dans un champ "revenue" (absent de coins.json, defaut majeur de la V5) : il est recalcule a
partir des grandeurs reseau, ce qui elimine l'ambiguite d'unite de hashrate.

    pieces/jour = (H_mine / H_reseau) * (86400 / temps_de_bloc) * recompense_de_bloc

H_mine est le hashrate MESURE par le benchmark, converti en H/s. H_reseau (nethash) est en H/s
dans coins.json. Garde-fou : si H_mine/H_reseau > 1 %, l'unite est jugee incoherente et la
crypto est exclue plutot que de produire une estimation fausse.
"""
from __future__ import annotations

import json
import math
import time
import urllib.request
from dataclasses import dataclass, field, asdict

from . import util

MAX_NETWORK_SHARE = 0.01


@dataclass
class Quote:
    name: str
    tag: str
    algorithm: str
    nethash: float
    block_time: float
    block_reward: float
    block_reward24: float
    exchange_rate: float     # prix en BTC
    exchange_rate24: float
    volume_btc: float
    lagging: bool
    timestamp: float


def _f(v) -> float:
    if v is None or isinstance(v, bool):
        raise ValueError("valeur manquante")
    x = float(str(v).replace(",", "").replace("$", "").strip())
    if not math.isfinite(x):
        raise ValueError("valeur non finie")
    return x


def parse_whattomine(payload: dict) -> tuple[dict[str, Quote], list[str]]:
    """Analyse coins.json. Renvoie (cotations par nom ET par tag, erreurs)."""
    if not isinstance(payload, dict) or not isinstance(payload.get("coins"), dict):
        raise ValueError("Format WhatToMine inattendu : cle 'coins' absente")
    quotes: dict[str, Quote] = {}
    errors = []
    for name, c in payload["coins"].items():
        try:
            q = Quote(
                name=name, tag=str(c["tag"]).upper(), algorithm=str(c["algorithm"]),
                nethash=_f(c["nethash"]), block_time=_f(c["block_time"]), block_reward=_f(c["block_reward"]),
                block_reward24=_f(c.get("block_reward24", c["block_reward"])),
                exchange_rate=_f(c["exchange_rate"]), exchange_rate24=_f(c.get("exchange_rate24", c["exchange_rate"])),
                volume_btc=_f(c.get("exchange_rate_vol", 0) or 0), lagging=bool(c.get("lagging", False)),
                timestamp=_f(c.get("timestamp", time.time())),
            )
            if q.nethash <= 0 or q.block_time <= 0 or q.block_reward < 0 or q.exchange_rate < 0:
                raise ValueError("valeurs non positives")
        except (KeyError, ValueError, TypeError) as e:
            errors.append(f"{name}: {e}")
            continue
        quotes[name] = q
        quotes.setdefault(q.tag, q)
    if not quotes:
        raise ValueError("Aucune cotation exploitable")
    return quotes, errors


def parse_fiat(payload: dict) -> dict[str, float]:
    """API publique Coinbase /v2/exchange-rates?currency=BTC -> {'USD': x, 'EUR': y}."""
    rates = payload["data"]["rates"]
    out = {k: _f(rates[k]) for k in ("USD", "EUR")}
    if not all(1000 < v < 10_000_000 for v in out.values()):
        raise ValueError("Cours BTC incoherent")
    return out


def http_json(url: str, ua: str, timeout=15, max_bytes=20_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Reponse trop volumineuse")
    return json.loads(data)


@dataclass
class Estimate:
    profile: str
    coin: str
    tag: str
    algorithm: str
    coins_day: float = 0.0
    btc_day: float = 0.0
    usd_day: float = 0.0
    eur_day: float = 0.0
    excluded: str = ""
    network_share: float = 0.0
    details: dict = field(default_factory=dict)

    def as_dict(self):
        return asdict(self)


def norm_algo(a: str) -> str:
    return "".join(ch for ch in a.lower() if ch.isalnum())


def estimate(profile: dict, quotes: dict[str, Quote], fiat: dict[str, float], *, wallet: str | None,
             reject_rate: float = 0.0, price_mode: str = "conservative", min_volume_btc: float = 0.0,
             stale_s: float = 900, now: float | None = None) -> Estimate:
    now = time.time() if now is None else now
    e = Estimate(profile["id"], profile["coin"], profile["tag"], profile["algorithm"])
    q = quotes.get(profile["coin"]) or quotes.get(profile["tag"].upper())
    if not profile.get("enabled"):
        e.excluded = "profil desactive"
    elif not wallet:
        e.excluded = "aucune adresse valide"
    elif q is None:
        e.excluded = "absente de la source de cotation"
    elif norm_algo(q.algorithm) != norm_algo(profile["algorithm"]):
        e.excluded = f"algorithme different ({q.algorithm})"
    elif q.lagging:
        e.excluded = "donnees source en retard (lagging)"
    elif now - q.timestamp > stale_s:
        e.excluded = "cotation perimee"
    elif q.volume_btc < min_volume_btc:
        e.excluded = f"liquidite insuffisante ({q.volume_btc:.3f} BTC/24h)"
    if e.excluded:
        return e
    try:
        hs = util.to_hs(float(profile["hashrate"]), profile["hashrate_unit"])
    except ValueError as err:
        e.excluded = str(err)
        return e
    if hs <= 0:
        e.excluded = "hashrate non mesure"
        return e
    share = hs / q.nethash
    e.network_share = share
    if share > MAX_NETWORK_SHARE:
        e.excluded = f"unite incoherente (part reseau {share:.2%})"
        return e
    if price_mode == "current":
        price, reward = q.exchange_rate, q.block_reward
    elif price_mode == "24h":
        price, reward = q.exchange_rate24, q.block_reward24
    else:  # prudent : on retient le plus defavorable
        price, reward = min(q.exchange_rate, q.exchange_rate24), min(q.block_reward, q.block_reward24)
    gross = share * 86400 / q.block_time * reward
    net_factor = (1 - float(profile["pool_fee"])) * (1 - float(profile["miner_fee"])) * (1 - max(0.0, min(reject_rate, 0.5)))
    e.coins_day = gross * net_factor
    e.btc_day = e.coins_day * price
    e.usd_day = e.btc_day * fiat["USD"]
    e.eur_day = e.btc_day * fiat["EUR"]
    e.details = {"price_btc": price, "block_reward": reward, "nethash": q.nethash, "block_time": q.block_time,
                 "reject_rate": reject_rate, "net_factor": net_factor, "volume_btc": q.volume_btc}
    if not (e.usd_day > 0 and math.isfinite(e.usd_day)):
        e.excluded = "revenu nul"
    return e


def rank(estimates: list[Estimate]) -> list[Estimate]:
    return sorted(estimates, key=lambda e: (bool(e.excluded), -e.usd_day))


class Switcher:
    """Decision de bascule avec hysteresis.

    - on ne quitte la crypto courante qu'apres `min_run_s` de minage ;
    - l'alternative doit depasser la courante de `margin` sans interruption pendant `confirm_s` ;
    - au plus `max_switches_per_day` bascules sur 24 h glissantes ;
    - si la courante devient inexploitable (exclue), bascule immediate vers la meilleure.
    """

    def __init__(self, margin=0.10, confirm_s=900, min_run_s=1800, max_switches_per_day=8, state: dict | None = None):
        self.margin, self.confirm_s, self.min_run_s, self.max_per_day = margin, confirm_s, min_run_s, max_switches_per_day
        s = state or {}
        self.current: str | None = s.get("current")
        self.current_since: float = s.get("current_since", 0.0)
        self.candidate: str | None = s.get("candidate")
        self.candidate_since: float = s.get("candidate_since", 0.0)
        self.history: list[float] = list(s.get("history", []))

    def state(self) -> dict:
        return {"current": self.current, "current_since": self.current_since, "candidate": self.candidate,
                "candidate_since": self.candidate_since, "history": self.history[-100:]}

    def decide(self, scores: dict[str, float], now: float) -> tuple[str | None, str]:
        """Renvoie (profil cible, raison). Ne modifie `current` qu'en cas de bascule effective."""
        self.history = [t for t in self.history if now - t < 86400]
        if not scores:
            self.candidate = None
            return None, "aucune crypto exploitable"
        best = max(scores, key=lambda k: (scores[k], k))
        if self.current is None:
            self._commit(best, now, count=False)
            return best, "demarrage"
        if self.current not in scores:
            self._commit(best, now)
            return best, "crypto courante devenue inexploitable"
        cur_v = scores[self.current]
        if best == self.current or scores[best] <= cur_v * (1 + self.margin):
            self.candidate = None
            return self.current, "courante conservee"
        if self.candidate != best:
            self.candidate, self.candidate_since = best, now
        if now - self.current_since < self.min_run_s:
            return self.current, "duree minimale non atteinte"
        if now - self.candidate_since < self.confirm_s:
            return self.current, f"confirmation de {best} en cours"
        if len(self.history) >= self.max_per_day:
            return self.current, "limite de bascules sur 24 h atteinte"
        self._commit(best, now)
        return best, f"avantage durable de {scores[best] / cur_v - 1:.1%}"

    def _commit(self, target: str, now: float, count=True):
        self.current, self.current_since = target, now
        self.candidate = None
        if count:
            self.history.append(now)

    def stopped(self):
        """Le minage a ete interrompu (jeu, thermique...) : la reprise sera re-evaluee."""
        self.current = None
        self.candidate = None
