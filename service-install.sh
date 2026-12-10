#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
project_dir=$(pwd -P)
reporter_environment=

if (( EUID == 0 )); then
    printf '%s\n' "Lancez ce script avec le compte qui exécutera SNIPER, sans sudo." >&2
    exit 1
fi
if [[ ! "$project_dir" =~ ^/[a-zA-Z0-9_./\ -]+$ ]]; then
    printf '%s\n' "Le chemin du projet contient des caractères incompatibles avec les unités générées." >&2
    exit 1
fi
if [[ ! -x .venv/bin/python || ! -f .env || -L .env ]]; then
    printf '%s\n' "Exécutez bash install.sh avant d’installer les unités." >&2
    exit 1
fi
telegram_settings=$(.venv/bin/python - <<'PYFILE'
from pathlib import Path

from deployment import config

value = config().get("TG_ENV_PATH")
if value:
    print(Path(value).resolve(strict=True))
PYFILE
)
if [[ -n "$telegram_settings" ]]; then
    if [[ ! "$telegram_settings" =~ ^/[a-zA-Z0-9_./\ -]+$ ]]; then
        printf '%s\n' "Le chemin de la configuration Telegram est incompatible avec l’unité." >&2
        exit 1
    fi
    if [[ ! -f "$telegram_settings" || ! -O "$telegram_settings" || "$(stat -c %a -- "$telegram_settings")" != 600 ]]; then
        printf '%s\n' "La configuration Telegram séparée doit appartenir au compte et être privée (0600)." >&2
        exit 1
    fi
    reporter_environment="Environment=\"TG_ENV_PATH=$telegram_settings\""
fi
if ! systemctl --user show-environment >/dev/null; then
    printf '%s\n' "Le gestionnaire systemd utilisateur est inaccessible. Relancez depuis une session ouverte avec ce compte." >&2
    exit 1
fi

unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p -- "$unit_dir"
staging_dir=$(mktemp -d -- "$unit_dir/.sniper-v8.XXXXXXXX")
units=(sniper-v8.service sniper-v8-reporter.service)
attempted=()
published=NO
cleanup() {
    local unit
    if [[ "$published" == NO ]] && (( ${#attempted[@]} )); then
        for unit in "${attempted[@]}"; do
            if [[ -e "$staging_dir/previous/$unit" || -L "$staging_dir/previous/$unit" ]]; then
                mv -Tf -- "$staging_dir/previous/$unit" "$unit_dir/$unit" || true
            else
                rm -f -- "$unit_dir/$unit" || true
            fi
        done
        systemctl --user daemon-reload || true
    fi
    rm -rf -- "$staging_dir"
}
trap cleanup EXIT
mkdir -- "$staging_dir/previous"
for unit in "${units[@]}"; do
    if [[ -e "$unit_dir/$unit" || -L "$unit_dir/$unit" ]]; then
        cp -a -- "$unit_dir/$unit" "$staging_dir/previous/$unit"
    fi
done

write_unit() {
    local unit=$1 description=$2 entry_point=$3 environment=${4:-}
    cat > "$staging_dir/$unit" <<UNIT
[Unit]
Description=$description

[Service]
Type=simple
WorkingDirectory=$project_dir
ExecStart="$project_dir/.venv/bin/python" "$project_dir/$entry_point"
Environment=PYTHONUNBUFFERED=1
$environment
Restart=on-failure
RestartSec=5s
UMask=0077
NoNewPrivileges=yes
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=default.target
UNIT
}

write_unit sniper-v8.service 'SNIPER PRO V8 - moteur de trading' bot.py
write_unit sniper-v8-reporter.service 'SNIPER PRO V8 - publication Telegram' telegram_reporter.py "$reporter_environment"

for unit in "${units[@]}"; do
    attempted+=("$unit")
    mv -T -- "$staging_dir/$unit" "$unit_dir/$unit"
done
systemctl --user daemon-reload
published=YES

printf '%s\n' "Unités installées. Pour lancer le moteur, utilisez systemctl --user start sniper-v8.service."
printf '%s\n' "Pour lancer Telegram séparément, utilisez systemctl --user start sniper-v8-reporter.service."
