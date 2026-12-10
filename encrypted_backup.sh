#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# != 3 ]]; then
    echo "Usage: $0 SNAPSHOT_SQLITE DIRECTORY_EXTERNAL AGE_PUBLIC_RECIPIENT" >&2
    exit 2
fi
snapshot=$1
destination=$2
recipient=$3
[[ -f "$snapshot" && -d "$destination" && "$recipient" == age1* ]] || exit 2
command -v age >/dev/null
command -v python3 >/dev/null

python3 - "$snapshot" <<'PY'
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

source = Path(sys.argv[1]).resolve(strict=True)
with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as db:
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise SystemExit('SQLite snapshot failed integrity check')
PY

stamp=$(date -u +%F)
target="$destination/$(basename "$snapshot").$stamp.age"
temp=$(mktemp -- "$destination/.sniper-age.XXXXXXXX")
trap 'rm -f -- "$temp"' EXIT
age -r "$recipient" -o "$temp" "$snapshot"
mv -f -- "$temp" "$target"
