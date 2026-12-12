import asyncio
from types import SimpleNamespace

import pytest
from pumpwatch.db import Db
from pumpwatch.devhistory import DevHistory, DevHistoryError, analyze, evaluate, parse_prior_launch

PROG, DEV = "PROG", "DEV"


def tx(creator=DEV, create=True, mint="MINT1", err=None, invoke=True):
    logs = (["Program PROG invoke [1]"] if invoke else []) + (["Program log: Instruction: Create"] if create else [])
    return {"transaction": {"message": {"accountKeys": [{"pubkey": creator}]}},
            "meta": {"err": err, "logMessages": logs, "postTokenBalances": [{"mint": mint}] if mint else []}}


def test_parse_prior_launch():
    assert parse_prior_launch(tx(), PROG, DEV) == (True, "MINT1")
    assert parse_prior_launch(tx(mint=None), PROG, DEV) == (True, None)
    assert parse_prior_launch(tx(creator="OTHER"), PROG, DEV) == (False, None)   # dev not the fee payer
    assert parse_prior_launch(tx(create=False), PROG, DEV) == (False, None)
    assert parse_prior_launch(tx(err={"x": 1}), PROG, DEV) == (False, None)
    assert parse_prior_launch(tx(invoke=False), PROG, DEV) == (False, None)
    assert parse_prior_launch(None, PROG, DEV) == (False, None)


CFG = SimpleNamespace(program_id=PROG, dev_max_tx=30, dev_max_prior_mints=8, dev_dead_liq_usd=2000,
                      max_prior_launches=5, max_dead_ratio=0.8, min_dead_sample=3, min_wallet_age_h=0)


class FakeRpc:
    def __init__(self, sigs, txs, bad=()):
        self.sigs, self.txs, self.bad = sigs, txs, set(bad)

    async def call(self, method, params):
        if method == "getSignaturesForAddress":
            return self.sigs
        if params[0] in self.bad:
            raise RuntimeError("rpc down")
        return self.txs[params[0]]


class FakePrices:
    def __init__(self, liq): self.liq = liq
    async def snapshot(self, mint): return self.liq.get(mint)


def sig(n, t=1000): return {"signature": f"s{n}", "blockTime": t, "err": None}


def test_analyze_counts_launches_and_dead():
    sigs = [sig(0), sig(1), sig(2), sig(3), sig(4)]
    txs = {"s0": tx(mint="CUR"), "s1": tx(mint="A"), "s2": tx(mint="B"), "s3": tx(mint="C"), "s4": tx(create=False)}
    prices = FakePrices({"A": {"liquidity_usd": 50}, "B": {"liquidity_usd": 90000}})   # C unlisted
    d = asyncio.run(analyze(FakeRpc(sigs, txs), prices, Db(":memory:"), CFG, DEV, "s0", "CUR"))
    assert (d.prior_launches, d.sampled_mints, d.dead_or_unlisted) == (3, 3, 2)
    assert d.scanned_txs == 4 and d.truncated is False


def test_analyze_partial_read_is_failure():
    sigs = [sig(i) for i in range(1, 5)]
    txs = {f"s{i}": tx() for i in range(1, 5)}
    with pytest.raises(DevHistoryError):
        asyncio.run(analyze(FakeRpc(sigs, txs, bad=["s1", "s2", "s3"]), FakePrices({}), Db(":memory:"), CFG,
                            DEV, "none", "CUR"))


def test_own_history_flags_past_rug():
    db = Db(":memory:")
    db.add_call("OLD", DEV, 0, shadow=True, source="filters")
    db.set_entry(1, 1.0, "O"); db.update_progress(1, set(), 1.0, 0.05)
    d = asyncio.run(analyze(FakeRpc([], {}), FakePrices({}), db, CFG, DEV, "x", "CUR"))
    assert d.own_prior == 1 and d.own_bad == 1
    assert any("rugged" in r for r in evaluate(d, CFG))


def test_evaluate_rules():
    base = dict(scanned_txs=10, prior_launches=0, sampled_mints=0, dead_or_unlisted=0, oldest_seen_age_h=100.0,
                truncated=False, own_prior=0, own_bad=0)
    assert evaluate(DevHistory(**base), CFG) == []
    assert evaluate(DevHistory(**{**base, "prior_launches": 6}), CFG)
    assert evaluate(DevHistory(**{**base, "sampled_mints": 4, "dead_or_unlisted": 4}), CFG)
    assert evaluate(DevHistory(**{**base, "sampled_mints": 2, "dead_or_unlisted": 2}), CFG) == []  # sample too small
    young = SimpleNamespace(**{**CFG.__dict__, "min_wallet_age_h": 24})
    assert evaluate(DevHistory(**{**base, "oldest_seen_age_h": 2.0}), young)
    assert evaluate(DevHistory(**{**base, "oldest_seen_age_h": 2.0}), CFG) == []   # disabled by default
