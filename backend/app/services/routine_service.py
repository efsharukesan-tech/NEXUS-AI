"""Smart routine storage, validation and built-in seeding (Phase 4 Step 3).

A routine only stores real tool names and arguments; it never executes anything
itself. Execution always goes through the existing workflow graph, which calls
`execute_action` and therefore the existing permission system.

Validation is intentionally independent of the frontend: it runs when a routine
is created or edited, again when `run_routine` is called, and again when the
execution starts. A routine loaded from an old database can therefore never
introduce an unknown tool, bad arguments or a Level 3 action.
"""
import json
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.tool_schemas import ToolArgumentError, ToolCatalog
from app.automation.permissions import ACTION_PERMISSIONS, PermissionLevel
from app.automation.registry import TOOL_REGISTRY
from app.models.agent_workflow import AgentWorkflow
from app.models.routine import Routine
from app.schemas.routine import (
    CATEGORY_CHOICES,
    ICON_CHOICES,
    MAX_STEPS,
    RoutineCreate,
    RoutineUpdate,
)
from app.tools.app_controller import ALLOWED_APPS, APP_ALIASES

LEVEL_1 = PermissionLevel.LEVEL_1_SAFE.value
LEVEL_2 = PermissionLevel.LEVEL_2_CONFIRM.value
LEVEL_3 = PermissionLevel.LEVEL_3_RESTRICTED.value
_LEVEL_RANK = {LEVEL_1: 1, LEVEL_2: 2, LEVEL_3: 3}
_APP_TOOLS = frozenset({"open_app", "close_app", "check_app_running"})

# Built once from the real registry, exactly like the AI tool catalog.
_CATALOG = ToolCatalog(TOOL_REGISTRY)


class RoutineError(Exception):
    status_code = 422

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class RoutineNotFound(RoutineError):
    status_code = 404


class RoutineForbidden(RoutineError):
    status_code = 403


class RoutineConflict(RoutineError):
    status_code = 409


# ---------------------------------------------------------------------------
# Built-ins
# ---------------------------------------------------------------------------
def ensure_schema(bind) -> None:
    """Create the routines table on new and existing databases. Non-destructive."""
    Routine.__table__.create(bind=bind, checkfirst=True)


def _step(action: str, label: str, **arguments: Any) -> Dict[str, Any]:
    return {"action": action, "label": label, "arguments": arguments}


# Only real tools from `app.automation.registry` are used here, and only Level 1
# ones, so a single click can never stall on an approval. App names are the
# portable keys from `ALLOWED_APPS`, never machine-specific paths.
BUILTIN_ROUTINES: List[Dict[str, Any]] = [
    {
        "name": "Coding Mode",
        "description": "Opens VS Code and Chrome, then checks your system status so you can start coding right away.",
        "icon": "code",
        "category": "productivity",
        "steps": [
            _step("open_app", "Open VS Code", app_name="vscode"),
            _step("open_app", "Open Chrome", app_name="chrome"),
            _step("get_system_status", "Check system status"),
        ],
    },
    {
        "name": "System Health Check",
        "description": "Checks CPU, memory, disk and battery, then lists the apps that are currently running.",
        "icon": "activity",
        "category": "system",
        "steps": [
            _step("get_system_status", "Check CPU, memory, disk and battery"),
            _step("list_running_apps", "List running apps"),
        ],
    },
    {
        "name": "Focus Mode",
        "description": "Checks your system, shows what is running, and opens a blank Notepad for distraction-free notes.",
        "icon": "target",
        "category": "focus",
        "steps": [
            _step("get_system_status", "Check system load"),
            _step("list_running_apps", "Show what is running"),
            _step("open_app", "Open Notepad for notes", app_name="notepad"),
        ],
    },
    {
        "name": "Quick Workspace",
        "description": "Opens Chrome, VS Code and File Explorer for a ready-to-go desktop in one click.",
        "icon": "layers",
        "category": "productivity",
        "steps": [
            _step("open_app", "Open Chrome", app_name="chrome"),
            _step("open_app", "Open VS Code", app_name="vscode"),
            _step("open_app", "Open File Explorer", app_name="explorer"),
        ],
    },
]

BUILTIN_NAMES = tuple(item["name"] for item in BUILTIN_ROUTINES)


def parse_steps(row: Routine) -> List[Dict[str, Any]]:
    try:
        steps = json.loads(row.steps_json or "[]")
    except (TypeError, ValueError):
        return []
    return [step for step in steps if isinstance(step, dict)]


