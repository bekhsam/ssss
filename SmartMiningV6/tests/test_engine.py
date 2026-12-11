"""Tests d'integration du moteur : vrais sous-processus (faux mineur avec API HTTP), vraie base SQLite,
capteurs/detecteurs/cotations injectes. Scenarios : observation, lancement, Gaming Mode, thermique,
bascule, plantage/blocage, donnees perimees, coupure reseau, pause persistante, reprise apres crash."""
import json
import subprocess
import sys
import time
import unittest

from helpers import ERG_ADDR, FAKE_MINER, FIAT, RVN_ADDR, STARTUP_TIMEOUT, TmpHome, free_port, wait_until, wtm_payload

from smartmining import config as cfgmod
from smartmining.db import Store
from smartmining.engine import Engine
from smartmining.gaming import GameDetector
from smartmining.network import NetworkWatchdog
from smartmining.telemetry import GpuSample


class FakeSensors:
    def __init__(self):
        self.core, self.mem, self.hot, self.fail = 60.0, 70.0, 70.0, False
        self.hwinfo_error = ""
        self.miner_mem = None

    def set_miner_mem(self, v, ts):
        self.miner_mem = v

    def read(self):
        if self.fail:
            return None, {"error": "nvidia-smi absent"}
        mem = self.mem if self.mem is not None else self.miner_mem
        return GpuSample(ts=time.time(), name="RTX 3080 Ti", core=self.core, mem=mem, hotspot=self.hot, power=300,
                         power_limit=350, power_default=350, power_min=100, power_max=400, fan=60, util=99,
                         sources={"mem": "test"}), {}


class FakeNv:
    def __init__(self):
        self.calls = []
        self.last_error = ""

    def set_power_limit(self, w):
        self.calls.append(("pl", w))
        return True

    def lock_core_clock(self, m):
        self.calls.append(("lgc", m))
        return True

    def reset_clocks(self):
        self.calls.append(("rgc",))
        return True


class FakeTelegram:
    def __init__(self):
        self.msgs = []

    def send(self, t, chat_id=None):
        self.msgs.append(t)

    def alert(self, k, t):
        self.msgs.append("ALERT " + t)

    def stop(self):
        pass


def prof(pid, coin, tag, algo, hashrate, mode="normal"):
    return {"id": pid, "coin": coin, "tag": tag, "algorithm": algo, "miner": "rigel", "exe": sys.executable, "enabled": True,
            "hashrate": hashrate, "hashrate_unit": "MH", "api_port": free_port(), "pool_fee": 0.01, "miner_fee": 0.01,
            "pools": [{"url": "stratum+tcp://127.0.0.1:1"}, {"url": "stratum+tcp://127.0.0.1:2"}],
            "args": [FAKE_MINER, "--api-port", "{api_port}", "--mode", mode, "--wallet", "{wallet}", "-o", "{pool}"]}


