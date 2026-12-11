"""Watchdog (vrais processus), assistant de configuration (saisies scriptees), preuves des defauts V5,
et tests d'API reelles en lecture seule (ignores proprement si le reseau les bloque)."""
import importlib.util
import json
import os
import pathlib
import stat
import sys
import textwrap
import time
import unittest
import urllib.error

from helpers import ERG_ADDR, RVN_ADDR, ROOT, TmpHome, wtm_payload

from smartmining import config as cfgmod, setup_wizard, util, watchdog
from smartmining.profit import http_json, parse_fiat, parse_whattomine


WIN = sys.platform == "win32"


class Watchdog(TmpHome):
    """Le « python » lance par le watchdog est remplace par un petit script (sh sous Linux, cmd sous Windows)."""

    def _script(self, posix, windows):
        if WIN:
            p = self.home / "fakepy.cmd"
            p.write_text("@echo off\r\n" + windows.replace("\n", "\r\n"))
            return str(p)
        p = self.home / "fakepy.sh"
        p.write_text("#!/bin/sh\n" + posix)
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
        return str(p)

    def exit_with(self, code):
        return self._script(f"exit {code}\n", f"exit /b {code}\n")

    def test_clean_exit_stops(self):
        self.assertEqual(watchdog.run(python=self.exit_with(0), max_cycles=3, sleep=lambda s: None), 0)

    def test_restarts_after_crash(self):
        counter = self.home / "n"
        script = self._script(f'echo x >> "{counter}"\nexit 9\n', f'echo x>>"{counter}"\nexit /b 9\n')
        watchdog.run(python=script, max_cycles=3, sleep=lambda s: None)
        self.assertEqual(len(counter.read_text().split()), 3)

    def test_kills_frozen_engine(self):
        util.atomic_write_json(cfgmod.config_path(), {"watchdog": {"heartbeat_timeout_s": 1}})
        script = self._script("sleep 1000\n", "ping -n 1000 127.0.0.1 >nul\n")
        t0 = time.time()
        real_sleep = time.sleep
        watchdog.run(python=script, max_cycles=1, sleep=lambda s: real_sleep(min(s, 0.5)))
        self.assertLess(time.time() - t0, 30)


    def test_engine_crash_loop_is_rate_limited(self):
        """Moteur qui plante en boucle : apres max_engine_restarts_per_hour arrets, pause longue (jamais de boucle rapide)."""
        util.atomic_write_json(cfgmod.config_path(), {"watchdog": {"max_engine_restarts_per_hour": 3,
                                                                   "engine_cooldown_s": 999,
                                                                   "restart_backoff_s": [1, 2, 3]}})
        sleeps = []
        watchdog.run(python=self.exit_with(9), max_cycles=6, sleep=sleeps.append)
        self.assertEqual([x for x in sleeps if x != watchdog.POLL_S], [1, 2, 999, 1, 2, 999])
        from smartmining.db import Store
        st = Store()
        self.addCleanup(st.close)
        self.assertEqual(st.query("select count(*) from events where kind='watchdog_cooldown'")[0][0], 2)

    def test_orphan_miner_killed_when_engine_dies(self):
        """Le moteur meurt (sous Linux le mineur est dans une autre session) : le watchdog tue le mineur orphelin."""
        import subprocess
        from helpers import FAKE_MINER
        from smartmining.db import Store
        miner = subprocess.Popen([sys.executable, FAKE_MINER, "--mode", "silent"], start_new_session=True)
        self.addCleanup(lambda: miner.poll() is None and miner.kill())
        st = Store()
        self.addCleanup(st.close)
        st.set("miner_process", {"pid": miner.pid, "exe": sys.executable, "profile": "rvn", "confirmed": False})
        watchdog.run(python=self.exit_with(9), max_cycles=1, sleep=lambda s: None)
        self.assertIsNotNone(miner.wait(timeout=10))
        self.assertEqual(st.query("select count(*) from events where kind='orphan_killed'")[0][0], 1)


class Wizard(TmpHome):
    def test_scripted_setup_stays_in_observation(self):
        def inp(prompt=""):
            if prompt.startswith("Adresse RVN"):
                return RVN_ADDR
            if "Wallet (" in prompt:
                return "Ledger"
            return ""
        out = []
        rc = setup_wizard.wizard(inp=inp, out=out.append, getpw=lambda p="": "")
        self.assertEqual(rc, 0)
        cfg = cfgmod.load()
        self.assertEqual(cfg["wallets"]["RVN"]["address"], RVN_ADDR)
        self.assertFalse(cfg["mining_authorized"])
        self.assertTrue(any("OBSERVATION" in o for o in out))

    def test_private_key_rejected_in_wizard(self):
        out = []
        setup_wizard.wizard(inp=lambda p="": ("0x" + "cd" * 32) if p.startswith("Adresse ETC") else "", out=out.append,
                            getpw=lambda p="": "")
        self.assertNotIn("ETC", cfgmod.load()["wallets"])
        self.assertTrue(any("CLE PRIVEE" in o for o in out))


