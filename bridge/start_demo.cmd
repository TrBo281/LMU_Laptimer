@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto :nosetup
echo Starte Bridge im DEMO-Modus (kein LMU noetig).
echo.
echo   Es oeffnet sich ein Fenster mit Live-Daten und Knoepfen.
echo   Pairing-Seite: http://127.0.0.1:8756/pair
echo   Beenden:       Knopf "Beenden" im Bridge-Fenster oder Strg+C
echo.
".venv\Scripts\python.exe" run.py --source demo
goto :end
:nosetup
echo Bitte zuerst setup.cmd ausfuehren.
:end
if /i not "%~1"=="--nopause" pause
