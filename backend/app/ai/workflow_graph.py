"""LangGraph state machine: model -> permission -> pause / execute -> continue.

The graph is pure orchestration. All permission decisions still come from
`app.automation.executor` (which calls `permissions.check_permission`), so the
LLM can never grant itself an approval. Durable state is written after every
node by `WorkflowRunner._run` via `WorkflowStore`.
"""
import json
import logging
import secrets
from typing import Any, Dict, List, Optional

from langgraph.graph import END, START, StateGraph

from app.ai.knowledge_tools import KNOWLEDGE_REGISTRY, run_knowledge_tool
from app.ai.memory_tools import run_memory_tool
from app.ai.openai_service import AIServiceError
from app.ai.routine_tools import ROUTINE_REGISTRY, run_routine_tool
from app.ai.tool_schemas import ToolArgumentError
from app.ai.workflow_state import (
    RESULT_CHARS,
    TERMINAL_STATUSES,
    WorkflowState,
    describe,
    is_terminal,
    new_workflow_state,
    permission_number,
    run_record,
    step_signature,
)
from app.ai.workflow_store import WorkflowStore
from app.automation import executor as executor_mod

log = logging.getLogger("nexus.workflow")

MAX_SEGMENT_CALLS = 4          # same as agent_service.MAX_STEPS (legacy behaviour)
MAX_MODEL_CALLS = 12           # whole workflow, across approvals
MAX_WORKFLOW_SECONDS = 180.0   # per active segment; waiting for approval does not count
RECURSION_LIMIT = 400


def _parse_arguments(raw: Any) -> Optional[dict]:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _pending_run(step: dict) -> dict:
    """One pre-seeded plan row so a routine shows every step from step 1."""
    return {"action": step["action"], "arguments": dict(step.get("arguments") or {}),
            "status": "pending", "success": False, "message": "",
            "permission_level": None, "data": None}


def _store_run(runs: List[dict], run: dict, run_index: Optional[int]) -> None:
    """Routines replace their pre-seeded row; chat flows append as before."""
    if run_index is not None and 0 <= run_index < len(runs):
        runs[run_index] = run
    else:
        runs.append(run)


def _resource(name: str, args: dict) -> Optional[list]:
    """Conservative target of an action, used only to skip dependents of a cancel."""
    if "app_name" in args:
        return ["app", str(args["app_name"]).strip().lower()]
    for key in ("path", "file_path", "file", "source", "destination"):
        if key in args:
            return ["path", str(args[key]).strip().lower().replace("\\", "/")]
    if "folder_name" in args:
        return ["folder", str(args["folder_name"]).strip().lower()]
    return None


