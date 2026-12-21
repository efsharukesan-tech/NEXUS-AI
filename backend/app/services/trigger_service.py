"""Event-Driven Trigger Chains engine (Phase 7 Step 3).

Safety & architecture invariants:
- Zero extra dependencies; reuses `organizer_service`, `reminder_service`,
  `routine_service`, `watchdog_service.send_windows_toast`, and `psutil`.
- Recursion guard: nested dispatches with `depth >= 1` are blocked and logged
  as `skipped_guard`.
- Per-chain cooldown deduplication prevents action/notification spam.
- `create_organizer_preview` is strictly read-only (never auto-moves files).
- `run_routine` flows through the exact existing LangGraph workflow and 3-level
  safety gate with `source="trigger"` in Observability.
- Starter templates are ALL seeded with `enabled=False`.

Env flags:
- `NEXUS_TRIGGERS_ENABLED` (default `"1"`): `"0"` disables folder loop & hooks.
- `NEXUS_TRIGGERS_TOAST` (default `"1"`): `"0"` suppresses trigger desktop toasts.
"""
import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.agent_workflow import AgentWorkflow
from app.models.routine import Routine
from app.models.trigger import TriggerChain, TriggerExecution
from app.schemas.reminder import ReminderCreate
from app.schemas.trigger import TriggerCreate, TriggerUpdate
from app.services import organizer_service, routine_service, watchdog_service

log = logging.getLogger(__name__)

FOLDER_POLL_INTERVAL_SECONDS = 300  # 5 minutes

VALID_EVENTS = ("watchdog.alert_triggered", "organizer.folder_threshold", "reminder.due")
VALID_ACTIONS = (
    "run_routine",
    "create_organizer_preview",
    "create_reminder",
    "capture_process_snapshot",
    "notify_desktop",
)

NotifierFunc = Callable[[str, str, str], bool]
ProcessProviderFunc = Callable[[int], List[Dict[str, Any]]]


class TriggerError(Exception):
    status_code = 422

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class TriggerNotFound(TriggerError):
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


def _load_json(raw: Optional[str]) -> Dict[str, Any]:
    try:
        data = json.loads(raw or "{}")
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError):
        return {}


