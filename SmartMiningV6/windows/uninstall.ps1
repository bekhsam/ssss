# Smart Mining V6 - desinstallation propre (lancee par UNINSTALL.cmd, en administrateur)
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$Data = Join-Path $Root 'data'
$TaskName = 'SmartMiningV6'
function Ask($q) { (Read-Host "$q (o/N)") -match '^(o|oui|y)$' }

Write-Host '1. Arret de la tache et des processus Smart Mining'
Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '-m smartmining (watchdog|run)' } |
    ForEach-Object { Write-Host "  arret PID $($_.ProcessId)"; Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3
# Le Job Object Windows arrete les mineurs avec le moteur ; filet de securite sur les mineurs installes par Smart Mining :
$minersDir = Join-Path $Root 'miners'
Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith($minersDir, [StringComparison]::OrdinalIgnoreCase) } |
    ForEach-Object { Write-Host "  arret mineur $($_.Name)"; Stop-Process -Id $_.Id -Force }

Write-Host '2. Restauration des reglages GPU par defaut'
$smi = "$env:SystemRoot\System32\nvidia-smi.exe"
if (Test-Path $smi) {
    $rows = & $smi --query-gpu=index,power.default_limit --format=csv,noheader,nounits
    foreach ($r in $rows) {
        $i, $pl = $r -split ',\s*'
        & $smi -i $i -pl ([math]::Round([double]$pl)) | Out-Null
        & $smi -i $i -rgc | Out-Null
    }
}
Write-Host '   (Smart Mining ne modifie aucun reglage reseau Windows ni Freebox : rien a restaurer.)'

Write-Host '3. Suppression de la tache planifiee et des raccourcis'
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
$manifestPath = Join-Path $Data 'install_manifest.json'
if (Test-Path $manifestPath) {
    $m = Get-Content $manifestPath -Raw | ConvertFrom-Json
    foreach ($s in $m.shortcuts) { Remove-Item -LiteralPath $s -Force -ErrorAction SilentlyContinue }
    if ($m.start_menu) { Remove-Item -LiteralPath $m.start_menu -Recurse -Force -ErrorAction SilentlyContinue }
}

if (Ask '4. Supprimer les mineurs telecharges (dossier miners) ?') { Remove-Item -LiteralPath $minersDir -Recurse -Force -ErrorAction SilentlyContinue }
if (Ask '5. Supprimer les donnees (configuration, historique SQLite, journaux, secrets) ?') {
    Remove-Item -LiteralPath $Data -Recurse -Force -ErrorAction SilentlyContinue
} else {
    Write-Host "   Donnees conservees dans $Data (contient secrets.dat chiffre)."
}
Write-Host 'Python et HWiNFO ne sont pas desinstalles (logiciels partages) : utiliser Parametres > Applications si souhaite.'
Write-Host 'Desinstallation terminee. Le dossier du programme peut etre supprime manuellement.' -ForegroundColor Green