class EngineTest(TmpHome):
    def setUp(self):
        super().setUp()
        self.quotes = wtm_payload()
        self.fetch_fail = False
        self.procs = []
        self.store = Store()
        self.addCleanup(self.store.close)

    def fetch(self, url, ua):
        if self.fetch_fail:
            raise OSError("reseau coupe")
        if "coinbase" in url:
            return FIAT
        if "2miners" in url:
            return self.pool_data
        return self.quotes

    def make(self, authorized=True, rvn_mode="normal", **over):
        cfg = cfgmod._merge(cfgmod.DEFAULTS, {
            "mining_authorized": authorized,
            "wallets": {"RVN": {"address": RVN_ADDR}, "ERG": {"address": ERG_ADDR}},
            "profiles": [prof("rvn", "Ravencoin", "RVN", "KawPow", 25, rvn_mode), prof("erg", "Ergo", "ERG", "Autolykos", 10)],
            "thermal": {"miner_probation_s": 1},
            "network": {"dns_test_hosts": []},
            "watchdog": {"restart_backoff_s": [1, 1, 1], "max_restarts_per_hour": 3},
        })
        cfg = cfgmod._merge(cfg, over)
        cfg["profiles"] = [cfgmod._merge(cfgmod.PROFILE_DEFAULTS, p) for p in cfg["profiles"]]
        cfgmod.validate(cfg)
        self.sensors = FakeSensors()
        self.det = GameDetector(dict(cfg["gaming"], detect_gamepad=False, detect_fullscreen=False, detect_gpu_3d=False),
                                processes=lambda: self.procs)
        self.nv = FakeNv()
        net = NetworkWatchdog(cfg["network"], self.store, probe=lambda h, p, t: (5.0, 1.0, ""))
        e = Engine(cfg, self.store, sensors=self.sensors, detector=self.det, net=net, nvctl=self.nv, fetch=self.fetch,
                   start_threads=False)
        e.telegram = FakeTelegram()
        e.notify = lambda t: e.telegram.send(t)
        e.notify_alert = lambda k, t: (self.store.event("alert", detail=t), e.telegram.alert(k, t))
        self.addCleanup(e.shutdown, "fin de test")
        e.recover()
        e.refresh_quotes()
        return e

    def run_ticks(self, e, seconds, now0=None, step=0.5):
        t_end = time.time() + seconds
        while time.time() < t_end:
            e.tick(None if now0 is None else now0 + (time.time() - (t_end - seconds)))
            time.sleep(step)

    def tick_until(self, e, cond, timeout=STARTUP_TIMEOUT, step=0.2):
        """Boucle reelle du moteur jusqu'a une condition observable (jamais une duree fixe)."""
        return wait_until(lambda: (e.tick(), cond())[1], timeout=timeout, step=step)

    def events(self, kind):
        return self.store.query("select coin, detail from events where kind=?", (kind,))

    # ------------------------------------------------------------------
    def test_observation_mode_never_launches(self):
        e = self.make(authorized=False)
        self.run_ticks(e, 1.0)
        self.assertIsNone(e.miner)
        self.assertIn("OBSERVATION", e.status_reason)
        self.assertEqual(len([x for x in e.estimates if not x.excluded]), 2)
        self.assertEqual(self.events("start"), [])

    def test_launch_best_and_measure(self):
        e = self.make()
        self.tick_until(e, lambda: e.miner is not None and e.miner.health.accepted > 0)
        self.assertIsNotNone(e.miner)
        best = max(e.scores, key=e.scores.get)
        self.assertEqual(e.miner.profile["id"], best)
        self.assertGreater(e.miner.health.accepted, 0)
        self.assertIn(RVN_ADDR if best == "rvn" else ERG_ADDR, " ".join(e.miner.cmd))
        snap = json.loads(json.dumps(e.snapshot(), default=str))
        self.assertEqual(snap["mining"]["profile"], best)
        self.assertTrue(self.store.query("select count(*) from telemetry")[0][0] >= 1)
        self.assertIn("MINAGE", e.status_text())
        for c in ("/status", "/profit", "/wallet", "/gpu", "/network", "/report"):
            self.assertTrue(e.command(c))

    def test_gaming_mode_stops_restores_and_resumes(self):
        e = self.make()
        now = time.time()
        e.tick(now)
        self.assertIsNotNone(e.miner)
        pid = e.miner.pid
        self.procs.append((999, "C:\\XboxGames\\Jeu\\Content\\jeu.exe"))
        e.tick(now + 2)
        self.assertIsNone(e.miner)
        self.assertTrue(self.events("gaming_stop"))
        self.assertIn(("pl", 350), self.nv.calls)                  # parametres GPU d'origine restaures
        self.assertFalse(subprocess.run(["kill", "-0", str(pid)], capture_output=True).returncode == 0)
        self.procs.clear()
        e.tick(now + 30)
        self.assertIsNone(e.miner)                                  # delai de 60 s
        e.tick(now + 63)
        self.assertIsNone(e.miner)                                  # nouvelle analyse avant reprise (15 s)
        e.tick(now + 80)
        self.assertIsNotNone(e.miner)
        self.assertTrue(any("Gaming" in m for m in e.telegram.msgs))

    def test_thermal_stop_and_resume(self):
        e = self.make()
        now = time.time()
        e.tick(now)
        self.sensors.mem = 91
        e.tick(now + 2)
        self.assertIsNone(e.miner)
        self.assertTrue(self.events("thermal_stop"))
        self.sensors.mem = 85                                       # hysteresis : reste bloque
        e.tick(now + 4)
        self.assertIsNone(e.miner)
        self.sensors.mem = 75
        e.tick(now + 6)
        self.assertIsNotNone(e.miner)
        self.assertTrue(any("VRAM" in m for m in e.telegram.msgs))

    def test_missing_telemetry_blocks(self):
        e = self.make()
        self.sensors.fail = True
        e.tick()
        self.assertIsNone(e.miner)
        self.assertIn("thermique", e.status_reason)

    def test_vram_only_from_miner(self):
        probation = cfgmod.DEFAULTS["thermal"]["miner_probation_s"]          # 45 s : valeur reelle
        e = self.make(thermal={"miner_probation_s": probation})
        self.sensors.mem = None            # GeForce : nvidia-smi N/A, pas de HWiNFO
        e.tick()
        m = e.miner
        self.assertIsNotNone(m)
        # Pendant la probation (horloge reelle) : on attend que l'API du mineur remonte la VRAM.
        self.tick_until(e, lambda: self.sensors.miner_mem is not None)
        self.assertIs(e.miner, m)          # aucun arret pendant la probation
        # Fin de probation (horloge simulee) : la VRAM lue via le mineur suffit, minage maintenu.
        e.tick(m.started + probation + 5)
        self.assertIs(e.miner, m)          # le mineur remonte 70 °C : minage maintenu apres la probation
        self.assertFalse(e.last_verdict.blocked, e.last_verdict.reasons)
        self.assertEqual(self.sensors.miner_mem, 70)

    def test_vram_from_miner_used_in_same_tick(self):
        """Regression : la VRAM lue dans l'API du mineur est prise en compte dans le MEME tour (pas un tour de retard)."""
        e = self.make(thermal={"miner_probation_s": 45})
        self.sensors.mem = None
        e.tick()
        m = e.miner
        from smartmining.miners import fetch_stats
        self.assertTrue(wait_until(lambda: fetch_stats(m.api_url).ok))   # API prete, moteur non sollicite
        self.assertIsNone(self.sensors.miner_mem)
        e.tick(m.started + 50)             # un seul tour, apres la probation
        self.assertEqual(self.sensors.miner_mem, 70)
        self.assertIs(e.miner, m)
        self.assertFalse(e.last_verdict.blocked, e.last_verdict.reasons)

    def test_vram_never_readable_stops(self):
        e = self.make(rvn_mode="silent")
        e.scores = {"rvn": 1.0}
        e.estimates = [x for x in e.estimates if x.profile == "rvn"]
        self.sensors.mem = None
        now = time.time()
        e.tick(now)
        self.assertIsNotNone(e.miner)
        time.sleep(1.2)
        e.tick(e.miner.started + 2)
        self.assertIsNone(e.miner)
        e.tick(now + 4)
        self.assertIsNone(e.miner)         # pas de relance en boucle (attente 15 min)

    def test_switch_after_confirmation(self):
        e = self.make(switching={"confirm_s": 300, "min_run_s": 120})
        now = time.time()
        e.tick(now)
        e.miner.startup_grace_s = 10**6     # horloge simulee : la sante du mineur n'est pas evaluee ici
        first = e.miner.profile["id"]
        other = "erg" if first == "rvn" else "rvn"
        coin = "Ergo" if other == "erg" else "Ravencoin"
        c = dict(self.quotes["coins"][coin])
        c["exchange_rate"] = c["exchange_rate24"] = c["exchange_rate"] * 50
        self.quotes = wtm_payload(**{coin: c})
        e.refresh_quotes()
        e.tick(now + 10)
        self.assertEqual(e.miner.profile["id"], first)              # duree minimale
        e.tick(now + 130)
        self.assertEqual(e.miner.profile["id"], first)              # confirmation en cours (depuis +10)
        e.tick(now + 309)
        self.assertEqual(e.miner.profile["id"], first)
        e.tick(now + 311)
        self.assertEqual(e.miner.profile["id"], other)
        self.assertTrue(self.events("switch"))

    def test_crash_backoff_and_block(self):
        e = self.make(rvn_mode="crash")
        e.scores.pop("erg", None)
        self.quotes["coins"].pop("Ergo")
        e.refresh_quotes()
        # 3 cycles demarrage -> plantage -> temporisation : duree variable selon la machine, on attend le blocage
        self.tick_until(e, lambda: e.blocked_profiles.get("rvn"), timeout=3 * STARTUP_TIMEOUT)
        self.assertTrue(self.events("crash"))
        self.assertIn("rvn", e.blocked_profiles)
        self.assertTrue(any("bloque" in m for m in e.telegram.msgs))
        self.assertEqual(len(self.events("crash")), 3)        # exactement max_restarts_per_hour pannes
        self.assertEqual(len(self.events("start")), 3)
        self.assertIsNone(e.miner)
        for _ in range(5):                                    # aucun relancement pendant le blocage
            e.tick()
        self.assertEqual(len(self.events("start")), 3)

    # ---------------------------------------------------- relances bornees (meme a travers les redemarrages)
    def _crash_only_rvn(self, e):
        e.scores.pop("erg", None)
        self.quotes["coins"].pop("Ergo", None)
        e.refresh_quotes()

    def test_failure_state_survives_engine_restart(self):
        e = self.make(rvn_mode="crash")
        self._crash_only_rvn(e)
        self.tick_until(e, lambda: len(self.events("crash")) >= 2, timeout=3 * STARTUP_TIMEOUT)
        self.assertNotIn("rvn", e.blocked_now())
        e.shutdown("redemarrage simule par le watchdog")
        e2 = self.make(rvn_mode="crash")                     # nouveau moteur, meme base SQLite
        self._crash_only_rvn(e2)
        self.assertEqual(len(e2.failures["rvn"]), 2)          # compteurs repris, pas remis a zero
        self.tick_until(e2, lambda: "rvn" in e2.blocked_now(), timeout=3 * STARTUP_TIMEOUT)
        self.assertEqual(len(self.events("crash")), 3)        # le 3e plantage suffit a bloquer
        e2.shutdown("fin")
        e3 = self.make(rvn_mode="crash")
        self.assertIn("rvn", e3.blocked_now())                # blocage toujours actif apres redemarrage
        for _ in range(5):
            e3.tick()
        self.assertIsNone(e3.miner)
        self.assertEqual(len(self.events("start")), 3)

    def test_escalation_to_permanent_block(self):
        e = self.make(watchdog={"max_blocks_per_day": 2, "block_s": 60})
        now = time.time()
        for i in range(3):                                    # 1er blocage (3 pannes)
            e._failure("rvn", now + i, "test")
        self.assertAlmostEqual(e.blocked_profiles["rvn"], now + 2 + 60)
        for i in range(3):                                    # apres expiration : 2e blocage -> definitif
            e._failure("rvn", now + 100 + i, "test")
        self.assertIn("rvn", e.blocked_now(now + 10 * 86400))  # toujours bloque 10 jours plus tard
        self.assertTrue(self.events("blocked_permanent"))
        self.assertTrue(any("DEFINITIVEMENT" in m for m in e.telegram.msgs))
        e.shutdown("fin")
        e2 = self.make()
        self.assertIn("rvn", e2.blocked_now(time.time() + 10 * 86400))   # persistant
        e2.tick()
        self.assertNotEqual(e2.miner and e2.miner.profile["id"], "rvn")
        self.assertIn("rvn", e2.command("/unblock"))           # deblocage manuel uniquement
        self.assertEqual(e2.blocked_now(), {})
        self.assertEqual(e2.failures, {})

    def test_bounded_relaunches_per_day(self):
        """Pire cas : mineur qui plante toujours. Nombre total de lancements borne sur 48 h simulees."""
        e = self.make(watchdog={"max_restarts_per_hour": 3, "max_blocks_per_day": 3, "block_s": 3600})
        now = time.time()
        launches = 0
        t = now
        while t < now + 2 * 86400:
            if "rvn" not in e.blocked_now(t) and t >= e.next_launch_at:
                launches += 1
                e._failure("rvn", t, "plantage simule")
            t += 30
        self.assertEqual(launches, 3 * 3)                     # 3 pannes x 3 blocages, puis plus jamais
        self.assertIn("rvn", e.blocked_now(now + 365 * 86400))

    def test_failure_state_thread_safe_with_dashboard_reads(self):
        """Le tableau de bord et le thread des cotations lisent les blocages pendant que la boucle les ecrit."""
        import threading
        e = self.make(watchdog={"max_restarts_per_hour": 2, "max_blocks_per_day": 24})
        errors, stop = [], threading.Event()

        def reader():
            while not stop.is_set():
                try:
                    e.blocked_now()
                    e.catalog_view()
                    e._save_failure_state()
                except Exception as exc:          # pragma: no cover - c'est ce qu'on verifie
                    errors.append(exc)
        ths = [threading.Thread(target=reader) for _ in range(3)]
        for t in ths:
            t.start()
        t0 = time.time()
        for i in range(400):
            e._failure(f"p{i % 7}", t0 + i, "test")
        stop.set()
        for t in ths:
            t.join()
        self.assertEqual(errors, [])

    def test_unconfirmed_launch_counts_as_failure_after_engine_death(self):
        e = self.make()
        self.store.set("miner_process", {"pid": None, "exe": None, "profile": "rvn", "ts": time.time(), "confirmed": False})
        e.recover()
        self.assertEqual(len(e.failures["rvn"]), 1)
        self.store.set("miner_process", {"pid": None, "exe": None, "profile": "rvn", "ts": time.time(), "confirmed": True})
        e.recover()
        self.assertEqual(len(e.failures["rvn"]), 1)           # un mineur confirme (shares acceptees) n'est pas une panne

    def test_launch_confirmed_after_first_share(self):
        e = self.make()
        self.tick_until(e, lambda: (self.store.get("miner_process") or {}).get("confirmed"))
        self.assertTrue(self.store.get("miner_process")["confirmed"])

    def test_cli_unblock_request(self):
        e = self.make()
        e._failure("rvn", time.time(), "x")
        e.blocked_profiles["rvn"] = time.time() + 3600
        self.store.set("unblock_request", time.time())
        e.tick()
        self.assertEqual(e.blocked_now(), {})
        self.assertIsNone(self.store.get("unblock_request"))
        self.assertTrue(self.events("unblock"))

    # ---------------------------------------------------- sources de cotation et catalogue
    def test_obsolete_legacy_source_alerts_and_invents_nothing(self):
        import io, urllib.error
        e = self.make()
        before = dict(e.scores)
        def gone(url, ua):
            if "coinbase" in url:
                return FIAT
            raise urllib.error.HTTPError(url, 410, "Gone", {}, io.BytesIO(b""))
        e.qsvc.fetch = gone
        e.refresh_quotes()
        self.assertTrue(any("obsolete" in m for m in e.telegram.msgs))
        self.assertEqual(e.scores, before)                                 # rien d'invente, rien de modifie
        self.assertIn("410", e.qsvc.status["obsolete"])

    def test_engine_uses_v1_when_token_present(self):
        from test_sources import FakeV1
        e = self.make()
        srv = FakeV1()
        e.secrets["whattomine_token"] = "tok"
        e.qsvc.opener = srv
        e.refresh_quotes()
        self.assertEqual(e.qsnap.source, "whattomine-v1")
        rvn = next(x for x in e.estimates if x.profile == "rvn")
        self.assertEqual(rvn.details["source"], "whattomine-v1")
        self.assertAlmostEqual(rvn.usd_day, 0.18 * 0.99 * 0.99, places=6)
        calls = len(srv.requests)
        e.refresh_quotes()                                                 # avant l'intervalle : aucun appel
        self.assertEqual(len(srv.requests), calls)
        snap = e.snapshot()
        self.assertEqual(snap["quotes_source"]["source"], "whattomine-v1")
        self.assertEqual(snap["quotes_source"]["quota"]["remaining"], 990)

    def test_catalog_new_coin_notified_once_with_indicative_estimate(self):
        e = self.make()                                                    # 1re synchro : silencieuse
        self.assertFalse(any("Crypto compatible" in m for m in e.telegram.msgs))
        neox = {"id": 999, "tag": "NEOX", "algorithm": "KawPow", "block_time": 60, "block_reward": 500, "block_reward24": 500,
                "nethash": 1e12, "exchange_rate": 1e-9, "exchange_rate24": 1e-9, "exchange_rate_vol": 0.5,
                "lagging": False, "timestamp": time.time()}
        btc = {"id": 1, "tag": "BTC", "algorithm": "SHA-256", "block_time": 600, "block_reward": 3.125, "block_reward24": 3.125,
               "nethash": 6e20, "exchange_rate": 1, "exchange_rate24": 1, "exchange_rate_vol": 1000, "lagging": False,
               "timestamp": time.time()}
        self.quotes = wtm_payload(Neoxa=neox, Bitcoin=btc)
        e.refresh_quotes()
        e.refresh_quotes()
        msgs = [m for m in e.telegram.msgs if "Crypto compatible" in m]
        self.assertEqual(len(msgs), 1)                                     # une seule fois
        self.assertIn("NEOX", msgs[0])
        self.assertIn("INDICATIVE", msgs[0])
        self.assertNotIn("BTC", " ".join(msgs))                            # SHA-256 : ASIC, non compatible
        self.assertIn("NEOX", e.indicative)
        self.assertNotIn("indicatif-NEOX", e.scores)                       # jamais candidat au minage
        view = e.snapshot()["catalog"]
        self.assertEqual({p["id"] for p in view["operational"]}, {"rvn", "erg"})
        self.assertIn("prl-srb", {p["id"] for p in view["incomplete"]})
        txt = e.command("/profit")
        self.assertIn("OPERATIONNELS (2)", txt)
        self.assertIn("DETECTEES", txt)

    def test_stale_quotes_grace_then_stop(self):
        e = self.make(quotes={"stale_s": 300, "keep_current_grace_s": 1000})
        now = time.time()
        e.tick(now)
        cur = e.miner.profile["id"]
        self.fetch_fail = True
        e.refresh_quotes()
        self.assertTrue(self.events("quotes_failed"))
        e.tick(now + 600)                                          # perime mais dans le delai de grace
        self.assertEqual(e.miner.profile["id"], cur)
        e.tick(now + 1200)
        self.assertIsNone(e.miner)

    def test_network_outage_recorded(self):
        e = self.make()
        e.net._probe = lambda h, p, t: (None, None, "dns: echec")
        e.probe_network()
        self.assertFalse(e.net.online)
        self.assertTrue(self.events("network_coupure"))
        e.net._probe = lambda h, p, t: (5.0, 1.0, "")
        e.probe_network()
        self.assertTrue(e.net.online)

    def test_stall_switches_pool(self):
        e = self.make(rvn_mode="stall")
        e.scores = {"rvn": 1.0}
        now = time.time()
        e.tick(now)
        first_pool = e.current_pool
        e.miner.startup_grace_s = 0
        e.miner.stall_timeout_s = 1
        time.sleep(1.5)
        e.tick(now + 2)
        self.assertTrue(self.events("stall"))
        self.assertIn(first_pool, e.bad_pools)
        e.scores = {"rvn": 1.0}
        e.tick(now + 10)
        self.assertNotEqual(e.current_pool, first_pool)            # pool de secours

    def test_pause_persists_across_restart(self):
        e = self.make()
        e.tick()
        e.pause("test")
        e.tick()
        self.assertIsNone(e.miner)
        e.shutdown()
        e2 = self.make()
        e2.tick()
        self.assertIsNone(e2.miner)
        self.assertEqual(e2.status_reason, "pause manuelle")
        e2.resume("test")
        e2.tick(time.time() + 1)
        self.assertIsNotNone(e2.miner)

    def test_crash_recovery_kills_orphan_and_closes_sessions(self):
        orphan = subprocess.Popen([sys.executable, FAKE_MINER, "--mode", "silent"])
        self.addCleanup(lambda: orphan.poll() is None and orphan.kill())
        self.store.set("miner_process", {"pid": orphan.pid, "exe": sys.executable, "profile": "rvn"})
        self.store.open_session("rvn", "RVN", 1.0)
        self.store.set("switcher", {"current": "rvn", "current_since": 1.0, "history": []})
        e = self.make()
        orphan.wait(timeout=10)
        self.assertTrue(self.events("orphan_killed"))
        self.assertEqual(self.store.query("select count(*) from sessions where stop is null")[0][0], 0)
        self.assertEqual(e.switcher.current, "rvn")                # etat restaure depuis SQLite

    def test_payout_notification(self):
        self.pool_data = {"stats": {"balance": 1e8, "immature": 0, "paid": 0}, "payments": [{"amount": 5e8, "timestamp": 1, "tx": "old"}]}
        e = self.make(profiles=[])
        p = prof("rvn", "Ravencoin", "RVN", "KawPow", 25)
        p["payout"] = {"type": "2miners", "name": "2Miners", "url": "https://rvn.2miners.com/api/accounts/{wallet}", "amount_divisor": 1e8}
        e.cfg["profiles"] = [cfgmod._merge(cfgmod.PROFILE_DEFAULTS, p)]
        e.poll_pools()
        self.assertFalse(any("Versement" in m for m in e.telegram.msgs))     # historique initial non notifie
        self.pool_data["payments"].append({"amount": 2e8, "timestamp": 2, "tx": "newtx"})
        e.poll_pools()
        self.assertTrue(any("Versement" in m and "newtx" in m for m in e.telegram.msgs))
        self.assertEqual(e.store.stats(86400 * 365 * 60)["paid"]["RVN"]["count"], 2)


if __name__ == "__main__":
    unittest.main()
