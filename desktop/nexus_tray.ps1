# NEXUS AI - Zero-Dependency Windows System Tray Controller (Phase 6 Step 3)
# Uses built-in WinForms NotifyIcon + delegates core logic to desktop/tray_helpers.py.
# Launched silently via desktop/launch_nexus_app.vbs.

$ErrorActionPreference = "SilentlyContinue"

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$DesktopDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = Split-Path -Parent $DesktopDir
$PythonExe = Join-Path $ProjectRoot "backend\venv\Scripts\pythonw.exe"
if (-not (Test-Path $PythonExe)) {
    $PythonExe = Join-Path $ProjectRoot "backend\venv\Scripts\python.exe"
}
$HelperScript = Join-Path $DesktopDir "tray_helpers.py"
$IconPath = Join-Path $DesktopDir "nexus_ai.ico"
$LockPath = Join-Path $env:TEMP "nexus_ai_tray.lock"

# Single-instance guard using a named Windows Mutex
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, "Local\NEXUS_AI_Desktop_Tray_Mutex", [ref]$createdNew)
if (-not $createdNew) {
    # Already running — just bring up the app window and exit cleanly.
    Start-Process -FilePath $PythonExe -ArgumentList @("`"$HelperScript`"", "--action", "open") -WindowStyle Hidden
    exit 0
}

function Invoke-NexusHelper {
    param([string]$Action)
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = Join-Path $ProjectRoot "backend\venv\Scripts\python.exe"
    $psi.Arguments = "`"$HelperScript`" --action $Action"
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    try {
        $p = [System.Diagnostics.Process]::Start($psi)
        $out = $p.StandardOutput.ReadToEnd()
        $p.WaitForExit(15000) | Out-Null
        if ($out) {
            return ($out | ConvertFrom-Json)
        }
    } catch {}
    return $null
}

# Build NotifyIcon
$notify = New-Object System.Windows.Forms.NotifyIcon
if (Test-Path $IconPath) {
    $notify.Icon = New-Object System.Drawing.Icon($IconPath)
} else {
    $notify.Icon = [System.Drawing.SystemIcons]::Application
}
$notify.Text = "NEXUS AI — Starting..."
$notify.Visible = $true

# Context Menu
$menu = New-Object System.Windows.Forms.ContextMenuStrip
$itemStatus = $menu.Items.Add("Status: Checking...")
$itemStatus.Enabled = $false

[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))

$itemOpen = $menu.Items.Add("Open NEXUS AI")
$itemCopyLan = $menu.Items.Add("Copy Mobile LAN URL")
$itemCheckAlerts = $menu.Items.Add("Check Alerts Now")
$itemRestart = $menu.Items.Add("Restart Servers")

[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))

$itemStartup = New-Object System.Windows.Forms.ToolStripMenuItem("Start with Windows")
$itemStartup.CheckOnClick = $false
$startupState = Invoke-NexusHelper -Action "startup-status"
$itemStartup.Checked = [bool]($startupState -and $startupState.enabled)
[void]$menu.Items.Add($itemStartup)

[void]$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator))

$itemQuit = $menu.Items.Add("Quit NEXUS AI")
$notify.ContextMenuStrip = $menu

function Update-TrayStatus {
    $st = Invoke-NexusHelper -Action "status"
    if ($st) {
        $itemStatus.Text = [string]$st.status_line
        $tip = [string]$st.tooltip
        if ($tip.Length -gt 63) { $tip = $tip.Substring(0, 62) + "…" }
        $notify.Text = $tip
    } else {
        $itemStatus.Text = "Status: Offline"
        $notify.Text = "NEXUS AI — Offline"
    }
}

function Show-TrayBalloon {
    param([string]$Title, [string]$Message, [string]$Level = "Info")
    $notify.BalloonTipTitle = $Title
    $notify.BalloonTipText = $Message
    switch ($Level) {
        "Warning" { $notify.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::Warning }
        "Error"   { $notify.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::Error }
        default   { $notify.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::Info }
    }
    $notify.ShowBalloonTip(3000)
}

# Wire actions
$itemOpen.Add_Click({
    Invoke-NexusHelper -Action "open" | Out-Null
})

$notify.Add_DoubleClick({
    Invoke-NexusHelper -Action "open" | Out-Null
})

$itemCopyLan.Add_Click({
    $res = Invoke-NexusHelper -Action "copy-lan"
    if ($res -and $res.mobile_url) {
        Show-TrayBalloon -Title "NEXUS AI" -Message ("Copied LAN URL: " + $res.mobile_url)
    }
})

$itemCheckAlerts.Add_Click({
    $res = Invoke-NexusHelper -Action "check-alerts"
    if ($res) {
        $lvl = if ($res.new_alerts -gt 0) { "Warning" } else { "Info" }
        Show-TrayBalloon -Title "NEXUS AI Watchdog" -Message ([string]$res.message) -Level $lvl
    }
    Update-TrayStatus
})

$itemRestart.Add_Click({
    $notify.Text = "NEXUS AI — Restarting..."
    Invoke-NexusHelper -Action "restart-servers" | Out-Null
    Start-Sleep -Seconds 2
    Update-TrayStatus
    Show-TrayBalloon -Title "NEXUS AI" -Message "Backend and frontend servers restarted."
})

$itemStartup.Add_Click({
    $res = Invoke-NexusHelper -Action "toggle-startup"
    if ($res) {
        $itemStartup.Checked = [bool]$res.enabled
        $msg = if ($res.enabled) { "Added to Windows Startup folder." } else { "Removed from Windows Startup folder." }
        Show-TrayBalloon -Title "NEXUS AI" -Message $msg
    }
})

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 10000
$timer.Add_Tick({ Update-TrayStatus })

$itemQuit.Add_Click({
    $timer.Stop()
    Invoke-NexusHelper -Action "stop-servers" | Out-Null
    $notify.Visible = $false
    $notify.Dispose()
    if ($mutex) {
        try { $mutex.ReleaseMutex() } catch {}
        $mutex.Dispose()
    }
    [System.Windows.Forms.Application]::Exit()
})

# Boot servers silently (attaches if already running), wait briefly, then open standalone app window
Invoke-NexusHelper -Action "start-servers" | Out-Null
Start-Sleep -Seconds 3
Update-TrayStatus
Invoke-NexusHelper -Action "open" | Out-Null
$timer.Start()

# Run WinForms message loop
[System.Windows.Forms.Application]::Run()
