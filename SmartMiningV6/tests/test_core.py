"""Tests unitaires : wallets, profit, switcher, config, base SQLite, backtest."""
import json
import sqlite3
import threading
import time
import unittest

from helpers import ERG_ADDR, FIAT, RVN_ADDR, TmpHome, make_b58check, wtm_payload

from smartmining import backtest, config as cfgmod, util, wallets
from smartmining.db import Store
from smartmining.profit import Switcher, estimate, parse_fiat, parse_whattomine, rank


def profile(**kw):
    p = dict(cfgmod.PROFILE_DEFAULTS, id="rvn", coin="Ravencoin", tag="RVN", algorithm="KawPow", miner="rigel",
             exe="/bin/true", enabled=True, hashrate=25, hashrate_unit="MH", pool_fee=0.01, miner_fee=0.01,
             pools=[{"url": "stratum+tcp://rvn.example.org:6060"}], args=["-o", "{pool}", "-u", "{wallet}"])
    p.update(kw)
    return p


class Wallets(unittest.TestCase):
    def test_known_vectors(self):
        self.assertTrue(wallets.validate("ETC", "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed").checksum_verified)
        self.assertFalse(wallets.validate("ETC", "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAeD").ok)
        self.assertTrue(wallets.validate("BTC", "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa").ok)
        self.assertTrue(wallets.validate("BTC", "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq").ok)
        self.assertTrue(wallets.validate("BTC", "bc1p5d7rjq7g6rdk2yhzks9smlaqtedr4dekq08ge8ztwac72sfr9rusxg3297").ok)
        self.assertTrue(wallets.validate("ERG", ERG_ADDR).checksum_verified)
        self.assertTrue(wallets.validate("BCH", "bitcoincash:qpm2qsznhks23z7629mms6s4cwef74vcwvy22gdx6a").ok)

    def test_keccak(self):
        self.assertEqual(wallets.keccak256(b"").hex(), "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470")

    def test_rvn_network(self):
        self.assertTrue(wallets.validate("RVN", RVN_ADDR).ok)
        btc_like = make_b58check(0, bytes(range(20)))
        self.assertFalse(wallets.validate("RVN", btc_like).ok)          # adresse d'un autre reseau
        self.assertFalse(wallets.validate("RVN", RVN_ADDR[:-1] + ("A" if RVN_ADDR[-1] != "A" else "B")).ok)

    def test_corrupted_ergo(self):
        bad = ERG_ADDR[:10] + ("a" if ERG_ADDR[10] != "a" else "b") + ERG_ADDR[11:]
        self.assertFalse(wallets.validate("ERG", bad).ok)

    def test_private_key_refused(self):
        r = wallets.validate("ETC", "0x" + "ab" * 32)
        self.assertFalse(r.ok)
        self.assertIn("CLE PRIVEE", r.message)
        self.assertFalse(wallets.validate("BTC", " ".join(["abandon"] * 12)).ok)

    def test_unknown_coin_excluded_until_format(self):
        self.assertFalse(wallets.validate("PRL", "prl1xyz").ok)
        cfg = {"wallets": {"PRL": {"address": "prl1abcdefghij", "format": {"kind": "regex", "pattern": r"prl1[a-z]{10}"}}}}
        self.assertIsNone(wallets.usable_wallet(cfg, "PRL"))           # checksum non verifie, pas confirme
        cfg["wallets"]["PRL"]["confirmed"] = True
        self.assertEqual(wallets.usable_wallet(cfg, "PRL"), "prl1abcdefghij")

    def test_lowercase_evm_needs_confirmation(self):
        cfg = {"wallets": {"ETC": {"address": "0x5aaeb6053f3e94c9b9a09f33669435e7ef1beaed"}}}
        self.assertIsNone(wallets.usable_wallet(cfg, "ETC"))


