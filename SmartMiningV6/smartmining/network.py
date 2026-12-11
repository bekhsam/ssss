"""Network Watchdog : latence/jitter/pertes vers les pools (connexion TCP, sans droits admin),
DNS, etat Ethernet, test de bufferbloat et recommandations Freebox. Ne modifie aucun reglage."""
from __future__ import annotations

import socket
import statistics
import subprocess
import threading
import time
import urllib.request
from collections import deque
from dataclasses import dataclass, field

from .util import IS_WINDOWS


def host_port(url: str) -> tuple[str, int]:
    hp = url.split("://", 1)[-1].split("/", 1)[0]
    host, _, port = hp.rpartition(":")
    return host, int(port)


def tcp_rtt(host: str, port: int, timeout: float = 3.0, resolver=socket.getaddrinfo) -> tuple[float | None, float | None, str]:
    """(rtt_ms, dns_ms, erreur). DNS et connexion sont mesures separement pour isoler les pannes DNS."""
    t0 = time.perf_counter()
    try:
        infos = resolver(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        return None, None, f"dns: {e}"
    dns_ms = (time.perf_counter() - t0) * 1000
    family, stype, proto, _, addr = infos[0]
    s = socket.socket(family, stype, proto)
    s.settimeout(timeout)
    t1 = time.perf_counter()
    try:
        s.connect(addr)
        return (time.perf_counter() - t1) * 1000, dns_ms, ""
    except OSError as e:
        return None, dns_ms, f"tcp: {e}"
    finally:
        s.close()


@dataclass
class TargetStats:
    samples: deque = field(default_factory=lambda: deque(maxlen=30))  # (ts, rtt|None, dns|None)

    def summary(self) -> dict:
        rtts = [r for _, r, _ in self.samples if r is not None]
        n = len(self.samples)
        loss = 1 - len(rtts) / n if n else None
        jitter = statistics.mean(abs(a - b) for a, b in zip(rtts, rtts[1:])) if len(rtts) > 1 else 0.0
        return {"rtt_ms": statistics.median(rtts) if rtts else None, "jitter_ms": jitter, "loss": loss, "n": n}

    def score(self) -> float:
        s = self.summary()
        if s["rtt_ms"] is None:
            return float("inf")
        return s["rtt_ms"] + 2 * s["jitter_ms"] + 1000 * (s["loss"] or 0)


class NetworkWatchdog:
    def __init__(self, cfg: dict, store=None, probe=tcp_rtt):
        self.cfg = cfg
        self.store = store
        self._probe = probe
        self.targets: dict[str, TargetStats] = {}
        self.lock = threading.Lock()
        self.online = True
        self.dns_ok = True
        self.down_since: float | None = None
        self.incidents: deque = deque(maxlen=100)
        self.adapter: dict = {}

    def probe_all(self, urls: list[str]) -> None:
        now = time.time()
        any_ok = False
        dns_fail = 0
        for url in dict.fromkeys(urls):
            try:
                host, port = host_port(url)
            except ValueError:
                continue
            rtt, dns, err = self._probe(host, port, self.cfg.get("probe_timeout_s", 3.0))
            with self.lock:
                self.targets.setdefault(url, TargetStats()).samples.append((now, rtt, dns))
            if rtt is not None:
                any_ok = True
            if err.startswith("dns"):
                dns_fail += 1
            if self.store:
                s = self.targets[url].summary()
                self.store.execute("insert into network(ts,target,rtt_ms,jitter_ms,loss,dns_ms,ok) values(?,?,?,?,?,?,?)",
                                   (now, url, rtt, s["jitter_ms"], s["loss"], dns, int(rtt is not None)))
        for h in self.cfg.get("dns_test_hosts", []):
            try:
                socket.getaddrinfo(h, 443)
            except socket.gaierror:
                dns_fail += 1
        was_online = self.online
        self.online = any_ok or not urls
        self.dns_ok = dns_fail == 0
        if was_online and not self.online:
            self.down_since = now
            self._incident(now, "coupure", "aucun pool joignable" + ("" if self.dns_ok else " (DNS en echec)"))
        elif not was_online and self.online:
            self._incident(now, "retablissement", f"reseau revenu apres {int(now - (now if self.down_since is None else self.down_since))} s")
            self.down_since = None
        elif not self.dns_ok:
            self._incident(now, "dns", "resolution DNS en echec")

    def _incident(self, ts, kind, detail):
        self.incidents.append((ts, kind, detail))
        if self.store:
            self.store.event("network_" + kind, detail=detail)

    def best_pool(self, urls: list[str]) -> str:
        """Pool le plus stable parmi ceux configures (ordre de config en cas d'absence de mesure)."""
        with self.lock:
            scored = [(self.targets[u].score() if u in self.targets else 1e6 + i, i, u) for i, u in enumerate(urls)]
        return min(scored)[2] if scored else urls[0]

    def summary(self) -> dict:
        with self.lock:
            per = {u: t.summary() for u, t in self.targets.items()}
        return {"online": self.online, "dns_ok": self.dns_ok, "targets": per, "adapter": self.adapter,
                "incidents": list(self.incidents)[-10:]}

    def refresh_adapter(self) -> dict:
        self.adapter = adapter_info()
        return self.adapter


def adapter_info() -> dict:
    """Interface active (Windows : Get-NetAdapter). Detecte un passage en Wi-Fi ou un lien a 100 Mb/s."""
    if not IS_WINDOWS:
        return {}
    ps = ("Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | "
          "Select-Object Name,InterfaceDescription,LinkSpeed,MediaType,PhysicalMediaType | ConvertTo-Json -Compress")
    try:
        import json
        out = subprocess.check_output(["powershell", "-NoProfile", "-Command", ps], text=True, timeout=20,
                                      creationflags=0x08000000)
        data = json.loads(out) if out.strip() else []
        if isinstance(data, dict):
            data = [data]
        wired = [a for a in data if "802.3" in str(a.get("PhysicalMediaType", "")) or "Ethernet" in str(a.get("Name", ""))]
        return {"adapters": data, "ethernet": bool(wired), "wifi_only": bool(data) and not wired}
    except Exception as e:
        return {"error": str(e)[:200]}


def bufferbloat_test(target: str, url: str, seconds: float = 10.0, probe=tcp_rtt) -> dict:
    """Latence au repos puis pendant un telechargement : la hausse mesure le bufferbloat."""
    host, port = host_port("x://" + target)

    def sample(n):
        vals = []
        for _ in range(n):
            r, _, _ = probe(host, port, 3.0)
            if r is not None:
                vals.append(r)
            time.sleep(0.2)
        return vals

    idle = sample(10)
    stop = threading.Event()
    got = [0]

    def load():
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "SmartMiningV6-bufferbloat"})
            with urllib.request.urlopen(req, timeout=seconds + 5) as r:
                while not stop.is_set():
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    got[0] += len(chunk)
        except Exception:
            pass

    t = threading.Thread(target=load, daemon=True)
    t0 = time.time()
    t.start()
    loaded = sample(int(seconds / 0.25))
    stop.set()
    dur = time.time() - t0
    if not idle or not loaded:
        return {"ok": False, "error": "mesure impossible (cible injoignable)"}
    inc = statistics.median(loaded) - statistics.median(idle)
    grade = "A" if inc < 30 else "B" if inc < 60 else "C" if inc < 200 else "D"
    return {"ok": True, "idle_ms": statistics.median(idle), "loaded_ms": statistics.median(loaded), "increase_ms": inc,
            "download_mbps": got[0] * 8 / 1e6 / dur, "grade": grade}


FREEBOX_TIPS = [
    "Rester en Ethernet (cable Cat5e/6) entre le PC et la Freebox ; eviter le CPL et le Wi-Fi pour le minage.",
    "Choisir les serveurs de pool europeens (latence la plus basse mesuree ci-dessus).",
    "Si le bufferbloat est C/D : eviter les gros telechargements simultanes ; sur Freebox Pop/Ultra, "
    "verifier dans Freebox OS si une option de QoS/gestion de file est disponible (selon modele et firmware).",
    "Ne pas activer le mode bridge sans routeur derriere : non necessaire pour le minage (trafic sortant uniquement).",
    "Aucune redirection de port n'est necessaire : le mineur initie la connexion vers le pool.",
    "En cas de pannes DNS repetees, definir des DNS publics dans Windows (parametres reseau) ou Freebox OS ; "
    "Smart Mining ne modifie pas ces reglages lui-meme.",
]
