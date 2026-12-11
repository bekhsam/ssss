"""Diagnostic complet en lecture seule. Produit data/diagnostic_<date>.txt (sans secrets)."""
from __future__ import annotations

import ctypes
import os
import platform
import subprocess
import time

from . import config as cfgmod, network, util, wallets
from .installer import check_exe
from . import catalog
from .profit import http_json, parse_fiat, parse_whattomine
from .quotes import QuoteService, Snapshot, estimate_profile, indicative_estimates, legacy_quotes
from .telemetry import Sensors, ThermalGuard


def hardware() -> dict:
    info = {"os": platform.platform(), "python": platform.python_version(), "cpu": platform.processor() or platform.machine(),
            "cores": os.cpu_count()}
    if util.IS_WINDOWS:
        class MEM(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong), ("ullTotalPhys", ctypes.c_ulonglong),
                        ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MEM()
        m.dwLength = ctypes.sizeof(m)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        info["ram_gb"] = round(m.ullTotalPhys / 2**30, 1)
        info["pagefile_gb"] = round(m.ullTotalPageFile / 2**30, 1)
        try:
            info["cpu"] = subprocess.check_output(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"],
                                                  text=True, timeout=20, creationflags=0x08000000).strip()
        except Exception:
            pass
    else:
        try:
            info["ram_gb"] = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)
        except (ValueError, OSError):
            pass
    return info


