"""Official MCP v2 server for NEXUS AI (Phase 7 Step 4).

Transport entrypoints:
- stdio (default): `python -m app.mcp.server` from `backend/`. stdout is reserved
  exclusively for JSON-RPC protocol frames; all logs go to stderr.
- optional Streamable HTTP: `create_mcp_http_app()` is gated by
  `NEXUS_MCP_HTTP_ENABLED == "1"` (default OFF), localhost-only, and requires a
  valid Bearer token verified through the existing remote-session service.

The installed SDK API was verified against `mcp==2.4.0`:
- `from mcp.server.mcpserver import MCPServer`
- `MCPServer(name, title, description, instructions, version, ...)`
- `@server.tool(name=None, ..., structured_output=None)`
- `@server.resource(uri, *, name=None, ..., mime_type=None)`
- `server.run(transport="stdio")` / `server.streamable_http_app(...)`
"""
from __future__ import annotations

import json
import logging
import sys
import threading
from contextlib import contextmanager
from typing import Any, Callable, Dict, List, Optional

from mcp.server.mcpserver import MCPServer
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse

from app import models  # noqa: F401  (registers all SQLAlchemy tables)
from app.ai.conversation_store import ensure_schema as ensure_agent_schema
from app.ai.workflow_store import ensure_schema as ensure_workflow_schema
from app.config import settings
from app.database import Base, engine
from app.mcp import tools_adapter as adapter
from app.mcp.client_configs import (
    MCP_HTTP_ENDPOINT,
    MCP_RESOURCES,
    MCP_SERVER_NAME,
    is_mcp_http_enabled,
    is_memory_mcp_enabled,
)
from app.services import organizer_service, remote_service
from app.services.capture_service import CaptureError, ensure_capture_schema
from app.services.knowledge_service import KnowledgeError, ensure_schema as ensure_knowledge_schema
from app.services.memory_graph_service import (
    MemoryGraphError,
    ensure_memory_graph_schema,
)
from app.services.organizer_service import OrganizerError, ensure_organizer_schema
from app.services.reminder_service import (
    ReminderError,
    ensure_reminders_schema,
)
from app.services.remote_service import ensure_schema as ensure_remote_schema
from app.services.routine_service import ensure_schema as ensure_routine_schema
from app.services.scheduler_service import ensure_scheduler_schema
from app.services.trigger_service import ensure_triggers_schema
from app.services.watchdog_service import ensure_watchdog_schema

log = logging.getLogger("app.mcp.server")

# Optional test/integration overrides. When left as None, the server resolves
# `app.database.SessionLocal` lazily so importing this module has no DB side effects.
SessionLocal: Optional[Callable[[], Any]] = None
_session_factory_override: Optional[Callable[[], Any]] = None

_SCHEMA_LOCK = threading.Lock()
_ENSURED_BINDS: set[int] = set()


class MCPHttpDisabledError(RuntimeError):
    """Raised when the opt-in Streamable HTTP transport is not enabled."""


