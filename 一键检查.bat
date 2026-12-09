@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not exist logs mkdir logs

echo ============================================
echo  M03X new-PC quick check
echo ============================================
echo.

echo [1/3] Turn off WinINET proxy
powershell -NoProfile -ExecutionPolicy Bypass -Command "& 'scripts\set_proxy_off.ps1' 2>&1 | Tee-Object -FilePath 'logs\proxy.txt'"
echo.

echo [2/3] Device status
powershell -NoProfile -ExecutionPolicy Bypass -Command "& 'scripts\check_device.ps1' 2>&1 | Tee-Object -FilePath 'logs\device.txt'"
echo.

echo [3/3] Strict USB internet verification
set "PY=python"
where python >nul 2>&1 || set "PY=py -3"
%PY% "scripts\verify_usb_internet.py" > "logs\verify.txt" 2>&1
type "logs\verify.txt"
echo.

echo Logs saved in logs\ folder.
echo If verification fails: fully RESTART Windows (not just the M03X device), then run this again.
echo.
pause
