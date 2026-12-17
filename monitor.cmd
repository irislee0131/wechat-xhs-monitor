@echo off
setlocal
cd /d "%~dp0"
if defined MONITOR_PYTHON goto run
set "MONITOR_PYTHON=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
if not exist "%MONITOR_PYTHON%" set "MONITOR_PYTHON=python"
:run
"%MONITOR_PYTHON%" -X utf8 -u "%~dp0monitor.py" %*
exit /b %errorlevel%
