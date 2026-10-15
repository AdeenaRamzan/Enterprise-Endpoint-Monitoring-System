@echo off
title Cyber Monitor - System Launcher
echo ========================================================
echo        STARTING CYBER MONITOR SYSTEM PLATFORM
echo ========================================================
echo.

echo [1/2] Starting FastAPI Central Command Backend on port 8000...
start "Cyber Monitor - Backend (:8000)" cmd /k "cd /d %~dp0backend && python -m uvicorn main:app --host 0.0.0.0 --port 8000"

timeout /t 2 /nobreak >nul

echo [2/2] Starting Next.js Cyber Command Web Console on port 3000...
start "Cyber Monitor - Frontend (:3000)" cmd /k "cd /d %~dp0frontend && npm run dev"

echo.
echo ========================================================
echo  All services launched!
echo  Access Central Command at: http://localhost:3000
echo ========================================================
pause
