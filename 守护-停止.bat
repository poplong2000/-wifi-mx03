@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist logs mkdir logs
echo stop > logs\guardian.stop
echo Stop signal sent. Guardian will exit within 60 seconds.
timeout /t 2 >nul
