@echo off
rem Tests unitaires + integration, puis tests reels des API en lecture seule
cd /d "%~dp0"
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% -m unittest discover -v -s tests -t tests
set SMARTMINING_LIVE=1
cd tests && %PY% -m unittest -v test_misc.LiveReadOnly
pause
