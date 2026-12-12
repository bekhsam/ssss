import asyncio
from types import SimpleNamespace

import pytest
from pumpwatch.config import helius_key, load_wallet_cfg
from pumpwatch.db import Db
from pumpwatch.trades import WSOL, Trade, parse_swap
from pumpwatch.walletscore import score_wallet, vet
from pumpwatch.wallets import early_signatures, vet_wallet
from pumpwatch.walletwatch import check_wallet

W = "WALLET"
DAY = 86400


def raw(amount, dec=6):
    return {"tokenAmount": str(int(amount * 10**dec)), "decimals": dec}


def swap_tx(side="buy", sol=2.0, tokens=1000.0, mint="MINT", ts=1000, sig="s", wsol=False, other="x"):
    sol_leg = {"account": W, "amount": str(int(sol * 1e9))}
    tok = [{"userAccount": W, "mint": mint, "rawTokenAmount": raw(tokens)}]
    if wsol:
        ws = [{"userAccount": W, "mint": WSOL, "rawTokenAmount": raw(sol, 9)}]
        ev = {"tokenInputs": ws, "tokenOutputs": tok} if side == "buy" else {"tokenInputs": tok, "tokenOutputs": ws}
    elif side == "buy":
        ev = {"nativeInput": sol_leg, "tokenOutputs": tok}
    else:
        ev = {"nativeOutput": sol_leg, "tokenInputs": tok}
    return {"signature": sig, "timestamp": ts, "feePayer": W, "events": {"swap": ev}}


def test_parse_swap_variants():
    b = parse_swap(swap_tx("buy"), W)
    assert (b.side, b.sol, b.tokens, b.mint) == ("buy", 2.0, 1000.0, "MINT")
    assert parse_swap(swap_tx("sell"), W).side == "sell"
    assert parse_swap(swap_tx("buy", wsol=True), W).side == "buy"
    assert parse_swap(swap_tx("sell", wsol=True), W).side == "sell"
    assert parse_swap(swap_tx("buy"), "SOMEONE_ELSE") is None
    assert parse_swap({"signature": "x", "timestamp": 1, "events": {}}, W) is None
    assert parse_swap({"garbage": 1}, W) is None
    tt = swap_tx("buy"); tt["events"]["swap"]["tokenInputs"] = [{"userAccount": W, "mint": "USDC", "rawTokenAmount": raw(5)}]
    assert parse_swap(tt, W) is None   # token-to-token: not priced in SOL


def T(ts, mint, side, sol, tokens=100.0):
    return Trade(ts, f"{mint}{ts}", mint, side, sol, tokens)


