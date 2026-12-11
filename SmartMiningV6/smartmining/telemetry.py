"""Telemetrie GPU et garde thermique.

Sources :
 * nvidia-smi (NVML, interface officielle NVIDIA) : temperature coeur, puissance, ventilateur,
   charge, limites de puissance. `temperature.memory` renvoie generalement N/A sur GeForce.
 * HWiNFO64 (memoire partagee "Global\\HWiNFO_SENS_SM2", option "Shared Memory Support")
   : seule methode fiable connue pour lire "GPU Memory Junction Temperature" (GDDR6X) et
   "GPU Hot Spot Temperature" sous Windows sur une RTX 3080 Ti, sans pilote tiers.
 * API du mineur (Rigel, lolMiner, GMiner exposent la temperature memoire) : seulement
   pendant le minage, donc utilisee avec une periode probatoire courte.
"""
from __future__ import annotations

import math
import struct
import subprocess
import time
from dataclasses import dataclass, field

from .util import IS_WINDOWS

NVSMI_FIELDS = ["index", "name", "temperature.gpu", "temperature.memory", "power.draw", "power.limit",
                "power.default_limit", "power.min_limit", "power.max_limit", "fan.speed", "utilization.gpu",
                "memory.used", "memory.total", "clocks.sm", "clocks.mem", "driver_version"]

CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0


@dataclass
class GpuSample:
    ts: float
    index: int = 0
    name: str = ""
    core: float | None = None
    mem: float | None = None
    hotspot: float | None = None
    power: float | None = None
    power_limit: float | None = None
    power_default: float | None = None
    power_min: float | None = None
    power_max: float | None = None
    fan: float | None = None
    util: float | None = None
    mem_used: float | None = None
    mem_total: float | None = None
    clock_sm: float | None = None
    clock_mem: float | None = None
    driver: str = ""
    sources: dict = field(default_factory=dict)


def _opt(v: str) -> float | None:
    v = v.strip()
    if not v or v.startswith("[") or v.upper() in ("N/A", "[N/A]", "NOT SUPPORTED"):
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def parse_nvidia_smi(raw: str) -> list[GpuSample]:
    out = []
    now = time.time()
    for line in raw.strip().splitlines():
        cols = [c.strip() for c in line.split(",")]
        if len(cols) != len(NVSMI_FIELDS):
            raise ValueError(f"Ligne nvidia-smi inattendue : {line!r}")
        s = GpuSample(ts=now, index=int(cols[0]), name=cols[1], core=_opt(cols[2]), mem=_opt(cols[3]),
                      power=_opt(cols[4]), power_limit=_opt(cols[5]), power_default=_opt(cols[6]),
                      power_min=_opt(cols[7]), power_max=_opt(cols[8]), fan=_opt(cols[9]), util=_opt(cols[10]),
                      mem_used=_opt(cols[11]), mem_total=_opt(cols[12]), clock_sm=_opt(cols[13]),
                      clock_mem=_opt(cols[14]), driver=cols[15])
        s.sources = {"core": "nvidia-smi" if s.core is not None else None,
                     "mem": "nvidia-smi" if s.mem is not None else None}
        out.append(s)
    if not out:
        raise ValueError("Aucun GPU NVIDIA detecte")
    return out


def nvidia_smi(timeout=8) -> list[GpuSample]:
    raw = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=" + ",".join(NVSMI_FIELDS), "--format=csv,noheader,nounits"],
        text=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)
    return parse_nvidia_smi(raw)


# ------------------------------------------------------------------ HWiNFO shared memory
HWINFO_MAP = "Global\\HWiNFO_SENS_SM2"
_HDR = struct.Struct("<IIIqIIIIII")             # signature, version, revision, poll_time, 6 x offsets/tailles
_READING = struct.Struct("<III128s128s16sdddd")  # type, sensor index, id, labels, unite, valeur, min, max, moy
SENSOR_TEMP = 1


