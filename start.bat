@echo off
REM ============================================================
REM  NetEase Music "My Favorites" AI Classifier - Launcher
REM  Double-click to run. Closes the window to stop the service.
REM ============================================================
setlocal enabledelayedexpansion
title NetEase Music AI Classifier

cd /d "%~dp0"

echo ============================================
echo   NetEase Music "My Favorites" AI Classifier
echo ============================================
echo.

REM ---- 1. Choose Python interpreter (prefer venv, then system) ----
set "PY="
if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
  echo [OK] Using virtual env .venv
  goto :found_python
)
where python >nul 2>nul
if %errorlevel%==0 (
  set "PY=python"
  echo [OK] Using system python ^(no .venv found^)
  goto :found_python
)
where py >nul 2>nul
if %errorlevel%==0 (
  set "PY=py"
  echo [OK] Using py launcher
  goto :found_python
)

echo.
echo [FAIL] Python not found. Please install Python 3.10+ and add it to PATH,
echo        or create a venv:  python -m venv .venv
echo.
pause
exit /b 1

:found_python
REM ---- 2. Set console to UTF-8 BEFORE running the python service ----
chcp 65001 >nul

REM ---- 3. Dependency check (auto-install if missing) ----
"!PY!" -c "import fastapi, uvicorn, httpx, Crypto, qrcode" >nul 2>nul
if %errorlevel%==0 goto :deps_ok
echo [!] Missing dependencies, installing...
if not exist requirements.txt (
  echo [FAIL] requirements.txt not found, cannot install dependencies.
  pause
  exit /b 1
)
"!PY!" -m pip install -r requirements.txt
if %errorlevel%==0 goto :deps_ok
echo.
echo [FAIL] Dependency install failed. Run manually: !PY! -m pip install -r requirements.txt
pause
exit /b 1

:deps_ok
REM ---- 4. Auto-open browser after 3 seconds ----
echo.
echo [*] Opening browser at http://localhost:3456 in 3 seconds...
start "" cmd /c "timeout /t 3 /nobreak >nul && start http://localhost:3456"

REM ---- 5. Start service (foreground; closing this window stops it) ----
echo [*] Starting service...
echo     Close this window to stop the service.
echo.
"!PY!" run.py --port 3456

if %errorlevel%==0 goto :eof
echo.
echo [FAIL] Service exited abnormally.
pause
endlocal
