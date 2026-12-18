from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import Base, SessionLocal, engine
from app import models  # noqa: F401  (registers tables)
from app.models import automation_log  # noqa: F401  (registers automation_logs table)
from app.ai.conversation_store import ensure_schema as ensure_agent_schema
from app.ai.workflow_store import ensure_schema as ensure_workflow_schema
from app.routes import agent_routes, ai_routes, automation, chat, health, knowledge, observability, routines, tasks
from app.services.knowledge_service import ensure_schema as ensure_knowledge_schema
from app.services.routine_service import ensure_schema as ensure_routine_schema, seed_builtins

Base.metadata.create_all(bind=engine)
ensure_agent_schema(engine)
ensure_routine_schema(engine)
ensure_workflow_schema(engine)
ensure_knowledge_schema(engine)
with SessionLocal() as _seed_db:
    seed_builtins(_seed_db)

app = FastAPI(title=settings.app_name, version=settings.version)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_list,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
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