class WorkflowRunner:
    def __init__(self, service, db, *, max_segment_calls: int = MAX_SEGMENT_CALLS,
                 max_model_calls: int = MAX_MODEL_CALLS, max_seconds: float = MAX_WORKFLOW_SECONDS):
        self.service = service
        self.db = db
        self.max_segment_calls = max_segment_calls
        self.max_model_calls = max_model_calls
        self.max_seconds = max_seconds
        self.store = WorkflowStore(db, clock=service.store.clock, ttl=service.store.ttl)
        self.graph = self._build()

    # ---------- public entry points ----------
    def start(self, execution_id: str, conversation_id: str, command: str,
              messages: List[dict], history: Optional[List[dict]] = None) -> dict:
        now = self.store.now()
        state = new_workflow_state(execution_id, execution_id, conversation_id, command,
                                   messages, now, now + self.max_seconds)
        self.store.save(state)
        return self._run(state, allow_errors=False)

    def start_routine(self, execution_id: str, conversation_id: str, routine, steps: List[dict]) -> dict:
        """Run a stored routine as a pre-filled queue: same graph, same permissions.

        No model is called and no approval is invented; Level 2 steps pause exactly
        like a chat step, and Level 3 steps are still refused by the executor.
        """
        now = self.store.now()
        state = new_workflow_state(execution_id, execution_id, conversation_id,
                                   f"Run routine: {routine.name}", [], now, now + self.max_seconds)
        state.update({
            "source": "routine",
            "routine_id": routine.id,
            "routine_name": routine.name,
            "runs": [_pending_run(step) for step in steps],
            "queue": [
                {
                    "tool_call_id": f"routine_{index + 1}",
                    "name": step["action"],
                    "raw_arguments": json.dumps(step.get("arguments") or {}, default=str),
                    "params": dict(step.get("arguments") or {}),
                    "run_index": index,
                    "step_index": index + 1,
                    "label": step.get("label"),
                }
                for index, step in enumerate(steps)
            ],
            "messages": [],
        })
        self.store.save(state)
        return self._run(state, allow_errors=False)

    def start_replay(self, execution_id: str, conversation_id: str,
                     replayed_from_execution_id: str, steps: List[dict]) -> dict:
        """Replay recorded automation steps through the same graph and gates.

        No model is called. Every step is still validated by the tool catalog and
        checked by `execute_action`: Level 1 runs, Level 2 pauses for a fresh
        approval, Level 3 is refused. The original execution is never modified.
        """
        now = self.store.now()
        state = new_workflow_state(
            execution_id, execution_id, conversation_id,
            f"Replay execution {replayed_from_execution_id}", [], now, now + self.max_seconds,
        )
        state.update({
            "source": "replay",
            "replayed_from_execution_id": replayed_from_execution_id,
            "runs": [_pending_run(step) for step in steps],
            "queue": [
                {
                    "tool_call_id": f"replay_{index + 1}",
                    "name": step["action"],
                    "raw_arguments": json.dumps(step.get("arguments") or {}, default=str),
                    "params": dict(step.get("arguments") or {}),
                    "run_index": index,
                    "step_index": index + 1,
                    "label": step.get("label"),
                }
                for index, step in enumerate(steps)
            ],
            "messages": [],
        })
        self.store.save(state)
        return self._run(state, allow_errors=False)

    def resume(self, state: dict, *, approve: Optional[dict] = None,
               cancel: Optional[dict] = None) -> dict:
        step = approve or cancel
        action = "approve" if approve else "cancel"
        entry = {
            "tool_call_id": step["tool_call_id"],
            "name": step["action"],
            "raw_arguments": json.dumps(step.get("arguments") or {}, default=str),
            "params": step.get("params") or step.get("arguments") or {},
            "resume": action,
            "run_index": step["run_index"],
            "step_index": step["step_index"],
        }
        st = dict(state)
        queue = list(st.get("queue") or [])
        queue.insert(0, entry)
        st["queue"] = queue
        st["pending_approval"] = None
        st["pending_action"] = None
        st["status"] = "running"
        st["segment_calls"] = 0
        st["approved_result"] = None
        st["execution_error"] = None
        st["next_action"] = "permission"
        st["deadline"] = self.store.now() + self.max_seconds
        note = self._resume_note(step, action)
        st["messages"] = list(st.get("messages") or []) + [{"role": "user", "content": note}]
        return self._run(st, allow_errors=True)

    # ---------- execution ----------
    def _run(self, state: dict, allow_errors: bool) -> dict:
        last = dict(state)
        error: Optional[BaseException] = None
        try:
            for snapshot in self.graph.stream(state, {"recursion_limit": RECURSION_LIMIT},
                                              stream_mode="values"):
                last = snapshot
                self.store.save(snapshot)
        except Exception as exc:  # noqa: BLE001 - mapped below, never hides a crash
            error = exc
            log.warning("workflow %s stopped: %s", state.get("execution_id"), exc)

        if error is not None:
            if not allow_errors:
                self.store.delete(last.get("execution_id", ""))
                raise error
            last = self._fallback(last, error)
            self.store.save(last)
        return last

    def _fallback(self, state: dict, error: BaseException) -> dict:
        st = dict(state)
        runs = list(st.get("runs") or [])
        st["execution_error"] = getattr(error, "message", None) or str(error) or error.__class__.__name__
        st["pending_approval"] = None
        st["pending_action"] = None
        any_done = any(r.get("status") in ("success", "failed") for r in runs)
        if any_done:
            st["status"] = "completed"
        elif st.get("cancelled_steps"):
            st["status"] = "cancelled"
        else:
            st["status"] = "error"
        st["reply"] = self._summary(runs)
        st["final_response"] = st["reply"]
        return st

    # ---------- helpers ----------
    def _resume_note(self, step: dict, action: str) -> str:
        desc = describe(step.get("action", "?"), step.get("arguments") or {})
        if action == "approve":
            return (f"System note: I approved step {step.get('step_index')} ({desc}) and it has now run. "
                    "Continue with the remaining steps of my original request. Do not repeat completed steps.")
        return (f"System note: I cancelled step {step.get('step_index')} ({desc}); it was not run. "
                "Continue only with the remaining independent steps of my original request. "
                "Do not run the cancelled action.")

    @staticmethod
    def _feed(messages: list, tool_call_id: str, payload: dict) -> None:
        content = json.dumps(payload, default=str)
        if len(content) > RESULT_CHARS:
            content = content[:RESULT_CHARS] + "...[truncated]"
        messages.append({"role": "tool", "tool_call_id": tool_call_id, "content": content})

    @staticmethod
    def _summary(runs: List[dict]) -> str:
        lines: List[str] = []
        for r in runs:
            st = r.get("status")
            desc = describe(r.get("action", "?"), r.get("arguments") or {})
            msg = (r.get("message") or "").strip()
            if st == "success":
                lines.append(f"Done: {desc}" + (f" - {msg}" if msg and msg != desc else ""))
            elif st == "cancelled":
                lines.append(f"Cancelled: {desc}")
            elif st == "skipped":
                lines.append(f"Skipped: {desc}")
            elif st == "blocked":
                lines.append(f"Blocked: {desc}")
            elif st == "failed":
                lines.append(f"Failed: {desc}" + (f": {msg}" if msg else ""))
        if not lines:
            return "Nothing was run."
        cancelled_only = all(r.get("status") == "cancelled" for r in runs)
        if cancelled_only:
            return "Okay, cancelled. Nothing was run."
        return "\n".join(lines)

    @staticmethod
    def _already_done(entry: dict, state: dict) -> bool:
        """Guard against the model re-emitting the same state-changing action."""
        for r in state.get("runs") or []:
            if (r.get("status") == "success" and r.get("action") == entry.get("name")
                    and (r.get("arguments") or {}) == (entry.get("params") or {})):
                return True
        return False

    # ---------- graph ----------
    def _build(self):
        service, store = self.service, self.store

        def initialize(state: dict) -> dict:
            now = store.now()
            return {
                "status": state.get("status") or "running",
                "runs": state.get("runs") or [],
                "queue": state.get("queue") or [],
                "model_calls": state.get("model_calls", 0),
                "segment_calls": state.get("segment_calls", 0),
                "started_at": state.get("started_at", now),
                "deadline": state.get("deadline", now + self.max_seconds),
                "completed_steps": state.get("completed_steps") or [],
                "cancelled_steps": state.get("cancelled_steps") or [],
                "failed_steps": state.get("failed_steps") or [],
                "blocked_steps": state.get("blocked_steps") or [],
                "skipped_steps": state.get("skipped_steps") or [],
                "cancelled_resources": state.get("cancelled_resources") or [],
            }

        def load_step(state: dict) -> dict:
            if is_terminal(state):
                return {"next_action": "finalize"}
            if state.get("queue"):
                return {"next_action": "permission"}
            if state.get("source") in ("routine", "replay"):
                # A routine/replay queue is fully scripted: never call the model
                # just because its queue is empty. The finalize node writes the summary.
                return {"next_action": "finalize"}
            if state.get("segment_calls", 0) >= self.max_segment_calls:
                return {"status": "error",
                        "reply": "I stopped after several steps without finishing. Please try a simpler request."}
            if state.get("model_calls", 0) >= self.max_model_calls:
                return {"status": "error",
                        "reply": "I stopped because this request reached its step limit. Please ask again with a smaller request."}
            if store.now() > float(state.get("deadline") or (store.now() + self.max_seconds)):
                return {"status": "error",
                        "reply": "I stopped because this request ran longer than the time limit."}
            return {"next_action": "model"}

        def model_call(state: dict) -> dict:
            messages = list(state.get("messages") or [])
            reply = service.ai.complete_with_tools(messages, service.specs)
            calls = [tc for tc in (reply.tool_calls or [])
                     if getattr(tc, "type", "function") == "function"]
            segment_calls = int(state.get("segment_calls", 0)) + 1
            model_calls = int(state.get("model_calls", 0)) + 1

            if not calls:
                text = (reply.content or "").strip()
                if not text:
                    raise AIServiceError("OpenAI returned an empty reply.", 502, "empty")
                executed = any(r.get("status") in ("success", "failed") for r in state.get("runs") or [])
                return {"messages": messages, "segment_calls": segment_calls, "model_calls": model_calls,
                        "status": "completed" if executed else "reply",
                        "reply": text, "final_response": text, "next_action": "finalize"}

            messages.append({
                "role": "assistant",
                "content": reply.content,
                "tool_calls": [{"id": tc.id, "type": "function",
                                "function": {"name": tc.function.name,
                                             "arguments": tc.function.arguments}}
                               for tc in calls],
            })
            queue = list(state.get("queue") or [])
            for tc in calls:
                queue.append({"tool_call_id": tc.id, "name": tc.function.name,
                              "raw_arguments": tc.function.arguments})
            return {"messages": messages, "queue": queue, "segment_calls": segment_calls,
                    "model_calls": model_calls, "next_action": "permission"}

        def permission_check(state: dict) -> dict:
            queue = list(state.get("queue") or [])
            runs = list(state.get("runs") or [])
            messages = list(state.get("messages") or [])
            entry = dict(queue[0])
            name = str(entry.get("name") or "")

            # Resumed cancellation: mark exactly this step cancelled, never run it.
            if entry.get("resume") == "cancel":
                idx = int(entry["run_index"])
                store.cancel_step(state["execution_id"],
                                  int(entry.get("step_index") or (idx + 1)), name)
                cancelled = {"action": name, "arguments": entry.get("arguments") or entry.get("params") or {},
                             "status": "cancelled", "success": False, "message": "Cancelled by you.",
                             "permission_level": entry.get("permission_level"), "data": None}
                if idx < len(runs):
                    runs[idx] = cancelled
                else:
                    runs.append(cancelled)
                self._feed(messages, entry.get("tool_call_id", ""),
                           {"success": False, "status": "cancelled",
                            "message": "Cancelled by the user. This action was not run."})
                queue.pop(0)
                resources = list(state.get("cancelled_resources") or [])
                res = _resource(name, entry.get("params") or {})
                if res:
                    resources.append(res)
                updates = {"queue": queue, "runs": runs, "messages": messages,
                           "cancelled_steps": list(state.get("cancelled_steps") or []) + [entry.get("step_index")],
                           "cancelled_resources": resources, "pending_approval": None,
                           "pending_action": None, "next_action": "load_step"}
                if state.get("source") in ("routine", "replay"):
                    # A cancelled routine/replay stops; unlike chat, it does not
                    # continue with the independent steps that are still queued.
                    for rest in queue:
                        idx = rest.get("run_index")
                        if idx is None or not (0 <= int(idx) < len(runs)):
                            continue
                        if runs[int(idx)].get("status") == "pending":
                            runs[int(idx)] = {
                                "action": str(rest.get("name") or "?"),
                                "arguments": dict(rest.get("params") or {}),
                                "status": "skipped", "success": False,
                                "message": "Skipped because you cancelled the routine.",
                                "permission_level": None, "data": None,
                            }
                    updates.update({
                        "queue": [], "status": "cancelled",
                        "reply": "Okay, cancelled. The routine stopped and the remaining steps were skipped.",
                    })
                return updates

            # A queued step that targets the same app/file/folder as a cancelled one is skipped.
            if not entry.get("resume"):
                target = _resource(name, _parse_arguments(entry.get("raw_arguments")) or {})
                if target and target in (state.get("cancelled_resources") or []):
                    desc = describe(name, _parse_arguments(entry.get("raw_arguments")) or {})
                    _store_run(runs, {"action": name, "arguments": _parse_arguments(entry.get("raw_arguments")) or {},
                                      "status": "skipped", "success": False,
                                      "message": f"Skipped because an earlier step was cancelled: {desc}",
                                      "permission_level": None, "data": None},
                               entry.get("run_index"))
                    self._feed(messages, entry.get("tool_call_id", ""),
                               {"success": False, "status": "skipped",
                                "message": "Skipped because a step it depends on was cancelled."})
                    queue.pop(0)
                    return {"queue": queue, "runs": runs, "messages": messages,
                            "next_action": "load_step"}

            internal = service.internal.has(name)
            catalog = service.internal if internal else service.catalog
            if not catalog.has(name):
                return {"status": "blocked",
                        "reply": f"I can't do that: '{name}' is not one of my available tools.",
                        "next_action": "finalize"}

            raw = _parse_arguments(entry.get("raw_arguments"))
            if raw is None:
                msg = "Invalid arguments: Expecting a JSON object."
                run_index = entry.get("run_index")
                _store_run(runs, {"action": name, "arguments": {}, "status": "invalid_arguments",
                                  "success": False, "message": msg, "permission_level": None, "data": None},
                           run_index)
                actual = (int(run_index) if run_index is not None and 0 <= int(run_index) < len(runs)
                          else len(runs) - 1)
                store.record_failed_step(state["execution_id"], actual + 1, name, msg)
                self._feed(messages, entry.get("tool_call_id", ""),
                           {"success": False, "status": "invalid_arguments", "message": msg})
                queue.pop(0)
                return {"queue": queue, "runs": runs, "messages": messages,
                        "next_action": "load_step"}
            try:
                params = catalog.validate(name, raw)
            except ToolArgumentError as exc:
                msg = f"Invalid arguments: {exc}"
                run_index = entry.get("run_index")
                _store_run(runs, {"action": name, "arguments": {}, "status": "invalid_arguments",
                                  "success": False, "message": msg, "permission_level": None, "data": None},
                           run_index)
                actual = (int(run_index) if run_index is not None and 0 <= int(run_index) < len(runs)
                          else len(runs) - 1)
                store.record_failed_step(state["execution_id"], actual + 1, name, msg)
                self._feed(messages, entry.get("tool_call_id", ""),
                           {"success": False, "status": "invalid_arguments", "message": msg})
                queue.pop(0)
                return {"queue": queue, "runs": runs, "messages": messages,
                        "next_action": "load_step"}

            entry.update({"params": params, "internal": internal, "validated": True})
            queue[0] = entry

            approved = entry.get("resume") == "approve"
            if internal:
                return {"queue": queue, "next_action": "execute"}

            perm = executor_mod.check_permission(name, confirmed=approved)
            if perm.get("requires_confirmation") and not approved:
                if state.get("source") not in ("routine", "replay") and self._already_done(entry, state):
                    desc = describe(name, params)
                    _store_run(runs, {"action": name, "arguments": params, "status": "skipped",
                                      "success": False, "message": f"Already completed: {desc}",
                                      "permission_level": perm.get("level"), "data": None},
                               entry.get("run_index"))
                    self._feed(messages, entry.get("tool_call_id", ""),
                               {"success": False, "status": "skipped",
                                "message": "This action was already completed earlier, so it was not repeated."})
                    queue.pop(0)
                    return {"queue": queue, "runs": runs, "messages": messages,
                            "next_action": "load_step"}
                return {"queue": queue, "next_action": "pause"}
            if not perm.get("allowed"):
                return {"queue": queue, "next_action": "block"}
            return {"queue": queue, "next_action": "execute"}

        def pause(state: dict) -> dict:
            queue = list(state.get("queue") or [])
            entry = queue[0]
            started_at = store.now()
            res = executor_mod.execute_action(self.db, entry["name"], entry.get("params") or {},
                                              state.get("command") or "", confirmed=False)
            duration_ms = max(0, int(round((store.now() - started_at) * 1000)))
            runs = list(state.get("runs") or [])
            idx = int(entry["run_index"]) if entry.get("run_index") is not None else None
            _store_run(runs, run_record(entry["name"], entry.get("params") or {}, res), idx)
            run_index = idx if idx is not None and 0 <= idx < len(runs) else len(runs) - 1
            step_index = run_index + 1
            confirmation_id = secrets.token_urlsafe(16)
            desc = describe(entry["name"], entry.get("params") or {})
            signature = step_signature(state["execution_id"], step_index, entry["name"],
                                       entry.get("params") or {})
            store.record_pause(
                state["execution_id"], step_index, entry["name"], signature,
                permission_number(res.get("permission_level")) or 2, duration_ms,
            )
            binding = {
                "confirmation_id": confirmation_id,
                "action": entry["name"],
                "arguments": entry.get("params") or {},
                "params": entry.get("params") or {},
                "description": desc,
                "permission_level": res.get("permission_level"),
                "step_index": step_index,
                "run_index": run_index,
                "tool_call_id": entry.get("tool_call_id", ""),
                "signature": signature,
            }
            public = {
                "confirmation_id": confirmation_id,
                "action": entry["name"],
                "arguments": entry.get("params") or {},
                "description": desc,
                "permission_level": res.get("permission_level"),
                "expires_in_seconds": store.ttl,
            }
            queue.pop(0)
            return {"runs": runs, "queue": queue, "status": "awaiting_approval",
                    "pending_approval": binding, "pending_action": public,
                    "reply": f"I need your approval before I run: {desc}.",
                    "next_action": "pause"}

        def block(state: dict) -> dict:
            queue = list(state.get("queue") or [])
            entry = queue[0]
            started_at = store.now()
            res = executor_mod.execute_action(self.db, entry["name"], entry.get("params") or {},
                                              state.get("command") or "", confirmed=False)
            duration_ms = max(0, int(round((store.now() - started_at) * 1000)))
            runs = list(state.get("runs") or [])
            idx = int(entry["run_index"]) if entry.get("run_index") is not None else None
            _store_run(runs, run_record(entry["name"], entry.get("params") or {}, res), idx)
            run_index = idx if idx is not None and 0 <= idx < len(runs) else len(runs) - 1
            step_index = run_index + 1
            store.record_blocked(
                state["execution_id"], step_index, entry["name"],
                step_signature(state["execution_id"], step_index, entry["name"],
                               entry.get("params") or {}),
                permission_number(res.get("permission_level")) or 3,
                res.get("message"), duration_ms,
            )
            queue.pop(0)
            return {"runs": runs, "queue": queue, "status": "blocked",
                    "reply": f"I can't do that. {res.get('message', '')}".strip(),
                    "next_action": "finalize"}

        def execute(state: dict) -> dict:
            queue = list(state.get("queue") or [])
            runs = list(state.get("runs") or [])
            messages = list(state.get("messages") or [])
            entry = queue[0]
            name = entry["name"]
            params = entry.get("params") or {}
            approved = entry.get("resume") == "approve"
            run_index = int(entry["run_index"]) if entry.get("run_index") is not None else len(runs)
            step_index = run_index + 1

            signature = step_signature(state["execution_id"], step_index, name, params)
            if not store.begin_step(state["execution_id"], step_index, name, signature,
                                    approval_granted=approved):
                run = {"action": name, "arguments": params, "status": "failed", "success": False,
                       "message": "This step was already started before a restart, so it was not run again.",
                       "permission_level": None, "data": None}
                _store_run(runs, run, run_index if 0 <= run_index < len(runs) else None)
                self._feed(messages, entry.get("tool_call_id", ""),
                           {"success": False, "status": "failed", "message": run["message"]})
                queue.pop(0)
                return {"queue": queue, "runs": runs, "messages": messages,
                        "execution_error": run["message"], "next_action": "load_step"}

            started_at = store.now()
            if entry.get("internal"):
                if name in KNOWLEDGE_REGISTRY:
                    res = run_knowledge_tool(self.db, name, params)
                elif name in ROUTINE_REGISTRY:
                    res = run_routine_tool(self.db, name, params, service,
                                           state.get("conversation_id") or "default")
                else:
                    res = run_memory_tool(self.db, name, params)
            else:
                res = executor_mod.execute_action(self.db, name, params,
                                                  state.get("command") or "", confirmed=approved)
            duration_ms = max(0, int(round((store.now() - started_at) * 1000)))
            res_status = str(res.get("status", "failed"))
            error_text = (None if res_status == "success" else
                          (str(res.get("message") or "").strip() or "Step failed"))
            store.finish_step(
                state["execution_id"], step_index, res_status,
                duration_ms=duration_ms,
                permission_level=permission_number(res.get("permission_level")),
                error_message=error_text,
                approval_granted=True if approved else None,
            )
            run = run_record(name, params, res)

            _store_run(runs, run, run_index if 0 <= run_index < len(runs) else None)
            queue.pop(0)

            if res.get("status") == "confirmation_required":
                return {"queue": queue, "runs": runs, "messages": messages,
                        "status": "blocked",
                        "reply": "That approval is no longer valid, so nothing was run. Please ask again.",
                        "next_action": "finalize"}

            self._feed(messages, entry.get("tool_call_id", ""),
                       {"success": res.get("success"), "status": res.get("status"),
                        "message": res.get("message"), "data": res.get("data")})
            updates: Dict[str, Any] = {"queue": queue, "runs": runs, "messages": messages,
                                       "next_action": "update_state"}
            if approved:
                updates["approved_result"] = run
            delegated = res.get("delegated") if entry.get("internal") else None
            if delegated:
                # The routine owns the approval token. Finish this chat turn now so
                # no model call happens and no second token is created.
                updates.update({
                    "status": "completed",
                    "reply": res.get("message") or "The routine needs your approval.",
                    "delegated_pending": delegated.get("pending_action"),
                    "delegated_execution_id": delegated.get("execution_id"),
                    "delegated_plan": delegated.get("plan") or [],
                })
            return updates

        def update_state(state: dict) -> dict:
            runs = list(state.get("runs") or [])
            completed = [i for i, r in enumerate(runs, 1) if r.get("status") == "success"]
            cancelled = [i for i, r in enumerate(runs, 1) if r.get("status") == "cancelled"]
            failed = [i for i, r in enumerate(runs, 1) if r.get("status") == "failed"]
            blocked = [i for i, r in enumerate(runs, 1) if r.get("status") == "blocked"]
            skipped = [i for i, r in enumerate(runs, 1) if r.get("status") == "skipped"]
            return {"runs": runs, "completed_steps": completed, "cancelled_steps": cancelled,
                    "failed_steps": failed, "blocked_steps": blocked, "skipped_steps": skipped,
                    "next_action": "load_step"}

        def finalize(state: dict) -> dict:
            status = state.get("status") or "completed"
            runs = [dict(run) for run in (state.get("runs") or [])]
            queue = list(state.get("queue") or [])
            if state.get("source") in ("routine", "replay"):
                # A scripted routine/replay has one pre-seeded row per step: mark
                # unfinished rows skipped instead of appending duplicates.
                if status not in TERMINAL_STATUSES:
                    failed = any(r.get("status") in ("failed", "invalid_arguments") for r in runs)
                    status = "failed" if failed else "completed"
                for run in runs:
                    if run.get("status") == "pending":
                        run.update({"status": "skipped", "success": False,
                                    "message": "Not run because the workflow stopped."})
                queue = []
            elif status in ("blocked", "error", "cancelled", "partial") and queue:
                for entry in queue:
                    args = _parse_arguments(entry.get("raw_arguments")) or {}
                    runs.append({"action": entry.get("name", "?"), "arguments": args,
                                 "status": "skipped", "success": False,
                                 "message": "Not run because the workflow stopped.",
                                 "permission_level": None, "data": None})
                queue = []
            reply = state.get("reply") or self._summary(runs)
            delegated = state.get("delegated_pending")
            return {"runs": runs, "queue": queue, "status": status, "reply": reply,
                    "final_response": reply,
                    "pending_action": delegated if delegated else None,
                    "pending_approval": None, "next_action": "finalize"}

        def route_load(state: dict) -> str:
            if is_terminal(state):
                return "finalize"
            if state.get("queue"):
                return "permission"
            if state.get("source") in ("routine", "replay") or state.get("next_action") == "finalize":
                return "finalize"
            return "model"

        def route_model(state: dict) -> str:
            return "finalize" if is_terminal(state) else "load_step"

        def route_permission(state: dict) -> str:
            return {"execute": "execute", "pause": "pause",
                    "block": "block"}.get(state.get("next_action") or "", "load_step")

        graph = StateGraph(WorkflowState)
        graph.add_node("initialize", initialize)
        graph.add_node("load_step", load_step)
        graph.add_node("model", model_call)
        graph.add_node("permission", permission_check)
        graph.add_node("pause", pause)
        graph.add_node("block", block)
        graph.add_node("execute", execute)
        graph.add_node("update_state", update_state)
        graph.add_node("finalize", finalize)

        graph.add_edge(START, "initialize")
        graph.add_edge("initialize", "load_step")
        graph.add_conditional_edges("load_step", route_load,
                                    {"permission": "permission", "model": "model", "finalize": "finalize"})
        graph.add_conditional_edges("model", route_model,
                                    {"load_step": "load_step", "finalize": "finalize"})
        graph.add_conditional_edges("permission", route_permission,
                                    {"execute": "execute", "pause": "pause",
                                     "block": "block", "load_step": "load_step"})
        graph.add_edge("execute", "update_state")
        graph.add_edge("update_state", "load_step")
        graph.add_edge("block", "finalize")
        graph.add_edge("pause", END)
        graph.add_edge("finalize", END)
        return graph.compile()
