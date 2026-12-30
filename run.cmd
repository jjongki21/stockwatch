@echo off
rem Starts StockWatch in the background and opens the browser. Sets it up on the first run.
cd /d "%~dp0"
if not defined PORT set PORT=5000
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort %PORT% -State Listen -ErrorAction SilentlyContinue) { exit 0 } else { exit 1 }"
if %errorlevel%==0 goto open

set "PY="
call :try "%~dp0python\python.exe"
call :try "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY (
  powershell -NoProfile -ExecutionPolicy Bypass -File setup.ps1
  call :try "%~dp0python\python.exe"
)
if not defined PY (
  echo Setup failed. Check the internet connection and run this file again.
  if not defined SW_TEST pause
  exit /b 1
)

if not exist .env (
  copy .env.example .env >nul
  echo STOCKWATCH_PC_POPUP=1>>.env
)
if defined SW_TEST goto run
findstr /r /c:"^TOSS_CLIENT_ID=." .env >nul 2>nul
if errorlevel 1 (
  echo Enter the Toss API key in Notepad, save, and close Notepad.
  notepad .env
)
:run
echo Starting StockWatch... first start can take a minute.
powershell -NoProfile -Command "Start-Process -FilePath $env:PY -ArgumentList '-X','utf8','app.py' -WorkingDirectory (Get-Location).Path -WindowStyle Hidden -RedirectStandardOutput 'server.log' -RedirectStandardError 'server.err.log'"
powershell -NoProfile -Command "for($i=0;$i -lt 90;$i++){ if(Get-NetTCPConnection -LocalPort %PORT% -State Listen -ErrorAction SilentlyContinue){exit 0}; Start-Sleep 1 }; exit 1"
if errorlevel 1 (
  echo Failed to start. Send the file server.err.log to your family helper.
  if not defined SW_TEST pause
  exit /b 1
)

:open
rem Start automatically at sign-in (turn off with the autostart-off file)
if not exist autostart.off (
  set "SW_SELF=%~f0"
  powershell -NoProfile -Command "$d=$env:SW_STARTUP; if(-not $d){$d=[Environment]::GetFolderPath('Startup')}; $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'StockWatch.lnk')); $s.TargetPath=$env:SW_SELF; $s.WorkingDirectory=(Split-Path $env:SW_SELF); $s.WindowStyle=7; $s.Save()"
)
if not defined SW_TEST start "" http://localhost:%PORT%
exit /b 0

:try
if defined PY exit /b 0
if not exist %1 exit /b 0
%1 -c "import flask,pandas,requests,yfinance" >nul 2>nul && set "PY=%~1"
exit /b 0
