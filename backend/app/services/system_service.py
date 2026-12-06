import platform
import time

import psutil
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.models import ChatMessage, Task

START_TIME = time.time()


def get_status(db: Session) -> dict:
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    total = db.scalar(select(func.count(Task.id))) or 0
    done = db.scalar(select(func.count(Task.id)).where(Task.completed.is_(True))) or 0
    messages = db.scalar(select(func.count(ChatMessage.id))) or 0

    return {
        "app": settings.app_name,
        "version": settings.version,
        "backend": "online",
        "database": "connected" if db_ok else "error",
        "os": f"{platform.system()} {platform.release()}",
        "cpu_percent": psutil.cpu_percent(interval=None),
        "memory_percent": psutil.virtual_memory().percent,
        "uptime_seconds": int(time.time() - START_TIME),
        "total_tasks": total,
        "completed_tasks": done,
        "pending_tasks": total - done,
        "chat_messages": messages,
    }
