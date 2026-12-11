"""Watchdog independant : lance le moteur, le relance s'il plante ou se fige (heartbeat).

Lance par la tache planifiee Windows a l'ouverture de session. Le moteur ecrit `heartbeat`
toutes les ~2 s ; au-dela de `heartbeat_timeout_s` sans mise a jour, l'arbre de processus du
moteur est tue (le Job Object tue alors aussi le mineur) puis relance avec temporisation."""
from __future__ import annotations

import logging
import subprocess
import sys
import time

from . import config as cfgmod, util
from .miners import kill_tree

log = logging.getLogger("smartmining.watchdog")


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
                sleep(5)
            code = proc.returncode
            if code == 0:
                log.info("Moteur arrete proprement.")
                return 0
            if code == 2:   # instance deja active ailleurs
                sleep(60)
                continue
            fails = fails + 1 if time.time() - start < 600 else 1
            delay = 300 if code == 3 else backoff[min(fails - 1, len(backoff) - 1)]   # 3 = config invalide
            log.warning("Moteur interrompu (%s) : relance dans %s s", reason, delay)
            sleep(delay)
        return 1
    finally:
        lock.release()
