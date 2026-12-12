@echo off
rem Einmalige Einrichtung: legt .venv an und installiert die Pakete aus requirements.txt
setlocal
cd /d "%~dp0"

set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY python --version >nul 2>nul && set "PY=python"
if not defined PY (
    echo Python wurde nicht gefunden.
    echo Bitte Python 3.12 oder neuer von https://www.python.org installieren
    echo und dabei "Add python.exe to PATH" anhaken. Danach setup.bat erneut starten.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Lege virtuelle Umgebung .venv an ...
    %PY% -m venv .venv || goto :fehler
)

echo Installiere Pakete ...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fehler

echo.
echo Fertig. Starten mit BnetSwitcher.bat
pause
exit /b 0

:fehler
echo.
echo Einrichtung fehlgeschlagen - Meldungen oben pruefen.
pause
exit /b 1
