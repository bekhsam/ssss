"""Gestion des mineurs : lancement isole (Job Object Windows), journaux, API de statistiques,
detection des blocages (processus vivant mais improductif), nettoyage des orphelins."""
from __future__ import annotations

import json
import logging
import os
import pathlib
import re
import subprocess
import threading
import time
import urllib.request
from collections import deque
from dataclasses import dataclass, field

from .util import IS_WINDOWS

log = logging.getLogger("smartmining.miners")

# Catalogue des mineurs pris en charge : depots officiels verifies (GitHub) et formats d'API.
CATALOG = {
    "rigel": {"repo": "rigelminer/rigel", "asset": r"rigel-.*-win\.zip$", "exe": "rigel.exe",
              "api_url": "http://127.0.0.1:{port}/", "license": "proprietaire, gratuit, frais de dev 0.7-2 %"},
    "srbminer": {"repo": "doktor83/SRBMiner-Multi", "asset": r"SRBMiner-Multi-.*-win64\.zip$", "exe": "SRBMiner-MULTI.exe",
                 "api_url": "http://127.0.0.1:{port}/", "license": "proprietaire, gratuit, frais de dev selon algo (pearlhash 2 %)"},
    "lolminer": {"repo": "Lolliedieb/lolMiner-releases", "asset": r"lolMiner_.*_Win64\.zip$", "exe": "lolMiner.exe",
                 "api_url": "http://127.0.0.1:{port}/", "license": "proprietaire, gratuit, frais de dev 0.7-1.5 %"},
    "gminer": {"repo": "develsoftware/GMinerRelease", "asset": r"gminer_.*_windows64\.zip$", "exe": "miner.exe",
               "api_url": "http://127.0.0.1:{port}/stat", "license": "proprietaire, gratuit"},
}


@dataclass
class MinerStats:
    ts: float
    hashrate: float | None = None      # H/s (ou unite native si non convertible)
    accepted: int | None = None
    rejected: int | None = None
    mem_temp: float | None = None
    power: float | None = None
    ok: bool = False
    error: str = ""


_UNIT = {"h/s": 1, "kh/s": 1e3, "mh/s": 1e6, "gh/s": 1e9, "th/s": 1e12, "sol/s": 1, "g/s": 1}


def _walk(obj, path=()):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, path + (str(k),))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, path + (str(i),))
    else:
        yield path, obj


ACC_RE = re.compile(r"^(total_)?(accepted|acc)(_count|_shares)?$|^shares_accepted$", re.I)
REJ_RE = re.compile(r"^(total_)?(rejected|rej|invalid)(_count|_shares)?$|^shares_rejected$", re.I)
HR_RE = re.compile(r"^(total_performance|total_hashrate|hashrate|speed|total)$", re.I)
MEMT_RE = re.compile(r"^(memory_temperature|mem_temp|memtemp|memory_temp|tm)$", re.I)
PWR_RE = re.compile(r"^(power|power_usage|power_draw|total_power)$", re.I)


def parse_stats(payload) -> MinerStats:
    """Extraction tolerante (Rigel, SRBMiner, lolMiner, GMiner, T-Rex) : max des compteurs trouves.

    Les compteurs de shares sont monotones : le maximum correspond au total cumule.
    lolMiner exprime le hashrate dans `Performance_Unit` (ex. Mh/s) : il est converti en H/s."""
    s = MinerStats(ts=time.time(), ok=True)
    unit = 1.0
    for path, v in _walk(payload):
        if path and path[-1] == "Performance_Unit" and isinstance(v, str):
            unit = _UNIT.get(v.lower(), 1.0)
    acc = rej = hr = mt = pw = None
    for path, v in _walk(payload):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        key = path[-1] if path else ""
        if ACC_RE.match(key):
            acc = max(acc or 0, int(v))
        elif REJ_RE.match(key):
            rej = max(rej or 0, int(v))
        elif MEMT_RE.match(key) and 0 < v < 130:
            mt = max(mt or 0, float(v))
        elif PWR_RE.match(key) and 0 < v < 2000:
            pw = max(pw or 0, float(v))
        elif v >= 0 and (key.lower() == "total_performance"
                         or (HR_RE.match(key) and any(re.search("hash|perf|speed", p, re.I) for p in path))
                         or (len(path) >= 2 and path[-2].lower() == "hashrate")):
            hr = max(hr or 0, float(v) * (unit if key.lower() == "total_performance" else 1))
    s.accepted, s.rejected, s.hashrate, s.mem_temp, s.power = acc, rej, hr, mt, pw
    return s


def fetch_stats(url: str, timeout=3) -> MinerStats:
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read(2_000_000))
        return parse_stats(data)
    except Exception as e:
        return MinerStats(ts=time.time(), ok=False, error=str(e)[:200])


