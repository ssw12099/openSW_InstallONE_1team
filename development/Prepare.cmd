@echo off
setlocal
cd /d "%~dp0"
if exist "frontend\package.json" (
  where node >nul 2>nul
  if errorlevel 1 (
    echo Install Node.js 22.13 or newer, then reopen this file.
    pause
    exit /b 1
  )
  pushd frontend
  call npm ci
  if errorlevel 1 (
    popd
    echo Frontend dependency setup failed.
    pause
    exit /b 1
  )
  call npm run build
  if errorlevel 1 (
    popd
    echo Frontend build failed.
    pause
    exit /b 1
  )
  popd
)
if not exist "frontend\dist\index.html" (
  echo Frontend files are missing. Download a complete source checkout or release ZIP.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)"
  if errorlevel 1 (
    echo Install Python 3.11 or newer from python.org, including the Python launcher.
    pause
    exit /b 1
  )
  py -3 -m venv .venv
  if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.lock.txt
if errorlevel 1 (
  echo Setup failed. Check the message above and your internet connection.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip check
if errorlevel 1 exit /b 1
echo Ready. Open InstallONE.cmd to start.
pause
