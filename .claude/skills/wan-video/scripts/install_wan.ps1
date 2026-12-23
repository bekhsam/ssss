# Installe Wan 2.2 sous Windows. Usage: install_wan.ps1 [-Which 5b|a14b|all]
param([ValidateSet("5b","a14b","all")][string]$Which = "5b")
$ErrorActionPreference = "Stop"
$WanHome = if ($env:WAN_HOME) { $env:WAN_HOME } else { Join-Path $HOME "Wan2.2" }
if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) { throw "Aucun GPU NVIDIA détecté." }
if (-not (Test-Path "$WanHome\.git")) { git clone https://github.com/Wan-Video/Wan2.2.git $WanHome }
Set-Location $WanHome
python -m venv .venv
. .\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install "torch>=2.4.0" torchvision torchaudio --index-url https://download.pytorch.org/whl/cu124
Get-Content requirements.txt | Where-Object { $_ -notmatch '^flash_attn' } | Set-Content "$env:TEMP\wan_req.txt"
pip install -r "$env:TEMP\wan_req.txt"
pip install flash_attn --no-build-isolation
if ($LASTEXITCODE -ne 0) { Write-Warning "flash_attn a échoué. Il est OBLIGATOIRE pour le code officiel (pas de repli). Options: wheel précompilée correspondant à votre torch/CUDA/Python, WSL2 + install_wan.sh, ou ComfyUI (workflow Wan 2.2 natif)." }
pip install "huggingface_hub[cli]"
function Dl($m) { huggingface-cli download "Wan-AI/$m" --local-dir "$WanHome\$m" }
switch ($Which) {
  "5b"   { Dl "Wan2.2-TI2V-5B" }
  "a14b" { Dl "Wan2.2-T2V-A14B"; Dl "Wan2.2-I2V-A14B" }
  "all"  { Dl "Wan2.2-TI2V-5B"; Dl "Wan2.2-T2V-A14B"; Dl "Wan2.2-I2V-A14B" }
}
Write-Host "OK. `$env:WAN_HOME='$WanHome' puis activez .venv avant wan_generate.py"
