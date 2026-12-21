@echo off
setlocal
title NEXUS AI - Optional Executable Packager

set "ROOT=%~dp0.."
set "PYTHON=%ROOT%\backend\venv\Scripts\python.exe"

echo.
echo  ==========================================================
echo   NEXUS AI - Optional Standalone Launcher (.exe) Packager
echo  ==========================================================
echo.

if not exist "%PYTHON%" (
    echo  [ERROR] Backend virtual environment not found at:
    echo          %PYTHON%
    pause
    exit /b 1
)

for /f "delims=" %%V in ('"%PYTHON%" --version 2^>^&1') do set "PYVER=%%V"
echo  Detected interpreter: %PYVER%
echo.

"%PYTHON%" -c "import PyInstaller" >nul 2>&1
if errorlevel 1 (
    echo  [INFO] PyInstaller is NOT installed in backend\venv.
    echo         This script will NOT auto-install packages or build multi-GB bundles.
    echo.
    echo  Recommended zero-dependency option (works natively on Python 3.14):
    echo    Run desktop\create_shortcut.bat to place a silent "NEXUS AI" icon on your Desktop.
    echo.
    echo  If you explicitly want to build a tiny launcher .exe later:
    echo    1. Confirm PyInstaller supports %PYVER%.
    echo    2. Run: backend\venv\Scripts\pip.exe install pyinstaller
    echo    3. Re-run desktop\build_exe.bat
    echo.
    pause
    exit /b 0
)

echo  PyInstaller detected. Packaging lightweight tray wrapper...
echo  (Target: desktop\dist\NEXUS-AI-Launcher.exe)
echo.
set /p "CONFIRM=Proceed with PyInstaller build? [y/N]: "
if /I not "%CONFIRM%"=="y" (
    echo  Cancelled. Nothing was built.
    pause
    exit /b 0
)

"%PYTHON%" -m PyInstaller --noconfirm --onefile --windowed ^
    --name "NEXUS-AI-Launcher" ^
    --icon "%~dp0nexus_ai.ico" ^
    --distpath "%~dp0dist" ^
    --workpath "%~dp0build" ^
    --specpath "%~dp0build" ^
    "%~dp0tray_helpers.py"

echo.
pause
endlocal
