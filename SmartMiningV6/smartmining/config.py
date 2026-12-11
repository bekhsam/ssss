"""Configuration : valeurs par defaut, validation stricte, secrets chiffres (DPAPI Windows)."""
from __future__ import annotations

import base64
import copy
import json
import os
import pathlib
import re

from . import util
from .util import IS_WINDOWS

CONFIG_NAME = "config.json"
SECRETS_NAME = "secrets.dat"

# Seuils V5 conserves ; bornes de securite au-dela desquelles la config est refusee.
DEFAULTS: dict = {
    "version": 6,
    "mining_authorized": False,
    "authorization": {"at": "", "checks": []},
    "quotes": {
        "source": "auto",                                   # auto | whattomine-legacy | whattomine-v1
        "url": "https://whattomine.com/coins.json",         # interface historique (sans cle)
        "v1_url": "https://whattomine.com/api/v1",          # API documentee (jeton dans secrets.dat)
        "v1_min_interval_s": 1800,                          # espacement minimal des appels /calculate (quota)
        "fiat_url": "https://api.coinbase.com/v2/exchange-rates?currency=BTC",
        "refresh_s": 300,
        "stale_s": 900,
        "keep_current_grace_s": 21600,
        "price_mode": "conservative",
        "min_volume_btc": 0.05,
        "user_agent": "SmartMiningV6/6.0 (+local profit switcher)",
    },
    "switching": {"margin": 0.10, "confirm_s": 900, "min_run_s": 1800, "max_switches_per_day": 8},
    "thermal": {
        "core_stop": 75, "core_resume": 65,
        "mem_stop": 90, "mem_resume": 80,
        "hotspot_stop": 95, "hotspot_resume": 85,
        "require_vram": True,
        "vram_sources": ["nvidia-smi", "hwinfo", "miner"],
        "miner_probation_s": 45,
        "poll_s": 2,
        "sensor_stale_s": 15,
    },
    "gaming": {
        "enabled": True,
        "resume_delay_s": 60,
        "pause_on_user_input": False,
        "user_idle_s": 60,
        "detect_fullscreen": True,
        "detect_gamepad": True,
        "gamepad_idle_s": 120,
        "detect_gpu_3d": True,
        "gpu_3d_threshold": 15.0,
        "game_processes": [],
        "game_dirs": [
            "C:\\Program Files (x86)\\Steam\\steamapps\\common",
            "C:\\Program Files\\Epic Games",
            "C:\\XboxGames",
            "C:\\Program Files\\EA Games",
            "C:\\Program Files (x86)\\Ubisoft\\Ubisoft Game Launcher\\games",
            "C:\\Program Files (x86)\\GOG Galaxy\\Games",
            "C:\\Program Files (x86)\\Battle.net",
            "C:\\Riot Games",
        ],
        "ignore_processes": [
            "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe", "galaxyclient.exe",
            "battle.net.exe", "eadesktop.exe", "upc.exe", "riotclientservices.exe",
            "dwm.exe", "explorer.exe", "nvcontainer.exe", "nvidia share.exe", "nvidia overlay.exe",
            "msiafterburner.exe", "rtss.exe", "hwinfo64.exe", "steamservice.exe",
            "searchhost.exe", "startmenuexperiencehost.exe", "textinputhost.exe", "shellexperiencehost.exe",
        ],
        "fullscreen_ignore": ["chrome.exe", "msedge.exe", "firefox.exe", "vlc.exe"],
    },
    "optimizer": {
        "enabled": False,
        "step_pct": 5,
        "min_pct": 60,
        "window_s": 300,
        "min_hashrate_ratio": 0.97,
        "max_reject_rate": 0.02,
        "lock_core_clock_mhz": 0,
        "afterburner_exe": "C:\\Program Files (x86)\\MSI Afterburner\\MSIAfterburner.exe",
        "afterburner_gaming_profile": 0,
    },
    "network": {
        "probe_interval_s": 60,
        "probe_timeout_s": 3.0,
        "dns_test_hosts": ["github.com", "api.telegram.org"],
        "bufferbloat_url": "https://speed.cloudflare.com/__down?bytes=25000000",
        "bufferbloat_target": "1.1.1.1:443",
    },
    "watchdog": {"heartbeat_timeout_s": 120, "stall_timeout_s": 600, "max_restarts_per_hour": 6,
                 "restart_backoff_s": [10, 30, 60, 180, 300],
                 "block_s": 3600,                     # blocage d'un profil apres max_restarts_per_hour pannes
                 "max_blocks_per_day": 3,             # au-dela : blocage DEFINITIF (deblocage manuel /unblock)
                 "max_engine_restarts_per_hour": 5,   # watchdog : relances du moteur avant pause longue
                 "engine_cooldown_s": 3600},
    "telegram": {"enabled": False, "allowed_chat_ids": [], "daily_report_hour": 20, "alert_cooldown_s": 900},
    "dashboard": {"enabled": True, "port": 8765},
    "pool_poll_s": 900,
    "power_price_eur_kwh": None,
    "gpu_index": 0,
    "wallets": {},
    "profiles": [],
}

