"""Sources de cotation WhatToMine : interface historique ET API v1 documentee.

* ``whattomine-legacy`` : https://whattomine.com/coins.json (publique, sans cle). Le revenu est
  RECALCULE localement a partir de nethash / temps de bloc / recompense (voir profit.estimate).
* ``whattomine-v1`` : API documentee https://whattomine.com/api/v1 (jeton personnel, quotas) :
    - ``GET  /coins``      : cryptos actives (id, tag, name, algorithm, algo_param_name, nethash,
                              lagging, testing, exchanges[{price (en BTC), volume}]) ;
    - ``POST /calculate``  : ``{"cost": 0, "settings": [{"algorithm": algo_param_name,
                              "hashrate": H/s ABSOLUS, "power": W}]}`` -> ``[{id, estimated_rewards,
                              revenue (USD/jour), profit}]``.
  Authentification ``Authorization: Token <jeton>``. Quotas : en-tetes ``x-ratelimit-limit/used/
  remaining`` ; HTTP 429 (+ ``Retry-After``) quand le quota est epuise ; 401 jeton refuse ; 403 offre
  sans acces API.
  LIMITE DE VERIFICATION : la page officielle https://whattomine.com/api-docs n'etait pas joignable
  depuis l'environnement de developpement (proxy). Les noms de champs et unites ci-dessus viennent du
  client open source github.com/vokarpenko/what_to_mine (fichier what_to_mine_client.dart, commit
  60885f2) qui consomme cette API. Des garde-fous excluent toute crypto dont les valeurs sont
  incoherentes (unite, prix) plutot que d'afficher un revenu faux.
* ``auto`` (defaut) : v1 si un jeton est configure (data/secrets.dat, cle ``whattomine_token``), sinon
  legacy. Si l'URL legacy repond 404/410 ou change de format, une alerte "source obsolete" est levee.
"""
from __future__ import annotations

import calendar
import email.utils
import json
import logging
import math
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from . import util
from .profit import Estimate, Quote, _f, estimate, norm_algo, parse_whattomine

log = logging.getLogger("smartmining.quotes")

V1_BASE = "https://whattomine.com/api/v1"
SOURCES = ("auto", "whattomine-legacy", "whattomine-v1")
# Garde-fou : ecart maximal admis entre le revenu calcule par l'API et (recompense x prix x BTC/USD).
V1_CONSISTENCY_FACTOR = 2.0


class SourceObsolete(RuntimeError):
    """L'interface interrogee n'existe plus (404/410) ou a change de format."""


def token_fingerprint(token: str) -> str:
    import hashlib
    return hashlib.sha256(token.encode()).hexdigest()[:12]


def stored_quota(store, fp: str) -> dict:
    q = (store.get("wtm_v1_quota") if store else None) or {}
    return q if q.get("fp") == fp else {}


class QuotaError(RuntimeError):
    def __init__(self, msg, retry_at: float):
        super().__init__(msg)
        self.retry_at = retry_at


class AuthError(RuntimeError):
    pass


# ------------------------------------------------------------------ instantane de cotations
@dataclass
class Snapshot:
    source: str                                   # whattomine-legacy | whattomine-v1
    ts: float
    fiat: dict
    legacy: dict = field(default_factory=dict)    # payload coins.json (reduit pour le cache)
    coins: list = field(default_factory=list)     # v1 : cryptos /coins (reduites)
    results: dict = field(default_factory=dict)   # v1 : id -> resultat /calculate
    settings: list = field(default_factory=list)  # v1 : parametres envoyes a /calculate
    catalog: list = field(default_factory=list)   # toutes les cryptos de la source (meta uniquement)
    errors: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"source": self.source, "ts": self.ts, "fiat": self.fiat, "legacy": self.legacy, "coins": self.coins,
                "results": self.results, "settings": self.settings, "catalog": self.catalog}

    @classmethod
    def from_dict(cls, d: dict) -> "Snapshot":
        return cls(source=d["source"], ts=float(d["ts"]), fiat=d["fiat"], legacy=d.get("legacy") or {},
                   coins=d.get("coins") or [], results={str(k): v for k, v in (d.get("results") or {}).items()},
                   settings=d.get("settings") or [], catalog=d.get("catalog") or [])


