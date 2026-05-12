@echo off
cd /d "%~dp0"
echo Running SEC filing scraper for GME...
py sec_scraper.py
pause
