"""Sources de cotation (WhatToMine historique + API v1), classement detecte/operationnel/incomplet, pool PRL.

Les reponses de l'API v1 sont des FIXTURES construites d'apres le client open source
vokarpenko/what_to_mine (la documentation officielle n'etait pas joignable) : ces tests verifient notre
traitement (en-tetes, quotas, unites, garde-fous), pas le comportement reel du service."""
import email.message
import io
import json
import sys
import time
import unittest
import urllib.error

from helpers import ERG_ADDR, FIAT, RVN_ADDR, TmpHome, wtm_payload

from smartmining import catalog, config as cfgmod
from smartmining.db import Store
from smartmining.quotes import (AuthError, QuoteService, QuotaError, Snapshot, SourceObsolete, V1Client,
                                estimate_v1, v1_min_interval, v1_settings)

V1_COINS = [
    {"id": 234, "tag": "RVN", "name": "Ravencoin", "algorithm": "KawPow", "algo_param_name": "kawpow", "nethash": 5.0e12,
     "lagging": False, "testing": False, "exchanges": [{"price": 2.0e-7, "volume": 3.5}, {"price": 1.0e-7, "volume": 0.1}]},
    {"id": 340, "tag": "ERG", "name": "Ergo", "algorithm": "Autolykos", "algo_param_name": "autolykos", "nethash": 1.5e13,
     "lagging": False, "testing": False, "exchanges": [{"price": 1.5e-5, "volume": 2.0}]},
    {"id": 999, "tag": "NEOX", "name": "Neoxa", "algorithm": "KawPow", "algo_param_name": "kawpow", "nethash": 1.0e12,
     "lagging": False, "testing": False, "exchanges": [{"price": 1.0e-9, "volume": 0.5}]},
]
# RVN 25 MH/s : part reseau 5e-6 x 1440 blocs x 1250 = 9 RVN/j ; 9 x 2e-7 BTC x 100 000 $ = 0,18 $/j
V1_CALC = [{"id": 234, "estimated_rewards": 9.0, "revenue": 0.18, "profit": 0.18},
           {"id": 340, "estimated_rewards": 0.0216, "revenue": 0.0324, "profit": 0.0324}]


def profile(**kw):
    p = {"id": "rvn", "coin": "Ravencoin", "tag": "RVN", "algorithm": "KawPow", "miner": "rigel", "exe": sys.executable,
         "enabled": True, "hashrate": 25, "hashrate_unit": "MH", "power_w": 250, "pool_fee": 0.01, "miner_fee": 0.01,
         "pools": [{"url": "stratum+tcp://rvn.example:6060"}], "args": ["-o", "{pool}", "-u", "{wallet}"]}
    p.update(kw)
    return cfgmod._merge(cfgmod.PROFILE_DEFAULTS, p)


class Resp:
    def __init__(self, body, headers=None):
        self._b = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.headers = email.message.Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v

    def read(self, n=-1):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(url, code, headers=None):
    h = email.message.Message()
    for k, v in (headers or {}).items():
        h[k] = v
    return urllib.error.HTTPError(url, code, "err", h, io.BytesIO(b"{}"))


class FakeV1:
    """Serveur v1 simule : enregistre chaque requete (methode, URL, en-tetes, corps)."""

    def __init__(self, coins=V1_COINS, calc=V1_CALC, headers=None):
        self.coins, self.calc = coins, calc
        self.headers = headers or {"x-ratelimit-limit": "1000", "x-ratelimit-used": "10", "x-ratelimit-remaining": "990"}
        self.requests = []
        self.fail = None          # (code, headers) pour simuler une erreur HTTP

    def __call__(self, req, timeout=0):
        body = json.loads(req.data) if req.data else None
        self.requests.append((req.get_method(), req.full_url, dict(req.header_items()), body))
        if self.fail:
            raise http_error(req.full_url, *self.fail)
        if req.full_url.endswith("/coins"):
            return Resp(self.coins, self.headers)
        if req.full_url.endswith("/calculate"):
            return Resp(self.calc, self.headers)
        raise http_error(req.full_url, 404)


