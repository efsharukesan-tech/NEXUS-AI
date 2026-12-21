"""Offline test for Phase 6 Step 2: Proactive System Alerts & Watchdog.

Zero real Windows popups, zero internet, zero Groq calls, zero real psutil spikes.
Uses an in-memory SQLite DB, injected metrics provider, and mock notifier.

Scenarios:
    A  non-destructive schema migration, existing-row preservation, idempotent seeding
    B  CPU/RAM/Disk/Battery threshold triggers, battery charging/absent skips,
       cooldown deduplication, disabled rule skip, notifier failure resilience
    C  /api/alerts/* CRUD, validation, acknowledge single/all, check-now
    D  remote status Bearer auth (401 without token) + alert summary + env flags

Run from the backend folder:  python tests/check_ai_step11.py
"""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["NEXUS_WATCHDOG_ENABLED"] = "0"
os.environ["NEXUS_WATCHDOG_TOAST"] = "0"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401
from app.database import Base, get_db
from app.models.alert import AlertEvent, AlertRule
from app.models.remote import RemotePairingCode, RemoteSession
from app.models.routine import Routine
from app.routes import alerts as alert_routes, remote as remote_routes
from app.services import remote_service as rs, watchdog_service as ws

# ---------- in-memory DB ----------
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(engine)
ws.ensure_watchdog_schema(engine)
rs.ensure_schema(engine)
Session = sessionmaker(bind=engine)

passed = 0
failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"   [{extra}]" if (extra and not cond) else ""))


def db_dep():
    db = Session()
    try:
        yield db
    finally:
        db.close()


api_app = FastAPI()
api_app.include_router(alert_routes.router)
api_app.include_router(remote_routes.router)
api_app.dependency_overrides[get_db] = db_dep
client = TestClient(api_app)
lan_client = TestClient(api_app, client=("192.168.1.42", 55000))


def reset(reseed=True):
    rs.reset_rate_limiter()
    with Session() as db:
        for model in (AlertEvent, AlertRule, RemotePairingCode, RemoteSession, Routine):
            db.query(model).delete()
        db.commit()
        if reseed:
            ws.seed_default_rules(db)


# ==================== SCENARIO A: Schema Migration & Idempotent Seeding ====================
print("\n--- Scenario A: Migration & Idempotent Seeding ---")
reset(reseed=False)
with Session() as db:
    r_keep = Routine(name="Keep Routine", name_key="keep routine", steps_json="[]", is_builtin=False)
    db.add(r_keep)
    db.commit()
    keep_id = r_keep.id

ws.ensure_watchdog_schema(engine)  # idempotent
tables = set(inspect(engine).get_table_names())
rule_cols = {c["name"] for c in inspect(engine).get_columns("alert_rules")}
event_cols = {c["name"] for c in inspect(engine).get_columns("alert_events")}
check("A1 alert_rules and alert_events tables exist with required columns",
      {"alert_rules", "alert_events"} <= tables and
      {"id", "metric", "operator", "threshold", "severity", "cooldown_minutes",
       "desktop_notify", "enabled", "last_triggered_at"} <= rule_cols and
      {"id", "rule_id", "metric", "observed_value", "threshold", "severity",
       "message", "notified_desktop", "acknowledged", "acknowledged_at"} <= event_cols)

with Session() as db:
    first_seed = ws.seed_default_rules(db)
    second_seed = ws.seed_default_rules(db)
    kept = db.get(Routine, keep_id)
    rules = ws.list_rules(db)
check("A2 seed_default_rules creates 4 default rules when empty",
      first_seed == 4 and len(rules) == 4 and
      {r.metric for r in rules} == {"cpu_percent", "memory_percent", "disk_percent", "battery_percent"})
check("A3 seed_default_rules is strictly idempotent and preserves existing rows",
      second_seed == 0 and len(rules) == 4 and kept is not None and kept.name == "Keep Routine")


# ==================== SCENARIO B: Threshold Evaluation, Battery & Cooldown ====================
print("\n--- Scenario B: Thresholds, Battery Skips, Cooldown & Resilience ---")
reset()
toasts = []


def mock_notifier(title, message, severity):
    toasts.append((title, message, severity))
    return True


def make_metrics(cpu=25.0, mem=40.0, disk=50.0, bat=80.0, plugged=True):
    return lambda _db: {
        "cpu_percent": cpu,
        "memory_percent": mem,
        "disk_percent": disk,
        "battery_percent": bat,
        "battery_plugged": plugged,
    }