def good_wallet_trades(n=25, days=60, win_every=3):
    out = []
    for i in range(n):
        t0 = i * (days * DAY // n)
        m = f"M{i}"
        out += [T(t0, m, "buy", 5.0), T(t0 + 3600, m, "sell", 11.0 if i % win_every else 3.0)]
    return out


WC = load_wallet_cfg("https://x/?api-key=K", "@c")


def test_score_pnl_math_average_cost():
    tr = [T(0, "A", "buy", 1.0, 100), T(10, "A", "buy", 3.0, 100), T(20, "A", "sell", 3.0, 100)]
    s = score_wallet(tr, 3, 100)
    # avg cost 0.02 SOL/token, sold 100 tokens -> cost 2.0, proceeds 3.0 -> +1.0
    assert s.realized_sol == pytest.approx(1.0) and s.invested_sol == pytest.approx(2.0) and s.closed_tokens == 1


def test_orphan_sell_and_open_position_not_counted():
    s = score_wallet([T(0, "A", "sell", 5.0), T(5, "B", "buy", 1.0)], 2, 10)
    assert s.orphan_sells == 1 and s.closed_tokens == 0 and s.realized_sol == 0


def test_good_wallet_passes_and_failures_explained():
    now = 60 * DAY + 3600 * 2
    s = score_wallet(good_wallet_trades(), 50, now)
    assert vet(s, WC) == [], vet(s, WC)
    lucky = [T(0, "M0", "buy", 1.0), T(3600, "M0", "sell", 80.0)] + [
        x for i in range(1, 25) for x in (T(i * DAY * 2, f"M{i}", "buy", 1.0), T(i * DAY * 2 + 3600, f"M{i}", "sell", 0.9))]
    why = " ".join(vet(score_wallet(lucky, 50, 50 * DAY + 100), WC))
    assert "one token" in why or "win rate" in why
    bot = [x for i in range(30) for x in (T(i * 10, f"B{i}", "buy", 1.0), T(i * 10 + 2, f"B{i}", "sell", 1.5))]
    assert any("bot" in r or "briefly" in r for r in vet(score_wallet(bot, 60, 1000), WC))
    short = good_wallet_trades(days=5)
    assert any("history" in r for r in vet(score_wallet(short, 50, 5 * DAY + 100), WC))
    idle = " ".join(vet(score_wallet(good_wallet_trades(), 50, 200 * DAY), WC))
    assert "idle" in idle
    assert any("coverage" in r for r in vet(score_wallet(good_wallet_trades(), 500, now), WC))


def test_helius_key_derivation(monkeypatch):
    monkeypatch.delenv("HELIUS_API_KEY", raising=False)
    assert helius_key("https://mainnet.helius-rpc.com/?api-key=ABC") == "ABC"
    assert helius_key("https://other.rpc/") == ""
    monkeypatch.setenv("HELIUS_API_KEY", "EXPLICIT")
    assert helius_key("https://mainnet.helius-rpc.com/?api-key=ABC") == "EXPLICIT"


class FakeHelius:
    def __init__(self, swaps=None, parsed=None):
        self.swaps, self.parsed = swaps or [], parsed or []
    async def address_swaps(self, addr, before=None, limit=100):
        return self.swaps if before is None else []
    async def parse(self, sigs):
        return [t for t in self.parsed if t["signature"] in sigs]


class FakeRpc:
    def __init__(self, sigs=None, bal=5000e9): self.sigs, self.bal = sigs or [], bal
    async def call(self, method, params):
        if method == "getBalance":
            return {"value": int(self.bal)}
        return self.sigs


def history_swaps():
    txs = []
    for i, t in enumerate(good_wallet_trades()):
        txs.append(swap_tx(t.side, t.sol, t.tokens, t.mint, t.ts, f"h{i}"))
    return txs


def test_vet_wallet_stores_active_whale(monkeypatch):
    import time as _t
    db = Db(":memory:")
    now = 60 * DAY + 3600 * 2
    s, why = asyncio.run(vet_wallet(FakeHelius(history_swaps()), FakeRpc(), db, WC, W, "manual", now=now))
    assert why == [] and db.get_wallet(W).status == "active" and db.get_wallet(W).tier == "whale"
    _, why = asyncio.run(vet_wallet(FakeHelius(history_swaps()), FakeRpc(), db, WC, W, "manual", now=999 * DAY))
    assert why and db.get_wallet(W).status == "dropped"


class FakeTg:
    def __init__(self): self.sent = []
    async def send(self, text, reply_to=None, buttons=None, silent=False):
        self.sent.append(text); return 77


class FakePrices:
    async def snapshot(self, m): return {"symbol": "TST", "market_cap": 50000, "liquidity_usd": 9000, "price_usd": 0.01}


def test_watch_baseline_alert_cooldown_and_min_size():
    cfg = SimpleNamespace(wallet=WC)
    db, tg = Db(":memory:"), FakeTg()
    db.upsert_wallet(W, "active", "smart", "manual", {"realized_sol": 50.0, "win_rate": 0.6, "closed_tokens": 30,
                                                      "span_days": 90.0}, 100.0, [])
    sigs = [{"signature": "n1", "err": None}]
    helius = FakeHelius(parsed=[swap_tx("buy", sol=8.0, mint="MINT", sig="n1", ts=5),
                                swap_tx("buy", sol=1.0, mint="SMALL", sig="n2", ts=6)])
    run = lambda rpc: asyncio.run(check_wallet(cfg, db, rpc, helius, FakePrices(), tg, db.get_wallet(W)))
    run(FakeRpc(sigs))                       # first sight: baseline only
    assert tg.sent == [] and db.get_wallet(W).last_sig == "n1"
    run(FakeRpc([{"signature": "n2", "err": None}, {"signature": "n1x", "err": None}]))
    assert tg.sent == []                     # n2 is below min alert size
    helius.parsed.append(swap_tx("buy", sol=9.0, mint="MINT", sig="n3", ts=7))
    run(FakeRpc([{"signature": "n3", "err": None}]))
    assert len(tg.sent) == 1 and "BOUGHT" in tg.sent[0] and "9.00 SOL" in tg.sent[0]
    helius.parsed.append(swap_tx("buy", sol=9.0, mint="MINT", sig="n4", ts=8))
    run(FakeRpc([{"signature": "n4", "err": None}]))
    assert len(tg.sent) == 1                 # cooldown: same wallet, token and side


def test_early_signatures_walks_back_to_the_beginning():
    class R:
        async def call(self, method, params):
            opts = params[1]
            if "before" not in opts:
                return [{"signature": f"n{i}", "err": None} for i in range(1000)]
            return [{"signature": "e3", "err": None}, {"signature": "e2", "err": None}, {"signature": "e1", "err": {"x": 1}}]
    assert asyncio.run(early_signatures(R(), "M", 5, 5)) == ["e2", "e3"]
    assert asyncio.run(early_signatures(R(), "M", 5, 1)) is None      # cap hit before the beginning
