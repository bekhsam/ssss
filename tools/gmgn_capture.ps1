<#
.SYNOPSIS
  Capture automatique de l'API du classement des wallets GMGN avec reverse-api-engineer (rae).

.DESCRIPTION
  1. Vérifie les prérequis (Node >= 20.19, Chrome >= 146, rae, authentification du modèle).
  2. Installe rae si absent (avec confirmation).
  3. Lance la vérification à blanc (--dry-run) et s'arrête sur toute erreur.
  4. Lance la capture en arrière-plan (--json-stream), affiche la progression, applique un délai max.
  5. Analyse le résultat, affiche statut / coût / avertissements, copie le client généré
     dans .\gmgn_client\<run_id>\ (sans fichier HAR, qui contient tes cookies).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\tools\gmgn_capture.ps1
  powershell -ExecutionPolicy Bypass -File .\tools\gmgn_capture.ps1 -MaxCost 2 -Model claude-opus-5-5
  powershell -ExecutionPolicy Bypass -File .\tools\gmgn_capture.ps1 -DryRunOnly
#>
[CmdletBinding()]
param(
    [string]$Url = "https://gmgn.ai/?chain=sol",
    [string]$Prompt = "Fetch the Solana wallet leaderboard (smart money / top traders) with wallet address, realized PnL, unrealized PnL, win rate, number of buys and sells, 7d and 30d PnL, last active time, and any wallet tags. Support switching the period (1d/7d/30d), sorting, and pagination if available.",
    [double]$MaxCost = 1.0,
    [string]$Model = "",
    [int]$TimeoutMinutes = 30,
    [string]$OutDir = (Join-Path (Get-Location) "gmgn_client"),
    [switch]$FromGit,       # installe rae depuis le commit audité (inclut --max-cost) au lieu de PyPI
    [switch]$Headless,      # Chrome séparé sans tes cookies : Cloudflare risque de bloquer
    [switch]$DryRunOnly,
    [switch]$Yes,           # répond oui aux confirmations (installation, Chrome ouvert)
    [switch]$AllowNoCostCap # autorise un run sans --max-cost (version de rae qui ne le supporte pas)
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RaeGitSpec = "git+https://github.com/kalil0321/reverse-api-engineer@db43783df40e385e4d813d2446ce2d1314b3b4f7"
$MinNode    = [version]"20.19.0"
$MinChrome  = 146

function Write-Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "  [OK]   $msg" -ForegroundColor Green }
function Write-Warn2($msg){ Write-Host "  [WARN] $msg" -ForegroundColor Yellow }
function Fail($msg)       { Write-Host "  [FAIL] $msg" -ForegroundColor Red; exit 1 }

function Confirm-Action($question) {
    if ($Yes) { return $true }
    $a = Read-Host "$question [o/N]"
    return ($a -match '^(o|oui|y|yes)$')
}

function Get-ChromeVersion {
    $keys = @("HKCU:\Software\Google\Chrome\BLBeacon", "HKLM:\Software\Google\Chrome\BLBeacon",
              "HKLM:\Software\WOW6432Node\Google\Chrome\BLBeacon")
    foreach ($k in $keys) {
        $v = (Get-ItemProperty -Path $k -Name version -ErrorAction SilentlyContinue).version
        if ($v) { return $v }
    }
    $paths = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
               "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
               "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe")
    foreach ($p in $paths) {
        if ($p -and (Test-Path $p)) { return (Get-Item $p).VersionInfo.ProductVersion }
    }
    return $null
}

