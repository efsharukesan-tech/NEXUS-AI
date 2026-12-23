"""Opt-In Smart Clipboard & Error Watchman service (Phase 7 Step 6).

Privacy-first design:
- Double-gated OFF by default: background clipboard polling only runs when
  `NEXUS_CLIPBOARD_WATCH_ENABLED == "1"` AND `clipboard_settings.enabled` is true;
  desktop toasts additionally require `NEXUS_CLIPBOARD_TOAST == "1"` AND
  `clipboard_settings.toast_enabled` is true.
- Credentials/API keys are blocked before storage. Blocked events keep only
  rule labels and a generic summary: no preview, no diagnostics, no toast, no RAG.
- Only a bounded, secret-masked preview is stored. Raw clipboard text is never
  persisted or logged.
- The Win32 reader uses standard-library `ctypes` (`OpenClipboard` /
  `GetClipboardData(CF_UNICODETEXT)`) with a `finally: CloseClipboard()`.
  It never spawns PowerShell or any background subprocess.
- 100% offline/deterministic classification, diagnostics, formatting and
  release of saved Inbox snippets.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.capture import CaptureItem
from app.models.clipboard import ClipboardEvent, ClipboardSetting
from app.services import capture_service

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
DEFAULT_POLL_INTERVAL_SECONDS = 5
MIN_POLL_INTERVAL_SECONDS = 2
MAX_POLL_INTERVAL_SECONDS = 60
DEFAULT_MAX_CHARS = 12000
MIN_MAX_CHARS = 64
MAX_MAX_CHARS = 50000
DEFAULT_RETENTION_HOURS = 24
MIN_RETENTION_HOURS = 1
MAX_RETENTION_HOURS = 720
MAX_PREVIEW_CHARS = 1200
MAX_SUMMARY_CHARS = 240
MAX_IGNORED_APPS = 50
MAX_IGNORED_APP_CHARS = 80

DEFAULT_IGNORED_APPS: List[str] = [
    "KeePass",
    "KeePassXC",
    "1Password",
    "Bitwarden",
    "LastPass",
    "Dashlane",
    "Enpass",
    "Keeper",
    "RoboForm",
    "NordPass",
    "Proton Pass",
    "Sticky Password",
    "SafeInCloud",
    "KeeWeb",
]

KINDS = (
    "python_traceback",
    "js_error",
    "powershell_error",
    "sql_error",
    "json_invalid",
    "json_valid",
    "shell_command",
    "url",
    "plain_text",
)
STATUSES = ("pending", "dismissed", "saved_to_inbox", "blocked_secret")
SECRET_BLOCKED_STATUS = "blocked_secret"
BLOCKED_SUMMARY = "Skipped: sensitive credential pattern detected"

NotifierFunc = Callable[[str, str, str], Any]
ClipboardReader = Callable[[], Optional[str]]
AppNameProvider = Callable[[], Optional[str]]


class ClipboardError(Exception):
    """User-facing validation/refusal error with an HTTP status code."""

    status_code = 400

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class ClipboardNotFound(ClipboardError):
    status_code = 404


# ---------------------------------------------------------------------------
# Time / env / JSON helpers
# ---------------------------------------------------------------------------
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: Optional[datetime]) -> Optional[str]:
    dt = _as_utc(value)
    return dt.isoformat() if dt is not None else None


def _json_loads(raw: Any, fallback: Any) -> Any:
    if raw is None:
        return fallback
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return fallback
    return value if isinstance(value, type(fallback)) else fallback


def _json_list(raw: Any) -> List[str]:
    loaded = _json_loads(raw, [])
    return [str(item) for item in loaded if isinstance(item, str)]


def _json_dict(raw: Any) -> Dict[str, Any]:
    loaded = _json_loads(raw, {})
    return loaded if isinstance(loaded, dict) else {}


def is_clipboard_watch_enabled() -> bool:
    """Strict env gate: only the exact string "1" enables background polling."""
    return os.getenv("NEXUS_CLIPBOARD_WATCH_ENABLED", "0").strip() == "1"


def is_clipboard_toast_enabled() -> bool:
    """Strict env gate: only the exact string "1" enables desktop toasts."""
    return os.getenv("NEXUS_CLIPBOARD_TOAST", "0").strip() == "1"


def _is_ai_diagnose_enabled() -> bool:
    """Optional cloud enrichment is strictly opt-in (default OFF)."""
    return os.getenv("NEXUS_CLIPBOARD_AI_DIAGNOSE", "0").strip() == "1"


# ---------------------------------------------------------------------------
# Secret & credential guard (labels only — never raw matched values)
# ---------------------------------------------------------------------------
def _mask_db_url(match: "re.Match[str]") -> str:
    return f"{match.group('scheme')}://{match.group('user')}:[REDACTED]@"


def _mask_env_assignment(match: "re.Match[str]") -> str:
    return f"{match.group('key')}{match.group('sep')}[REDACTED]"


_SECRET_RULES: List[Tuple[str, "re.Pattern[str]", Any]] = [
    (
        "pem_private_key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?"
            r"(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        "db_url_password",
        re.compile(
            r"(?i)\b(?P<scheme>(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|"
            r"redis|rediss|amqp|amqps|mssql|sqlserver|oracle))://"
            r"(?P<user>[^\s:/@]+):(?P<password>[^\s@/]+)@"
        ),
        _mask_db_url,
    ),
    (
        "bearer_token",
        re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
        "Bearer [REDACTED]",
    ),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\b"),
        "[REDACTED_JWT]",
    ),
    (
        "groq_api_key",
        re.compile(r"\bgsk_[A-Za-z0-9_-]{6,}\b"),
        "[REDACTED]",
    ),
    (
        "openai_anthropic_key",
        re.compile(r"\bsk-(?:proj-|ant-api\d+-)?[A-Za-z0-9_-]{8,}\b"),
        "[REDACTED]",
    ),
    (
        "github_token",
        re.compile(
            r"\b(?:gh[pousr]_[A-Za-z0-9]{12,}|github_pat_[A-Za-z0-9_]{12,})\b"
        ),
        "[REDACTED]",
    ),
    (
        "aws_access_key",
        re.compile(r"\bAKIA[0-9A-Z]{12,}\b"),
        "[REDACTED]",
    ),
    (
        "google_api_key",
        re.compile(r"\bAIza[0-9A-Za-z_-]{12,}\b"),
        "[REDACTED]",
    ),
    (
        "slack_token",
        re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{8,}\b"),
        "[REDACTED]",
    ),
    (
        "discord_token",
        re.compile(
            r"\b(?:mfa\.[A-Za-z0-9_-]{20,}|"
            r"[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{20,})\b"
        ),
        "[REDACTED]",
    ),
    (
        "env_assignment",
        re.compile(
            r"(?im)\b(?P<key>GROQ_API_KEY|OPENAI_API_KEY|ANTHROPIC_API_KEY|API_KEY|"
            r"APIKEY|SECRET_KEY|SECRET|ACCESS_TOKEN|REFRESH_TOKEN|AUTH_TOKEN|TOKEN|"
            r"PASSWORD|PASSWD|PWD|PRIVATE_KEY|CLIENT_SECRET)\b"
            r"(?P<sep>\s*=\s*)(?P<quote>['\"]?)(?P<value>[^\s'\"#]{4,})(?P=quote)"
        ),
        _mask_env_assignment,
    ),
]

_SECRET_KEY_RE = re.compile(
    r"(api[_-]?key|apikey|groq[_-]?api[_-]?key|token|authorization|auth|password|"
    r"passwd|pwd|secret|credential|bearer|private[_-]?key|session[_-]?key)",
    re.IGNORECASE,
)


def _redact_string(value: str) -> str:
    redacted = value
    for _label, pattern, replacement in _SECRET_RULES:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def redact_secrets(value: Any, key: Optional[str] = None) -> Any:
    """Recursively redact secret-like keys and values without mutating input."""
    if key is not None and _SECRET_KEY_RE.search(str(key)):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): redact_secrets(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_secrets(item) for item in value]
    if isinstance(value, str):
        return _redact_string(value)
    return value


def scan_and_redact_secrets(text: Any) -> Dict[str, Any]:
    """Detect credential patterns and return labels plus redacted text only.

    The return value never includes the original unredacted text or any matched
    secret substring.
    """
    raw = text if isinstance(text, str) else ""
    labels: List[str] = []
    for label, pattern, _replacement in _SECRET_RULES:
        if pattern.search(raw):
            labels.append(label)
    labels = sorted(set(labels))
    if not labels:
        return {"has_secret": False, "labels": [], "redacted_text": raw}
    redacted = raw
    for _label, pattern, replacement in _SECRET_RULES:
        redacted = pattern.sub(replacement, redacted)
    return {"has_secret": True, "labels": labels, "redacted_text": redacted}


def _normalize_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()


def _content_hash(normalized: str) -> str:
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _bounded_preview(text: str, limit: int = MAX_PREVIEW_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n... [truncated]"


def _bounded_summary(text: str, limit: int = MAX_SUMMARY_CHARS) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip() + "…"


def _first_nonempty_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


# ---------------------------------------------------------------------------
# Additive schema & singleton settings
# ---------------------------------------------------------------------------
def ensure_clipboard_schema(engine: Engine) -> None:
    """Non-destructive additive migration: create clipboard tables if missing."""
    ClipboardSetting.__table__.create(bind=engine, checkfirst=True)
    ClipboardEvent.__table__.create(bind=engine, checkfirst=True)


def _new_settings_row() -> ClipboardSetting:
    now = _utcnow()
    return ClipboardSetting(
        id=1,
        enabled=False,
        toast_enabled=False,
        poll_interval_seconds=DEFAULT_POLL_INTERVAL_SECONDS,
        max_chars=DEFAULT_MAX_CHARS,
        retention_hours=DEFAULT_RETENTION_HOURS,
        ignored_apps_json=json.dumps(DEFAULT_IGNORED_APPS, ensure_ascii=False),
        updated_at=now,
    )


def _get_settings_row(db: Session, *, create: bool = True) -> Optional[ClipboardSetting]:
    row = db.get(ClipboardSetting, 1)
    if row is None and create:
        row = _new_settings_row()
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def _settings_to_dict(row: ClipboardSetting) -> Dict[str, Any]:
    return {
        "id": row.id,
        "enabled": bool(row.enabled),
        "toast_enabled": bool(row.toast_enabled),
        "poll_interval_seconds": int(row.poll_interval_seconds),
        "max_chars": int(row.max_chars),
        "retention_hours": int(row.retention_hours),
        "ignored_apps": _json_list(row.ignored_apps_json),
        "updated_at": _iso(row.updated_at),
    }


def get_settings(db: Session) -> Dict[str, Any]:
    row = _get_settings_row(db, create=True)
    assert row is not None
    return _settings_to_dict(row)


def _clean_ignored_apps(raw: Any) -> List[str]:
    if not isinstance(raw, (list, tuple)):
        raise ClipboardError("ignored_apps must be a list of application names.", 422)
    if len(raw) > MAX_IGNORED_APPS:
        raise ClipboardError(f"ignored_apps supports at most {MAX_IGNORED_APPS} entries.", 422)
    cleaned: List[str] = []
    seen = set()
    for item in raw:
        if not isinstance(item, str):
            raise ClipboardError("ignored_apps entries must be strings.", 422)
        value = item.strip()
        if not value:
            continue
        if len(value) > MAX_IGNORED_APP_CHARS:
            raise ClipboardError(
                f"ignored_apps entries must be {MAX_IGNORED_APP_CHARS} characters or fewer.",
                422,
            )
        key = value.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(value)
    return cleaned


def update_settings(db: Session, data: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise ClipboardError("Settings payload must be an object.", 422)
    allowed = {
        "enabled",
        "toast_enabled",
        "poll_interval_seconds",
        "max_chars",
        "retention_hours",
        "ignored_apps",
    }
    unknown = sorted(set(data.keys()) - allowed)
    if unknown:
        raise ClipboardError(f"Unknown setting field(s): {', '.join(unknown)}.", 422)

    row = _get_settings_row(db, create=True)
    assert row is not None
    if "enabled" in data and data["enabled"] is not None:
        if not isinstance(data["enabled"], bool):
            raise ClipboardError("enabled must be true or false.", 422)
        row.enabled = data["enabled"]
    if "toast_enabled" in data and data["toast_enabled"] is not None:
        if not isinstance(data["toast_enabled"], bool):
            raise ClipboardError("toast_enabled must be true or false.", 422)
        row.toast_enabled = data["toast_enabled"]
    if "poll_interval_seconds" in data and data["poll_interval_seconds"] is not None:
        value = data["poll_interval_seconds"]
        if not isinstance(value, int) or isinstance(value, bool):
            raise ClipboardError("poll_interval_seconds must be an integer.", 422)
        if not MIN_POLL_INTERVAL_SECONDS <= value <= MAX_POLL_INTERVAL_SECONDS:
            raise ClipboardError(
                f"poll_interval_seconds must be between {MIN_POLL_INTERVAL_SECONDS} "
                f"and {MAX_POLL_INTERVAL_SECONDS}.",
                422,
            )
        row.poll_interval_seconds = value
    if "max_chars" in data and data["max_chars"] is not None:
        value = data["max_chars"]
        if not isinstance(value, int) or isinstance(value, bool):
            raise ClipboardError("max_chars must be an integer.", 422)
        if not MIN_MAX_CHARS <= value <= MAX_MAX_CHARS:
            raise ClipboardError(
                f"max_chars must be between {MIN_MAX_CHARS} and {MAX_MAX_CHARS}.",
                422,
            )
        row.max_chars = value
    if "retention_hours" in data and data["retention_hours"] is not None:
        value = data["retention_hours"]
        if not isinstance(value, int) or isinstance(value, bool):
            raise ClipboardError("retention_hours must be an integer.", 422)
        if not MIN_RETENTION_HOURS <= value <= MAX_RETENTION_HOURS:
            raise ClipboardError(
                f"retention_hours must be between {MIN_RETENTION_HOURS} "
                f"and {MAX_RETENTION_HOURS}.",
                422,
            )
        row.retention_hours = value
    if "ignored_apps" in data and data["ignored_apps"] is not None:
        row.ignored_apps_json = json.dumps(
            _clean_ignored_apps(data["ignored_apps"]), ensure_ascii=False
        )
    row.updated_at = _utcnow()
    db.commit()
    db.refresh(row)
    return _settings_to_dict(row)


def _db_watch_enabled(db: Session) -> bool:
    row = db.get(ClipboardSetting, 1)
    return bool(row is not None and row.enabled)


# ---------------------------------------------------------------------------
# Deterministic offline classifier & diagnostics (zero LLM calls)
# ---------------------------------------------------------------------------
_PY_HEADER_RE = re.compile(r"Traceback \(most recent call last\):")
_PY_FRAME_RE = re.compile(r'File "([^"]+)", line (\d+)')
_PY_EXC_RE = re.compile(
    r"^(?P<type>[A-Za-z_][\w.]*(?:Error|Exception|Warning|Exit|Interrupt)):\s*(?P<msg>.*)$"
)

_PS_MARKERS_RE = re.compile(
    r"(?im)(?:CategoryInfo\s*:|FullyQualifiedErrorId\s*:|At line:\d+\s+char:\d+|"
    r"^\s*At\s+[A-Za-z]:\\[^\n:]+:\d+\s+char:\d+)"
)
_PS_FILE_RE = re.compile(
    r"(?im)^\s*At\s+(?P<file>[A-Za-z]:\\[^\n:]+):(?P<line>\d+)\s+char:(?P<col>\d+)"
)
_PS_LINE_RE = re.compile(r"(?im)\bAt\s+line:(?P<line>\d+)\s+char:(?P<col>\d+)")

_JS_HEADLINE_RE = re.compile(
    r"^(?:Uncaught\s+)?(?P<type>[A-Za-z_][\w.]*(?:Error|Exception)):\s*(?P<msg>.*)$"
)
_JS_FRAME_RE = re.compile(
    r"(?:\(|\bat\s+)(?P<file>[^()\s]+?):(?P<line>\d+)(?::(?P<col>\d+))?"
)

_SQL_MARKERS_RE = re.compile(
    r"(?im)(?:^|\b)(?:sqlite3|psycopg2|pymysql|mysql\.connector|sqlalchemy\.exc|"
    r"asyncpg|pyodbc)\.\w*(?:Error|Exception)|SQLSTATE|ORA-\d{5}|"
    r"syntax error at or near|no such table:|no such column:|"
    r"duplicate key value violates unique constraint|UNIQUE constraint failed|"
    r"FOREIGN KEY constraint failed|near \"[^\"]+\": syntax error|"
    r"you have an error in your sql syntax"
)
_SQL_HEADLINE_RE = re.compile(
    r"^(?:sqlalchemy\.exc\.)?(?P<type>[A-Za-z_][\w.]*(?:Error|Exception)):\s*(?P<msg>.*)$"
)

_SHELL_PROMPT_RE = re.compile(
    r"^(?:PS\s+[^>\n]{0,120}>|[A-Za-z]:\\[^>\n]{0,200}>|\$|>)\s*"
)
_SHELL_TOKEN_RE = re.compile(r"^(?P<token>[A-Za-z][\w.-]*)\b")
_SHELL_TOKENS = {
    "rm", "remove-item", "del", "erase", "rmdir", "rd", "git", "drop", "truncate",
    "delete", "format-volume", "diskpart", "bcdedit", "reg", "shutdown",
    "restart-computer", "stop-computer", "set-executionpolicy", "takeown", "icacls",
    "sudo", "chmod", "chown", "curl", "wget", "invoke-webrequest", "iwr",
    "invoke-restmethod", "docker", "kubectl", "npm", "npx", "pip", "pip3", "python",
    "python3", "py", "node", "deno", "bash", "sh", "zsh", "powershell", "pwsh",
    "cmd", "psql", "mysql", "sqlite3", "ssh", "scp", "rsync", "tar", "unzip",
    "copy", "copy-item", "move", "move-item", "mkdir", "ls", "dir", "cat", "type",
    "get-childitem", "gci", "get-content", "gc", "taskkill", "stop-process",
    "start-process", "kill", "pkill", "export", "set", "winget", "choco", "msiexec",
}

_SHELL_RISK_RULES: List[Tuple[str, str, "re.Pattern[str]"]] = [
    (
        "destructive_delete",
        "destructive file deletion",
        re.compile(
            r"(?i)(?:\brm\s+(?:-[A-Za-z]*r[A-Za-z]*f[A-Za-z]*|-[A-Za-z]*f[A-Za-z]*r[A-Za-z]*|"
            r"-r\s+-f|-f\s+-r)\b|\bRemove-Item\b[^\n]*(?:-Recurse[^\n]*-Force|"
            r"-Force[^\n]*-Recurse|-Recurse\b)|\b(?:del|erase)\b[^\n]*\s/[sqf]\b|"
            r"\brmdir\b[^\n]*\s/s\b|\bgit\s+clean\s+-[A-Za-z]*f\b|"
            r"\bgit\s+reset\s+--hard\b)"
        ),
    ),
    (
        "force_push",
        "forced git push",
        re.compile(r"(?i)\bgit\s+push\b[^\n]*(?:--force\b|-f\b)"),
    ),
    (
        "destructive_sql",
        "destructive SQL statement",
        re.compile(
            r"(?i)(?:\b(?:DROP\s+(?:TABLE|DATABASE|SCHEMA|INDEX|VIEW)|"
            r"TRUNCATE(?:\s+TABLE)?)\b|\bDELETE\s+FROM\s+\S+\s*;?\s*$)"
        ),
    ),
    (
        "system_modification",
        "system or security configuration change",
        re.compile(
            r"(?i)\b(?:Format-Volume|diskpart|bcdedit|reg\s+delete|shutdown|"
            r"Restart-Computer|Stop-Computer|Set-ExecutionPolicy|takeown|icacls)\b"
        ),
    ),
    (
        "privilege_escalation",
        "privilege escalation",
        re.compile(r"(?i)(?:\bsudo\b|\bStart-Process\b[^\n]*-Verb\s+RunAs\b|\bRunAs\b)"),
    ),
    (
        "pipe_to_shell",
        "downloaded content piped to a shell",
        re.compile(
            r"(?i)\b(?:curl|wget|Invoke-WebRequest|iwr|Invoke-RestMethod)\b[^\n]*"
            r"\|\s*(?:sh|bash|zsh|iex|Invoke-Expression|powershell|cmd)\b"
        ),
    ),
    (
        "world_writable",
        "world-writable permissions",
        re.compile(r"(?i)\bchmod\s+(?:-[A-Za-z]+\s+)?(?:0?777|a\+rwx)\b"),
    ),
]

_URL_SCHEME_RE = re.compile(r"^(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*):")
_URL_KNOWN_PREFIXES = (
    "http://", "https://", "javascript:", "file:", "data:", "vbscript:",
    "blob:", "mailto:", "about:", "chrome:", "ms-msdt:",
)


def _lines(text: str) -> List[str]:
    return [line.rstrip() for line in text.splitlines()]


def _looks_like_python_traceback(text: str) -> bool:
    return bool(_PY_HEADER_RE.search(text) or _PY_FRAME_RE.search(text))


def _analyze_python_traceback(text: str) -> Dict[str, Any]:
    lines = _lines(text)
    frames = _PY_FRAME_RE.findall(text)
    exc_type: Optional[str] = None
    exc_msg = ""
    for line in lines:
        match = _PY_EXC_RE.match(line.strip())
        if match:
            exc_type = match.group("type")
            exc_msg = match.group("msg").strip()
    if exc_type is None:
        last = _first_nonempty_line("\n".join(reversed(lines)))
        if last and ":" in last:
            possible_type, possible_msg = last.split(":", 1)
            if re.match(r"^[A-Za-z_][\w.]*$", possible_type.strip()):
                exc_type = possible_type.strip()
                exc_msg = possible_msg.strip()
        if exc_type is None:
            exc_type = "Traceback"
            exc_msg = last[:200]
    file_hint: Optional[str] = None
    line_hint: Optional[int] = None
    if frames:
        file_hint, raw_line = frames[-1]
        try:
            line_hint = int(raw_line)
        except (TypeError, ValueError):
            line_hint = None
    headline = f"{exc_type}: {exc_msg}" if exc_msg else str(exc_type)
    message = _bounded_summary(exc_msg, 300)
    return {
        "kind": "python_traceback",
        "summary": _bounded_summary(headline, 200),
        "diagnostics": {
            "kind": "python_traceback",
            "headline": _bounded_summary(headline, 300),
            "exception_type": exc_type,
            "message": message,
            "file": file_hint,
            "line": line_hint,
            "frame_count": len(frames),
            "risk_flags": [],
            "risk_level": "none",
            "suggested_actions": [
                "Inspect the last stack frame and the raised exception type.",
                "Reproduce the failure with the smallest possible input.",
                "Add a regression test once the fix is verified.",
            ],
        },
        "risk_flags": [],
    }


def _looks_like_powershell_error(text: str) -> bool:
    return bool(_PS_MARKERS_RE.search(text))


def _analyze_powershell_error(text: str) -> Dict[str, Any]:
    lines = _lines(text)
    headline = ""
    exception_type: Optional[str] = None
    message = ""
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith(("+", "At ", "CategoryInfo", "FullyQualifiedErrorId", "PS ")):
            continue
        if " : " in stripped:
            left, right = stripped.split(" : ", 1)
            headline = stripped
            exception_type = left.strip() or None
            message = right.strip()
            break
        if re.match(r"^[A-Za-z_][\w.]*(?:Exception|Error)\b", stripped):
            headline = stripped
            if ":" in stripped:
                left, right = stripped.split(":", 1)
                exception_type = left.strip()
                message = right.strip()
            break
    if not headline:
        headline = _first_nonempty_line(text)
    file_hint: Optional[str] = None
    line_hint: Optional[int] = None
    col_hint: Optional[int] = None
    match = _PS_FILE_RE.search(text)
    if match:
        file_hint = match.group("file")
        line_hint = int(match.group("line"))
        col_hint = int(match.group("col"))
    else:
        match = _PS_LINE_RE.search(text)
        if match:
            line_hint = int(match.group("line"))
            col_hint = int(match.group("col"))
    return {
        "kind": "powershell_error",
        "summary": _bounded_summary(headline, 200),
        "diagnostics": {
            "kind": "powershell_error",
            "headline": _bounded_summary(headline, 300),
            "exception_type": exception_type,
            "message": _bounded_summary(message, 300),
            "file": file_hint,
            "line": line_hint,
            "column": col_hint,
            "risk_flags": [],
            "risk_level": "none",
            "suggested_actions": [
                "Verify the command name, path and permissions.",
                "Check the reported line/character and quoting.",
                "Re-run with -ErrorAction Stop for a clearer message.",
            ],
        },
        "risk_flags": [],
    }


def _looks_like_js_error(text: str) -> bool:
    if re.search(r"(?im)^\s*Uncaught\s+", text):
        return True
    has_stack = bool(re.search(r"(?m)^\s+at\s+\S+", text))
    for line in _lines(text):
        match = _JS_HEADLINE_RE.match(line.strip())
        if match and has_stack:
            return True
    return False


def _analyze_js_error(text: str) -> Dict[str, Any]:
    lines = _lines(text)
    exc_type: Optional[str] = None
    exc_msg = ""
    for line in lines:
        match = _JS_HEADLINE_RE.match(line.strip())
        if match:
            exc_type = match.group("type")
            exc_msg = match.group("msg").strip()
            break
    if exc_type is None:
        first = _first_nonempty_line(text)
        if ":" in first:
            left, right = first.split(":", 1)
            exc_type = left.replace("Uncaught", "").strip() or "Error"
            exc_msg = right.strip()
        else:
            exc_type = "Error"
            exc_msg = first[:200]
    file_hint: Optional[str] = None
    line_hint: Optional[int] = None
    col_hint: Optional[int] = None
    for raw in lines:
        if not re.match(r"^\s+at\s+", raw):
            continue
        match = _JS_FRAME_RE.search(raw)
        if match:
            file_hint = match.group("file")
            try:
                line_hint = int(match.group("line"))
            except (TypeError, ValueError):
                line_hint = None
            if match.group("col"):
                try:
                    col_hint = int(match.group("col"))
                except (TypeError, ValueError):
                    col_hint = None
            break
    headline = f"{exc_type}: {exc_msg}" if exc_msg else str(exc_type)
    return {
        "kind": "js_error",
        "summary": _bounded_summary(headline, 200),
        "diagnostics": {
            "kind": "js_error",
            "headline": _bounded_summary(headline, 300),
            "exception_type": exc_type,
            "message": _bounded_summary(exc_msg, 300),
            "file": file_hint,
            "line": line_hint,
            "column": col_hint,
            "risk_flags": [],
            "risk_level": "none",
            "suggested_actions": [
                "Check the reported stack frame file and line.",
                "Verify referenced variables/imports are defined before use.",
                "Guard nullable values before calling array/object methods.",
            ],
        },
        "risk_flags": [],
    }


def _looks_like_sql_error(text: str) -> bool:
    return bool(_SQL_MARKERS_RE.search(text))


def _analyze_sql_error(text: str) -> Dict[str, Any]:
    lines = _lines(text)
    exc_type: Optional[str] = None
    exc_msg = ""
    for line in lines:
        match = _SQL_HEADLINE_RE.match(line.strip())
        if match:
            exc_type = match.group("type")
            exc_msg = match.group("msg").strip()
            break
    if exc_type is None:
        first = _first_nonempty_line(text)
        if ":" in first:
            left, right = first.split(":", 1)
            exc_type = left.strip()
            exc_msg = right.strip()
        else:
            exc_type = "SQLError"
            exc_msg = first[:200]
    near_match = re.search(r'near\s+"([^"]+)"', text, re.IGNORECASE)
    hint = f"near token: {near_match.group(1)}" if near_match else None
    headline = f"{exc_type}: {exc_msg}" if exc_msg else str(exc_type)
    return {
        "kind": "sql_error",
        "summary": _bounded_summary(headline, 200),
        "diagnostics": {
            "kind": "sql_error",
            "headline": _bounded_summary(headline, 300),
            "exception_type": exc_type,
            "message": _bounded_summary(exc_msg, 300),
            "hint": hint,
            "risk_flags": [],
            "risk_level": "none",
            "suggested_actions": [
                "Inspect the SQL statement near the reported token.",
                "Verify table/column names and constraint values.",
                "Re-run against a copy before touching production data.",
            ],
        },
        "risk_flags": [],
    }


def _looks_like_json(text: str) -> bool:
    stripped = text.strip()
    return stripped.startswith(("{", "["))


def _analyze_json(text: str) -> Dict[str, Any]:
    stripped = text.strip()
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as exc:
        line_no = int(exc.lineno or 1)
        column = int(exc.colno or 1)
        message = _bounded_summary(str(exc.msg), 200)
        summary = f"Invalid JSON: {message} at line {line_no}, column {column}"
        return {
            "kind": "json_invalid",
            "summary": _bounded_summary(summary, 200),
            "diagnostics": {
                "kind": "json_invalid",
                "valid": False,
                "headline": _bounded_summary(summary, 300),
                "line": line_no,
                "column": column,
                "position": int(exc.pos or 0),
                "error": message,
                "syntax_hint": f"Line {line_no}, column {column}: {message}",
                "risk_flags": [],
                "risk_level": "none",
                "suggested_actions": [
                    f"Fix the JSON syntax near line {line_no}, column {column}.",
                    "Check for trailing commas, missing quotes or unclosed brackets.",
                    "Use Format JSON once the syntax is valid.",
                ],
            },
            "risk_flags": [],
        }
    json_type = type(parsed).__name__
    summary = f"Valid JSON {json_type}"
    return {
        "kind": "json_valid",
        "summary": summary,
        "diagnostics": {
            "kind": "json_valid",
            "valid": True,
            "json_type": json_type,
            "item_count": len(parsed) if isinstance(parsed, (dict, list)) else 1,
            "risk_flags": [],
            "risk_level": "none",
            "suggested_actions": [
                "Use Format JSON to pretty-print the stored redacted preview.",
                "Save to Inbox if this snippet should be searchable locally.",
            ],
        },
        "risk_flags": [],
    }


def _analyze_shell_command(text: str) -> Dict[str, Any]:
    first_line = _first_nonempty_line(text)
    cleaned = _SHELL_PROMPT_RE.sub("", first_line).strip()
    token_match = _SHELL_TOKEN_RE.match(cleaned)
    token = token_match.group("token").lower() if token_match else ""
    risk_flags: List[str] = []
    risk_labels: List[str] = []
    for flag, label, pattern in _SHELL_RISK_RULES:
        if pattern.search(text):
            risk_flags.append(flag)
            if label not in risk_labels:
                risk_labels.append(label)
    risk_level = "high" if risk_flags else "none"
    warning = (
        f"Potentially dangerous command detected: {', '.join(risk_labels)}."
        if risk_labels
        else None
    )
    display = _bounded_summary(first_line, 120)
    if risk_flags:
        summary = f"Risky shell command ({', '.join(risk_flags)}): {display}"
        suggested = [
            "Review the destructive or irreversible flags before running.",
            "Back up data or dry-run the command first.",
            "Prefer a reversible alternative when possible.",
        ]
    else:
        summary = f"Shell command: {display}"
        suggested = ["Review the command and paths before running."]
    return {
        "kind": "shell_command",
        "summary": _bounded_summary(summary, 200),
        "diagnostics": {
            "kind": "shell_command",
            "headline": display,
            "command_token": token or None,
            "risk_flags": risk_flags,
            "risk_labels": risk_labels,
            "risk_level": risk_level,
            "warning": warning,
            "suggested_actions": suggested,
        },
        "risk_flags": risk_flags,
    }


def _looks_like_shell_command(text: str) -> bool:
    first_line = _first_nonempty_line(text)
    if not first_line:
        return False
    cleaned = _SHELL_PROMPT_RE.sub("", first_line).strip()
    match = _SHELL_TOKEN_RE.match(cleaned)
    if match and match.group("token").lower() in _SHELL_TOKENS:
        return True
    return any(pattern.search(text) for _flag, _label, pattern in _SHELL_RISK_RULES)


def _looks_like_url(text: str) -> bool:
    stripped = text.strip()
    if not stripped or any(ch.isspace() for ch in stripped):
        return False
    lowered = stripped.lower()
    if lowered.startswith(_URL_KNOWN_PREFIXES):
        return True
    return "://" in stripped


def _analyze_url(text: str) -> Dict[str, Any]:
    stripped = text.strip()
    match = _URL_SCHEME_RE.match(stripped)
    scheme = match.group("scheme").lower() if match else ""
    hostname: Optional[str] = None
    try:
        parsed = urlsplit(stripped)
        hostname = parsed.hostname
    except ValueError:
        hostname = None
    risk_flags: List[str] = []
    if scheme in ("http", "https") and hostname:
        url_safe = True
        warning = None
        summary = f"Safe URL ({scheme}): {hostname}"
        suggested = ["Safe http/https URL.", "Save to Inbox to index the link locally."]
    else:
        url_safe = False
        if scheme in ("http", "https"):
            risk_flags.append("invalid_url")
            summary = f"Invalid URL: missing hostname ({scheme})"
            warning = "URL is missing a hostname."
        else:
            risk_flags.append("unsafe_url_scheme")
            summary = f"Unsafe URL scheme flagged: {scheme or 'unknown'}"
            warning = f"Unsafe URL scheme '{scheme or 'unknown'}' is not allowed."
        suggested = [
            "Do not open or execute this URL.",
            "Only http:// and https:// links are accepted.",
        ]
    return {
        "kind": "url",
        "summary": _bounded_summary(summary, 200),
        "diagnostics": {
            "kind": "url",
            "headline": _bounded_summary(summary, 300),
            "scheme": scheme or None,
            "hostname": hostname,
            "url_safe": url_safe,
            "warning": warning,
            "risk_flags": risk_flags,
            "risk_level": "high" if risk_flags else "none",
            "suggested_actions": suggested,
        },
        "risk_flags": risk_flags,
    }


def _analyze_plain_text(text: str) -> Dict[str, Any]:
    first = _first_nonempty_line(text)
    return {
        "kind": "plain_text",
        "summary": _bounded_summary(first, 120) or "Plain text",
        "diagnostics": {
            "kind": "plain_text",
            "headline": _bounded_summary(first, 300),
            "length": len(text),
            "line_count": len(text.splitlines()) or 1,
            "risk_flags": [],
            "risk_level": "none",
            "suggested_actions": ["Save to Inbox if this note is useful."],
        },
        "risk_flags": [],
    }


def _analyze_single_python_exception(text: str) -> Optional[Dict[str, Any]]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) != 1:
        return None
    match = _PY_EXC_RE.match(lines[0])
    if not match:
        return None
    return _analyze_python_traceback(text)


def classify_text(text: str) -> Tuple[str, str, Dict[str, Any]]:
    """Deterministically classify text and return (kind, summary, diagnostics)."""
    if _looks_like_python_traceback(text):
        result = _analyze_python_traceback(text)
    elif _looks_like_powershell_error(text):
        result = _analyze_powershell_error(text)
    elif _looks_like_js_error(text):
        result = _analyze_js_error(text)
    elif _looks_like_sql_error(text):
        result = _analyze_sql_error(text)
    elif _looks_like_json(text):
        result = _analyze_json(text)
    elif _looks_like_shell_command(text):
        result = _analyze_shell_command(text)
    elif _looks_like_url(text):
        result = _analyze_url(text)
    else:
        single_python = _analyze_single_python_exception(text)
        result = single_python or _analyze_plain_text(text)
    diagnostics = redact_secrets(result["diagnostics"])
    return str(result["kind"]), str(result["summary"]), diagnostics


def format_json_preview(text: str) -> Optional[str]:
    """Safely pretty-print JSON text; returns None if invalid or containing secrets."""
    if not isinstance(text, str):
        return None
    scan = scan_and_redact_secrets(text)
    if scan["has_secret"]:
        return None
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return None
    return json.dumps(parsed, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Notifications (double-gated: env flag AND DB setting)
# ---------------------------------------------------------------------------
def _default_clipboard_notify(title: str, message: str, severity: str = "warning") -> bool:
    try:
        from app.services import watchdog_service

        return bool(watchdog_service.send_windows_toast(title, message, severity))
    except Exception:
        return False


def _should_notify(kind: str, diagnostics: Dict[str, Any]) -> bool:
    if kind in ("python_traceback", "js_error", "powershell_error", "sql_error", "json_invalid"):
        return True
    if kind in ("shell_command", "url"):
        return bool(diagnostics.get("risk_flags"))
    return False


def _maybe_notify(
    notifier: Optional[NotifierFunc],
    settings_row: ClipboardSetting,
    summary: str,
    severity: str = "warning",
) -> bool:
    if notifier is None:
        return False
    if not is_clipboard_toast_enabled() or not bool(settings_row.toast_enabled):
        return False
    safe_message = _bounded_summary(summary, 200)
    try:
        result = notifier(
            "NEXUS AI Clipboard Watchman",
            safe_message,
            severity,
        )
        return bool(result) if result is not None else True
    except Exception:
        log.warning("Clipboard notification failed")
        return False


# ---------------------------------------------------------------------------
# Ignored apps, dedup, retention
# ---------------------------------------------------------------------------
def is_app_ignored(source_app: Optional[str], ignored_apps: List[str]) -> bool:
    if not source_app or not ignored_apps:
        return False
    raw = str(source_app).strip().lower()
    name = raw.replace("\\", "/").split("/")[-1]
    if name.endswith(".exe"):
        name = name[:-4]
    for item in ignored_apps:
        token = str(item).strip().lower()
        if not token:
            continue
        if token.endswith(".exe"):
            token = token[:-4]
        if token and (token in raw or token == name or token in name):
            return True
    return False


def cleanup_expired(db: Session, *, now: Optional[datetime] = None) -> int:
    """Delete clipboard events past `expires_at`; settings and captures are kept."""
    now_dt = _as_utc(now) or _utcnow()
    rows = list(db.scalars(select(ClipboardEvent)).all())
    expired = [
        row for row in rows
        if row.expires_at is not None and _as_utc(row.expires_at) <= now_dt
    ]
    for row in expired:
        db.delete(row)
    if expired:
        db.commit()
    return len(expired)


def _find_recent_duplicate(
    db: Session, content_hash: str, now_dt: datetime
) -> Optional[ClipboardEvent]:
    rows = list(
        db.scalars(
            select(ClipboardEvent)
            .where(ClipboardEvent.content_hash == content_hash)
            .order_by(ClipboardEvent.created_at.desc(), ClipboardEvent.id.desc())
        ).all()
    )
    for row in rows:
        if row.expires_at is None or _as_utc(row.expires_at) > now_dt:
            return row
    return None


def event_view(row: ClipboardEvent) -> Dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "summary": row.summary or "",
        "redacted_preview": row.redacted_preview if not bool(row.secret_detected) else None,
        "diagnostics": _json_dict(row.diagnostics_json),
        "secret_detected": bool(row.secret_detected),
        "secret_labels": _json_list(row.secret_labels_json),
        "status": row.status,
        "capture_id": row.capture_id,
        "created_at": _iso(row.created_at),
        "expires_at": _iso(row.expires_at),
    }


# ---------------------------------------------------------------------------
# Single-tick processor
# ---------------------------------------------------------------------------
def _skipped_result(reason: str, **extra: Any) -> Dict[str, Any]:
    result = {
        "stored": False,
        "duplicate": False,
        "skipped": True,
        "skipped_reason": reason,
        "has_secret": False,
        "secret_labels": [],
        "event": None,
        "notified": False,
    }
    result.update(extra)
    return result


def process_clipboard_snapshot(
    db: Session,
    raw_text: Optional[str],
    *,
    source_app: Optional[str] = None,
    now: Optional[datetime] = None,
    notifier: Optional[NotifierFunc] = None,
) -> Dict[str, Any]:
    """Process one clipboard snapshot with privacy guards. Never raises on content."""
    try:
        now_dt = _as_utc(now) or _utcnow()
        settings_row = _get_settings_row(db, create=True)
        assert settings_row is not None

        cleanup_expired(db, now=now_dt)

        normalized = _normalize_text(raw_text)
        if not normalized:
            return _skipped_result("empty")

        max_chars = max(MIN_MAX_CHARS, int(settings_row.max_chars or DEFAULT_MAX_CHARS))
        ignored_apps = _json_list(settings_row.ignored_apps_json)
        if source_app and is_app_ignored(source_app, ignored_apps):
            return _skipped_result("ignored_app")
        if len(normalized) > max_chars:
            return _skipped_result("too_large")

        content_hash = _content_hash(normalized)
        duplicate = _find_recent_duplicate(db, content_hash, now_dt)
        if duplicate is not None:
            return {
                "stored": False,
                "duplicate": True,
                "skipped": True,
                "skipped_reason": "duplicate",
                "has_secret": bool(duplicate.secret_detected),
                "secret_labels": _json_list(duplicate.secret_labels_json),
                "event": event_view(duplicate),
                "notified": False,
            }

        expires_at = now_dt + timedelta(
            hours=max(MIN_RETENTION_HOURS, int(settings_row.retention_hours or DEFAULT_RETENTION_HOURS))
        )
        scan = scan_and_redact_secrets(normalized)

        if scan["has_secret"]:
            labels = list(scan["labels"])
            row = ClipboardEvent(
                content_hash=content_hash,
                kind="plain_text",
                summary=BLOCKED_SUMMARY,
                redacted_preview=None,
                diagnostics_json=json.dumps({"blocked": True}, ensure_ascii=False),
                secret_detected=True,
                secret_labels_json=json.dumps(labels, ensure_ascii=False),
                status=SECRET_BLOCKED_STATUS,
                capture_id=None,
                created_at=now_dt,
                expires_at=expires_at,
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            log.info("Clipboard snapshot blocked: secret labels=%s", ",".join(labels))
            return {
                "stored": True,
                "duplicate": False,
                "skipped": False,
                "skipped_reason": None,
                "has_secret": True,
                "secret_labels": labels,
                "event": event_view(row),
                "notified": False,
            }

        kind, summary, diagnostics = classify_text(normalized)
        preview = _bounded_preview(scan["redacted_text"])
        row = ClipboardEvent(
            content_hash=content_hash,
            kind=kind,
            summary=summary,
            redacted_preview=preview,
            diagnostics_json=json.dumps(diagnostics, ensure_ascii=False, default=str),
            secret_detected=False,
            secret_labels_json="[]",
            status="pending",
            capture_id=None,
            created_at=now_dt,
            expires_at=expires_at,
        )
        db.add(row)
        db.commit()
        db.refresh(row)

        notified = False
        if _should_notify(kind, diagnostics):
            severity = "error" if kind in (
                "python_traceback", "js_error", "powershell_error", "sql_error"
            ) else "warning"
            notified = _maybe_notify(notifier, settings_row, summary, severity)

        return {
            "stored": True,
            "duplicate": False,
            "skipped": False,
            "skipped_reason": None,
            "has_secret": False,
            "secret_labels": [],
            "event": event_view(row),
            "notified": notified,
        }
    except Exception:
        # Never let a clipboard edge case crash a background loop. Do not log
        # the raw payload or exception values that could contain content.
        log.warning("Clipboard snapshot processing failed safely")
        try:
            db.rollback()
        except Exception:
            pass
        return _skipped_result("error")


# ---------------------------------------------------------------------------
# Manual analyze / list / actions
# ---------------------------------------------------------------------------
def _get_event(db: Session, event_id: int) -> ClipboardEvent:
    row = db.get(ClipboardEvent, int(event_id))
    if row is None:
        raise ClipboardNotFound("Clipboard event not found.")
    return row


def _refuse_secret_event(row: ClipboardEvent, action: str) -> None:
    if bool(row.secret_detected) or row.status == SECRET_BLOCKED_STATUS:
        raise ClipboardError(f"Blocked secret events cannot be {action}.", 400)


def analyze_text(
    db: Session,
    text: str,
    *,
    source_app: Optional[str] = None,
    save: bool = False,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Manual dry-run analysis; optionally persist via process_clipboard_snapshot."""
    normalized = _normalize_text(text)
    if not normalized:
        raise ClipboardError("Text is required.", 422)

    settings_row = _get_settings_row(db, create=True)
    assert settings_row is not None
    max_chars = max(MIN_MAX_CHARS, int(settings_row.max_chars or DEFAULT_MAX_CHARS))
    if len(normalized) > max_chars:
        return {
            "kind": None,
            "summary": "Skipped: clipboard content exceeds max_chars.",
            "redacted_preview": None,
            "diagnostics": {"kind": "too_large", "risk_flags": []},
            "secret_detected": False,
            "secret_labels": [],
            "has_secret": False,
            "saved": False,
            "duplicate": False,
            "skipped_reason": "too_large",
            "event": None,
        }

    scan = scan_and_redact_secrets(normalized)
    if scan["has_secret"]:
        labels = list(scan["labels"])
        result_event = None
        saved = False
        duplicate = False
        skipped_reason: Optional[str] = None
        if save:
            processed = process_clipboard_snapshot(
                db, normalized, source_app=source_app, now=now
            )
            result_event = processed.get("event")
            saved = bool(processed.get("stored"))
            duplicate = bool(processed.get("duplicate"))
            skipped_reason = processed.get("skipped_reason")
        return {
            "kind": None,
            "summary": BLOCKED_SUMMARY,
            "redacted_preview": None,
            "diagnostics": {"blocked": True, "risk_flags": []},
            "secret_detected": True,
            "secret_labels": labels,
            "has_secret": True,
            "saved": saved,
            "duplicate": duplicate,
            "skipped_reason": skipped_reason,
            "event": result_event,
        }

    kind, summary, diagnostics = classify_text(normalized)
    preview = _bounded_preview(scan["redacted_text"])
    result_event = None
    saved = False
    duplicate = False
    skipped_reason = None
    if save:
        processed = process_clipboard_snapshot(
            db, normalized, source_app=source_app, now=now
        )
        result_event = processed.get("event")
        saved = bool(processed.get("stored"))
        duplicate = bool(processed.get("duplicate"))
        skipped_reason = processed.get("skipped_reason")
        if duplicate and result_event is not None:
            kind = result_event.get("kind") or kind
            summary = result_event.get("summary") or summary
            preview = result_event.get("redacted_preview")
            diagnostics = result_event.get("diagnostics") or diagnostics
    return {
        "kind": kind,
        "summary": summary,
        "redacted_preview": preview,
        "diagnostics": diagnostics,
        "secret_detected": False,
        "secret_labels": [],
        "has_secret": False,
        "saved": saved,
        "duplicate": duplicate,
        "skipped_reason": skipped_reason,
        "event": result_event,
    }


