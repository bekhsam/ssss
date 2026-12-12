from __future__ import annotations

import asyncio
import logging

from . import checks, config, scanner, telegram
from .rpc import Rpc

log = logging.getLogger("main")


async def handle(sig: str, cfg, rpc: Rpc, tg: telegram.Telegram, seen: set[str]) -> None:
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
        await tg.send(telegram.alert_text(launch.mint, launch.creator, m))
        await asyncio.sleep(cfg.recheck_delay_s)
        m2 = await checks.gather(rpc, launch.mint, launch.creator, launch.slot, launch.signature)
        v2 = checks.evaluate(m2, cfg)
        notes = list(v2.reasons)
        if m2.dev_pct < m.dev_pct - 0.5:
            notes.append(f"dev balance dropped {m.dev_pct:.1f}% -> {m2.dev_pct:.1f}%")
        await tg.send(telegram.update_text(launch.mint, v2.passed and len(notes) == len(v2.reasons), notes))
    except Exception:
        log.exception("handler failed for %s", sig)


async def run() -> None:
    cfg = config.load()
    rpc, tg = Rpc(cfg.rpc_http, cfg.rpc_concurrency), telegram.Telegram(cfg.bot_token, cfg.chat_id)
    q: asyncio.Queue[str] = asyncio.Queue()
    seen: set[str] = set()
    tasks: set[asyncio.Task] = set()
    producer = asyncio.create_task(scanner.stream_creates(cfg, q))
    try:
        while True:
            sig = await q.get()
            t = asyncio.create_task(handle(sig, cfg, rpc, tg, seen))
            tasks.add(t)
            t.add_done_callback(tasks.discard)
    finally:
        producer.cancel()
        for t in tasks:
            t.cancel()
        await rpc.aclose()
        await tg.aclose()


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
