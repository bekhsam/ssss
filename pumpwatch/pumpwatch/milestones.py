from __future__ import annotations

import math

UP_LEVELS = (2, 3, 5, 10, 20, 50, 100)
DOWN_LEVELS = ((0.7, "-30%"), (0.5, "-50%"), (0.1, "-90%"))


def multiple(entry: float, price: float) -> float:
    if not (math.isfinite(entry) and math.isfinite(price)) or entry <= 0 or price <= 0:
        raise ValueError("entry and price must be finite and positive")
    return price / entry


def new_events(entry: float, price: float, hit: set[str]) -> list[str]:
    """Labels newly crossed since `hit`, ordered low to high for ups, then downs."""
    m = multiple(entry, price)
    out = [f"x{lv}" for lv in UP_LEVELS if m >= lv and f"x{lv}" not in hit]
    out += [lab for thr, lab in DOWN_LEVELS if m <= thr and lab not in hit]
    return out


def is_up(label: str) -> bool:
    return label.startswith("x")
