#!/usr/bin/env bash
set -euo pipefail
umask 077
if (( $# != 1 )); then
    printf '%s\n' "Usage : bash restore.sh SAUVEGARDE_SQLITE" >&2
    exit 2
fi
snapshot=$(realpath -e -- "$1")
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
exec .venv/bin/python - "$snapshot" <<'PY'
import sqlite3
import sys
from pathlib import Path

from deployment import config, restore, state_paths

try:
    state = state_paths(config())
    previous = restore(state, Path(sys.argv[1]))
except RuntimeError as error:
    raise SystemExit(f"Restauration impossible : {error}.") from None
except (OSError, sqlite3.Error, ValueError, TimeoutError) as error:
    raise SystemExit(f"Restauration impossible ({type(error).__name__}).") from None
print(f"Restauration terminée. Ancien état conservé dans {previous}.")
PY
