from __future__ import annotations

import sqlite3
import time
import json
from dataclasses import dataclass

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls(
  id INTEGER PRIMARY KEY, mint TEXT UNIQUE NOT NULL, creator TEXT NOT NULL,
  posted_at REAL NOT NULL, msg_id INTEGER NOT NULL, symbol TEXT,
  entry_price REAL, entry_at REAL,
  status TEXT NOT NULL DEFAULT 'open', hit TEXT NOT NULL DEFAULT '',
  best_mult REAL NOT NULL DEFAULT 0, last_mult REAL, closed_at REAL,
  shadow INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT 'posted', reason TEXT);
CREATE TABLE IF NOT EXISTS samples(call_id INTEGER NOT NULL, ts REAL NOT NULL, price REAL NOT NULL);
CREATE TABLE IF NOT EXISTS decisions(
  id INTEGER PRIMARY KEY, mint TEXT NOT NULL, ts REAL NOT NULL, attempt INTEGER NOT NULL,
  decision TEXT NOT NULL, confidence INTEGER, tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL,
  transcript TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS wallets(
  address TEXT PRIMARY KEY, status TEXT NOT NULL, tier TEXT, source TEXT, stats TEXT, balance_sol REAL,
  vetted_at REAL, last_sig TEXT, fail_reasons TEXT);
CREATE TABLE IF NOT EXISTS wallet_alerts(
  id INTEGER PRIMARY KEY, wallet TEXT NOT NULL, mint TEXT NOT NULL, side TEXT NOT NULL, ts REAL NOT NULL,
  sol REAL NOT NULL, price_usd REAL, msg_id INTEGER);
CREATE INDEX IF NOT EXISTS samples_call ON samples(call_id, ts);
"""


@dataclass
class Call:
    id: int
    mint: str
    creator: str
    posted_at: float
    msg_id: int
    symbol: str | None
    entry_price: float | None
    entry_at: float | None
    status: str
    hit: set[str]
    best_mult: float
    last_mult: float | None
    shadow: bool = False   # True = rejected token tracked silently, never posted (msg_id is 0)
    source: str = "posted"  # posted | committee | committee_error | budget_skip | filters
    reason: str | None = None


@dataclass
class Wallet:
    address: str
    status: str            # active | rejected | dropped
    tier: str | None       # smart | whale
    source: str | None
    stats: dict
    balance_sol: float | None
    vetted_at: float | None
    last_sig: str | None


_WCOLS = "address,status,tier,source,stats,balance_sol,vetted_at,last_sig"


def _wrow(r) -> Wallet:
    return Wallet(r[0], r[1], r[2], r[3], json.loads(r[4] or "{}"), r[5], r[6], r[7])


_COLS = "id,mint,creator,posted_at,msg_id,symbol,entry_price,entry_at,status,hit,best_mult,last_mult,shadow,source,reason"


def _row(r) -> Call:
    return Call(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8],
                set(filter(None, r[9].split(","))), r[10], r[11], bool(r[12]), r[13], r[14])


class Db:
    def __init__(self, path: str) -> None:
        self._c = sqlite3.connect(path)
        self._c.executescript(SCHEMA)
        have = {r[1] for r in self._c.execute("PRAGMA table_info(calls)")}
        for col, ddl in (("shadow", "shadow INTEGER NOT NULL DEFAULT 0"),
                         ("source", "source TEXT NOT NULL DEFAULT 'posted'"), ("reason", "reason TEXT")):
            if col not in have:
                self._c.execute(f"ALTER TABLE calls ADD COLUMN {ddl}")
        self._c.commit()

    def close(self) -> None:
        self._c.close()

    def add_call(self, mint: str, creator: str, msg_id: int, shadow: bool = False,
                 source: str = "posted", reason: str | None = None) -> None:
        self._c.execute("INSERT OR IGNORE INTO calls(mint,creator,posted_at,msg_id,shadow,source,reason)"
                        " VALUES(?,?,?,?,?,?,?)",
                        (mint, creator, time.time(), msg_id, int(shadow), source, reason))
        self._c.commit()

    def count_open_shadow(self) -> int:
        return self._c.execute("SELECT COUNT(*) FROM calls WHERE status='open' AND shadow=1").fetchone()[0]

    def open_calls(self) -> list[Call]:
        cur = self._c.execute(f"SELECT {_COLS} FROM calls WHERE status='open'")
        return [_row(r) for r in cur.fetchall()]

    def all_calls(self) -> list[Call]:
        return [_row(r) for r in self._c.execute(f"SELECT {_COLS} FROM calls").fetchall()]

    def set_entry(self, call_id: int, price: float, symbol: str) -> None:
        self._c.execute("UPDATE calls SET entry_price=?, entry_at=?, symbol=? WHERE id=?",
                        (price, time.time(), symbol, call_id))
        self._c.commit()

    def add_sample(self, call_id: int, price: float) -> None:
        self._c.execute("INSERT INTO samples VALUES(?,?,?)", (call_id, time.time(), price))
        self._c.commit()

    def samples(self, call_id: int) -> list[tuple[float, float]]:
        return list(self._c.execute("SELECT ts,price FROM samples WHERE call_id=? ORDER BY ts", (call_id,)))

    def update_progress(self, call_id: int, hit: set[str], best: float, last: float) -> None:
        self._c.execute("UPDATE calls SET hit=?, best_mult=?, last_mult=? WHERE id=?",
                        (",".join(sorted(hit)), best, last, call_id))
        self._c.commit()

    def close_call(self, call_id: int, status: str) -> None:
        self._c.execute("UPDATE calls SET status=?, closed_at=? WHERE id=?", (status, time.time(), call_id))
        self._c.commit()

    def add_decision(self, mint: str, attempt: int, decision: str, confidence: int, tin: int, tout: int,
                     transcript: str) -> None:
        self._c.execute("INSERT INTO decisions(mint,ts,attempt,decision,confidence,tokens_in,tokens_out,transcript)"
                        " VALUES(?,?,?,?,?,?,?,?)", (mint, time.time(), attempt, decision, confidence, tin, tout, transcript))
        self._c.commit()

    def decision_summary(self) -> list[tuple]:
        return list(self._c.execute(
            "SELECT decision, COUNT(*), SUM(tokens_in), SUM(tokens_out) FROM decisions GROUP BY decision"))

    def creator_history(self, creator: str, exclude_mint: str) -> list[tuple[str, str, float | None]]:
        """Our own past calls (posted or shadow) by this creator: (mint, status, last_mult)."""
        return list(self._c.execute(
            "SELECT mint, status, last_mult FROM calls WHERE creator=? AND mint<>?", (creator, exclude_mint)))

    # ---- wallets ----
    def upsert_wallet(self, address: str, status: str, tier: str | None, source: str, stats: dict,
                      balance_sol: float | None, reasons: list[str]) -> None:
        self._c.execute(
            "INSERT INTO wallets(address,status,tier,source,stats,balance_sol,vetted_at,fail_reasons)"
            " VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(address) DO UPDATE SET status=excluded.status,"
            " tier=excluded.tier, stats=excluded.stats, balance_sol=excluded.balance_sol,"
            " vetted_at=excluded.vetted_at, fail_reasons=excluded.fail_reasons",
            (address, status, tier, source, json.dumps(stats), balance_sol, time.time(), "; ".join(reasons)))
        self._c.commit()

    def get_wallet(self, address: str) -> Wallet | None:
        r = self._c.execute(f"SELECT {_WCOLS} FROM wallets WHERE address=?", (address,)).fetchone()
        return _wrow(r) if r else None

    def wallets(self, status: str | None = None) -> list[Wallet]:
        q = f"SELECT {_WCOLS} FROM wallets" + (" WHERE status=?" if status else "")
        return [_wrow(r) for r in self._c.execute(q, (status,) if status else ())]

    def wallets_due(self, vetted_before: float) -> list[Wallet]:
        return [_wrow(r) for r in self._c.execute(
            f"SELECT {_WCOLS} FROM wallets WHERE status='active' AND vetted_at<?", (vetted_before,))]

    def set_last_sig(self, address: str, sig: str) -> None:
        self._c.execute("UPDATE wallets SET last_sig=? WHERE address=?", (sig, address))
        self._c.commit()

    def add_wallet_alert(self, wallet: str, mint: str, side: str, sol: float, price: float | None,
                         msg_id: int) -> None:
        self._c.execute("INSERT INTO wallet_alerts(wallet,mint,side,ts,sol,price_usd,msg_id) VALUES(?,?,?,?,?,?,?)",
                        (wallet, mint, side, time.time(), sol, price, msg_id))
        self._c.commit()

    def recent_alert(self, wallet: str, mint: str, side: str, since: float) -> bool:
        return self._c.execute("SELECT 1 FROM wallet_alerts WHERE wallet=? AND mint=? AND side=? AND ts>=?",
                               (wallet, mint, side, since)).fetchone() is not None
