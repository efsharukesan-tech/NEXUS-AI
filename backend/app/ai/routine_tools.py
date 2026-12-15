"""AI tools for Smart Routines: list_routines and run_routine.

They are internal Level 1 tools like the memory tools: they only read NEXUS's own
routine table and then hand the routine to the existing workflow graph. No laptop
action is executed here, so `permissions.py` stays untouched. Every routine step
still goes through `execute_action` and its normal permission decision.

The function bodies below are only signatures/docstrings; `ToolCatalog` builds the
real model schemas from them, exactly like the Phase 2 tools.
"""
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.workflow_state import plan_from_state
from app.models.routine import Routine
from app.services import routine_service


def list_routines():
    """List the saved Smart Routines (1-click modes) with their ids, names, steps and availability."""


def run_routine(routine: str):
    """Start one saved Smart Routine by its exact name or id from list_routines. Do not imitate its steps."""


ROUTINE_REGISTRY = {"list_routines": list_routines, "run_routine": run_routine}


def _res(ok: bool, message: str, data: Any = None,
         delegated: Optional[dict] = None) -> Dict[str, Any]:
    result = {"success": ok, "action": "", "status": "success" if ok else "failed",
              "permission_level": "internal", "message": message,
              "requires_confirmation": False, "data": data}
    if delegated is not None:
        # Kept out of `data` on purpose: the confirmation token must not be fed
        # back into the model transcript.
        result["delegated"] = delegated
    return result


def _list_items(db: Session) -> list:
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "category": row["category"],
            "builtin": row["is_builtin"],
            "steps": row["step_count"],
            "level": row["level"],
            "available": row["available"],
        }
        for row in routine_service.list_routines(db)
    ]


def _match(db: Session, query: Any) -> Tuple[Optional[Routine], list]:
    """Exact id or exact (case-insensitive) name. Never guesses a similar name."""
    rows = list(db.scalars(select(Routine)).all())
    text = " ".join(str(query or "").split())
    if not text:
        return None, rows
    if text.isdigit():
        for row in rows:
            if row.id == int(text):
                return row, rows
    key = text.casefold()
    matches = [row for row in rows if row.name_key == key]
    if len(matches) == 1:
        return matches[0], rows
    return None, rows


def run_routine_tool(db: Session, name: str, params: Dict[str, Any], service,
                     conversation_id: str = "default") -> Dict[str, Any]:
    if name == "list_routines":
        items = _list_items(db)
        message = f"{len(items)} routines available." if items else "No routines are available."
        return _res(True, message, items)

    if name == "run_routine":
        row, rows = _match(db, params.get("routine"))
        if row is None:
            names = ", ".join(r.name for r in rows) or "none"
            return _res(False, f"I couldn't find that routine. Available routines: {names}. "
                               "Use list_routines to check the exact name or id.")
        try:
            state = service.start_routine(db, row.id, conversation_id=conversation_id)
        except routine_service.RoutineError as exc:
            return _res(False, str(exc))

        status = state.get("status") or "failed"
        data = {"execution_id": state.get("execution_id"), "routine_id": row.id,
                "routine_name": row.name, "status": status}
        if status == "awaiting_approval":
            data["status"] = "waiting_for_approval"
            return _res(True, state.get("reply") or f"{row.name} needs your approval.", data,
                        delegated={
                            "execution_id": state.get("execution_id"),
                            "pending_action": state.get("pending_action"),
                            "plan": plan_from_state(state),
                        })
        if status in ("completed", "reply"):
            data["status"] = "completed"
            return _res(True, state.get("reply") or f"{row.name} finished.", data)
        return _res(False, state.get("reply") or f"{row.name} stopped ({status}).", data)

    return _res(False, f"Unknown routine tool '{name}'.")
