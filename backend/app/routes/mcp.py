"""Read-only MCP integration catalog API (Phase 7 Step 4)."""
from fastapi import APIRouter

from app.mcp.client_configs import build_mcp_info

router = APIRouter(prefix="/api/mcp", tags=["MCP"])


@router.get("/info")
def mcp_info():
    """Return MCP tools, permission tiers, transport status and redacted client snippets."""
    return build_mcp_info()
