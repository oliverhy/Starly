@echo off
start "" /wait "%~dp0StarlyBridge.exe" --check-migration
exit /b %errorlevel%
