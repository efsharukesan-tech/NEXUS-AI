"""AI memory tools (save_memory, list_memories, delete_memory).

They only touch NEXUS's own memory table, never the laptop, so they are internal Level 1
tools handled here instead of Phase 2 `execute_action` (your permissions.py stays untouched).
The functions below exist so the schema/validation is built from real signatures.
"""
from typing import Any, Dict, Literal, Optional

from sqlalchemy.orm import Session

from app.ai.memory_store import MemoryRejected, MemoryStore

Category = Literal["preference", "note", "project", "fact"]


def save_memory(content: str, category: Category = "note"):
    """Save one short long-term memory about the user. Only when the user asks you to remember something."""


def list_memories(category: Optional[Category] = None):
    """List the user's saved long-term memories."""


def delete_memory(memory_id: int):
    """Delete one saved memory by its id (ids appear in the memory list)."""


MEMORY_REGISTRY = {"save_memory": save_memory, "list_memories": list_memories, "delete_memory": delete_memory}


def _res(ok: bool, message: str, data: Any = None) -> Dict[str, Any]:
    return {"success": ok, "action": "", "status": "success" if ok else "failed",
            "permission_level": "internal", "message": message,
            "requires_confirmation": False, "data": data}


def run_memory_tool(db: Session, name: str, params: Dict[str, Any]) -> Dict[str, Any]:
    store = MemoryStore(db)
    try:
        if name == "save_memory":
            row, created = store.add(params.get("category", "note"), params["content"])
            msg = f"Saved memory #{row.id}." if created else f"Already remembered (#{row.id})."
            return _res(True, msg, {"id": row.id, "category": row.category, "content": row.content})
        if name == "list_memories":
            rows = store.list(params.get("category"))
            return _res(True, f"{len(rows)} memories.",
                        [{"id": r.id, "category": r.category, "content": r.content} for r in rows])
        if name == "delete_memory":
            if store.delete(params["memory_id"]):
                return _res(True, f"Deleted memory #{params['memory_id']}.")
            return _res(False, f"No memory with id {params['memory_id']}.")
    except MemoryRejected as e:
        return _res(False, str(e))
    return _res(False, f"Unknown memory tool '{name}'.")
