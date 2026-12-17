@echo off
setlocal
cd /d "%~dp0"
set "LOCALAPPDATA=%~dp0appdata"
set "TEMP=%~dp0tmp"
set "TMP=%~dp0tmp"
rem Make the built-in Chromium bypass the system proxy and go out directly.
set "XHS_PROXY=direct://"
if not exist "%~dp0tmp" mkdir "%~dp0tmp"
if not exist "%~dp0appdata" mkdir "%~dp0appdata"

echo.
echo ==========================================
echo   xiaohongshu-mcp : one-click start
echo   dir  : %~dp0
echo   proxy: direct (bypass system proxy)
echo ==========================================
echo.
echo [1/2] Login check. A browser window opens only when a login is needed.
echo       Scan the QR code with the Xiaohongshu app.
echo       Log: %~dp0login.log
echo.
"%~dp0xiaohongshu-login.exe" > "%~dp0login.log" 2>&1
echo ---- login.log ----
if exist "%~dp0login.log" type "%~dp0login.log"
echo ------------------
echo.
echo [2/2] Starting MCP server: http://127.0.0.1:18060/mcp
echo       Keep this window open while you use the tools.
echo       Log: %~dp0mcp.log
echo.
"%~dp0xiaohongshu-mcp.exe" -port :18060 > "%~dp0mcp.log" 2>&1
echo.
echo Server exited. Exit code: %ERRORLEVEL%
if exist "%~dp0mcp.log" type "%~dp0mcp.log"
pause