def run(bufferbloat=False, out=print) -> int:
    lines: list[str] = []

    def say(status, msg):
        line = f"[{status:^5}] {msg}"
        lines.append(line)
        out(line)

    problems = 0
    say("INFO", f"Smart Mining V6 - diagnostic du {time.strftime('%d/%m/%Y %H:%M')}")
    for k, v in hardware().items():
        say("INFO", f"{k} : {v}")
    try:
        cfg = cfgmod.load()
        say("OK", "config.json valide")
    except Exception as e:
        say("ECHEC", f"config.json : {e}")
        cfg = cfgmod._merge(cfgmod.DEFAULTS, {})
        problems += 1
    # Capteurs
    sensors = Sensors(cfg["thermal"], cfg.get("gpu_index", 0))
    sample, info = sensors.read()
    if sample is None:
        say("ECHEC", f"nvidia-smi : {info.get('error')}")
        problems += 1
    else:
        say("OK", f"GPU {sample.name} pilote {sample.driver} : coeur {sample.core} °C, {sample.power} W, limite {sample.power_limit} W "
                  f"(defaut {sample.power_default}, min {sample.power_min}, max {sample.power_max})")
        if sample.mem is None:
            say("ECHEC", "Temperature VRAM GDDR6X illisible. Installer HWiNFO64 (hwinfo.com), activer Settings > "
                         "'Shared Memory Support' et le lancer au demarrage. Erreur HWiNFO : " + (sensors.hwinfo_error or "-"))
            problems += 1
        else:
            say("OK", f"VRAM {sample.mem} °C (source {sample.sources.get('mem')}), hotspot {sample.hotspot} °C")
        v = ThermalGuard(cfg["thermal"]).evaluate(sample, now=time.time(), mining=False)
        say("OK" if not v.blocked else "ALERTE", "Garde thermique : " + ("aucun blocage" if not v.blocked else "; ".join(v.reasons)))
    # Cotations : les deux interfaces WhatToMine sont testees, la source retenue est indiquee
    q = cfg["quotes"]
    fiat = None
    snap: Snapshot | None = None
    try:
        quotes, errs = parse_whattomine(http_json(q["url"], q["user_agent"]))
        say("OK", f"WhatToMine coins.json (historique, sans cle) : {len({x.name for x in quotes.values()})} cryptos lues, "
                  f"{len(errs)} entrees ignorees")
    except Exception as e:
        say("ALERTE", f"WhatToMine coins.json ({q['url']}) : {e}")
    try:
        fiat = parse_fiat(http_json(q["fiat_url"], q["user_agent"]))
        say("OK", f"Cours BTC : {fiat['USD']:.0f} USD / {fiat['EUR']:.0f} EUR")
    except Exception as e:
        say("ECHEC", f"Cours BTC ({q['fiat_url']}) : {e}")
        problems += 1
    secrets = {}
    try:
        secrets = cfgmod.load_secrets()
    except Exception as e:
        say("ALERTE", f"secrets.dat illisible : {e}")
    svc = QuoteService(q, secrets)
    say("INFO", f"Source configuree : {svc.configured()} ; jeton API v1 : {'present' if svc.has_token() else 'absent'}")
    try:
        snap = svc.fetch_snapshot(cfg["profiles"])
        say("OK", f"Source utilisee : {snap.source} ({len(snap.catalog)} cryptos)" +
                  (f" - {svc.status['fallback']}" if svc.status.get("fallback") else ""))
        if snap.source == "whattomine-v1":
            qu = svc.v1_client().quota()
            say("INFO", f"Quota API v1 : limite {qu.get('limit', '?')}, utilise {qu.get('used', '?')}, restant {qu.get('remaining', '?')}")
    except Exception as e:
        say("ECHEC", f"Aucune source de cotation exploitable : {util.redact(str(e))}")
        problems += 1
    # Wallets
    for tag, w in (cfg.get("wallets") or {}).items():
        r = wallets.validate(tag, w.get("address", ""), w.get("format"))
        say("OK" if r.ok and (r.checksum_verified or w.get("confirmed")) else "ECHEC", f"Wallet {tag} : {r.message} [{r.network}]")
    # Profils
    for p in cfg["profiles"]:
        tag = f"Profil {p['id']}"
        if not p.get("enabled"):
            say("INFO", f"{tag} : desactive")
            continue
        if not os.path.isfile(p["exe"]):
            say("ECHEC", f"{tag} : executable introuvable {p['exe']}")
            problems += 1
        else:
            integ = check_exe(p["exe"])
            say("OK" if integ is not False else "ECHEC", f"{tag} : mineur {'integre' if integ else 'MODIFIE' if integ is False else 'installe manuellement (non verifie)'}")
        if snap is not None:
            e = estimate_profile(p, snap, legacy_quotes(snap), wallet=wallets.usable_wallet(cfg, p["tag"]), stale_s=7200)
            say("OK" if not e.excluded else "ALERTE", f"{tag} : " + (e.excluded or f"{e.usd_day:.3f} $/j, {e.eur_day:.3f} €/j, {e.coins_day:.5f} {e.tag}/j (part reseau {e.network_share:.2e})"))
        for pl in p["pools"]:
            host, port = network.host_port(pl["url"])
            rtt, dns, err = network.tcp_rtt(host, port)
            say("OK" if rtt is not None else "ECHEC", f"{tag} pool {pl['url']} : " + (f"{rtt:.0f} ms (DNS {dns:.0f} ms)" if rtt is not None else err))
        if p.get("payout") and wallets.usable_wallet(cfg, p["tag"]):
            try:
                raw = http_json(p["payout"]["url"].replace("{wallet}", wallets.usable_wallet(cfg, p["tag"])), q["user_agent"])
                st = raw.get("stats", {}) if isinstance(raw, dict) else {}
                say("INFO", f"{tag} API pool : valeurs brutes stats={ {k: st.get(k) for k in ('balance', 'immature', 'paid')} } "
                            f"-> comparer au site du pool pour fixer amount_divisor (actuel {p['payout'].get('amount_divisor')})")
            except Exception as e:
                say("ALERTE", f"{tag} API pool : {e}")
    # Cryptos detectees / profils operationnels / incomplets
    if snap is not None:
        ests = [estimate_profile(p, snap, legacy_quotes(snap), wallet=wallets.usable_wallet(cfg, p["tag"]), stale_s=7200)
                for p in cfg["profiles"]]
        ind = indicative_estimates(cfg, snap, legacy_quotes(snap), stale_s=7200)
        for line in catalog.text(catalog.classify(cfg, ests, snap.catalog, indicative=ind), limit=40).splitlines():
            say("INFO", line)
    # Reseau
    ad = network.adapter_info()
    if ad:
        say("OK" if ad.get("ethernet") else "ALERTE", f"Interface : {'Ethernet' if ad.get('ethernet') else 'pas d Ethernet actif'} {ad.get('error', '')}")
    for h in cfg["network"]["dns_test_hosts"]:
        t0 = time.perf_counter()
        try:
            import socket
            socket.getaddrinfo(h, 443)
            say("OK", f"DNS {h} : {(time.perf_counter() - t0) * 1000:.0f} ms")
        except OSError as e:
            say("ECHEC", f"DNS {h} : {e}")
    if bufferbloat:
        r = network.bufferbloat_test(cfg["network"]["bufferbloat_target"], cfg["network"]["bufferbloat_url"])
        say("INFO", f"Bufferbloat : {r}")
    for tip in network.FREEBOX_TIPS:
        say("INFO", "Conseil : " + tip)
    if util.IS_WINDOWS:
        r = subprocess.run(["schtasks", "/Query", "/TN", "SmartMiningV6"], capture_output=True, text=True, creationflags=0x08000000)
        say("OK" if r.returncode == 0 else "ALERTE", "Tache planifiee SmartMiningV6 " + ("presente" if r.returncode == 0 else "absente"))
    say("INFO", f"Minage autorise : {cfg.get('mining_authorized')}")
    say("INFO", f"{problems} probleme(s) bloquant(s)")
    path = util.data_dir() / f"diagnostic_{time.strftime('%Y%m%d_%H%M%S')}.txt"
    util.atomic_write_text(path, util.redact("\n".join(lines)) + "\n")
    out(f"Rapport : {path}")
    return 0 if problems == 0 else 1
