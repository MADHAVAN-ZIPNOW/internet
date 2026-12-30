@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Tests\physical\check_office.ps1"
pause
