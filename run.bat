@echo off
title Multi-Biometric Identity Verification System
echo ============================================================
echo   Multi-Biometric Identity Verification System
echo ============================================================
echo.

cd /d "%~dp0"

if "%HOST%"=="" set "HOST=127.0.0.1"
if "%PORT%"=="" set "PORT=8000"
set "RELOAD_FLAG="
if /I "%RELOAD%"=="1" set "RELOAD_FLAG=--reload"
if /I "%RELOAD%"=="true" set "RELOAD_FLAG=--reload"

echo [1/3] Installing dependencies...
cd backend
call python -m pip install -r requirements.txt
if %errorlevel% neq 0 (
    echo ERROR: Failed to install dependencies
    pause
    exit /b 1
)

echo.
echo [2/3] Seeding database...
python seed.py
if %errorlevel% neq 0 (
    echo ERROR: Database seeding failed
    pause
    exit /b 1
)

echo.
echo [3/3] Starting server...
echo.
echo   Server: http://%HOST%:%PORT%
echo   Frontend: http://%HOST%:%PORT%/static/index.html
echo.
echo   Default credentials:
echo     Admin:   admin / admin123
echo     Student: student1 / student123
echo   (Change default passwords before deploying.)
echo.
echo   Press Ctrl+C to stop the server.
echo.

start "" /min cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:%PORT%/static/index.html"

python -m uvicorn main:app --host %HOST% --port %PORT% %RELOAD_FLAG%
pause