def list_events(
    db: Session,
    *,
    kind: Optional[str] = None,
    status: Optional[str] = None,
    include_dismissed: bool = False,
    limit: int = 50,
) -> Dict[str, Any]:
    if kind and kind not in KINDS:
        raise ClipboardError("Unknown clipboard event kind filter.", 422)
    if status and status not in STATUSES:
        raise ClipboardError("Unknown clipboard event status filter.", 422)
    limit = max(1, min(int(limit), 200))
    stmt = select(ClipboardEvent)
    if kind:
        stmt = stmt.where(ClipboardEvent.kind == kind)
    if status:
        stmt = stmt.where(ClipboardEvent.status == status)
    if not include_dismissed:
        stmt = stmt.where(ClipboardEvent.status != "dismissed")
    stmt = stmt.order_by(
        ClipboardEvent.created_at.desc(), ClipboardEvent.id.desc()
    ).limit(limit)
    rows = list(db.scalars(stmt).all())
    pending_count = int(
        db.scalar(
            select(func.count(ClipboardEvent.id)).where(ClipboardEvent.status == "pending")
        )
        or 0
    )
    blocked_count = int(
        db.scalar(
            select(func.count(ClipboardEvent.id)).where(
                ClipboardEvent.status == SECRET_BLOCKED_STATUS
            )
        )
        or 0
    )
    return {
        "events": [event_view(row) for row in rows],
        "total": len(rows),
        "pending_count": pending_count,
        "blocked_secret_count": blocked_count,
    }