t0 = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)

with Session() as db:
    # Normal metrics -> zero alerts
    res = ws.evaluate_watchdog_rules(db, metrics_provider=make_metrics(), notifier=mock_notifier, now=t0)
    check("B1 healthy metrics trigger zero alerts", len(res["new_alerts"]) == 0 and len(toasts) == 0)

    # Spike CPU, Memory, Disk + low battery while discharging
    res = ws.evaluate_watchdog_rules(
        db,
        metrics_provider=make_metrics(cpu=95.0, mem=92.5, disk=91.0, bat=15.0, plugged=False),
        notifier=mock_notifier,
        now=t0,
    )
    triggered_metrics = {ev.metric for ev in res["new_alerts"]}
    check("B2 CPU, Memory, Disk, and discharging Battery trigger alerts with toast",
          triggered_metrics == {"cpu_percent", "memory_percent", "disk_percent", "battery_percent"} and
          len(toasts) == 4 and all(ev.notified_desktop for ev in res["new_alerts"]),
          str(triggered_metrics))

    # Repeated spike inside cooldown -> zero new alerts
    toasts.clear()
    res_cd = ws.evaluate_watchdog_rules(
        db,
        metrics_provider=make_metrics(cpu=99.0, mem=98.0, disk=97.0, bat=10.0, plugged=False),
        notifier=mock_notifier,
        now=t0 + timedelta(minutes=5),
    )
    check("B3 cooldown deduplication blocks spam during sustained spikes",
          len(res_cd["new_alerts"]) == 0 and len(toasts) == 0)

    # After 20 minutes: CPU/Mem/Bat (15m cooldown) re-fire, Disk (60m cooldown) stays suppressed
    toasts.clear()
    res_after = ws.evaluate_watchdog_rules(
        db,
        metrics_provider=make_metrics(cpu=95.0, mem=95.0, disk=95.0, bat=12.0, plugged=False),
        notifier=mock_notifier,
        now=t0 + timedelta(minutes=20),
    )
    after_metrics = {ev.metric for ev in res_after["new_alerts"]}
    check("B4 rules re-fire after their own cooldown expires (Disk stays suppressed)",
          after_metrics == {"cpu_percent", "memory_percent", "battery_percent"}, str(after_metrics))

# Battery skipped when plugged in / charging
reset()
with Session() as db:
    res_plug = ws.evaluate_watchdog_rules(
        db,
        metrics_provider=make_metrics(bat=10.0, plugged=True),
        notifier=mock_notifier,
        now=t0,
    )
    check("B5 battery alert skipped when plugged in / charging", len(res_plug["new_alerts"]) == 0)

# Battery skipped when absent
with Session() as db:
    res_nobat = ws.evaluate_watchdog_rules(
        db,
        metrics_provider=make_metrics(bat=None, plugged=None),
        notifier=mock_notifier,
        now=t0,
    )
    check("B6 battery alert skipped when no battery is present", len(res_nobat["new_alerts"]) == 0)

# Disabled rule skipped
reset()
with Session() as db:
    cpu_rule = db.scalar(select(AlertRule).where(AlertRule.metric == "cpu_percent"))
    cpu_rule.enabled = False
    db.commit()
    res_dis = ws.evaluate_watchdog_rules(
        db,
        metrics_provider=make_metrics(cpu=99.0),
        notifier=mock_notifier,
        now=t0,
    )
    check("B7 disabled alert rule is skipped", len(res_dis["new_alerts"]) == 0)

# Notifier failure handled gracefully
reset()


def broken_notifier(_t, _m, _s):
    raise RuntimeError("PowerShell unavailable")


with Session() as db:
    res_err = ws.evaluate_watchdog_rules(
        db,
        metrics_provider=make_metrics(cpu=99.0),
        notifier=broken_notifier,
        now=t0,
    )
    check("B8 notifier exception is caught gracefully and event still persists",
          len(res_err["new_alerts"]) == 1 and res_err["new_alerts"][0].notified_desktop is False)


# ==================== SCENARIO C: /api/alerts CRUD, Ack & check-now ====================
print("\n--- Scenario C: /api/alerts API & Validation ---")
reset()
r_rules = client.get("/api/alerts/rules")
rules_list = r_rules.json()
cpu_id = next(r["id"] for r in rules_list if r["metric"] == "cpu_percent")
check("C1 GET /api/alerts/rules returns 4 seeded rules",
      r_rules.status_code == 200 and len(rules_list) == 4)

