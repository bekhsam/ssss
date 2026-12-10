#!/usr/bin/env bash
set -euo pipefail
umask 077
if (( $# < 2 || $# > 3 )) || [[ ! "$2" =~ ^[0-9a-fA-F]{64}$ ]] || [[ -n "${3:-}" && "$3" != --stage-only ]]; then
    printf '%s\n' "Usage : bash update.sh ARCHIVE ZIP_SHA256 [--stage-only]" >&2
    exit 2
fi
if (( EUID == 0 )); then
    printf '%s\n' "Utilisez le compte dédié à SNIPER." >&2
    exit 1
fi
archive=$(realpath -e -- "$1")
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
old=$(pwd -P)
exec 9>.update.lock
flock -n 9
new=$(mktemp -d -- "$(dirname "$old")/sniper-release.XXXXXXXX")
published=NO
cleanup() {
    if [[ "$published" == NO ]]; then
        rm -rf -- "$new"
    fi
}
trap cleanup EXIT
install -m 600 -- "$archive" "$new/.candidate.zip"
checksum=$(sha256sum < "$new/.candidate.zip")
if [[ "${checksum%% *}" != "${2,,}" ]]; then
    printf '%s\n' "La somme SHA-256 ne correspond pas." >&2
    exit 1
fi

.venv/bin/python - "$new/.candidate.zip" "$new" <<'PY'
import sys
from pathlib import Path

from deployment import unpack_release

unpack_release(Path(sys.argv[1]), Path(sys.argv[2]))
PY
rm -- "$new/.candidate.zip"
(
    cd -- "$new"
    bash install.sh
    mv -T -- .env .env-test-sample
    env -i HOME="$HOME" PATH="$PATH" LANG=C.UTF-8 .venv/bin/python -m unittest discover -v
    rm -- .env-test-sample
)
.venv/bin/python - "$new" <<'PY'
import sys
from pathlib import Path

from deployment import preserve_config

preserve_config(Path(sys.argv[1]))
PY
(
    cd -- "$new"
    env -i HOME="$HOME" PATH="$PATH" LANG=C.UTF-8 .venv/bin/python preflight.py
)

if [[ "${3:-}" != --stage-only ]]; then
    systemctl --user show-environment >/dev/null
    for unit in sniper-v8.service sniper-v8-reporter.service; do
        load_state=$(systemctl --user show --property=LoadState --value "$unit")
        if [[ "$load_state" != not-found ]]; then
            systemctl --user stop "$unit"
        fi
    done
    .venv/bin/python - <<'PY'
from deployment import config, dated_snapshot, state_paths

state = state_paths(config())
if state.database.exists():
    print(f"Sauvegarde avant mise à jour : {dated_snapshot(state, state.backup_dir)}")
PY
    env -u TG_ENV_PATH bash "$new/service-install.sh"
fi
published=YES
printf 'Version préparée dans %s\n' "$new"
printf 'Retour à l’ancienne version avec bash "%s/service-install.sh"\n' "$old"
