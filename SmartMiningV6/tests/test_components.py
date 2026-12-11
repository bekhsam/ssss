"""Tests des composants : telemetrie, garde thermique, mineurs (vrais sous-processus), Gaming Mode,
optimiseur, reseau (vrai socket local), pools, Telegram, installateur, tableau de bord (vrai serveur HTTP)."""
import hashlib
import io
import json
import os
import pathlib
import socket
import struct
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile

from helpers import wait_until, FAKE_MINER, TmpHome, free_port

from smartmining import config as cfgmod, installer, network, pools, telegram, util
from smartmining.db import Store
from smartmining.gaming import GameDetector, parse_engine_pid
from smartmining.miners import MinerProcess, kill_orphan, parse_stats
from smartmining.optimizer import NvidiaControl, PowerTuner
from smartmining.telemetry import GpuSample, Sensors, ThermalGuard, hwinfo_gpu_temps, parse_hwinfo, parse_nvidia_smi

T = cfgmod.DEFAULTS["thermal"]
NVSMI = "0, NVIDIA GeForce RTX 3080 Ti, 62, [N/A], 301.50, 350.00, 350.00, 100.00, 400.00, 70, 99, 5000, 12288, 1700, 9501, 566.36"


def sample(core=60, mem=70, hot=None, fan=60, power=250):
    return GpuSample(ts=time.time(), core=core, mem=mem, hotspot=hot, fan=fan, power=power)


class Telemetry(unittest.TestCase):
    def test_parse_nvsmi_na(self):
        s = parse_nvidia_smi(NVSMI)[0]
        self.assertEqual(s.core, 62)
        self.assertIsNone(s.mem)
        self.assertEqual(s.power_default, 350)
        with self.assertRaises(ValueError):
            parse_nvidia_smi("garbage")
        with self.assertRaises(ValueError):
            parse_nvidia_smi("")

    def _hwinfo_buf(self, items, sig=0x53695748):
        rsize = struct.calcsize("<III128s128s16sdddd")
        hdr = struct.pack("<IIIqIIIIII", sig, 2, 1, 123, 0, 0, 0, 44, rsize, len(items))
        body = b"".join(struct.pack("<III128s128s16sdddd", t, idx, i, lab.encode(), b"", b"\xb0C", val, 0, 0, 0)
                        for i, (t, idx, lab, val) in enumerate(items))
        return hdr + body

    def test_hwinfo(self):
        buf = self._hwinfo_buf([(1, 3, "GPU Temperature", 61.0), (1, 3, "GPU Memory Junction Temperature", 86.0),
                                (1, 3, "GPU Hot Spot Temperature", 74.0), (2, 3, "GPU Core Voltage", 0.8),
                                (1, 1, "CPU Package", 55.0)])
        poll, rd = parse_hwinfo(buf)
        t = hwinfo_gpu_temps(rd, 0)
        self.assertEqual(t, {"core": 61.0, "mem": 86.0, "hotspot": 74.0})
        with self.assertRaises(ValueError):
            parse_hwinfo(self._hwinfo_buf([], sig=0x44414544))
        with self.assertRaises(ValueError):
            parse_hwinfo(b"\0" * 10)

    def test_sensor_fusion_hwinfo(self):
        buf = self._hwinfo_buf([(1, 3, "GPU Memory Junction Temperature", 88.0)])
        s = Sensors(T, 0, nvsmi=lambda: parse_nvidia_smi(NVSMI), hwinfo=lambda: buf)
        smp, ages = s.read()
        self.assertEqual(smp.mem, 88.0)
        self.assertEqual(smp.sources["mem"], "hwinfo")

    def test_sensor_fusion_miner(self):
        def nohw():
            raise OSError("absent")
        s = Sensors(T, 0, nvsmi=lambda: parse_nvidia_smi(NVSMI), hwinfo=nohw)
        self.assertIsNone(s.read()[0].mem)
        s.set_miner_mem(77, time.time())
        self.assertEqual(s.read()[0].mem, 77)

    def test_nvsmi_missing(self):
        def boom():
            raise FileNotFoundError("nvidia-smi")
        smp, info = Sensors(T, 0, nvsmi=boom).read()
        self.assertIsNone(smp)
        self.assertTrue(ThermalGuard(T).evaluate(None, now=0, mining=True).blocked)


