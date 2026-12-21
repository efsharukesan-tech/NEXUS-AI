"""Offline unit tests for Phase 6 Step 3: Windows Desktop App Pack.

Pure mocked unit tests — NO real servers started, NO real %APPDATA% shortcuts
written, NO browser popups, NO clipboard changes, NO internet calls.

Scenarios:
    A  port/health probes & mobile LAN URL formatting
    B  single-instance PID lock acquire/reject/release & stale lock cleanup
    C  Edge/Chrome --app= command builder + browser fallback
    D  Start with Windows shortcut toggle helper (isolated temp directory)
    E  status & tooltip formatting (online, offline, alerts, error, 63-char cap)
    F  attach-vs-spawn server planning, clean shutdown commands, clipboard & icon

Run from the backend folder:  python tests/check_ai_step12.py
"""
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop"))

import tray_helpers as th

passed = 0
failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"   [{extra}]" if (extra and not cond) else ""))


# ==================== SCENARIO A: Port/Health Probes & LAN URL ====================
print("\n--- Scenario A: Port/Health Probes & LAN URL ---")
closed_flags = []


class DummySock:
    def close(self):
        closed_flags.append(True)


check("A1 is_port_open returns True and closes socket when reachable",
      th.is_port_open("127.0.0.1", 8000, connector=lambda addr, timeout: DummySock()) is True and
      len(closed_flags) == 1)


def refuse(_addr, timeout=0.5):
    raise OSError("connection refused")


check("A2 is_port_open returns False on OSError",
      th.is_port_open("127.0.0.1", 8000, connector=refuse) is False)

check("A3 check_backend_health detects ok status and handles failures",
      th.check_backend_health(fetcher=lambda _u, _t: {"status": "ok"}) is True and
      th.check_backend_health(fetcher=lambda _u, _t: {"status": "down"}) is False and
      th.check_backend_health(fetcher=lambda _u, _t: (_ for _ in ()).throw(RuntimeError("boom"))) is False)

check("A4 build_mobile_lan_url formats LAN IP and handles port",
      th.build_mobile_lan_url("192.168.1.25", 5173) == "http://192.168.1.25:5173/mobile" and
      th.build_mobile_lan_url("10.0.0.5", 5173) == "http://10.0.0.5:5173/mobile")


# ==================== SCENARIO B: Single-Instance Lock ====================
print("\n--- Scenario B: Single-Instance Lock ---")
with tempfile.TemporaryDirectory() as tmp:
    lock_file = Path(tmp) / "tray.lock"
    alive_pids = {1001}
    lock1 = th.SingleInstanceLock(lock_path=lock_file, pid=1001, pid_alive=lambda p: p in alive_pids)
    lock2 = th.SingleInstanceLock(lock_path=lock_file, pid=2002, pid_alive=lambda p: p in alive_pids)

    check("B1 first instance acquires lock", lock1.acquire() is True and lock_file.exists())
    check("B2 second instance is rejected while first is alive", lock2.acquire() is False)

    lock1.release()
    check("B3 release frees lock for subsequent instance",
          not lock_file.exists() and lock2.acquire() is True)
    lock2.release()

    # Stale lock recovery
    lock_file.write_text("9999", encoding="ascii")  # dead PID
    lock3 = th.SingleInstanceLock(lock_path=lock_file, pid=3003, pid_alive=lambda p: p in alive_pids)
    check("B4 stale PID lock is replaced cleanly",
          lock3.acquire() is True and lock_file.read_text(encoding="ascii").strip() == "3003")
    lock3.release()


# ==================== SCENARIO C: Standalone Browser --app= Launcher ====================
print("\n--- Scenario C: App-Window Browser Launcher ---")
edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

cmd_edge = th.build_app_window_command(
    "http://127.0.0.1:5173",
    candidates=[edge, chrome],
    exists_fn=lambda p: p == edge,
)
check("C1 prefers Edge --app=URL when installed",
      cmd_edge == [edge, "--app=http://127.0.0.1:5173"], str(cmd_edge))