def seed_builtins(db: Session) -> int:
    """Insert the built-in routines only into an empty table.

    Restarting the app can therefore never duplicate them, and user-created
    routines are never overwritten or removed. Returns how many rows were added.
    """
    count = db.scalar(select(func.count()).select_from(Routine)) or 0
    if count:
        return 0

    for item in BUILTIN_ROUTINES:
        db.add(Routine(
            name=item["name"],
            name_key=item["name"].casefold(),
            description=item["description"],
            icon=item["icon"],
            category=item["category"],
            steps_json=json.dumps(item["steps"]),
            is_builtin=True,
        ))
    try:
        db.commit()
    except IntegrityError:
        # A second process seeded first; unique name_key makes that harmless.
        db.rollback()
        return 0
    return len(BUILTIN_ROUTINES)


# ---------------------------------------------------------------------------
# Validation (shared by create, update, list snapshot and execution)
# ---------------------------------------------------------------------------
def _level_of(action: str) -> str:
    level = ACTION_PERMISSIONS.get(action)
    return level.value if level is not None else LEVEL_3


def _allowed_app(value: Any, index: int, action: str) -> str:
    raw = str(value or "").strip()
    key = APP_ALIASES.get(raw.lower(), raw.lower())
    if key not in ALLOWED_APPS:
        raise RoutineError(
            f"Step {index} ({action}): '{raw}' is not an approved app. "
            f"Allowed: {', '.join(sorted(ALLOWED_APPS))}."
        )
    return key


def _app_display(key: str) -> str:
    info = ALLOWED_APPS.get(key) or {}
    return info.get("display_name") or key


def default_label(action: str, arguments: Optional[Dict[str, Any]] = None) -> str:
    args = arguments or {}
    app = _app_display(str(args.get("app_name") or ""))
    labels = {
        "open_app": f"Open {app}",
        "close_app": f"Close {app}",
        "check_app_running": f"Check whether {app} is running",
        "list_running_apps": "List running apps",
        "get_system_status": "Check system status",
        "list_files": "List files",
        "search_files": "Search files",
        "get_file_info": "Get file info",
        "create_folder": "Create folder",
        "create_file": "Create file",
        "rename_file": "Rename file",
        "move_file": "Move file",
        "browser_open": "Open website",
        "browser_search": "Search the web",
        "browser_title": "Read the page title",
        "browser_screenshot": "Capture the browser page",
        "browser_close": "Close the automation browser",
        "desktop_screenshot": "Capture the desktop",
        "desktop_type": "Type text",
        "desktop_shortcut": "Press a keyboard shortcut",
    }
    return labels.get(action) or action.replace("_", " ").capitalize()


def _step_parts(step: Any) -> Tuple[str, Dict[str, Any], Optional[str]]:
    if isinstance(step, dict):
        action = step.get("action") or ""
        args = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
        label = step.get("label")
    else:
        action = getattr(step, "action", "") or ""
        args = dict(getattr(step, "arguments", None) or {})
        label = getattr(step, "label", None)
    return str(action).strip().lower(), dict(args), label


def validate_steps(steps: List[Any]) -> List[Dict[str, Any]]:
    """Return normalised, safe steps or raise RoutineError (422)."""
    if not steps:
        raise RoutineError("A routine needs at least one step.")
    if len(steps) > MAX_STEPS:
        raise RoutineError(f"A routine can have at most {MAX_STEPS} steps.")

    cleaned: List[Dict[str, Any]] = []
    for index, step in enumerate(steps, 1):
        action, arguments, label = _step_parts(step)
        level = ACTION_PERMISSIONS.get(action)
        if level == PermissionLevel.LEVEL_3_RESTRICTED:
            raise RoutineError(
                f"Step {index}: '{action}' is a restricted action and can never run in a routine.")
        if action not in TOOL_REGISTRY:
            raise RoutineError(f"Step {index}: unknown tool '{action}'.")
        if level is None:
            raise RoutineError(f"Step {index}: tool '{action}' is not available for routines.")

        try:
            arguments = _CATALOG.validate(action, arguments)
        except ToolArgumentError as exc:
            raise RoutineError(f"Step {index} ({action}): {exc}") from None
        if action in _APP_TOOLS:
            arguments["app_name"] = _allowed_app(arguments.get("app_name"), index, action)

        if label is not None:
            label = " ".join(str(label).split())[:80] or None
        cleaned.append({
            "action": action,
            "arguments": arguments,
            "label": label or default_label(action, arguments),
        })
    return cleaned


