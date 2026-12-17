@echo off
setlocal
cd /d "%~dp0"
set "LOCALAPPDATA=%~dp0appdata"
set "TEMP=%~dp0tmp"
set "TMP=%~dp0tmp"
if not exist "%~dp0tmp" mkdir "%~dp0tmp"

echo.
echo Opening Xiaohongshu login. Scan the QR code with the Xiaohongshu app.
echo Log: %~dp0login.log
echo.
"%~dp0xiaohongshu-login.exe" > "%~dp0login.log" 2>&1
echo.
echo Login tool exited. Code: %ERRORLEVEL%
echo See login.log
pause