def legacy_catalog(payload: dict) -> list[dict]:
    out = []
    for name, c in (payload.get("coins") or {}).items():
        if isinstance(c, dict) and c.get("tag") and c.get("algorithm"):
            out.append({"name": name, "tag": str(c["tag"]).upper(), "algorithm": str(c["algorithm"]),
                        "lagging": bool(c.get("lagging", False)), "testing": bool(c.get("testing", False))})
    return out


def v1_catalog(coins: list[dict]) -> list[dict]:
    return [{"name": str(c.get("name") or c.get("tag")), "tag": str(c.get("tag", "")).upper(),
             "algorithm": str(c.get("algorithm", "")), "lagging": bool(c.get("lagging", False)),
             "testing": bool(c.get("testing", False)), "id": str(c.get("id"))}
            for c in coins if isinstance(c, dict) and c.get("tag") and c.get("algorithm")]


# ------------------------------------------------------------------ interface historique
def fetch_legacy(url: str, ua: str, fetch) -> dict:
    try:
        payload = fetch(url, ua)
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            raise SourceObsolete(f"{url} : HTTP {e.code} (interface historique retiree ?)") from e
        raise
    except json.JSONDecodeError as e:
        raise SourceObsolete(f"{url} : reponse non JSON (format change ?)") from e
    if not isinstance(payload, dict) or not isinstance(payload.get("coins"), dict):
        raise SourceObsolete(f"{url} : format inattendu (cle 'coins' absente)")
    return payload


# ------------------------------------------------------------------ API v1 documentee
class V1Client:
    """Client minimal de l'API v1 : jeton, quotas persistants, respect de Retry-After."""

    def __init__(self, token: str, ua: str, *, store=None, base=V1_BASE, opener=urllib.request.urlopen,
                 coins_ttl_s=86400, clock=time.time):
        if not token:
            raise AuthError("jeton WhatToMine absent")
        util.register_secret(token)
        self.token, self.ua, self.store, self.base, self._open = token, ua, store, base.rstrip("/"), opener
        self.coins_ttl_s = coins_ttl_s
        self.clock = clock
        self.fp = token_fingerprint(token)

    # -- etat de quota (persistant : un redemarrage ne relance pas un jeton bloque ; lie au jeton :
    #    un NOUVEAU jeton saisi dans l'assistant n'herite pas du blocage de l'ancien)
    def quota(self) -> dict:
        return stored_quota(self.store, self.fp)

    def _set_quota(self, **kw):
        if self.store:
            q = self.quota()
            q.update(kw, fp=self.fp)
            self.store.set("wtm_v1_quota", q)

    def blocked_until(self) -> float:
        return float(self.quota().get("blocked_until", 0))

    @staticmethod
    def _retry_after(value: str | None, now: float) -> float:
        if value:
            v = value.strip()
            if v.isdigit():
                return now + max(1, int(v))
            try:
                dt = email.utils.parsedate_to_datetime(v)
                if dt is not None:
                    return max(now + 1, dt.timestamp())
            except (TypeError, ValueError):
                pass
        return now + 86400     # quota mensuel sans date de remise a zero : nouvel essai dans 24 h

    def request(self, endpoint: str, body: dict | None = None):
        now = self.clock()
        if self.blocked_until() > now:
            raise QuotaError(f"quota WhatToMine epuise jusqu'au {time.strftime('%d/%m %H:%M', time.localtime(self.blocked_until()))}",
                             self.blocked_until())
        headers = {"Authorization": f"Token {self.token}", "Accept": "application/json", "User-Agent": self.ua}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base}/{endpoint}", data=data, headers=headers,
                                     method="POST" if body is not None else "GET")
        try:
            with self._open(req, timeout=30) as r:
                hdr = r.headers
                raw = r.read(20_000_001)
        except urllib.error.HTTPError as e:
            self._usage(e.headers, now)
            if e.code in (401, 403):
                # Jeton refuse : pas de nouvel essai avant 24 h (ou avant la saisie d'un autre jeton)
                self._set_quota(blocked_until=now + 86400, auth_error=e.code)
                raise AuthError("jeton WhatToMine refuse (HTTP 401)" if e.code == 401 else
                                "acces API refuse (HTTP 403 : offre sans acces API ?)") from None
            if e.code == 429:
                until = self._retry_after(e.headers.get("Retry-After") if e.headers else None, now)
                self._set_quota(blocked_until=until)
                raise QuotaError("quota WhatToMine epuise (HTTP 429)", until) from None
            if e.code in (404, 410):
                raise SourceObsolete(f"{self.base}/{endpoint} : HTTP {e.code}") from None
            raise RuntimeError(f"WhatToMine API : HTTP {e.code}") from None
        if len(raw) > 20_000_000:
            raise ValueError("Reponse trop volumineuse")
        self._usage(hdr, now)
        q = self.quota()
        if q.get("remaining") is not None and int(q["remaining"]) <= 0:
            self._set_quota(blocked_until=self._retry_after(hdr.get("Retry-After"), now))
        try:
            out = json.loads(raw)
        except json.JSONDecodeError:
            raise SourceObsolete(f"{self.base}/{endpoint} : reponse non JSON") from None
        if not isinstance(out, list) or not all(isinstance(x, dict) for x in out):
            raise SourceObsolete(f"{self.base}/{endpoint} : tableau d'objets attendu")
        return out

    def _usage(self, headers, now):
        if not headers:
            return
        vals = {}
        for k in ("limit", "used", "remaining"):
            v = headers.get(f"x-ratelimit-{k}")
            if v is not None and str(v).strip().lstrip("-").isdigit():
                vals[k] = int(v)
        if vals:
            self._set_quota(at=now, **vals)

    def coins(self) -> list[dict]:
        cache = (self.store.get("wtm_v1_coins") if self.store else None) or {}
        if cache.get("data") and self.clock() - float(cache.get("at", 0)) < self.coins_ttl_s:
            return cache["data"]
        data = self.request("coins")
        if self.store:
            self.store.set("wtm_v1_coins", {"at": self.clock(), "data": data})
        return data

    def calculate(self, settings: list[dict]) -> list[dict]:
        return self.request("calculate", {"cost": 0, "settings": settings})


