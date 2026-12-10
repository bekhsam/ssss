"""Check production state without restarting services or transmitting orders."""

import argparse
import json
import math
import sqlite3
import subprocess
import time
from contextlib import closing

from deployment import config, quick_check, read_only, state_paths


def unit_status(unit):
    try:
        result = subprocess.run(
            ["systemctl", "--user", "is-active", unit],
            capture_output=True, text=True, timeout=3, check=False,
        )
        return result.stdout.strip() if result.stdout.strip() in {"active", "inactive", "failed", "activating", "deactivating"} else "indisponible"
    except (OSError, subprocess.TimeoutExpired):
        return "indisponible"


def database_health(state, now, max_age):
    report = {"integrity": False, "engine_alive": False, "feed_connected": False, "pending_orders": None}
    try:
        with closing(read_only(state.database)) as database:
            quick_check(database)
            report["integrity"] = True
            report["pending_orders"] = database.execute("SELECT COUNT(*) FROM pending").fetchone()[0]
            row = database.execute("SELECT updated_at, connected FROM runtime_health WHERE id=1").fetchone()
            if row:
                age = now - row[0]
                report["engine_alive"] = math.isfinite(age) and 0 <= age <= max_age
                report["feed_connected"] = report["engine_alive"] and row[1] == 1
    except (OSError, sqlite3.Error, TypeError, ValueError) as error:
        report["database_error"] = type(error).__name__
    return report


def backup_health(state, now, maximum):
    try:
        snapshots = [state.backup_dir / f"{state.mode}.db", *state.backup_dir.glob(f"{state.mode}-*.db")]
        age = min(now - path.stat().st_mtime for path in snapshots if path.is_file())
        return 0 <= age <= maximum
    except (OSError, ValueError):
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="format JSON")
    parser.add_argument("--require-reporter", action="store_true", help="le reporter doit aussi être actif")
    parser.add_argument("--heartbeat-max-age", type=int, default=45, help="âge maximal du heartbeat en secondes")
    parser.add_argument("--backup-max-age", type=int, default=900, help="âge maximal de la sauvegarde en secondes")
    arguments = parser.parse_args()
    if min(arguments.heartbeat_max_age, arguments.backup_max_age) <= 0:
        parser.error("les seuils doivent être positifs")

    state = state_paths(config())
    now = time.time()
    report = {"mode": state.mode, "motor_service": unit_status("sniper-v8.service")}
    if arguments.require_reporter:
        report["reporter_service"] = unit_status("sniper-v8-reporter.service")
    report.update(database_health(state, now, arguments.heartbeat_max_age))
    report["backup_fresh"] = backup_health(state, now, arguments.backup_max_age)
    report["healthy"] = (
        report["motor_service"] == "active"
        and (not arguments.require_reporter or report["reporter_service"] == "active")
        and report["integrity"]
        and report["engine_alive"]
        and report["feed_connected"]
        and report["backup_fresh"]
    )
    if arguments.json:
        print(json.dumps(report, sort_keys=True))
    else:
        for name, value in report.items():
            print(f"{name} = {value}")
    return 0 if report["healthy"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
