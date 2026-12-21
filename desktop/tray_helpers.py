"""Pure-Python desktop tray helpers for NEXUS AI (Phase 6 Step 3).

Zero extra dependencies (stdlib only). Used by `desktop/nexus_tray.ps1` via a
small JSON CLI, and thoroughly unit-tested offline in `check_ai_step12.py`.
"""
import argparse
import ipaddress
import json
import os
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

DESKTOP_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = DESKTOP_DIR.parent

BACKEND_HOST = "127.0.0.1"
BACKEND_PORT = 8000
FRONTEND_HOST = "127.0.0.1"
FRONTEND_PORT = 5173

APP_URL = f"http://{FRONTEND_HOST}:{FRONTEND_PORT}"
HEALTH_URL = f"http://{BACKEND_HOST}:{BACKEND_PORT}/api/health"
ALERTS_URL = f"http://{BACKEND_HOST}:{BACKEND_PORT}/api/alerts/events?unacknowledged_only=true&limit=1"
CHECK_ALERTS_URL = f"http://{BACKEND_HOST}:{BACKEND_PORT}/api/alerts/check-now"

SHORTCUT_NAME = "NEXUS AI.lnk"
DEFAULT_LOCK_PATH = Path(tempfile.gettempdir()) / "nexus_ai_tray.lock"

DEFAULT_BROWSER_CANDIDATES: Tuple[str, ...] = (
    os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Microsoft", "Edge", "Application", "msedge.exe"),
    os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Microsoft", "Edge", "Application", "msedge.exe"),
    os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Google", "Chrome", "Application", "chrome.exe"),
    os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Google", "Chrome", "Application", "chrome.exe"),
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
)


# ---------------- network, port & health probing ----------------
def is_port_open(
    host: str,
    port: int,
    timeout: float = 0.5,
    connector: Optional[Callable[..., Any]] = None,
) -> bool:
    conn_fn = connector or socket.create_connection
    try:
        sock = conn_fn((host, int(port)), timeout=timeout)
        if sock is not None and hasattr(sock, "close"):
            sock.close()
        return True
    except OSError:
        return False


def _default_get_json(url: str, timeout: float = 1.2) -> Dict[str, Any]:
    req = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw)


def _default_post_json(url: str, timeout: float = 5.0) -> Dict[str, Any]:
    req = urllib.request.Request(url, data=b"{}", method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw)


def check_backend_health(
    url: str = HEALTH_URL,
    timeout: float = 1.0,
    fetcher: Optional[Callable[[str, float], Dict[str, Any]]] = None,
) -> bool:
    fn = fetcher or _default_get_json
    try:
        data = fn(url, timeout)
        return isinstance(data, dict) and data.get("status") == "ok"
    except Exception:
        return False


def detect_lan_ip() -> str:
    """Best-effort local LAN IPv4 detection with fallback to `127.0.0.1`."""
    sock: Optional[socket.socket] = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.5)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        parsed = ipaddress.ip_address(ip)
        if isinstance(parsed, ipaddress.IPv4Address) and not parsed.is_loopback and not parsed.is_unspecified:
            return ip
    except OSError:
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    return "127.0.0.1"


def build_mobile_lan_url(lan_ip: Optional[str] = None, port: int = FRONTEND_PORT) -> str:
    ip = (lan_ip or detect_lan_ip()).strip() or "127.0.0.1"
    return f"http://{ip}:{int(port)}/mobile"


# ---------------- status & tooltip formatting ----------------
def format_status_line(online: bool, open_alerts: int = 0) -> str:
    if not online:
        return "Status: Offline"
    alerts = max(0, int(open_alerts))
    if alerts == 0:
        return "Status: Online · No open alerts"
    noun = "alert" if alerts == 1 else "alerts"
    return f"Status: Online · {alerts} open {noun}"


