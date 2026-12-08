@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe call install-windows.bat
if errorlevel 1 goto done
.venv\Scripts\python.exe supervisor.py production --tunnel
:done
pause
