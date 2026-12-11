"""Point d'entree : python -m smartmining <commande>

  run            moteur (normalement lance par le watchdog)
  watchdog       superviseur qui lance et relance le moteur
  setup          assistant de configuration (wallets, profils, Telegram, autorisation)
  diagnose       diagnostic complet (capteurs, API, pools, reseau) [--bufferbloat]
  install-miner  telecharge un mineur officiel verifie : rigel | srbminer | lolminer | gminer
  benchmark      mesure reelle du hashrate d'un profil : --profile ID [--minutes 10]
  backtest       rejoue les cotations enregistrees [--synthetic pour une simulation]
  pause | resume etat persistant lu par le moteur
  status         resume de l'etat courant
"""
from __future__ import annotations

import argparse
import json
import sys
import time


def main(argv=None):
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
    sub.add_parser("status")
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
            series = backtest.from_store(Store(), time.time() - a.days * 86400)
            if len(series) < 2:
                print("Backtest REEL impossible : aucune cotation enregistree. Le moteur enregistre les cotations "
                      "authentiques toutes les 5 min ; relancer apres quelques jours de fonctionnement.")
                return 1
            res = backtest.run(series)
            print("BACKTEST REEL sur cotations enregistrees (estimations WhatToMine, hors electricite) :")
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    if a.cmd in ("pause", "resume", "status"):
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
        else:
            for ts, kind, coin, detail, value in st.recent_events(15):
                print(time.strftime("%d/%m %H:%M:%S", time.localtime(ts)), kind, coin or "", detail or "", "" if value is None else value)
            print("Pause :", st.get("paused", False))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
