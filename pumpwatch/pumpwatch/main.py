from __future__ import annotations

import asyncio
import logging

import json
import random
from dataclasses import asdict

from . import checks, committee as cmt, config, devhistory, reputation, scanner, telegram, tracker, walletwatch
from .helius import Helius
from .budget import Budget
from .llm import Claude
from .db import Db
from .prices import Prices
from .rpc import Rpc

log = logging.getLogger("main")


def reject_source(d: cmt.Decision) -> str:
    if "skipped" in d.downgrades:
        return "budget_skip"
    if "fail-closed on error" in d.downgrades:
        return "committee_error"
    return "committee"


def track_shadow(cfg, db: Db, launch, source: str, reason: str) -> None:
    if not cfg.shadow_enabled or db.count_open_shadow() >= cfg.shadow_max_open:
        return
    db.add_call(launch.mint, launch.creator, 0, shadow=True, source=source, reason=reason[:300])


async def evaluate(cfg, committee: cmt.Committee | None, budget: Budget, prices: Prices, db: Db,
                   launch, m: checks.Metrics):
    """Returns the committee Decision, or None when the committee is disabled. Runs WATCH once more."""
    if committee is None:
        return None
    decision = None
    for attempt in (1, 2):
        if not budget.allow():
            log.warning("committee budget exhausted, skipping %s", launch.mint)
            return cmt.Decision("REJECT", 0, [], [], "budget exhausted", ["skipped"])
        budget.start_run()
        snap = await prices.snapshot(launch.mint)
        ev = {"mint": launch.mint, "metrics": asdict(m), "market": {k: v for k, v in (snap or {}).items()
              if k not in ("name", "symbol", "websites", "socials")},
              "token": {k: (snap or {}).get(k) for k in ("name", "symbol", "websites", "socials")}}
        decision = await committee.run(ev)
        budget.charge(decision.tokens_in + decision.tokens_out)
        db.add_decision(launch.mint, attempt, decision.decision, decision.confidence, decision.tokens_in,
                        decision.tokens_out, json.dumps(decision.transcript, ensure_ascii=False))
        log.info("committee %s attempt %d: %s (%d) %s", launch.mint, attempt, decision.decision,
                 decision.confidence, decision.downgrades)
        if decision.decision != "WATCH" or attempt == 2:
            break
        await asyncio.sleep(cfg.watch_recheck_s)
    return decision