class Profit(unittest.TestCase):
    def setUp(self):
        self.now = time.time()
        self.quotes, self.errors = parse_whattomine(wtm_payload(self.now))
        self.fiat = parse_fiat(FIAT)

    def test_formula(self):
        e = estimate(profile(), self.quotes, self.fiat, wallet=RVN_ADDR, price_mode="current", now=self.now)
        gross = 25e6 / 5e12 * 86400 / 60 * 1250
        self.assertAlmostEqual(e.coins_day, gross * 0.99 * 0.99, places=9)
        self.assertAlmostEqual(e.usd_day, e.coins_day * 2e-7 * 100000, places=9)
        self.assertAlmostEqual(e.eur_day, e.coins_day * 2e-7 * 92000, places=9)
        self.assertEqual(e.excluded, "")

    def test_conservative_uses_worst(self):
        q, _ = parse_whattomine(wtm_payload(self.now, Ravencoin={**wtm_payload(self.now)["coins"]["Ravencoin"], "exchange_rate24": 1e-7}))
        e = estimate(profile(), q, self.fiat, wallet=RVN_ADDR, price_mode="conservative", now=self.now)
        self.assertAlmostEqual(e.details["price_btc"], 1e-7)

    def test_units(self):
        a = estimate(profile(hashrate=25, hashrate_unit="MH"), self.quotes, self.fiat, wallet=RVN_ADDR, now=self.now)
        b = estimate(profile(hashrate=25e6, hashrate_unit="H"), self.quotes, self.fiat, wallet=RVN_ADDR, now=self.now)
        self.assertAlmostEqual(a.usd_day, b.usd_day)
        bad = estimate(profile(hashrate=25, hashrate_unit="TH"), self.quotes, self.fiat, wallet=RVN_ADDR, now=self.now)
        self.assertIn("unite incoherente", bad.excluded)

    def test_rejects_reduce(self):
        a = estimate(profile(), self.quotes, self.fiat, wallet=RVN_ADDR, now=self.now)
        b = estimate(profile(), self.quotes, self.fiat, wallet=RVN_ADDR, reject_rate=0.1, now=self.now)
        self.assertAlmostEqual(b.usd_day, a.usd_day * 0.9)

    def test_exclusions(self):
        self.assertIn("adresse", estimate(profile(), self.quotes, self.fiat, wallet=None).excluded)
        self.assertIn("algorithme", estimate(profile(algorithm="Etchash"), self.quotes, self.fiat, wallet="x", now=self.now).excluded)
        self.assertIn("absente", estimate(profile(coin="Pearl", tag="PRL"), self.quotes, self.fiat, wallet="x").excluded)
        self.assertIn("liquidite", estimate(profile(), self.quotes, self.fiat, wallet="x", min_volume_btc=10, now=self.now).excluded)
        self.assertIn("perimee", estimate(profile(), self.quotes, self.fiat, wallet="x", now=self.now + 9999).excluded)
        lag = dict(wtm_payload(self.now)["coins"]["Ravencoin"], lagging=True)
        q, _ = parse_whattomine(wtm_payload(self.now, Ravencoin=lag))
        self.assertIn("lagging", estimate(profile(), q, self.fiat, wallet="x", now=self.now).excluded)

    def test_corrupted_payloads(self):
        with self.assertRaises(ValueError):
            parse_whattomine({"nope": 1})
        with self.assertRaises(ValueError):
            parse_whattomine({"coins": {"X": {"tag": "X"}}})
        q, errs = parse_whattomine(wtm_payload(self.now, Broken={"tag": "BRK", "algorithm": "x", "nethash": "NaN",
                                                                 "block_time": 1, "block_reward": 1, "exchange_rate": 1}))
        self.assertEqual(len(errs), 1)
        with self.assertRaises(ValueError):
            parse_fiat({"data": {"rates": {"USD": "5", "EUR": "4"}}})

    def test_rank_order(self):
        a = estimate(profile(), self.quotes, self.fiat, wallet=RVN_ADDR, now=self.now)
        b = estimate(profile(id="x", coin="Ergo", tag="ERG", algorithm="Autolykos", hashrate=250), self.quotes, self.fiat, wallet="w", now=self.now)
        c = estimate(profile(id="y"), self.quotes, self.fiat, wallet=None)
        r = rank([c, a, b])
        self.assertEqual(r[-1], c)
        self.assertGreaterEqual(r[0].usd_day, r[1].usd_day)


