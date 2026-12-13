from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import Base, engine
from app import models  # noqa: F401  (registers tables)
from app.models import automation_log  # noqa: F401  (registers automation_logs table)
from app.ai.conversation_store import ensure_schema as ensure_agent_schema
from app.routes import agent_routes, ai_routes, automation, chat, health, tasks

Base.metadata.create_all(bind=engine)
ensure_agent_schema(engine)

app = FastAPI(title=settings.app_name, version=settings.version)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_list,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)

app.include_router(health.router)
app.include_router(tasks.router)
app.include_router(chat.router)
app.include_router(automation.router)
app.include_router(ai_routes.router)
app.include_router(agent_routes.router)