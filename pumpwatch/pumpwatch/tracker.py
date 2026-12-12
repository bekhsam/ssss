from __future__ import annotations

import asyncio
import logging
import time

from . import media, milestones, telegram
from .config import Config
from .db import Call, Db
from .prices import Prices

log = logging.getLogger("tracker")
LOUD = {"x5", "x10", "x20", "x50", "x100"}  # only these notify subscribers; smaller updates are silent


async def _step(cfg: Config, db: Db, prices: Prices, tg: telegram.Telegram, c: Call) -> None:
    now = time.time()
    q = await prices.quote(c.mint)
    if q is None:
        if c.entry_price is None and now - c.posted_at > cfg.no_price_timeout_min * 60:
            db.close_call(c.id, "no_price")
            log.info("closed %s: no price source listed it", c.mint)
        return
    if c.entry_price is None:
        # Entry = first price we could see after posting. Later than the post, so the multiple is approximate.
        db.set_entry(c.id, q.price_usd, q.symbol)
        c.entry_price, c.entry_at, c.symbol = q.price_usd, now, q.symbol
    db.add_sample(c.id, q.price_usd)

    mult = milestones.multiple(c.entry_price, q.price_usd)
    best = max(c.best_mult, mult)
    events = milestones.new_events(c.entry_price, q.price_usd, c.hit)
    hit = c.hit | set(events)
    db.update_progress(c.id, hit, best, mult)

    if c.shadow:  # silent: measure only, never post
        if "-90%" in events:
            db.close_call(c.id, "rugged_or_dead")
        elif now - c.posted_at >= cfg.track_hours * 3600:
            db.close_call(c.id, "closed")
        return

    first = telegram.post_link(cfg.channel_username, c.msg_id)
    buttons = telegram.keyboard([("↩ Première annonce", first), ("📈 Graphique en direct", telegram.dex_link(c.mint))])
    symbol = c.symbol or q.symbol
    age_min = (now - (c.entry_at or now)) / 60

    if events:
        label = events[-1]
        silent = label not in LOUD
        samples = db.samples(c.id)
        if milestones.is_up(label):
            await tg.send_animation(media.make_milestone_gif(label, True), reply_to=c.msg_id, silent=silent)
        if len(samples) >= 2:
            png = media.make_chart_png(samples, c.entry_price, f"${symbol}", sorted(hit))
            await tg.send_photo(png, telegram.milestone_caption(symbol, c.mint, label, mult, c.entry_price,
                                                                q.price_usd, age_min, best), c.msg_id, buttons, silent)
        else:
            await tg.send(telegram.milestone_caption(symbol, c.mint, label, mult, c.entry_price,
                                                     q.price_usd, age_min, best), c.msg_id, buttons, silent)
        if label == "-90%":
            db.close_call(c.id, "rugged_or_dead")
            return

    if now - c.posted_at >= cfg.track_hours * 3600:
        await tg.send(telegram.final_caption(symbol, c.mint, best, mult, cfg.track_hours), c.msg_id, buttons,
                      silent=True)
        db.close_call(c.id, "closed")


async def run(cfg: Config, db: Db, prices: Prices, tg: telegram.Telegram) -> None:
    last_poll: dict[int, float] = {}
    while True:
        for c in db.open_calls():
            if c.shadow and time.time() - last_poll.get(c.id, 0.0) < cfg.shadow_poll_s:
                continue
            last_poll[c.id] = time.time()
            try:
                await _step(cfg, db, prices, tg, c)
            except Exception:
                log.exception("tracker step failed for %s", c.mint)
        await asyncio.sleep(cfg.poll_s)