def parse_hwinfo(buf: bytes) -> tuple[float, list[tuple[int, str, str, float]]]:
    """Analyse la memoire partagee HWiNFO. Renvoie (poll_time, [(sensor_idx, label, unite, valeur)])."""
    if len(buf) < _HDR.size:
        raise ValueError("Bloc HWiNFO trop court")
    sig, ver, rev, poll, s_off, s_size, s_num, r_off, r_size, r_num = _HDR.unpack_from(buf, 0)
    if sig not in (0x53695748, 0x44414544):  # 'HWiS' actif / 'DEAD' arrete
        raise ValueError("Signature HWiNFO absente")
    if sig == 0x44414544:
        raise ValueError("HWiNFO arrete (signature DEAD)")
    if r_size < _READING.size or r_num > 10000 or r_off + r_size * r_num > len(buf):
        raise ValueError("Structure HWiNFO incoherente")
    readings = []
    for i in range(r_num):
        t, sidx, rid, lo, lu, unit, val, *_ = _READING.unpack_from(buf, r_off + i * r_size)
        if t != SENSOR_TEMP:
            continue
        label = (lu.split(b"\0", 1)[0] or lo.split(b"\0", 1)[0]).decode("latin-1", "replace")
        readings.append((sidx, label, unit.split(b"\0", 1)[0].decode("latin-1", "replace"), val))
    return float(poll), readings


def read_hwinfo_raw() -> bytes:
    if not IS_WINDOWS:
        raise OSError("HWiNFO : Windows uniquement")
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenFileMappingW.restype = wintypes.HANDLE
    k32.MapViewOfFile.restype = ctypes.c_void_p
    k32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
    k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    h = k32.OpenFileMappingW(0x0004, False, HWINFO_MAP)  # FILE_MAP_READ
    if not h:
        raise OSError("HWiNFO non lance ou 'Shared Memory Support' desactive")
    try:
        view = k32.MapViewOfFile(h, 0x0004, 0, 0, 0)
        if not view:
            raise OSError("MapViewOfFile HWiNFO")
        try:
            hdr = ctypes.string_at(view, _HDR.size)
            *_, r_off, r_size, r_num = _HDR.unpack(hdr)
            total = min(r_off + r_size * r_num, 8 * 1024 * 1024)
            return ctypes.string_at(view, total)
        finally:
            k32.UnmapViewOfFile(view)
    finally:
        k32.CloseHandle(h)


def hwinfo_gpu_temps(readings, gpu_ordinal: int = 0) -> dict:
    """Extrait {'mem': .., 'hotspot': .., 'core': ..} pour le n-ieme GPU d'apres les libelles HWiNFO."""
    groups: dict[int, dict] = {}
    for sidx, label, unit, val in readings:
        lab = label.lower()
        key = None
        if "memory junction" in lab:
            key = "mem"
        elif "hot spot" in lab or "hotspot" in lab:
            key = "hotspot" if lab.startswith("gpu") else None
        elif lab == "gpu temperature":
            key = "core"
        if key:
            groups.setdefault(sidx, {})[key] = val
    gpus = [groups[k] for k in sorted(groups) if "mem" in groups[k] or "hotspot" in groups[k]]
    return gpus[gpu_ordinal] if gpu_ordinal < len(gpus) else {}


# ------------------------------------------------------------------ garde thermique
@dataclass
class ThermalVerdict:
    blocked: bool
    reasons: list[str]
    missing: list[str]


