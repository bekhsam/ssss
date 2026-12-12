import pytest
from pumpwatch.db import Call
from pumpwatch.milestones import multiple, new_events
from pumpwatch.prices import parse_best_quote
from pumpwatch.media import make_chart_png, make_milestone_gif
from pumpwatch.stats import summarize


def test_events_up_and_dedupe():
    assert new_events(1.0, 5.2, set()) == ["x2", "x3", "x5"]
    assert new_events(1.0, 5.2, {"x2", "x3", "x5"}) == []
    assert new_events(1.0, 10.0, {"x2", "x3", "x5"}) == ["x10"]


def test_events_down():
    assert new_events(1.0, 0.45, set()) == ["-30%", "-50%"]
    assert new_events(1.0, 0.05, {"-30%", "-50%"}) == ["-90%"]


def test_rejects_bad_numbers():
    for bad in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            multiple(1.0, bad)


def test_parse_best_quote_picks_deepest_solana_pair():
    d = {"pairs": [
        {"chainId": "solana", "priceUsd": "0.5", "liquidity": {"usd": 10}, "baseToken": {"symbol": "A"}},
        {"chainId": "solana", "priceUsd": "0.6", "liquidity": {"usd": 900}, "baseToken": {"symbol": "A"}},
        {"chainId": "bsc", "priceUsd": "9", "liquidity": {"usd": 99999}, "baseToken": {"symbol": "A"}},
        {"chainId": "solana", "priceUsd": "nan", "liquidity": {"usd": 5000}}]}
    assert parse_best_quote(d).price_usd == 0.6
    assert parse_best_quote({"pairs": None}) is None


def test_media_magic_bytes():
    assert make_milestone_gif("x5").startswith(b"GIF8")
    png = make_chart_png([(0, 1.0), (60, 2.0), (120, 5.0)], 1.0, "$T", ["x2", "x5"])
    assert png.startswith(b"\x89PNG")


def _c(best, last):
    return Call(1, "m", "d", 0, 1, "S", 1.0, 0, "open", set(), best, last)


def test_summarize():
    s = summarize([_c(5.0, 3.0), _c(1.2, 0.4), _c(2.0, 1.5)])
    assert s["reached"]["x2"] == 2 and s["reached"]["x5"] == 1
    assert s["below_entry_pct"] == pytest.approx(33.3)