def format_event_json(db: Session, event_id: int) -> Dict[str, Any]:
    row = _get_event(db, event_id)
    _refuse_secret_event(row, "formatted")
    if row.kind != "json_valid":
        raise ClipboardError("Only valid JSON events can be formatted.", 400)
    preview = row.redacted_preview or ""
    if not preview.strip():
        raise ClipboardError("No stored redacted preview is available.", 400)
    formatted = format_json_preview(preview)
    if formatted is None:
        raise ClipboardError(
            "Stored preview is incomplete or unsafe and cannot be formatted.", 400
        )
    return {
        "event_id": row.id,
        "formatted_json": formatted,
        "redacted": True,
    }


def save_event_to_inbox(db: Session, event_id: int) -> Dict[str, Any]:
    row = _get_event(db, event_id)
    _refuse_secret_event(row, "saved to Inbox")
    preview = row.redacted_preview or ""
    if not preview.strip():
        raise ClipboardError("No safe redacted snippet is available to save.", 400)
    # Belt-and-braces re-scan before anything can reach Inbox/RAG.
    if scan_and_redact_secrets(preview)["has_secret"]:
        raise ClipboardError("Refusing to save content that still matches a secret pattern.", 400)

    if row.status == "saved_to_inbox" and row.capture_id:
        existing = db.get(CaptureItem, int(row.capture_id))
        if existing is not None:
            return {
                "event": event_view(row),
                "capture": capture_service.capture_view(existing),
                "indexed": bool(existing.knowledge_doc_id is not None and not existing.archived),
                "already_saved": True,
            }

    as_link = row.kind == "url" and preview.strip().lower().startswith(("http://", "https://"))
    title = _bounded_summary(f"Clipboard: {row.kind} - {row.summary or 'snippet'}", 190)
    try:
        capture = capture_service.create_capture(
            db,
            kind="link" if as_link else "snippet",
            title=title,
            content=preview,
            url=preview if as_link else None,
            tags=["clipboard", row.kind],
            source="desktop",
        )
    except capture_service.CaptureError as exc:
        raise ClipboardError(str(exc), exc.status_code) from None

    row.status = "saved_to_inbox"
    row.capture_id = int(capture["id"])
    db.commit()
    db.refresh(row)
    return {
        "event": event_view(row),
        "capture": capture,
        "indexed": bool(capture.get("indexed")),
        "already_saved": False,
    }


