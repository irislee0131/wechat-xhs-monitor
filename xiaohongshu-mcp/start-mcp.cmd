@echo off
setlocal
cd /d "%~dp0"
set "LOCALAPPDATA=%~dp0appdata"
set "TEMP=%~dp0tmp"
set "TMP=%~dp0tmp"
set "XHS_PROXY=direct://"
if not exist "%~dp0tmp" mkdir "%~dp0tmp"

echo.
echo xiaohongshu-mcp -^> http://127.0.0.1:18060/mcp
echo browser proxy: direct (bypass system proxy)
echo Keep this window open while you use the tools. Log: %~dp0mcp.log
echo.
"%~dp0xiaohongshu-mcp.exe" -port :18060 > "%~dp0mcp.log" 2>&1
echo.
echo Server exited. Code: %ERRORLEVEL%
echo See mcp.log
pause
