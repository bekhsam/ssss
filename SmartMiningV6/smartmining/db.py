"""Persistance SQLite (WAL) : etat, evenements, cotations, telemetrie, soldes, versements, reseau."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import pathlib

from . import util

SCHEMA = """
create table if not exists kv(key text primary key, value text not null, ts real not null);
create table if not exists events(id integer primary key, ts real not null, kind text not null, coin text, detail text, value real);
create table if not exists quotes(id integer primary key, ts real not null, profile text not null, coin text not null,
    usd_day real, eur_day real, btc_day real, coins_day real, source_ts real);
create index if not exists quotes_ts on quotes(ts);
create table if not exists telemetry(id integer primary key, ts real not null, profile text, core real, mem real, hotspot real,
    power real, fan real, util real, hashrate real, accepted integer, rejected integer, mining integer);
create index if not exists telemetry_ts on telemetry(ts);
create table if not exists sessions(id integer primary key, profile text not null, coin text, start real not null, stop real,
    reason text, est_usd_day real, accepted integer default 0, rejected integer default 0, energy_wh real default 0);
create table if not exists balances(id integer primary key, ts real not null, coin text not null, pool text, balance real,
    immature real, paid_total real, threshold real);
create table if not exists payouts(txid text not null, coin text not null, pool text, amount real, ts real,
    seen real not null, notified integer default 0, primary key(coin, txid));
create table if not exists network(id integer primary key, ts real not null, target text not null, rtt_ms real,
    jitter_ms real, loss real, dns_ms real, ok integer);
create index if not exists network_ts on network(ts);
create table if not exists benchmarks(id integer primary key, ts real not null, profile text not null, hashrate_hs real,
    power_w real, reject_rate real, seconds real, power_limit_w real);
"""


class Store:
    """Connexion unique protegee par verrou : utilisable depuis plusieurs threads."""

    def __init__(self, path: pathlib.Path | None = None):
        self.path = pathlib.Path(path or util.data_dir() / "smartmining.sqlite")
        self._lock = threading.RLock()
        self.db = self._open()

    def _open(self) -> sqlite3.Connection:
        try:
            db = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
            ok = db.execute("pragma quick_check").fetchone()[0]
            if ok != "ok":
                raise sqlite3.DatabaseError(ok)
        except sqlite3.DatabaseError:
            # Base corrompue (coupure de courant) : on la met de cote et on repart proprement.
            try:
                db.close()
            except Exception:
                pass
            bad = self.path.with_suffix(f".corrupt-{int(time.time())}")
            self.path.replace(bad)
            for ext in ("-wal", "-shm"):
                p = pathlib.Path(str(self.path) + ext)
                if p.exists():
                    p.unlink()
            db = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        db.execute("pragma journal_mode=wal")
        db.execute("pragma synchronous=normal")
        db.executescript(SCHEMA)
        db.commit()
        return db

    def close(self):
        with self._lock:
            self.db.close()

    def execute(self, sql: str, args=()):
        with self._lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def query(self, sql: str, args=()) -> list[tuple]:
        with self._lock:
            return self.db.execute(sql, args).fetchall()

    # ---------------------------------------------------------- etat cle/valeur
    def set(self, key: str, value) -> None:
        self.execute("insert into kv values(?,?,?) on conflict(key) do update set value=excluded.value, ts=excluded.ts",
                     (key, json.dumps(value), time.time()))

    def get(self, key: str, default=None):
        rows = self.query("select value from kv where key=?", (key,))
        if not rows:
            return default
        try:
            return json.loads(rows[0][0])
        except ValueError:
            return default

    # ---------------------------------------------------------- evenements
    def event(self, kind: str, coin: str = "", detail: str = "", value: float | None = None) -> None:
        self.execute("insert into events(ts,kind,coin,detail,value) values(?,?,?,?,?)",
                     (time.time(), kind, coin, util.redact(detail)[:2000], value))

    def recent_events(self, limit=50, kinds: tuple[str, ...] | None = None):
        if kinds:
            q = f"select ts,kind,coin,detail,value from events where kind in ({','.join('?' * len(kinds))}) order by id desc limit ?"
            return self.query(q, (*kinds, limit))
        return self.query("select ts,kind,coin,detail,value from events order by id desc limit ?", (limit,))

    # ---------------------------------------------------------- sessions de minage
    def open_session(self, profile: str, coin: str, est_usd_day: float | None) -> int:
        return self.execute("insert into sessions(profile,coin,start,est_usd_day) values(?,?,?,?)",
                            (profile, coin, time.time(), est_usd_day)).lastrowid

    def close_session(self, sid: int, reason: str, accepted=0, rejected=0, energy_wh=0.0) -> None:
        self.execute("update sessions set stop=?, reason=?, accepted=?, rejected=?, energy_wh=? where id=? and stop is null",
                     (time.time(), reason, accepted, rejected, energy_wh, sid))

    def close_dangling_sessions(self, reason="crash_recovery") -> int:
        """Apres un plantage, ferme les sessions restees ouvertes a l'heure du dernier echantillon."""
        last = self.query("select max(ts) from telemetry")[0][0] or time.time()
        return self.execute("update sessions set stop=max(start, ?), reason=? where stop is null", (last, reason)).rowcount

    # ---------------------------------------------------------- statistiques
    def stats(self, seconds: float) -> dict:
        since = time.time() - seconds
        now = time.time()
        rows = self.query("select profile, coin, start, coalesce(stop, ?), est_usd_day, accepted, rejected, energy_wh "
                          "from sessions where coalesce(stop, ?) > ?", (now, now, since))
        mined_s = 0.0
        est_usd = 0.0
        energy = 0.0
        acc = rej = 0
        per_coin: dict[str, float] = {}
        for profile, coin, start, stop, est, a, r, e in rows:
            dur = max(0.0, stop - max(start, since))
            mined_s += dur
            est_usd += (est or 0) * dur / 86400
            per_coin[coin] = per_coin.get(coin, 0) + dur
            acc += a or 0
            rej += r or 0
            energy += e or 0
        switches = self.query("select count(*) from events where kind='switch' and ts>?", (since,))[0][0]
        interruptions = self.query("select count(*) from events where kind in ('gaming_stop','thermal_stop','crash','stall','network_down') and ts>?", (since,))[0][0]
        paid = self.query("select coin, sum(amount), count(*) from payouts where ts>? group by coin", (since,))
        return {
            "window_s": seconds, "mined_s": mined_s, "uptime_ratio": mined_s / seconds if seconds else 0,
            "estimated_usd": est_usd, "energy_kwh": energy / 1000, "accepted": acc, "rejected": rej,
            "switches": switches, "interruptions": interruptions, "per_coin_s": per_coin,
            "paid": {c: {"amount": a, "count": n} for c, a, n in paid},
        }

    def prune(self, days_telemetry=30, days_network=30, days_quotes=400) -> None:
        now = time.time()
        self.execute("delete from telemetry where ts<?", (now - days_telemetry * 86400,))
        self.execute("delete from network where ts<?", (now - days_network * 86400,))
        self.execute("delete from quotes where ts<?", (now - days_quotes * 86400,))
        self.execute("delete from events where ts<?", (now - 400 * 86400,))
