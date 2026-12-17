"""Creator ledger CLI: python -m pumpwatch.creators bad|good|neutral <adresse> [--note ...] | show <adresse> | list | rebuild"""
from __future__ import annotations

import argparse
import os

from .config import load_creator_cfg, load_dotenv
from .db import Db
from .reputation import rebuild


def main() -> None:
    load_dotenv()
    ap = argparse.ArgumentParser(prog="pumpwatch.creators")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for lab in ("bad", "good", "neutral"):
        p = sub.add_parser(lab)
        p.add_argument("address")
        p.add_argument("--note", default=None)
    sub.add_parser("show").add_argument("address")
    sub.add_parser("list")
    sub.add_parser("rebuild")
    a = ap.parse_args()
    db = Db(os.environ.get("DB_PATH", "pumpwatch.db") or "pumpwatch.db")
    if a.cmd in ("bad", "good", "neutral"):
        db.set_creator(a.address, a.cmd, "manual", a.note, True)
        print(f"{a.address} -> {a.cmd} (fixé à la main, les règles automatiques n'y toucheront pas)")
    elif a.cmd == "show":
        c = db.get_creator(a.address)
        print(c if c else "inconnu (neutre, jamais vu ou jamais classé)")
    elif a.cmd == "list":
        for c in db.creators():
            print(f"{c.label:8} {c.address} tokens={c.tokens} rugs={c.rugs} x2+={c.wins} "
                  f"bloqués={c.seen_launches} [{c.source}{', manuel' if c.pinned else ''}] {c.note or ''}")
    else:
        print("mis à jour:", rebuild(db, load_creator_cfg()))


if __name__ == "__main__":
    main()
