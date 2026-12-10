#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if (( $# > 1 )); then
    printf '%s\n' "Usage : bash backup.sh [DOSSIER]" >&2
    exit 2
fi
exec .venv/bin/python - "$@" <<'PY'
import sqlite3
import sys
from pathlib import Path

from deployment import config, dated_snapshot, state_paths

try:
    state = state_paths(config())
    directory = Path(sys.argv[1]) if len(sys.argv) > 1 else state.backup_dir
    output = dated_snapshot(state, directory)
except (OSError, sqlite3.Error, ValueError, TimeoutError) as error:
    raise SystemExit(f"Sauvegarde impossible ({type(error).__name__}).") from None
print(output)
PY