LOG_ACCEPT = re.compile(r"\b(accepted|share accepted|GPU\d+: share accepted)\b", re.I)
LOG_REJECT = re.compile(r"\b(rejected|share rejected|invalid share)\b", re.I)
LOG_HW_ERR = re.compile(r"\b(cuda error|illegal memory access|gpu.*(lost|crashed)|out of memory|hardware error)\b", re.I)
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


# ------------------------------------------------------------------ Job Object Windows
class _Job:
    """Tous les processus du mineur sont tues par Windows si le moteur meurt (anti-orphelins)."""

    def __init__(self):
        self.handle = None
        if not IS_WINDOWS:
            return
        import ctypes
        from ctypes import wintypes

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class EXT(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        self.k32 = k32
        h = k32.CreateJobObjectW(None, None)
        info = EXT()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if h and k32.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):
            self.handle = h

    def assign(self, pid: int, handle=None) -> bool:
        if not self.handle:
            return False
        if handle:   # handle detenu par Popen : pas de course avec un PID reutilise
            return bool(self.k32.AssignProcessToJobObject(self.handle, int(handle)))
        ph = self.k32.OpenProcess(0x0001 | 0x0100, False, pid)  # TERMINATE | SET_QUOTA
        if not ph:
            return False
        try:
            return bool(self.k32.AssignProcessToJobObject(self.handle, ph))
        finally:
            self.k32.CloseHandle(ph)

    def terminate(self):
        if self.handle:
            self.k32.TerminateJobObject(self.handle, 1)

    def close(self):
        if self.handle:
            self.k32.CloseHandle(self.handle)
            self.handle = None


def process_image(pid: int) -> str | None:
    """Chemin de l'executable d'un PID (pour ne jamais tuer un PID reutilise par un autre programme)."""
    try:
        if IS_WINDOWS:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
            if not h:
                return None
            try:
                buf = ctypes.create_unicode_buffer(1024)
                n = wintypes.DWORD(1024)
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                    return buf.value
                return None
            finally:
                k32.CloseHandle(h)
        return os.readlink(f"/proc/{pid}/exe")
    except OSError:
        return None


def kill_tree(pid: int) -> None:
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=20,
                       creationflags=0x08000000)
    else:
        try:
            os.killpg(pid, 9)        # processus lance avec start_new_session : tue tout le groupe
        except OSError:
            try:
                os.kill(pid, 9)
            except OSError:
                pass


def kill_orphan(pid: int | None, exe: str | None) -> bool:
    if not pid or not exe:
        return False
    img = process_image(pid)
    if img and os.path.normcase(os.path.realpath(img)) == os.path.normcase(os.path.realpath(exe)):
        kill_tree(pid)
        return True
    return False


# ------------------------------------------------------------------ processus mineur
@dataclass
class Health:
    state: str = "stopped"           # stopped | starting | running | stalled | crashed
    reason: str = ""
    accepted: int = 0
    rejected: int = 0
    hashrate: float | None = None
    hw_errors: int = 0
    last_share_ts: float = 0.0
    last_output_ts: float = 0.0
    hashrates: deque = field(default_factory=lambda: deque(maxlen=720))