class ThermalGuard:
    """Arret / reprise avec hysteresis, refus de miner si un capteur indispensable manque.

    Un echantillon aberrant (hors [0,120] °C ou saut > 25 °C en un cycle) est ignore une fois ;
    trois anomalies consecutives bloquent le minage."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.blocked = {"core": False, "mem": False, "hotspot": False}
        self.last: dict[str, float] = {}
        self.anomalies = 0
        self.mining_since: float | None = None

    def _limit(self, k):
        c = self.cfg
        return (c[f"{k}_resume"] if self.blocked[k] else c[f"{k}_stop"])

    def evaluate(self, sample: GpuSample | None, *, now: float, mining: bool, sensor_age: dict | None = None,
                 mining_started: float | None = None) -> ThermalVerdict:
        reasons, missing = [], []
        if mining and mining_started is not None:
            self.mining_since = mining_started
        elif mining and self.mining_since is None:
            self.mining_since = now
        if not mining:
            self.mining_since = None
        if sample is None:
            return ThermalVerdict(True, ["telemetrie GPU indisponible"], ["core"])
        values = {"core": sample.core, "mem": sample.mem, "hotspot": sample.hotspot}
        sensor_age = sensor_age or {}
        bad = False
        for k, v in values.items():
            if v is None:
                continue
            if not (0 <= v <= 120) or (k in self.last and abs(v - self.last[k]) > 25):
                bad = True
                values[k] = None
                continue
            if sensor_age.get(k, 0) > self.cfg.get("sensor_stale_s", 15):
                values[k] = None
                missing.append(f"{k} (capteur fige)")
                continue
            self.last[k] = v
        self.anomalies = self.anomalies + 1 if bad else 0
        if self.anomalies >= 3:
            reasons.append("capteur incoherent (3 lectures aberrantes)")
        if values["core"] is None:
            missing.append("core")
            reasons.append("temperature GPU illisible")
        if values["mem"] is None and self.cfg.get("require_vram", True):
            in_probation = (mining and "miner" in self.cfg.get("vram_sources", [])
                            and now - (now if self.mining_since is None else self.mining_since) < self.cfg.get("miner_probation_s", 45))
            missing.append("mem")
            if not in_probation:
                reasons.append("temperature VRAM (GDDR6X) illisible : minage refuse")
        for k, label in (("core", "GPU"), ("mem", "VRAM"), ("hotspot", "Hotspot")):
            v = values[k]
            if v is None:
                continue
            if v >= self._limit(k):
                self.blocked[k] = True
                reasons.append(f"{label} {v:.0f}°C >= {self._limit(k)}°C")
            else:
                self.blocked[k] = False
        # Ventilateur arrete alors que le GPU chauffe : panne probable.
        if sample.fan is not None and sample.fan < 1 and (values["core"] or 0) >= 60 and (sample.power or 0) > 120:
            reasons.append("ventilateur a 0 % sous charge")
        return ThermalVerdict(bool(reasons), reasons, missing)

    def can_start(self, verdict: ThermalVerdict) -> bool:
        """Au demarrage, la VRAM peut n'etre lisible que via le mineur (probation)."""
        only_vram_missing = verdict.blocked and all("VRAM" in r for r in verdict.reasons)
        return not verdict.blocked or (only_vram_missing and "miner" in self.cfg.get("vram_sources", []))


class Sensors:
    """Fusionne nvidia-smi + HWiNFO + temperature memoire remontee par l'API du mineur."""

    def __init__(self, thermal_cfg: dict, gpu_index: int = 0, nvsmi=nvidia_smi, hwinfo=read_hwinfo_raw):
        self.cfg = thermal_cfg
        self.gpu_index = gpu_index
        self._nvsmi = nvsmi
        self._hwinfo = hwinfo
        self.hwinfo_error = ""
        self._hw_poll = (None, 0.0)  # (poll_time, horodatage local du dernier changement)
        self.miner_mem: tuple[float, float] | None = None  # (valeur, ts)

    def set_miner_mem(self, value: float | None, ts: float):
        if value is not None and 0 < value < 130:
            self.miner_mem = (value, ts)

    def read(self) -> tuple[GpuSample | None, dict]:
        now = time.time()
        ages: dict[str, float] = {}
        try:
            gpus = self._nvsmi()
        except Exception as e:  # nvidia-smi absent, pilote plante...
            return None, {"error": str(e)}
        s = next((g for g in gpus if g.index == self.gpu_index), None)
        if s is None:
            return None, {"error": f"GPU {self.gpu_index} introuvable"}
        srcs = self.cfg.get("vram_sources", [])
        if "nvidia-smi" not in srcs:
            s.mem = None
        if (s.mem is None or s.hotspot is None) and "hwinfo" in srcs:
            try:
                poll, readings = parse_hwinfo(self._hwinfo())
                if poll != self._hw_poll[0]:
                    self._hw_poll = (poll, now)
                ages_hw = now - self._hw_poll[1]
                t = hwinfo_gpu_temps(readings, self.gpu_index)
                if s.mem is None and "mem" in t:
                    s.mem, s.sources["mem"], ages["mem"] = t["mem"], "hwinfo", ages_hw
                if "hotspot" in t:
                    s.hotspot, s.sources["hotspot"], ages["hotspot"] = t["hotspot"], "hwinfo", ages_hw
                self.hwinfo_error = ""
            except Exception as e:
                self.hwinfo_error = str(e)
        if s.mem is None and "miner" in srcs and self.miner_mem:
            v, ts = self.miner_mem
            s.mem, s.sources["mem"], ages["mem"] = v, "mineur", now - ts
        return s, ages
