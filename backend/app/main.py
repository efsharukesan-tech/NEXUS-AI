import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import Base, SessionLocal, engine
from app import models  # noqa: F401  (registers tables)
from app.models import automation_log  # noqa: F401  (registers automation_logs table)
from app.ai.conversation_store import ensure_schema as ensure_agent_schema
from app.ai.workflow_store import ensure_schema as ensure_workflow_schema
from app.mcp.server import create_mcp_http_app, is_mcp_http_enabled
from app.routes import agent_routes, ai_routes, alerts, automation, captures, chat, clipboard, evals, health, knowledge, mcp as mcp_routes, memory, observability, organizer, reminders, remote, routines, schedules, tasks, triggers
from app.services.capture_service import ensure_capture_schema
from app.services.clipboard_service import (
    clipboard_loop,
    ensure_clipboard_schema,
    is_clipboard_watch_enabled,
)
from app.services.eval_service import ensure_eval_schema
from app.services.knowledge_service import ensure_schema as ensure_knowledge_schema
from app.services.memory_graph_service import ensure_memory_graph_schema
from app.services.organizer_service import ensure_organizer_schema
from app.services.reminder_service import ensure_reminders_schema, is_reminders_enabled, reminder_loop
from app.services.remote_service import ensure_schema as ensure_remote_schema
from app.services.routine_service import ensure_schema as ensure_routine_schema, seed_builtins
from app.services.scheduler_service import ensure_scheduler_schema, is_scheduler_enabled, scheduler_loop
from app.services.trigger_service import (
    ensure_triggers_schema,
    is_triggers_enabled,
    seed_default_triggers,
    trigger_loop,
)
from app.services.watchdog_service import (
    ensure_watchdog_schema,
    is_watchdog_enabled,
    seed_default_rules,
    watchdog_loop,
)

Base.metadata.create_all(bind=engine)
ensure_agent_schema(engine)
ensure_routine_schema(engine)
ensure_workflow_schema(engine)
ensure_knowledge_schema(engine)
ensure_remote_schema(engine)
ensure_scheduler_schema(engine)
ensure_watchdog_schema(engine)
ensure_organizer_schema(engine)
ensure_reminders_schema(engine)
ensure_capture_schema(engine)
ensure_triggers_schema(engine)
ensure_eval_schema(engine)
ensure_clipboard_schema(engine)
ensure_memory_graph_schema(engine)
with SessionLocal() as _seed_db:
    seed_builtins(_seed_db)
    seed_default_rules(_seed_db)
    seed_default_triggers(_seed_db)


# Optional MCP Streamable HTTP transport: default OFF, only built when explicitly enabled.
_mcp_http_app = create_mcp_http_app() if is_mcp_http_enabled() else None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    stop_event = asyncio.Event()
    tasks_list = []
    if is_scheduler_enabled():
        tasks_list.append(
            asyncio.create_task(
                scheduler_loop(SessionLocal, agent_routes.get_agent_service, stop_event)
            )
        )
    if is_watchdog_enabled():
        tasks_list.append(asyncio.create_task(watchdog_loop(SessionLocal, stop_event)))
    if is_reminders_enabled():
        tasks_list.append(asyncio.create_task(reminder_loop(SessionLocal, stop_event)))
    if is_triggers_enabled():
        tasks_list.append(asyncio.create_task(trigger_loop(SessionLocal, stop_event)))
    if is_clipboard_watch_enabled():
        tasks_list.append(asyncio.create_task(clipboard_loop(SessionLocal, stop_event)))
    try:
        if _mcp_http_app is not None:
            # Mounted Starlette apps do not run their own lifespan automatically.
            async with _mcp_http_app.router.lifespan_context(_mcp_http_app):
                yield
        else:
            yield
    finally:
        stop_event.set()
        for task in tasks_list:
            try:
                await asyncio.wait_for(task, timeout=5)
            except asyncio.TimeoutError:
                task.cancel()


app = FastAPI(title=settings.app_name, version=settings.version, lifespan=lifespan)

_LAN_ORIGIN_REGEX = (
    r"^http://("
    r"localhost|127\.0\.0\.1|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}"
    r"):5173$"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_list,
    allow_origin_regex=_LAN_ORIGIN_REGEX,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)

app.include_router(health.router)
app.include_router(tasks.router)
app.include_router(chat.router)
app.include_router(automation.router)
app.include_router(ai_routes.router)
app.include_router(agent_routes.router)
app.include_router(routines.router)
app.include_router(observability.router)
app.include_router(knowledge.router)
app.include_router(remote.router)
app.include_router(schedules.router)
app.include_router(alerts.router)
app.include_router(organizer.router)
app.include_router(reminders.router)
app.include_router(reminders.briefing_router)
app.include_router(captures.router)
app.include_router(triggers.router)
app.include_router(mcp_routes.router)
app.include_router(evals.router)
app.include_router(clipboard.router)
app.include_router(memory.router)

if _mcp_http_app is not None:
    # Mounted last at the root so its internal `/mcp` route is served exactly at
    # `/mcp`; all FastAPI API routes above remain matched first.
    app.mount("/", _mcp_http_app, name="mcp-http")