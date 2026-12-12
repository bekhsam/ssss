"""Wallet vetting + discovery. CLI: python -m pumpwatch.wallets add|discover|revet|list"""
from __future__ import annotations

import argparse
import asyncio
import time
from collections import Counter

from . import config
from .config import WalletCfg
from .db import Db
from .helius import Helius
from .prices import Prices
from .rpc import Rpc
from .trades import Trade, parse_swap
from .walletscore import WalletScore, score_wallet, vet


async def fetch_trades(helius: Helius, addr: str, pages: int) -> tuple[list[Trade], int, bool]:
    trades: list[Trade] = []
    swap_txs, before, truncated = 0, None, True
    for _ in range(pages):
        batch = await helius.address_swaps(addr, before)
        if not batch:
            truncated = False
            break
        swap_txs += len(batch)
        trades += [t for t in (parse_swap(tx, addr) for tx in batch) if t]
        if len(batch) < 100:
            truncated = False
            break
        before = batch[-1]["signature"]
    return trades, swap_txs, truncated


async def vet_wallet(helius: Helius, rpc: Rpc, db: Db, wc: WalletCfg, addr: str, source: str,
                     now: float | None = None) -> tuple[WalletScore, list[str]]:
    trades, swap_txs, truncated = await fetch_trades(helius, addr, wc.history_pages)
    score = score_wallet(trades, swap_txs, now or time.time(), truncated)
    reasons = vet(score, wc)
    bal = (await rpc.call("getBalance", [addr, {"commitment": "confirmed"}]))["value"] / 1e9
    tier = "whale" if bal >= wc.whale_min_sol else "smart"
    prev = db.get_wallet(addr)
    status = "active" if not reasons else ("dropped" if prev and prev.status == "active" else "rejected")
    db.upsert_wallet(addr, status, tier if not reasons else None, source, score.as_dict(), bal, reasons)
    return score, reasons


async def early_signatures(rpc: Rpc, mint: str, n: int, max_calls: int) -> list[str] | None:
    """Earliest `n` successful signatures of `mint`, oldest first; None if we could not reach its beginning."""
    before, last_page = None, None
    for _ in range(max_calls):
        opts: dict = {"limit": 1000, "commitment": "confirmed"}
        if before:
            opts["before"] = before
        page = await rpc.call("getSignaturesForAddress", [mint, opts])
        if not page:
            break
        last_page = page
        if len(page) < 1000:
            break
        before = page[-1]["signature"]
    else:
        return None
    if not last_page:
        return None
    return [s["signature"] for s in reversed(last_page) if not s.get("err")][:n]


async def discover(db: Db, rpc: Rpc, helius: Helius, wc: WalletCfg) -> list[str]:
    """Early buyers of tokens we tracked that reached >= discover_min_mult, seen on >= discover_min_hits of them,
    then fully vetted. Returns the addresses added as active."""
    hits: Counter[str] = Counter()
    for c in db.all_calls():
        if c.best_mult < wc.discover_min_mult:
            continue
        sigs = await early_signatures(rpc, c.mint, wc.discover_early_swaps, wc.discover_max_sig_calls)
        if not sigs:
            continue
        buyers = set()
        for tx in await helius.parse(sigs):
            t = parse_swap(tx, tx.get("feePayer", ""))
            if t and t.side == "buy" and t.mint == c.mint and t.sol >= 0.3:
                buyers.add(tx["feePayer"])
        hits.update(buyers)
    added = []
    for addr, n in hits.items():
        if n < wc.discover_min_hits or db.get_wallet(addr):
            continue
        _, reasons = await vet_wallet(helius, rpc, db, wc, addr, f"discovered:{n}_winners")
        if not reasons:
            added.append(addr)
    return added


async def _main(args: argparse.Namespace) -> None:
    cfg = config.load()
    wc = cfg.wallet
    db, rpc, helius = Db(cfg.db_path), Rpc(cfg.rpc_http, cfg.rpc_concurrency), Helius(wc.helius_key)
    try:
        if args.cmd == "add":
            for a in args.addresses:
                score, why = await vet_wallet(helius, rpc, db, wc, a, "manual")
                print(a, "ACTIVE" if not why else "REJECTED", "|", "; ".join(why) or "passes all checks")
                print("  ", {k: (round(v, 3) if isinstance(v, float) else v) for k, v in score.as_dict().items()})
        elif args.cmd == "discover":
            print("added:", await discover(db, rpc, helius, wc))
        elif args.cmd == "revet":
            for w in db.wallets("active"):
                _, why = await vet_wallet(helius, rpc, db, wc, w.address, w.source or "manual")
                print(w.address, "still active" if not why else f"dropped: {'; '.join(why)}")
        elif args.cmd == "list":
            for w in db.wallets():
                print(w.address, w.status, w.tier, w.source, f"pnl={w.stats.get('realized_sol', 0):.1f} SOL")
    finally:
        await helius.aclose()
        await rpc.aclose()
        _ = Prices  # (kept importable for callers)


def main() -> None:
    ap = argparse.ArgumentParser(prog="pumpwatch.wallets")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("addresses", nargs="+")
    for name in ("discover", "revet", "list"):
        sub.add_parser(name)
    asyncio.run(_main(ap.parse_args()))


if __name__ == "__main__":
    main()
