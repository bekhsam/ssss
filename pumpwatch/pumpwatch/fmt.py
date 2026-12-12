from __future__ import annotations

import math


def n(x: float | None, d: int = 2) -> str:
    """French number: space thousands separator, comma decimal."""
    if x is None or not math.isfinite(x):
        return "n/d"
    return f"{x:,.{d}f}".replace(",", " ").replace(".", ",")


def usd(v: float | None) -> str:
    if v is None or not math.isfinite(v):
        return "n/d"
    a = abs(v)
    if a >= 1e9:
        return f"${n(v / 1e9, 1)}Md"
    if a >= 1e6:
        return f"${n(v / 1e6, 1)}M"
    if a >= 1e3:
        return f"${n(v / 1e3, 1)}K"
    return f"${n(v, 0)}"


def pct(x: float | None, d: int = 0, sign: bool = False) -> str:
    if x is None or not math.isfinite(x):
        return "n/d"
    s = f"{x:+,.{d}f}" if sign else f"{x:,.{d}f}"
    return s.replace(",", " ").replace(".", ",") + " %"


def price(p: float) -> str:
    s = f"{p:,.4f}" if p >= 0.01 else f"{p:.10f}".rstrip("0")
    return "$" + s.replace(",", " ").replace(".", ",")


def duration(seconds: float | None) -> str:
    if seconds is None or not math.isfinite(seconds):
        return "n/d"
    s = int(seconds)
    if s < 90:
        return f"{s} s"
    if s < 5400:
        return f"{round(s / 60)} min"
    if s < 172800:
        h, m = divmod(round(s / 60), 60)
        return f"{h} h {m:02d}"
    return f"{round(s / 86400)} j"
