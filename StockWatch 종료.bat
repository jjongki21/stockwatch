@echo off
if not defined PORT set PORT=5000
powershell -NoProfile -Command "$n=0; Get-NetTCPConnection -LocalPort %PORT% -State Listen -ErrorAction SilentlyContinue | ForEach-Object { $p=Get-CimInstance Win32_Process -Filter ('ProcessId='+$_.OwningProcess); if($p.CommandLine -like '*app.py*'){ Stop-Process -Id $p.ProcessId -Force; $n++ } }; if($n){'StockWatch stopped.'}else{'StockWatch is not running.'}"
if not defined SW_TEST timeout /t 3 >nul