@echo off
setlocal
set "DESKTOP_DIR=%~dp0"
wscript.exe "%DESKTOP_DIR%launch_nexus_app.vbs"
endlocal
