"""Smart Reminders & Offline Daily Briefing service (Phase 7 Step 1).

Zero extra dependencies — reuses `watchdog_service.send_windows_toast` for
desktop notifications and runs a lightweight `asyncio` loop in FastAPI lifespan.

Env flags:
- `NEXUS_REMINDERS_ENABLED` (default `"1"`): `"0"` disables the background loop.
- `NEXUS_REMINDERS_TOAST` (default `"1"`): `"0"` suppresses reminder toasts.
"""
import asyncio
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.reminder import Reminder
from app.models.scheduled_routine import ScheduledRoutine
from app.models.task import Task
from app.schemas.reminder import ReminderCreate, ReminderUpdate
from app.services import scheduler_service, watchdog_service

log = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 30
VALID_REPEATS = ("none", "daily", "weekdays")
VALID_STATUSES = ("pending", "fired", "done", "snoozed")

_REL_RE = re.compile(r"^\+\s*(\d+)\s*(m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)$", re.IGNORECASE)
_DAY_TIME_RE = re.compile(r"^(today|tomorrow)(?:\s+([01]?\d|2[0-3]):([0-5]\d))?$", re.IGNORECASE)

NotifierFunc = Callable[[str, str, str], bool]


class ReminderError(Exception):
    status_code = 422

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class ReminderNotFound(ReminderError):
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


def _local_tz():
    return datetime.now().astimezone().tzinfo


