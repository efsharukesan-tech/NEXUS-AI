@echo off
setlocal
title NEXUS AI Launcher

set "ROOT=%~dp0"
set "UVICORN=%ROOT%backend\venv\Scripts\uvicorn.exe"
set "NODE_MODULES=%ROOT%frontend\node_modules"
set "ENV_FILE=%ROOT%.env"

echo.
echo  ============================================
echo   NEXUS AI - 1-Click LAN Launcher
echo  ============================================
echo.

if not exist "%UVICORN%" (
    echo  [ERROR] Backend virtual environment not found:
    echo          %UVICORN%
    echo.
    echo  Run backend setup first:
    echo    cd backend
    echo    python -m venv venv
    echo    .\venv\Scripts\pip install -r requirements.txt -r requirements-phase3.txt -r requirements-phase4.txt
    echo.
    pause
    exit /b 1
)

if not exist "%NODE_MODULES%" (
    echo  [ERROR] Frontend dependencies not found:
    echo          %NODE_MODULES%
    echo.
    echo  Run frontend setup first:
    echo    cd frontend
    echo    npm install
    echo.
    pause
    exit /b 1
)

if not exist "%ENV_FILE%" (
    echo  [WARN] .env file not found at %ENV_FILE%
    echo         Copy .env.example to .env and add your Groq API key for AI chat.
    echo.
)

echo  [1/3] Starting FastAPI backend on 0.0.0.0:8000 (LAN mode)...
start "NEXUS AI - Backend" /D "%ROOT%backend" cmd /k "title NEXUS AI - Backend && venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000"

echo  [2/3] Starting Vite frontend on 0.0.0.0:5173 (LAN mode)...
start "NEXUS AI - Frontend" /D "%ROOT%frontend" cmd /k "title NEXUS AI - Frontend && npm run dev"

echo  [3/3] Waiting 3 seconds for servers to boot...
timeout /t 3 /nobreak >nul

echo  Opening http://127.0.0.1:5173 in your default browser...
start "" "http://127.0.0.1:5173"

echo.
echo  NEXUS AI is launching!
echo    Desktop UI   : http://127.0.0.1:5173
echo    API Docs     : http://127.0.0.1:8000/docs
echo    Mobile LAN   : Check the "Remote" tab for your exact LAN URL
echo    Stop Servers : Double-click stop_nexus.bat
echo.
timeout /t 3 /nobreak >nul
endlocal