def _deterministic_diagnosis(row: ClipboardEvent, diagnostics: Dict[str, Any]) -> Tuple[str, List[str]]:
    kind = row.kind
    hints: List[str] = []
    parts: List[str] = []

    headline = str(diagnostics.get("headline") or row.summary or "").strip()
    if headline:
        parts.append(headline if headline.endswith(".") else headline + ".")
    if kind == "python_traceback":
        file_hint = diagnostics.get("file")
        line_hint = diagnostics.get("line")
        if file_hint or line_hint:
            where = f"{file_hint or 'unknown file'}:{line_hint if line_hint is not None else '?'}"
            hints.append(f"Likely failure location: {where}")
        parts.append("Inspect the last stack frame and raised exception.")
    elif kind == "js_error":
        file_hint = diagnostics.get("file")
        line_hint = diagnostics.get("line")
        if file_hint or line_hint:
            hints.append(
                f"Stack frame: {file_hint or 'unknown file'}:{line_hint if line_hint is not None else '?'}"
            )
        parts.append("Check the referenced value/import at the reported stack frame.")
    elif kind == "powershell_error":
        file_hint = diagnostics.get("file")
        line_hint = diagnostics.get("line")
        if file_hint or line_hint:
            hints.append(
                f"PowerShell location: {file_hint or 'interactive'}:{line_hint if line_hint is not None else '?'}"
            )
        parts.append("Verify the command name, path and permissions.")
    elif kind == "sql_error":
        if diagnostics.get("hint"):
            hints.append(str(diagnostics["hint"]))
        parts.append("Check the SQL statement, identifiers and constraints near the error.")
    elif kind == "json_invalid":
        line_no = diagnostics.get("line")
        column = diagnostics.get("column")
        if line_no is not None and column is not None:
            hints.append(f"JSON syntax error at line {line_no}, column {column}.")
            parts.append(f"Fix the syntax near line {line_no}, column {column}.")
        else:
            parts.append("Fix the JSON syntax before parsing or formatting.")
    elif kind == "json_valid":
        json_type = diagnostics.get("json_type") or "value"
        parts.append(f"Valid JSON {json_type}; safe to pretty-print.")
    elif kind == "shell_command":
        flags = diagnostics.get("risk_flags") or []
        if flags:
            hints.append("Risk flags: " + ", ".join(str(flag) for flag in flags))
            parts.append("Destructive or irreversible flags were detected; review before running.")
        else:
            parts.append("No known high-risk flags detected; review before running.")
    elif kind == "url":
        scheme = diagnostics.get("scheme") or "unknown"
        if diagnostics.get("url_safe"):
            parts.append(f"Safe http/https URL host: {diagnostics.get('hostname') or 'unknown'}.")
        else:
            hints.append(f"Unsafe URL scheme: {scheme}")
            parts.append("Do not open or execute this URL; only http/https links are allowed.")
    else:
        parts.append("No known error pattern was detected in this snippet.")

    risk_flags = diagnostics.get("risk_flags") or []
    if risk_flags and kind not in ("shell_command", "url"):
        hints.append("Risk flags: " + ", ".join(str(flag) for flag in risk_flags))

    text = " ".join(parts)
    if len(text) > 2000:
        text = text[:1997].rstrip() + "…"
    return text, hints


