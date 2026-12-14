@echo off
REM Start the Emergency module on http://localhost:8003 (Windows)
setlocal
cd /d "%~dp0"
REM UTF-8 everywhere (Arabic warning texts, JSON files, logs)
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

REM Find Python: prefer the "py" launcher installed by python.org, then "python"
REM (the Microsoft Store "python" shortcut fails --version, so it is not mistaken for a real install)
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY (
  python --version >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [ERROR] Python is not installed.
  echo.
  echo  1. Download Python from https://www.python.org/downloads/
  echo  2. In the first installer screen tick "Add python.exe to PATH"
  echo  3. Run run.bat again
  echo.
  pause
  exit /b 1
)
for /f "delims=" %%v in ('%PY% --version') do echo Using %%v

if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  %PY% -m venv .venv
  if errorlevel 1 (
    echo [ERROR] Could not create the virtual environment.
    pause
    exit /b 1
  )
)

echo Installing requirements - the first time takes 1-2 minutes...
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
if errorlevel 1 (
  echo [ERROR] Installing requirements failed. Check your internet connection.
  pause
  exit /b 1
)

if not exist .env copy .env.example .env >nul

echo.
echo ============================================================
echo  Open http://localhost:8003 in your browser.
echo  Keep this window open. Press Ctrl+C to stop.
echo ============================================================
echo.
".venv\Scripts\python.exe" -m uvicorn app.main:app --reload --port 8003
pause
