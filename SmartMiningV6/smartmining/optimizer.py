"""GPU Optimizer : reglage progressif de la limite de puissance via nvidia-smi (interface NVIDIA officielle).

Ce qui est automatise :
 * power limit (`nvidia-smi -pl`, droits administrateur requis, non persistant au redemarrage) ;
 * verrouillage optionnel de la frequence coeur (`nvidia-smi -lgc`, si le pilote l'accepte) ;
 * bascule de profils MSI Afterburner (`MSIAfterburner.exe -ProfileN`) pour la memoire, que
   nvidia-smi ne sait pas regler sous Windows. Les profils Afterburner sont crees par l'utilisateur.
Jamais : flash BIOS, depassement de la limite max du pilote, augmentation de tension.

Algorithme : partir de 100 % de la limite par defaut, descendre par pas de `step_pct` tant que
le hashrate reste >= `min_hashrate_ratio` x meilleur hashrate et que les rejets restent sous
`max_reject_rate`. Au premier echec : retour au dernier palier stable, profil fige et sauvegarde.
"""
from __future__ import annotations

import logging
import subprocess
import time

from . import util
from .telemetry import CREATE_NO_WINDOW

log = logging.getLogger("smartmining.optimizer")


class NvidiaControl:
    def __init__(self, gpu_index=0, runner=subprocess.run):
        self.i = str(gpu_index)
        self._run = runner
        self.last_error = ""

    def _cmd(self, *args) -> bool:
        try:
            r = self._run(["nvidia-smi", "-i", self.i, *args], capture_output=True, text=True, timeout=20,
                          creationflags=CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as e:
            self.last_error = str(e)
            return False
        if r.returncode != 0:
            self.last_error = (r.stdout + r.stderr).strip()[:300]
            return False
        return True

    def set_power_limit(self, watts: float) -> bool:
        return self._cmd("-pl", f"{watts:.0f}")

    def lock_core_clock(self, mhz: int) -> bool:
        return self._cmd("-lgc", f"0,{mhz}")

    def reset_clocks(self) -> bool:
        return self._cmd("-rgc")


def afterburner_profile(exe: str, n: int) -> bool:
    if not exe or not (1 <= int(n) <= 5):
        return False
    try:
        subprocess.Popen([exe, f"-Profile{int(n)}"], creationflags=CREATE_NO_WINDOW)
        return True
    except OSError as e:
        log.warning("Afterburner : %s", e)
        return False


class PowerTuner:
    """Machine a etats par algorithme ; etat persiste dans gpu_profiles.json."""

    def __init__(self, cfg: dict, default_w: float, min_w: float, max_w: float, saved: dict | None = None):
        self.cfg = cfg
        self.default_w, self.min_w, self.max_w = default_w, min_w, max_w
        self.profiles: dict = saved or {}

    def _floor(self):
        return max(self.min_w, self.default_w * self.cfg["min_pct"] / 100)

    def target(self, algo: str) -> float:
        p = self.profiles.get(algo)
        if not p:
            p = self.profiles[algo] = {"state": "tuning", "current_w": self.default_w, "stable_w": self.default_w,
                                       "best_hashrate": 0.0, "results": {}, "updated": time.time()}
        w = p["stable_w"] if p["state"] == "stable" else p["current_w"]
        return float(min(self.max_w, max(self._floor(), w)))

    def report(self, algo: str, hashrate: float | None, reject_rate: float, power_w: float | None,
               errors: bool = False) -> float:
        """Resultat d'une fenetre de mesure a la limite courante. Renvoie la prochaine limite."""
        p = self.profiles.setdefault(algo, {"state": "tuning", "current_w": self.default_w, "stable_w": self.default_w,
                                            "best_hashrate": 0.0, "results": {}, "updated": time.time()})
        p["updated"] = time.time()
        if p["state"] == "stable":
            if errors or reject_rate > self.cfg["max_reject_rate"] * 2:
                # instabilite meme au palier stable : on remonte d'un pas (prudence)
                p["stable_w"] = min(self.default_w, p["stable_w"] + self.default_w * self.cfg["step_pct"] / 100)
            return self.target(algo)
        cur = p["current_w"]
        ok = (not errors and hashrate is not None and hashrate > 0 and reject_rate <= self.cfg["max_reject_rate"]
              and hashrate >= p["best_hashrate"] * self.cfg["min_hashrate_ratio"])
        p["results"][f"{cur:.0f}"] = {"hashrate": hashrate, "reject_rate": reject_rate, "power_w": power_w,
                                      "efficiency": (hashrate / power_w) if hashrate and power_w else None, "ok": ok}
        if ok:
            p["best_hashrate"] = max(p["best_hashrate"], hashrate)
            p["stable_w"] = cur
            nxt = cur - self.default_w * self.cfg["step_pct"] / 100
            if nxt < self._floor():
                p["state"] = "stable"
            else:
                p["current_w"] = nxt
        else:
            p["state"] = "stable"   # retour au dernier palier valide
            p["current_w"] = p["stable_w"]
            log.info("Optimiseur %s : palier %.0f W rejete, retour a %.0f W", algo, cur, p["stable_w"])
        return self.target(algo)

    def reset(self, algo: str):
        self.profiles.pop(algo, None)


def load_profiles() -> dict:
    return util.read_json(util.data_dir() / "gpu_profiles.json", default={}) or {}


def save_profiles(profiles: dict) -> None:
    util.atomic_write_json(util.data_dir() / "gpu_profiles.json", profiles)
