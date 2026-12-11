"""Gaming Mode : detection automatique des jeux pour liberer le GPU.

Signaux combines (chacun desactivable) :
 1. processus lance depuis un dossier de jeux (Steam, Epic, Xbox, EA, Ubisoft, GOG, Battle.net, Riot)
    ou nomme dans `game_processes` ;
 2. utilisation du moteur 3D du GPU par un processus autre que le mineur
    (compteur Windows « GPU Engine », lu via PdhAddEnglishCounterW : independant de la langue) ;
 3. fenetre au premier plan en plein ecran (hors bureau, hors navigateurs configures) ;
 4. activite manette XInput (non vue par GetLastInputInfo, defaut de la V5) ;
 5. optionnel : clavier/souris (comportement V5).
La reprise n'a lieu qu'apres `resume_delay_s` sans aucun signal.
"""
from __future__ import annotations

import logging
import ntpath
import os
import time
from dataclasses import dataclass, field

from .util import IS_WINDOWS

log = logging.getLogger("smartmining.gaming")


# ------------------------------------------------------------------ sondes Windows (ctypes)
def list_processes() -> list[tuple[int, str]]:
    """[(pid, chemin complet)] via EnumProcesses + QueryFullProcessImageNameW."""
    if not IS_WINDOWS:
        out = []
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    out.append((int(d), os.readlink(f"/proc/{d}/exe")))
                except OSError:
                    pass
        return out
    import ctypes
    from ctypes import wintypes
    psapi, k32 = ctypes.WinDLL("psapi"), ctypes.WinDLL("kernel32")
    arr = (wintypes.DWORD * 4096)()
    needed = wintypes.DWORD()
    if not psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(needed)):
        return []
    out = []
    buf = ctypes.create_unicode_buffer(1024)
    for pid in arr[: needed.value // ctypes.sizeof(wintypes.DWORD)]:
        h = k32.OpenProcess(0x1000, False, pid)
        if not h:
            continue
        try:
            n = wintypes.DWORD(1024)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                out.append((int(pid), buf.value))
        finally:
            k32.CloseHandle(h)
    return out


def idle_seconds() -> float:
    if not IS_WINDOWS:
        return 1e9
    import ctypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    x = LASTINPUTINFO()
    x.cbSize = ctypes.sizeof(x)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(x)):
        raise OSError("GetLastInputInfo")
    return ((ctypes.windll.kernel32.GetTickCount() - x.dwTime) & 0xFFFFFFFF) / 1000


class XInput:
    """Detecte l'activite manette : dwPacketNumber change a chaque modification d'etat."""

    def __init__(self):
        self.dll = None
        self.packets: dict[int, int] = {}
        if IS_WINDOWS:
            import ctypes
            for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
                try:
                    self.dll = ctypes.WinDLL(name)
                    break
                except OSError:
                    continue

    def activity(self) -> bool:
        if not self.dll:
            return False
        import ctypes

        class GAMEPAD(ctypes.Structure):
            _fields_ = [("wButtons", ctypes.c_ushort), ("bLeftTrigger", ctypes.c_ubyte), ("bRightTrigger", ctypes.c_ubyte),
                        ("sThumbLX", ctypes.c_short), ("sThumbLY", ctypes.c_short), ("sThumbRX", ctypes.c_short), ("sThumbRY", ctypes.c_short)]

        class STATE(ctypes.Structure):
            _fields_ = [("dwPacketNumber", ctypes.c_uint), ("Gamepad", GAMEPAD)]

        moved = False
        for i in range(4):
            st = STATE()
            if self.dll.XInputGetState(i, ctypes.byref(st)) == 0:
                prev = self.packets.get(i)
                if prev is not None and prev != st.dwPacketNumber:
                    moved = True
                self.packets[i] = st.dwPacketNumber
            else:
                self.packets.pop(i, None)
        return moved