def diagnose_event(db: Session, event_id: int) -> Dict[str, Any]:
    """Explicit user-triggered offline diagnosis. Never reads the raw clipboard."""
    row = _get_event(db, event_id)
    _refuse_secret_event(row, "diagnosed")
    diagnostics = _json_dict(row.diagnostics_json)
    diagnosis, hints = _deterministic_diagnosis(row, diagnostics)
    suggested = diagnostics.get("suggested_actions")
    if not isinstance(suggested, list):
        suggested = []
    risk_flags = diagnostics.get("risk_flags")
    if not isinstance(risk_flags, list):
        risk_flags = []

    result: Dict[str, Any] = {
        "event_id": row.id,
        "kind": row.kind,
        "summary": row.summary or "",
        "diagnosis": diagnosis,
        "hints": hints,
        "suggested_actions": [str(item) for item in suggested],
        "risk_flags": [str(item) for item in risk_flags],
        "exception_type": diagnostics.get("exception_type"),
        "file": diagnostics.get("file"),
        "line": diagnostics.get("line"),
        "offline": True,
        "used_ai": False,
        "ai_explanation": None,
        "redacted": True,
    }

    preview = row.redacted_preview or ""
    if _is_ai_diagnose_enabled() and preview.strip():
        # Optional enrichment: ONLY the already-redacted preview leaves the app.
        # Locked behind NEXUS_CLIPBOARD_AI_DIAGNOSE=1 (default OFF) and any
        # missing config/network error cleanly falls back to offline diagnosis.
        try:
            from app.ai.openai_service import get_ai_service

            ai_text = get_ai_service().complete([
                {
                    "role": "system",
                    "content": (
                        "You are a concise debugging assistant. Explain the supplied "
                        "redacted diagnostic preview without suggesting destructive actions."
                    ),
                },
                {"role": "user", "content": preview},
            ])
            if isinstance(ai_text, str) and ai_text.strip():
                result["ai_explanation"] = ai_text.strip()[:1500]
                result["used_ai"] = True
                result["offline"] = False
        except Exception:
            log.info("Clipboard AI diagnosis unavailable; using offline diagnosis")
    return result


