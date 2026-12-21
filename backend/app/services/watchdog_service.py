"""Proactive System Alerts & Watchdog service (Phase 6 Step 2).

Reuses `remote_service.get_remote_system_status` to read CPU, memory, disk, and
battery metrics with zero duplicated psutil logic and zero heavy dependencies.

Env flags:
- `NEXUS_WATCHDOG_ENABLED` (default `"1"`): `"0"` disables the background loop.
- `NEXUS_WATCHDOG_TOAST` (default `"1"`): `"0"` suppresses Windows desktop toasts.
"""
import asyncio
import html
import logging
import os
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.alert import AlertEvent, AlertRule
from app.schemas.alert import AlertRuleUpdate
from app.services import remote_service

log = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 60

_METRIC_LABELS = {
    "cpu_percent": "CPU usage",
    "memory_percent": "Memory usage",
    "disk_percent": "Disk usage",
    "battery_percent": "Battery level",
}

DEFAULT_RULES: List[Dict[str, Any]] = [
    {
        "metric": "cpu_percent",
        "operator": ">=",
        "threshold": 90.0,
        "severity": "critical",
        "cooldown_minutes": 15,
        "desktop_notify": True,
        "enabled": True,
    },
    {
        "metric": "memory_percent",
        "operator": ">=",
        "threshold": 90.0,
        "severity": "warning",
        "cooldown_minutes": 15,
        "desktop_notify": True,
        "enabled": True,
    },
    {
        "metric": "disk_percent",
        "operator": ">=",
        "threshold": 90.0,
        "severity": "warning",
        "cooldown_minutes": 60,
        "desktop_notify": True,
        "enabled": True,
    },
    {
        "metric": "battery_percent",
        "operator": "<=",
        "threshold": 20.0,
        "severity": "warning",
        "cooldown_minutes": 15,
        "desktop_notify": True,
        "enabled": True,
    },
]

MetricsProvider = Callable[[Session], Dict[str, Any]]
NotifierFunc = Callable[[str, str, str], bool]


class WatchdogError(Exception):
    status_code = 400

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class WatchdogNotFound(WatchdogError):
    status_code = 404


