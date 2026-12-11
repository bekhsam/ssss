"""Moteur principal : orchestre cotations, garde thermique, Gaming Mode, mineurs, optimiseur,
reseau, pools, Telegram et tableau de bord. Une seule instance (verrou), etat persiste en SQLite.

Le minage reel n'est lance que si `mining_authorized` est vrai dans config.json (positionne par
l'assistant `setup` apres validation des adresses, du mineur et des capteurs). Sinon le moteur
tourne en MODE OBSERVATION : cotations, classement, telemetrie, tableau de bord, sans mineur.
"""
from __future__ import annotations

import logging
import os
import pathlib
import signal
import threading
import time
import traceback

from . import config as cfgmod, pools, util, wallets
from .db import Store
from .gaming import GameDetector
from .miners import CATALOG, MinerProcess, kill_orphan
from .network import NetworkWatchdog
from .optimizer import NvidiaControl, PowerTuner, afterburner_profile, load_profiles, save_profiles
from . import __version__, catalog
from .profit import Estimate, Switcher, http_json, rank
from .quotes import QuoteService, Snapshot, SourceObsolete, estimate_profile, indicative_estimates, legacy_quotes
from .telemetry import Sensors, ThermalGuard

log = logging.getLogger("smartmining.engine")
PERMANENT = 1e18          # "bloque jusqu'a deblocage manuel" (reste serialisable en JSON)


class Periodic(threading.Thread):
    """Tache de fond periodique (reseau, cotations...) : ne bloque jamais la boucle thermique."""

    def __init__(self, name, interval_s, fn, first_delay=0.0):
        super().__init__(daemon=True, name=name)
        self.interval_s, self.fn, self.first_delay = interval_s, fn, first_delay
        self.kick = threading.Event()
        self.stop_ev = threading.Event()

    def run(self):
        if self.first_delay:
            self.kick.wait(self.first_delay)
        while not self.stop_ev.is_set():
            self.kick.clear()
            try:
                self.fn()
            except Exception:
                log.error("Tache %s : %s", self.name, util.redact(traceback.format_exc()))
            self.kick.wait(self.interval_s)


