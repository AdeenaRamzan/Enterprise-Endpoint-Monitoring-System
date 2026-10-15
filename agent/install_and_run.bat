@echo off
echo ====================================================
echo  SentinelX Agent — Installing...
echo ====================================================
echo.
pip install requests mss Pillow websockets pystray >nul 2>&1
echo  Dependencies installed.
echo  Starting agent...
echo.
start "" python agent.py
echo  Agent is running. You can close this window.
timeout /t 3 >nul
