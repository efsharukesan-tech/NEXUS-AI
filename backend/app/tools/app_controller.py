import os
import shutil
import subprocess
from typing import Any, Dict, List
import psutil


# Approved Windows applications allowlist
ALLOWED_APPS: Dict[str, Dict[str, Any]] = {
    "chrome": {
        "display_name": "Google Chrome",
        "process_names": ["chrome.exe"],
        "launch_paths": [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ],
        "command": None,
    },
    "edge": {
        "display_name": "Microsoft Edge",
        "process_names": ["msedge.exe"],
        "launch_paths": [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ],
        "command": None,
    },
    "vscode": {
        "display_name": "VS Code",
        "process_names": ["code.exe"],
        "launch_paths": [
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe"),
            r"C:\Program Files\Microsoft VS Code\Code.exe",
        ],
        "command": "code",
    },
    "notepad": {
        "display_name": "Notepad",
        "process_names": ["notepad.exe"],
        "launch_paths": [],
        "command": "notepad.exe",
    },
    "calculator": {
        "display_name": "Calculator",
        "process_names": ["calculatorapp.exe", "calculator.exe"],
        "launch_paths": [],
        "command": "calc.exe",
    },
    "explorer": {
        "display_name": "File Explorer",
        "process_names": ["explorer.exe"],
        "launch_paths": [],
        "command": "explorer.exe",
    },
    "settings": {
        "display_name": "Windows Settings",
        "process_names": ["systemsettings.exe"],
        "launch_paths": [],
        "command": "ms-settings:",
    },
}

# Friendly aliases so natural commands map cleanly
APP_ALIASES: Dict[str, str] = {
    "google chrome": "chrome",
    "microsoft edge": "edge",
    "vs code": "vscode",
    "visual studio code": "vscode",
    "code": "vscode",
    "calc": "calculator",
    "file explorer": "explorer",
    "windows settings": "settings",
}


def _normalize_app_name(app_name: str) -> str:
    cleaned = app_name.strip().lower()
    return APP_ALIASES.get(cleaned, cleaned)


def get_allowed_apps() -> List[str]:
    return list(ALLOWED_APPS.keys())


def is_app_running(app_name: str) -> Dict[str, Any]:
    key = _normalize_app_name(app_name)
    if key not in ALLOWED_APPS:
        return {
            "success": False,
            "running": False,
            "message": f"'{app_name}' is not in the approved applications list.",
        }

    target_procs = ALLOWED_APPS[key]["process_names"]
    matched_pids = []

    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pname = (proc.info["name"] or "").lower()
            if pname in target_procs:
                matched_pids.append(proc.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    return {
        "success": True,
        "app": key,
        "display_name": ALLOWED_APPS[key]["display_name"],
        "running": len(matched_pids) > 0,
        "pids": matched_pids,
    }


def list_running_apps() -> Dict[str, Any]:
    running = []
    for key, info in ALLOWED_APPS.items():
        status = is_app_running(key)
        if status.get("running"):
            running.append({
                "app": key,
                "display_name": info["display_name"],
                "process_count": len(status.get("pids", [])),
            })

    return {
        "success": True,
        "count": len(running),
        "running_apps": running,
    }


def open_app(app_name: str) -> Dict[str, Any]:
    key = _normalize_app_name(app_name)
    if key not in ALLOWED_APPS:
        return {
            "success": False,
            "message": f"'{app_name}' is not approved. Allowed: {', '.join(ALLOWED_APPS.keys())}",
        }

    app_info = ALLOWED_APPS[key]

    try:
        # Special URI launch for Windows Settings
        if key == "settings":
            os.startfile("ms-settings:")
            return {"success": True, "message": f"Opened {app_info['display_name']}."}

        # Check explicit Windows install paths first
        for path in app_info["launch_paths"]:
            if os.path.exists(path):
                subprocess.Popen([path], shell=False)
                return {"success": True, "message": f"Opened {app_info['display_name']}."}

        # Fallback to safe system command if available in PATH
        cmd = app_info.get("command")
        if cmd:
            resolved = shutil.which(cmd) or cmd
            subprocess.Popen([resolved], shell=False)
            return {"success": True, "message": f"Opened {app_info['display_name']}."}

        return {
            "success": False,
            "message": f"Could not find installation path for {app_info['display_name']}.",
        }
    except Exception as e:
        return {
            "success": False,
            "message": f"Failed to open {app_info['display_name']}: {str(e)}",
        }


def close_app(app_name: str) -> Dict[str, Any]:
    key = _normalize_app_name(app_name)
    if key not in ALLOWED_APPS:
        return {
            "success": False,
            "message": f"'{app_name}' is not in the approved applications list.",
        }

    # Prevent killing Windows desktop shell
    if key == "explorer":
        return {
            "success": False,
            "message": "Closing File Explorer is blocked to protect the Windows desktop shell.",
        }

    target_procs = ALLOWED_APPS[key]["process_names"]
    terminated = 0

    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pname = (proc.info["name"] or "").lower()
            if pname in target_procs:
                proc.terminate()
                terminated += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    if terminated == 0:
        return {
            "success": False,
            "message": f"{ALLOWED_APPS[key]['display_name']} is not currently running.",
        }

    return {
        "success": True,
        "message": f"Closed {ALLOWED_APPS[key]['display_name']} ({terminated} process(es) terminated).",
    }