cmd_chrome = th.build_app_window_command(
    "http://127.0.0.1:5173",
    candidates=[edge, chrome],
    exists_fn=lambda p: p == chrome,
)
check("C2 falls back to Chrome --app=URL when Edge absent",
      cmd_chrome == [chrome, "--app=http://127.0.0.1:5173"], str(cmd_chrome))

cmd_none = th.build_app_window_command(
    "http://127.0.0.1:5173",
    candidates=[edge, chrome],
    exists_fn=lambda _p: False,
)
check("C3 returns None when neither Edge nor Chrome exists", cmd_none is None)

spawned = []
opened_fallback = []
res_app = th.open_nexus_window(
    "http://127.0.0.1:5173",
    candidates=[edge],
    exists_fn=lambda p: p == edge,
    popen_fn=lambda cmd, **kw: spawned.append(cmd),
    fallback_open=lambda url: opened_fallback.append(url),
)
res_fb = th.open_nexus_window(
    "http://127.0.0.1:5173",
    candidates=[edge],
    exists_fn=lambda _p: False,
    popen_fn=lambda cmd, **kw: spawned.append(cmd),
    fallback_open=lambda url: opened_fallback.append(url),
)
check("C4 open_nexus_window launches app mode or falls back to default browser",
      res_app["mode"] == "app" and spawned == [[edge, "--app=http://127.0.0.1:5173"]] and
      res_fb["mode"] == "browser_fallback" and opened_fallback == ["http://127.0.0.1:5173"])


# ==================== SCENARIO D: Opt-In Startup Shortcut (Temp Dir Only) ====================
print("\n--- Scenario D: Startup Shortcut Toggle (Temp Dir) ---")
with tempfile.TemporaryDirectory() as tmp:
    startup_tmp = Path(tmp) / "Startup"
    created_calls = []

    def mock_creator(lnk, target, work_dir, icon):
        created_calls.append((lnk, target, work_dir, icon))
        lnk.write_text("mock-lnk", encoding="utf-8")

    check("D1 startup shortcut defaults to OFF",
          th.is_startup_enabled(startup_dir=startup_tmp) is False)

    res_on = th.set_startup_enabled(
        True,
        startup_dir=startup_tmp,
        target_path=ROOT / "desktop" / "launch_nexus_app.vbs",
        shortcut_creator=mock_creator,
    )
    check("D2 enabling creates shortcut inside target Startup dir only",
          res_on["enabled"] is True and th.is_startup_enabled(startup_dir=startup_tmp) is True and
          len(created_calls) == 1 and created_calls[0][0].parent == startup_tmp)

    res_off = th.set_startup_enabled(False, startup_dir=startup_tmp)
    check("D3 disabling removes shortcut cleanly",
          res_off["enabled"] is False and res_off["removed"] is True and
          th.is_startup_enabled(startup_dir=startup_tmp) is False)


# ==================== SCENARIO E: Status & Tooltip Formatting ====================
print("\n--- Scenario E: Status & Tooltip Formatting ---")
check("E1 online with 0 alerts formats cleanly",
      th.format_status_line(True, 0) == "Status: Online · No open alerts" and
      th.format_status_tooltip(True, 0) == "NEXUS AI — Online")

check("E2 online with 1 alert uses singular grammar",
      th.format_status_line(True, 1) == "Status: Online · 1 open alert" and
      th.format_status_tooltip(True, 1) == "NEXUS AI — Online (1 open alert)")

check("E3 online with 3 alerts uses plural grammar and respects 63-char limit",
      th.format_status_line(True, 3) == "Status: Online · 3 open alerts" and
      len(th.format_status_tooltip(True, 999999999999999999999999999999999999999999999)) <= 63)

check("E4 offline state formats cleanly",
      th.format_status_line(False, 5) == "Status: Offline" and
      th.format_status_tooltip(False, 5) == "NEXUS AI — Offline")


def online_fetcher(url, _t):
    if "/api/health" in url:
        return {"status": "ok"}
    return {"unacknowledged_count": 2, "events": []}


