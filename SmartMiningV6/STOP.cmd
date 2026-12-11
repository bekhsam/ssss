@echo off
cd /d "%~dp0"
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% -m smartmining pause
schtasks /End /TN SmartMiningV6 >nul 2>&1
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match -m smartmining (watchdog|run) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo Smart Mining arrete (pause enregistree : RESUME.cmd puis START.cmd pour reprendre).
pause
