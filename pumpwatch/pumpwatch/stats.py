from __future__ import annotations

import statistics

from .db import Call, Db
from .milestones import UP_LEVELS


def summarize(calls: list[Call]) -> dict:
    priced = [c for c in calls if c.entry_price is not None and c.last_mult is not None]
    n = len(priced)
    out: dict = {"calls_posted": len(calls), "calls_priced": n}
    if not n:
        return out
    out["reached"] = {f"x{lv}": sum(1 for c in priced if c.best_mult >= lv) for lv in UP_LEVELS}
    out["reached_pct"] = {k: round(100 * v / n, 1) for k, v in out["reached"].items()}
    out["below_entry_pct"] = round(100 * sum(1 for c in priced if c.last_mult < 1) / n, 1)
    out["median_last_mult"] = round(statistics.median(c.last_mult for c in priced), 3)
    out["median_best_mult"] = round(statistics.median(c.best_mult for c in priced), 3)
    return out


def main() -> None:
    import json
    import os
    db = Db(os.environ.get("DB_PATH", "pumpwatch.db") or "pumpwatch.db")
    calls = db.all_calls()
    groups: dict[str, list] = {}
    for c in calls:
        groups.setdefault("posted" if not c.shadow else f"shadow_{c.source}", []).append(c)
    out = {"groups": {k: summarize(v) for k, v in sorted(groups.items())}}
    cr = db.creators()
    out["creators"] = {"bad": sum(1 for c in cr if c.label == "bad"), "good": sum(1 for c in cr if c.label == "good"),
                       "launches_blocked": sum(c.seen_launches for c in cr if c.label == "bad")}
    out["committee_decisions"] = [{"decision": d, "count": n, "tokens_in": ti, "tokens_out": to}
                                  for d, n, ti, to in db.decision_summary()]
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
