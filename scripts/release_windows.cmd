@echo off
powershell -ExecutionPolicy Bypass -File "%~dp0release_windows.ps1" %*
set "releaseExitCode=%ERRORLEVEL%"
echo.
pause
exit /b %releaseExitCode%