# ---------------- time & env helpers ----------------
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_watchdog_enabled() -> bool:
    raw = os.getenv("NEXUS_WATCHDOG_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def is_toast_enabled() -> bool:
    raw = os.getenv("NEXUS_WATCHDOG_TOAST", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


# ---------------- schema migration & idempotent seeding ----------------
def ensure_watchdog_schema(engine: Engine) -> None:
    """Non-destructive migration: create `alert_rules` and `alert_events` if missing."""
    AlertRule.__table__.create(bind=engine, checkfirst=True)
    AlertEvent.__table__.create(bind=engine, checkfirst=True)


def seed_default_rules(db: Session) -> int:
    """Seed sensible default alert rules ONLY when `alert_rules` is completely empty."""
    existing = db.scalar(select(func.count(AlertRule.id))) or 0
    if existing > 0:
        return 0
    now = _utcnow()
    for spec in DEFAULT_RULES:
        db.add(AlertRule(**spec, created_at=now, updated_at=now))
    db.commit()
    return len(DEFAULT_RULES)


# ---------------- Windows desktop toast notification ----------------
def send_windows_toast(title: str, message: str, severity: str = "warning") -> bool:
    """Best-effort non-blocking Windows toast notification via PowerShell.

    Silently skips when `NEXUS_WATCHDOG_TOAST=0`, on non-Windows OSes, or if
    PowerShell returns an error/times out. Never raises.
    """
    if not is_toast_enabled() or sys.platform != "win32":
        return False

    safe_title = html.escape(f"[{severity.upper()}] {title}")[:120]
    safe_msg = html.escape(message)[:240]
    ps_script = (
        "$ErrorActionPreference = 'Stop';"
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
        f"$xml = New-Object Windows.Data.Xml.Dom.XmlDocument;"
        f"$xml.LoadXml('<toast><visual><binding template=\"ToastText02\"><text id=\"1\">{safe_title}</text><text id=\"2\">{safe_msg}</text></binding></visual></toast>');"
        "$toast = New-Object Windows.UI.Notifications.ToastNotification $xml;"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('NEXUS AI').Show($toast);"
    )
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            timeout=5,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        log.warning("Windows toast notification failed", exc_info=True)
        return False


# ---------------- snapshot & rule evaluation ----------------
def read_metrics_snapshot(db: Session, metrics_provider: Optional[MetricsProvider] = None) -> Dict[str, Any]:
    raw = metrics_provider(db) if metrics_provider is not None else remote_service.get_remote_system_status(db)
    battery_raw = raw.get("battery_percent")
    plugged_raw = raw.get("battery_plugged")
    return {
        "cpu_percent": round(float(raw.get("cpu_percent", 0.0)), 1),
        "memory_percent": round(float(raw.get("memory_percent", 0.0)), 1),
        "disk_percent": round(float(raw.get("disk_percent", 0.0)), 1),
        "battery_percent": round(float(battery_raw), 1) if battery_raw is not None else None,
        "battery_plugged": bool(plugged_raw) if plugged_raw is not None else None,
    }


def _condition_met(operator: str, observed: float, threshold: float) -> bool:
    if operator == ">=":
        return observed >= threshold
    if operator == "<=":
        return observed <= threshold
    return False


def _format_message(metric: str, operator: str, observed: float, threshold: float) -> str:
    label = _METRIC_LABELS.get(metric, metric)
    if metric == "battery_percent":
        return f"{label} is low at {observed:.1f}% (threshold {operator} {threshold:.1f}%, discharging)."
    return f"{label} reached {observed:.1f}% (threshold {operator} {threshold:.1f}%)."


def evaluate_watchdog_rules(
    db: Session,
    metrics_provider: Optional[MetricsProvider] = None,
    notifier: Optional[NotifierFunc] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Evaluate all enabled rules once, respecting cooldowns and battery state."""
    now_utc = _as_utc(now) if now is not None else _utcnow()
    snapshot = read_metrics_snapshot(db, metrics_provider=metrics_provider)
    rules = db.scalars(
        select(AlertRule).where(AlertRule.enabled.is_(True)).order_by(AlertRule.id.asc())
    ).all()

    notify_fn = notifier if notifier is not None else send_windows_toast
    new_events: List[AlertEvent] = []

    for rule in rules:
        observed = snapshot.get(rule.metric)
        if observed is None:
            continue
        # Battery alert only applies while discharging / not plugged in.
        if rule.metric == "battery_percent" and snapshot.get("battery_plugged") is True:
            continue

        if not _condition_met(rule.operator, float(observed), float(rule.threshold)):
            continue

        # Cooldown deduplication.
        if rule.last_triggered_at is not None:
            elapsed = (now_utc - _as_utc(rule.last_triggered_at)).total_seconds()
            if elapsed < max(1, int(rule.cooldown_minutes)) * 60:
                continue

        message = _format_message(rule.metric, rule.operator, float(observed), float(rule.threshold))
        notified = False
        if rule.desktop_notify:
            try:
                notified = bool(notify_fn("NEXUS AI Watchdog", message, rule.severity))
            except Exception:
                log.warning("Watchdog notifier raised an exception for rule %s", rule.id, exc_info=True)
                notified = False

        event = AlertEvent(
            rule_id=rule.id,
            metric=rule.metric,
            observed_value=float(observed),
            threshold=float(rule.threshold),
            severity=rule.severity,
            message=message,
            notified_desktop=notified,
            acknowledged=False,
            acknowledged_at=None,
            created_at=now_utc,
        )
        rule.last_triggered_at = now_utc
        rule.updated_at = now_utc
        db.add(event)
        new_events.append(event)

    if new_events:
        db.commit()
        for ev in new_events:
            db.refresh(ev)
        # Emit reactive trigger events safely (no-op when disabled)
        try:
            from app.services import trigger_service
            if trigger_service.is_triggers_enabled():
                for ev in new_events:
                    trigger_service.dispatch_trigger_event(
                        db,
                        "watchdog.alert_triggered",
                        {
                            "alert_event_id": ev.id,
                            "metric": ev.metric,
                            "observed_value": ev.observed_value,
                            "threshold": ev.threshold,
                            "severity": ev.severity,
                            "message": ev.message,
                        },
                        depth=0,
                        now=now_utc,
                        notifier=notifier,
                    )
        except Exception:
            log.warning("Trigger dispatch failed after watchdog alerts", exc_info=True)

    return {
        "snapshot": snapshot,
        "new_alerts": new_events,
        "unacknowledged_count": count_unacknowledged(db),
    }


# ---------------- CRUD & acknowledgment helpers ----------------
def list_rules(db: Session) -> List[AlertRule]:
    return list(db.scalars(select(AlertRule).order_by(AlertRule.id.asc())).all())


def update_rule(db: Session, rule_id: int, data: AlertRuleUpdate) -> AlertRule:
    rule = db.get(AlertRule, rule_id)
    if rule is None:
        raise WatchdogNotFound("Alert rule not found.")
    if data.threshold is not None:
        rule.threshold = float(data.threshold)
    if data.cooldown_minutes is not None:
        rule.cooldown_minutes = int(data.cooldown_minutes)
    if data.severity is not None:
        rule.severity = data.severity
    if data.desktop_notify is not None:
        rule.desktop_notify = bool(data.desktop_notify)
    if data.enabled is not None:
        rule.enabled = bool(data.enabled)
    rule.updated_at = _utcnow()
    db.commit()
    db.refresh(rule)
    return rule


def count_unacknowledged(db: Session) -> int:
    return int(
        db.scalar(select(func.count(AlertEvent.id)).where(AlertEvent.acknowledged.is_(False))) or 0
    )


def list_events(
    db: Session,
    *,
    unacknowledged_only: bool = False,
    limit: int = 50,
) -> Dict[str, Any]:
    limit = max(1, min(int(limit), 200))
    stmt = select(AlertEvent)
    if unacknowledged_only:
        stmt = stmt.where(AlertEvent.acknowledged.is_(False))
    stmt = stmt.order_by(AlertEvent.created_at.desc(), AlertEvent.id.desc()).limit(limit)
    events = list(db.scalars(stmt).all())
    return {
        "events": events,
        "unacknowledged_count": count_unacknowledged(db),
    }


def unacknowledged_summary(db: Session, limit: int = 5) -> Dict[str, Any]:
    return list_events(db, unacknowledged_only=True, limit=limit)


def acknowledge_event(db: Session, event_id: int) -> AlertEvent:
    event = db.get(AlertEvent, event_id)
    if event is None:
        raise WatchdogNotFound("Alert event not found.")
    if not event.acknowledged:
        event.acknowledged = True
        event.acknowledged_at = _utcnow()
        db.commit()
        db.refresh(event)
    return event


def acknowledge_all_events(db: Session) -> int:
    now = _utcnow()
    rows = db.scalars(select(AlertEvent).where(AlertEvent.acknowledged.is_(False))).all()
    count = 0
    for row in rows:
        row.acknowledged = True
        row.acknowledged_at = now
        count += 1
    if count:
        db.commit()
    return count


# ---------------- asyncio background polling loop ----------------
async def watchdog_loop(
    session_factory: Callable[[], Session],
    stop_event: asyncio.Event,
    poll_seconds: int = POLL_INTERVAL_SECONDS,
) -> None:
    """Poll system metrics periodically and evaluate watchdog alert rules."""
    lock = asyncio.Lock()
    log.info("NEXUS watchdog loop started (interval=%ss)", poll_seconds)
    while not stop_event.is_set():
        try:
            async with lock:
                def _tick() -> int:
                    with session_factory() as db:
                        res = evaluate_watchdog_rules(db)
                        return len(res["new_alerts"])

                count = await asyncio.to_thread(_tick)
                if count:
                    log.warning("NEXUS watchdog triggered %d alert(s)", count)
        except Exception:
            log.exception("NEXUS watchdog tick failed")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_seconds)
        except asyncio.TimeoutError:
            continue
    log.info("NEXUS watchdog loop stopped")
