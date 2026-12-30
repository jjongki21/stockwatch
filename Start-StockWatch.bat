@echo off
rem StockWatch launcher: starts the server in the background (no console window to click/pause) and opens the browser.
rem To stop the server, run Stop-StockWatch.bat. Server output goes to server.log
cd /d "%~dp0"
set PYTHONUTF8=1

powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if %errorlevel%==0 (
  echo Server is already running. Opening browser...
  start "" http://localhost:5000
  timeout /t 2 >nul
  exit /b
)

rem Pick a Python that actually has the required packages (PATH may list another Python first).
set "PY="
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python312\python.exe" python) do (
  if not defined PY "%%~P" -c "import flask,pandas,yfinance,requests" >nul 2>nul && set "PY=%%~P"
)
if not defined PY (
  echo No Python with the required packages was found. Run: python -m pip install -r requirements.txt
  pause
  exit /b 1
)

echo Starting StockWatch server in the background...
powershell -NoProfile -Command "Start-Process '%PY%' -ArgumentList 'app.py' -WorkingDirectory '%~dp0' -WindowStyle Hidden -RedirectStandardOutput '%~dp0server.log' -RedirectStandardError '%~dp0server.err.log'"
powershell -NoProfile -Command "for($i=0;$i -lt 30;$i++){ if(Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue){break}; Start-Sleep 1 }"
start "" http://localhost:5000
echo Started. You can close this window. (Stop with Stop-StockWatch.bat)
timeout /t 3 >nul
