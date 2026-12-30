@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Tests\physical\check_village.ps1"
pause
