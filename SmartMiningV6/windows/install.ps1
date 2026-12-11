# Smart Mining V6 - installateur Windows 11 (lance par INSTALL.cmd, en administrateur)
# Ne desactive pas Windows Defender et ne cree aucune exclusion antivirus.
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Data = Join-Path $Root 'data'
$TaskName = 'SmartMiningV6'
New-Item -ItemType Directory -Force -Path $Data | Out-Null
Start-Transcript -Path (Join-Path $Data 'install.log') -Append | Out-Null
$manifest = @{ installed_at = (Get-Date).ToString('s'); root = $Root; shortcuts = @(); task = $TaskName }

function Step($t) { Write-Host "`n=== $t ===" -ForegroundColor Cyan }
function Ask($q) { (Read-Host "$q (o/N)") -match '^(o|oui|y)$' }

Step '1/9 Verification des prerequis'
$os = Get-CimInstance Win32_OperatingSystem
Write-Host "Windows : $($os.Caption) build $($os.BuildNumber)"
if ([int]$os.BuildNumber -lt 22000) { Write-Warning 'Windows 11 recommande (build >= 22000).' }
$smi = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
if (-not $smi) { $p = "$env:SystemRoot\System32\nvidia-smi.exe"; if (Test-Path $p) { $smi = Get-Item $p } }
if (-not $smi) { throw 'nvidia-smi introuvable : installer le pilote NVIDIA officiel (nvidia.com) puis relancer.' }
& nvidia-smi --query-gpu=name,driver_version,memory.total,power.default_limit --format=csv,noheader
$cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name
$ram = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 1)
Write-Host "CPU : $cpu | RAM : $ram Go"
$eth = Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' -and $_.PhysicalMediaType -match '802.3' }
if ($eth) { Write-Host "Ethernet actif : $($eth.Name) $($eth.LinkSpeed)" } else { Write-Warning 'Aucun lien Ethernet actif detecte (Wi-Fi deconseille).' }

Step '2/9 Python 3'
function Find-Python {
    foreach ($c in @('py -3', 'python')) {
        try {
            $exe = & ([scriptblock]::Create("$c -c `"import sys;print(sys.executable)`"")) 2>$null
            if ($LASTEXITCODE -eq 0 -and $exe -and (Test-Path $exe)) {
                $v = & $exe -c "import sys;print(sys.version_info[:2] >= (3,10))"
                if ($v -eq 'True') { return $exe }
            }
        } catch {}
    }
    return $null
}
$py = Find-Python
if (-not $py) {
    Write-Host 'Installation de Python 3.12 via winget (source officielle python.org)...'
    winget install --id Python.Python.3.12 -e --scope machine --accept-package-agreements --accept-source-agreements
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
    $py = Find-Python
}
if (-not $py) { throw 'Python 3.10+ introuvable apres installation. Installer Python depuis python.org puis relancer.' }
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
if (-not (Test-Path $pyw)) { $pyw = $py }
Write-Host "Python : $py"
$manifest.python = $py

Step '3/9 Tests automatiques'
Push-Location $Root
& $py -m unittest discover -s tests -t tests
$rc = $LASTEXITCODE
Pop-Location
if ($rc -ne 0) { throw "Tests en echec (code $rc) : installation interrompue. Voir data\install.log." }

Step '4/9 Mineurs (depots GitHub officiels, SHA-256 verifie)'
Push-Location $Root
foreach ($m in @('rigel', 'srbminer', 'lolminer')) {
    if (Ask "Installer $m ?") {
        & $py -m smartmining install-miner $m
        if ($LASTEXITCODE -ne 0) { Write-Warning "$m non installe (voir message ci-dessus)." }
    }
}
Pop-Location
Write-Host 'Si Windows Defender met un mineur en quarantaine : AUCUNE exclusion n est creee automatiquement.' -ForegroundColor Yellow
Write-Host 'Lire docs\DIAGNOSTIC.md section Antivirus avant toute decision.' -ForegroundColor Yellow

Step '5/9 Capteur VRAM GDDR6X (HWiNFO64)'
Write-Host 'La temperature VRAM d une RTX 3080 Ti n est pas exposee par nvidia-smi sous Windows.'
Write-Host 'HWiNFO64 (logiciel tiers gratuit) la lit ; activer Settings > Shared Memory Support et le lancement au demarrage.'
if (Ask 'Installer HWiNFO64 via winget ?') {
    winget install --id REALiX.HWiNFO -e --accept-package-agreements --accept-source-agreements
}

Step '6/9 Assistant de configuration (wallets, profils, Telegram, autorisation)'
Push-Location $Root
& $py -m smartmining setup
Pop-Location

Step '7/9 Diagnostic (capteurs, API, pools, reseau)'
Push-Location $Root
& $py -m smartmining diagnose
Pop-Location

Step '8/9 Tache planifiee (demarrage a l ouverture de session, redemarrage sur echec)'
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $pyw -Argument '-m smartmining watchdog' -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Write-Host "Tache $TaskName enregistree (droits eleves pour regler la limite de puissance via nvidia-smi)."

Step '9/9 Raccourcis'
$shell = New-Object -ComObject WScript.Shell
$startMenu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Smart Mining V6'
New-Item -ItemType Directory -Force -Path $startMenu | Out-Null
function Link($dir, $name, $target, $arguments, $icon) {
    $p = Join-Path $dir "$name.lnk"
    $s = $shell.CreateShortcut($p)
    $s.TargetPath = $target; $s.Arguments = $arguments; $s.WorkingDirectory = $Root
    if ($icon) { $s.IconLocation = $icon }
    $s.Save()
    $script:manifest.shortcuts += $p
}
$url = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Smart Mining - Tableau de bord.url'
Set-Content -Path $url -Value "[InternetShortcut]`r`nURL=http://127.0.0.1:8765/`r`n" -Encoding ASCII
$manifest.shortcuts += $url
foreach ($c in @(@('Demarrer', 'START.cmd'), @('Pause', 'PAUSE.cmd'), @('Reprise', 'RESUME.cmd'), @('Arreter', 'STOP.cmd'),
                @('Diagnostic', 'DIAGNOSTIC.cmd'), @('Configuration', 'SETUP.cmd'), @('Desinstaller', 'UNINSTALL.cmd'))) {
    Link $startMenu $c[0] (Join-Path $Root $c[1]) '' $null
}
Copy-Item $url (Join-Path $startMenu 'Tableau de bord.url')
$manifest.shortcuts += (Join-Path $startMenu 'Tableau de bord.url')
$manifest.start_menu = $startMenu
$manifest | ConvertTo-Json | Set-Content -Path (Join-Path $Data 'install_manifest.json') -Encoding UTF8

Write-Host "`nInstallation terminee." -ForegroundColor Green
Write-Host 'Reglage BIOS conseille : Restore on AC Power Loss = Power On (voir docs\INSTALLATION.md).'
Write-Host 'Ouverture de session automatique requise pour reprendre seul apres coupure (voir docs).'
if (Ask 'Demarrer Smart Mining maintenant ?') { Start-ScheduledTask -TaskName $TaskName; Start-Process 'http://127.0.0.1:8765/' }
Stop-Transcript | Out-Null