def dismiss_event(db: Session, event_id: int) -> Dict[str, Any]:
    row = _get_event(db, event_id)
    row.status = "dismissed"
    db.commit()
    db.refresh(row)
    return event_view(row)


def delete_event(db: Session, event_id: int) -> Dict[str, Any]:
    row = _get_event(db, event_id)
    db.delete(row)
    db.commit()
    return {"deleted": True, "id": int(event_id)}


def purge_events(db: Session) -> Dict[str, Any]:
    rows = list(db.scalars(select(ClipboardEvent)).all())
    count = len(rows)
    for row in rows:
        db.delete(row)
    if count:
        db.commit()
    return {"purged": count}


# ---------------------------------------------------------------------------
# Safe Win32 clipboard reader via ctypes (no PowerShell loops / no subprocess)
# ---------------------------------------------------------------------------
class _Win32ClipboardApi:
    """Thin ctypes wrapper using only user32/kernel32 clipboard APIs."""

    CF_UNICODETEXT = 13

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        self._user32.OpenClipboard.argtypes = [wintypes.HWND]
        self._user32.OpenClipboard.restype = wintypes.BOOL
        self._user32.CloseClipboard.argtypes = []
        self._user32.CloseClipboard.restype = wintypes.BOOL
        self._user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        self._user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
        self._user32.GetClipboardData.argtypes = [wintypes.UINT]
        self._user32.GetClipboardData.restype = wintypes.HANDLE
        self._kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        self._kernel32.GlobalLock.restype = wintypes.LPVOID
        self._kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        self._kernel32.GlobalUnlock.restype = wintypes.BOOL

    def open_clipboard(self) -> bool:
        return bool(self._user32.OpenClipboard(None))

    def close_clipboard(self) -> bool:
        return bool(self._user32.CloseClipboard())

    def is_text_available(self) -> bool:
        return bool(self._user32.IsClipboardFormatAvailable(self.CF_UNICODETEXT))

    def get_text_handle(self) -> Any:
        return self._user32.GetClipboardData(self.CF_UNICODETEXT)

    def global_lock(self, handle: Any) -> Any:
        return self._kernel32.GlobalLock(handle)

    def global_unlock(self, handle: Any) -> bool:
        return bool(self._kernel32.GlobalUnlock(handle))

    def wstring_at(self, ptr: Any) -> str:
        return self._ctypes.wstring_at(ptr)


