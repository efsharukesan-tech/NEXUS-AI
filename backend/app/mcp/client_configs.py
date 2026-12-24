"""Read-only MCP client configuration catalog (Phase 7 Step 4).

Pure standard-library helpers behind `GET /api/mcp/info`. This module never
reads `.env` secrets, API keys or remote Bearer tokens, and never includes any
credential in the generated snippets.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

BACKEND_DIR = Path(__file__).resolve().parents[2]

MCP_SERVER_NAME = "nexus-ai"
MCP_HTTP_ENV_FLAG = "NEXUS_MCP_HTTP_ENABLED"
MCP_HTTP_ENDPOINT = "/mcp"
MEMORY_MCP_ENV_FLAG = "NEXUS_MEMORY_MCP_ENABLED"

MCP_PERMISSION_TIERS: List[Dict[str, Any]] = [
    {
        "level": 1,
        "name": "LEVEL_1_SAFE",
        "label": "Safe",
        "behavior": "Executed immediately through the existing executor, logged to AutomationLog, and traced in Observability with source='mcp'.",
    },
    {
        "level": 2,
        "name": "LEVEL_2_CONFIRMATION",
        "label": "Approval required",
        "behavior": "Never executed by MCP. Returns status='awaiting_approval' and directs the user to the NEXUS AI UI or /mobile.",
    },
    {
        "level": 3,
        "name": "LEVEL_3_RESTRICTED",
        "label": "Blocked",
        "behavior": "Never executed by MCP. Returns status='blocked' with zero execution calls.",
    },
]

MCP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "get_daily_briefing",
        "tier": "read_only",
        "description": "Get the offline daily briefing: pending tasks, next/today schedules, reminders and unacknowledged alert count.",
    },
    {
        "name": "search_knowledge",
        "tier": "read_only",
        "description": "Search the local BM25 knowledge base and return titles, snippets and citations (top_k clamped to 1-15).",
    },
    {
        "name": "list_captures",
        "tier": "read_only",
        "description": "List active, non-archived quick captures with optional keyword/kind filters and a limit.",
    },
    {
        "name": "list_reminders",
        "tier": "read_only",
        "description": "List reminders (excluding done by default) plus the current due count.",
    },
    {
        "name": "get_system_alerts",
        "tier": "read_only",
        "description": "Get a live health snapshot and watchdog alerts; unacknowledged alerts only by default.",
    },
    {
        "name": "list_routines",
        "tier": "read_only",
        "description": "List routines with their step count and maximum permission level.",
    },
    {
        "name": "list_pending_organizer_previews",
        "tier": "read_only",
        "description": "List pending organizer dry-run previews only (status='preview').",
    },
    {
        "name": "create_capture",
        "tier": "safe_write",
        "description": "Create a capture with http/https-only URL safety, automatic tag/kind handling and RAG auto-indexing (source='mcp').",
    },
    {
        "name": "create_reminder",
        "tier": "safe_write",
        "description": "Create a reminder using the existing quick-time parser and validation.",
    },
    {
        "name": "create_organizer_preview",
        "tier": "safe_write",
        "description": "Create a read-only organizer dry-run preview with existing protected-path guards. Never moves or deletes files.",
    },
    {
        "name": "run_safe_tool",
        "tier": "permission_gated",
        "description": "Run an automation tool through the existing permission gate: Level 1 executes; Level 2 returns awaiting_approval; Level 3 returns blocked.",
    },
]

# Phase 8 Step 2 temporal memory tools. Exposed only when
# NEXUS_MEMORY_MCP_ENABLED=1 so the default MCP tool surface stays backward
# compatible with existing clients/tests.
MCP_MEMORY_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "query_memory_current",
        "tier": "read_only",
        "description": "Query currently active personal memory facts with optional keyword/subject filters and a limit.",
    },
    {
        "name": "query_memory_as_of",
        "tier": "read_only",
        "description": "Time-travel query: return memory facts that were valid at an ISO-8601 instant.",
    },
    {
        "name": "get_memory_timeline",
        "tier": "read_only",
        "description": "Return the ordered v1..vN evolution chain of memory facts for a subject/predicate.",
    },
    {
        "name": "remember_fact",
        "tier": "safe_write",
        "description": "Store a personal memory fact (source='mcp'). Secret-guarded, duplicate-safe, and never silently overwrites a conflicting single-cardinality fact.",
    },
]

MCP_RESOURCES: List[Dict[str, str]] = [
    {"uri": "nexus://briefing/today", "name": "daily_briefing", "description": "Today's offline briefing summary."},
    {"uri": "nexus://captures/recent", "name": "recent_captures", "description": "Recent active captures."},
    {"uri": "nexus://reminders/upcoming", "name": "upcoming_reminders", "description": "Open reminders and due count."},
    {"uri": "nexus://alerts/open", "name": "open_alerts", "description": "Live health snapshot and unacknowledged alerts."},
    {"uri": "nexus://routines/catalog", "name": "routines_catalog", "description": "Saved routines with step counts and permission levels."},
    {"uri": "nexus://organizer/previews", "name": "organizer_previews", "description": "Pending organizer preview runs only."},
]


def is_mcp_http_enabled() -> bool:
    """HTTP transport is opt-in and strictly OFF unless the env flag is exactly '1'."""
    return os.getenv(MCP_HTTP_ENV_FLAG, "0").strip() == "1"


def is_memory_mcp_enabled() -> bool:
    """Temporal memory MCP tools are opt-in: strictly OFF unless flag is exactly '1'."""
    return os.getenv(MEMORY_MCP_ENV_FLAG, "0").strip() == "1"


def resolve_python_executable() -> str:
    """Return the backend venv Python executable when present, else sys.executable."""
    windows_venv = BACKEND_DIR / "venv" / "Scripts" / "python.exe"
    if windows_venv.is_file():
        return str(windows_venv)
    posix_venv = BACKEND_DIR / "venv" / "bin" / "python"
    if posix_venv.is_file():
        return str(posix_venv)
    return sys.executable or "python"


def _stdio_entry(include_type: bool = False) -> Dict[str, Any]:
    entry: Dict[str, Any] = {}
    if include_type:
        entry["type"] = "stdio"
    entry["command"] = resolve_python_executable()
    entry["args"] = ["-m", "app.mcp.server"]
    entry["env"] = {"PYTHONPATH": str(BACKEND_DIR)}
    return entry


def build_client_configs() -> Dict[str, Dict[str, Any]]:
    """Return copy-ready, secret-free JSON config snippets for supported clients."""
    vscode_config = {"servers": {MCP_SERVER_NAME: _stdio_entry(include_type=True)}}
    cursor_config = {"mcpServers": {MCP_SERVER_NAME: _stdio_entry()}}
    claude_config = {"mcpServers": {MCP_SERVER_NAME: _stdio_entry()}}

    def _entry(path: str, config: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "path": path,
            "config": config,
            "json": json.dumps(config, indent=2, ensure_ascii=False),
        }

    return {
        "vscode": _entry(".vscode/mcp.json", vscode_config),
        "cursor": _entry(".cursor/mcp.json", cursor_config),
        "claude_desktop": _entry("claude_desktop_config.json", claude_config),
    }


def build_mcp_info() -> Dict[str, Any]:
    """Build the public, read-only payload for GET /api/mcp/info."""
    try:
        from app.config import settings
        server_version = str(settings.version)
    except Exception:
        server_version = ""
    try:
        from importlib.metadata import version as _pkg_version
        sdk_version = _pkg_version("mcp")
    except Exception:
        sdk_version = "2.4.0"

    python_executable = resolve_python_executable()
    http_enabled = is_mcp_http_enabled()
    memory_enabled = is_memory_mcp_enabled()
    clients = build_client_configs()
    tools = list(MCP_TOOLS) + (list(MCP_MEMORY_TOOLS) if memory_enabled else [])
    return {
        "server": {
            "name": MCP_SERVER_NAME,
            "version": server_version,
            "protocol": "mcp",
            "sdk": "mcp",
            "sdk_version": sdk_version,
            "transport_default": "stdio",
        },
        "transport": {
            "stdio": {
                "enabled": True,
                "command": python_executable,
                "args": ["-m", "app.mcp.server"],
                "cwd": str(BACKEND_DIR),
                "note": "Run from backend/ or set PYTHONPATH to backend; stdout carries only MCP JSON-RPC frames.",
            },
            "streamable_http": {
                "enabled": http_enabled,
                "endpoint": MCP_HTTP_ENDPOINT,
                "env_flag": MCP_HTTP_ENV_FLAG,
                "auth": "Bearer token issued by the existing NEXUS mobile pairing flow",
                "localhost_only": True,
                "default_enabled": False,
                "note": "Opt-in only when NEXUS_MCP_HTTP_ENABLED=1. Credentials are never returned by this endpoint.",
            },
        },
        "permission_tiers": MCP_PERMISSION_TIERS,
        "tools": tools,
        "tool_count": len(tools),
        "memory": {
            "enabled": memory_enabled,
            "env_flag": MEMORY_MCP_ENV_FLAG,
            "default_enabled": False,
            "tools": [item["name"] for item in MCP_MEMORY_TOOLS],
            "note": "Temporal memory MCP tools are exposed only when NEXUS_MEMORY_MCP_ENABLED=1.",
        },
        "resources": MCP_RESOURCES,
        "resource_count": len(MCP_RESOURCES),
        "clients": clients,
        "snippets": {key: value["json"] for key, value in clients.items()},
    }
