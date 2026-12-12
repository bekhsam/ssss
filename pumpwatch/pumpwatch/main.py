from __future__ import annotations

import asyncio
import logging

from . import checks, config, scanner, telegram, tracker
from .db import Db
from .prices import Prices
from .rpc import Rpc

log = logging.getLogger("main")


async def handle(sig: str, cfg, rpc: Rpc, tg: telegram.Telegram, db: Db, seen: set[str]) -> None:
    try:
        launch = await scanner.resolve_launch(rpc, cfg, sig)
        if not launch or launch.mint in seen:
            return
        seen.add(launch.mint)
        await asyncio.sleep(cfg.initial_delay_s)
        m = await checks.gather(rpc, launch.mint, launch.creator, launch.slot, launch.signature)
        v = checks.evaluate(m, cfg)
        if not v.passed:
            log.info("reject %s: %s", launch.mint, "; ".join(v.reasons))
            return
        msg_id = await tg.send(telegram.alert_text(launch.mint, launch.creator, m),
                               buttons=telegram.keyboard([("📈 Live chart", telegram.dex_link(launch.mint))]))
        db.add_call(launch.mint, launch.creator, msg_id)
        await asyncio.sleep(cfg.recheck_delay_s)
        m2 = await checks.gather(rpc, launch.mint, launch.creator, launch.slot, launch.signature)
        v2 = checks.evaluate(m2, cfg)
        notes = list(v2.reasons)
        if m2.dev_pct < m.dev_pct - 0.5:
            notes.append(f"dev balance dropped {m.dev_pct:.1f}% -> {m2.dev_pct:.1f}%")
        await tg.send(telegram.update_text(launch.mint, v2.passed and len(notes) == len(v2.reasons), notes),
                      reply_to=msg_id)
    except Exception:
        log.exception("handler failed for %s", sig)


async def run() -> None:
    cfg = config.load()
    rpc, tg = Rpc(cfg.rpc_http, cfg.rpc_concurrency), telegram.Telegram(cfg.bot_token, cfg.chat_id)
    db, prices = Db(cfg.db_path), Prices()
    q: asyncio.Queue[str] = asyncio.Queue()
    seen: set[str] = set()
    tasks: set[asyncio.Task] = set()
    producer = asyncio.create_task(scanner.stream_creates(cfg, q))
    track = asyncio.create_task(tracker.run(cfg, db, prices, tg))
    try:
        while True:
            sig = await q.get()
            t = asyncio.create_task(handle(sig, cfg, rpc, tg, db, seen))
            tasks.add(t)
            t.add_done_callback(tasks.discard)
    finally:
        producer.cancel()
        track.cancel()
        for t in tasks:
            t.cancel()
        await rpc.aclose()
        await tg.aclose()
        await prices.aclose()
        db.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    try:
        asyncio.run(run())
    except config.ConfigError as e:
        raise SystemExit(f"config: {e}")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
