"""Point d'entree : python -m smartmining <commande>

  run            moteur (normalement lance par le watchdog)
  watchdog       superviseur qui lance et relance le moteur
  setup          assistant de configuration (wallets, profils, Telegram, autorisation)
  diagnose       diagnostic complet (capteurs, API, pools, reseau) [--bufferbloat]
  install-miner  telecharge un mineur officiel verifie : rigel | srbminer | lolminer | gminer
  benchmark      mesure reelle du hashrate d'un profil : --profile ID [--minutes 10]
  backtest       rejoue les cotations enregistrees [--synthetic pour une simulation]
  pause | resume etat persistant lu par le moteur
  unblock        leve les blocages de profils apres pannes repetees (seul deblocage d'un blocage definitif)
  status         resume de l'etat courant
  catalog        cryptos detectees / profils operationnels / profils incomplets (derniere cotation)
"""
from __future__ import annotations

import argparse
import json
import sys
import time


def _safe_console():
    """Console Windows en cp1252/cp850 ou sortie redirigee : un caractere non representable (✓, ✗, emoji)
    est remplace au lieu de faire planter la commande."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):   # pythonw (aucune console) ou flux deja ferme
            pass


def main(argv=None):
    _safe_console()
    ap = argparse.ArgumentParser(prog="smartmining", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    sub.add_parser("watchdog")
    sub.add_parser("setup")
    d = sub.add_parser("diagnose")
    d.add_argument("--bufferbloat", action="store_true")
    i = sub.add_parser("install-miner")
    i.add_argument("name")
    i.add_argument("--accept-unverified", action="store_true")
    b = sub.add_parser("benchmark")
    b.add_argument("--profile", required=True)
    b.add_argument("--minutes", type=float, default=10)
    bt = sub.add_parser("backtest")
    bt.add_argument("--synthetic", action="store_true")
    bt.add_argument("--days", type=float, default=30)
    sub.add_parser("pause")
    sub.add_parser("resume")
    sub.add_parser("unblock")
    sub.add_parser("status")
    sub.add_parser("catalog")
    a = ap.parse_args(argv)

    if a.cmd == "run":
        from .engine import main as run
        return run()
    if a.cmd == "watchdog":
        from .watchdog import run
        return run()
    if a.cmd == "setup":
        from .setup_wizard import wizard
        return wizard()
    if a.cmd == "diagnose":
        from .diagnose import run
        return run(bufferbloat=a.bufferbloat)
    if a.cmd == "install-miner":
        from .installer import install
        install(a.name, accept_unverified=a.accept_unverified)
        return 0
    if a.cmd == "benchmark":
        from .benchmark import run
        return run(a.profile, a.minutes)
    if a.cmd == "backtest":
        from . import backtest
        if a.synthetic:
            res = backtest.run(backtest.synthetic(a.days))
            print("SIMULATION SYNTHETIQUE (donnees aleatoires, aucune valeur de marche) :")
        else:
            from .db import Store
            st = Store()
            series = backtest.from_store(st, time.time() - a.days * 86400)
            st.close()
            if len(series) < 2:
                print("Backtest REEL impossible : aucune cotation enregistree. Le moteur enregistre les cotations "
                      "authentiques toutes les 5 min ; relancer apres quelques jours de fonctionnement.")
                return 1
            res = backtest.run(series)
            print("BACKTEST REEL sur cotations enregistrees (estimations WhatToMine, hors electricite) :")
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if a.cmd == "catalog":
        from . import catalog, config as cfgmod, wallets
        from .db import Store
        from .quotes import Snapshot, estimate_profile, indicative_estimates, legacy_quotes
        cfg = cfgmod.load()
        st = Store()
        cached = st.get("last_quotes")
        cat_cached = st.get("source_catalog") or {}
        st.close()
        if not cached or "source" not in cached:
            print("Aucune cotation enregistree : lancer le moteur (ou python -m smartmining diagnose).")
            return 1
        snap = Snapshot.from_dict(cached)
        cat = cat_cached.get("coins") or snap.catalog
        quotes = legacy_quotes(snap)
        age = time.time() - snap.ts
        ests = [estimate_profile(p, snap, quotes, wallet=wallets.usable_wallet(cfg, p["tag"]), stale_s=10**9)
                for p in cfg["profiles"]]
        ind = indicative_estimates(cfg, snap, quotes, stale_s=10**9)
        print(f"Source {snap.source}, cotation du {time.strftime('%d/%m %H:%M', time.localtime(snap.ts))}"
              + (" (ANCIENNE : moteur arrete ?)" if age > 3600 else ""))
        print(catalog.text(catalog.classify(cfg, ests, cat, indicative=ind), limit=200))
        return 0
    if a.cmd in ("pause", "resume", "status", "unblock"):
        from .db import Store
        st = Store()
        if a.cmd == "pause":
            st.set("paused", True)
            st.event("pause", detail="cli")
            print("Pause enregistree.")
        elif a.cmd == "resume":
            st.set("paused", False)
            st.event("resume", detail="cli")
            print("Reprise enregistree.")
        elif a.cmd == "unblock":
            blocked = {k: v for k, v in ((st.get("failure_state") or {}).get("blocked") or {}).items() if v > time.time()}
            st.set("unblock_request", time.time())
            print("Deblocage demande (applique par le moteur au prochain cycle). Profils bloques :",
                  ", ".join(blocked) or "aucun")
        else:
            for ts, kind, coin, detail, value in st.recent_events(15):
                print(time.strftime("%d/%m %H:%M:%S", time.localtime(ts)), kind, coin or "", detail or "", "" if value is None else value)
            print("Pause :", st.get("paused", False))
            blocked = {k: v for k, v in ((st.get("failure_state") or {}).get("blocked") or {}).items() if v > time.time()}
            for k, v in blocked.items():
                print("Profil bloque :", k, "DEFINITIF (python -m smartmining unblock)" if v >= 1e17 else
                      "jusqu'a " + time.strftime("%d/%m %H:%M", time.localtime(v)))
        st.close()
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