class SwitcherTests(unittest.TestCase):
    def test_start_and_hysteresis(self):
        s = Switcher(0.10, 900, 1800, 8)
        self.assertEqual(s.decide({"A": 1, "B": 0.5}, 0)[0], "A")
        self.assertEqual(s.decide({"A": 1, "B": 1.05}, 50)[0], "A")          # sous la marge de 10 %
        self.assertEqual(s.decide({"A": 1, "B": 2}, 100)[0], "A")            # candidat B depuis t=100
        self.assertEqual(s.decide({"A": 1, "B": 2}, 1000)[0], "A")           # duree minimale (30 min) non atteinte
        self.assertEqual(s.decide({"A": 1, "B": 2}, 1799)[0], "A")
        self.assertEqual(s.decide({"A": 1, "B": 2}, 1800)[0], "B")           # 30 min minees et 15 min confirmees

    def test_confirmation_resets(self):
        s = Switcher(0.10, 900, 0, 8)
        s.decide({"A": 1}, 0)
        s.decide({"A": 1, "B": 2}, 10)
        s.decide({"A": 1, "B": 1.0}, 500)                                     # l'avantage disparait
        self.assertEqual(s.decide({"A": 1, "B": 2}, 920)[0], "A")           # la confirmation repart de 920
        self.assertEqual(s.decide({"A": 1, "B": 2}, 1819)[0], "A")
        self.assertEqual(s.decide({"A": 1, "B": 2}, 1820)[0], "B")

    def test_current_excluded_switches_now(self):
        s = Switcher(0.10, 900, 1800, 8)
        s.decide({"A": 1}, 0)
        self.assertEqual(s.decide({"B": 0.5}, 10)[0], "B")

    def test_max_switches(self):
        s = Switcher(0.0, 0, 0, 2)
        s.decide({"A": 1}, 0)
        t = 1
        seen = []
        for i in range(6):
            sc = {"A": 1 + (i % 2), "B": 2 - (i % 2)}
            seen.append(s.decide(sc, t)[0])
            t += 10
        self.assertLessEqual(len(s.history), 2)

    def test_empty(self):
        self.assertIsNone(Switcher().decide({}, 0)[0])

    def test_state_roundtrip(self):
        s = Switcher()
        s.decide({"A": 1}, 0)
        s2 = Switcher(state=json.loads(json.dumps(s.state())))
        self.assertEqual(s2.current, "A")


