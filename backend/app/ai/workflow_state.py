"""Durable workflow state + plan view for the Phase 4 Step 2 auto-resume workflow.

Nothing here talks to the database or to LangGraph; this module only defines the
shape of the state that is checkpointed, plus the small pure helpers shared by the
graph, the persistence layer and the API routes.
"""
import hashlib
import json
from typing import Any, List, Optional, TypedDict

RESULT_CHARS = 3000
DATA_CHARS = 20000

# Statuses that mean "this workflow will not continue without a new user action".
TERMINAL_STATUSES = frozenset({"completed", "reply", "blocked", "error", "cancelled",
                               "partial", "expired", "failed"})


class WorkflowState(TypedDict, total=False):
    """The exact thing that is checkpointed after every graph node."""

    thread_id: str
    execution_id: str
    conversation_id: str
    command: str
    # "chat" for a model-driven request, "routine" for a 1-click run, "replay"
    # for a safe replay of previously recorded tool steps.
    source: str
    routine_id: Optional[int]
    routine_name: Optional[str]
    replayed_from_execution_id: Optional[str]

    # LLM transcript, including the assistant tool_calls and every tool result.
    messages: List[dict]
    # Tool run records; this is the source of the public plan array.
    runs: List[dict]
    # Tool calls of the current model reply that have not been consumed yet.
    queue: List[dict]

    model_calls: int
    segment_calls: int
    started_at: float
    deadline: float

    status: str
    reply: str
    final_response: str
    execution_error: Optional[str]

    # Server-side approval binding: exact action, arguments, step and signature.
    pending_approval: Optional[dict]
    # Client-safe approval card (same fields as the legacy pending_action).
    pending_action: Optional[dict]
    approved_result: Optional[dict]
    # Set when a chat turn starts a routine that pauses for approval. The routine
    # owns the approval token; this workflow only carries it to the UI.
    delegated_pending: Optional[dict]
    delegated_execution_id: Optional[str]
    delegated_plan: List[dict]

    completed_steps: List[int]
    cancelled_steps: List[int]
    failed_steps: List[int]
    blocked_steps: List[int]
    skipped_steps: List[int]
    cancelled_resources: List[list]

    next_action: str


def jsonable(obj: Any) -> Any:
    return json.loads(json.dumps(obj, default=str))


def capped(data: Any) -> Any:
    if data is None:
        return None
    s = json.dumps(data, default=str)
    if len(s) > DATA_CHARS:
        return {"note": "Result too large to display", "preview": s[:2000]}
    return json.loads(s)


def run_record(action: str, params: dict, res: dict) -> dict:
    return {
        "action": action,
        "arguments": jsonable(params),
        "status": str(res.get("status", "failed")),
        "success": bool(res.get("success", False)),
        "message": str(res.get("message", "")),
        "permission_level": res.get("permission_level"),
        "data": capped(res.get("data")),
    }


def describe(action: str, params: dict) -> str:
    args = ", ".join(f"{k}={v}" for k, v in (params or {}).items())
    return f"{action.replace('_', ' ')}" + (f" ({args})" if args else "")