class Cli(TmpHome):
    def test_catalog_command_separates_categories(self):
        import contextlib
        import io
        from helpers import FIAT
        from smartmining.__main__ import main
        from smartmining.db import Store
        from smartmining.quotes import QuoteService
        cfg = cfgmod._merge(cfgmod.DEFAULTS, {"wallets": {"RVN": {"address": RVN_ADDR}}})
        cfg["profiles"] = [cfgmod._merge(cfgmod.PROFILE_DEFAULTS, {
            "id": "rvn-rigel", "coin": "Ravencoin", "tag": "RVN", "algorithm": "KawPow", "miner": "rigel", "exe": sys.executable,
            "enabled": True, "hashrate": 25, "hashrate_unit": "MH", "pools": [{"url": "stratum+tcp://rvn.2miners.com:6060"}],
            "args": ["-o", "{pool}", "-u", "{wallet}"]})]
        cfgmod.save(cfg)
        neox = {"tag": "NEOX", "algorithm": "KawPow", "block_time": 60, "block_reward": 500, "nethash": 1e12,
                "exchange_rate": 1e-9, "exchange_rate_vol": 0.5, "timestamp": time.time()}
        st = Store()
        self.addCleanup(st.close)
        snap = QuoteService(cfg["quotes"], {}, st, fetch=lambda u, ua: FIAT if "coinbase" in u else wtm_payload(Neoxa=neox)
                            ).fetch_snapshot(cfg["profiles"])
        st.set("last_quotes", snap.to_dict())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(main(["catalog"]), 0)
        out = buf.getvalue()
        self.assertIn("OPERATIONNELS (1)", out)
        self.assertIn("PRL PearlHash [modele] manque : profil, wallet, benchmark", out)
        self.assertRegex(out, r"NEOX KawPow -> rigel, srbminer \(aucun profil, INDICATIF [\d.]+ \$/j \(benchmark rvn-rigel")
        # Vraie commande, console Windows en cp1252 (✓/✗ non representables) : pas de plantage
        import subprocess
        r = subprocess.run([sys.executable, "-m", "smartmining", "catalog"], cwd=str(ROOT), capture_output=True,
                           env=dict(os.environ, SMARTMINING_HOME=str(self.home), PYTHONIOENCODING="cp1252",
                                    PYTHONUTF8="0"), timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr.decode("cp1252", "replace"))
        self.assertIn(b"OPERATIONNELS (1)", r.stdout)

    def test_unblock_command_requests_engine(self):
        import contextlib
        import io
        from smartmining.__main__ import main
        from smartmining.db import Store
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["unblock"]), 0)
        st = Store()
        self.addCleanup(st.close)
        self.assertIsNotNone(st.get("unblock_request"))


def load_v5(name):
    spec = importlib.util.spec_from_file_location("v5_" + name, ROOT / "V5_original" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "V5_original"))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.pop(0)
    return mod


class V5AuditEvidence(unittest.TestCase):
    """Demonstrations executables des defauts relevés dans AUDIT_V5.md."""

    def test_v5_rank_finds_nothing_in_coins_json_structure(self):
        v5 = load_v5("engine")
        p = dict(enabled=True, wallet="x", args=["{wallet}"], coin="Ravencoin", algorithm="KawPow", hashrate=25, fee=.01)
        self.assertEqual(v5.rank(wtm_payload()["coins"], [p]), {})   # champs hash_rate/revenue absents -> jamais de minage

    def test_v5_vram_na_blocks_forever(self):
        safety = load_v5("safety")
        with self.assertRaises(ValueError):
            safety.parse_temperatures("62, [N/A]")                   # GeForce : temperature.memory non supportee

    def test_v5_thresholds_hardcoded(self):
        safety = load_v5("safety")
        self.assertFalse(safety.thermal_block(74, 50, False))        # config stop_c=70 ignoree : seuil fige a 75


def _net_skip(e):
    raise unittest.SkipTest(f"API injoignable depuis cet environnement : {str(e)[:120]}")


@unittest.skipUnless(os.environ.get("SMARTMINING_LIVE") == "1", "tests reseau reels : SMARTMINING_LIVE=1")
class LiveReadOnly(unittest.TestCase):
    UA = cfgmod.DEFAULTS["quotes"]["user_agent"]

    def test_whattomine_live(self):
        try:
            data = http_json(cfgmod.DEFAULTS["quotes"]["url"], self.UA)
        except (urllib.error.URLError, OSError, ValueError) as e:
            _net_skip(e)
        quotes, errors = parse_whattomine(data)
        self.assertGreater(len(quotes), 10)

    def test_coinbase_live(self):
        try:
            data = http_json(cfgmod.DEFAULTS["quotes"]["fiat_url"], self.UA)
        except (urllib.error.URLError, OSError, ValueError) as e:
            _net_skip(e)
        self.assertGreater(parse_fiat(data)["USD"], 1000)

    def test_github_miner_release_live(self):
        from smartmining.installer import latest_release, pick_asset, expected_hashes
        from smartmining.miners import CATALOG
        for name in ("rigel", "srbminer"):
            try:
                rel = latest_release(CATALOG[name]["repo"])
            except (urllib.error.URLError, OSError) as e:
                _net_skip(e)
            a = pick_asset(rel, CATALOG[name]["asset"])
            print(f"\n{name} {rel['tag_name']} {a['name']} condensats publies : {len(expected_hashes(rel, a))}")

    def test_2miners_api_live(self):
        try:
            data = http_json("https://rvn.2miners.com/api/stats", self.UA)
        except (urllib.error.URLError, OSError, ValueError) as e:
            _net_skip(e)
        self.assertIsInstance(data, dict)


if __name__ == "__main__":
    unittest.main()
