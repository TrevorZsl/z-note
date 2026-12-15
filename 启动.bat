@echo off
setlocal
cd /d "%~dp0"
set "PYTHONW=%~dp0.runtime-deps\qt-venv\Scripts\pythonw.exe"
if not exist "%PYTHONW%" (
    echo Qt runtime not found: %PYTHONW%
    echo See README.md for setup steps.
    pause
    exit /b 1
)
start "" "%PYTHONW%" "%~dp0scripts\qt_entry.py"
