from __future__ import annotations

import asyncio
import logging
import time

from . import telegram
from .config import Config
from .db import Db, Wallet
from .helius import Helius
from .prices import Prices
from .rpc import Rpc
from .trades import parse_swap
from .wallets import vet_wallet

log = logging.getLogger("walletwatch")


async def check_wallet(cfg: Config, db: Db, rpc: Rpc, helius: Helius, prices: Prices,
                       tg: telegram.Telegram, w: Wallet) -> None:
    wc = cfg.wallet
    opts: dict = {"limit": 20, "commitment": "confirmed"}
    if w.last_sig:
        opts["until"] = w.last_sig
    else:
        opts["limit"] = 1
    sigs = await rpc.call("getSignaturesForAddress", [w.address, opts])
    if not sigs:
        return
    db.set_last_sig(w.address, sigs[0]["signature"])
    if not w.last_sig:
        return  # first sight: baseline only, no alerts for old activity
    if len(sigs) >= 20:
        log.warning("wallet %s very active: may have missed older trades between polls", w.address)
    new = [s["signature"] for s in reversed(sigs) if not s.get("err")]
    if not new:
        return
    for tx in sorted(await helius.parse(new), key=lambda t: t.get("timestamp", 0)):
        t = parse_swap(tx, w.address)
        if not t or t.sol < wc.min_alert_sol:
            continue
        if db.recent_alert(w.address, t.mint, t.side, time.time() - wc.cooldown_s):
            continue
        snap = await prices.snapshot(t.mint)
        text = telegram.wallet_alert_text(w.tier or "smart", t, w.address, w.stats, w.balance_sol, snap, w.vetted_at)
        buttons = telegram.keyboard([("📈 Graphique", telegram.dex_link(t.mint)),
                                     ("🔎 Transaction", f"https://solscan.io/tx/{t.sig}")])
        msg_id = await tg.send(text, buttons=buttons)
        db.add_wallet_alert(w.address, t.mint, t.side, t.sol, (snap or {}).get("price_usd"), msg_id)


async def run(cfg: Config, db: Db, rpc: Rpc, helius: Helius, prices: Prices, tg: telegram.Telegram) -> None:
    wc = cfg.wallet
    while True:
        wallets = db.wallets("active")[:wc.watch_max]
        results = await asyncio.gather(*(check_wallet(cfg, db, rpc, helius, prices, tg, w) for w in wallets),
                                       return_exceptions=True)
        for w, r in zip(wallets, results):
            if isinstance(r, Exception):
                log.warning("check failed for %s: %s", w.address, type(r).__name__)
        # Re-vet a couple of stale wallets per cycle; a wallet that stops qualifying is dropped, not alerted.
        for w in db.wallets_due(time.time() - wc.revet_h * 3600)[:2]:
            try:
                _, why = await vet_wallet(helius, rpc, db, wc, w.address, w.source or "manual")
                if why:
                    log.info("dropped %s: %s", w.address, "; ".join(why))
            except Exception as e:
                log.warning("revet failed for %s: %s", w.address, type(e).__name__)
        await asyncio.sleep(wc.poll_s)