class Thermal(unittest.TestCase):
    def test_thresholds_and_hysteresis(self):
        g = ThermalGuard(T)
        self.assertFalse(g.evaluate(sample(74, 89), now=0, mining=True).blocked)
        self.assertTrue(g.evaluate(sample(75, 80), now=2, mining=True).blocked)     # GPU 75
        self.assertTrue(g.evaluate(sample(66, 80), now=4, mining=True).blocked)     # hysteresis > 65
        self.assertFalse(g.evaluate(sample(64, 79), now=6, mining=True).blocked)
        self.assertTrue(g.evaluate(sample(60, 90), now=8, mining=True).blocked)     # VRAM 90
        self.assertTrue(g.evaluate(sample(60, 81), now=10, mining=True).blocked)
        self.assertFalse(g.evaluate(sample(60, 79), now=12, mining=True).blocked)
        self.assertTrue(g.evaluate(sample(60, 70, hot=95), now=14, mining=True).blocked)

    def test_vram_missing_refused_and_probation(self):
        g = ThermalGuard(T)
        v = g.evaluate(sample(60, None), now=0, mining=False)
        self.assertTrue(v.blocked)
        self.assertTrue(g.can_start(v))                     # source "mineur" autorisee : demarrage probatoire
        self.assertFalse(g.evaluate(sample(60, None), now=10, mining=True).blocked)
        self.assertTrue(g.evaluate(sample(60, None), now=60, mining=True).blocked)  # probation expiree
        strict = ThermalGuard(dict(T, vram_sources=["nvidia-smi", "hwinfo"]))
        self.assertFalse(strict.can_start(strict.evaluate(sample(60, None), now=0, mining=False)))

    def test_incoherent_sensor(self):
        g = ThermalGuard(T)
        g.evaluate(sample(60, 70), now=0, mining=True)
        for i in range(2):
            g.evaluate(sample(60 if i % 2 else 130, 70), now=i + 1, mining=True)
        v = g.evaluate(sample(-5, 70), now=5, mining=True)
        v = g.evaluate(sample(200, 70), now=6, mining=True)
        self.assertTrue(v.blocked)

    def test_stale_sensor_and_fan(self):
        g = ThermalGuard(T)
        self.assertFalse(g.evaluate(sample(60, 70), now=0, mining=True).blocked)
        self.assertTrue(g.evaluate(sample(60, 70), now=100, mining=True, sensor_age={"mem": 60}).blocked)
        self.assertTrue(ThermalGuard(T).evaluate(sample(70, 70, fan=0, power=300), now=0, mining=True).blocked)


class MinerStatsParsing(unittest.TestCase):
    def test_formats(self):
        lol = {"Algorithms": [{"Algorithm": "Autolykos V2", "Performance_Unit": "Mh/s", "Total_Performance": 260.5,
                               "Total_Accepted": 42, "Total_Rejected": 1}], "Workers": [{"Mem_Temp": 84, "Juc_Temp": 70, "Power": 210}]}
        s = parse_stats(lol)
        self.assertAlmostEqual(s.hashrate, 260.5e6)
        self.assertEqual((s.accepted, s.rejected), (42, 1))
        srb = {"algorithms": [{"name": "pearlhash", "hashrate": {"gpu": {"total": 1234.0, "gpu0": 1234.0}},
                               "shares": {"accepted": 7, "rejected": 0}}]}
        self.assertEqual(parse_stats(srb).hashrate, 1234.0)
        self.assertEqual(parse_stats(srb).accepted, 7)
        rigel = {"hashrate": {"kawpow": 2.5e7}, "solution_stat": {"kawpow": {"accepted": 9, "rejected": 2}},
                 "devices": [{"monitoring_info": {"memory_temperature": 72}}]}
        r = parse_stats(rigel)
        self.assertEqual((r.hashrate, r.accepted, r.rejected, r.mem_temp), (2.5e7, 9, 2, 72))
        gminer = {"devices": [{"speed": 4.1e7, "accepted_shares": 3, "rejected_shares": 0, "memory_temperature": 90}]}
        g = parse_stats(gminer)
        self.assertEqual((g.hashrate, g.accepted, g.mem_temp), (4.1e7, 3, 90))
        trex = {"hashrate": 3.0e7, "accepted_count": 11, "rejected_count": 1}
        self.assertEqual(parse_stats(trex).accepted, 11)