class MinerProcess:
    def __init__(self, profile: dict, cmd: list[str], log_dir: pathlib.Path, *, api_url: str | None,
                 startup_grace_s=300, stall_timeout_s=600, popen=subprocess.Popen):
        self.profile = profile
        self.cmd = cmd
        self.api_url = api_url
        self.log_path = log_dir / f"miner_{profile['id']}.log"
        self.startup_grace_s = startup_grace_s
        self.stall_timeout_s = stall_timeout_s
        self._popen = popen
        self.proc = None
        self.job = None
        self.started = 0.0
        self.health = Health()
        self._log_acc = 0
        self._log_rej = 0
        self._lock = threading.Lock()
        self._reader = None
        self.last_stats: MinerStats | None = None
        self._api_fail_since: float | None = None

    @property
    def pid(self):
        return self.proc.pid if self.proc else None

    def start(self) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        if self.log_path.exists() and self.log_path.stat().st_size > 10_000_000:
            self.log_path.replace(self.log_path.with_suffix(".log.1"))
        flags = 0
        if IS_WINDOWS:
            flags = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        exe = pathlib.Path(self.cmd[0])
        self.proc = self._popen(self.cmd, cwd=str(exe.parent) if exe.parent.exists() else None,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                creationflags=flags, **({} if IS_WINDOWS else {"start_new_session": True}))
        self.job = _Job()
        if self.job.handle and not self.job.assign(self.proc.pid, getattr(self.proc, "_handle", None)):
            log.warning("Job Object refuse pour le PID %s : arret par taskkill /T", self.proc.pid)
            self.job.close()   # sinon TerminateJobObject ne tuerait rien
        self.started = time.time()
        self.health = Health(state="starting", last_share_ts=self.started, last_output_ts=self.started)
        self._reader = threading.Thread(target=self._read_output, daemon=True, name=f"log-{self.profile['id']}")
        self._reader.start()

    def _read_output(self):
        try:
            with open(self.log_path, "a", encoding="utf-8", errors="replace") as f:
                f.write(f"\n===== demarrage {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
                for raw in iter(self.proc.stdout.readline, b""):
                    line = ANSI.sub("", raw.decode("utf-8", "replace")).rstrip()
                    f.write(line + "\n")
                    f.flush()
                    with self._lock:
                        self.health.last_output_ts = time.time()
                        if LOG_HW_ERR.search(line):
                            self.health.hw_errors += 1
                        if LOG_REJECT.search(line):
                            self._log_rej += 1
                        elif LOG_ACCEPT.search(line):
                            self._log_acc += 1
        except Exception as e:  # pragma: no cover - fin de flux
            log.debug("lecteur de sortie termine : %s", e)

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def poll(self, now: float | None = None) -> Health:
        """A appeler regulierement : met a jour compteurs et etat (blocage, plantage)."""
        now = time.time() if now is None else now
        h = self.health
        if self.proc is None:
            h.state = "stopped"
            return h
        if not self.alive():
            h.state, h.reason = "crashed", f"code de sortie {self.proc.returncode}"
            return h
        stats = fetch_stats(self.api_url) if self.api_url else None
        self.last_stats = stats
        with self._lock:
            acc, rej = self._log_acc, self._log_rej
            last_out = h.last_output_ts
        if stats and stats.ok:
            self._api_fail_since = None
            acc = max(acc, stats.accepted or 0)
            rej = max(rej, stats.rejected or 0)
            if stats.hashrate is not None:
                h.hashrate = stats.hashrate
                h.hashrates.append((now, stats.hashrate))
        elif self.api_url:
            self._api_fail_since = self._api_fail_since or now
        if acc > h.accepted:
            h.last_share_ts = now
        h.accepted, h.rejected = max(h.accepted, acc), max(h.rejected, rej)
        age = now - self.started
        if age < self.startup_grace_s:
            h.state = "starting"
            if h.accepted > 0 or (h.hashrate or 0) > 0:
                h.state = "running"
            return h
        h.state, h.reason = "running", ""
        if now - h.last_share_ts > self.stall_timeout_s:
            h.state, h.reason = "stalled", f"aucune share acceptee depuis {int(now - h.last_share_ts)} s"
        elif h.hashrate is not None and h.hashrate <= 0 and self.api_url and stats and stats.ok:
            recent = [v for t, v in h.hashrates if now - t < 120]
            if len(recent) >= 3 and max(recent) <= 0:
                h.state, h.reason = "stalled", "hashrate nul depuis 2 min"
        elif self.api_url and self._api_fail_since and now - self._api_fail_since > 180 and now - last_out > 180:
            h.state, h.reason = "stalled", "mineur muet (API et console) depuis 3 min"
        elif h.hw_errors >= 3:
            h.state, h.reason = "stalled", f"{h.hw_errors} erreurs materielles/CUDA"
        return h

    def avg_hashrate(self, window_s: float, now: float | None = None) -> float | None:
        now = time.time() if now is None else now
        vals = [v for t, v in self.health.hashrates if now - t <= window_s]
        return sum(vals) / len(vals) if vals else None

    def stop(self, timeout=15) -> None:
        if self.proc is None:
            return
        # Toujours tuer l'arbre, meme si le processus principal est deja mort (plantage) : un mineur peut
        # laisser des processus enfants (Job Object sous Windows, groupe de processus sous Linux).
        if self.job and self.job.handle:
            self.job.terminate()
        elif self.alive():
            kill_tree(self.proc.pid)
        elif not IS_WINDOWS:
            try:   # chef de groupe mort : seulement le groupe (jamais os.kill sur un PID peut-etre reutilise)
                os.killpg(self.proc.pid, 9)
            except OSError:
                pass
        if self.alive():
            try:
                self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_tree(self.proc.pid)
                try:
                    self.proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    log.error("Le mineur PID %s ne s'arrete pas", self.proc.pid)
        if self.job:
            self.job.close()
        if self._reader is not None:
            self._reader.join(timeout=3)          # fin du flux de sortie avant fermeture du tube
        if self._reader is not None and self._reader.is_alive():
            # Un processus survivant garde le tube ouvert : close() bloquerait derriere le lecteur.
            log.error("Sortie du mineur %s encore ouverte (processus enfant survivant ?)", self.profile.get("id"))
        else:
            try:
                if self.proc.stdout:
                    self.proc.stdout.close()
            except Exception:
                pass
        self.health.state = "stopped"
