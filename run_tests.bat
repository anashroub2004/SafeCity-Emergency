@echo off
REM Run the automated tests and the review scenario log (Windows). Start run.bat once first to create .venv.
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if not exist ".venv\Scripts\python.exe" (
  echo [ERROR] Run run.bat once first: it creates the .venv folder and installs the requirements.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pytest -q
echo.
".venv\Scripts\python.exe" scripts\run_scenario.py --evidence
echo.
pause
