@echo off
cd /d "%~dp0"
echo off> autostart.off
powershell -NoProfile -Command "$d=$env:SW_STARTUP; if(-not $d){$d=[Environment]::GetFolderPath('Startup')}; Remove-Item (Join-Path $d 'StockWatch.lnk') -ErrorAction SilentlyContinue"
echo Auto start is OFF.
if not defined SW_TEST timeout /t 4 >nul