class Config(TmpHome):
    def test_defaults_valid(self):
        cfg = cfgmod.load()
        self.assertFalse(cfg["mining_authorized"])
        self.assertEqual(cfg["thermal"]["core_stop"], 75)
        self.assertEqual(cfg["thermal"]["mem_stop"], 90)

    def test_bad_thresholds(self):
        for over in ({"core_stop": 95}, {"core_resume": 73}, {"mem_stop": 120}, {"vram_sources": ["magic"]}):
            util.atomic_write_json(cfgmod.config_path(), {"thermal": over})
            with self.assertRaises(cfgmod.ConfigError, msg=over):
                cfgmod.load()

    def test_corrupted_json(self):
        cfgmod.config_path().write_text("{pas du json")
        with self.assertRaises(ValueError):
            cfgmod.load()

    def test_profile_rules(self):
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.validate_profile(profile(hashrate=0))
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.validate_profile(profile(args=["{evil}"]))
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.validate_profile(profile(pools=[{"url": "http//bad"}]))
        cfgmod.validate_profile(profile())

    def test_render_args(self):
        p = profile(args=["-o", "{pool}", "-u", "{wallet}.{worker}", "--h", "{pool_host}", "tm[{mem_resume}-{mem_stop}]"])
        a = cfgmod.render_args(p, "W", "stratum+tcp://h.example:6060", cfgmod.DEFAULTS["thermal"])
        self.assertEqual(a, ["-o", "stratum+tcp://h.example:6060", "-u", "W.rig1", "--h", "h.example", "tm[80-90]"])

    def test_secrets_roundtrip_and_redaction(self):
        cfgmod.save_secrets({"telegram_token": "123456789:AAAbbbCCCdddEEEfffGGGhhhIIIjjjKKKlll"})
        s = cfgmod.load_secrets()
        self.assertEqual(s["telegram_token"][:9], "123456789")
        self.assertNotIn("AAAbbb", util.redact("url https://api.telegram.org/bot123456789:AAAbbbCCCdddEEEfffGGGhhhIIIjjjKKKlll/getMe"))
        self.assertNotIn("AAAbbb", (self.home / "secrets.dat").read_text())


class DbTests(TmpHome):
    def test_persistence_and_stats(self):
        st = Store()
        self.addCleanup(st.close)
        st.set("switcher", {"current": "A"})
        sid = st.open_session("rvn", "RVN", 2.4)
        st.close_session(sid, "test", 100, 1, 50)
        st.close()
        st2 = Store()
        self.addCleanup(st2.close)
        self.assertEqual(st2.get("switcher"), {"current": "A"})
        s = st2.stats(86400)
        self.assertEqual(s["accepted"], 100)

    def test_dangling_sessions_closed(self):
        st = Store()
        self.addCleanup(st.close)
        st.open_session("rvn", "RVN", 1.0)
        self.assertEqual(st.close_dangling_sessions(), 1)
        self.assertEqual(st.query("select count(*) from sessions where stop is null")[0][0], 0)

    def test_corrupt_db_recovered(self):
        (self.home / "smartmining.sqlite").write_bytes(b"ceci n'est pas une base sqlite" * 100)
        st = Store()
        self.addCleanup(st.close)
        st.event("ok")
        self.assertTrue(list(self.home.glob("smartmining.corrupt-*")))

    def test_concurrent_writes(self):
        st = Store()
        self.addCleanup(st.close)

        def w(i):
            for j in range(50):
                st.event("t", detail=f"{i}-{j}")
        ts = [threading.Thread(target=w, args=(i,)) for i in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(st.query("select count(*) from events where kind='t'")[0][0], 400)

    def test_instance_lock(self):
        a, b = util.InstanceLock("x"), util.InstanceLock("x")
        self.assertTrue(a.acquire())
        # flock est par descripteur : un second descripteur du meme processus est refuse
        self.assertFalse(b.acquire())
        a.release()
        self.assertTrue(b.acquire())
        b.release()


class Backtest(TmpHome):
    def test_synthetic(self):
        r = backtest.run(backtest.synthetic(10))
        self.assertLessEqual(r["revenue_usd"], r["oracle_usd"] + 1e-9)
        self.assertGreater(r["capture_ratio"], 0.5)
        self.assertLessEqual(r["switches_per_day"], 8)

    def test_from_store(self):
        st = Store()
        self.addCleanup(st.close)
        for i in range(20):
            for prof, v in (("a", 1.0), ("b", 1.5 if i > 10 else 0.5)):
                st.execute("insert into quotes(ts,profile,coin,usd_day) values(?,?,?,?)", (1000 + i * 300, prof, prof, v))
        r = backtest.run(backtest.from_store(st), confirm_s=0, min_run_s=0)
        self.assertEqual(r["switches"], 1)

    def test_too_short(self):
        with self.assertRaises(ValueError):
            backtest.run([(0, {"a": 1})])


if __name__ == "__main__":
    unittest.main()