PROFILE_DEFAULTS = {
    "enabled": False,
    "hashrate": 0.0,
    "hashrate_unit": "MH",
    "power_w": 0.0,
    "pool_fee": 0.01,
    "miner_fee": 0.01,
    "worker": "rig1",
    "pools": [],
    "args": [],
    "api_port": 0,
    "api_type": "",
    "payout": None,
    "stall_timeout_s": None,
    "afterburner_profile": 0,
}

PLACEHOLDERS = {"pool", "wallet", "worker", "api_port", "core_stop", "core_resume", "mem_stop", "mem_resume", "pool_host", "pool_port"}


class ConfigError(ValueError):
    pass


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def config_path() -> pathlib.Path:
    return util.data_dir() / CONFIG_NAME


def load(path: pathlib.Path | None = None) -> dict:
    path = path or config_path()
    raw = util.read_json(path, default={})
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("config.json doit contenir un objet JSON")
    cfg = _merge(DEFAULTS, raw)
    cfg["profiles"] = [_merge(PROFILE_DEFAULTS, p) for p in cfg.get("profiles") or []]
    validate(cfg)
    return cfg


def save(cfg: dict, path: pathlib.Path | None = None) -> None:
    validate(cfg)
    util.atomic_write_json(path or config_path(), cfg)


def _num(cfg, path, lo, hi):
    cur = cfg
    for k in path.split("."):
        cur = cur[k]
    if isinstance(cur, bool) or not isinstance(cur, (int, float)) or not (lo <= cur <= hi):
        raise ConfigError(f"{path}={cur!r} hors bornes [{lo}, {hi}]")
    return cur


def validate(cfg: dict) -> None:
    t = cfg["thermal"]
    _num(cfg, "thermal.core_stop", 50, 83)
    _num(cfg, "thermal.core_resume", 35, 80)
    _num(cfg, "thermal.mem_stop", 60, 100)
    _num(cfg, "thermal.mem_resume", 40, 95)
    _num(cfg, "thermal.hotspot_stop", 60, 105)
    _num(cfg, "thermal.hotspot_resume", 40, 100)
    for a in ("core", "mem", "hotspot"):
        if t[f"{a}_resume"] > t[f"{a}_stop"] - 5:
            raise ConfigError(f"thermal.{a}_resume doit etre au moins 5 degres sous {a}_stop")
    _num(cfg, "thermal.poll_s", 1, 10)
    unknown = set(t["vram_sources"]) - {"nvidia-smi", "hwinfo", "miner"}
    if unknown:
        raise ConfigError(f"Sources VRAM inconnues : {unknown}")
    _num(cfg, "switching.margin", 0.0, 1.0)
    _num(cfg, "switching.confirm_s", 0, 86400)
    _num(cfg, "switching.min_run_s", 0, 86400)
    _num(cfg, "switching.max_switches_per_day", 1, 96)
    _num(cfg, "quotes.refresh_s", 60, 3600)
    _num(cfg, "quotes.stale_s", 120, 86400)
    _num(cfg, "gaming.resume_delay_s", 10, 3600)
    _num(cfg, "optimizer.min_pct", 50, 100)
    _num(cfg, "optimizer.step_pct", 1, 15)
    _num(cfg, "dashboard.port", 1024, 65535)
    _num(cfg, "watchdog.max_restarts_per_hour", 1, 30)
    _num(cfg, "watchdog.block_s", 60, 7 * 86400)
    _num(cfg, "watchdog.max_blocks_per_day", 1, 24)
    _num(cfg, "watchdog.max_engine_restarts_per_hour", 1, 60)
    _num(cfg, "watchdog.engine_cooldown_s", 60, 86400)
    bo = cfg["watchdog"]["restart_backoff_s"]
    if not bo or any(not isinstance(x, (int, float)) or x < 1 for x in bo):
        raise ConfigError("watchdog.restart_backoff_s : liste de delais >= 1 s")
    if cfg["quotes"]["price_mode"] not in ("current", "24h", "conservative"):
        raise ConfigError("quotes.price_mode : current | 24h | conservative")
    for k in ("url", "v1_url", "fiat_url"):
        if not str(cfg["quotes"][k]).startswith("https://"):
            raise ConfigError(f"quotes.{k} doit etre en HTTPS")
    if cfg["quotes"]["source"] not in ("auto", "whattomine", "whattomine-legacy", "whattomine-v1"):
        raise ConfigError("quotes.source : auto | whattomine-legacy | whattomine-v1")
    _num(cfg, "quotes.v1_min_interval_s", 300, 86400)
    ids = set()
    for p in cfg["profiles"]:
        validate_profile(p)
        if p["id"] in ids:
            raise ConfigError(f"Profil duplique : {p['id']}")
        ids.add(p["id"])
    for tag, w in (cfg.get("wallets") or {}).items():
        if not isinstance(w, dict) or "address" not in w:
            raise ConfigError(f"wallets.{tag} doit contenir 'address'")


