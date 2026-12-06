@echo off
setlocal
cd /d "%~dp0"
if not exist "development\frontend\package-lock.json" goto :wrongdir
if not exist "development\assets\installone.ico" goto :wrongdir
if not exist "development\tests\test_program_versions.py" goto :wrongdir
where python >nul 2>&1
if errorlevel 1 goto :fail
where npm.cmd >nul 2>&1
if errorlevel 1 goto :fail
if not exist "development\.venv\Scripts\python.exe" (
  python -m venv development\.venv
  if errorlevel 1 goto :fail
)
set "PY=%CD%\development\.venv\Scripts\python.exe"
"%PY%" -m pip install -r development\requirements.lock.txt -r development\requirements-build.txt
if errorlevel 1 goto :fail
pushd development
"%PY%" -X utf8 -m unittest discover -s tests -p test_program_versions.py
if errorlevel 1 goto :fail
"%PY%" -X utf8 -m unittest discover -s tests -p test_programs.py
if errorlevel 1 goto :fail
popd
pushd development\frontend
call npm.cmd ci --no-audit --no-fund
if errorlevel 1 goto :fail
call npm.cmd test
if errorlevel 1 goto :fail
call npm.cmd run build
if errorlevel 1 goto :fail
popd
"%PY%" -X utf8 development\scripts\build_exe.py
if errorlevel 1 goto :fail
echo.
echo Build complete: development\runtime\releases\InstallONE-Windows.zip
pause
exit /b 0
:wrongdir
echo Copy the patch into the openSW_InstallONE_1team-main project root first.
:fail
echo Build failed. Review the errors above. The existing EXE was not replaced.
pause
exit /b 1