class Engine:
    def __init__(self, cfg: dict, store: Store, *, secrets: dict | None = None, sensors=None, detector=None,
                 net=None, nvctl=None, popen=None, fetch=http_json, start_threads=True):
        self.cfg = cfg
        self.store = store
        self.secrets = secrets or {}
        self.lock = threading.RLock()
        self.fetch = fetch
        self.popen = popen
        self.authorized = bool(cfg.get("mining_authorized"))
        self.sensors = sensors or Sensors(cfg["thermal"], cfg.get("gpu_index", 0))
        self.guard = ThermalGuard(cfg["thermal"])
        self.detector = detector or GameDetector(cfg["gaming"])
        self.net = net or NetworkWatchdog(cfg["network"], store)
        self.nv = nvctl or NvidiaControl(cfg.get("gpu_index", 0))
        sw = cfg["switching"]
        self.switcher = Switcher(sw["margin"], sw["confirm_s"], sw["min_run_s"], sw["max_switches_per_day"],
                                 state=store.get("switcher"))
        self.profiles = {p["id"]: p for p in cfg["profiles"]}
        self.quotes: dict = {}
        self.fiat: dict = {}
        self.quotes_ts = 0.0
        self.qsnap: Snapshot | None = None
        self.indicative: dict[str, float] = {}
        self.qsvc = QuoteService(cfg["quotes"], self.secrets, store, fetch=fetch)
        self.estimates: list[Estimate] = []
        self.scores: dict[str, float] = {}
        self.miner: MinerProcess | None = None
        self.current_pool: str | None = None
        self.session_id: int | None = None
        self.session_energy_wh = 0.0
        self.last_sample = None
        self.last_verdict = None
        self.gaming = self.detector.state
        self.status_reason = "demarrage"
        self.bad_pools: dict[str, float] = {}
        # Pannes : persistantes dans SQLite (un redemarrage du moteur par le watchdog ne remet rien a zero)
        self.blocked_profiles: dict[str, float] = {}
        self.failures: dict[str, list[float]] = {}
        self.block_history: dict[str, list[float]] = {}
        self.consecutive_failures = 0
        self.next_launch_at = 0.0
        self._load_failure_state()
        self.started_at = time.time()
        self.last_tel = 0.0
        self.last_tune = 0.0
        self.need_rerank = True
        self.gpu_restored = True
        self.default_pl = None
        self.tuner: PowerTuner | None = None
        self.stop_event = threading.Event()
        self.restart_requested = False
        self.telegram = None
        self.threads: list[Periodic] = []
        self._last_report_day = store.get("last_report_day")
        self._last_thermal_alert = ""
        self.vram_fail_at = -1e9
        if start_threads:
            self._start_threads()

    # ------------------------------------------------------------------ demarrage / reprise
    def recover(self):
        n = self.store.close_dangling_sessions()
        prev = self.store.get("miner_process") or {}
        if kill_orphan(prev.get("pid"), prev.get("exe")):
            self.store.event("orphan_killed", detail=str(prev))
            log.warning("Mineur orphelin tue : %s", prev)
        self.store.set("miner_process", None)
        if prev.get("profile") in self.profiles and not prev.get("confirmed"):
            # Le moteur est mort pendant le demarrage du mineur (avant la 1re share acceptee) : compte comme
            # une panne, sinon une boucle "mineur qui fige le moteur -> watchdog -> relance" serait infinie.
            self._failure(prev["profile"], time.time(), "moteur interrompu avant confirmation du mineur")
        cached = self.store.get("last_quotes")
        if cached and time.time() - cached.get("ts", 0) < self.cfg["quotes"]["stale_s"]:
            try:
                if "source" not in cached:   # format V6.0.0
                    cached = {"source": "whattomine-legacy", "ts": cached["ts"], "fiat": cached["fiat"],
                              "legacy": cached["payload"]}
                snap = Snapshot.from_dict(cached)
                self.qsvc.status.update(source=snap.source, ok=True, at=snap.ts)
                self._apply_snapshot(snap)
            except Exception as e:
                log.info("Cotations en cache inutilisables : %s", e)
        self.store.event("engine_start", detail=f"recuperation : {n} session(s) fermee(s); autorise={self.authorized}")

    def _start_threads(self):
        q = self.cfg["quotes"]
        self.threads = [
            Periodic("quotes", q["refresh_s"], self.refresh_quotes),
            Periodic("network", self.cfg["network"]["probe_interval_s"], self.probe_network, 2),
            Periodic("pools", self.cfg.get("pool_poll_s", 900), self.poll_pools, 60),
            Periodic("adapter", 600, self.net.refresh_adapter, 5),
            Periodic("maintenance", 86400, self.store.prune, 3600),
        ]
        for t in self.threads:
            t.start()

    # ------------------------------------------------------------------ cotations
    def refresh_quotes(self, force=False):
        now = time.time()
        source = self.qsvc.plan(now)
        if source is None and not force:
            return          # API v1 : la derniere cotation reste valable (quota menage)
        try:
            snap = self.qsvc.fetch_snapshot(self.cfg["profiles"], source)
        except SourceObsolete as e:
            self.store.event("quotes_failed", detail=str(e)[:300])
            self.notify_alert("quotes-obsolete", f"Source de cotation obsolete : {e}. Aucune estimation inventee : "
                                                 "minage arrete a l'expiration des cotations. Configurer un jeton de "
                                                 "l'API WhatToMine v1 (python -m smartmining setup).")
            return
        except Exception as e:
            self.store.event("quotes_failed", detail=util.redact(str(e))[:300])
            log.warning("Cotations indisponibles : %s", util.redact(str(e)))
            return
        if self.qsvc.status.get("fallback"):
            self.notify_alert("quotes-fallback", self.qsvc.status["fallback"])
        self._apply_snapshot(snap)
        self.store.set("last_quotes", snap.to_dict())
        self.store.set("source_catalog", {"ts": snap.ts, "source": snap.source, "coins": snap.catalog})
        for e in self.estimates:
            if not e.excluded:
                self.store.execute("insert into quotes(ts,profile,coin,usd_day,eur_day,btc_day,coins_day,source_ts) values(?,?,?,?,?,?,?,?)",
                                   (snap.ts, e.profile, e.coin, e.usd_day, e.eur_day, e.btc_day, e.coins_day, snap.ts))
        self.store.event("quotes", detail=f"{snap.source} : {len(snap.catalog)} cryptos, {len(snap.errors)} ignorees",
                         value=max(self.scores.values(), default=0))
        self._announce_new_coins()

    def reject_rate(self, profile_id: str) -> float:
        a, r = self.store.query("select coalesce(sum(accepted),0), coalesce(sum(rejected),0) from sessions where profile=? and start>?",
                                (profile_id, time.time() - 7 * 86400))[0]
        return r / (a + r) if a + r >= 50 else 0.0

    def _apply_snapshot(self, snap: Snapshot):
        q = self.cfg["quotes"]
        now = time.time()
        quotes = legacy_quotes(snap)
        ests = []
        for p in self.cfg["profiles"]:
            w = wallets.usable_wallet(self.cfg, p["tag"])
            e = estimate_profile(p, snap, quotes, wallet=w, reject_rate=self.reject_rate(p["id"]),
                                 price_mode=q["price_mode"], min_volume_btc=q["min_volume_btc"],
                                 stale_s=max(self.qsvc.stale_s(now), 3600), now=now)
            if not e.excluded and self.blocked_profiles.get(p["id"], 0) > now:
                e.excluded = ("bloque DEFINITIVEMENT (pannes repetees, /unblock)" if self.blocked_profiles[p["id"]] >= PERMANENT
                              else "bloque temporairement (pannes repetees)")
            if not e.excluded and not pathlib.Path(p["exe"]).is_file():
                e.excluded = "executable du mineur introuvable"
            ests.append(e)
        with self.lock:
            self.qsnap = snap
            self.quotes, self.fiat, self.quotes_ts = quotes, snap.fiat, snap.ts
            self.estimates = rank(ests)
            self.scores = {e.profile: e.usd_day for e in self.estimates if not e.excluded}
            self.indicative = self._indicative(snap, quotes, now)
            self.need_rerank = True

    def _indicative(self, snap: Snapshot, quotes, now) -> dict[str, float]:
        return indicative_estimates(self.cfg, snap, quotes, stale_s=max(self.qsvc.stale_s(now), 3600), now=now)

    def _announce_new_coins(self):
        """Notification unique pour toute nouvelle crypto compatible GPU apparue dans la source."""
        view = self.catalog_view()
        tags = sorted({d["tag"] for d in view["detected"]})
        known = self.store.get("known_compatible")
        self.store.set("known_compatible", tags)
        if known is None:
            return            # premiere synchronisation : pas d'avalanche de notifications
        for d in view["detected"]:
            if d["tag"] not in known and not d["profile"]:
                ind = (f" Estimation INDICATIVE {d['indicative_usd_day']:.3f} $/j (benchmark {d['same_algo_benchmark']})."
                       if d["indicative_usd_day"] else " Aucune estimation sans benchmark de cet algorithme.")
                self.store.event("new_coin", d["tag"], d["algorithm"])
                self.notify(f"🆕 Crypto compatible detectee : {d['name']} ({d['tag']}, {d['algorithm']}) -> "
                            f"{', '.join(d['miners'])}.{ind} Non minee : aucun profil/wallet.")

    def catalog_view(self) -> dict:
        snap = self.qsnap
        cat = snap.catalog if snap else ((self.store.get("source_catalog") or {}).get("coins") or [])
        return catalog.classify(self.cfg, self.estimates, cat, blocked=self.blocked_now(),
                                indicative=getattr(self, "indicative", {}))

    def usable_scores(self, now: float) -> dict[str, float]:
        """Cotations perimees : on garde la crypto courante pendant le delai de grace, rien d'autre."""
        q = self.cfg["quotes"]
        with self.lock:
            age = now - self.quotes_ts
            if age <= self.qsvc.stale_s(now):
                return {k: v for k, v in self.scores.items() if self.blocked_profiles.get(k, 0) <= now}
            cur = self.switcher.current
            if cur and cur in self.scores and age <= q["keep_current_grace_s"] and self.blocked_profiles.get(cur, 0) <= now:
                return {cur: self.scores[cur]}
            return {}

    # ------------------------------------------------------------------ reseau / pools
    def all_pool_urls(self):
        return [pl["url"] for p in self.cfg["profiles"] if p.get("enabled") for pl in p["pools"]]

    def probe_network(self):
        was = self.net.online
        self.net.probe_all(self.all_pool_urls())
        if was and not self.net.online:
            self.notify_alert("network", "Coupure reseau : aucun pool joignable. Reconnexion automatique en attente.")
        elif not was and self.net.online:
            self.notify("✅ Reseau retabli.")

    def poll_pools(self):
        ua = self.cfg["quotes"]["user_agent"]
        for p in self.cfg["profiles"]:
            payout = p.get("payout")
            w = wallets.usable_wallet(self.cfg, p["tag"])
            if not payout or not w:
                continue
            try:
                acct = pools.fetch_account(payout, w, ua, self.fetch)
            except Exception as e:
                log.info("Pool %s : %s", p["id"], e)
                continue
            first = pools.first_sync(self.store, p["tag"])
            new = pools.record(self.store, p["tag"], payout.get("name", payout["type"]), acct, payout.get("threshold"))
            if not first:
                for pay in new:
                    self.store.event("payout", coin=p["tag"], detail=pay["txid"], value=pay["amount"])
                    self.notify(f"💰 Versement confirme par le pool : {pay['amount']:.6f} {p['tag']}\nTx : {pay['txid']}")

    # ------------------------------------------------------------------ notifications
    def notify(self, text: str):
        if self.telegram:
            threading.Thread(target=self.telegram.send, args=(text,), daemon=True).start()

    def notify_alert(self, key: str, text: str):
        self.store.event("alert", detail=f"{key}: {text}")
        if self.telegram:
            threading.Thread(target=self.telegram.alert, args=(key, text), daemon=True).start()

    # ------------------------------------------------------------------ commandes
    def pause(self, source="manuel"):
        self.store.set("paused", True)
        self.store.event("pause", detail=source)

    def resume(self, source="manuel"):
        self.store.set("paused", False)
        self.store.event("resume", detail=source)
        self.need_rerank = True

    def unblock(self, source="manuel") -> list[str]:
        """Deblocage MANUEL des profils bloques pour pannes (seul moyen de lever un blocage definitif)."""
        with self.lock:
            ids = sorted(self.blocked_now())
            self.blocked_profiles.clear()
            self.failures.clear()
            self.block_history.clear()
            self.consecutive_failures = 0
            self.next_launch_at = 0.0
            self._save_failure_state()
        self.store.set("unblock_request", None)
        self.store.event("unblock", detail=f"{source}: {', '.join(ids) or 'aucun'}")
        if self.qsnap:
            self._apply_snapshot(self.qsnap)
        return ids

    def blocked_now(self, now: float | None = None) -> dict[str, float]:
        now = time.time() if now is None else now
        with self.lock:      # lu par les threads cotations / tableau de bord pendant que la boucle l'ecrit
            return {k: v for k, v in dict(self.blocked_profiles).items() if v > now}

    def restart_miner(self, source="manuel"):
        self.restart_requested = True
        self.store.event("restart_request", detail=source)

    def paused(self) -> bool:
        return bool(self.store.get("paused", False)) or (util.data_dir() / "PAUSE").exists()

    # ------------------------------------------------------------------ mineur
    def _launch(self, pid_: str, now: float, reason: str):
        p = self.profiles[pid_]
        w = wallets.usable_wallet(self.cfg, p["tag"])
        urls = [pl["url"] for pl in p["pools"] if self.bad_pools.get(pl["url"], 0) <= now] or [pl["url"] for pl in p["pools"]]
        pool = self.net.best_pool(urls)
        args = cfgmod.render_args(p, w, pool, self.cfg["thermal"])
        exe = str(pathlib.Path(p["exe"]).resolve())
        from .installer import check_exe
        if check_exe(exe) is False:
            with self.lock:
                self.blocked_profiles[pid_] = PERMANENT     # binaire modifie : jamais relance sans intervention
            self._save_failure_state()
            self.notify_alert("integrity", f"{exe} a ete modifie depuis son installation : lancement refuse "
                                           "(reinstaller le mineur puis /unblock).")
            self.store.event("integrity_fail", p["tag"], exe)
            return
        api_url = None
        if p.get("api_port"):
            tpl = CATALOG.get(p["miner"], {}).get("api_url", "http://127.0.0.1:{port}/")
            api_url = tpl.format(port=p["api_port"])
        stall = p.get("stall_timeout_s") or self.cfg["watchdog"]["stall_timeout_s"]
        kw = {"popen": self.popen} if self.popen else {}
        m = MinerProcess(p, [exe, *args], util.data_dir() / "logs", api_url=api_url, stall_timeout_s=stall, **kw)
        self._apply_gpu_profile(p)
        try:
            m.start()
        except OSError as e:
            self.store.event("launch_failed", p["tag"], str(e))
            self._failure(pid_, now, f"lancement impossible : {e}")
            return
        self.miner, self.current_pool = m, pool
        self.detector.miner_pids = {m.pid}
        self.store.set("miner_process", {"pid": m.pid, "exe": exe, "profile": pid_, "ts": now, "confirmed": False})
        est = self.scores.get(pid_)
        self.session_id = self.store.open_session(pid_, p["tag"], est)
        self.session_energy_wh = 0.0
        self.store.event("start", p["tag"], f"{reason}; pool {pool}", est)
        self.status_reason = f"minage {p['tag']} ({reason})"
        log.info("Demarrage %s sur %s (%s)", pid_, pool, reason)

    def _stop_miner(self, reason: str, kind="stop"):
        m = self.miner
        if not m:
            return
        h = m.health
        m.stop()
        if self.session_id:
            self.store.close_session(self.session_id, reason, h.accepted, h.rejected, self.session_energy_wh)
        self.store.event(kind, m.profile["tag"], reason)
        self.store.set("miner_process", None)
        self.miner, self.session_id, self.current_pool = None, None, None
        self.detector.miner_pids = set()
        log.info("Arret du mineur : %s", reason)

    def _load_failure_state(self):
        st = self.store.get("failure_state") or {}
        try:
            self.failures = {k: [float(x) for x in v] for k, v in (st.get("failures") or {}).items()}
            self.blocked_profiles = {k: float(v) for k, v in (st.get("blocked") or {}).items()}
            self.block_history = {k: [float(x) for x in v] for k, v in (st.get("blocks") or {}).items()}
            self.consecutive_failures = int(st.get("consecutive", 0))
            self.next_launch_at = float(st.get("next_launch_at", 0.0))
        except (TypeError, ValueError, AttributeError):
            log.warning("Etat des pannes illisible : reinitialise")

    def _save_failure_state(self):
        with self.lock:
            state = {"failures": dict(self.failures), "blocked": dict(self.blocked_profiles),
                     "blocks": dict(self.block_history), "consecutive": self.consecutive_failures,
                     "next_launch_at": self.next_launch_at}
        self.store.set("failure_state", state)

    def _failure(self, pid_: str, now: float, reason: str):
        """Panne d'un mineur. Nombre de relances BORNE, y compris a travers les redemarrages du moteur :
        temporisation croissante -> blocage `block_s` apres `max_restarts_per_hour` pannes en 1 h ->
        blocage DEFINITIF apres `max_blocks_per_day` blocages en 24 h (deblocage manuel uniquement)."""
        with self.lock:
            self._failure_locked(pid_, now, reason)
        self._save_failure_state()

    def _failure_locked(self, pid_: str, now: float, reason: str):
        wd = self.cfg["watchdog"]
        hist = [t for t in self.failures.get(pid_, []) if now - t < 3600] + [now]
        self.failures[pid_] = hist
        self.consecutive_failures += 1
        backoff = wd["restart_backoff_s"]
        self.next_launch_at = now + backoff[min(self.consecutive_failures - 1, len(backoff) - 1)]
        if len(hist) >= wd["max_restarts_per_hour"]:
            self.failures[pid_] = []
            blocks = [t for t in self.block_history.get(pid_, []) if now - t < 86400] + [now]
            self.block_history[pid_] = blocks
            if len(blocks) >= wd["max_blocks_per_day"]:
                self.blocked_profiles[pid_] = PERMANENT
                self.store.event("blocked_permanent", self.profiles.get(pid_, {}).get("tag"), reason, len(blocks))
                self.notify_alert(f"block-{pid_}", f"⛔ {pid_} bloque DEFINITIVEMENT : {len(blocks)} blocages en 24 h "
                                                   f"({reason}). Aucune relance automatique. Verifier le mineur puis /unblock.")
            else:
                self.blocked_profiles[pid_] = now + wd["block_s"]
                self.store.event("blocked", self.profiles.get(pid_, {}).get("tag"), reason, wd["block_s"])
                self.notify_alert(f"block-{pid_}", f"{pid_} bloque {util.fmt_duration(wd['block_s'])} apres pannes repetees "
                                                   f"({reason}). Bascule vers une alternative.")
            self.switcher.stopped()
            self.need_rerank = True
        else:
            self.notify_alert(f"fail-{pid_}", f"Mineur {pid_} : {reason}. Redemarrage automatique.")

    def _apply_gpu_profile(self, p):
        oc = self.cfg["optimizer"]
        if oc.get("afterburner_exe") and p.get("afterburner_profile"):
            afterburner_profile(oc["afterburner_exe"], p["afterburner_profile"])
        if oc.get("enabled") and self.tuner:
            w = self.tuner.target(p["algorithm"])
            if not self.nv.set_power_limit(w):
                log.warning("Power limit refuse (%s) : optimiseur desactive", self.nv.last_error)
                self.tuner = None
            else:
                self.store.event("power_limit", p["tag"], p["algorithm"], w)
        if oc.get("enabled") and oc.get("lock_core_clock_mhz"):
            self.nv.lock_core_clock(int(oc["lock_core_clock_mhz"]))
        self.gpu_restored = False

    def _restore_gpu(self):
        """Parametres GPU d'origine (gaming / arret) : limite par defaut, horloges liberees, profil AB."""
        if self.gpu_restored:
            return
        oc = self.cfg["optimizer"]
        if self.default_pl:
            self.nv.set_power_limit(self.default_pl)
        if oc.get("lock_core_clock_mhz"):
            self.nv.reset_clocks()
        if oc.get("afterburner_exe") and oc.get("afterburner_gaming_profile"):
            afterburner_profile(oc["afterburner_exe"], oc["afterburner_gaming_profile"])
        self.gpu_restored = True

    def _tune(self, now: float):
        oc = self.cfg["optimizer"]
        m = self.miner
        if not (oc.get("enabled") and self.tuner and m and m.health.state == "running"):
            return
        if now - max(self.last_tune, m.started + m.startup_grace_s) < oc["window_s"]:
            return
        self.last_tune = now
        algo = m.profile["algorithm"]
        h = m.health
        rr = h.rejected / (h.accepted + h.rejected) if h.accepted + h.rejected else 0.0
        power = self.last_sample.power if self.last_sample else None
        new_w = self.tuner.report(algo, m.avg_hashrate(oc["window_s"], now), rr, power, errors=h.hw_errors > 0)
        save_profiles(self.tuner.profiles)
        if not self.nv.set_power_limit(new_w):
            self.tuner = None
        else:
            self.store.event("power_limit", m.profile["tag"], algo, new_w)

    # ------------------------------------------------------------------ boucle
    def tick(self, now: float | None = None):
        now = time.time() if now is None else now
        util.data_dir().joinpath("heartbeat").write_text(str(now))
        m = self.miner
        # 0. Etat du mineur AVANT la thermique : l'API du mineur (VRAM GDDR6X) est lue dans ce meme tour,
        #    sinon la temperature VRAM rapportee par le mineur arrive avec un tour de retard.
        h = m.poll(now) if m else None
        mining = m is not None and m.alive()

        # 1. Thermique (prioritaire)
        if m and m.last_stats and m.last_stats.mem_temp:
            self.sensors.set_miner_mem(m.last_stats.mem_temp, m.last_stats.ts)
        sample, ages = self.sensors.read()
        if sample is not None:
            self.last_sample = sample
            if self.default_pl is None and sample.power_default:
                self.default_pl = sample.power_default
                if self.cfg["optimizer"].get("enabled"):
                    self.tuner = PowerTuner(self.cfg["optimizer"], sample.power_default, sample.power_min or 100,
                                            sample.power_max or sample.power_default, load_profiles())
            if mining and sample.power:
                self.session_energy_wh += sample.power * self.cfg["thermal"]["poll_s"] / 3600
        verdict = self.guard.evaluate(sample, now=now, mining=mining, sensor_age=ages,
                                      mining_started=m.started if mining else None)
        self.last_verdict = verdict
        if mining and verdict.blocked and any("VRAM" in r for r in verdict.reasons):
            self.vram_fail_at = now   # la VRAM n'est pas devenue lisible via le mineur : pas de relance immediate
        thermal_ok = not verdict.blocked if mining else (self.guard.can_start(verdict) and
                                                         (not verdict.blocked or now - self.vram_fail_at > 900))
        if verdict.blocked and verdict.reasons and verdict.reasons[0] != self._last_thermal_alert:
            self._last_thermal_alert = verdict.reasons[0]
            if mining or self.authorized:
                self.notify_alert("thermal", "Protection thermique : " + "; ".join(verdict.reasons))
        elif not verdict.blocked:
            self._last_thermal_alert = ""

        # 2. Gaming Mode
        was_gaming = self.gaming.active
        self.gaming = self.detector.update(now)
        if was_gaming and not self.gaming.active:
            self.store.event("gaming_end")
            self.threads and self.threads[0].kick.set()   # nouvelle analyse de rentabilite avant reprise
            self.need_rerank = True
            self.next_launch_at = max(self.next_launch_at, now + 15)

        # 3. Sante du mineur (etat lu a l'etape 0)
        if m and self.miner is m:
            if h.state == "crashed":
                pid_ = m.profile["id"]
                self._stop_miner(h.reason, "crash")
                self._failure(pid_, now, "plantage " + h.reason)
            elif h.state == "stalled":
                pid_ = m.profile["id"]
                if self.current_pool:
                    self.bad_pools[self.current_pool] = now + 1800   # bascule vers le pool secondaire
                self._stop_miner(h.reason, "stall")
                self._failure(pid_, now, "bloque : " + h.reason)
            elif h.state == "running" and h.accepted > 0 and self.consecutive_failures:
                self.consecutive_failures = 0
                self._save_failure_state()
            if self.miner is m and h.accepted > 0 and not getattr(m, "confirmed", False):
                m.confirmed = True       # demarrage confirme (1re share acceptee)
                self.store.set("miner_process", {"pid": m.pid, "exe": m.cmd[0], "profile": m.profile["id"],
                                                 "ts": m.started, "confirmed": True})

        # 4. Decision
        if self.store.get("unblock_request"):
            self.unblock("cli")
        scores = self.usable_scores(now)
        target, why = self.switcher.decide(scores, now)
        blockers = []
        if not self.authorized:
            blockers.append("MODE OBSERVATION (minage non autorise)")
        if self.paused():
            blockers.append("pause manuelle")
        if self.gaming.active:
            blockers.append("Gaming Mode : " + ", ".join(self.gaming.reasons))
        if not thermal_ok:
            blockers.append("thermique : " + "; ".join(verdict.reasons))
        if target is None:
            blockers.append(why)
        if blockers:
            if self.miner:
                kind = "gaming_stop" if self.gaming.active else "thermal_stop" if not thermal_ok else "stop"
                self._stop_miner(blockers[0], kind)
                if self.gaming.active:
                    self.notify(f"🎮 Gaming Mode : minage suspendu ({', '.join(self.gaming.reasons)})")
            if self.gaming.active or not thermal_ok or self.paused():
                self._restore_gpu()
                self.switcher.stopped()
            self.status_reason = blockers[0]
        else:
            if self.miner and (self.restart_requested or self.miner.profile["id"] != target):
                old = self.miner.profile["tag"]
                self._stop_miner("redemarrage demande" if self.restart_requested else f"bascule -> {target}",
                                 "restart" if self.restart_requested else "switch")
                if not self.restart_requested:
                    self.notify(f"🔁 Bascule {old} -> {self.profiles[target]['tag']} ({why})")
                self.restart_requested = False
            if self.miner is None and now >= self.next_launch_at:
                self._launch(target, now, why)
            self.store.set("switcher", self.switcher.state())

        # 5. Optimiseur, telemetrie, rapport quotidien
        self._tune(now)
        if now - self.last_tel >= 60:
            self.last_tel = now
            self._record_telemetry(now)
        self._daily_report(now)

    def _record_telemetry(self, now):
        s = self.last_sample
        m = self.miner
        h = m.health if m else None
        self.store.execute(
            "insert into telemetry(ts,profile,core,mem,hotspot,power,fan,util,hashrate,accepted,rejected,mining) values(?,?,?,?,?,?,?,?,?,?,?,?)",
            (now, m.profile["id"] if m else None, s and s.core, s and s.mem, s and s.hotspot, s and s.power, s and s.fan,
             s and s.util, h and h.hashrate, h and h.accepted, h and h.rejected, int(bool(m))))

    def _daily_report(self, now):
        lt = time.localtime(now)
        day = time.strftime("%Y-%m-%d", lt)
        if lt.tm_hour >= self.cfg["telegram"]["daily_report_hour"] and self._last_report_day != day:
            self._last_report_day = day
            self.store.set("last_report_day", day)
            self.notify(self.report_text())

    def run(self):
        self.recover()
        poll = self.cfg["thermal"]["poll_s"]
        while not self.stop_event.is_set():
            t0 = time.time()
            try:
                self.tick(t0)
            except Exception:
                log.error("Erreur de boucle : %s", util.redact(traceback.format_exc()))
                self.store.event("loop_error", detail=util.redact(traceback.format_exc())[-1500:])
                try:   # en cas d'erreur inattendue : securite d'abord
                    self._stop_miner("erreur interne", "crash")
                except Exception:
                    pass
                self.next_launch_at = time.time() + 60
            self.stop_event.wait(max(0.2, poll - (time.time() - t0)))
        self.shutdown()

    def shutdown(self, reason="arret du moteur"):
        for t in self.threads:
            t.stop_ev.set()
            t.kick.set()
        try:
            self._stop_miner(reason)
        finally:
            self._restore_gpu()
            if self.telegram:
                self.telegram.stop()
            self.store.event("engine_stop", detail=reason)

    # ------------------------------------------------------------------ vues (Telegram / dashboard)
    def snapshot(self) -> dict:
        s = self.last_sample
        m = self.miner
        h = m.health if m else None
        with self.lock:
            ests = [e.as_dict() for e in self.estimates]
            quotes_age = time.time() - self.quotes_ts if self.quotes_ts else None
        cur = self.profiles.get(m.profile["id"]) if m else None
        return {
            "version": __version__, "authorized": self.authorized, "paused": self.paused(), "reason": self.status_reason,
            "uptime_s": time.time() - self.started_at,
            "mining": {"profile": m.profile["id"] if m else None, "coin": cur and cur["coin"], "tag": cur and cur["tag"],
                       "algorithm": cur and cur["algorithm"], "pool": self.current_pool, "state": h and h.state,
                       "hashrate_hs": h and h.hashrate, "accepted": h and h.accepted, "rejected": h and h.rejected,
                       "since": m.started if m else None, "est_usd_day": cur and self.scores.get(cur["id"])},
            "gpu": None if s is None else {"name": s.name, "core": s.core, "mem": s.mem, "hotspot": s.hotspot, "power": s.power,
                                           "power_limit": s.power_limit, "fan": s.fan, "util": s.util, "sources": s.sources,
                                           "driver": s.driver},
            "thermal": {"blocked": bool(self.last_verdict and self.last_verdict.blocked),
                        "reasons": self.last_verdict.reasons if self.last_verdict else [],
                        "limits": {k: self.cfg["thermal"][k] for k in ("core_stop", "core_resume", "mem_stop", "mem_resume", "hotspot_stop", "hotspot_resume")},
                        "hwinfo_error": getattr(self.sensors, "hwinfo_error", "")},
            "gaming": {"active": self.gaming.active, "reasons": self.gaming.reasons, "resume_at": self.gaming.resume_at},
            "quotes_age_s": quotes_age, "fiat": self.fiat, "ranking": ests,
            "quotes_source": dict(self.qsvc.status, quota=self.qsvc.quota() if self.qsvc.has_token() else None),
            "catalog": self.catalog_view(),
            "blocked": {k: ("definitif" if v >= PERMANENT else v) for k, v in self.blocked_now().items()},
            "network": self.net.summary(),
            "balances": self.balances(), "payouts": self.store.query("select coin,amount,txid,ts from payouts order by ts desc limit 20"),
            "history": self.store.recent_events(30, ("start", "stop", "switch", "gaming_stop", "thermal_stop", "crash", "stall", "payout", "pause", "resume")),
            "stats": {"24h": self.store.stats(86400), "7d": self.store.stats(7 * 86400), "30d": self.store.stats(30 * 86400)},
        }

    def balances(self):
        rows = self.store.query("select coin,pool,balance,immature,paid_total,threshold,max(ts) from balances group by coin,pool")
        return [dict(zip(("coin", "pool", "balance", "immature", "paid_total", "threshold", "ts"), r)) for r in rows]

    def status_text(self) -> str:
        s = self.snapshot()
        mi, g = s["mining"], s["gpu"] or {}
        lines = [f"Smart Mining V6 - {'MINAGE' if mi['profile'] else 'ARRET'}",
                 f"Etat : {s['reason']}", f"Fonctionnement : {util.fmt_duration(s['uptime_s'])}"]
        if mi["profile"]:
            lines += [f"Crypto : {mi['coin']} ({mi['tag']}) - {mi['algorithm']}",
                      f"Hashrate : {util.human_hs(mi['hashrate_hs'] or 0)}  shares {mi['accepted']}/{mi['rejected']} rejetees",
                      f"Estimation : {mi['est_usd_day'] or 0:.3f} USD/j (ESTIMATION, non encaisse)"]
        lines.append(f"GPU {g.get('core')}°C  VRAM {g.get('mem')}°C  Hotspot {g.get('hotspot')}°C  {g.get('power')} W")
        if s["gaming"]["active"]:
            lines.append("Gaming Mode : " + ", ".join(s["gaming"]["reasons"]))
        for k, v in s["blocked"].items():
            lines.append(f"⛔ {k} bloque " + ("DEFINITIVEMENT (/unblock)" if v == "definitif"
                                            else "jusqu'a " + time.strftime("%H:%M", time.localtime(v))))
        cat = s["catalog"]
        lines.append(f"Profils operationnels : {len(cat['operational'])} | incomplets : {len(cat['incomplete'])} | "
                     f"cryptos compatibles detectees : {len(cat['detected'])} (/profit)")
        return "\n".join(lines)

    def profit_text(self) -> str:
        lines = ["Classement (ESTIMATIONS brutes, hors electricite) :"]
        for e in self.estimates[:12]:
            if e.excluded:
                lines.append(f"✗ {e.tag} {e.algorithm} : {e.excluded}")
            else:
                lines.append(f"• {e.tag} {e.algorithm} : {e.usd_day:.3f} $/j | {e.eur_day:.3f} €/j | {e.coins_day:.4f} {e.tag}/j")
        age = time.time() - self.quotes_ts if self.quotes_ts else None
        st = self.qsvc.status
        lines.append(f"Cotations : {'aucune' if age is None else f'il y a {int(age)} s'} - source {st.get('source') or '?'}"
                     + (f" ({st['fallback']})" if st.get("fallback") else ""))
        lines.append("")
        lines.append(catalog.text(self.catalog_view(), limit=8))
        return "\n".join(lines)

    def wallet_text(self) -> str:
        lines = ["Adresses publiques :"]
        for tag, w in (self.cfg.get("wallets") or {}).items():
            r = wallets.validate(tag, w.get("address", ""), w.get("format"))
            a = w.get("address", "")
            lines.append(f"{tag} : {a[:8]}…{a[-6:]} - {'OK' if r.ok else 'INVALIDE'} ({r.message})")
        for b in self.balances():
            lines.append(f"Solde pool {b['coin']} : {b['balance']} (immature {b['immature']}, verse {b['paid_total']}, seuil {b['threshold']})")
        for coin, amount, tx, ts in self.store.query("select coin,amount,txid,ts from payouts order by ts desc limit 5"):
            lines.append(f"Versement {coin} {amount:.6f} le {time.strftime('%d/%m %H:%M', time.localtime(ts or 0))} tx {tx[:16]}…")
        return "\n".join(lines)

    def gpu_text(self) -> str:
        g = self.snapshot()["gpu"]
        if not g:
            return "Telemetrie GPU indisponible"
        return (f"{g['name']} (pilote {g['driver']})\nGPU {g['core']}°C | VRAM {g['mem']}°C | Hotspot {g['hotspot']}°C\n"
                f"Puissance {g['power']} W / limite {g['power_limit']} W | Ventilateur {g['fan']} % | Charge {g['util']} %\n"
                f"Sources : {g['sources']}")

    def network_text(self) -> str:
        n = self.net.summary()
        lines = [f"Reseau : {'en ligne' if n['online'] else 'HORS LIGNE'} | DNS {'OK' if n['dns_ok'] else 'ECHEC'}"]
        for url, s in n["targets"].items():
            rtt = "—" if s["rtt_ms"] is None else f"{s['rtt_ms']:.0f} ms"
            lines.append(f"{url} : {rtt}, jitter {s['jitter_ms']:.1f} ms, pertes {100 * (s['loss'] or 0):.0f} %")
        for ts, kind, detail in n["incidents"][-5:]:
            lines.append(f"{time.strftime('%d/%m %H:%M', time.localtime(ts))} {kind} : {detail}")
        return "\n".join(lines)

    def report_text(self) -> str:
        lines = ["Rapport Smart Mining (estimations ≠ versements reels)"]
        for label, sec in (("24 h", 86400), ("7 j", 7 * 86400), ("30 j", 30 * 86400)):
            st = self.store.stats(sec)
            paid = ", ".join(f"{v['amount']:.6f} {c}" for c, v in st["paid"].items()) or "aucun"
            lines.append(f"{label} : mine {100 * st['uptime_ratio']:.0f} % du temps, estimation {st['estimated_usd']:.2f} $, "
                         f"{st['energy_kwh']:.2f} kWh, {st['switches']} bascules, {st['interruptions']} interruptions, verse : {paid}")
        return "\n".join(lines)

    def command(self, cmd: str) -> str:
        if cmd == "/status":
            return self.status_text()
        if cmd == "/profit":
            return self.profit_text()
        if cmd == "/wallet":
            return self.wallet_text()
        if cmd == "/gpu":
            return self.gpu_text()
        if cmd == "/network":
            return self.network_text()
        if cmd == "/report":
            return self.report_text()
        if cmd == "/pause":
            self.pause("telegram")
            return "Minage en pause (persistant apres redemarrage). /resume pour reprendre."
        if cmd == "/resume":
            self.resume("telegram")
            return "Reprise demandee : nouvelle analyse de rentabilite puis redemarrage."
        if cmd == "/restart":
            self.restart_miner("telegram")
            return "Redemarrage du mineur demande."
        if cmd == "/unblock":
            ids = self.unblock("telegram")
            return ("Profils debloques : " + ", ".join(ids) + ". Compteurs de pannes remis a zero.") if ids else \
                "Aucun profil bloque."
        return "?"