def v1_min_interval(quota: dict, base_s: float, now: float) -> float:
    """Espacement des appels /calculate pour tenir le quota restant jusqu'a la fin du mois (hypothese :
    quota MENSUEL, remise a zero non documentee -> fin du mois civil UTC, avec 20 % de reserve)."""
    remaining = quota.get("remaining")
    t = time.gmtime(now)
    at = time.gmtime(float(quota.get("at", 0)))
    if remaining is None or (at.tm_year, at.tm_mon) != (t.tm_year, t.tm_mon):
        return base_s          # compteur d'un mois precedent : quota suppose remis a zero
    days = calendar.monthrange(t.tm_year, t.tm_mon)[1]
    end = calendar.timegm((t.tm_year, t.tm_mon, days, 23, 59, 59))
    usable = max(1.0, int(remaining) * 0.8 - 2)          # reserve pour /coins et le diagnostic
    return max(base_s, (end - now) / usable)


def v1_settings(profiles: list[dict], coins: list[dict]) -> tuple[list[dict], list[str]]:
    """Parametres /calculate : un par algorithme (hashrate MESURE en H/s absolus, puissance en W)."""
    params = {}
    for c in coins:
        if c.get("algorithm") and c.get("algo_param_name"):
            params.setdefault(norm_algo(str(c["algorithm"])), str(c["algo_param_name"]))
    settings: dict[str, dict] = {}
    notes = []
    for p in profiles:
        if float(p.get("hashrate") or 0) <= 0:
            continue
        param = params.get(norm_algo(p["algorithm"]))
        if not param:
            notes.append(f"{p['id']}: algorithme {p['algorithm']} inconnu de l'API v1")
            continue
        hs = util.to_hs(float(p["hashrate"]), p["hashrate_unit"])
        cur = settings.get(param)
        # Un seul GPU : deux profils du meme algorithme ne s'additionnent pas ; on retient le plus prudent.
        if cur is None or hs < cur["hashrate"]:
            settings[param] = {"algorithm": param, "hashrate": hs, "power": int(round(float(p.get("power_w") or 0)))}
    return sorted(settings.values(), key=lambda s: s["algorithm"]), notes


