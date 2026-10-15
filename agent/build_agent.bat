@echo off
REM ==============================================================
REM  CyberSentinel Agent — Developer Build Script
REM ==============================================================
REM
REM  PURPOSE:
REM    Compiles the Python agent into a standalone Windows executable
REM    that runs invisibly (no terminal window) on employee machines.
REM
REM  PREREQUISITES:
REM    1. Python 3.10+ installed and on PATH
REM    2. pip install pyinstaller
REM    3. Run this script from the agent/ directory
REM
REM  USAGE:
REM    Double-click this file, or run from terminal:
REM      cd agent
REM      build_agent.bat
REM
REM  OUTPUT:
REM    dist\SentinelX_Agent\          (folder with the compiled .exe)
REM    dist\SentinelX_Agent\SentinelX_Agent.exe   (the stealth executable)
REM    dist\SentinelX_Agent\config.json             (bundled configuration)
REM    dist\SentinelX_Agent\monitoring_policy.txt   (bundled consent doc)
REM
REM  WHAT HAPPENS NEXT:
REM    After building, copy the entire dist\SentinelX_Agent\ folder
REM    to a USB drive or network share. The IT admin will run
REM    deploy_agent.ps1 on each employee's machine to install it.
REM
REM ==============================================================

echo.
echo  ====================================================
echo   CyberSentinel Agent — Build System
echo  ====================================================
echo.

REM ---------- Verify Python is available ----------
python --version >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo  [ERROR] Python is not installed or not on PATH.
    echo          Install Python 3.10+ from https://python.org
    pause
    exit /b 1
)

REM ---------- Verify PyInstaller is available ----------
python -m PyInstaller --version >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo  [INFO] PyInstaller not found. Installing now...
    pip install pyinstaller
    if %ERRORLEVEL% neq 0 (
        echo  [ERROR] Failed to install PyInstaller.
        pause
        exit /b 1
    )
)

REM ---------- Install agent dependencies ----------
echo  [1/3] Installing agent dependencies...
pip install -r requirements.txt --quiet
if %ERRORLEVEL% neq 0 (
    echo  [ERROR] Failed to install dependencies.
    pause
    exit /b 1
)

REM ---------- Clean previous build artifacts ----------
echo  [2/3] Cleaning previous build artifacts...
if exist "build" rmdir /s /q "build"
if exist "dist\SentinelX_Agent" rmdir /s /q "dist\SentinelX_Agent"

REM ---------- Compile the agent executable ----------
echo  [3/3] Compiling SentinelX_Agent.exe ...
echo.
python -m PyInstaller ^
    --noconfirm ^
    --onedir ^
    --windowed ^
    --name "SentinelX_Agent" ^
    --add-data "config.json;." ^
    --add-data "monitoring_policy.txt;." ^
    --icon=NONE ^
    --clean ^
    agent.py

if %ERRORLEVEL% neq 0 (
    echo.
    echo  [ERROR] PyInstaller compilation failed.
    echo          Check the output above for errors.
    pause
    exit /b 1
)

echo.
echo  ====================================================
echo   BUILD SUCCESSFUL
echo  ====================================================
echo.
echo   Output:  dist\SentinelX_Agent\SentinelX_Agent.exe
echo.
echo   Next Steps:
echo     1. Copy the entire dist\SentinelX_Agent\ folder
echo        to a USB drive or network share.
echo     2. On each employee machine, run:
echo        deploy_agent.ps1
echo.
echo  ====================================================
echo.
pause
