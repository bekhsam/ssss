#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

if (( EUID == 0 )); then
    printf '%s\n' "Lancez l’installation avec le compte qui exécutera SNIPER." >&2
    exit 1
fi

if ! command -v python3 >/dev/null || ! python3 -c 'import venv, ensurepip' 2>/dev/null; then
    if [[ -r /etc/os-release ]] && (
        . /etc/os-release
        [[ "${ID:-}" == ubuntu && "${VERSION_ID:-}" == 24.04 ]]
    ); then
        sudo apt-get update
        sudo apt-get install -y python3 python3-venv
    else
        printf '%s\n' "Python 3 et son module venv sont nécessaires." >&2
        exit 1
    fi
fi

if ! python3 -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'; then
    printf '%s\n' "L’installation validée utilise Python 3.12." >&2
    exit 1
fi

python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check

if [[ ! -e .env && ! -L .env ]]; then
    ( set -o noclobber; cat .env.example > .env )
fi
if [[ ! -f .env || -L .env ]]; then
    printf '%s\n' ".env doit être un fichier ordinaire dans le dossier du projet." >&2
    exit 1
fi
chmod 600 -- .env

printf '%s\n' "Installation terminée. Configurez .env, puis lancez .venv/bin/python -m unittest discover -v."
printf '%s\n' "Pour installer les deux unités systemd, lancez bash service-install.sh."