def _gone(pid: int) -> bool:
    """Processus termine (absent ou zombie en attente de recuperation par init)."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True


@unittest.skipIf(sys.platform == "win32", "test POSIX (le Job Object Windows est verifie sur la machine cible)")
class MinerProcessTests(TmpHome):
    def _miner(self, mode, stall=3, grace=1):
        port = free_port()
        p = {"id": "t", "tag": "RVN"}
        m = MinerProcess(p, [sys.executable, FAKE_MINER, "--api-port", str(port), "--mode", mode], self.home / "logs",
                         api_url=f"http://127.0.0.1:{port}/", startup_grace_s=grace, stall_timeout_s=stall)
        m.start()
        self.addCleanup(m.stop)
        return m

    def test_normal_running(self):
        m = self._miner("normal")
        # attendre l'API ET plusieurs shares (demarrage du sous-processus de duree variable)
        wait_until(lambda: m.poll().accepted > 2 and m.last_stats is not None and m.last_stats.ok)
        h = m.poll()
        self.assertEqual(h.state, "running")
        self.assertGreater(h.accepted, 2)
        self.assertEqual(h.hashrate, 25e6)
        self.assertEqual(m.last_stats.mem_temp, 70)
        self.assertIn("share accepted", m.log_path.read_text())

    def test_stall_detected_while_alive(self):
        m = self._miner("stall", stall=2)
        deadline = time.time() + 8
        while time.time() < deadline:
            h = m.poll()
            if h.state == "stalled":
                break
            time.sleep(0.5)
        self.assertTrue(m.alive())
        self.assertEqual(h.state, "stalled")

    def test_crash_detected(self):
        m = self._miner("crash")
        self.assertEqual(m.poll().state, "starting")
        # on attend la fin reelle du processus (et non une duree fixe), puis on verifie le diagnostic
        self.assertTrue(wait_until(lambda: not m.alive()), "le faux mineur aurait du quitter (code 7)")
        h = m.poll()
        self.assertEqual(h.state, "crashed")
        self.assertIn("7", h.reason)                     # code de sortie rapporte

    def test_stop_after_crash_kills_leftover_children(self):
        """Un mineur qui plante en laissant un processus enfant : stop() tue tout le groupe."""
        child_pid_file = self.home / "child.pid"
        code = ("import subprocess,sys,time;"
                "c=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']);"
                f"open({str(child_pid_file)!r},'w').write(str(c.pid));sys.exit(5)")
        m = MinerProcess({"id": "t", "tag": "RVN"}, [sys.executable, "-c", code], self.home / "logs", api_url=None)
        m.start()
        self.addCleanup(m.stop)
        self.assertTrue(wait_until(lambda: not m.alive() and child_pid_file.exists() and child_pid_file.read_text()))
        child = int(child_pid_file.read_text())
        self.assertTrue(os.path.exists(f"/proc/{child}"))
        self.assertEqual(m.poll().state, "crashed")
        t0 = time.monotonic()
        m.stop()
        self.assertLess(time.monotonic() - t0, 10)       # stop() ne reste jamais bloque sur le tube de sortie
        self.assertTrue(wait_until(lambda: _gone(child), timeout=10), "processus enfant toujours vivant")

    def test_stop_kills_process(self):
        m = self._miner("normal")
        pid = m.pid
        m.stop()
        self.assertFalse(m.alive())
        self.assertIsNotNone(m.proc.returncode)          # processus termine et reapproprie
        self.assertFalse(os.path.exists(f"/proc/{pid}"))

    def test_orphan_cleanup_checks_image(self):
        proc = subprocess.Popen([sys.executable, FAKE_MINER, "--mode", "silent"])
        try:
            self.assertFalse(kill_orphan(proc.pid, "/bin/autre-programme"))   # PID reutilise : jamais tue
            self.assertIsNone(proc.poll())
            self.assertTrue(kill_orphan(proc.pid, os.path.realpath(sys.executable)))
            proc.wait(timeout=5)
        finally:
            if proc.poll() is None:
                proc.kill()


class Gaming(unittest.TestCase):
    def cfg(self, **kw):
        c = dict(cfgmod.DEFAULTS["gaming"], detect_gamepad=False, detect_fullscreen=False, detect_gpu_3d=False)
        c.update(kw)
        return c

    def test_game_dir(self):
        procs = [(10, "C:\\Program Files (x86)\\Steam\\steamapps\\common\\Game\\game.exe")]
        d = GameDetector(self.cfg(), processes=lambda: procs)
        self.assertTrue(d.update(0).active)
        procs.clear()
        self.assertTrue(d.update(30).active)            # delai de reprise
        st = d.update(61)
        self.assertFalse(st.active)

    def test_launcher_ignored(self):
        procs = [(10, "C:\\Program Files (x86)\\Steam\\steam.exe")]
        self.assertFalse(GameDetector(self.cfg(game_dirs=["C:\\Program Files (x86)\\Steam"]), processes=lambda: procs).update(0).active)

    def test_gpu_3d_two_samples_and_miner_excluded(self):
        usage = {20: 80.0}
        d = GameDetector(self.cfg(detect_gpu_3d=True), processes=lambda: [(20, "D:\\Jeux\\x.exe")], gpu_engine=lambda: usage)
        self.assertFalse(d.update(0).active)
        self.assertTrue(d.update(2).active)
        d2 = GameDetector(self.cfg(detect_gpu_3d=True), processes=lambda: [], gpu_engine=lambda: {20: 90.0})
        d2.miner_pids = {20}
        d2.update(0)
        self.assertFalse(d2.update(2).active)

    def test_fullscreen_and_gamepad(self):
        d = GameDetector(self.cfg(detect_fullscreen=True), processes=lambda: [(5, "C:\\x\\chrome.exe")], fullscreen=lambda: (True, 5))
        self.assertFalse(d.update(0).active)          # navigateur plein ecran ignore
        d = GameDetector(self.cfg(detect_fullscreen=True), processes=lambda: [(6, "C:\\x\\emu.exe")], fullscreen=lambda: (True, 6))
        self.assertTrue(d.update(0).active)
        pad = [True]
        d = GameDetector(self.cfg(detect_gamepad=True), processes=lambda: [], gamepad=lambda: pad[0])
        self.assertTrue(d.update(0).active)
        pad[0] = False
        self.assertTrue(d.update(100).active)
        self.assertFalse(d.update(200).active)

    def test_user_input_option(self):
        d = GameDetector(self.cfg(pause_on_user_input=True), processes=lambda: [], idle=lambda: 5)
        self.assertTrue(d.update(0).active)

    def test_engine_pid(self):
        self.assertEqual(parse_engine_pid("pid_1234_luid_0x00000000_0x0000C2A1_phys_0_eng_0_engtype_3D"), 1234)
        self.assertIsNone(parse_engine_pid("garbage"))


class Optimizer(unittest.TestCase):
    CFG = cfgmod.DEFAULTS["optimizer"]

    def test_steps_down_then_rollback(self):
        t = PowerTuner(self.CFG, 350, 100, 400)
        self.assertEqual(t.target("kawpow"), 350)
        w = t.report("kawpow", 30e6, 0.0, 340)
        self.assertAlmostEqual(w, 332.5)
        w = t.report("kawpow", 29.8e6, 0.0, 320)
        self.assertAlmostEqual(w, 315)
        w = t.report("kawpow", 27e6, 0.0, 300)           # < 97 % : retour au palier stable
        self.assertAlmostEqual(w, 332.5)
        self.assertEqual(t.profiles["kawpow"]["state"], "stable")

    def test_errors_rollback_and_floor(self):
        t = PowerTuner(self.CFG, 350, 100, 400)
        t.report("a", 1e6, 0, 300)
        self.assertEqual(t.report("a", 1e6, 0, 300, errors=True), 350)   # retour au dernier palier stable
        t2 = PowerTuner(dict(self.CFG, min_pct=95), 350, 100, 400)
        t2.report("b", 1e6, 0, 300)
        t2.report("b", 1e6, 0, 300)                       # palier suivant sous le plancher : profil fige
        self.assertEqual(t2.profiles["b"]["state"], "stable")
        self.assertGreaterEqual(t2.target("b"), 350 * 0.95)

    def test_nvidia_control_errors(self):
        class R:
            returncode, stdout, stderr = 4, "", "Insufficient Permissions"
        nv = NvidiaControl(0, runner=lambda *a, **k: R())
        self.assertFalse(nv.set_power_limit(300))
        self.assertIn("Permissions", nv.last_error)
        calls = []
        ok = NvidiaControl(1, runner=lambda c, **k: calls.append(c) or type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})())
        self.assertTrue(ok.set_power_limit(280.4))
        self.assertEqual(calls[0], ["nvidia-smi", "-i", "1", "-pl", "280"])


class Network(TmpHome):
    def test_real_local_tcp(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(5)
        port = srv.getsockname()[1]
        try:
            rtt, dns, err = network.tcp_rtt("127.0.0.1", port, 2)
            self.assertIsNotNone(rtt)
            closed = free_port()
            rtt2, _, err2 = network.tcp_rtt("127.0.0.1", closed, 1)
            self.assertIsNone(rtt2)
            self.assertTrue(err2.startswith("tcp"))
        finally:
            srv.close()

    def test_dns_failure_classified(self):
        def bad(*a, **k):
            raise socket.gaierror("nodename nor servname")
        rtt, dns, err = network.tcp_rtt("x.invalid", 1, 1, resolver=bad)
        self.assertTrue(err.startswith("dns"))

    def test_watchdog_transitions_and_best_pool(self):
        st = Store()
        self.addCleanup(st.close)
        up = {"good": True}

        def probe(host, port, timeout):
            if host == "a.example":
                return (50.0, 1.0, "") if up["good"] else (None, 1.0, "tcp: refused")
            return (20.0, 1.0, "") if up["good"] else (None, None, "dns: fail")
        nw = network.NetworkWatchdog(dict(cfgmod.DEFAULTS["network"], dns_test_hosts=[]), st, probe)
        urls = ["stratum+tcp://a.example:1", "stratum+tcp://b.example:2"]
        nw.probe_all(urls)
        self.assertEqual(nw.best_pool(urls), urls[1])
        up["good"] = False
        nw.probe_all(urls)
        self.assertFalse(nw.online)
        up["good"] = True
        nw.probe_all(urls)
        self.assertTrue(nw.online)
        kinds = [k for _, k, _ in nw.incidents]
        self.assertEqual(kinds[:2], ["coupure", "retablissement"])
        s = nw.summary()["targets"][urls[0]]
        self.assertAlmostEqual(s["loss"], 1 / 3)
        self.assertEqual(st.query("select count(*) from network")[0][0], 6)


class Pools(TmpHome):
    DATA = {"stats": {"balance": 150000000, "immature": 0, "paid": 2500000000},
            "payments": [{"amount": 1000000000, "timestamp": 1765000000, "tx": "ab" * 32}], "currentHashrate": 25e6}

    def test_parse_and_dedupe(self):
        a = pools.parse_2miners(self.DATA, 1e9)
        self.assertAlmostEqual(a["balance"], 0.15)
        self.assertEqual(a["payments"][0]["amount"], 1.0)
        st = Store()
        self.addCleanup(st.close)
        self.assertTrue(pools.first_sync(st, "RVN"))
        self.assertEqual(len(pools.record(st, "RVN", "2miners", a, 1.0)), 1)
        self.assertEqual(len(pools.record(st, "RVN", "2miners", a, 1.0)), 0)
        self.assertFalse(pools.first_sync(st, "RVN"))

    def test_fetch_rules(self):
        with self.assertRaises(ValueError):
            pools.fetch_account({"type": "2miners", "url": "http://x/{wallet}", "amount_divisor": 1}, "W", "ua", lambda u, a: {})
        with self.assertRaises(ValueError):
            pools.fetch_account({"type": "2miners", "url": "https://x/{wallet}"}, "W", "ua", lambda u, a: self.DATA)
        seen = []
        pools.fetch_account({"type": "2miners", "url": "https://x/api/accounts/{wallet}", "amount_divisor": 1e9}, "W", "ua",
                            lambda u, a: seen.append(u) or self.DATA)
        self.assertEqual(seen, ["https://x/api/accounts/W"])

    def test_generic(self):
        d = {"data": {"bal": "2.5", "hist": [{"hash": "t1", "value": 5, "time": 1}]}}
        out = pools.parse_generic(d, {"balance": "data.bal", "payments": "data.hist", "tx_field": "hash", "amount_field": "value", "ts_field": "time"}, 1)
        self.assertEqual(out["balance"], 2.5)
        self.assertEqual(out["payments"][0]["txid"], "t1")


TOKEN = "123456789:AAAbbbCCCdddEEEfffGGGhhhIIIjjjKKKlll"


class FakeTelegram:
    def __init__(self, updates=None, fail=False):
        self.sent, self.updates, self.fail = [], updates or [], fail

    def __call__(self, url, data, timeout=0):
        if self.fail:
            raise urllib.error.URLError(f"connexion a {url} impossible")
        method = url.rsplit("/", 1)[1]
        params = dict(x.split("=", 1) for x in data.decode().split("&"))
        if method == "sendMessage":
            self.sent.append((params["chat_id"], urllib.parse.unquote_plus(params["text"])))
            res = {}
        else:
            res, self.updates = self.updates, []
        return io.BytesIO(json.dumps({"ok": True, "result": res}).encode())


import urllib.parse  # noqa: E402


class Telegram(TmpHome):
    def upd(self, uid, chat, text):
        return {"update_id": uid, "message": {"chat": {"id": chat}, "text": text}}

    def test_commands_and_authorization(self):
        calls = []
        fake = FakeTelegram([self.upd(1, 111, "/status"), self.upd(2, 999, "/pause"), self.upd(3, 111, "/pause@bot"),
                             self.upd(4, 111, "bonjour"), self.upd(5, 111, "/help"), self.upd(6, 111, "/inconnue")])
        st = Store()
        self.addCleanup(st.close)
        bot = telegram.TelegramBot(TOKEN, [111], lambda c: calls.append(c) or f"ok {c}", opener=fake, store=st)
        self.assertEqual(bot.poll_once(0), 6)
        self.assertEqual(calls, ["/status", "/pause"])            # le chat 999 n'est jamais servi
        self.assertTrue(all(c == "111" for c, _ in fake.sent))
        self.assertIn("/restart", fake.sent[2][1])
        self.assertEqual(bot.offset, 7)
        self.assertEqual(st.get("telegram_offset"), 7)

    def test_token_never_leaks(self):
        bot = telegram.TelegramBot(TOKEN, [1], lambda c: "", opener=FakeTelegram(fail=True))
        with self.assertRaises(RuntimeError) as cm:
            bot.poll_once(0)
        self.assertNotIn("AAAbbb", str(cm.exception))
        self.assertNotIn("AAAbbb", util.redact(f"erreur {TOKEN}"))

    def test_alert_cooldown(self):
        fake = FakeTelegram()
        bot = telegram.TelegramBot(TOKEN, [1], lambda c: "", opener=fake, cooldown_s=900)
        self.assertTrue(bot.alert("thermal", "chaud"))
        self.assertFalse(bot.alert("thermal", "chaud"))
        self.assertTrue(bot.alert("crash", "x"))
        self.assertEqual(len(fake.sent), 2)


def fake_github(zip_bytes, digest=None, body="", name="rigel-1.23.2-win.zip"):
    rel = {"tag_name": "1.23.2", "body": body, "assets": [{"name": name, "browser_download_url": "https://github.com/dl/" + name,
                                                         "digest": digest}]}

    def opener(req, timeout=0):
        url = req.full_url if hasattr(req, "full_url") else req
        if "api.github.com" in url:
            return io.BytesIO(json.dumps(rel).encode())
        return io.BytesIO(zip_bytes)
    return opener


def make_zip(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return b.getvalue()


class Installer(TmpHome):
    def setUp(self):
        super().setUp()
        self._root = util.ROOT
        installer.util.ROOT = self.home   # les mineurs sont extraits dans le dossier temporaire

    def tearDown(self):
        installer.util.ROOT = self._root
        super().tearDown()

    def test_verified_install_and_integrity(self):
        z = make_zip({"rigel-1.23.2-win/rigel.exe": b"MZ fake"})
        rec = installer.install("rigel", opener=fake_github(z, "sha256:" + hashlib.sha256(z).hexdigest()), log=lambda *a: None)
        self.assertTrue(rec["verified"])
        self.assertTrue(installer.check_exe(rec["exe"]))
        pathlib.Path(rec["exe"]).write_bytes(b"MZ altere")
        self.assertFalse(installer.check_exe(rec["exe"]))

    def test_hash_in_release_notes(self):
        z = make_zip({"rigel.exe": b"MZ"})
        body = f"rigel-1.23.2-win.zip  {hashlib.sha256(z).hexdigest()}"
        self.assertTrue(installer.install("rigel", opener=fake_github(z, None, body), log=lambda *a: None)["verified"])

    def test_mismatch_and_unverified_refused(self):
        z = make_zip({"rigel.exe": b"MZ"})
        with self.assertRaises(RuntimeError):
            installer.install("rigel", opener=fake_github(z, "sha256:" + "0" * 64), log=lambda *a: None)
        with self.assertRaises(RuntimeError):
            installer.install("rigel", opener=fake_github(z, None), log=lambda *a: None)
        with self.assertRaises(RuntimeError):   # meme force, un condensat DIFFERENT reste refuse
            installer.install("rigel", accept_unverified=True, opener=fake_github(z, "sha256:" + "0" * 64), log=lambda *a: None)

    def test_zip_slip(self):
        z = make_zip({"../../evil.exe": b"x", "rigel.exe": b"MZ"})
        with self.assertRaises(ValueError):
            installer.install("rigel", opener=fake_github(z, "sha256:" + hashlib.sha256(z).hexdigest()), log=lambda *a: None)


class Dashboard(TmpHome):
    def test_http_security(self):
        from smartmining.dashboard import serve

        class E:
            paused = []

            def snapshot(self):
                return {"ok": 1}

            def pause(self, s):
                self.paused.append(s)
            resume = restart_miner = pause
        port = free_port()
        e = E()
        srv = serve(e, port)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{port}"
        html = urllib.request.urlopen(base + "/").read().decode()
        token = html.split('name="token" content="', 1)[1].split('"', 1)[0]
        self.assertEqual(json.loads(urllib.request.urlopen(base + "/api/state").read()), {"ok": 1})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(urllib.request.Request(base + "/api/pause", data=b"", method="POST"))
        self.assertEqual(cm.exception.code, 403)
        cm.exception.close()
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(urllib.request.Request(base + "/api/state", headers={"Host": "evil.example"}))
        urllib.request.urlopen(urllib.request.Request(base + "/api/pause", data=b"", method="POST", headers={"X-Token": token}))
        self.assertEqual(e.paused, ["dashboard"])


if __name__ == "__main__":
    unittest.main()
