from types import SimpleNamespace

from pumpwatch.config import load_creator_cfg
from pumpwatch.db import Db
from pumpwatch.reputation import blacklist_reasons, classify, gate, rebuild
from pumpwatch.telegram import alert_text, good_creator_alarm_text
from pumpwatch.checks import Metrics

CC = load_creator_cfg()


def add(db, mint, creator, best, last, status="open"):
    db.add_call(mint, creator, 1)
    cid = [c.id for c in db.all_calls() if c.mint == mint][0]
    db.set_entry(cid, 1.0, "S")
    db.update_progress(cid, set(), best, last)
    if status != "open":
        db.close_call(cid, status)


def test_classify():
    assert classify(3, 1, 3, CC) == "bad"
    assert classify(2, 0, 2, CC) == "good"
    assert classify(2, 0, 1, CC) == "neutral"      # only half reached x2
    assert classify(1, 0, 1, CC) == "neutral"      # too few measured tokens


def test_rebuild_from_outcomes_and_pinned_protection():
    db = Db(":memory:")
    add(db, "a1", "RUGGER", 1.2, 0.05, "rugged_or_dead")
    add(db, "g1", "GOODDEV", 3.0, 2.0); add(db, "g2", "GOODDEV", 2.5, 1.5)
    add(db, "n1", "NOBODY", 1.1, 0.9)
    assert rebuild(db, CC) == 2
    assert db.get_creator("RUGGER").label == "bad" and db.get_creator("GOODDEV").label == "good"
    assert db.get_creator("NOBODY") is None
    db.set_creator("RUGGER", "good", "manual", "projet connu", True)       # manual override
    add(db, "a2", "RUGGER", 1.0, 0.01, "rugged_or_dead")
    rebuild(db, CC)
    assert db.get_creator("RUGGER").label == "good" and db.get_creator("RUGGER").pinned


def test_auto_write_never_overwrites_pinned_but_manual_does():
    db = Db(":memory:")
    db.set_creator("X", "good", "manual", "big project", True)
    db.set_creator("X", "bad", "onchain", "serial launcher", False)
    assert db.get_creator("X").label == "good"
    db.set_creator("X", "bad", "manual", "changed my mind", True)
    assert db.get_creator("X").label == "bad"


def test_gate():
    mk = lambda label: SimpleNamespace(label=label)
    assert gate(mk("bad"), CC) == "block" and gate(mk("good"), CC) == "alarm"
    assert gate(mk("neutral"), CC) is None and gate(None, CC) is None
    off = SimpleNamespace(enabled=False, good_alarm=True)
    assert gate(mk("bad"), off) is None
    quiet = SimpleNamespace(enabled=True, good_alarm=False)
    assert gate(mk("good"), quiet) is None


def test_blacklist_reasons_ignore_young_wallet():
    assert blacklist_reasons(["wallet seen only 3h", "serial launcher: 9 launches > 5"]) == \
        ["serial launcher: 9 launches > 5"]


def test_texts_and_stats_counters():
    db = Db(":memory:")
    db.set_creator("G" * 40, "good", "manual", "Grand projet connu", True, (3, 0, 3, 7.5))
    rep = db.get_creator("G" * 40)
    t = good_creator_alarm_text("MINT", "G" * 40, rep)
    assert "Créateur à bon historique" in t and "Pas encore passé par les filtres" in t and "Grand projet connu" in t
    m = Metrics(True, True, 5, 1, 0, "x")
    assert "⭐ Créateur à bon historique" in alert_text("MINT", "G" * 40, m, None, None, rep)
    db.set_creator("B" * 40, "bad", "onchain", "serial", False)
    db.touch_creator("B" * 40); db.touch_creator("B" * 40)
    assert db.get_creator("B" * 40).seen_launches == 2
