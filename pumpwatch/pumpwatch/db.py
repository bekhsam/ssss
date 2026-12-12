from __future__ import annotations

import sqlite3
import time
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
