from __future__ import annotations

import statistics
from dataclasses import asdict, dataclass

from .config import WalletCfg
from .trades import Trade


@dataclass
class WalletScore:
    trades: int
    closed_tokens: int
    win_rate: float
    realized_sol: float
    invested_sol: float
    roi: float | None
    best_token_share: float | None   # best token's share of all positive realized PnL (one-hit-wonder check)
    span_days: float
    trades_per_day: float
    median_hold_s: float | None
    idle_days: float
    coverage: float                  # parsed SOL-vs-token trades / swap transactions seen
    orphan_sells: int                # sells with no matching buy in our window (history cut off or transfers in)
    truncated: bool                  # history window cut short: PnL covers only what we saw

    def as_dict(self) -> dict:
        return asdict(self)


def score_wallet(trades: list[Trade], swap_txs: int, now: float, truncated: bool = False) -> WalletScore:
    ts = sorted(trades, key=lambda t: t.ts)
    pos: dict[str, list[float]] = {}
    per: dict[str, dict] = {}
    orphan = 0
    for t in ts:
        p = pos.setdefault(t.mint, [0.0, 0.0])
        m = per.setdefault(t.mint, {"real": 0.0, "inv": 0.0, "first": None, "last_sell": None, "sold": False})
        if t.side == "buy":
            p[0] += t.tokens
            p[1] += t.sol
            m["first"] = t.ts if m["first"] is None else m["first"]
        else:
            if p[0] <= 1e-12 or t.tokens <= 0:
                orphan += 1
                continue
            sold = min(t.tokens, p[0])
            cost = p[1] / p[0] * sold            # average-cost method, SOL terms, fees ignored
            m["real"] += t.sol * sold / t.tokens - cost
            m["inv"] += cost
            m["sold"], m["last_sell"] = True, t.ts
            p[0] -= sold
            p[1] -= cost
    closed = [m for m in per.values() if m["sold"]]
    real = sum(m["real"] for m in closed)
    inv = sum(m["inv"] for m in closed)
    pos_total = sum(m["real"] for m in closed if m["real"] > 0)
    holds = [m["last_sell"] - m["first"] for m in closed if m["first"] is not None and m["last_sell"] >= m["first"]]
    span = (ts[-1].ts - ts[0].ts) / 86400 if ts else 0.0
    return WalletScore(
        trades=len(ts), closed_tokens=len(closed),
        win_rate=(sum(1 for m in closed if m["real"] > 0) / len(closed)) if closed else 0.0,
        realized_sol=real, invested_sol=inv, roi=(real / inv) if inv > 0 else None,
        best_token_share=(max(m["real"] for m in closed) / pos_total) if pos_total > 0 else None,
        span_days=span, trades_per_day=len(ts) / max(span, 1.0),
        median_hold_s=statistics.median(holds) if holds else None,
        idle_days=(now - ts[-1].ts) / 86400 if ts else float("inf"),
        coverage=(len(ts) / swap_txs) if swap_txs else 0.0, orphan_sells=orphan, truncated=truncated)


def vet(s: WalletScore, w: WalletCfg) -> list[str]:
    """Empty list = passes. All thresholds are uncalibrated starting points."""
    why: list[str] = []
    if s.closed_tokens < w.min_tokens:
        why.append(f"only {s.closed_tokens} closed tokens < {w.min_tokens}")
    if s.span_days < w.min_days:
        why.append(f"history {s.span_days:.0f}d < {w.min_days:g}d")
    if s.win_rate < w.min_win:
        why.append(f"win rate {s.win_rate:.0%} < {w.min_win:.0%}")
    if s.realized_sol < w.min_pnl_sol:
        why.append(f"realized {s.realized_sol:.1f} SOL < {w.min_pnl_sol:g}")
    if s.roi is None or s.roi < w.min_roi:
        why.append(f"ROI {'n/a' if s.roi is None else format(s.roi, '.0%')} < {w.min_roi:.0%}")
    if s.best_token_share is None or s.best_token_share > w.max_best_share:
        why.append("profit depends on one token (one-hit wonder)")
    if s.median_hold_s is None or s.median_hold_s < w.min_hold_s:
        why.append("holds too briefly: sniper/bot behaviour, not copyable")
    if s.trades_per_day > w.max_tpd:
        why.append(f"{s.trades_per_day:.0f} trades/day looks like a bot")
    if s.coverage < w.min_coverage:
        why.append(f"coverage {s.coverage:.0%} < {w.min_coverage:.0%}: too many swaps we can't price")
    if s.idle_days > w.max_idle_days:
        why.append(f"idle for {s.idle_days:.0f}d")
    return why
