"""Automated background routine scheduler (Phase 6 Step 1).

Zero extra dependencies — pure-Python `asyncio` polling loop integrated into
FastAPI's lifespan. Controlled by `NEXUS_SCHEDULER_ENABLED` (default `"1"`).

Security & safety guarantees:
- Every scheduled run goes through the existing Smart Routine / LangGraph runner
  (`agent.start_routine`) and is tagged with `source="scheduler"`.
- Level 1 steps auto-run; Level 2 steps pause unattended with
  `last_status="awaiting_approval"` (NEVER auto-approved); Level 3 stays blocked.
- Duplicate-run guard: `next_run_at` is advanced and committed BEFORE invoking
  the routine so overlapping ticks or slow runs never fire the same slot twice.
"""
import asyncio
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.agent_workflow import AgentWorkflow
from app.models.routine import Routine
from app.models.scheduled_routine import ScheduledRoutine
from app.schemas.schedule import ScheduleCreate, ScheduleUpdate
from app.services import routine_service

log = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 30
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_VALID_TYPES = ("daily", "weekdays", "interval")


class SchedulerError(Exception):
    status_code = 422

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class SchedulerNotFound(SchedulerError):
    status_code = 404


# ---------------- schema migration ----------------
def ensure_scheduler_schema(engine: Engine) -> None:
    """Non-destructive migration: create `scheduled_routines` if missing."""
    ScheduledRoutine.__table__.create(bind=engine, checkfirst=True)