def get_runnable(db: Session, routine_id: int) -> Tuple[Routine, List[Dict[str, Any]]]:
    """Load a routine and re-validate it immediately before execution."""
    row = get_routine(db, routine_id)
    try:
        steps = validate_steps(parse_steps(row))
    except RoutineError as exc:
        raise RoutineError(f"Routine '{row.name}' cannot run: {exc}") from None
    return row, steps


# ---------------------------------------------------------------------------
# Snapshots for the API
# ---------------------------------------------------------------------------
def snapshot(row: Routine) -> Dict[str, Any]:
    steps = []
    available = True
    highest = LEVEL_1
    raw_steps = parse_steps(row)
    for step in raw_steps:
        action = str(step.get("action") or "").strip().lower()
        arguments = step.get("arguments") if isinstance(step.get("arguments"), dict) else {}
        level = _level_of(action)
        highest = level if _LEVEL_RANK[level] > _LEVEL_RANK[highest] else highest

        allowed = action in TOOL_REGISTRY and action in ACTION_PERMISSIONS and level != LEVEL_3
        reason = None
        if not allowed:
            reason = "This tool is not available for routines."
        else:
            try:
                arguments = _CATALOG.validate(action, arguments)
                if action in _APP_TOOLS:
                    _allowed_app(arguments.get("app_name"), 0, action)
            except (ToolArgumentError, RoutineError) as exc:
                allowed, reason = False, str(exc)
        available = available and allowed
        steps.append({
            "action": action,
            "arguments": arguments,
            "label": step.get("label") or default_label(action, arguments),
            "level": level,
            "allowed": allowed,
            "reason": reason,
        })

    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "icon": row.icon,
        "category": row.category,
        "is_builtin": bool(row.is_builtin),
        "steps": steps,
        "step_count": len(steps),
        "level": highest,
        "available": bool(steps) and available,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def tool_catalog() -> List[Dict[str, Any]]:
    """The builder's picker: real tools with real arguments and levels."""
    out: List[Dict[str, Any]] = []
    for spec in _CATALOG.specs():
        fn = spec["function"]
        name = fn["name"]
        params = fn.get("parameters") or {}
        props = params.get("properties") or {}
        required = set(params.get("required") or [])
        level = _level_of(name)

        args = []
        for arg_name, prop in props.items():
            arg_type = prop.get("type")
            if not arg_type:
                alternatives = prop.get("anyOf") or []
                arg_type = next((a.get("type") for a in alternatives
                                 if a.get("type") and a.get("type") != "null"), "string")
            args.append({
                "name": arg_name,
                "type": arg_type or "string",
                "required": arg_name in required,
                "enum": list(prop.get("enum") or []),
                "description": prop.get("description") or "",
                "default": prop.get("default"),
            })

        out.append({
            "name": name,
            "description": fn.get("description") or "",
            "level": level,
            "allowed": name in TOOL_REGISTRY and level != LEVEL_3,
            "args": args,
            "app_choices": sorted(ALLOWED_APPS) if "app_name" in props else [],
        })
    return out


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------
def list_routines(db: Session) -> List[Dict[str, Any]]:
    rows = db.scalars(
        select(Routine).order_by(Routine.is_builtin.desc(), Routine.created_at.asc(), Routine.id.asc())
    ).all()
    return [snapshot(row) for row in rows]


def get_routine(db: Session, routine_id: int) -> Routine:
    row = db.get(Routine, routine_id)
    if row is None:
        raise RoutineNotFound("Routine not found")
    return row


def _name_key(name: str) -> str:
    return " ".join(name.split()).casefold()


def _name_taken(db: Session, name_key: str, exclude_id: Optional[int] = None) -> bool:
    query = select(Routine.id).where(Routine.name_key == name_key)
    if exclude_id is not None:
        query = query.where(Routine.id != exclude_id)
    return db.scalar(query) is not None