def is_reminders_enabled() -> bool:
    raw = os.getenv("NEXUS_REMINDERS_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def is_reminder_toast_enabled() -> bool:
    raw = os.getenv("NEXUS_REMINDERS_TOAST", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


# ---------------- schema migration ----------------
def ensure_reminders_schema(engine: Engine) -> None:
    """Non-destructive migration: create `reminders` table if missing."""
    Reminder.__table__.create(bind=engine, checkfirst=True)


# ---------------- quick-time parser & repeat math ----------------
def parse_due_time(raw: str, now: Optional[datetime] = None) -> datetime:
    """Parse quick local offsets (`+15m`, `+2h`, `tomorrow 09:00`) or ISO timestamps into UTC.

    Raises `ReminderError` (422) on blank, malformed, or non-positive relative offsets.
    """
    if raw is None or not str(raw).strip():
        raise ReminderError("due_at cannot be empty.")

    text = str(raw).strip()
    ref_utc = _as_utc(now) if now is not None else _utcnow()
    ref_local = ref_utc.astimezone(_local_tz()) if now is None else (
        now if now.tzinfo is not None else now.replace(tzinfo=_local_tz())
    )

    # 1. Relative offset: +15m, +2h, +1d
    m_rel = _REL_RE.match(text)
    if m_rel:
        amount = int(m_rel.group(1))
        unit = m_rel.group(2).lower()
        if amount < 1:
            raise ReminderError("Relative reminder offset must be at least 1.")
        if unit.startswith("m"):
            target = ref_local + timedelta(minutes=amount)
        elif unit.startswith("h"):
            target = ref_local + timedelta(hours=amount)
        else:
            target = ref_local + timedelta(days=amount)
        return target.astimezone(timezone.utc)

    # 2. Natural local shorthand: today HH:MM / tomorrow [HH:MM]
    m_day = _DAY_TIME_RE.match(text)
    if m_day:
        word = m_day.group(1).lower()
        hour = int(m_day.group(2)) if m_day.group(2) is not None else 9
        minute = int(m_day.group(3)) if m_day.group(3) is not None else 0
        base = ref_local + (timedelta(days=1) if word == "tomorrow" else timedelta(days=0))
        target = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return target.astimezone(timezone.utc)

    # 3. ISO 8601 datetime (supports trailing 'Z' and space separator)
    iso = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed = datetime.fromisoformat(iso)
    except ValueError:
        raise ReminderError(
            "Invalid due_at format. Use '+15m', '+2h', 'tomorrow 09:00', or an ISO datetime."
        ) from None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ref_local.tzinfo)
    return parsed.astimezone(timezone.utc)


def next_repeat_due(due_at: datetime, repeat: str, now: Optional[datetime] = None) -> datetime:
    """Roll a repeating reminder (`daily` / `weekdays`) forward strictly past `now`."""
    ref_utc = _as_utc(now) if now is not None else _utcnow()
    tz = now.tzinfo if (now is not None and now.tzinfo is not None) else _local_tz()
    candidate = _as_utc(due_at).astimezone(tz)
    ref_local = ref_utc.astimezone(tz)

    candidate += timedelta(days=1)
    while candidate <= ref_local:
        candidate += timedelta(days=1)

    if repeat == "weekdays":
        while candidate.weekday() >= 5:
            candidate += timedelta(days=1)

    return candidate.astimezone(timezone.utc)


# ---------------- due-count & firing runner ----------------
def count_due_reminders(db: Session, now: Optional[datetime] = None) -> int:
    now_utc = _as_utc(now) if now is not None else _utcnow()
    rows = db.scalars(select(Reminder).where(Reminder.status.in_(("pending", "snoozed", "fired")))).all()
    count = 0
    for row in rows:
        if row.status == "fired":
            count += 1
        else:
            due = _as_utc(row.due_at)
            if due is not None and due <= now_utc:
                count += 1
    return count


def _send_toast_safe(
    title: str,
    message: str,
    notifier: Optional[NotifierFunc],
) -> bool:
    if notifier is not None:
        try:
            return bool(notifier(title, message, "warning"))
        except Exception:
            log.warning("Reminder notifier raised an exception", exc_info=True)
            return False
    if not is_reminder_toast_enabled():
        return False
    try:
        return bool(watchdog_service.send_windows_toast(title, message, "warning"))
    except Exception:
        log.warning("Reminder toast failed", exc_info=True)
        return False


def fire_due_reminders(
    db: Session,
    notifier: Optional[NotifierFunc] = None,
    now: Optional[datetime] = None,
) -> List[Reminder]:
    """Fire due `pending`/`snoozed` reminders once, advancing repeating schedules."""
    now_utc = _as_utc(now) if now is not None else _utcnow()
    candidates = db.scalars(
        select(Reminder)
        .where(Reminder.status.in_(("pending", "snoozed")))
        .order_by(Reminder.due_at.asc(), Reminder.id.asc())
    ).all()

    fired_rows: List[Reminder] = []
    for row in candidates:
        due = _as_utc(row.due_at)
        if due is None or due > now_utc:
            continue

        msg = row.title if not row.notes else f"{row.title} — {row.notes}"
        notified = _send_toast_safe("NEXUS AI Reminder", msg, notifier)

        row.fired_at = now_utc
        row.notified_desktop = notified
        row.updated_at = now_utc

        if row.repeat in ("daily", "weekdays"):
            row.due_at = next_repeat_due(due, row.repeat, now=now if now is not None else now_utc)
            row.status = "pending"
        else:
            row.status = "fired"

        fired_rows.append(row)

    if fired_rows:
        db.commit()
        for row in fired_rows:
            db.refresh(row)
        # Emit reactive trigger events safely (no-op when disabled)
        try:
            from app.services import trigger_service
            if trigger_service.is_triggers_enabled():
                for row in fired_rows:
                    trigger_service.dispatch_trigger_event(
                        db,
                        "reminder.due",
                        {
                            "reminder_id": row.id,
                            "title": row.title,
                            "notes": row.notes,
                            "repeat": row.repeat,
                        },
                        depth=0,
                        now=now_utc,
                        notifier=notifier,
                    )
        except Exception:
            log.warning("Trigger dispatch failed after reminders fired", exc_info=True)
    return fired_rows


# ---------------- CRUD & lifecycle ----------------
def list_reminders(
    db: Session,
    *,
    status: Optional[str] = None,
    include_done: bool = False,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    if status and status not in VALID_STATUSES:
        raise ReminderError(f"Unknown reminder status '{status}'.")
    stmt = select(Reminder)
    if status:
        stmt = stmt.where(Reminder.status == status)
    elif not include_done:
        stmt = stmt.where(Reminder.status != "done")
    stmt = stmt.order_by(Reminder.due_at.asc(), Reminder.id.asc())
    rows = list(db.scalars(stmt).all())
    return {
        "reminders": rows,
        "due_count": count_due_reminders(db, now=now),
    }


def upcoming_summary(db: Session, limit: int = 5, now: Optional[datetime] = None) -> Dict[str, Any]:
    rows = list(
        db.scalars(
            select(Reminder)
            .where(Reminder.status != "done")
            .order_by(Reminder.due_at.asc(), Reminder.id.asc())
            .limit(max(1, min(limit, 20)))
        ).all()
    )
    return {
        "due_reminders_count": count_due_reminders(db, now=now),
        "upcoming_reminders": rows,
    }


def get_reminder(db: Session, reminder_id: int) -> Reminder:
    row = db.get(Reminder, reminder_id)
    if row is None:
        raise ReminderNotFound("Reminder not found.")
    return row


def create_reminder(db: Session, data: ReminderCreate, now: Optional[datetime] = None) -> Reminder:
    now_utc = _as_utc(now) if now is not None else _utcnow()
    due_utc = parse_due_time(data.due_at, now=now)
    row = Reminder(
        title=data.title,
        notes=data.notes,
        due_at=due_utc,
        repeat=data.repeat,
        status="pending",
        notified_desktop=False,
        created_at=now_utc,
        updated_at=now_utc,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def update_reminder(
    db: Session,
    reminder_id: int,
    data: ReminderUpdate,
    now: Optional[datetime] = None,
) -> Reminder:
    row = get_reminder(db, reminder_id)
    if data.title is not None:
        row.title = data.title
    if data.notes is not None:
        row.notes = data.notes
    if data.repeat is not None:
        row.repeat = data.repeat
    if data.due_at is not None:
        row.due_at = parse_due_time(data.due_at, now=now)
        if row.status == "fired":
            row.status = "pending"
    row.updated_at = _as_utc(now) if now is not None else _utcnow()
    db.commit()
    db.refresh(row)
    return row


def complete_reminder(db: Session, reminder_id: int, now: Optional[datetime] = None) -> Reminder:
    row = get_reminder(db, reminder_id)
    now_utc = _as_utc(now) if now is not None else _utcnow()
    row.status = "done"
    row.completed_at = now_utc
    row.updated_at = now_utc
    db.commit()
    db.refresh(row)
    return row


def snooze_reminder(
    db: Session,
    reminder_id: int,
    minutes: int = 15,
    now: Optional[datetime] = None,
) -> Reminder:
    if minutes < 1 or minutes > 1440:
        raise ReminderError("Snooze minutes must be between 1 and 1440.")
    row = get_reminder(db, reminder_id)
    now_utc = _as_utc(now) if now is not None else _utcnow()
    row.due_at = now_utc + timedelta(minutes=int(minutes))
    row.status = "snoozed"
    row.updated_at = now_utc
    db.commit()
    db.refresh(row)
    return row


def delete_reminder(db: Session, reminder_id: int) -> None:
    row = get_reminder(db, reminder_id)
    db.delete(row)
    db.commit()


# ---------------- offline Daily Briefing aggregator ----------------
def _greeting_for_hour(hour: int) -> str:
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


def build_daily_briefing(db: Session, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Pure SQL/Python daily briefing snapshot (zero LLM calls, instant load)."""
    now_utc = _as_utc(now) if now is not None else _utcnow()
    tz = now.tzinfo if (now is not None and now.tzinfo is not None) else _local_tz()
    now_local = now_utc.astimezone(tz)
    end_of_day_local = now_local.replace(hour=23, minute=59, second=59, microsecond=999999)
    end_of_day_utc = end_of_day_local.astimezone(timezone.utc)

    # 1. Pending Daily Tasks
    pending_tasks_all = list(
        db.scalars(select(Task).where(Task.completed.is_(False)).order_by(Task.id.desc())).all()
    )
    pending_tasks = [
        {"id": t.id, "title": t.title, "completed": bool(t.completed), "created_at": t.created_at}
        for t in pending_tasks_all[:8]
    ]

    # 2. Scheduled Routines
    enabled_schedules = list(
        db.scalars(
            select(ScheduledRoutine)
            .where(ScheduledRoutine.enabled.is_(True))
            .where(ScheduledRoutine.next_run_at.is_not(None))
            .order_by(ScheduledRoutine.next_run_at.asc(), ScheduledRoutine.id.asc())
        ).all()
    )
    next_schedule = (
        scheduler_service.serialize_schedule(db, enabled_schedules[0]) if enabled_schedules else None
    )
    today_schedules = [
        scheduler_service.serialize_schedule(db, s)
        for s in enabled_schedules
        if (_as_utc(s.next_run_at) or end_of_day_utc) <= end_of_day_utc
    ]

    # 3. Overdue / Due & Today Reminders
    open_reminders = list(
        db.scalars(
            select(Reminder)
            .where(Reminder.status != "done")
            .order_by(Reminder.due_at.asc(), Reminder.id.asc())
        ).all()
    )
    overdue_reminders: List[Reminder] = []
    today_reminders: List[Reminder] = []
    for r in open_reminders:
        due = _as_utc(r.due_at)
        if r.status == "fired" or (due is not None and due <= now_utc):
            overdue_reminders.append(r)
        elif due is not None and due <= end_of_day_utc:
            today_reminders.append(r)

    # 4. Unacknowledged Watchdog Alerts
    unack_alerts = watchdog_service.count_unacknowledged(db)

    return {
        "greeting": _greeting_for_hour(now_local.hour),
        "generated_at": now_utc,
        "pending_tasks_count": len(pending_tasks_all),
        "pending_tasks": pending_tasks,
        "next_schedule": next_schedule,
        "today_schedules": today_schedules,
        "due_reminders_count": len(overdue_reminders),
        "overdue_reminders": overdue_reminders,
        "today_reminders": today_reminders,
        "unacknowledged_alerts_count": unack_alerts,
    }


# ---------------- asyncio background polling loop ----------------
async def reminder_loop(
    session_factory: Callable[[], Session],
    stop_event: asyncio.Event,
    poll_seconds: int = POLL_INTERVAL_SECONDS,
) -> None:
    """Poll due reminders periodically until `stop_event` is set."""
    lock = asyncio.Lock()
    log.info("NEXUS reminder loop started (interval=%ss)", poll_seconds)
    while not stop_event.is_set():
        try:
            async with lock:
                def _tick() -> int:
                    with session_factory() as db:
                        fired = fire_due_reminders(db)
                        return len(fired)

                count = await asyncio.to_thread(_tick)
                if count:
                    log.info("NEXUS fired %d due reminder(s)", count)
        except Exception:
            log.exception("NEXUS reminder tick failed")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_seconds)
        except asyncio.TimeoutError:
            continue
    log.info("NEXUS reminder loop stopped")