def _v1_price_volume(coin: dict) -> tuple[float, float]:
    ex = [x for x in (coin.get("exchanges") or []) if isinstance(x, dict)]
    priced = sorted((x for x in ex if _num(x.get("price")) > 0), key=lambda x: -_num(x.get("volume")))
    price = _num(priced[0]["price"]) if priced else 0.0
    return price, sum(_num(x.get("volume")) for x in ex)


def _num(v) -> float:
    try:
        return _f(v)
    except (ValueError, TypeError):
        return 0.0


def _find_v1_coin(profile: dict, coins: list[dict]) -> dict | None:
    want = norm_algo(profile["algorithm"])
    tag = profile["tag"].upper()
    same_algo = [c for c in coins if norm_algo(str(c.get("algorithm", ""))) == want]
    for c in same_algo:
        if str(c.get("tag", "")).upper() == tag:
            return c
    for c in same_algo:
        if str(c.get("name", "")).lower() == profile["coin"].lower():
            return c
    return None


def estimate_v1(profile: dict, snap: Snapshot, *, wallet: str | None, reject_rate=0.0, min_volume_btc=0.0,
                stale_s=900, now=None) -> Estimate:
    now = time.time() if now is None else now
    e = Estimate(profile["id"], profile["coin"], profile["tag"], profile["algorithm"])
    coin = _find_v1_coin(profile, snap.coins)
    if not profile.get("enabled"):
        e.excluded = "profil desactive"
    elif not wallet:
        e.excluded = "aucune adresse valide"
    elif coin is None:
        tags = [c for c in snap.coins if str(c.get("tag", "")).upper() == profile["tag"].upper()]
        e.excluded = (f"algorithme different ({tags[0].get('algorithm')})" if tags else "absente de la source de cotation")
    elif coin.get("lagging") or coin.get("testing"):
        e.excluded = "donnees source en retard ou en test"
    elif now - snap.ts > stale_s:
        e.excluded = "cotation perimee"
    if e.excluded:
        return e
    res = snap.results.get(str(coin.get("id")))
    price, volume = _v1_price_volume(coin)
    if res is None:
        e.excluded = "aucun resultat /calculate (hashrate non mesure ?)"
        return e
    if volume < min_volume_btc:
        e.excluded = f"liquidite insuffisante ({volume:.3f} BTC/24h)"
        return e
    try:
        hs = util.to_hs(float(profile["hashrate"]), profile["hashrate_unit"])
        revenue, rewards = _f(res["revenue"]), _f(res["estimated_rewards"])
    except (KeyError, ValueError, TypeError) as err:
        e.excluded = f"resultat API invalide ({err})"
        return e
    nethash = _num(coin.get("nethash"))
    share = hs / nethash if nethash > 0 else 0.0
    e.network_share = share
    if share > 0.01:
        e.excluded = f"unite incoherente (part reseau {share:.2%})"
        return e
    btc_usd = snap.fiat["USD"]
    implied = rewards * price * btc_usd
    if revenue <= 0 or rewards <= 0:
        e.excluded = "revenu nul"
        return e
    if price > 0 and not (1 / V1_CONSISTENCY_FACTOR <= revenue / implied <= V1_CONSISTENCY_FACTOR):
        e.excluded = f"revenu API incoherent avec recompense x prix ({revenue:.3f} vs {implied:.3f} USD)"
        return e
    net_factor = (1 - float(profile["pool_fee"])) * (1 - float(profile["miner_fee"])) * (1 - max(0.0, min(reject_rate, 0.5)))
    e.coins_day = rewards * net_factor
    e.usd_day = revenue * net_factor
    e.btc_day = e.usd_day / btc_usd
    e.eur_day = e.btc_day * snap.fiat["EUR"]
    e.details = {"source": "whattomine-v1", "revenue_usd_api": revenue, "estimated_rewards_api": rewards,
                 "price_btc": price, "volume_btc": volume, "nethash": nethash, "net_factor": net_factor,
                 "reject_rate": reject_rate}
    if not math.isfinite(e.usd_day) or e.usd_day <= 0:
        e.excluded = "revenu nul"
    return e