# ---------------------------------------------------------------------------
# Logging (strictly stderr in stdio mode)
# ---------------------------------------------------------------------------
def configure_stdio_logging() -> None:
    """Configure root logging to stderr so stdout carries only JSON-RPC frames."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    for logger_name in ("mcp", "app"):
        logger = logging.getLogger(logger_name)
        for existing in list(logger.handlers):
            logger.removeHandler(existing)
        logger.propagate = True


# ---------------------------------------------------------------------------
# Database/session + additive schema initialization
# ---------------------------------------------------------------------------
def set_session_factory(factory: Optional[Callable[[], Any]]) -> None:
    """Override the SQLAlchemy session factory (used by offline tests)."""
    global _session_factory_override
    _session_factory_override = factory


def _get_session_factory() -> Callable[[], Any]:
    if _session_factory_override is not None:
        return _session_factory_override
    if SessionLocal is not None:
        return SessionLocal
    from app.database import SessionLocal as default_session_local
    return default_session_local


def ensure_mcp_schema(bind=None) -> None:
    """Create all additive NEXUS tables idempotently without touching existing rows."""
    target = engine if bind is None else bind
    Base.metadata.create_all(bind=target)
    ensure_agent_schema(target)
    ensure_routine_schema(target)
    ensure_workflow_schema(target)
    ensure_knowledge_schema(target)
    ensure_remote_schema(target)
    ensure_scheduler_schema(target)
    ensure_watchdog_schema(target)
    ensure_organizer_schema(target)
    ensure_reminders_schema(target)
    ensure_capture_schema(target)
    ensure_triggers_schema(target)
    ensure_memory_graph_schema(target)


def _ensure_schema_once(db: Any) -> None:
    try:
        bind = db.get_bind()
    except Exception:
        return
    key = id(bind)
    if key in _ENSURED_BINDS:
        return
    with _SCHEMA_LOCK:
        if key in _ENSURED_BINDS:
            return
        ensure_mcp_schema(bind)
        _ENSURED_BINDS.add(key)


@contextmanager
def _open_session():
    factory = _get_session_factory()
    db = factory()
    try:
        _ensure_schema_once(db)
        yield db
    finally:
        db.close()


_EXPECTED_TOOL_ERRORS = (
    CaptureError,
    ReminderError,
    OrganizerError,
    KnowledgeError,
    MemoryGraphError,
    ValidationError,
    ValueError,
)


def _run_adapter(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Dict[str, Any]:
    """Open a short-lived DB session, run an adapter function, return JSON-safe dict."""
    try:
        with _open_session() as db:
            result = fn(db, *args, **kwargs)
            return result if isinstance(result, dict) else {"result": result}
    except _EXPECTED_TOOL_ERRORS as exc:
        return {"success": False, "status": "error", "error": str(exc)}
    except Exception:
        log.exception("Unexpected MCP tool adapter failure")
        return {
            "success": False,
            "status": "error",
            "error": "Internal error while executing the NEXUS MCP tool.",
        }


# ---------------------------------------------------------------------------
# MCP server + tool/resource registration
# ---------------------------------------------------------------------------
def create_mcp_server() -> MCPServer:
    """Create a fresh MCPServer instance with all NEXUS tools and safe resources."""
    server = MCPServer(
        name=MCP_SERVER_NAME,
        title="NEXUS AI",
        description="Local-first NEXUS AI memory, context and permission-gated tools.",
        instructions=(
            "NEXUS AI runs locally. Read-only tools summarize your local briefing, RAG knowledge, "
            "captures, reminders, alerts, routines and organizer previews. Write tools only create "
            "safe local records or read-only previews. run_safe_tool follows the NEXUS permission "
            "gate: Level 1 safe tools execute; Level 2 tools return awaiting_approval and must be "
            "approved in the NEXUS UI or /mobile; Level 3 tools are always blocked."
        ),
        version=str(getattr(settings, "version", "") or ""),
        log_level="WARNING",
    )

    # ----- read-only tools -----
    @server.tool(
        description="Get the offline daily briefing: pending tasks, next/today schedules, reminders and unacknowledged alert count.",
        structured_output=False,
    )
    def get_daily_briefing() -> dict:
        return _run_adapter(adapter.get_daily_briefing)

    @server.tool(
        description="Search the local BM25 knowledge base; returns RAG titles, snippets and citations. top_k is clamped to 1-15.",
        structured_output=False,
    )
    def search_knowledge(query: str, top_k: int = 5) -> dict:
        return _run_adapter(adapter.search_knowledge, query, top_k)

    @server.tool(
        description="List active (non-archived) quick captures with optional keyword/kind filters.",
        structured_output=False,
    )
    def list_captures(q: str = "", kind: str = "", limit: int = 20) -> dict:
        return _run_adapter(adapter.list_captures, q, kind, limit)

    @server.tool(
        description="List reminders (excluding done by default) plus the current due count.",
        structured_output=False,
    )
    def list_reminders(include_done: bool = False) -> dict:
        return _run_adapter(adapter.list_reminders, include_done)

    @server.tool(
        description="Get the latest health snapshot and watchdog alerts (unacknowledged only by default).",
        structured_output=False,
    )
    def get_system_alerts(unacknowledged_only: bool = True) -> dict:
        return _run_adapter(adapter.get_system_alerts, unacknowledged_only)

    @server.tool(
        description="List saved routines with step count and maximum permission level.",
        structured_output=False,
    )
    def list_routines() -> dict:
        return _run_adapter(adapter.list_routines)

    @server.tool(
        description="List pending organizer dry-run previews only (status='preview').",
        structured_output=False,
    )
    def list_pending_organizer_previews() -> dict:
        return _run_adapter(adapter.list_pending_organizer_previews)

    # ----- safe write / action tools -----
    @server.tool(
        description="Create a quick capture (http/https URL safety, auto tags/kind, RAG auto-index, source='mcp').",
        structured_output=False,
    )
    def create_capture(content: str, kind: str = "", title: str = "", tags: Optional[List[str]] = None) -> dict:
        return _run_adapter(adapter.create_capture, content, kind, title, tags)

    @server.tool(
        description="Create a reminder using the existing quick-time parser and validation.",
        structured_output=False,
    )
    def create_reminder(title: str, due_at: str, repeat: str = "none", notes: str = "") -> dict:
        return _run_adapter(adapter.create_reminder, title, due_at, repeat, notes)

    @server.tool(
        description="Create a strictly read-only organizer dry-run preview; never moves or deletes files.",
        structured_output=False,
    )
    def create_organizer_preview(source_dir: str) -> dict:
        return _run_adapter(adapter.create_organizer_preview, source_dir)

    @server.tool(
        description=(
            "Run an automation tool through the existing NEXUS permission gate. "
            "Level 1 executes and is logged/traced with source='mcp'; Level 2 NEVER executes and "
            "returns status='awaiting_approval' (approve in the NEXUS UI or /mobile); Level 3 returns 'blocked'."
        ),
        structured_output=False,
    )
    def run_safe_tool(tool_name: str, args: Optional[Dict[str, Any]] = None) -> dict:
        return _run_adapter(adapter.run_safe_tool, tool_name, args if args is not None else {})

    # ----- temporal personal memory tools (opt-in: NEXUS_MEMORY_MCP_ENABLED=1) -----
    if is_memory_mcp_enabled():
        @server.tool(
            description="Read-only: query currently active personal memory facts with optional keyword/subject filters.",
            structured_output=False,
        )
        def query_memory_current(q: str = "", subject: str = "", limit: int = 20) -> dict:
            return _run_adapter(adapter.query_memory_current, q, subject, limit)

        @server.tool(
            description="Read-only: time-travel query returning memory facts valid at an ISO-8601 instant.",
            structured_output=False,
        )
        def query_memory_as_of(at_iso: str, q: str = "", subject: str = "", limit: int = 20) -> dict:
            return _run_adapter(adapter.query_memory_as_of, at_iso, q, subject, limit)

        @server.tool(
            description="Read-only: ordered v1..vN memory fact evolution chain for a subject/predicate.",
            structured_output=False,
        )
        def get_memory_timeline(subject: str = "", predicate: str = "") -> dict:
            return _run_adapter(adapter.get_memory_timeline, subject, predicate)

        @server.tool(
            description=(
                "Store a personal memory fact (source='mcp'). Secret-guarded and duplicate-safe; "
                "conflicting facts are never silently overwritten unless supersede_existing=True."
            ),
            structured_output=False,
        )
        def remember_fact(
            subject: str,
            predicate: str,
            object_value: str,
            entity_type: str = "decision",
            supersede_existing: bool = False,
        ) -> dict:
            return _run_adapter(
                adapter.remember_fact,
                subject,
                predicate,
                object_value,
                entity_type,
                supersede_existing,
            )

    # ----- read-only resources (same safe summaries, no raw filesystem/env access) -----
    @server.resource(
        "nexus://briefing/today",
        name="daily_briefing",
        description="Today's offline briefing summary.",
        mime_type="application/json",
    )
    def briefing_resource() -> str:
        return json.dumps(_run_adapter(adapter.get_daily_briefing), ensure_ascii=False)

    @server.resource(
        "nexus://captures/recent",
        name="recent_captures",
        description="Recent active captures (non-archived).",
        mime_type="application/json",
    )
    def captures_resource() -> str:
        return json.dumps(_run_adapter(adapter.list_captures, "", "", 10), ensure_ascii=False)

    @server.resource(
        "nexus://reminders/upcoming",
        name="upcoming_reminders",
        description="Open reminders and due count.",
        mime_type="application/json",
    )
    def reminders_resource() -> str:
        return json.dumps(_run_adapter(adapter.list_reminders, False), ensure_ascii=False)

    @server.resource(
        "nexus://alerts/open",
        name="open_alerts",
        description="Live health snapshot and unacknowledged watchdog alerts.",
        mime_type="application/json",
    )
    def alerts_resource() -> str:
        return json.dumps(_run_adapter(adapter.get_system_alerts, True), ensure_ascii=False)

    @server.resource(
        "nexus://routines/catalog",
        name="routines_catalog",
        description="Saved routines with step counts and permission levels.",
        mime_type="application/json",
    )
    def routines_resource() -> str:
        return json.dumps(_run_adapter(adapter.list_routines), ensure_ascii=False)

    @server.resource(
        "nexus://organizer/previews",
        name="organizer_previews",
        description="Pending organizer dry-run previews only.",
        mime_type="application/json",
    )
    def organizer_previews_resource() -> str:
        return json.dumps(_run_adapter(adapter.list_pending_organizer_previews), ensure_ascii=False)

    return server


# Global server object for simple imports/tests; stdio entrypoint creates its own instance.
mcp_server = create_mcp_server()
server = mcp_server


# ---------------------------------------------------------------------------
# Optional Streamable HTTP transport (default OFF, localhost + Bearer auth)
# ---------------------------------------------------------------------------
class _LocalBearerAuthMiddleware:
    """Pure ASGI guard: localhost only + existing remote Bearer verification."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        host = request.client.host if request.client else ""
        if not remote_service.is_local_host(host):
            response = JSONResponse(
                {"detail": "MCP HTTP transport is restricted to the local desktop host."},
                status_code=403,
            )
            await response(scope, receive, send)
            return

        auth_header = request.headers.get("authorization") or ""
        parts = auth_header.split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            response = JSONResponse(
                {"detail": "Missing or malformed Authorization Bearer token."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return

        raw_token = parts[1].strip()
        db = _get_session_factory()()
        try:
            _ensure_schema_once(db)
            remote_service.verify_bearer_token(db, raw_token)
        except remote_service.RemoteAuthError as exc:
            response = JSONResponse(
                {"detail": str(exc)},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        except Exception:
            log.exception("MCP HTTP Bearer authentication failed unexpectedly")
            response = JSONResponse(
                {"detail": "Authentication failed."},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        finally:
            db.close()

        await self.app(scope, receive, send)


def create_mcp_http_app():
    """Return a localhost-only, Bearer-protected Streamable HTTP MCP Starlette app.

    Refuses to build unless `NEXUS_MCP_HTTP_ENABLED == "1"`. When mounted in
    FastAPI, the parent lifespan must explicitly enter this app's
    `router.lifespan_context(app)` so the stateless Streamable HTTP session
    manager task group is started and stopped cleanly.
    """
    if not is_mcp_http_enabled():
        raise MCPHttpDisabledError(
            "MCP Streamable HTTP transport is disabled. Set NEXUS_MCP_HTTP_ENABLED=1 to enable it."
        )
    http_server = create_mcp_server()
    http_app = http_server.streamable_http_app(
        streamable_http_path=MCP_HTTP_ENDPOINT,
        stateless_http=True,
        host="127.0.0.1",
    )
    http_app.add_middleware(_LocalBearerAuthMiddleware)
    return http_app


# ---------------------------------------------------------------------------
# stdio entrypoint
# ---------------------------------------------------------------------------
def run_stdio() -> None:
    """Run the default stdio MCP transport with logs strictly on stderr."""
    configure_stdio_logging()
    stdio_server = create_mcp_server()
    stdio_server.run(transport="stdio")


if __name__ == "__main__":
    run_stdio()
