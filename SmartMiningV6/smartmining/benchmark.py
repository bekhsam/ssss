"""Benchmark reel : lance le mineur du profil sur son pool (shares reelles vers VOTRE adresse),
sous garde thermique, et mesure hashrate moyen, puissance et taux de rejet apres prechauffage.
Le resultat (en H/s) est ecrit dans le profil et dans la table `benchmarks`."""
from __future__ import annotations

import pathlib
import time

from . import config as cfgmod, util, wallets
from .db import Store
from .miners import CATALOG, MinerProcess
from .telemetry import Sensors, ThermalGuard


def run(profile_id: str, minutes: float = 10, warmup_s: float = 180, out=print, confirm=input) -> int:
    util.setup_logging("benchmark")
    cfg = cfgmod.load()
    p = next((x for x in cfg["profiles"] if x["id"] == profile_id), None)
    if not p:
        out(f"Profil inconnu : {profile_id}")
        return 1
    w = wallets.usable_wallet(cfg, p["tag"])
    if not w or not p["pools"] or not pathlib.Path(p["exe"]).is_file() or not p.get("api_port"):
        out("Profil incomplet : adresse valide, pool, executable et api_port requis.")
        return 1
    lock = util.InstanceLock("engine")
    if not lock.acquire():
        out("Le moteur tourne : le mettre en pause et l'arreter (STOP.cmd) avant un benchmark.")
        return 1
    try:
        if confirm(f"Le benchmark va MINER reellement {p['tag']} pendant {minutes} min vers {w[:8]}… Taper OUI : ").strip() != "OUI":
            return 1
        sensors = Sensors(cfg["thermal"], cfg.get("gpu_index", 0))
        guard = ThermalGuard(cfg["thermal"])
        args = cfgmod.render_args(p, w, p["pools"][0]["url"], cfg["thermal"])
        api = CATALOG.get(p["miner"], {}).get("api_url", "http://127.0.0.1:{port}/").format(port=p["api_port"])
        m = MinerProcess(p, [str(pathlib.Path(p["exe"]).resolve()), *args], util.data_dir() / "logs", api_url=api,
                         startup_grace_s=warmup_s, stall_timeout_s=900)
        m.start()
        t0 = time.time()
        powers = []
        verdict_txt = ""
        try:
            while time.time() - t0 < warmup_s + minutes * 60:
                h = m.poll()
                if m.last_stats and m.last_stats.mem_temp:
                    sensors.set_miner_mem(m.last_stats.mem_temp, m.last_stats.ts)
                s, ages = sensors.read()
                v = guard.evaluate(s, now=time.time(), mining=True, sensor_age=ages)
                if v.blocked:
                    verdict_txt = "; ".join(v.reasons)
                    out("ARRET thermique/capteur : " + verdict_txt)
                    break
                if h.state in ("crashed", "stalled"):
                    out(f"Mineur {h.state} : {h.reason}")
                    break
                if time.time() - t0 > warmup_s and s and s.power:
                    powers.append(s.power)
                out(f"\r{int(time.time() - t0)} s  {util.human_hs(h.hashrate or 0)}  {h.accepted}/{h.rejected}  "
                    f"GPU {s and s.core}°C VRAM {s and s.mem}°C {s and s.power} W   ")
                time.sleep(5)
        finally:
            m.stop()
        if verdict_txt or time.time() - t0 < warmup_s + 60:
            out("Benchmark interrompu : aucune valeur enregistree.")
            return 1
        hr = m.avg_hashrate(minutes * 60)
        h = m.health
        rr = h.rejected / (h.accepted + h.rejected) if h.accepted + h.rejected else 0.0
        pw = sum(powers) / len(powers) if powers else 0.0
        if not hr:
            out("Hashrate non lu via l'API du mineur : verifier api_port.")
            return 1
        out(f"\nResultat : {util.human_hs(hr)} (lire la meme valeur dans la console du mineur), {pw:.0f} W, rejets {rr:.2%}")
        if confirm("Enregistrer ce hashrate dans le profil ? Taper OUI : ").strip() != "OUI":
            return 1
        Store().execute("insert into benchmarks(ts,profile,hashrate_hs,power_w,reject_rate,seconds,power_limit_w) values(?,?,?,?,?,?,?)",
                        (time.time(), p["id"], hr, pw, rr, minutes * 60, None))
        p["hashrate"], p["hashrate_unit"], p["power_w"] = hr, "H", round(pw, 1)
        cfgmod.save(cfg)
        out("Profil mis a jour.")
        return 0
    finally:
        lock.release()
