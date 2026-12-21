' Silent launcher for NEXUS AI Desktop Tray (zero console windows)
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
desktopDir = fso.GetParentFolderName(WScript.ScriptFullName)
trayScript = desktopDir & "\nexus_tray.ps1"
cmd = "powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & trayScript & """"
shell.Run cmd, 0, False