def partial_error_fetcher(url, _t):
    if "/api/health" in url:
        return {"status": "ok"}
    raise ConnectionError("alerts endpoint down")


sum_ok = th.fetch_status_summary(fetcher=online_fetcher)
sum_partial = th.fetch_status_summary(fetcher=partial_error_fetcher)
sum_down = th.fetch_status_summary(fetcher=lambda _u, _t: (_ for _ in ()).throw(OSError("down")))
check("E5 fetch_status_summary handles online, partial alerts error, and offline",
      sum_ok["online"] is True and sum_ok["open_alerts"] == 2 and
      sum_partial["online"] is True and sum_partial["open_alerts"] == 0 and
      sum_down["online"] is False and sum_down["open_alerts"] == 0)

chk_ok = th.trigger_check_alerts(poster=lambda _u, _t: {"new_alerts": [{}], "unacknowledged_count": 1})
chk_err = th.trigger_check_alerts(poster=lambda _u, _t: (_ for _ in ()).throw(OSError("unreachable")))
check("E6 trigger_check_alerts handles success and backend errors safely",
      chk_ok["ok"] is True and chk_ok["new_alerts"] == 1 and chk_err["ok"] is False)


# ==================== SCENARIO F: Server Attach/Spawn, Shutdown & Assets ====================
print("\n--- Scenario F: Attach-vs-Spawn, Shutdown, Clipboard & Icon ---")
calls_spawn = []
plan_both_down = th.ensure_servers_running(
    root=ROOT,
    port_checker=lambda _h, _p: False,
    popen_fn=lambda cmd, **kw: calls_spawn.append((cmd, kw.get("cwd"))),
)
check("F1 spawns both backend and frontend when neither port is listening",
      plan_both_down["backend"]["action"] == "spawn" and
      plan_both_down["frontend"]["action"] == "spawn" and
      len(calls_spawn) == 2 and "0.0.0.0" in calls_spawn[0][0])

calls_spawn.clear()
plan_backend_up = th.ensure_servers_running(
    root=ROOT,
    port_checker=lambda _h, p: p == 8000,
    popen_fn=lambda cmd, **kw: calls_spawn.append((cmd, kw.get("cwd"))),
)
check("F2 attaches to running backend and spawns only frontend",
      plan_backend_up["backend"]["action"] == "attach" and
      plan_backend_up["frontend"]["action"] == "spawn" and
      len(calls_spawn) == 1)

calls_spawn.clear()
plan_both_up = th.ensure_servers_running(
    root=ROOT,
    port_checker=lambda _h, _p: True,
    popen_fn=lambda cmd, **kw: calls_spawn.append((cmd, kw.get("cwd"))),
)
check("F3 attaches to both servers when already running (zero spawns)",
      plan_both_up["backend"]["action"] == "attach" and
      plan_both_up["frontend"]["action"] == "attach" and
      len(calls_spawn) == 0)

ran_cmds = []
stop_res = th.stop_servers(
    ports=(8000, 5173),
    runner=lambda cmd, **kw: ran_cmds.append(cmd) or SimpleNamespace(returncode=0),
)
check("F4 stop_servers generates clean tree-kill commands for ports 8000 and 5173",
      stop_res["stopped_ports"] == [8000, 5173] and len(ran_cmds) == 2 and
      "8000" in " ".join(ran_cmds[0]) and "5173" in " ".join(ran_cmds[1]))

clip_inputs = []
clip_ok = th.copy_to_clipboard(
    "http://192.168.1.10:5173/mobile",
    runner=lambda cmd, **kw: clip_inputs.append(kw.get("input")) or SimpleNamespace(returncode=0),
)
check("F5 copy_to_clipboard sends UTF-16LE text safely",
      clip_ok is True and clip_inputs[0] == "http://192.168.1.10:5173/mobile".encode("utf-16-le"))

icon_path = ROOT / "desktop" / "nexus_ai.ico"
check("F6 generated nexus_ai.ico asset exists and is non-empty",
      icon_path.exists() and icon_path.stat().st_size > 1000)

print(f"\nTOTAL: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