async def handle(sig: str, cfg, rpc: Rpc, tg: telegram.Telegram, db: Db, seen: set[str],
                 committee: cmt.Committee | None, budget: Budget, prices: Prices) -> None:
    try:
        launch = await scanner.resolve_launch(rpc, cfg, sig)
        if not launch or launch.mint in seen:
            return
        seen.add(launch.mint)
        rep = db.get_creator(launch.creator) if cfg.creator.enabled else None
        action = reputation.gate(rep, cfg.creator)
        if action == "block":
            db.touch_creator(launch.creator)
            log.info("blocked %s: creator %s is blacklisted", launch.mint, launch.creator)
            return
        if action == "alarm":
            db.touch_creator(launch.creator)
            await tg.send(telegram.good_creator_alarm_text(launch.mint, launch.creator, rep))
        await asyncio.sleep(cfg.initial_delay_s)
        m = await checks.gather(rpc, launch.mint, launch.creator, launch.slot, launch.signature)
        extra: list[str] = []
        if cfg.dev_history_enabled:
            try:
                dh = await devhistory.analyze(rpc, prices, db, cfg, launch.creator, launch.signature, launch.mint)
                m.dev_history, m.dev_detail = dh.summary(), asdict(dh)
                extra = devhistory.evaluate(dh, cfg)
            except Exception as e:
                log.warning("dev history failed for %s: %r", launch.mint, e)
                m.dev_history = f"check failed ({type(e).__name__})"
                if cfg.dev_history_required:
                    extra = ["dev history check failed"]
        v = checks.evaluate(m, cfg)
        v.reasons += extra
        bl = reputation.blacklist_reasons(extra)
        if cfg.creator.enabled and cfg.creator.auto_blacklist_onchain and bl:
            db.set_creator(launch.creator, "bad", "onchain", "; ".join(bl)[:300], False)
        v.passed = not v.reasons
        if not v.passed:
            log.info("reject %s: %s", launch.mint, "; ".join(v.reasons))
            if random.random() < cfg.shadow_filter_sample:
                track_shadow(cfg, db, launch, "filters", "; ".join(v.reasons))
            return
        decision = await evaluate(cfg, committee, budget, prices, db, launch, m)
        if decision is not None and decision.decision != "GO":
            log.info("not posting %s: committee %s", launch.mint, decision.decision)
            track_shadow(cfg, db, launch, reject_source(decision),
                         f"{decision.decision}: {decision.summary}")
            return
        snap = await prices.snapshot(launch.mint)
        msg_id = await tg.send(telegram.alert_text(launch.mint, launch.creator, m, decision, snap, rep),
                               buttons=telegram.keyboard([("📈 Graphique en direct", telegram.dex_link(launch.mint))]))
        db.add_call(launch.mint, launch.creator, msg_id)
        await asyncio.sleep(cfg.recheck_delay_s)
        m2 = await checks.gather(rpc, launch.mint, launch.creator, launch.slot, launch.signature)
        v2 = checks.evaluate(m2, cfg)
        notes = list(v2.reasons)
        if m2.dev_pct < m.dev_pct - 0.5:
            notes.append(f"dev balance dropped {m.dev_pct:.1f}% -> {m2.dev_pct:.1f}%")
        await tg.send(telegram.update_text(launch.mint, v2.passed and len(notes) == len(v2.reasons), notes),
                      reply_to=msg_id, silent=True)
    except Exception:
        log.exception("handler failed for %s", sig)


async def run() -> None:
    cfg = config.load()
    rpc, tg = Rpc(cfg.rpc_http, cfg.rpc_concurrency), telegram.Telegram(cfg.bot_token, cfg.chat_id)
    db, prices = Db(cfg.db_path), Prices()
    llm = Claude(cfg.anthropic_api_key) if cfg.committee_enabled else None
    committee = (cmt.Committee(llm, cfg.analyst_model, cfg.chief_model, cfg.committee_rounds, cfg.min_confidence)
                 if llm else None)
    budget = Budget(cfg.committee_max_per_hour, cfg.daily_token_budget)
    q: asyncio.Queue[str] = asyncio.Queue()
    seen: set[str] = set()
    tasks: set[asyncio.Task] = set()
    producer = asyncio.create_task(scanner.stream_creates(cfg, q))
    track = asyncio.create_task(tracker.run(cfg, db, prices, tg))
    reptask = asyncio.create_task(reputation.rebuild_loop(db, cfg.creator)) if cfg.creator.enabled else None
    helius = wtg = wtask = None
    if cfg.wallet.enabled and cfg.wallet.helius_key:
        helius = Helius(cfg.wallet.helius_key)
        wtg = tg if cfg.wallet.chat_id == cfg.chat_id else telegram.Telegram(cfg.bot_token, cfg.wallet.chat_id)
        wtask = asyncio.create_task(walletwatch.run(cfg, db, rpc, helius, prices, wtg))
    elif cfg.wallet.enabled:
        log.warning("wallet alerts disabled: no Helius key found")
    try:
        while True:
            sig = await q.get()
            t = asyncio.create_task(handle(sig, cfg, rpc, tg, db, seen, committee, budget, prices))
            tasks.add(t)
            t.add_done_callback(tasks.discard)
    finally:
        producer.cancel()
        track.cancel()
        if reptask:
            reptask.cancel()
        if wtask:
            wtask.cancel()
        for t in tasks:
            t.cancel()
        await rpc.aclose()
        await tg.aclose()
        await prices.aclose()
        if helius:
            await helius.aclose()
        if wtg is not None and wtg is not tg:
            await wtg.aclose()
        if llm:
            await llm.aclose()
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