def main():
    util.setup_logging("engine")
    lock = util.InstanceLock("engine")
    if not lock.acquire():
        log.error("Une autre instance du moteur est deja active : arret.")
        raise SystemExit(2)
    try:
        cfg = cfgmod.load()
    except (cfgmod.ConfigError, ValueError) as e:
        log.error("Configuration invalide : %s", e)
        raise SystemExit(3)
    secrets = cfgmod.load_secrets()
    store = Store()
    eng = Engine(cfg, store, secrets=secrets)
    tg = cfg["telegram"]
    if tg.get("enabled") and secrets.get("telegram_token") and tg.get("allowed_chat_ids"):
        from .telegram import TelegramBot
        eng.telegram = TelegramBot(secrets["telegram_token"], tg["allowed_chat_ids"], eng.command,
                                   cooldown_s=tg["alert_cooldown_s"], store=store)
        eng.telegram.start()
    if cfg["dashboard"].get("enabled"):
        from .dashboard import serve
        serve(eng, cfg["dashboard"]["port"])

    def _sig(*_):
        eng.stop_event.set()
    for s in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGBREAK", None)):
        if s is not None:
            signal.signal(s, _sig)
    if util.IS_WINDOWS:
        _install_console_handler(eng)
    eng.notify("▶️ Smart Mining V6 demarre" + ("" if eng.authorized else " (MODE OBSERVATION)"))
    try:
        eng.run()
    finally:
        store.close()
        lock.release()


def _install_console_handler(eng):
    """Fermeture de session / arret Windows : arret propre du mineur et restauration GPU."""
    import ctypes
    HANDLER = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)

    def handler(evt):
        eng.stop_event.set()
        time.sleep(4)
        return True
    eng._console_handler = HANDLER(handler)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(eng._console_handler, True)


if __name__ == "__main__":
    main()
