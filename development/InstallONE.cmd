@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run Prepare.cmd first. Python 3.11 or newer is required.
  pause
  exit /b 1
)
start "InstallONE" "%~dp0.venv\Scripts\pythonw.exe" -X utf8 "%~dp0desktop.py"
