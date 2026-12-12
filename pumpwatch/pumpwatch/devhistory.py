from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

from .config import Config
from .db import Db
from .prices import Prices
from .rpc import Rpc

WSOL = "So11111111111111111111111111111111111111112"
SIG_PAGE = 100


class DevHistoryError(Exception):
    pass


@dataclass
class DevHistory:
    scanned_txs: int            # recent transactions of the dev wallet actually inspected
    prior_launches: int         # pump.fun creates found among them, made by this wallet as fee payer
    sampled_mints: int          # prior launches whose mint we could resolve and look up
    dead_or_unlisted: int       # of those: no DexScreener listing or liquidity below the configured floor
    oldest_seen_age_h: float | None
    truncated: bool             # True when the wallet has more history than we looked at
    own_prior: int              # past calls of OURS (posted or shadow) by this wallet
    own_bad: int                # of those: closed as rugged/dead or last multiple <= 0.1

    def summary(self) -> str:
        age = "?" if self.oldest_seen_age_h is None else f"{self.oldest_seen_age_h:.0f}h"
        plus = "+" if self.truncated else ""
        return (f"{self.prior_launches} lancements précédents sur {self.scanned_txs} transactions, "
                f"{self.dead_or_unlisted}/{self.sampled_mints} morts ou non listés | "
                f"nos suivis : {self.own_bad}/{self.own_prior} mauvais | portefeuille vu depuis {age}{plus}")


def parse_prior_launch(tx: Any, program_id: str, creator: str) -> tuple[bool, str | None]:
    """(is_launch, mint). Log text and account order are recalled, not verified: check on a real tx."""
    if not tx or (tx.get("meta") or {}).get("err"):
        return False, None
    keys = tx["transaction"]["message"]["accountKeys"]
    if not keys or keys[0].get("pubkey") != creator:
        return False, None
    logs = (tx.get("meta") or {}).get("logMessages") or []
    if not any(l.startswith("Program log: Instruction: Create") for l in logs):
        return False, None
    if not any(l.startswith(f"Program {program_id} invoke") for l in logs):
        return False, None
    mints = {b["mint"] for b in ((tx["meta"].get("postTokenBalances")) or [])} - {WSOL}
    return True, (next(iter(mints)) if len(mints) == 1 else None)


async def analyze(rpc: Rpc, prices: Prices, db: Db, cfg: Config, creator: str,
                  current_sig: str, current_mint: str) -> DevHistory:
    sigs = await rpc.call("getSignaturesForAddress", [creator, {"limit": SIG_PAGE, "commitment": "confirmed"}])
    times = [s["blockTime"] for s in sigs if s.get("blockTime")]
    age_h = (time.time() - min(times)) / 3600 if times else None
    todo = [s["signature"] for s in sigs if not s.get("err") and s["signature"] != current_sig][:cfg.dev_max_tx]

    async def fetch(sig: str):
        return await rpc.call("getTransaction", [sig, {"encoding": "jsonParsed", "commitment": "confirmed",
                                                       "maxSupportedTransactionVersion": 0}])

    results = await asyncio.gather(*(fetch(sg) for sg in todo), return_exceptions=True)
    failed = sum(1 for r in results if isinstance(r, Exception))
    if todo and failed * 2 > len(todo):
        raise DevHistoryError(f"{failed}/{len(todo)} transaction reads failed")  # partial read = failure
    launches = [parse_prior_launch(r, cfg.program_id, creator) for r in results if not isinstance(r, Exception)]
    mints = list(dict.fromkeys(m for ok, m in launches if ok and m and m != current_mint))[:cfg.dev_max_prior_mints]

    snaps = await asyncio.gather(*(prices.snapshot(m) for m in mints))
    dead = sum(1 for s in snaps if s is None or (s.get("liquidity_usd") or 0) < cfg.dev_dead_liq_usd)

    own = db.creator_history(creator, current_mint)
    own_bad = sum(1 for _, st, lm in own if st == "rugged_or_dead" or (lm is not None and lm <= 0.1))
    return DevHistory(len(todo) - failed, sum(1 for ok, _ in launches if ok), len(mints), dead, age_h,
                      len(sigs) >= SIG_PAGE or len(sigs) > cfg.dev_max_tx, len(own), own_bad)


def evaluate(d: DevHistory, cfg: Config) -> list[str]:
    why: list[str] = []
    if d.own_bad > 0:
        why.append(f"dev rugged/died on {d.own_bad} past call(s) we tracked")
    if d.prior_launches > cfg.max_prior_launches:
        why.append(f"serial launcher: {d.prior_launches} launches > {cfg.max_prior_launches}")
    if d.sampled_mints >= cfg.min_dead_sample and d.dead_or_unlisted / d.sampled_mints >= cfg.max_dead_ratio:
        why.append(f"{d.dead_or_unlisted}/{d.sampled_mints} prior launches dead or unlisted")
    if cfg.min_wallet_age_h > 0 and d.oldest_seen_age_h is not None and d.oldest_seen_age_h < cfg.min_wallet_age_h:
        why.append(f"wallet seen only {d.oldest_seen_age_h:.0f}h")
    return why