def _load_win32_clipboard_api() -> Optional[_Win32ClipboardApi]:
    if sys.platform != "win32":
        return None
    try:
        return _Win32ClipboardApi()
    except Exception:
        return None


def read_windows_clipboard(api: Any = None) -> Optional[str]:
    """Read CF_UNICODETEXT with OpenClipboard/GetClipboardData in try/finally.

    Returns None cleanly on non-Windows, locked clipboard, non-text formats,
    global-lock failures or any API error. Never raises and never spawns a
    subprocess. An injectable `api` keeps unit tests fully offline.
    """
    clipboard_api = api if api is not None else _load_win32_clipboard_api()
    if clipboard_api is None:
        return None
    opened = False
    try:
        if not clipboard_api.open_clipboard():
            return None
        opened = True
        if not clipboard_api.is_text_available():
            return None
        handle = clipboard_api.get_text_handle()
        if not handle:
            return None
        ptr = clipboard_api.global_lock(handle)
        if not ptr:
            return None
        try:
            value = clipboard_api.wstring_at(ptr)
            return value if isinstance(value, str) else None
        finally:
            try:
                clipboard_api.global_unlock(handle)
            except Exception:
                pass
    except Exception:
        return None
    finally:
        if opened:
            try:
                clipboard_api.close_clipboard()
            except Exception:
                pass


