@echo off
cd /d "%~dp0"
rem One line on purpose: the update may rewrite this file while it runs
powershell -NoProfile -ExecutionPolicy Bypass -File update.ps1 && (call "%~dp0run.cmd") || (if not defined SW_TEST pause) & exit /b
