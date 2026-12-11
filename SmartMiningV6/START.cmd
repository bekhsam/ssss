@echo off
rem Demarre via la tache planifiee (droits eleves). A defaut : lancement direct du watchdog.
cd /d "%~dp0"
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% -m smartmining resume >nul
schtasks /Run /TN SmartMiningV6 >nul 2>&1 && (echo Smart Mining demarre. Tableau de bord : http://127.0.0.1:8765/ & start "" http://127.0.0.1:8765/ & exit /b)
%PY% -m smartmining watchdog
