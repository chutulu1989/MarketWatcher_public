@echo off
cd /d "%~dp0"
echo Starting MarketWatcher dashboard...
py -m streamlit run dashboard_app.py
pause