def read_foreground_app_name() -> Optional[str]:
    """Best-effort current foreground process name for ignored-app matching."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return None

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid.value))
        if not handle:
            return None
        try:
            buffer = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            kernel32.QueryFullProcessImageNameW.argtypes = [
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.LPWSTR,
                ctypes.POINTER(wintypes.DWORD),
            ]
            kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
            if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                raw = str(buffer.value or "")
                name = raw.replace("\\", "/").split("/")[-1]
                return name or None
        finally:
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass
    except Exception:
        return None
    return None


# ---------------------------------------------------------------------------
# Double-gated watcher tick & asyncio loop
# ---------------------------------------------------------------------------
async def clipboard_tick(
    session_factory: Callable[[], Session],
    *,
    reader: Optional[ClipboardReader] = None,
    notifier: Optional[NotifierFunc] = None,
    app_name_provider: Optional[AppNameProvider] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """One gated watcher tick. Performs ZERO clipboard reads unless both gates pass."""
    if not is_clipboard_watch_enabled():
        result = _skipped_result("env_disabled")
        result["reads"] = 0
        result["poll_interval_seconds"] = None
        return result

    effective_notifier = notifier if notifier is not None else _default_clipboard_notify

    def _run() -> Dict[str, Any]:
        with session_factory() as db:
            row = db.get(ClipboardSetting, 1)
            if row is None or not bool(row.enabled):
                result = _skipped_result("db_disabled")
                result["reads"] = 0
                result["poll_interval_seconds"] = None
                return result

            poll_seconds = max(
                MIN_POLL_INTERVAL_SECONDS,
                min(MAX_POLL_INTERVAL_SECONDS, int(row.poll_interval_seconds or DEFAULT_POLL_INTERVAL_SECONDS)),
            )
            ignored_apps = _json_list(row.ignored_apps_json)
            source_app: Optional[str] = None
            if app_name_provider is not None:
                try:
                    source_app = app_name_provider()
                except Exception:
                    source_app = None
            if source_app and is_app_ignored(source_app, ignored_apps):
                result = _skipped_result("ignored_app")
                result["reads"] = 0
                result["poll_interval_seconds"] = poll_seconds
                return result

            read_fn = reader if reader is not None else read_windows_clipboard
            try:
                raw_text = read_fn()
            except Exception:
                result = _skipped_result("reader_error")
                result["reads"] = 1
                result["poll_interval_seconds"] = poll_seconds
                return result
            if raw_text is None:
                result = _skipped_result("no_text")
                result["reads"] = 1
                result["poll_interval_seconds"] = poll_seconds
                return result

            processed = process_clipboard_snapshot(
                db,
                raw_text,
                source_app=source_app,
                now=now,
                notifier=effective_notifier,
            )
            processed = dict(processed)
            processed["reads"] = 1
            processed["poll_interval_seconds"] = poll_seconds
            return processed

    return await asyncio.to_thread(_run)


async def clipboard_loop(
    session_factory: Callable[[], Session],
    stop_event: asyncio.Event,
    *,
    reader: Optional[ClipboardReader] = None,
    notifier: Optional[NotifierFunc] = None,
    app_name_provider: Optional[AppNameProvider] = None,
    idle_sleep_seconds: float = 2.0,
) -> None:
    """Poll clipboard ONLY when both env + DB gates are ON; safe idle otherwise."""
    log.info("NEXUS clipboard watch loop started")
    idle_wait = max(0.01, float(idle_sleep_seconds))
    while not stop_event.is_set():
        wait_seconds = idle_wait
        try:
            result = await clipboard_tick(
                session_factory,
                reader=reader,
                notifier=notifier,
                app_name_provider=app_name_provider,
            )
            reason = result.get("skipped_reason")
            if reason in ("env_disabled", "db_disabled"):
                wait_seconds = idle_wait
            else:
                interval = result.get("poll_interval_seconds") or DEFAULT_POLL_INTERVAL_SECONDS
                wait_seconds = max(
                    float(MIN_POLL_INTERVAL_SECONDS),
                    min(float(MAX_POLL_INTERVAL_SECONDS), float(interval)),
                )
                if result.get("stored") and result.get("event"):
                    event = result["event"]
                    log.info(
                        "Clipboard event stored kind=%s status=%s",
                        event.get("kind"),
                        event.get("status"),
                    )
                elif result.get("duplicate"):
                    log.info("Clipboard snapshot deduplicated")
                elif reason == "too_large":
                    log.info("Clipboard snapshot skipped: exceeds max_chars")
        except asyncio.CancelledError:
            raise
        except Exception:
            # Never log payload details; just note that a tick failed safely.
            log.warning("Clipboard watch tick failed safely")
            wait_seconds = idle_wait

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=wait_seconds)
        except asyncio.TimeoutError:
            continue
    log.info("NEXUS clipboard watch loop stopped")
