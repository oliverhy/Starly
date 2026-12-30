@echo off
start "" /wait "%~dp0StarlyBridge.exe" --self-test
exit /b %errorlevel%
