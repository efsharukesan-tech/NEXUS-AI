@echo off
setlocal
title NEXUS AI - Create Desktop Shortcut

set "DESKTOP_DIR=%~dp0"
set "TARGET=%DESKTOP_DIR%launch_nexus_app.vbs"
set "ICON=%DESKTOP_DIR%nexus_ai.ico"

echo Creating NEXUS AI desktop shortcut...
powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; " ^
  "$desktop = [Environment]::GetFolderPath('Desktop'); " ^
  "$lnk = Join-Path $desktop 'NEXUS AI.lnk'; " ^
  "$s = $ws.CreateShortcut($lnk); " ^
  "$s.TargetPath = '%TARGET%'; " ^
  "$s.WorkingDirectory = '%DESKTOP_DIR%'; " ^
  "$s.IconLocation = '%ICON%'; " ^
  "$s.Description = 'NEXUS AI Desktop App & System Tray'; " ^
  "$s.Save(); " ^
  "Write-Host 'Shortcut created:' $lnk"

echo.
echo Done! Double-click "NEXUS AI" on your Desktop to launch silently.
pause
endlocal