r_bad_thresh = client.patch(f"/api/alerts/rules/{cpu_id}", json={"threshold": 150})
r_bad_cd = client.patch(f"/api/alerts/rules/{cpu_id}", json={"cooldown_minutes": 0})
r_missing = client.patch("/api/alerts/rules/999999", json={"threshold": 80})
r_patch = client.patch(
    f"/api/alerts/rules/{cpu_id}",
    json={"threshold": 75, "cooldown_minutes": 10, "severity": "warning", "desktop_notify": False},
)
check("C2 PATCH /api/alerts/rules validates inputs and updates rule cleanly",
      r_bad_thresh.status_code == 422 and r_bad_cd.status_code == 422 and
      r_missing.status_code == 404 and r_patch.status_code == 200 and
      r_patch.json()["threshold"] == 75.0 and r_patch.json()["cooldown_minutes"] == 10 and
      r_patch.json()["desktop_notify"] is False)

# Monkeypatch remote_service.get_remote_system_status for deterministic /check-now
orig_get_status = rs.get_remote_system_status
rs.get_remote_system_status = lambda _db: {
    "app": "NEXUS AI", "version": "0.1.0", "backend": "online", "database": "connected",
    "os": "Windows 11", "cpu_percent": 82.0, "memory_percent": 94.0, "disk_percent": 50.0,
    "battery_percent": 18.0, "battery_plugged": False, "uptime_seconds": 100,
}
try:
    r_chk = client.post("/api/alerts/check-now")
finally:
    pass

chk_data = r_chk.json()
check("C3 POST /api/alerts/check-now evaluates rules and returns snapshot + new_alerts",
      r_chk.status_code == 200 and len(chk_data["new_alerts"]) == 3 and
      chk_data["unacknowledged_count"] == 3 and chk_data["snapshot"]["cpu_percent"] == 82.0,
      r_chk.text)

r_ev_open = client.get("/api/alerts/events?unacknowledged_only=true")
first_ev_id = r_ev_open.json()["events"][0]["id"]
r_ack_one = client.post(f"/api/alerts/events/{first_ev_id}/acknowledge")
r_ack_missing = client.post("/api/alerts/events/999999/acknowledge")
r_ev_after_one = client.get("/api/alerts/events?unacknowledged_only=true")
check("C4 acknowledge single event decrements unacknowledged_count",
      r_ack_one.status_code == 200 and r_ack_one.json()["acknowledged"] is True and
      r_ack_missing.status_code == 404 and r_ev_after_one.json()["unacknowledged_count"] == 2)

r_ack_all = client.post("/api/alerts/events/acknowledge-all")
r_ev_after_all = client.get("/api/alerts/events?unacknowledged_only=true")
check("C5 acknowledge-all clears all remaining open alerts",
      r_ack_all.status_code == 200 and r_ack_all.json()["acknowledged_count"] == 2 and
      r_ev_after_all.json()["unacknowledged_count"] == 0 and len(r_ev_after_all.json()["events"]) == 0)


# ==================== SCENARIO D: Remote Status Integration & Env Flags ====================
print("\n--- Scenario D: Remote Bearer Auth & Env Flags ---")
# Seed one fresh open alert via /check-now after resetting cooldowns
with Session() as db:
    for r in ws.list_rules(db):
        r.last_triggered_at = None
    db.commit()
client.post("/api/alerts/check-now")

r_unauth = lan_client.get("/api/remote/status")
code = client.post("/api/remote/pair/start").json()["code"]
tok = lan_client.post("/api/remote/pair/verify", json={"code": code, "device_name": "Phone"}).json()["token"]
r_auth = lan_client.get("/api/remote/status", headers={"Authorization": f"Bearer {tok}"})
rs.get_remote_system_status = orig_get_status

check("D1 /api/remote/status enforces Bearer auth (401 without token)",
      r_unauth.status_code == 401)
check("D2 authenticated /api/remote/status exposes unacknowledged_alerts_count and active_alerts",
      r_auth.status_code == 200 and r_auth.json()["unacknowledged_alerts_count"] == 3 and
      len(r_auth.json()["active_alerts"]) == 3, r_auth.text)

check("D3 NEXUS_WATCHDOG_ENABLED=0 and NEXUS_WATCHDOG_TOAST=0 disable loop and toasts",
      ws.is_watchdog_enabled() is False and ws.is_toast_enabled() is False)

print(f"\nTOTAL: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