def foreground_fullscreen() -> tuple[bool, int | None]:
    """(plein ecran ?, pid) pour la fenetre au premier plan."""
    if not IS_WINDOWS:
        return False, None
    import ctypes
    from ctypes import wintypes
    u32 = ctypes.windll.user32
    hwnd = u32.GetForegroundWindow()
    if not hwnd:
        return False, None
    cls = ctypes.create_unicode_buffer(256)
    u32.GetClassNameW(hwnd, cls, 256)
    if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Windows.UI.Core.CoreWindow"):
        return False, None
    rect = wintypes.RECT()
    u32.GetWindowRect(hwnd, ctypes.byref(rect))

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    mon = u32.MonitorFromWindow(hwnd, 2)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    if not u32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return False, None
    m = mi.rcMonitor
    full = rect.left <= m.left and rect.top <= m.top and rect.right >= m.right and rect.bottom >= m.bottom
    pid = wintypes.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return full, int(pid.value)


class GpuEngineCounter:
    """Utilisation du moteur 3D par PID via PDH (« \\GPU Engine(*engtype_3D)\\Utilization Percentage »)."""

    def __init__(self):
        self.ok = False
        if not IS_WINDOWS:
            return
        try:
            import ctypes
            from ctypes import wintypes
            self.ctypes, self.wt = ctypes, wintypes
            self.pdh = ctypes.WinDLL("pdh")
            for fn in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData", "PdhGetFormattedCounterArrayW"):
                getattr(self.pdh, fn).restype = wintypes.DWORD  # PDH_STATUS non signe (0x800007D2...)
            self.query = wintypes.HANDLE()
            self.counter = wintypes.HANDLE()
            if self.pdh.PdhOpenQueryW(None, None, ctypes.byref(self.query)) != 0:
                return
            if self.pdh.PdhAddEnglishCounterW(self.query, r"\GPU Engine(*engtype_3D)\Utilization Percentage", None,
                                              ctypes.byref(self.counter)) != 0:
                return
            self.pdh.PdhCollectQueryData(self.query)
            self.ok = True
        except OSError as e:
            log.warning("Compteur GPU Engine indisponible : %s", e)

    def per_pid(self) -> dict[int, float]:
        if not self.ok:
            return {}
        ctypes, wt = self.ctypes, self.wt

        class VALUE(ctypes.Structure):
            _fields_ = [("CStatus", wt.DWORD), ("doubleValue", ctypes.c_double)]

        class ITEM(ctypes.Structure):
            _fields_ = [("szName", wt.LPWSTR), ("FmtValue", VALUE)]

        if self.pdh.PdhCollectQueryData(self.query) != 0:
            return {}
        size, count = wt.DWORD(0), wt.DWORD(0)
        PDH_FMT_DOUBLE, MORE = 0x200, 0x800007D2
        r = self.pdh.PdhGetFormattedCounterArrayW(self.counter, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
        if r != MORE or size.value == 0:
            return {}
        buf = ctypes.create_string_buffer(size.value)
        if self.pdh.PdhGetFormattedCounterArrayW(self.counter, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buf) != 0:
            return {}
        items = ctypes.cast(buf, ctypes.POINTER(ITEM))
        out: dict[int, float] = {}
        for i in range(count.value):
            name = items[i].szName or ""
            if items[i].FmtValue.CStatus not in (0, 1):
                continue
            pid = parse_engine_pid(name)
            if pid is not None:
                out[pid] = out.get(pid, 0.0) + items[i].FmtValue.doubleValue
        return out


def parse_engine_pid(instance: str) -> int | None:
    # Format d'instance : pid_1234_luid_0x00000000_0x0000C2A1_phys_0_eng_0_engtype_3D
    parts = instance.split("_")
    if len(parts) > 1 and parts[0] == "pid" and parts[1].isdigit():
        return int(parts[1])
    return None


# ------------------------------------------------------------------ detecteur
@dataclass
class GamingState:
    active: bool = False
    reasons: list[str] = field(default_factory=list)
    since: float = 0.0
    last_signal: float = 0.0
    resume_at: float | None = None


class GameDetector:
    def __init__(self, cfg: dict, *, processes=list_processes, idle=idle_seconds, fullscreen=foreground_fullscreen,
                 gamepad=None, gpu_engine=None):
        self.cfg = cfg
        self._processes, self._idle, self._fullscreen = processes, idle, fullscreen
        self._gamepad = gamepad if gamepad is not None else (XInput().activity if cfg.get("detect_gamepad") else (lambda: False))
        if gpu_engine is None and cfg.get("detect_gpu_3d") and IS_WINDOWS:
            gpu_engine = GpuEngineCounter().per_pid
        self._gpu_engine = gpu_engine or (lambda: {})
        self.state = GamingState()
        self._pad_ts = 0.0
        self._gpu_hits = 0
        self.miner_pids: set[int] = set()

    def _is_game_path(self, path: str) -> bool:
        p = path.lower().replace("/", "\\")
        name = ntpath.basename(p)
        if name in {x.lower() for x in self.cfg.get("ignore_processes", [])}:
            return False
        if name in {x.lower() for x in self.cfg.get("game_processes", [])}:
            return True
        return any(p.startswith(d.lower().replace("/", "\\").rstrip("\\") + "\\")
                   for d in self.cfg.get("game_dirs", []) if d)

    def signals(self, now: float) -> list[str]:
        cfg = self.cfg
        reasons = []
        procs = []
        try:
            procs = self._processes()
        except Exception as e:
            log.debug("liste des processus : %s", e)
        names = {pid: path for pid, path in procs}
        for pid, path in procs:
            if self._is_game_path(path):
                reasons.append(f"jeu : {ntpath.basename(path)}")
                break
        if cfg.get("detect_gpu_3d"):
            try:
                usage = self._gpu_engine()
            except Exception:
                usage = {}
            ignore = {x.lower() for x in cfg.get("ignore_processes", [])}
            heavy = [(pid, u) for pid, u in usage.items() if u >= cfg.get("gpu_3d_threshold", 15)
                     and pid not in self.miner_pids
                     and ntpath.basename(names.get(pid, "")).lower() not in ignore]
            self._gpu_hits = self._gpu_hits + 1 if heavy else 0
            if self._gpu_hits >= 2:  # deux echantillons consecutifs : evite les pics (navigateur, video)
                pid, u = max(heavy, key=lambda x: x[1])
                reasons.append(f"rendu 3D : {ntpath.basename(names.get(pid, str(pid)))} {u:.0f}%")
        if cfg.get("detect_fullscreen"):
            try:
                full, pid = self._fullscreen()
            except Exception:
                full, pid = False, None
            exe = ntpath.basename(names.get(pid, "")).lower() if pid else ""
            if full and pid not in self.miner_pids and exe not in {x.lower() for x in cfg.get("fullscreen_ignore", [])}:
                reasons.append(f"plein ecran : {exe or pid}")
        if cfg.get("detect_gamepad"):
            try:
                if self._gamepad():
                    self._pad_ts = now
            except Exception:
                pass
            if now - self._pad_ts < cfg.get("gamepad_idle_s", 120):
                reasons.append("manette active")
        if cfg.get("pause_on_user_input"):
            try:
                if self._idle() < cfg.get("user_idle_s", 60):
                    reasons.append("clavier/souris actifs")
            except Exception:
                reasons.append("detection d'inactivite indisponible")
        return reasons

    def update(self, now: float | None = None) -> GamingState:
        now = time.time() if now is None else now
        st = self.state
        if not self.cfg.get("enabled", True):
            st.active, st.reasons, st.resume_at = False, [], None
            return st
        reasons = self.signals(now)
        if reasons:
            if not st.active:
                st.since = now
            st.active, st.reasons, st.last_signal, st.resume_at = True, reasons, now, None
        elif st.active:
            st.resume_at = st.last_signal + self.cfg.get("resume_delay_s", 60)
            if now >= st.resume_at:
                st.active, st.reasons, st.resume_at = False, [], None
        return st
