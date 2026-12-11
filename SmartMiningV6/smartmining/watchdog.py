"""Watchdog independant : lance le moteur, le relance s'il plante ou se fige (heartbeat).

Lance par la tache planifiee Windows a l'ouverture de session. Le moteur ecrit `heartbeat`
toutes les ~2 s ; au-dela de `heartbeat_timeout_s` sans mise a jour, l'arbre de processus du
moteur est tue (le Job Object tue alors aussi le mineur) puis relance avec temporisation.

Bornes (aucune relance infinie a cadence rapide) :
- apres chaque arret anormal du moteur, le mineur eventuellement reste orphelin est tue (PID + chemin
  verifies) : jamais de minage sans moteur pour surveiller les temperatures ;
- au-dela de `max_engine_restarts_per_hour` arrets anormaux en 1 h : pause longue `engine_cooldown_s` ;
- les relances du MINEUR sont bornees par le moteur lui-meme (compteurs persistants dans SQLite,
  blocage 1 h puis blocage definitif) : redemarrer le moteur ne remet pas ces compteurs a zero."""
from __future__ import annotations

import logging
import subprocess
import sys
import time

from . import config as cfgmod, util
from .miners import kill_orphan, kill_tree

log = logging.getLogger("smartmining.watchdog")
POLL_S = 5


def run(python=sys.executable, max_cycles: int | None = None, sleep=time.sleep):
    util.setup_logging("watchdog")
    lock = util.InstanceLock("watchdog")
    if not lock.acquire():
        log.error("Watchdog deja actif : arret.")
        return 2
    try:
        try:
            wd = cfgmod.load()["watchdog"]
        except Exception:
            wd = cfgmod.DEFAULTS["watchdog"]
        hb = util.data_dir() / "heartbeat"
        backoff = list(wd["restart_backoff_s"])
        max_exits = int(wd.get("max_engine_restarts_per_hour", 5))
        cooldown = float(wd.get("engine_cooldown_s", 3600))
        exits: list[float] = []
        fails = 0
        cycles = 0
        while max_cycles is None or cycles < max_cycles:
            cycles += 1
            start = time.time()
            flags = 0x08000000 if util.IS_WINDOWS else 0
            proc = subprocess.Popen([python, "-m", "smartmining", "run"], cwd=str(util.ROOT), creationflags=flags,
                                    **({} if util.IS_WINDOWS else {"start_new_session": True}))
            log.info("Moteur lance (PID %s)", proc.pid)
            reason = ""
            while True:
                code = proc.poll()
                if code is not None:
                    reason = f"sortie code {code}"
                    break
                age = time.time() - max(start, hb.stat().st_mtime if hb.exists() else 0)
                if age > wd["heartbeat_timeout_s"] and time.time() - start > min(60, wd["heartbeat_timeout_s"]):
                    reason = f"moteur fige ({int(age)} s sans heartbeat)"
                    kill_tree(proc.pid)
                    try:
                        proc.wait(timeout=30)
                    except subprocess.TimeoutExpired:
                        pass
                    break
                sleep(POLL_S)
            code = proc.returncode
            if code == 0:
                log.info("Moteur arrete proprement.")
                return 0
            if code == 2:   # instance deja active ailleurs
                sleep(60)
                continue
            _kill_orphan_miner(reason)
            now = time.time()
            exits = [t for t in exits if now - t < 3600] + [now]
            fails = fails + 1 if now - start < 600 else 1
            if len(exits) >= max_exits:
                delay = cooldown
                exits, fails = [], 0
                log.error("Moteur interrompu %s fois en 1 h (%s) : pause de %s s avant nouvelle tentative",
                          max_exits, reason, int(delay))
                _event("watchdog_cooldown", f"{max_exits} arrets anormaux en 1 h ; dernier : {reason}", delay)
            else:
                delay = 300 if code == 3 else backoff[min(fails - 1, len(backoff) - 1)]   # 3 = config invalide
                log.warning("Moteur interrompu (%s) : relance dans %s s", reason, delay)
                _event("engine_restart", reason, delay)
            sleep(delay)
        return 1
    finally:
        lock.release()


def _event(kind: str, detail: str, value=None) -> None:
    try:
        from .db import Store
        st = Store()
        try:
            st.event(kind, detail=detail, value=value)
        finally:
            st.close()
    except Exception as e:   # la base ne doit jamais empecher la supervision
        log.warning("Journal SQLite indisponible : %s", e)


def _kill_orphan_miner(reason: str) -> bool:
    """Le moteur est mort : tue le mineur qu'il supervisait (PID ET chemin d'executable verifies)."""
    try:
        from .db import Store
        st = Store()
        try:
            prev = st.get("miner_process") or {}
            if kill_orphan(prev.get("pid"), prev.get("exe")):
                st.event("orphan_killed", detail=f"watchdog apres arret du moteur ({reason}) : {prev}")
                log.warning("Mineur orphelin tue par le watchdog : %s", prev)
                return True
        finally:
            st.close()
    except Exception as e:
        log.warning("Verification du mineur orphelin impossible : %s", e)
    return False
