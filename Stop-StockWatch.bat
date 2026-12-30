@echo off
rem Stops the StockWatch server (the process listening on port 5000).
powershell -NoProfile -Command "$c=Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue; if($c){ $c | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }; 'StockWatch server stopped.' } else { 'Server is not running.' }"
timeout /t 3 >nul