class V1ClientTests(TmpHome):
    def setUp(self):
        super().setUp()
        self.store = Store()
        self.addCleanup(self.store.close)
        self.srv = FakeV1()
        self.cli = V1Client("SECRET-TOKEN-123456", "test-ua", store=self.store, opener=self.srv)

    def test_documented_requests(self):
        coins = self.cli.coins()
        self.assertEqual(len(coins), 3)
        method, url, headers, body = self.srv.requests[0]
        self.assertEqual((method, url), ("GET", "https://whattomine.com/api/v1/coins"))
        self.assertEqual(headers["Authorization"], "Token SECRET-TOKEN-123456")
        settings, notes = v1_settings([profile(), profile(id="erg", coin="Ergo", tag="ERG", algorithm="Autolykos",
                                                       hashrate=250, power_w=200)], coins)
        self.assertEqual(notes, [])
        self.cli.calculate(settings)
        method, url, headers, body = self.srv.requests[-1]
        self.assertEqual((method, url), ("POST", "https://whattomine.com/api/v1/calculate"))
        self.assertEqual(headers["Content-type"], "application/json")
        self.assertEqual(body["cost"], 0)                                           # electricite hors classement
        self.assertEqual(body["settings"], [{"algorithm": "autolykos", "hashrate": 250e6, "power": 200},
                                            {"algorithm": "kawpow", "hashrate": 25e6, "power": 250}])   # H/s ABSOLUS

    def test_coins_cached_24h(self):
        self.cli.coins()
        self.cli.coins()
        self.assertEqual(len(self.srv.requests), 1)

    def test_quota_headers_and_429_retry_after(self):
        self.cli.coins()
        self.assertEqual(self.cli.quota()["remaining"], 990)
        self.srv.fail = (429, {"Retry-After": "120"})
        with self.assertRaises(QuotaError) as cm:
            self.cli.calculate([{"algorithm": "kawpow", "hashrate": 1, "power": 1}])
        self.assertAlmostEqual(cm.exception.retry_at, time.time() + 120, delta=5)
        n = len(self.srv.requests)
        cli2 = V1Client("SECRET-TOKEN-123456", "test-ua", store=self.store, opener=self.srv)    # apres redemarrage
        with self.assertRaises(QuotaError):
            cli2.calculate([{"algorithm": "kawpow", "hashrate": 1, "power": 1}])
        self.assertEqual(len(self.srv.requests), n)                  # aucun appel tant que le quota est bloque

    def test_remaining_zero_blocks_without_extra_call(self):
        self.srv.headers = {"x-ratelimit-limit": "100", "x-ratelimit-used": "100", "x-ratelimit-remaining": "0"}
        self.cli.coins()
        self.assertGreater(self.cli.blocked_until(), time.time() + 3600)

    def test_auth_errors_and_obsolete(self):
        for code, exc in ((401, AuthError), (403, AuthError), (404, SourceObsolete), (410, SourceObsolete)):
            self.srv.fail = (code, {})
            with self.assertRaises(exc):
                V1Client("T", "ua", opener=self.srv).request("coins")
        self.srv.fail = None
        with self.assertRaises(SourceObsolete):
            V1Client("T", "ua", opener=lambda r, timeout=0: Resp(b"<html>maintenance</html>")).request("coins")
        with self.assertRaises(SourceObsolete):
            V1Client("T", "ua", opener=lambda r, timeout=0: Resp({"coins": {}})).request("coins")   # objet au lieu d'un tableau

    def test_rejected_token_not_retried_but_new_token_is(self):
        self.srv.fail = (401, {})
        with self.assertRaises(AuthError):
            self.cli.coins()
        n = len(self.srv.requests)
        with self.assertRaises(QuotaError):                          # pas de nouvel essai avant 24 h
            V1Client("SECRET-TOKEN-123456", "ua", store=self.store, opener=self.srv).request("coins")
        self.assertEqual(len(self.srv.requests), n)
        self.srv.fail = None
        fresh = V1Client("NOUVEAU-JETON-7890", "ua", store=self.store, opener=self.srv)   # jeton remplace
        self.assertEqual(len(fresh.request("coins")), 3)

    def test_token_never_logged(self):
        from smartmining import util
        self.assertNotIn("SECRET-TOKEN-123456", util.redact("Authorization: Token SECRET-TOKEN-123456"))

    def test_pacing_follows_remaining_quota(self):
        now = time.mktime((2026, 12, 11, 12, 0, 0, 0, 0, -1))
        self.assertEqual(v1_min_interval({}, 1800, now), 1800)
        self.assertEqual(v1_min_interval({"remaining": 100000, "at": now}, 1800, now), 1800)
        slow = v1_min_interval({"remaining": 50, "at": now}, 1800, now)     # ~20 jours / 38 appels utilisables
        self.assertGreater(slow, 40000)
        jan = time.mktime((2027, 1, 1, 12, 0, 0, 0, 0, -1))
        self.assertEqual(v1_min_interval({"remaining": 5, "at": now}, 1800, jan), 1800)   # nouveau mois : remis a zero


