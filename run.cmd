@echo off
REM Runs run.ps1 even where PowerShell scripts are blocked. Usage: run.cmd <command> [options]
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
exit /b %ERRORLEVEL%
