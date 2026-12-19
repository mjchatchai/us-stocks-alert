@echo off
chcp 65001 >nul
echo ========================================
echo   SMA1440 US Stocks Scanner
echo ========================================
cd /d "%~dp0\.."
python -m SMA1440.src.main
pause
