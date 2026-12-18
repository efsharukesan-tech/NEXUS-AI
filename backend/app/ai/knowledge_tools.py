"""AI tools for the local knowledge base: search_knowledge and list_knowledge_docs.

Both are Level 1, read-only internal tools: they only read NEXUS's own
knowledge tables and never touch the laptop or the Phase 2 automation executor.
The function bodies below are only signatures/docstrings; `ToolCatalog` builds
the real model schemas from them, exactly like the memory and routine tools.
"""
from typing import Any, Dict

from sqlalchemy.orm import Session

from app.services import knowledge_service


def search_knowledge(query: str, top_k: int = 4):
    """Search the user's indexed local documents and notes; returns relevant excerpts with citation labels."""


def list_knowledge_docs():
    """List the documents available in the user's local knowledge base."""


KNOWLEDGE_REGISTRY = {
    "search_knowledge": search_knowledge,
    "list_knowledge_docs": list_knowledge_docs,
}


def _res(ok: bool, message: str, data: Any = None) -> Dict[str, Any]:
    return {
        "success": ok,
        "action": "",
        "status": "success" if ok else "failed",
        "permission_level": "LEVEL_1_SAFE",
        "message": message,
        "requires_confirmation": False,
        "data": data,
    }


def run_knowledge_tool(db: Session, name: str, params: Dict[str, Any]) -> Dict[str, Any]:
    try:
        if name == "search_knowledge":
            result = knowledge_service.search(db, params.get("query"), params.get("top_k", 4))
            excerpts = [
                {"citation": hit["citation"], "score": hit["score"], "content": hit["content"]}
                for hit in result["results"]
            ]
            if excerpts:
                message = f"Found {len(excerpts)} relevant excerpt(s) in the local knowledge base."
            else:
                message = "No matching excerpts were found in the local knowledge base."
            return _res(True, message, {"query": result["query"], "results": excerpts})

        if name == "list_knowledge_docs":
            docs = knowledge_service.list_documents(db)
            items = [
                {
                    "id": doc["id"],
                    "title": doc["title"],
                    "file_type": doc["file_type"],
                    "chunk_count": doc["chunk_count"],
                    "source_path": doc["source_path"],
                }
                for doc in docs
            ]
            message = (f"{len(items)} documents indexed in the local knowledge base." if items
                       else "No documents are indexed in the local knowledge base yet.")
            return _res(True, message, items)
    except knowledge_service.KnowledgeError as exc:
        return _res(False, str(exc))
    return _res(False, f"Unknown knowledge tool '{name}'.")