class EstimateV1Tests(unittest.TestCase):
    def snap(self, calc=V1_CALC, coins=V1_COINS, ts=None):
        return Snapshot("whattomine-v1", ts or time.time(), {"USD": 100000.0, "EUR": 92000.0}, coins=coins,
                        results={str(r["id"]): r for r in calc})

    def test_revenue_from_api_with_our_fees(self):
        e = estimate_v1(profile(), self.snap(), wallet=RVN_ADDR)
        self.assertEqual(e.excluded, "")
        self.assertAlmostEqual(e.usd_day, 0.18 * 0.99 * 0.99, places=6)
        self.assertAlmostEqual(e.coins_day, 9.0 * 0.99 * 0.99, places=6)
        self.assertAlmostEqual(e.eur_day, e.usd_day / 100000 * 92000, places=9)
        self.assertEqual(e.details["source"], "whattomine-v1")

    def test_inconsistent_api_revenue_excluded(self):
        bad = [{"id": 234, "estimated_rewards": 9.0, "revenue": 1.8, "profit": 1.8}]      # x10 : unite douteuse
        self.assertIn("incoherent", estimate_v1(profile(), self.snap(bad), wallet=RVN_ADDR).excluded)

    def test_network_share_guard(self):
        e = estimate_v1(profile(hashrate=25, hashrate_unit="TH"), self.snap(), wallet=RVN_ADDR)
        self.assertIn("unite incoherente", e.excluded)

    def test_exclusions(self):
        self.assertIn("adresse", estimate_v1(profile(), self.snap(), wallet=None).excluded)
        self.assertIn("absente", estimate_v1(profile(coin="Pearl", tag="PRL", algorithm="PearlHash"), self.snap(), wallet="x").excluded)
        self.assertIn("algorithme different", estimate_v1(profile(algorithm="Etchash"), self.snap(), wallet="x").excluded)
        lag = [dict(V1_COINS[0], lagging=True)]
        self.assertIn("retard", estimate_v1(profile(), self.snap(coins=lag), wallet="x").excluded)
        self.assertIn("perimee", estimate_v1(profile(), self.snap(ts=time.time() - 99999), wallet="x").excluded)
        self.assertIn("liquidite", estimate_v1(profile(), self.snap(), wallet="x", min_volume_btc=100).excluded)
        self.assertIn("calculate", estimate_v1(profile(), self.snap(calc=[]), wallet="x").excluded)


