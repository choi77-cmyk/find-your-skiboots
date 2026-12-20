@echo off
cd /d "%~dp0"
python scripts\crawl_stock.py
if errorlevel 1 exit /b 1
git pull --rebase origin main
git add data\live_stock.json
git commit -m "chore: update daily live stock from KR IP"
git push origin main