def step_signature(execution_id: str, step_index: int, action: str, arguments: dict) -> str:
    """Binds an approval to one exact action at one exact position of one workflow."""
    payload = json.dumps(
        {"e": execution_id, "i": step_index, "a": action, "p": arguments or {}},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def permission_number(value: Any) -> Optional[int]:
    """Map legacy permission names (or ints) to the 1/2/3 telemetry scale."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value in (1, 2, 3) else None
    text = str(value).strip().upper()
    if text in ("1", "2", "3"):
        return int(text)
    if text == "INTERNAL" or "LEVEL_1" in text or "SAFE" in text:
        return 1
    if "LEVEL_2" in text or "CONFIRM" in text:
        return 2
    if "LEVEL_3" in text or "RESTRICTED" in text:
        return 3
    return None


def is_terminal(state: dict) -> bool:
    return state.get("status") in TERMINAL_STATUSES


def new_workflow_state(
    execution_id: str,
    thread_id: str,
    conversation_id: str,
    command: str,
    messages: List[dict],
    started_at: float,
    deadline: float,
) -> WorkflowState:
    return {
        "thread_id": thread_id,
        "execution_id": execution_id,
        "conversation_id": conversation_id,
        "command": command,
        "source": "chat",
        "routine_id": None,
        "routine_name": None,
        "replayed_from_execution_id": None,
        "messages": messages,
        "runs": [],
        "queue": [],
        "model_calls": 0,
        "segment_calls": 0,
        "started_at": started_at,
        "deadline": deadline,
        "status": "running",
        "reply": "",
        "final_response": "",
        "execution_error": None,
        "pending_approval": None,
        "pending_action": None,
        "approved_result": None,
        "delegated_pending": None,
        "delegated_execution_id": None,
        "delegated_plan": [],
        "completed_steps": [],
        "cancelled_steps": [],
        "failed_steps": [],
        "blocked_steps": [],
        "skipped_steps": [],
        "cancelled_resources": [],
        "next_action": "load_step",
    }


def _pending_arguments(entry: dict) -> dict:
    if isinstance(entry.get("params"), dict):
        return entry["params"]
    raw = entry.get("raw_arguments")
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _plan_rows(runs: List[dict], pending_state: Optional[str] = None) -> List[dict]:
    rows: List[dict] = []
    for i, r in enumerate(runs, 1):
        st = r.get("status")
        desc = describe(r.get("action", "?"), r.get("arguments") or {})
        msg = (r.get("message") or "").strip()
        if st == "success":
            status, summary = "completed", msg or desc
        elif st == "confirmation_required":
            if pending_state in (None, "waiting", "awaiting_approval"):
                status, summary = "waiting_confirmation", f"Needs your approval: {desc}"
            else:
                status = "cancelled"
                summary = f"Not run ({'approval expired' if pending_state == 'expired' else 'not approved'}): {desc}"
        elif st == "blocked":
            status, summary = "blocked", msg or f"Blocked: {desc}"
        elif st == "cancelled":
            status, summary = "cancelled", f"Cancelled: {desc}"
        elif st == "skipped":
            status, summary = "skipped", msg or f"Skipped: {desc}"
        elif st == "pending":
            status, summary = "pending", msg or f"Pending: {desc}"
        else:
            status, summary = "failed", msg or f"Failed: {desc}"
        rows.append({"step": i, "action": r.get("action", "?"), "summary": summary[:200], "status": status})
    return rows


def build_plan(runs: List[dict], pending_state: Optional[str] = None,
               extra_pending: Optional[List[dict]] = None, min_steps: int = 2) -> List[dict]:
    """Public plan array. `runs` are real executions; `extra_pending` are model
    tool calls that are already queued but not reached yet."""
    runs = runs or []
    extra_pending = extra_pending or []
    if len(runs) + len(extra_pending) < max(1, min_steps):
        return []
    rows = _plan_rows(runs, pending_state)
    for entry in extra_pending:
        step = len(rows) + 1
        desc = describe(entry.get("name", "?"), _pending_arguments(entry))
        rows.append({"step": step, "action": entry.get("name", "?"),
                     "summary": f"Pending: {desc}"[:200], "status": "pending"})
    return rows


def plan_from_state(state: dict, pending_state: Optional[str] = None) -> List[dict]:
    routine = state.get("source") in ("routine", "replay")
    extra: List[dict] = []
    # A routine already has one pre-seeded run per step, so adding its queue
    # would duplicate rows. Chat workflows only learn about queued steps now.
    if state.get("status") == "awaiting_approval" and not routine:
        extra = list(state.get("queue") or [])
    return build_plan(list(state.get("runs") or []), pending_state, extra,
                      min_steps=1 if routine else 2)