class QuoteServiceTests(TmpHome):
    def setUp(self):
        super().setUp()
        self.store = Store()
        self.addCleanup(self.store.close)
        self.srv = FakeV1()
        self.legacy_error = None

    def fetch(self, url, ua):
        if "coinbase" in url:
            return FIAT
        if self.legacy_error:
            raise self.legacy_error
        return wtm_payload()

    def svc(self, source="auto", token=None):
        q = dict(cfgmod.DEFAULTS["quotes"], source=source)
        return QuoteService(q, {"whattomine_token": token} if token else {}, self.store, fetch=self.fetch, opener=self.srv)

    def test_auto_without_token_uses_legacy(self):
        s = self.svc()
        snap = s.fetch_snapshot([profile()])
        self.assertEqual(snap.source, "whattomine-legacy")
        self.assertEqual(self.srv.requests, [])
        self.assertEqual({c["tag"] for c in snap.catalog}, {"RVN", "ERG"})

    def test_auto_with_token_uses_v1_and_paces_calls(self):
        s = self.svc(token="tok")
        self.assertEqual(s.plan(time.time()), "whattomine-v1")
        snap = s.fetch_snapshot([profile()])
        self.assertEqual(snap.source, "whattomine-v1")
        self.assertEqual(set(snap.results), {"234", "340"})
        self.assertIsNone(s.plan(time.time() + 60))                   # quota menage : pas de nouvel appel avant 30 min
        gap = s.interval(time.time())
        self.assertGreaterEqual(gap, 1800)                           # >= v1_min_interval_s, allonge si quota faible
        self.assertIsNone(s.plan(time.time() + gap - 60))
        self.assertEqual(s.plan(time.time() + gap + 1), "whattomine-v1")
        self.assertGreaterEqual(s.stale_s(time.time()), 3600)       # cotation v1 valable sur l'intervalle

    def test_auto_falls_back_to_legacy_on_quota(self):
        self.srv.fail = (429, {"Retry-After": "3600"})
        s = self.svc(token="tok")
        snap = s.fetch_snapshot([profile()])
        self.assertEqual(snap.source, "whattomine-legacy")
        self.assertIn("repli", s.status["fallback"])
        self.assertEqual(s.plan(time.time()), "whattomine-legacy")   # jeton bloque -> legacy sans appel v1

    def test_auto_rejected_token_falls_back_without_hammering(self):
        self.srv.fail = (403, {})
        s = self.svc(token="tok")
        self.assertEqual(s.fetch_snapshot([profile()]).source, "whattomine-legacy")
        n = len(self.srv.requests)
        self.assertEqual(s.plan(time.time() + 600), "whattomine-legacy")
        s.fetch_snapshot([profile()], s.plan(time.time()))
        self.assertEqual(len(self.srv.requests), n)                  # API v1 non re-sollicitee

    def test_forced_v1_never_falls_back(self):
        self.srv.fail = (401, {})
        with self.assertRaises(AuthError):
            self.svc("whattomine-v1", token="tok").fetch_snapshot([profile()])

    def test_legacy_obsolete_detected(self):
        self.legacy_error = http_error("https://whattomine.com/coins.json", 410)
        s = self.svc()
        with self.assertRaises(SourceObsolete):
            s.fetch_snapshot([profile()])
        self.assertIn("410", s.status["obsolete"])
        self.legacy_error = None
        s2 = self.svc()
        s2.fetch = lambda url, ua: FIAT if "coinbase" in url else {"data": []}      # format change
        with self.assertRaises(SourceObsolete):
            s2.fetch_snapshot([profile()])

    def test_snapshot_roundtrip(self):
        snap = self.svc(token="tok").fetch_snapshot([profile()])
        again = Snapshot.from_dict(json.loads(json.dumps(snap.to_dict())))
        self.assertEqual(again.results.keys(), snap.results.keys())
        self.assertAlmostEqual(estimate_v1(profile(), again, wallet=RVN_ADDR).usd_day,
                               estimate_v1(profile(), snap, wallet=RVN_ADDR).usd_day)


