@echo off
start "" /wait "%~dp0StarlyBridge.exe" --compat
exit /b %errorlevel%