def estimate_profile(profile: dict, snap: Snapshot, quotes: dict[str, Quote] | None, *, wallet, reject_rate=0.0,
                     price_mode="conservative", min_volume_btc=0.0, stale_s=900, now=None) -> Estimate:
    if snap.source == "whattomine-v1":
        return estimate_v1(profile, snap, wallet=wallet, reject_rate=reject_rate, min_volume_btc=min_volume_btc,
                           stale_s=stale_s, now=now)
    e = estimate(profile, quotes or {}, snap.fiat, wallet=wallet, reject_rate=reject_rate, price_mode=price_mode,
                 min_volume_btc=min_volume_btc, stale_s=stale_s, now=now)
    e.details.setdefault("source", "whattomine-legacy")
    return e


def indicative_estimates(cfg: dict, snap: Snapshot, quotes: dict[str, Quote], *, stale_s: float, now=None) -> dict[str, float]:
    """Estimations INDICATIVES (USD/jour) pour des cryptos SANS profil, uniquement si un profil du MEME algorithme a un
    hashrate mesure (meme GPU, meme algorithme). Jamais utilisees pour decider du minage."""
    from .catalog import canon, is_marketplace
    now = time.time() if now is None else now
    out = {}
    measured = {canon(p["algorithm"]): p for p in cfg["profiles"] if float(p.get("hashrate") or 0) > 0}
    configured = {p["tag"].upper() for p in cfg["profiles"]}
    for c in snap.catalog:
        ref = measured.get(canon(c["algorithm"]))
        if not ref or c["tag"] in configured or c.get("testing") or c.get("lagging") or is_marketplace(c):
            continue
        pseudo = dict(ref, id="indicatif-" + c["tag"], coin=c["name"], tag=c["tag"], algorithm=c["algorithm"], enabled=True)
        e = estimate_profile(pseudo, snap, quotes, wallet="indicatif", price_mode=cfg["quotes"]["price_mode"],
                             min_volume_btc=cfg["quotes"]["min_volume_btc"], stale_s=stale_s, now=now)
        if not e.excluded:
            out[c["tag"]] = round(e.usd_day, 4)
    return out


def legacy_quotes(snap: Snapshot) -> dict[str, Quote]:
    if snap.source != "whattomine-legacy" or not (snap.legacy or {}).get("coins"):
        return {}
    try:
        return parse_whattomine(snap.legacy)[0]
    except ValueError:
        return {}