# ---------------- time & schedule calculation ----------------
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_db_utc(dt: datetime) -> datetime:
    """Normalize any datetime to aware UTC for consistent SQLite storage."""
    if dt.tzinfo is None:
        local_tz = datetime.now().astimezone().tzinfo
        return dt.replace(tzinfo=local_tz).astimezone(timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_hhmm(time_of_day: Optional[str]) -> tuple[int, int]:
    if not time_of_day or not _TIME_RE.match(time_of_day.strip()):
        raise SchedulerError("time_of_day must be in 24-hour HH:MM format (e.g. 09:30).")
    hour, minute = time_of_day.strip().split(":")
    return int(hour), int(minute)


def compute_next_run(
    schedule_type: str,
    time_of_day: Optional[str] = None,
    interval_minutes: Optional[int] = None,
    now: Optional[datetime] = None,
) -> datetime:
    """Compute the next run datetime strictly after `now` in `now`'s timezone.

    - `daily`: next occurrence of local `HH:MM` (today if still ahead, else tomorrow).
    - `weekdays`: next Mon–Fri occurrence of local `HH:MM` (rolls Sat/Sun to Monday).
    - `interval`: `now + timedelta(minutes=interval_minutes)` (`>= 1`).
    """
    if schedule_type not in _VALID_TYPES:
        raise SchedulerError(f"Unsupported schedule_type '{schedule_type}'.")

    ref = now if now is not None else datetime.now().astimezone()

    if schedule_type == "interval":
        if interval_minutes is None or int(interval_minutes) < 1:
            raise SchedulerError("interval_minutes must be at least 1.")
        return ref + timedelta(minutes=int(interval_minutes))

    hour, minute = _parse_hhmm(time_of_day)
    candidate = ref.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= ref:
        candidate += timedelta(days=1)

    if schedule_type == "weekdays":
        # Monday=0 .. Friday=4, Saturday=5, Sunday=6
        while candidate.weekday() >= 5:
            candidate += timedelta(days=1)

    return candidate


def _next_run_utc(
    schedule_type: str,
    time_of_day: Optional[str],
    interval_minutes: Optional[int],
    now: Optional[datetime] = None,
) -> datetime:
    ref_local = _as_utc(now).astimezone() if now is not None else datetime.now().astimezone()
    nxt_local = compute_next_run(schedule_type, time_of_day, interval_minutes, now=ref_local)
    return _to_db_utc(nxt_local)


# ---------------- serialization ----------------
def serialize_schedule(db: Session, row: ScheduledRoutine) -> Dict[str, Any]:
    routine = db.get(Routine, row.routine_id)
    routine_name = routine.name if routine else f"Routine #{row.routine_id}"
    routine_level = routine_service.snapshot(routine)["level"] if routine else "LEVEL_1_SAFE"
    return {
        "id": row.id,
        "routine_id": row.routine_id,
        "routine_name": routine_name,
        "routine_level": routine_level,
        "label": row.label,
        "schedule_type": row.schedule_type,
        "time_of_day": row.time_of_day,
        "interval_minutes": row.interval_minutes,
        "enabled": bool(row.enabled),
        "last_run_at": row.last_run_at,
        "next_run_at": row.next_run_at,
        "last_status": row.last_status,
        "last_error": row.last_error,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


# ---------------- CRUD ----------------
def list_schedules(db: Session) -> List[Dict[str, Any]]:
    rows = db.scalars(
        select(ScheduledRoutine).order_by(ScheduledRoutine.enabled.desc(), ScheduledRoutine.next_run_at.asc(), ScheduledRoutine.id.desc())
    ).all()
    return [serialize_schedule(db, row) for row in rows]


def get_schedule(db: Session, schedule_id: int) -> ScheduledRoutine:
    row = db.get(ScheduledRoutine, schedule_id)
    if row is None:
        raise SchedulerNotFound("Schedule not found.")
    return row


def create_schedule(db: Session, data: ScheduleCreate, now: Optional[datetime] = None) -> Dict[str, Any]:
    routine = db.get(Routine, data.routine_id)
    if routine is None:
        raise SchedulerNotFound(f"Routine #{data.routine_id} not found.")

    label = data.label or routine.name
    now_utc = _as_utc(now) if now is not None else _utcnow()
    next_run = (
        _next_run_utc(data.schedule_type, data.time_of_day, data.interval_minutes, now=now_utc)
        if data.enabled
        else None
    )

    row = ScheduledRoutine(
        routine_id=routine.id,
        label=label,
        schedule_type=data.schedule_type,
        time_of_day=data.time_of_day,
        interval_minutes=data.interval_minutes,
        enabled=bool(data.enabled),
        last_run_at=None,
        next_run_at=next_run,
        last_status="pending",
        last_error=None,
        created_at=now_utc,
        updated_at=now_utc,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return serialize_schedule(db, row)


def update_schedule(
    db: Session,
    schedule_id: int,
    data: ScheduleUpdate,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    row = get_schedule(db, schedule_id)
    now_utc = _as_utc(now) if now is not None else _utcnow()

    timing_changed = False
    was_enabled = bool(row.enabled)

    if data.label is not None:
        row.label = data.label

    new_type = data.schedule_type if data.schedule_type is not None else row.schedule_type
    new_time = data.time_of_day if data.time_of_day is not None else row.time_of_day
    new_interval = data.interval_minutes if data.interval_minutes is not None else row.interval_minutes

    if data.schedule_type is not None or data.time_of_day is not None or data.interval_minutes is not None:
        if new_type in ("daily", "weekdays"):
            _parse_hhmm(new_time)
            new_interval = None
        else:
            if new_interval is None or int(new_interval) < 1:
                raise SchedulerError("interval_minutes (>= 1) is required for 'interval' schedules.")
            new_time = None
        if (new_type, new_time, new_interval) != (row.schedule_type, row.time_of_day, row.interval_minutes):
            row.schedule_type = new_type
            row.time_of_day = new_time
            row.interval_minutes = new_interval
            timing_changed = True

    if data.enabled is not None:
        row.enabled = bool(data.enabled)

    if not row.enabled:
        row.next_run_at = None
    elif timing_changed or not was_enabled or row.next_run_at is None:
        row.next_run_at = _next_run_utc(
            row.schedule_type, row.time_of_day, row.interval_minutes, now=now_utc
        )

    row.updated_at = now_utc
    db.commit()
    db.refresh(row)
    return serialize_schedule(db, row)


def delete_schedule(db: Session, schedule_id: int) -> None:
    row = get_schedule(db, schedule_id)
    db.delete(row)
    db.commit()


# ---------------- execution through existing LangGraph safety gate ----------------
def _mark_workflow_scheduler(db: Session, execution_id: str) -> None:
    wf = db.get(AgentWorkflow, execution_id)
    if wf is None:
        return
    wf.source = "scheduler"
    try:
        state = json.loads(wf.state_json or "{}")
        if isinstance(state, dict):
            state["source"] = "scheduler"
            wf.state_json = json.dumps(state)
    except (TypeError, ValueError):
        pass


def _execute_schedule_row(
    db: Session,
    agent: Any,
    row: ScheduledRoutine,
    *,
    now_utc: datetime,
    advance_next: bool,
) -> Dict[str, Any]:
    """Execute one schedule safely with duplicate-run prevention."""
    # Duplicate-run guard: persist next_run_at + last_run_at BEFORE running the routine.
    row.last_run_at = now_utc
    if advance_next and row.enabled:
        row.next_run_at = _next_run_utc(
            row.schedule_type, row.time_of_day, row.interval_minutes, now=now_utc
        )
    row.updated_at = now_utc
    db.commit()

    execution_view: Optional[Dict[str, Any]] = None
    try:
        state = agent.start_routine(db, row.routine_id, conversation_id=f"scheduler_{row.id}")
        execution_id = state["execution_id"]
        _mark_workflow_scheduler(db, execution_id)
        db.commit()
        execution_view = routine_service.execution_view(db, execution_id)
        exec_status = execution_view.get("status")
        if exec_status == "waiting_for_approval":
            row.last_status = "awaiting_approval"
            row.last_error = None
        elif exec_status == "completed":
            row.last_status = "success"
            row.last_error = None
        elif exec_status == "blocked":
            row.last_status = "error"
            row.last_error = "Blocked by security permission gate (Level 3)."
        else:
            row.last_status = "error"
            row.last_error = f"Routine ended with status '{exec_status}'."
    except Exception as exc:
        log.exception("scheduled routine %s failed", row.id)
        db.rollback()
        row = db.get(ScheduledRoutine, row.id)
        if row is not None:
            row.last_status = "error"
            row.last_error = str(exc)[:500]
            row.updated_at = _utcnow()
            db.commit()
        if not advance_next:
            raise
        raise SchedulerError(str(exc), status_code=500) from exc

    row.updated_at = _utcnow()
    db.commit()
    db.refresh(row)
    return {
        "schedule": serialize_schedule(db, row),
        "execution": execution_view,
    }


def run_schedule_now(
    db: Session,
    agent: Any,
    schedule_id: int,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Manually trigger a schedule immediately without altering its future slot."""
    row = get_schedule(db, schedule_id)
    now_utc = _as_utc(now) if now is not None else _utcnow()
    try:
        return _execute_schedule_row(db, agent, row, now_utc=now_utc, advance_next=False)
    except routine_service.RoutineError as exc:
        raise SchedulerError(str(exc), status_code=exc.status_code) from None


def run_due_schedules(
    db: Session,
    agent: Any,
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Find and execute every enabled schedule whose `next_run_at <= now`."""
    now_utc = _as_utc(now) if now is not None else _utcnow()
    candidates = db.scalars(
        select(ScheduledRoutine)
        .where(ScheduledRoutine.enabled.is_(True))
        .where(ScheduledRoutine.next_run_at.is_not(None))
        .order_by(ScheduledRoutine.next_run_at.asc(), ScheduledRoutine.id.asc())
    ).all()

    results: List[Dict[str, Any]] = []
    for row in candidates:
        due_at = _as_utc(row.next_run_at)
        if due_at is None or due_at > now_utc:
            continue
        try:
            res = _execute_schedule_row(db, agent, row, now_utc=now_utc, advance_next=True)
            results.append(res)
        except SchedulerError as exc:
            results.append({"schedule": serialize_schedule(db, row), "execution": None, "error": str(exc)})
    return results


# ---------------- asyncio background polling loop ----------------
def is_scheduler_enabled() -> bool:
    raw = os.getenv("NEXUS_SCHEDULER_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


async def scheduler_loop(
    session_factory: Callable[[], Session],
    agent_provider: Callable[[], Any],
    stop_event: asyncio.Event,
    poll_seconds: int = POLL_INTERVAL_SECONDS,
) -> None:
    """Poll due schedules periodically until `stop_event` is set."""
    lock = asyncio.Lock()
    log.info("NEXUS scheduler loop started (interval=%ss)", poll_seconds)
    while not stop_event.is_set():
        try:
            async with lock:
                def _tick() -> int:
                    with session_factory() as db:
                        # Skip instantiating agent if no schedules are enabled/due.
                        now_utc = _utcnow()
                        rows = db.scalars(
                            select(ScheduledRoutine)
                            .where(ScheduledRoutine.enabled.is_(True))
                            .where(ScheduledRoutine.next_run_at.is_not(None))
                        ).all()
                        if not any((_as_utc(r.next_run_at) or now_utc) <= now_utc and r.next_run_at is not None for r in rows):
                            return 0
                        agent = agent_provider()
                        fired = run_due_schedules(db, agent, now=now_utc)
                        return len(fired)

                count = await asyncio.to_thread(_tick)
                if count:
                    log.info("NEXUS scheduler executed %d due routine(s)", count)
        except Exception:
            log.exception("NEXUS scheduler tick failed")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_seconds)
        except asyncio.TimeoutError:
            continue
    log.info("NEXUS scheduler loop stopped")
