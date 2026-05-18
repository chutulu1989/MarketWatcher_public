@echo off
cd /d "%~dp0"
echo Starting MarketWatcher dashboard...
echo   Entry point : dashboard_app.py  (launcher)
echo   App module  : dashboard/app.py
echo.
py -m streamlit run dashboard_app.py
pause
