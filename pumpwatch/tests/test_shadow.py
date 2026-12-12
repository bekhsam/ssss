import asyncio
import sqlite3
from types import SimpleNamespace

from pumpwatch import tracker
from pumpwatch.committee import Decision
from pumpwatch.db import Db
from pumpwatch.main import reject_source, track_shadow
from pumpwatch.prices import Quote


class FakePrices:
    def __init__(self, price): self.price = price
    async def quote(self, mint): return Quote(self.price, "TST", 1000.0)


class FakeTg:
    def __init__(self): self.sent = []
    async def send(self, *a, **k): self.sent.append("send"); return 1
    async def send_photo(self, *a, **k): self.sent.append("photo"); return 1
    async def send_animation(self, *a, **k): self.sent.append("anim"); return 1


CFG = SimpleNamespace(channel_username="chan", no_price_timeout_min=15, track_hours=24, shadow_poll_s=0,
                      shadow_enabled=True, shadow_max_open=2)


def _run(db, price, tg):
    for c in db.open_calls():
        asyncio.run(tracker._step(CFG, db, FakePrices(price), tg, c))


def test_shadow_call_tracked_silently():
    db, tg = Db(":memory:"), FakeTg()
    db.add_call("MINT", "dev", 0, shadow=True, source="committee", reason="REJECT: x")
    _run(db, 1.0, tg)          # sets entry
    _run(db, 2.5, tg)          # crosses x2
    c = db.all_calls()[0]
    assert tg.sent == [] and c.shadow and c.best_mult >= 2.5 and "x2" in c.hit


def test_shadow_closes_at_minus_90():
    db, tg = Db(":memory:"), FakeTg()
    db.add_call("M", "d", 0, shadow=True, source="filters")
    _run(db, 1.0, tg); _run(db, 0.05, tg)
    assert db.all_calls()[0].status == "rugged_or_dead" and tg.sent == []


def test_posted_call_still_posts():
    db, tg = Db(":memory:"), FakeTg()
    db.add_call("M", "d", 7)
    _run(db, 1.0, tg); _run(db, 2.2, tg)
    assert "anim" in tg.sent and "photo" in tg.sent or "send" in tg.sent


def test_shadow_cap_and_disable():
    db = Db(":memory:")
    L = lambda m: SimpleNamespace(mint=m, creator="d")
    track_shadow(CFG, db, L("a"), "filters", "r"); track_shadow(CFG, db, L("b"), "filters", "r")
    track_shadow(CFG, db, L("c"), "filters", "r")
    assert db.count_open_shadow() == 2
    off = SimpleNamespace(shadow_enabled=False, shadow_max_open=9)
    track_shadow(off, db, L("z"), "filters", "r")
    assert len(db.all_calls()) == 2


def test_reject_source():
    assert reject_source(Decision("REJECT", 0, [], [], "", ["skipped"])) == "budget_skip"
    assert reject_source(Decision("REJECT", 0, [], [], "", ["fail-closed on error"])) == "committee_error"
    assert reject_source(Decision("WATCH", 50, [], [], "")) == "committee"


def test_migrates_old_database(tmp_path):
    p = str(tmp_path / "old.db")
    c = sqlite3.connect(p)
    c.executescript("""CREATE TABLE calls(id INTEGER PRIMARY KEY, mint TEXT UNIQUE NOT NULL, creator TEXT NOT NULL,
      posted_at REAL NOT NULL, msg_id INTEGER NOT NULL, symbol TEXT, entry_price REAL, entry_at REAL,
      status TEXT NOT NULL DEFAULT 'open', hit TEXT NOT NULL DEFAULT '', best_mult REAL NOT NULL DEFAULT 0,
      last_mult REAL, closed_at REAL);
      INSERT INTO calls(mint,creator,posted_at,msg_id) VALUES('old','d',0,5);""")
    c.commit(); c.close()
    calls = Db(p).all_calls()
    assert calls[0].mint == "old" and calls[0].shadow is False and calls[0].source == "posted"
