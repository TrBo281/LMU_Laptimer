@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto :nosetup
echo Ergaenze Runden-Gruende aus den gespeicherten Spuren...
echo.
".venv\Scripts\python.exe" scripts\backfill_reasons.py %*
if errorlevel 1 goto :failed
echo.
goto :end

:nosetup
echo Die Bridge ist noch nicht eingerichtet.
echo Bitte zuerst setup.cmd doppelklicken.
goto :failed

:failed
if /i not "%~1"=="--nopause" pause
exit /b 1

:end
if /i not "%~1"=="--nopause" pause
exit /b 0
