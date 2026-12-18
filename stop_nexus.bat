@echo off
setlocal
title NEXUS AI Stopper

echo.
echo  ============================================
echo   NEXUS AI - Stopping Servers
echo  ============================================
echo.

call :stop_port 8000 "Backend"
call :stop_port 5173 "Frontend"

echo  Closing NEXUS AI terminal windows...
taskkill /FI "WINDOWTITLE eq NEXUS AI - Backend*" /T /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq NEXUS AI - Frontend*" /T /F >nul 2>&1

echo.
echo  Done. NEXUS AI backend (port 8000) and frontend (port 5173) have been stopped.
echo.
timeout /t 2 /nobreak >nul
endlocal
exit /b 0

:stop_port
set "PORT=%~1"
set "LABEL=%~2"
set "FOUND=0"
for /f "tokens=5" %%P in ('netstat -ano ^| findstr /R /C:":%PORT% .*LISTENING"') do (
    if not "%%P"=="0" (
        set "FOUND=1"
        echo  Stopping %LABEL% on port %PORT% (PID %%P)...
        taskkill /PID %%P /T /F >nul 2>&1
    )
)
if "%FOUND%"=="0" (
    echo  %LABEL% is not currently listening on port %PORT%.
)
exit /b 0
