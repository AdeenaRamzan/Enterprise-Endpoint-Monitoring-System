@echo off
REM ==============================================================
REM  SentinelX Agent — Standalone One-File Compilation
REM ==============================================================

echo.
echo  Compiling SentinelX_Agent.exe (Single standalone executable)...
echo.

if exist "build" rmdir /s /q "build"
if exist "dist\SentinelX_Agent.exe" del /f "dist\SentinelX_Agent.exe"

python -m PyInstaller ^
    --noconfirm ^
    --onefile ^
    --windowed ^
    --name "SentinelX_Agent" ^
    --clean ^
    agent.py

if %ERRORLEVEL% neq 0 (
    echo.
    echo  [ERROR] PyInstaller compilation failed.
    pause
    exit /b 1
)

echo.
echo  ====================================================
echo   BUILD COMPLETE
echo   Output: dist\SentinelX_Agent.exe
echo  ====================================================
echo.
pause