class CatalogTests(unittest.TestCase):
    def test_algorithm_compatibility_from_readmes(self):
        self.assertEqual(catalog.compatible_miners("PearlHash"), ["srbminer"])
        self.assertEqual(catalog.compatible_miners("Autolykos"), ["rigel", "lolminer"])
        self.assertEqual(catalog.compatible_miners("KawPow"), ["rigel", "srbminer"])
        self.assertEqual(catalog.compatible_miners("ProgPowZ"), ["rigel", "srbminer"])
        self.assertEqual(catalog.compatible_miners("Equihash (144,5)"), ["lolminer"])
        self.assertEqual(catalog.compatible_miners("SHA-256"), [])               # ASIC : jamais declare compatible
        self.assertEqual(catalog.compatible_miners("AlgoInventee"), [])

    def test_classification(self):
        cfg = cfgmod._merge(cfgmod.DEFAULTS, {"wallets": {"RVN": {"address": RVN_ADDR}}})
        cfg["profiles"] = [profile(), profile(id="erg", coin="Ergo", tag="ERG", algorithm="Autolykos", enabled=False,
                                              hashrate=0, exe="/nulle/part/rigel.exe")]
        from smartmining.profit import Estimate
        ests = [Estimate("rvn", "Ravencoin", "RVN", "KawPow", usd_day=0.17, eur_day=0.16),
                Estimate("erg", "Ergo", "ERG", "Autolykos", excluded="profil desactive")]
        cat = [{"name": "Ravencoin", "tag": "RVN", "algorithm": "KawPow"}, {"name": "Ergo", "tag": "ERG", "algorithm": "Autolykos"},
               {"name": "Neoxa", "tag": "NEOX", "algorithm": "KawPow"}, {"name": "Bitcoin", "tag": "BTC", "algorithm": "SHA-256"},
               {"name": "Test", "tag": "TST", "algorithm": "KawPow", "testing": True},
               {"name": "Nicehash-Autolykos", "tag": "NICEHASH", "algorithm": "Autolykos"},
               {"name": "Nicehash-BeamV3", "tag": "NICEHASH", "algorithm": "BeamHashIII"}]
        v = catalog.classify(cfg, ests, cat, indicative={"NEOX": 0.05}, templates=catalog.load_templates())
        self.assertEqual([p["id"] for p in v["operational"]], ["rvn"])
        erg = next(p for p in v["incomplete"] if p["id"] == "erg")
        self.assertEqual(erg["manque"], ["active", "wallet", "benchmark", "mineur"])
        prl = next(p for p in v["incomplete"] if p["id"] == "prl-srb")
        self.assertEqual(prl["status"], "modele")
        self.assertIn("benchmark", prl["manque"])
        self.assertNotIn("pool", prl["manque"])                                    # pool officiel integre
        det = {d["tag"]: d for d in v["detected"]}
        self.assertEqual(set(det), {"RVN", "ERG", "NEOX"})            # BTC (ASIC), coin de test et NiceHash exclus
        self.assertIsNone(det["NEOX"]["profile"])
        self.assertEqual(det["NEOX"]["same_algo_benchmark"], "rvn")
        self.assertEqual(v["detected_total"], 5)
        txt = catalog.text(v)
        self.assertIn("INDICATIF", txt)
        self.assertIn("OPERATIONNELS (1)", txt)


class PearlPoolTests(unittest.TestCase):
    """Pool PRL officiel (README pearlfortune/pearl-miner, section Third-Party Mining Software > SRBMiner)."""

    def tpl(self):
        return next(t for t in catalog.load_templates() if t["id"] == "prl-srb")

    def test_official_pool_endpoints(self):
        urls = [p["url"] for p in self.tpl()["pools"]]
        self.assertEqual(urls, ["stratum+tcp://global.pearlfortune.org:8888", "stratum+tcp://jp.pearlfortune.org:8888"])

    def test_rendered_args_match_documented_srbminer_command(self):
        t = self.tpl()
        p = cfgmod._merge(cfgmod.PROFILE_DEFAULTS, dict(t, exe="SRBMiner-MULTI.exe", enabled=True, hashrate=140,
                                                         hashrate_unit="TH", worker="rig1"))
        cfgmod.validate_profile(p)
        args = cfgmod.render_args(p, "PRLADDRESS", t["pools"][0]["url"], cfgmod.DEFAULTS["thermal"])
        # Commande officielle : SRBMiner-MULTI.exe --disable-cpu --algorithm pearlhash
        #                       --pool global.pearlfortune.org:8888 --wallet YOUR_PRL_ADDRESS
        pairs = dict(zip(args[::1], args[1::1]))
        self.assertIn("--disable-cpu", args)
        self.assertEqual(pairs["--algorithm"], "pearlhash")
        self.assertEqual(pairs["--pool"], "global.pearlfortune.org:8888")         # sans prefixe, comme l'exemple
        self.assertEqual(pairs["--wallet"], "PRLADDRESS.rig1")                     # modele HiveOS : %WAL%.%WORKER_NAME%
        self.assertNotIn("ssl", " ".join(args).lower())                             # protocole de l'exemple conserve

    def test_reference_hashrate_never_prefilled(self):
        t = self.tpl()
        self.assertNotIn("hashrate", t)                                             # benchmark reel obligatoire
        self.assertEqual(t["reference_hashrate"]["usage"], "controle de coherence uniquement")


if __name__ == "__main__":
    unittest.main()
