#!/usr/bin/env bash
# Installe Wan 2.2 (dépôt officiel) + poids TI2V-5B. Usage: install_wan.sh [5b|a14b|all]
set -euo pipefail
WAN_HOME="${WAN_HOME:-$HOME/Wan2.2}"
WHICH="${1:-5b}"
command -v nvidia-smi >/dev/null || { echo "Aucun GPU NVIDIA détecté (nvidia-smi absent)." >&2; exit 1; }
[ -d "$WAN_HOME/.git" ] || git clone https://github.com/Wan-Video/Wan2.2.git "$WAN_HOME"
cd "$WAN_HOME"
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install "torch>=2.4.0" torchvision torchaudio
grep -v '^flash_attn' requirements.txt > /tmp/wan_req_noflash.txt
pip install -r /tmp/wan_req_noflash.txt
pip install flash_attn --no-build-isolation || { echo "ERREUR: flash_attn requis par le code officiel (wan/modules/model.py appelle flash_attention sans repli)." >&2; exit 1; }
pip install "huggingface_hub[cli]"
dl() { huggingface-cli download "Wan-AI/$1" --local-dir "$WAN_HOME/$1"; }
case "$WHICH" in
  5b)   dl Wan2.2-TI2V-5B ;;
  a14b) dl Wan2.2-T2V-A14B; dl Wan2.2-I2V-A14B ;;
  all)  dl Wan2.2-TI2V-5B; dl Wan2.2-T2V-A14B; dl Wan2.2-I2V-A14B ;;
  *) echo "argument: 5b|a14b|all" >&2; exit 1 ;;
esac
echo "OK. export WAN_HOME=$WAN_HOME puis activez $WAN_HOME/.venv avant wan_generate.py"
