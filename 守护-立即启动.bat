@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist logs mkdir logs
set "PYW=pythonw"
where pythonw >nul 2>&1 || set "PYW=py -3w"
start "" /min %PYW% "scripts\usb_guardian.py"
echo Guardian started in background. See logs\guardian.log
timeout /t 2 >nul