function Quote-Arg([string]$s) {
    # Quoting compatible Windows PowerShell 5.1 / CommandLineToArgvW
    if ($s -notmatch '[\s"]') { return $s }
    return '"' + ($s -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
}

function Read-JsonLines([string]$path) {
    if (-not (Test-Path $path)) { return @() }
    $out = @()
    foreach ($line in [System.IO.File]::ReadAllLines($path)) {
        if ($line.Trim().StartsWith("{")) {
            try { $out += ($line | ConvertFrom-Json) } catch { }
        }
    }
    return $out
}

# ---------------------------------------------------------------- 1. Prérequis
Write-Step "Vérification des prérequis"

$node = Get-Command node -ErrorAction SilentlyContinue
if (-not $node) { Fail "Node.js introuvable. Installe Node.js LTS >= $MinNode (https://nodejs.org) puis relance." }
$nodeVer = [version]((& node --version).Trim().TrimStart('v'))
if ($nodeVer -lt $MinNode) { Fail "Node.js $nodeVer trop ancien (minimum $MinNode)." }
Write-Ok "Node.js $nodeVer"

if (-not $Headless) {
    $chromeVer = Get-ChromeVersion
    if (-not $chromeVer) { Fail "Google Chrome introuvable. Installe-le ou relance avec -Headless (moins fiable face à Cloudflare)." }
    $chromeMajor = [int]($chromeVer.Split('.')[0])
    if ($chromeMajor -lt $MinChrome) { Fail "Chrome $chromeVer trop ancien (minimum $MinChrome). Mets-le à jour via chrome://settings/help." }
    Write-Ok "Chrome $chromeVer"
    if (-not (Get-Process chrome -ErrorAction SilentlyContinue)) {
        Write-Warn2 "Chrome n'est pas ouvert. Ouvre-le et active 'Enable auto-connect' dans chrome://inspect/#remote-debugging."
        if (-not (Confirm-Action "Chrome est-il maintenant ouvert avec auto-connect activé ?")) { Fail "Chrome requis pour le mode chrome-mcp." }
    }
}

$rae = Get-Command reverse-api-engineer -ErrorAction SilentlyContinue
if (-not $rae) {
    Write-Warn2 "reverse-api-engineer n'est pas installé."
    $spec = if ($FromGit) { $RaeGitSpec } else { "reverse-api-engineer" }
    if (-not (Confirm-Action "Installer $spec ?")) { Fail "Installation refusée." }
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        & uv tool install $spec
        & uv tool update-shell 2>$null | Out-Null
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        & python -m pip install --user $spec
    } else {
        Fail "Ni uv ni python trouvés. Installe uv : winget install --id=astral-sh.uv -e"
    }
    if ($LASTEXITCODE -ne 0) { Fail "Échec de l'installation de rae." }
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "User") + ";" + [Environment]::GetEnvironmentVariable("Path", "Machine") + ";$env:USERPROFILE\.local\bin"
    $rae = Get-Command reverse-api-engineer -ErrorAction SilentlyContinue
    if (-not $rae) { Fail "rae installé mais introuvable dans le PATH. Ouvre un nouveau terminal et relance." }
}
$raeExe = $rae.Source
Write-Ok ("rae : " + (& $raeExe --version))

