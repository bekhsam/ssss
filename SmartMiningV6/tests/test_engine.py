"""Tests d'integration du moteur : vrais sous-processus (faux mineur avec API HTTP), vraie base SQLite,
capteurs/detecteurs/cotations injectes. Scenarios : observation, lancement, Gaming Mode, thermique,
bascule, plantage/blocage, donnees perimees, coupure reseau, pause persistante, reprise apres crash."""
import json
import subprocess
import sys
import time
import unittest

from helpers import ERG_ADDR, FAKE_MINER, FIAT, RVN_ADDR, TmpHome, free_port, wtm_payload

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
        self.run_ticks(e, 2.0)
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
        e = self.make()
        self.sensors.mem = None            # GeForce : nvidia-smi N/A, pas de HWiNFO
        now = time.time()
        self.run_ticks(e, 3.0, now0=now)
        self.assertIsNotNone(e.miner)      # le mineur remonte 70 °C : minage maintenu apres la probation
        self.assertEqual(self.sensors.miner_mem, 70)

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
        for _ in range(12):
            e.tick()
            time.sleep(0.6)
            if e.blocked_profiles.get("rvn"):
                break
        self.assertTrue(self.events("crash"))
        self.assertIn("rvn", e.blocked_profiles)
        self.assertTrue(any("bloque" in m for m in e.telegram.msgs))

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
