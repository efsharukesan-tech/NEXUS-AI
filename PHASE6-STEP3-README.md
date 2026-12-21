# Phase 6 – Step 3: Windows Desktop App Pack (System Tray & Standalone App Window)

Launch **NEXUS AI** like a native Windows 11 desktop application with a silent system tray icon,
chromeless Edge/Chrome `--app=` window, live alert status polling, one-click Mobile LAN URL
copying, and an opt-in **Start with Windows** toggle — with **zero new Python dependencies**
and **zero changes** to existing AI, safety, backend, or frontend source code.

NEW files (all self-contained under `desktop/`)
- desktop/generate_icon.py        local icon generator using installed Pillow 13.0.0
- desktop/nexus_ai.ico            multi-size dark-mode geometric icon (16–256 px)
- desktop/tray_helpers.py         pure-Python stdlib helpers + JSON CLI (probes, LAN URL, lock, browser, Startup shortcut, process lifecycle)
- desktop/nexus_tray.ps1          zero-dependency WinForms `NotifyIcon` system tray controller
- desktop/launch_nexus_app.vbs    silent launcher (zero lingering terminal windows)
- desktop/launch_nexus_app.bat    convenience wrapper calling `launch_nexus_app.vbs`
- desktop/create_shortcut.bat     one-click Desktop shortcut creator (`NEXUS AI.lnk`)
- desktop/build_exe.bat           explicit opt-in PyInstaller wrapper with Python 3.14 safety checks
- backend/tests/check_ai_step12.py  mocked offline unit tests, Scenarios A–F, 27 checks

UNTOUCHED
- start_nexus.bat, stop_nexus.bat (console launchers remain intact)
- backend/app/ai/openai_service.py, agent_service.py, workflow_graph.py, permissions.py
- All existing backend/frontend source code and all 251 existing offline tests

## Quick Start
1. **Create a Desktop shortcut** (one-time, optional):
   ```powershell
   desktop\create_shortcut.bat
   ```
2. **Launch silently:** Double-click **NEXUS AI** on your Desktop (or `desktop\launch_nexus_app.bat`).
   - Attaches cleanly if backend (`8000`) / frontend (`5173`) are already running, or starts them hidden.
   - Opens Edge or Chrome in chromeless desktop-app mode (`--app=http://127.0.0.1:5173`).
   - Displays the **NEXUS AI** icon in the Windows system tray.

## System Tray Menu
- **Status line** (disabled indicator): `Online · No open alerts` / `Online · N open alerts` / `Offline`
- **Open NEXUS AI** (also triggered by double-clicking the tray icon)
- **Copy Mobile LAN URL** (`http://<LAN_IP>:5173/mobile`)
- **Check Alerts Now** (triggers `POST /api/alerts/check-now` and shows balloon summary)
- **Restart Servers** (clean tree shutdown on `8000`/`5173` + hidden restart)
- **Start with Windows** (opt-in toggle, **default OFF** — strictly creates/removes `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\NEXUS AI.lnk`; never edits the registry)
- **Quit NEXUS AI** (stops servers cleanly, releases single-instance mutex, removes tray icon)

## Optional `.exe` Packaging (`desktop/build_exe.bat`)
PyInstaller is **not** installed or auto-run. On Python 3.14, the native zero-dependency
`.vbs` + Desktop shortcut launcher is recommended. `desktop\build_exe.bat` checks for
PyInstaller, warns gracefully when absent, and asks for explicit `[y/N]` confirmation before
building if you ever opt in later.

## Verification
Run from the project root:
```powershell
$env:NEXUS_WATCHDOG_ENABLED='0'; $env:NEXUS_WATCHDOG_TOAST='0'
foreach ($n in 2..12) { .\backend\venv\Scripts\python.exe "backend/tests/check_ai_step$n.py" }
```
