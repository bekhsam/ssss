from __future__ import annotations

from dataclasses import dataclass
from typing import Any

WSOL = "So11111111111111111111111111111111111111112"
LAMPORTS = 1e9


@dataclass(frozen=True)
class Trade:
    ts: int
    sig: str
    mint: str
    side: str      # "buy" or "sell", always against SOL
    sol: float
    tokens: float


def _ui(x: dict) -> float:
    r = x["rawTokenAmount"]
    return int(r["tokenAmount"]) / 10 ** int(r["decimals"])


def parse_swap(tx: Any, wallet: str) -> Trade | None:
    """One SOL-vs-token swap by `wallet`, or None. The `events.swap` layout is recalled from Helius' Enhanced
    Transactions docs and NOT verified on a live response: run one real swap through it before trusting stats.
    Token-to-token swaps (e.g. via USDC) and multi-leg routes return None and show up as lower coverage."""
    try:
        ev = (tx.get("events") or {}).get("swap")
        if not ev:
            return None
        n_in, n_out = ev.get("nativeInput"), ev.get("nativeOutput")
        t_in = [x for x in ev.get("tokenInputs") or [] if x.get("userAccount") == wallet]
        t_out = [x for x in ev.get("tokenOutputs") or [] if x.get("userAccount") == wallet]
        spent = (int(n_in["amount"]) / LAMPORTS if n_in and n_in.get("account") == wallet else 0.0) \
            + sum(_ui(x) for x in t_in if x["mint"] == WSOL)
        got = (int(n_out["amount"]) / LAMPORTS if n_out and n_out.get("account") == wallet else 0.0) \
            + sum(_ui(x) for x in t_out if x["mint"] == WSOL)
        o_in = [x for x in t_in if x["mint"] != WSOL]
        o_out = [x for x in t_out if x["mint"] != WSOL]
        ts, sig = int(tx["timestamp"]), str(tx["signature"])
        if spent > 0 and got == 0 and len(o_out) == 1 and not o_in:
            return Trade(ts, sig, o_out[0]["mint"], "buy", spent, _ui(o_out[0]))
        if got > 0 and spent == 0 and len(o_in) == 1 and not o_out:
            return Trade(ts, sig, o_in[0]["mint"], "sell", got, _ui(o_in[0]))
    except (KeyError, TypeError, ValueError):
        return None
    return None
