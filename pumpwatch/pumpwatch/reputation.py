from __future__ import annotations

import asyncio
import logging

from .config import CreatorCfg
from .db import Creator, Db

log = logging.getLogger("reputation")


def classify(tokens: int, rugs: int, wins: int, cfg: CreatorCfg) -> str:
    """bad: at least bad_min_rugs rugs. good: enough measured tokens, no rug, most of them reached x2.
    Thresholds are uncalibrated starting points."""
    if rugs >= cfg.bad_min_rugs:
        return "bad"
    if tokens >= cfg.good_min_tokens and rugs == 0 and wins / tokens >= cfg.good_min_win_ratio:
        return "good"
    return "neutral"


def gate(rep: Creator | None, cfg: CreatorCfg) -> str | None:
    """'block' for blacklisted creators, 'alarm' for good ones (when enabled), else None."""
    if not cfg.enabled or rep is None:
        return None
    if rep.label == "bad":
        return "block"
    if rep.label == "good" and cfg.good_alarm:
        return "alarm"
    return None


def rebuild(db: Db, cfg: CreatorCfg) -> int:
    """Recompute labels from our own measured outcomes. Hand-set (pinned) labels are never touched."""
    changed = 0
    for addr, tokens, rugs, wins, best in db.creator_outcomes():
        label = classify(tokens, rugs, wins, cfg)
        prev = db.get_creator(addr)
        if prev and prev.pinned:
            continue
        if label == "neutral" and not prev:
            continue
        note = f"{tokens} tokens suivis, {wins} à x2+, {rugs} rug(s)"
        db.set_creator(addr, label, "outcomes", note, False, (tokens, rugs, wins, best))
        changed += 1
    return changed


def blacklist_reasons(reasons: list[str]) -> list[str]:
    """Dev-history reasons that justify a blacklist entry. A young wallet alone does not."""
    return [r for r in reasons if not r.startswith("wallet seen only")]


async def rebuild_loop(db: Db, cfg: CreatorCfg) -> None:
    while True:
        try:
            n = rebuild(db, cfg)
            if n:
                log.info("creator reputation rebuilt: %d updated", n)
        except Exception:
            log.exception("creator rebuild failed")
        await asyncio.sleep(cfg.rebuild_min * 60)
