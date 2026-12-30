@echo off
cd /d "%~dp0"
del autostart.off >nul 2>nul
call run.cmd
echo Auto start is ON.
if not defined SW_TEST timeout /t 4 >nul