def create_routine(db: Session, data: RoutineCreate) -> Dict[str, Any]:
    name_key = _name_key(data.name)
    if _name_taken(db, name_key):
        raise RoutineConflict(f"A routine named '{data.name}' already exists.")

    row = Routine(
        name=data.name,
        name_key=name_key,
        description=data.description,
        icon=data.icon,
        category=data.category,
        steps_json=json.dumps(validate_steps(data.steps)),
        is_builtin=False,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise RoutineConflict(f"A routine named '{data.name}' already exists.") from None
    db.refresh(row)
    return snapshot(row)


def update_routine(db: Session, routine_id: int, data: RoutineUpdate) -> Dict[str, Any]:
    row = get_routine(db, routine_id)
    if row.is_builtin:
        raise RoutineForbidden("Built-in routines cannot be edited. Duplicate it as a custom routine instead.")

    changes = data.model_dump(exclude_unset=True)
    if not changes:
        raise RoutineError("Nothing to update.", 400)

    if "name" in changes:
        name_key = _name_key(changes["name"])
        if _name_taken(db, name_key, exclude_id=row.id):
            raise RoutineConflict(f"A routine named '{changes['name']}' already exists.")
        row.name, row.name_key = changes["name"], name_key
    if "description" in changes:
        row.description = changes["description"]
    if "icon" in changes:
        row.icon = changes["icon"]
    if "category" in changes:
        row.category = changes["category"]
    if "steps" in changes:
        row.steps_json = json.dumps(validate_steps(changes["steps"]))

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise RoutineConflict("Another routine already uses that name.") from None
    db.refresh(row)
    return snapshot(row)


def delete_routine(db: Session, routine_id: int) -> None:
    row = get_routine(db, routine_id)
    if row.is_builtin:
        raise RoutineForbidden("Built-in routines cannot be deleted.")
    db.delete(row)
    db.commit()


def available_icons() -> List[str]:
    return list(ICON_CHOICES)


def available_categories() -> List[str]:
    return list(CATEGORY_CHOICES)


# ---------------------------------------------------------------------------
# Execution views (the persisted routine workflow, labelled with routine steps)
# ---------------------------------------------------------------------------
_WORKFLOW_STATUS = {
    "running": "running",
    "awaiting_approval": "waiting_for_approval",
    "processing": "running",
    "completed": "completed",
    "reply": "completed",
    "blocked": "blocked",
    "cancelled": "cancelled",
    "expired": "cancelled",
    "error": "failed",
    "failed": "failed",
    "partial": "failed",
}

_STEP_STATUS = {
    "success": "completed",
    "failed": "failed",
    "invalid_arguments": "failed",
    "blocked": "blocked",
    "cancelled": "cancelled",
    "skipped": "skipped",
    "pending": "pending",
}


def _state_of(row: AgentWorkflow) -> Dict[str, Any]:
    try:
        state = json.loads(row.state_json or "{}")
    except (TypeError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _execution_payload(row: AgentWorkflow, state: Dict[str, Any], routine: Optional[Routine]) -> Dict[str, Any]:
    definitions = parse_steps(routine) if routine else []
    runs = list(state.get("runs") or [])
    awaiting = row.status == "awaiting_approval"
    total = max(len(definitions), len(runs))
    steps = []

    for index in range(total):
        definition = definitions[index] if index < len(definitions) else {}
        run = runs[index] if index < len(runs) else {}
        action = run.get("action") or definition.get("action") or "?"
        arguments = run.get("arguments") or definition.get("arguments") or {}
        raw_status = str(run.get("status") or "pending")
        if raw_status == "confirmation_required":
            status = "waiting_confirmation" if awaiting else "cancelled"
        else:
            status = _STEP_STATUS.get(raw_status, "failed")
        steps.append({
            "index": index + 1,
            "action": action,
            "label": definition.get("label") or default_label(action, arguments),
            "arguments": arguments,
            "status": status,
            "message": run.get("message") or None,
        })

    return {
        "execution_id": row.execution_id,
        "routine_id": int(row.routine_id),
        "routine_name": row.routine_name or (routine.name if routine else ""),
        "status": _WORKFLOW_STATUS.get(row.status, "failed"),
        "current_step": sum(1 for step in steps if step["status"] != "pending"),
        "total_steps": total,
        "steps": steps,
        "pending_action": state.get("pending_action") if awaiting else None,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def execution_view(db: Session, execution_id: str) -> Dict[str, Any]:
    row = db.get(AgentWorkflow, execution_id)
    if row is None or row.routine_id is None:
        raise RoutineNotFound("Routine execution not found")
    return _execution_payload(row, _state_of(row), db.get(Routine, row.routine_id))


def list_executions(db: Session, limit: int = 20) -> List[Dict[str, Any]]:
    limit = max(1, min(int(limit), 100))
    rows = db.scalars(
        select(AgentWorkflow)
        .where(AgentWorkflow.routine_id.isnot(None))
        .order_by(AgentWorkflow.created_at.desc(), AgentWorkflow.execution_id.desc())
        .limit(limit)
    ).all()
    return [_execution_payload(row, _state_of(row), db.get(Routine, row.routine_id)) for row in rows]