$agentHelp = (& $raeExe agent --help) -join "`n"
$supportsMaxCost = $agentHelp -match '--max-cost'
if (-not $supportsMaxCost) {
    Write-Warn2 "Cette version de rae ne supporte pas --max-cost (la 0.19.0 sur PyPI ne l'a pas). Aucun plafond de dépense ne sera appliqué."
    Write-Warn2 "Pour l'avoir : uv tool install --force `"$RaeGitSpec`" (commit audité), ou relance ce script avec -FromGit après désinstallation."
    if (-not $AllowNoCostCap) {
        $a = Read-Host "Continuer SANS plafond de coût ? [o/N]"
        if ($a -notmatch '^(o|oui|y|yes)$') { Fail "Arrêt (relance avec -FromGit, ou -AllowNoCostCap)." }
    }
}
if ($Model -and ($agentHelp -notmatch [regex]::Escape($Model))) { Fail "Modèle '$Model' non proposé par cette version de rae (voir: reverse-api-engineer agent --help)." }

if (-not $env:ANTHROPIC_API_KEY) {
    Write-Warn2 "ANTHROPIC_API_KEY non défini : rae utilisera ta connexion Claude Code si elle existe (vérifié par le dry-run)."
}

# ---------------------------------------------------------------- 2. Arguments communs
$Prompt = $Prompt -replace '"', "'"
$baseArgs = @("agent", "-p", $Prompt, "-u", $Url)
if ($Model)    { $baseArgs += @("-m", $Model) }
if ($Headless) { $baseArgs += "--headless" }

# ---------------------------------------------------------------- 3. Dry-run
Write-Step "Vérification à blanc (--dry-run)"
$dryRaw = & $raeExe @baseArgs --dry-run 2>$null
$dryExit = $LASTEXITCODE
try { $dry = ($dryRaw -join "`n") | ConvertFrom-Json } catch { Fail "Sortie du dry-run illisible :`n$dryRaw" }

$errors = 0
foreach ($c in $dry.checks) {
    switch ($c.status) {
        "ok"    { Write-Ok   "$($c.name) : $($c.message)" }
        "warn"  { Write-Warn2 "$($c.name) : $($c.message)" }
        default { Write-Host "  [ERR]  $($c.name) : $($c.message)" -ForegroundColor Red; $errors++ }
    }
}
$provider = $dry.would_run.agent_provider
Write-Host ("  Fournisseur : {0} | SDK : {1} | modèle : {2} | sortie : {3}" -f $provider, $dry.would_run.sdk, $dry.would_run.model, $dry.would_run.output_dir)
if ($errors -gt 0 -or $dryExit -ne 0) {
    if (-not $Headless -and ($dry.checks | Where-Object { $_.name -like "chrome-mcp*" -and $_.status -eq "error" })) {
        Write-Warn2 "Active 'Enable auto-connect' dans chrome://inspect/#remote-debugging (Chrome ouvert), puis relance."
    }
    Fail "Le dry-run a signalé $errors erreur(s). Corrige-les puis relance."
}
if ($provider -ne "chrome-mcp" -and -not $Headless) {
    Write-Warn2 "Le fournisseur n'est pas chrome-mcp : le navigateur n'aura pas tes cookies, Cloudflare peut bloquer GMGN."
    Write-Warn2 "Pour changer : reverse-api-engineer puis /settings, ou 'agent_provider' dans $env:USERPROFILE\.reverse-api\config.json."
}
if ($DryRunOnly) { Write-Step "Dry-run OK. Fin (-DryRunOnly)."; exit 0 }

# ---------------------------------------------------------------- 4. Capture
$stamp   = Get-Date -Format "yyyyMMdd_HHmmss"
$logDir  = Join-Path $OutDir "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$ndjson  = Join-Path $logDir "rae-gmgn-$stamp.ndjson"
$errLog  = Join-Path $logDir "rae-gmgn-$stamp.log"

$runArgs = $baseArgs + @("--json-stream")
if ($supportsMaxCost) { $runArgs += @("--max-cost", $MaxCost.ToString([Globalization.CultureInfo]::InvariantCulture)) }

Write-Step "Lancement de la capture"
if (-not $Headless) {
    Write-Host "  Chrome va afficher une demande de connexion : ACCEPTE-LA, sinon la capture échoue." -ForegroundColor Yellow
    Write-Host "  rae ouvre son propre onglet et ne ferme que celui-là. Ne le ferme pas pendant la capture." -ForegroundColor Yellow
}
$argLine = ($runArgs | ForEach-Object { Quote-Arg $_ }) -join " "
$proc = Start-Process -FilePath $raeExe -ArgumentList $argLine -NoNewWindow -PassThru `
        -RedirectStandardOutput $ndjson -RedirectStandardError $errLog
Write-Ok "PID $($proc.Id) | événements : $ndjson | journal : $errLog"

$deadline = (Get-Date).AddMinutes($TimeoutMinutes)
$seen = 0
$result = $null
try {
    while ($true) {
        Start-Sleep -Seconds 3
        $events = @(Read-JsonLines $ndjson)
        for ($i = $seen; $i -lt $events.Count; $i++) {
            $e = $events[$i]
            $name = if ($e.PSObject.Properties["event"]) { $e.event } else { "?" }
            $detail = ""
            foreach ($f in @("message", "phase", "tool", "status")) {
                if ($e.PSObject.Properties[$f] -and $e.$f) { $detail = [string]$e.$f; break }
            }
            if ($detail.Length -gt 120) { $detail = $detail.Substring(0, 120) + "..." }
            Write-Host ("  [{0}] {1} {2}" -f (Get-Date -Format "HH:mm:ss"), $name, $detail)
            if ($name -eq "result") { $result = $e }
        }
        $seen = $events.Count
        if ($result) { break }
        if ($proc.HasExited) { Start-Sleep -Seconds 2; $events = @(Read-JsonLines $ndjson); $result = $events | Where-Object { $_.PSObject.Properties["event"] -and $_.event -eq "result" } | Select-Object -Last 1; break }
        if ((Get-Date) -gt $deadline) {
            Write-Warn2 "Délai de $TimeoutMinutes min dépassé : arrêt de la capture."
            Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
            break
        }
    }
} finally {
    if (-not $proc.HasExited) {
        # Ctrl+C ou erreur du script : on n'abandonne pas un run qui consomme des crédits
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    }
}

# ---------------------------------------------------------------- 5. Résultat
Write-Step "Résultat"
if (-not $result) {
    Write-Host "  Aucune ligne de résultat. Dernières lignes du journal :" -ForegroundColor Red
    if (Test-Path $errLog) { Get-Content $errLog -Tail 25 }
    exit 1
}

$cost = if ($result.PSObject.Properties["usage"] -and $result.usage -and $result.usage.PSObject.Properties["total_cost_usd"]) { $result.usage.total_cost_usd } else { "inconnu" }
Write-Host ("  Statut   : {0}" -f $result.status)
Write-Host ("  Run ID   : {0}" -f $result.run_id)
Write-Host ("  Coût     : {0} USD" -f $cost)
if ($result.PSObject.Properties["report"] -and $result.report) {
    $r = $result.report
    if ($r.PSObject.Properties["outcome"]) { Write-Host ("  Outcome  : {0}" -f $r.outcome) }
}
if ($result.PSObject.Properties["browser"] -and $result.browser -and $result.browser.status -eq "failed") {
    Write-Warn2 "Le navigateur n'a jamais fonctionné : le client a été écrit SANS voir le site. Ne pas l'utiliser."
}
if ($result.PSObject.Properties["warnings"] -and $result.warnings) {
    foreach ($w in $result.warnings) { Write-Warn2 ("{0} : {1}" -f $w.code, $w.message) }
}
if ($result.status -ne "ok") {
    Write-Host ("  Erreur ({0}) : {1}" -f $result.error_kind, $result.error) -ForegroundColor Red
    switch ($result.error_kind) {
        "config_invalid"  { Write-Warn2 "Vérifie Chrome (auto-connect) ou ~/.reverse-api/config.json." }
        "network"         { Write-Warn2 "Site ou API du modèle injoignable. Réessaie une fois." }
        "budget_exceeded" { Write-Warn2 "Plafond -MaxCost atteint. Relance avec -MaxCost plus haut ou un prompt plus étroit." }
        "secret_in_output"{ Write-Warn2 "Un secret est dans un fichier généré : reverse-api-engineer engineer $($result.run_id) -p `"read it from .env`"" }
        default           { Write-Warn2 "Détail : $errLog (relance avec `$env:RAE_DEBUG=1 pour une trace complète)." }
    }
    exit 1
}

$script = $result.script_path
if (-not $script -or -not (Test-Path $script)) { Fail "script_path absent ou inexistant ($script) : la connexion Chrome n'a probablement pas été acceptée." }

$srcDir  = Split-Path $script -Parent
$destDir = Join-Path $OutDir $result.run_id
New-Item -ItemType Directory -Force -Path $destDir | Out-Null
Get-ChildItem -Path $srcDir -Recurse -File |
    Where-Object { $_.Extension -notin @(".har", ".tmp") -and $_.Name -ne ".env" } |
    ForEach-Object {
        $rel = $_.FullName.Substring($srcDir.Length).TrimStart('\', '/')
        $dst = Join-Path $destDir $rel
        New-Item -ItemType Directory -Force -Path (Split-Path $dst -Parent) | Out-Null
        Copy-Item $_.FullName $dst -Force
    }
Write-Ok "Client copié dans $destDir (HAR et .env exclus)"
Write-Host "  Fichiers :"; Get-ChildItem $destDir -Recurse -File | ForEach-Object { Write-Host "    $($_.FullName.Substring($destDir.Length + 1))" }
if ($result.PSObject.Properties["har_path"] -and $result.har_path) {
    Write-Warn2 "Capture brute (contient tes cookies, ne la partage pas) : $($result.har_path)"
}

Write-Step "Étapes suivantes"
Write-Host "  1. Lis le client et son README avant de l'exécuter (code écrit par une IA)."
Write-Host "  2. Test : reverse-api-engineer run $($result.run_id) --ls"
Write-Host "           reverse-api-engineer run $($result.run_id) --file <fichier_client> --json"
Write-Host "  3. Envoie-moi le dossier $destDir pour revue et intégration au bot."
exit 0