# ------------------------------------------------------------------ choix de la source
class QuoteService:
    """Choisit et interroge la source ; memorise l'etat pour le diagnostic et le tableau de bord.

    ``auto`` : v1 si un jeton est present ET que le quota le permet, sinon legacy (repli explicite,
    signale dans l'etat). ``whattomine-v1`` force l'API (aucun repli) ; ``whattomine-legacy`` force coins.json."""

    def __init__(self, qcfg: dict, secrets: dict, store=None, fetch=None, opener=urllib.request.urlopen, clock=time.time):
        from .profit import http_json
        self.cfg, self.secrets, self.store = qcfg, secrets, store
        self.fetch = fetch or http_json
        self.opener = opener
        self.clock = clock
        self.status = {"mode": self.configured(), "source": None, "ok": None, "error": "", "obsolete": "",
                       "fallback": "", "at": None}
        self._last_v1 = 0.0

    def configured(self) -> str:
        src = self.cfg.get("source", "auto")
        return "auto" if src == "whattomine" else src          # "whattomine" : ancien nom (V6.0.0)

    def has_token(self) -> bool:
        return bool(self.secrets.get("whattomine_token"))

    def quota(self) -> dict:
        tok = self.secrets.get("whattomine_token")
        return stored_quota(self.store, token_fingerprint(tok)) if tok else {}

    def interval(self, now: float) -> float:
        return v1_min_interval(self.quota(), float(self.cfg.get("v1_min_interval_s", 1800)), now)

    def stale_s(self, now: float) -> float:
        """Age maximal d'une cotation : l'API v1 est interrogee moins souvent (quota)."""
        base = float(self.cfg["stale_s"])
        if self.status.get("source") == "whattomine-v1":
            return max(base, 2 * self.interval(now))
        return base

    def plan(self, now: float) -> str | None:
        """Source a interroger maintenant (None = attendre, la derniere cotation v1 reste valable)."""
        mode = self.configured()
        if mode == "whattomine-legacy" or (mode == "auto" and not self.has_token()):
            return "whattomine-legacy"
        blocked = float(self.quota().get("blocked_until", 0)) > now
        if blocked:
            return "whattomine-legacy" if mode == "auto" else None
        if now - self._last_v1 >= self.interval(now):
            return "whattomine-v1"
        return None if self.status.get("source") == "whattomine-v1" and self.status.get("ok") else \
            ("whattomine-legacy" if mode == "auto" else None)

    def v1_client(self) -> V1Client:
        return V1Client(self.secrets.get("whattomine_token", ""), self.cfg["user_agent"], store=self.store,
                        base=self.cfg.get("v1_url", V1_BASE), opener=self.opener, clock=self.clock)

    def fetch_snapshot(self, profiles: list[dict], source: str | None = None) -> Snapshot:
        now = self.clock()
        source = source or self.plan(now) or "whattomine-v1"
        self.status.update(at=now, fallback="")
        try:
            if source == "whattomine-v1":
                try:
                    snap = self._fetch_v1(profiles, now)
                except (QuotaError, AuthError, SourceObsolete) as e:
                    if self.configured() != "auto":
                        raise
                    self.status["fallback"] = f"API v1 indisponible ({util.redact(str(e))[:160]}) : repli sur coins.json"
                    log.warning(self.status["fallback"])
                    snap = self._fetch_legacy(profiles, now)
            else:
                snap = self._fetch_legacy(profiles, now)
        except SourceObsolete as e:
            self.status.update(source=source, ok=False, error=str(e), obsolete=str(e))
            raise
        except Exception as e:
            self.status.update(source=source, ok=False, error=util.redact(str(e))[:300])
            raise
        self.status.update(source=snap.source, ok=True, error="", obsolete="")
        return snap

    def _fiat(self):
        from .profit import parse_fiat
        return parse_fiat(self.fetch(self.cfg["fiat_url"], self.cfg["user_agent"]))

    def _fetch_v1(self, profiles, now) -> Snapshot:
        cli = self.v1_client()
        coins = cli.coins()
        measured = [p for p in profiles if float(p.get("hashrate") or 0) > 0]
        settings, notes = v1_settings(measured, coins)
        results = {}
        if settings:
            self._last_v1 = now
            results = {str(r.get("id")): r for r in cli.calculate(settings)}
        fiat = self._fiat()
        slim = [{k: c.get(k) for k in ("id", "tag", "name", "algorithm", "algo_param_name", "nethash",
                                       "lagging", "testing", "exchanges")} for c in coins if str(c.get("id")) in results]
        return Snapshot("whattomine-v1", now, fiat, coins=slim, results=results, settings=settings,
                        catalog=v1_catalog(coins), errors=notes)

    def _fetch_legacy(self, profiles, now) -> Snapshot:
        payload = fetch_legacy(self.cfg["url"], self.cfg["user_agent"], self.fetch)
        _, errors = parse_whattomine(payload)
        fiat = self._fiat()
        wanted = {p["coin"] for p in profiles} | {p["tag"].upper() for p in profiles}
        algos = {norm_algo(p["algorithm"]) for p in profiles if float(p.get("hashrate") or 0) > 0}
        # On garde aussi les cryptos du meme algorithme qu'un profil mesure (estimations INDICATIVES).
        slim = {"coins": {k: v for k, v in payload["coins"].items()
                          if k in wanted or str(v.get("tag", "")).upper() in wanted
                          or norm_algo(str(v.get("algorithm", ""))) in algos}}
        return Snapshot("whattomine-legacy", now, fiat, legacy=slim, catalog=legacy_catalog(payload), errors=errors)