def validate_profile(p: dict) -> None:
    for k in ("id", "coin", "tag", "algorithm", "miner", "exe"):
        if not isinstance(p.get(k), str) or not p[k].strip():
            raise ConfigError(f"Profil : champ '{k}' obligatoire")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", p["id"]):
        raise ConfigError(f"Profil {p['id']!r} : identifiant invalide")
    util.to_hs(1, p["hashrate_unit"])
    for k in ("pool_fee", "miner_fee"):
        if not (0 <= float(p[k]) < 0.2):
            raise ConfigError(f"Profil {p['id']} : {k} doit etre entre 0 et 0.2")
    if float(p["hashrate"]) < 0 or float(p["power_w"]) < 0:
        raise ConfigError(f"Profil {p['id']} : valeurs negatives")
    if not isinstance(p["args"], list) or not all(isinstance(a, str) for a in p["args"]):
        raise ConfigError(f"Profil {p['id']} : args doit etre une liste de chaines")
    used = set()
    for a in p["args"]:
        used |= set(re.findall(r"\{(\w+)\}", a))
    bad = used - PLACEHOLDERS
    if bad:
        raise ConfigError(f"Profil {p['id']} : variables inconnues {bad}")
    if p["enabled"]:
        if "wallet" not in used or "pool" not in used and "pool_host" not in used:
            raise ConfigError(f"Profil {p['id']} : args doit contenir {{wallet}} et {{pool}}")
        if not p["pools"]:
            raise ConfigError(f"Profil {p['id']} : au moins un pool requis")
        if float(p["hashrate"]) <= 0:
            raise ConfigError(f"Profil {p['id']} : hashrate mesure requis (lancer le benchmark)")
    for pool in p["pools"]:
        if not isinstance(pool, dict) or not re.fullmatch(r"[a-z0-9+]+://[A-Za-z0-9.-]+:\d{1,5}(/.*)?", pool.get("url", "")):
            raise ConfigError(f"Profil {p['id']} : pool invalide {pool!r} (format stratum+tcp://hote:port)")
    if p.get("api_port") and not (1024 <= int(p["api_port"]) <= 65535):
        raise ConfigError(f"Profil {p['id']} : api_port invalide")


# ------------------------------------------------------------------ secrets
def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    inp = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    crypt32 = ctypes.windll.crypt32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(inp), None, None, None, None, 0x1, ctypes.byref(out))  # CRYPTPROTECT_UI_FORBIDDEN
    if not ok:
        raise OSError("DPAPI a echoue")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def save_secrets(secrets: dict) -> None:
    raw = json.dumps(secrets).encode()
    path = util.data_dir() / SECRETS_NAME
    if IS_WINDOWS:
        blob = b"DPAPI1:" + base64.b64encode(_dpapi(raw, True))
    else:
        blob = b"PLAIN1:" + base64.b64encode(raw)
    util.atomic_write_text(path, blob.decode())
    if not IS_WINDOWS:
        os.chmod(path, 0o600)


def load_secrets() -> dict:
    path = util.data_dir() / SECRETS_NAME
    if not path.exists():
        return {}
    blob = path.read_text().strip().encode()
    kind, _, b64 = blob.partition(b":")
    raw = base64.b64decode(b64)
    if kind == b"DPAPI1":
        raw = _dpapi(raw, False)
    elif kind != b"PLAIN1":
        raise ConfigError("secrets.dat illisible")
    secrets = json.loads(raw)
    for v in secrets.values():
        if isinstance(v, str):
            util.register_secret(v)
    return secrets


def render_args(profile: dict, wallet: str, pool_url: str, thermal: dict) -> list[str]:
    host_port = pool_url.split("://", 1)[-1].split("/", 1)[0]
    host, _, port = host_port.rpartition(":")
    values = {
        "pool": pool_url, "pool_host": host, "pool_port": port, "wallet": wallet,
        "worker": profile.get("worker") or "rig1", "api_port": str(profile.get("api_port") or 0),
        "core_stop": str(int(thermal["core_stop"])), "core_resume": str(int(thermal["core_resume"])),
        "mem_stop": str(int(thermal["mem_stop"])), "mem_resume": str(int(thermal["mem_resume"])),
    }
    out = []
    for a in profile["args"]:
        out.append(re.sub(r"\{(\w+)\}", lambda m: values[m.group(1)], a))
    return out