def is_triggers_enabled() -> bool:
    raw = os.getenv("NEXUS_TRIGGERS_ENABLED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def is_triggers_toast_enabled() -> bool:
    raw = os.getenv("NEXUS_TRIGGERS_TOAST", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


# ---------------- schema migration & idempotent starter seeding ----------------
def ensure_triggers_schema(engine: Engine) -> None:
    """Non-destructive migration: create trigger tables if missing."""
    TriggerChain.__table__.create(bind=engine, checkfirst=True)
    TriggerExecution.__table__.create(bind=engine, checkfirst=True)


def seed_default_triggers(db: Session) -> int:
    """Seed 3 opt-in starter templates (ALL disabled) ONLY when table is empty."""
    existing = db.scalar(select(func.count(TriggerChain.id))) or 0
    if existing > 0:
        return 0
    downloads_dir = organizer_service.get_default_paths()["downloads"]
    now = _utcnow()
    templates = [
        {
            "name": "Low Battery → Remind to Plug In",
            "description": "Creates a reminder when the watchdog fires a low-battery alert.",
            "event_type": "watchdog.alert_triggered",
            "condition_json": json.dumps({"metric": "battery_percent"}),
            "action_type": "create_reminder",
            "action_config_json": json.dumps({
                "title": "Plug in laptop charger",
                "notes": "Triggered automatically by a low battery watchdog alert.",
                "due_at": "+1m",
                "repeat": "none",
            }),
            "cooldown_minutes": 30,
            "enabled": False,
        },
        {
            "name": "High Memory → Snapshot Top Processes",
            "description": "Captures top CPU/RAM processes when memory usage alerts trigger.",
            "event_type": "watchdog.alert_triggered",
            "condition_json": json.dumps({"metric": "memory_percent"}),
            "action_type": "capture_process_snapshot",
            "action_config_json": json.dumps({"top_n": 5}),
            "cooldown_minutes": 30,
            "enabled": False,
        },
        {
            "name": "Downloads Clutter → Dry-Run Preview",
            "description": "Creates a read-only organizer preview when Downloads has 25+ top-level files.",
            "event_type": "organizer.folder_threshold",
            "condition_json": json.dumps({"source_dir": downloads_dir, "min_files": 25}),
            "action_type": "create_organizer_preview",
            "action_config_json": json.dumps({"source_dir": downloads_dir}),
            "cooldown_minutes": 60,
            "enabled": False,
        },
    ]
    for spec in templates:
        db.add(TriggerChain(**spec, created_at=now, updated_at=now))
    db.commit()
    return len(templates)


# ---------------- serialization ----------------
def serialize_execution(row: TriggerExecution, chain_name: Optional[str] = None) -> Dict[str, Any]:
    name = chain_name
    if name is None and row.chain is not None:
        name = row.chain.name
    return {
        "id": row.id,
        "chain_id": row.chain_id,
        "chain_name": name,
        "event_type": row.event_type,
        "event_payload": _load_json(row.event_payload_json),
        "action_type": row.action_type,
        "status": row.status,
        "result": _load_json(row.result_json),
        "error_message": row.error_message,
        "created_at": row.created_at,
    }


def serialize_chain(db: Session, row: TriggerChain) -> Dict[str, Any]:
    latest = db.scalar(
        select(TriggerExecution)
        .where(TriggerExecution.chain_id == row.id)
        .order_by(TriggerExecution.created_at.desc(), TriggerExecution.id.desc())
        .limit(1)
    )
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "event_type": row.event_type,
        "condition": _load_json(row.condition_json),
        "action_type": row.action_type,
        "action_config": _load_json(row.action_config_json),
        "cooldown_minutes": int(row.cooldown_minutes),
        "enabled": bool(row.enabled),
        "last_triggered_at": row.last_triggered_at,
        "latest_execution": serialize_execution(latest, chain_name=row.name) if latest else None,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


# ---------------- validation ----------------
def _validate_chain_config(
    db: Session,
    event_type: str,
    condition: Dict[str, Any],
    action_type: str,
    action_config: Dict[str, Any],
) -> None:
    if event_type not in VALID_EVENTS:
        raise TriggerError(f"Unsupported event_type '{event_type}'.")
    if action_type not in VALID_ACTIONS:
        raise TriggerError(f"Unsupported action_type '{action_type}'.")

    if event_type == "organizer.folder_threshold":
        min_files = condition.get("min_files", 1)
        try:
            if int(min_files) < 1:
                raise ValueError
        except (TypeError, ValueError):
            raise TriggerError("condition.min_files must be an integer >= 1.") from None
        src = condition.get("source_dir")
        if src:
            try:
                organizer_service.validate_source_dir(src)
            except organizer_service.OrganizerError as exc:
                raise TriggerError(f"Invalid folder path in condition.source_dir: {exc}") from None

    if action_type == "run_routine":
        rid = action_config.get("routine_id")
        if rid is None:
            raise TriggerError("action_config.routine_id is required for 'run_routine'.")
        try:
            rid_int = int(rid)
        except (TypeError, ValueError):
            raise TriggerError("action_config.routine_id must be an integer.") from None
        if db.get(Routine, rid_int) is None:
            raise TriggerError(f"Routine #{rid_int} not found.", status_code=404)

    elif action_type == "create_organizer_preview":
        src = action_config.get("source_dir")
        if src:
            try:
                organizer_service.validate_source_dir(src)
            except organizer_service.OrganizerError as exc:
                raise TriggerError(f"Invalid folder path in action_config.source_dir: {exc}") from None
        elif event_type != "organizer.folder_threshold":
            raise TriggerError("action_config.source_dir is required for 'create_organizer_preview'.")

    elif action_type == "create_reminder":
        title = str(action_config.get("title") or "").strip()
        if not title:
            raise TriggerError("action_config.title is required for 'create_reminder'.")


# ---------------- CRUD ----------------
def list_chains(db: Session) -> List[Dict[str, Any]]:
    rows = db.scalars(select(TriggerChain).order_by(TriggerChain.id.asc())).all()
    return [serialize_chain(db, r) for r in rows]


def get_chain(db: Session, chain_id: int) -> TriggerChain:
    row = db.get(TriggerChain, chain_id)
    if row is None:
        raise TriggerNotFound("Trigger chain not found.")
    return row


def create_chain(db: Session, data: TriggerCreate) -> Dict[str, Any]:
    _validate_chain_config(db, data.event_type, data.condition, data.action_type, data.action_config)
    now = _utcnow()
    row = TriggerChain(
        name=data.name,
        description=data.description,
        event_type=data.event_type,
        condition_json=json.dumps(data.condition, ensure_ascii=False),
        action_type=data.action_type,
        action_config_json=json.dumps(data.action_config, ensure_ascii=False),
        cooldown_minutes=int(data.cooldown_minutes),
        enabled=bool(data.enabled),
        last_triggered_at=None,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return serialize_chain(db, row)


def update_chain(db: Session, chain_id: int, data: TriggerUpdate) -> Dict[str, Any]:
    row = get_chain(db, chain_id)
    new_cond = data.condition if data.condition is not None else _load_json(row.condition_json)
    new_cfg = data.action_config if data.action_config is not None else _load_json(row.action_config_json)
    if data.condition is not None or data.action_config is not None:
        _validate_chain_config(db, row.event_type, new_cond, row.action_type, new_cfg)
        row.condition_json = json.dumps(new_cond, ensure_ascii=False)
        row.action_config_json = json.dumps(new_cfg, ensure_ascii=False)
    if data.name is not None:
        row.name = data.name
    if data.description is not None:
        row.description = data.description
    if data.cooldown_minutes is not None:
        row.cooldown_minutes = int(data.cooldown_minutes)
    if data.enabled is not None:
        row.enabled = bool(data.enabled)
    row.updated_at = _utcnow()
    db.commit()
    db.refresh(row)
    return serialize_chain(db, row)


def delete_chain(db: Session, chain_id: int) -> None:
    row = get_chain(db, chain_id)
    db.delete(row)
    db.commit()


def list_executions(
    db: Session,
    *,
    chain_id: Optional[int] = None,
    status: Optional[str] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit), 200))
    stmt = select(TriggerExecution)
    if chain_id is not None:
        stmt = stmt.where(TriggerExecution.chain_id == int(chain_id))
    if status:
        stmt = stmt.where(TriggerExecution.status == status)
    stmt = stmt.order_by(TriggerExecution.created_at.desc(), TriggerExecution.id.desc()).limit(limit)
    rows = db.scalars(stmt).all()
    return [serialize_execution(r) for r in rows]


# ---------------- condition matching ----------------
def condition_matches(event_type: str, condition: Dict[str, Any], payload: Dict[str, Any]) -> bool:
    if event_type == "watchdog.alert_triggered":
        if condition.get("metric") and payload.get("metric") != condition.get("metric"):
            return False
        if condition.get("severity") and payload.get("severity") != condition.get("severity"):
            return False
        min_val = condition.get("min_observed_value")
        if min_val is not None:
            try:
                if float(payload.get("observed_value", 0)) < float(min_val):
                    return False
            except (TypeError, ValueError):
                return False
        return True

    if event_type == "organizer.folder_threshold":
        cond_dir = condition.get("source_dir")
        pay_dir = payload.get("source_dir")
        if cond_dir and pay_dir:
            norm_cond = os.path.normcase(str(Path(str(cond_dir)).resolve(strict=False)))
            norm_pay = os.path.normcase(str(Path(str(pay_dir)).resolve(strict=False)))
            if norm_cond != norm_pay:
                return False
        try:
            min_files = int(condition.get("min_files", 1))
            observed = int(payload.get("file_count", 0))
        except (TypeError, ValueError):
            return False
        return observed >= min_files

    if event_type == "reminder.due":
        needle = str(condition.get("title_contains") or "").strip().lower()
        if needle and needle not in str(payload.get("title") or "").lower():
            return False
        if condition.get("repeat") and payload.get("repeat") != condition.get("repeat"):
            return False
        return True

    return False


# ---------------- action execution helpers ----------------
def _default_process_snapshot(top_n: int = 5) -> List[Dict[str, Any]]:
    try:
        import psutil
    except Exception:
        return []
    procs: List[Dict[str, Any]] = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
        try:
            info = p.info
            procs.append({
                "pid": int(info.get("pid") or 0),
                "name": str(info.get("name") or "unknown"),
                "cpu_percent": round(float(info.get("cpu_percent") or 0.0), 1),
                "memory_percent": round(float(info.get("memory_percent") or 0.0), 2),
            })
        except Exception:
            continue
    procs.sort(key=lambda item: (item["memory_percent"], item["cpu_percent"]), reverse=True)
    return procs[: max(1, min(int(top_n), 20))]


def _mark_workflow_trigger(db: Session, execution_id: str) -> None:
    wf = db.get(AgentWorkflow, execution_id)
    if wf is None:
        return
    wf.source = "trigger"
    try:
        state = json.loads(wf.state_json or "{}")
        if isinstance(state, dict):
            state["source"] = "trigger"
            wf.state_json = json.dumps(state)
    except (TypeError, ValueError):
        pass


def _execute_action(
    db: Session,
    chain: TriggerChain,
    payload: Dict[str, Any],
    *,
    now_utc: datetime,
    notifier: Optional[NotifierFunc],
    process_provider: Optional[ProcessProviderFunc],
    agent: Any,
) -> tuple[str, Dict[str, Any], Optional[str]]:
    cfg = _load_json(chain.action_config_json)
    action = chain.action_type

    if action == "run_routine":
        routine_id = int(cfg["routine_id"])
        if agent is None:
            from app.routes.agent_routes import get_agent_service
            agent = get_agent_service()
        try:
            state = agent.start_routine(db, routine_id, conversation_id=f"trigger_{chain.id}")
        except routine_service.RoutineError as exc:
            msg = str(exc)
            lowered = msg.lower()
            status = "blocked" if ("restricted" in lowered or "level 3" in lowered or "unknown tool" in lowered) else "error"
            return status, {"routine_id": routine_id}, msg

        exec_id = state["execution_id"]
        _mark_workflow_trigger(db, exec_id)
        db.commit()
        view = routine_service.execution_view(db, exec_id)
        exec_status = view.get("status")
        if exec_status == "waiting_for_approval":
            mapped = "awaiting_approval"
        elif exec_status == "completed":
            mapped = "executed"
        elif exec_status == "blocked":
            mapped = "blocked"
        else:
            mapped = "error"
        return mapped, {"routine_id": routine_id, "execution_id": exec_id, "routine_status": exec_status}, None

    if action == "create_organizer_preview":
        src = cfg.get("source_dir") or payload.get("source_dir")
        if not src:
            return "error", {}, "Missing source_dir for organizer preview."
        run = organizer_service.create_preview_run(db, source_dir=src, rule_id=cfg.get("rule_id"))
        return "executed", {
            "organizer_run_id": run.id,
            "source_dir": run.source_dir,
            "planned_count": run.planned_count,
            "skipped_count": run.skipped_count,
            "status": run.status,
        }, None

    if action == "create_reminder":
        from app.services import reminder_service
        data = ReminderCreate(
            title=str(cfg.get("title") or f"Triggered: {chain.name}")[:200],
            notes=cfg.get("notes"),
            due_at=str(cfg.get("due_at") or "+1m"),
            repeat=cfg.get("repeat") or "none",
        )
        # Note: create_reminder does NOT dispatch trigger events (no recursion).
        rem = reminder_service.create_reminder(db, data, now=now_utc)
        return "executed", {
            "reminder_id": rem.id,
            "title": rem.title,
            "due_at": _as_utc(rem.due_at).isoformat() if rem.due_at else None,
        }, None

    if action == "capture_process_snapshot":
        top_n = int(cfg.get("top_n", 5))
        provider = process_provider if process_provider is not None else _default_process_snapshot
        procs = provider(top_n)
        return "executed", {"top_n": top_n, "processes": procs}, None

    if action == "notify_desktop":
        title = str(cfg.get("title") or f"NEXUS Trigger: {chain.name}")
        message = str(cfg.get("message") or payload.get("message") or f"Event {chain.event_type} matched.")
        severity = str(cfg.get("severity") or payload.get("severity") or "warning")
        notified = False
        if notifier is not None:
            notified = bool(notifier(title, message, severity))
        elif is_triggers_toast_enabled():
            notified = bool(watchdog_service.send_windows_toast(title, message, severity))
        return "executed", {"notified_desktop": notified, "title": title}, None

    return "error", {}, f"Unsupported action_type '{action}'."


# ---------------- core dispatcher ----------------
def _record_execution(
    db: Session,
    chain: TriggerChain,
    event_type: str,
    payload: Dict[str, Any],
    status: str,
    *,
    result: Optional[Dict[str, Any]] = None,
    error_message: Optional[str] = None,
    now_utc: datetime,
) -> TriggerExecution:
    ev = TriggerExecution(
        chain_id=chain.id,
        event_type=event_type,
        event_payload_json=json.dumps(payload, default=str, ensure_ascii=False),
        action_type=chain.action_type,
        status=status,
        result_json=json.dumps(result or {}, default=str, ensure_ascii=False),
        error_message=error_message,
        created_at=now_utc,
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return ev


def dispatch_trigger_event(
    db: Session,
    event_type: str,
    payload: Dict[str, Any],
    *,
    depth: int = 0,
    now: Optional[datetime] = None,
    notifier: Optional[NotifierFunc] = None,
    process_provider: Optional[ProcessProviderFunc] = None,
    agent: Any = None,
    only_chain_id: Optional[int] = None,
) -> List[TriggerExecution]:
    """Match and execute enabled trigger chains for `event_type` with guards."""
    now_utc = _as_utc(now) if now is not None else _utcnow()
    stmt = select(TriggerChain).where(TriggerChain.event_type == event_type)
    if only_chain_id is not None:
        stmt = stmt.where(TriggerChain.id == int(only_chain_id))
    else:
        stmt = stmt.where(TriggerChain.enabled.is_(True))
    chains = list(db.scalars(stmt.order_by(TriggerChain.id.asc())).all())

    executions: List[TriggerExecution] = []
    for chain in chains:
        cond = _load_json(chain.condition_json)
        if not condition_matches(event_type, cond, payload):
            continue

        # 1. Recursion / cascade guard
        if depth >= 1:
            ev = _record_execution(
                db, chain, event_type, payload, "skipped_guard",
                result={"reason": "nested_dispatch_blocked", "depth": depth},
                now_utc=now_utc,
            )
            executions.append(ev)
            continue

        # 2. Per-chain cooldown deduplication
        if chain.last_triggered_at is not None:
            elapsed = (now_utc - _as_utc(chain.last_triggered_at)).total_seconds()
            if elapsed < max(1, int(chain.cooldown_minutes)) * 60:
                ev = _record_execution(
                    db, chain, event_type, payload, "skipped_cooldown",
                    result={"cooldown_minutes": chain.cooldown_minutes},
                    now_utc=now_utc,
                )
                executions.append(ev)
                continue

        # 3. Execute safely in isolation (one failing chain never breaks callers)
        try:
            status, result, err = _execute_action(
                db, chain, payload,
                now_utc=now_utc,
                notifier=notifier,
                process_provider=process_provider,
                agent=agent,
            )
        except Exception as exc:
            log.exception("Trigger chain %s failed", chain.id)
            db.rollback()
            status, result, err = "error", {}, str(exc)[:500]
            chain = db.get(TriggerChain, chain.id)
            if chain is None:
                continue

        if status in ("executed", "awaiting_approval"):
            chain.last_triggered_at = now_utc
            chain.updated_at = now_utc
        ev = _record_execution(
            db, chain, event_type, payload, status,
            result=result, error_message=err, now_utc=now_utc,
        )
        executions.append(ev)
    return executions


# ---------------- test-fire (dry-run default) ----------------
def test_fire_chain(
    db: Session,
    chain_id: int,
    *,
    payload: Optional[Dict[str, Any]] = None,
    dry_run: bool = True,
    confirm: bool = False,
    now: Optional[datetime] = None,
    notifier: Optional[NotifierFunc] = None,
    process_provider: Optional[ProcessProviderFunc] = None,
    agent: Any = None,
) -> Dict[str, Any]:
    chain = get_chain(db, chain_id)
    cond = _load_json(chain.condition_json)
    cfg = _load_json(chain.action_config_json)
    synth = payload if payload is not None else {}
    matched = condition_matches(chain.event_type, cond, synth)

    if dry_run:
        return {
            "chain_id": chain.id,
            "dry_run": True,
            "matched": matched,
            "action_type": chain.action_type,
            "planned_action": cfg,
            "execution": None,
            "message": (
                f"Dry-run: condition matched — would run '{chain.action_type}'."
                if matched
                else "Dry-run: synthetic event did not match this chain's condition."
            ),
        }

    if not confirm:
        raise TriggerError("Real test-fire requires both dry_run=false and confirm=true.", status_code=400)

    if not matched:
        return {
            "chain_id": chain.id,
            "dry_run": False,
            "matched": False,
            "action_type": chain.action_type,
            "planned_action": cfg,
            "execution": None,
            "message": "Synthetic event did not match; nothing executed.",
        }

    execs = dispatch_trigger_event(
        db, chain.event_type, synth,
        depth=0, now=now, notifier=notifier,
        process_provider=process_provider, agent=agent,
        only_chain_id=chain.id,
    )
    ev = serialize_execution(execs[0], chain_name=chain.name) if execs else None
    return {
        "chain_id": chain.id,
        "dry_run": False,
        "matched": True,
        "action_type": chain.action_type,
        "planned_action": cfg,
        "execution": ev,
        "message": f"Test-fire completed with status '{ev['status']}'." if ev else "No execution recorded.",
    }


# ---------------- read-only folder threshold watcher ----------------
def count_top_level_files(source_dir: str) -> tuple[Path, int]:
    """Validate folder safely and count top-level regular non-hidden, non-temp files."""
    root = organizer_service.validate_source_dir(source_dir)
    count = 0
    for entry in os.scandir(root):
        path = Path(entry.path)
        if entry.is_symlink() or organizer_service._is_symlink_or_reparse(path):
            continue
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
        except OSError:
            continue
        if organizer_service._is_hidden_or_system(path):
            continue
        if path.suffix.lower() in organizer_service.IN_PROGRESS_EXTENSIONS:
            continue
        count += 1
    return root, count


def evaluate_folder_thresholds(
    db: Session,
    *,
    now: Optional[datetime] = None,
    notifier: Optional[NotifierFunc] = None,
) -> Dict[str, Any]:
    """Read-only evaluation of all enabled `organizer.folder_threshold` chains."""
    now_utc = _as_utc(now) if now is not None else _utcnow()
    chains = db.scalars(
        select(TriggerChain)
        .where(TriggerChain.event_type == "organizer.folder_threshold")
        .where(TriggerChain.enabled.is_(True))
        .order_by(TriggerChain.id.asc())
    ).all()

    triggered: List[TriggerExecution] = []
    for chain in chains:
        cond = _load_json(chain.condition_json)
        src = cond.get("source_dir")
        if not src:
            continue
        try:
            root, file_count = count_top_level_files(src)
        except organizer_service.OrganizerError as exc:
            ev = _record_execution(
                db, chain, "organizer.folder_threshold", {"source_dir": src},
                "error", error_message=str(exc), now_utc=now_utc,
            )
            triggered.append(ev)
            continue

        min_files = int(cond.get("min_files", 1))
        if file_count >= min_files:
            payload = {"source_dir": str(root), "file_count": file_count, "threshold": min_files}
            evs = dispatch_trigger_event(
                db, "organizer.folder_threshold", payload,
                depth=0, now=now_utc, notifier=notifier, only_chain_id=chain.id,
            )
            triggered.extend(evs)

    return {
        "checked_chains": len(chains),
        "triggered_executions": [serialize_execution(ev) for ev in triggered],
    }


# ---------------- asyncio background polling loop ----------------
async def trigger_loop(
    session_factory: Callable[[], Session],
    stop_event: asyncio.Event,
    poll_seconds: int = FOLDER_POLL_INTERVAL_SECONDS,
) -> None:
    """Periodically evaluate enabled read-only folder threshold chains."""
    lock = asyncio.Lock()
    log.info("NEXUS trigger folder watcher started (interval=%ss)", poll_seconds)
    while not stop_event.is_set():
        try:
            async with lock:
                def _tick() -> int:
                    with session_factory() as db:
                        res = evaluate_folder_thresholds(db)
                        return len(res["triggered_executions"])

                count = await asyncio.to_thread(_tick)
                if count:
                    log.info("NEXUS trigger watcher logged %d execution(s)", count)
        except Exception:
            log.exception("NEXUS trigger watcher tick failed")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_seconds)
        except asyncio.TimeoutError:
            continue
    log.info("NEXUS trigger folder watcher stopped")