def format_status_tooltip(online: bool, open_alerts: int = 0, max_len: int = 63) -> str:
    """Format Windows NotifyIcon tooltip (WinForms hard limit is 63 chars)."""
    if not online:
        text = "NEXUS AI — Offline"
    else:
        alerts = max(0, int(open_alerts))
        if alerts > 0:
            noun = "alert" if alerts == 1 else "alerts"
            text = f"NEXUS AI — Online ({alerts} open {noun})"
        else:
            text = "NEXUS AI — Online"
    if len(text) > max_len:
        return text[: max_len - 1] + "…"
    return text


def fetch_status_summary(
    health_url: str = HEALTH_URL,
    alerts_url: str = ALERTS_URL,
    timeout: float = 1.2,
    fetcher: Optional[Callable[[str, float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    fn = fetcher or _default_get_json
    online = check_backend_health(url=health_url, timeout=timeout, fetcher=fn)
    open_alerts = 0
    if online:
        try:
            data = fn(alerts_url, timeout)
            if isinstance(data, dict):
                open_alerts = max(0, int(data.get("unacknowledged_count", 0) or 0))
        except Exception:
            open_alerts = 0
    return {
        "online": online,
        "open_alerts": open_alerts,
        "status_line": format_status_line(online, open_alerts),
        "tooltip": format_status_tooltip(online, open_alerts),
    }


def trigger_check_alerts(
    url: str = CHECK_ALERTS_URL,
    timeout: float = 5.0,
    poster: Optional[Callable[[str, float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    fn = poster or _default_post_json
    try:
        data = fn(url, timeout)
        new_count = len(data.get("new_alerts") or []) if isinstance(data, dict) else 0
        open_count = int(data.get("unacknowledged_count", 0) or 0) if isinstance(data, dict) else 0
        return {
            "ok": True,
            "new_alerts": new_count,
            "unacknowledged_count": open_count,
            "message": (
                f"{new_count} new alert(s) triggered ({open_count} open)."
                if new_count > 0
                else f"All metrics checked ({open_count} open alert(s))."
            ),
        }
    except Exception as exc:
        return {"ok": False, "new_alerts": 0, "unacknowledged_count": 0, "message": f"Backend unreachable: {exc}"}


# ---------------- single-instance PID lock ----------------
def _default_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    try:
        import psutil  # type: ignore
        return bool(psutil.pid_exists(pid))
    except Exception:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False


class SingleInstanceLock:
    """Atomic PID lock file preventing duplicate NEXUS AI tray instances."""

    def __init__(
        self,
        lock_path: Optional[Path] = None,
        pid: Optional[int] = None,
        pid_alive: Optional[Callable[[int], bool]] = None,
    ):
        self.lock_path = Path(lock_path) if lock_path else DEFAULT_LOCK_PATH
        self.pid = int(pid if pid is not None else os.getpid())
        self._pid_alive = pid_alive or _default_pid_alive
        self._held = False

    def acquire(self) -> bool:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        for _attempt in range(2):
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, str(self.pid).encode("ascii"))
                finally:
                    os.close(fd)
                self._held = True
                return True
            except FileExistsError:
                try:
                    raw = self.lock_path.read_text(encoding="ascii").strip()
                    existing_pid = int(raw)
                except (OSError, ValueError):
                    existing_pid = 0
                if existing_pid > 0 and self._pid_alive(existing_pid):
                    return False
                # Stale lock — clear and retry once
                try:
                    self.lock_path.unlink()
                except OSError:
                    return False
        return False

    def release(self) -> None:
        if not self._held:
            return
        self._held = False
        try:
            raw = self.lock_path.read_text(encoding="ascii").strip()
            if raw == str(self.pid):
                self.lock_path.unlink()
        except OSError:
            pass


# ---------------- standalone app-window browser launcher ----------------
def find_app_browser(
    candidates: Optional[Sequence[str]] = None,
    exists_fn: Optional[Callable[[str], bool]] = None,
) -> Optional[str]:
    check = exists_fn or os.path.exists
    for path in (candidates if candidates is not None else DEFAULT_BROWSER_CANDIDATES):
        if path and check(path):
            return path
    return None


def build_app_window_command(
    url: str = APP_URL,
    browser_path: Optional[str] = None,
    candidates: Optional[Sequence[str]] = None,
    exists_fn: Optional[Callable[[str], bool]] = None,
) -> Optional[List[str]]:
    resolved = browser_path if browser_path is not None else find_app_browser(candidates=candidates, exists_fn=exists_fn)
    if not resolved:
        return None
    return [resolved, f"--app={url}"]


def open_nexus_window(
    url: str = APP_URL,
    browser_path: Optional[str] = None,
    candidates: Optional[Sequence[str]] = None,
    exists_fn: Optional[Callable[[str], bool]] = None,
    popen_fn: Optional[Callable[..., Any]] = None,
    fallback_open: Optional[Callable[[str], Any]] = None,
) -> Dict[str, Any]:
    cmd = build_app_window_command(url=url, browser_path=browser_path, candidates=candidates, exists_fn=exists_fn)
    if cmd is not None:
        launcher = popen_fn or subprocess.Popen
        flags = getattr(subprocess, "DETACHED_PROCESS", 0)
        launcher(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        return {"mode": "app", "command": cmd}
    opener = fallback_open or webbrowser.open
    opener(url)
    return {"mode": "browser_fallback", "url": url}


# ---------------- Start with Windows shortcut (opt-in, default OFF) ----------------
def default_startup_dir() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def startup_shortcut_path(startup_dir: Optional[Path] = None, name: str = SHORTCUT_NAME) -> Path:
    base = Path(startup_dir) if startup_dir is not None else default_startup_dir()
    return base / name


def is_startup_enabled(startup_dir: Optional[Path] = None, name: str = SHORTCUT_NAME) -> bool:
    return startup_shortcut_path(startup_dir=startup_dir, name=name).exists()


def _create_windows_shortcut(lnk_path: Path, target_path: Path, work_dir: Path, icon_path: Optional[Path]) -> None:
    def _ps_quote(p: Path) -> str:
        return str(p).replace("'", "''")

    icon_line = f"$s.IconLocation = '{_ps_quote(icon_path)}';" if icon_path else ""
    script = (
        "$ws = New-Object -ComObject WScript.Shell;"
        f"$s = $ws.CreateShortcut('{_ps_quote(lnk_path)}');"
        f"$s.TargetPath = '{_ps_quote(target_path)}';"
        f"$s.WorkingDirectory = '{_ps_quote(work_dir)}';"
        f"{icon_line}"
        "$s.Description = 'NEXUS AI Desktop Tray';"
        "$s.Save();"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        timeout=10,
    )


def set_startup_enabled(
    enabled: bool,
    target_path: Optional[Path] = None,
    icon_path: Optional[Path] = None,
    work_dir: Optional[Path] = None,
    startup_dir: Optional[Path] = None,
    name: str = SHORTCUT_NAME,
    shortcut_creator: Optional[Callable[[Path, Path, Path, Optional[Path]], None]] = None,
) -> Dict[str, Any]:
    """Create or remove the Startup folder `.lnk` strictly without touching the registry."""
    lnk = startup_shortcut_path(startup_dir=startup_dir, name=name)
    if not enabled:
        removed = False
        if lnk.exists():
            lnk.unlink()
            removed = True
        return {"enabled": False, "path": str(lnk), "removed": removed}

    lnk.parent.mkdir(parents=True, exist_ok=True)
    target = Path(target_path) if target_path is not None else (DESKTOP_DIR / "launch_nexus_app.vbs")
    wd = Path(work_dir) if work_dir is not None else PROJECT_ROOT
    icon = Path(icon_path) if icon_path is not None else (DESKTOP_DIR / "nexus_ai.ico")
    creator = shortcut_creator or _create_windows_shortcut
    creator(lnk, target, wd, icon if icon.exists() else None)
    return {"enabled": True, "path": str(lnk)}


# ---------------- safe server attach / spawn / shutdown ----------------
def build_backend_cmd(root: Path = PROJECT_ROOT) -> List[str]:
    uvicorn = root / "backend" / "venv" / "Scripts" / "uvicorn.exe"
    return [str(uvicorn), "app.main:app", "--host", "0.0.0.0", "--port", str(BACKEND_PORT)]


def build_frontend_cmd(root: Path = PROJECT_ROOT) -> List[str]:
    if sys.platform == "win32":
        return ["cmd.exe", "/c", "npm", "run", "dev"]
    return ["npm", "run", "dev"]


def plan_server_start(
    root: Path = PROJECT_ROOT,
    port_checker: Optional[Callable[[str, int], bool]] = None,
) -> Dict[str, Any]:
    check = port_checker or is_port_open
    backend_running = bool(check(BACKEND_HOST, BACKEND_PORT))
    frontend_running = bool(check(FRONTEND_HOST, FRONTEND_PORT))
    return {
        "backend": {
            "action": "attach" if backend_running else "spawn",
            "cwd": str(root / "backend"),
            "command": build_backend_cmd(root),
        },
        "frontend": {
            "action": "attach" if frontend_running else "spawn",
            "cwd": str(root / "frontend"),
            "command": build_frontend_cmd(root),
        },
    }


def ensure_servers_running(
    root: Path = PROJECT_ROOT,
    port_checker: Optional[Callable[[str, int], bool]] = None,
    popen_fn: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    plan = plan_server_start(root=root, port_checker=port_checker)
    launcher = popen_fn or subprocess.Popen
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for key in ("backend", "frontend"):
        step = plan[key]
        if step["action"] == "spawn":
            launcher(
                step["command"],
                cwd=step["cwd"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=flags,
            )
    return plan


def build_port_shutdown_commands(ports: Sequence[int] = (BACKEND_PORT, FRONTEND_PORT)) -> List[str]:
    cmds: List[str] = []
    for port in ports:
        p = int(port)
        cmds.append(
            f'for /f "tokens=5" %P in (\'netstat -ano ^| findstr /R /C:":'
            f'{p} .*LISTENING"\') do if not "%P"=="0" taskkill /PID %P /T /F >nul 2>&1'
        )
    return cmds


def stop_servers(
    ports: Sequence[int] = (BACKEND_PORT, FRONTEND_PORT),
    runner: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    cmds = build_port_shutdown_commands(ports)
    run_fn = runner or subprocess.run
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for cmd in cmds:
        run_fn(
            ["cmd.exe", "/c", cmd],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            check=False,
            timeout=10,
        )
    return {"stopped_ports": [int(p) for p in ports], "commands": cmds}


def copy_to_clipboard(text: str, runner: Optional[Callable[..., Any]] = None) -> bool:
    run_fn = runner or subprocess.run
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = run_fn(
            ["clip.exe"],
            input=text.encode("utf-16-le"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            check=False,
            timeout=5,
        )
        return getattr(res, "returncode", 0) == 0
    except Exception:
        return False


# ---------------- JSON CLI for WinForms tray wrapper ----------------
def _cli() -> int:
    parser = argparse.ArgumentParser(description="NEXUS AI desktop tray helper CLI")
    parser.add_argument(
        "--action",
        required=True,
        choices=[
            "status",
            "open",
            "lan-url",
            "copy-lan",
            "check-alerts",
            "startup-status",
            "toggle-startup",
            "start-servers",
            "stop-servers",
            "restart-servers",
        ],
    )
    args = parser.parse_args()

    if args.action == "status":
        out = fetch_status_summary()
    elif args.action == "open":
        out = open_nexus_window()
    elif args.action == "lan-url":
        out = {"mobile_url": build_mobile_lan_url()}
    elif args.action == "copy-lan":
        url = build_mobile_lan_url()
        ok = copy_to_clipboard(url)
        out = {"ok": ok, "mobile_url": url}
    elif args.action == "check-alerts":
        out = trigger_check_alerts()
    elif args.action == "startup-status":
        out = {"enabled": is_startup_enabled(), "path": str(startup_shortcut_path())}
    elif args.action == "toggle-startup":
        out = set_startup_enabled(not is_startup_enabled())
    elif args.action == "start-servers":
        out = ensure_servers_running()
    elif args.action == "stop-servers":
        out = stop_servers()
    elif args.action == "restart-servers":
        stop_servers()
        out = ensure_servers_running()
    else:
        out = {"error": "unknown action"}

    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
