"""Offline test for Phase 8 Step 2: Temporal Personal Memory Graph.

Zero extra dependencies, zero LLM/Groq/network calls, zero popups, zero writes
to the real `database/nexus.db`. Every engine/API test uses in-memory SQLite
(StaticPool). Dummy credentials are assembled via string concatenation so no
unbroken raw secret literal exists in this file.

Scenarios:
    A  additive schema, column contract, existing-row preservation, zero seeding
    B  secret blocking across service/validation + normalization + duplicates
    C  conflicts, atomic v1 -> v2 -> v3 supersede chains, edges, as-of boundaries,
       timeline, soft retraction, graph overview
    D  deterministic extractor rules + capture dry-run preview vs applied ingest
    E  /api/memory/* endpoints: 201/400/404/409 validation and conflict payloads
    F  MCP tools (flag-gated catalog/server), secret guard, conflict-safe write,
       Observability source='mcp' traces
    G  frontend/main/server static wiring, protected files, real DB untouched

Run from the backend folder:  python tests/check_ai_step20.py
"""
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Force every background loop / toast / cloud enrichment / MCP HTTP OFF.
for _flag in (
    "NEXUS_REMINDERS_ENABLED",
    "NEXUS_REMINDERS_TOAST",
    "NEXUS_WATCHDOG_ENABLED",
    "NEXUS_WATCHDOG_TOAST",
    "NEXUS_SCHEDULER_ENABLED",
    "NEXUS_TRIGGERS_ENABLED",
    "NEXUS_TRIGGERS_TOAST",
    "NEXUS_MCP_HTTP_ENABLED",
    "NEXUS_CLIPBOARD_WATCH_ENABLED",
    "NEXUS_CLIPBOARD_TOAST",
    "NEXUS_CLIPBOARD_AI_DIAGNOSE",
    "NEXUS_MEMORY_MCP_ENABLED",
):
    os.environ[_flag] = "0"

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
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401
from app.database import Base, get_db
from app.mcp import client_configs, server as mcp_server
from app.mcp import tools_adapter as adapter
from app.models.agent_workflow import AgentWorkflow, AgentWorkflowStep
from app.models.capture import CaptureItem
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.models.memory_graph import MemoryEdge, MemoryFact
from app.models.task import Task
from app.routes import memory as memory_routes
from app.services import capture_service as cs
from app.services import clipboard_service
from app.services import memory_graph_service as mg

# ---------- isolated in-memory DB ----------
engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
Base.metadata.create_all(engine)
mg.ensure_memory_graph_schema(engine)
cs.ensure_capture_schema(engine)
Session = sessionmaker(bind=engine, expire_on_commit=False)
mcp_server.set_session_factory(Session)

passed = 0
failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
    print(
        f"{'PASS' if cond else 'FAIL'}  {name}"
        + (f"   [{extra}]" if (extra and not cond) else "")
    )


def reset_memory():
    with Session() as db:
        db.query(MemoryEdge).delete()
        db.query(MemoryFact).delete()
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


def fact_count():
    with Session() as db:
        return db.query(MemoryFact).count()


def edge_count():
    with Session() as db:
        return db.query(MemoryEdge).count()


# Dummy credentials assembled by concatenation (never stored unbroken in source).
SECRET_GH = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
SECRET_GROQ = "gs" + "k_" + "aBcDeFgHiJkLmNoPqRsTuVwXyZ0123456789abc"
SECRET_OPENAI = "s" + "k-" + "proj-" + "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
SECRET_JWT = "ey" + "J" + "hbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiIxIn0" + "." + "sig" + "Nature1234567890"

# ==================== Scenario A: Schema / migration ====================
print("\n--- Scenario A: Additive Schema & Migration ---")
migration_engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
Task.__table__.create(bind=migration_engine)
MigrationSession = sessionmaker(bind=migration_engine)
with MigrationSession() as db:
    db.add(Task(title="Existing row before memory schema", completed=False))
    db.commit()

before_tables = set(inspect(migration_engine).get_table_names())
mg.ensure_memory_graph_schema(migration_engine)
mg.ensure_memory_graph_schema(migration_engine)
insp = inspect(migration_engine)
after_tables = set(insp.get_table_names())
fact_columns = {col["name"] for col in insp.get_columns("memory_facts")}
edge_columns = {col["name"] for col in insp.get_columns("memory_edges")}
expected_fact_cols = {
    "id", "subject", "subject_key", "predicate", "predicate_key", "object_value",
    "entity_type", "cardinality", "status", "valid_from", "valid_to",
    "superseded_by_id", "source_type", "source_id", "source_excerpt",
    "confidence", "tags_json", "created_at", "updated_at",
}
expected_edge_cols = {"id", "from_fact_id", "to_fact_id", "relation", "note", "created_at"}
with MigrationSession() as db:
    kept = db.scalars(select(Task)).first()
    migration_facts = db.query(MemoryFact).count()
    migration_edges = db.query(MemoryEdge).count()

fact_fks = insp.get_foreign_keys("memory_facts")
edge_fks = insp.get_foreign_keys("memory_edges")

check(
    "A1 ensure_memory_graph_schema additively creates memory_facts + memory_edges",
    "memory_facts" not in before_tables
    and "memory_edges" not in before_tables
    and {"memory_facts", "memory_edges"} <= after_tables
    and "tasks" in after_tables,
    str(sorted(after_tables)),
)
check(
    "A2 memory_facts/memory_edges column contracts match the specification",
    fact_columns == expected_fact_cols and edge_columns == expected_edge_cols,
    f"facts_diff={fact_columns ^ expected_fact_cols} edges_diff={edge_columns ^ expected_edge_cols}",
)
check(
    "A3 self-FK superseded_by_id + memory_edges FKs to memory_facts exist",
    any(
        fk["constrained_columns"] == ["superseded_by_id"]
        and fk["referred_table"] == "memory_facts"
        for fk in fact_fks
    )
    and any(
        fk["constrained_columns"] == ["from_fact_id"]
        and fk["referred_table"] == "memory_facts"
        for fk in edge_fks
    )
    and any(
        fk["constrained_columns"] == ["to_fact_id"]
        and fk["referred_table"] == "memory_facts"
        for fk in edge_fks
    ),
    f"fact_fks={fact_fks} edge_fks={edge_fks}",
)
check(
    "A4 migration preserves existing rows and seeds zero memory facts/edges",
    kept is not None
    and kept.title == "Existing row before memory schema"
    and migration_facts == 0
    and migration_edges == 0,
    f"facts={migration_facts} edges={migration_edges}",
)

# ==================== Scenario B: Secrets, normalization, duplicates ====================
print("\n--- Scenario B: Secret Guard, Normalization & Duplicates ---")
reset_memory()
scanner_ok = all(
    clipboard_service.scan_and_redact_secrets(token)["has_secret"]
    for token in (SECRET_GH, SECRET_GROQ, SECRET_OPENAI, SECRET_JWT)
)
check("B1 dummy credentials are detected by the reused clipboard scanner", scanner_ok)

with Session() as db:
    secret_errors = []
    for field_name, kwargs in (
        ("subject", {"subject": f"api {SECRET_GH}", "predicate": "uses", "object_value": "x"}),
        ("predicate", {"subject": "api", "predicate": f"key {SECRET_GROQ}", "object_value": "x"}),
        ("object_value", {"subject": "api", "predicate": "key", "object_value": SECRET_OPENAI}),
        ("source_excerpt", {"subject": "api", "predicate": "note", "object_value": "safe", "source_excerpt": SECRET_JWT}),
        ("tags", {"subject": "api", "predicate": "tagged", "object_value": "safe", "tags": [SECRET_GH]}),
    ):
        try:
            mg.add_memory_fact(db, **kwargs)
            secret_errors.append((field_name, "no-exception", ""))
        except mg.MemorySecretError as exc:
            message = str(exc)
            leaked = any(tok in message for tok in (SECRET_GH, SECRET_GROQ, SECRET_OPENAI, SECRET_JWT))
            secret_errors.append((field_name, "blocked", leaked, "Blocked" in message))
        except Exception as exc:  # pragma: no cover - debug helper
            secret_errors.append((field_name, f"wrong-exc:{type(exc).__name__}", ""))
fields_blocked = all(
    len(item) == 4 and item[1] == "blocked" and item[2] is False and item[3] is True
    for item in secret_errors
)
check(
    "B2 secrets in subject/predicate/object/source_excerpt/tags raise MemorySecretError with labels only",
    fields_blocked and fact_count() == 0,
    str(secret_errors),
)

with Session() as db:
    base = mg.add_memory_fact(
        db,
        "  My   Database  ",
        "  Uses ",
        "PostgreSQL",
        entity_type="tool",
        tags=[" Backend ", "#stack"],
        valid_from="2026-01-10T12:00:00Z",
    )
    base_fact = base["fact"]
    dup = mg.add_memory_fact(db, "my database", "USES", "PostgreSQL")
    retract_secret_blocked = False
    try:
        mg.retract_memory_fact(db, base_fact["id"], reason=f"token {SECRET_GH}")
    except mg.MemorySecretError as exc:
        retract_secret_blocked = SECRET_GH not in str(exc) and "Blocked" in str(exc)
    still_active = db.get(MemoryFact, base_fact["id"]).status == "active"

check(
    "B3 subject_key/predicate_key are lowercase/trimmed/collapsed; tags normalized; status active",
    base["status"] == "created"
    and base_fact["subject_key"] == "my database"
    and base_fact["predicate_key"] == "uses"
    and base_fact["entity_type"] == "tool"
    and base_fact["tags"] == ["backend", "stack"]
    and base_fact["cardinality"] == "single"
    and base_fact["status"] == "active",
    str(base_fact),
)
check(
    "B4 active exact duplicate returns existing cleanly without writing",
    dup["status"] == "duplicate"
    and dup["created"] is False
    and dup["duplicate"] is True
    and dup["fact"]["id"] == base_fact["id"]
    and fact_count() == 1,
    str(dup),
)
check("B5 secret in retraction reason is blocked and fact stays active", retract_secret_blocked and still_active)

with Session() as db:
    multi_a = mg.add_memory_fact(db, "Skills", "includes", "Python", cardinality="multi")
    multi_b = mg.add_memory_fact(db, "Skills", "includes", "SQL", cardinality="multi")
    multi_current = mg.query_current_facts(db, subject="skills")
    validation_results = []
    for kwargs in (
        {"subject": "", "predicate": "p", "object_value": "o"},
        {"subject": "s", "predicate": " ", "object_value": "o"},
        {"subject": "s", "predicate": "p", "object_value": ""},
        {"subject": "s", "predicate": "p", "object_value": "o", "entity_type": "bogus"},
        {"subject": "s", "predicate": "p", "object_value": "o", "cardinality": "many"},
        {"subject": "s", "predicate": "p", "object_value": "o", "source_type": "other"},
        {"subject": "s", "predicate": "p", "object_value": "o", "confidence": 1.5},
        {"subject": "s", "predicate": "p", "object_value": "o", "confidence": -0.1},
        {"subject": "s", "predicate": "p", "object_value": "o", "valid_from": "not-a-date"},
    ):
        validation_results.append(expect_raises(lambda kw=kwargs: mg.add_memory_fact(db, **kw), mg.MemoryValidationError))

check(
    "B6 multi-cardinality facts coexist without superseding",
    multi_a["status"] == "created"
    and multi_b["status"] == "created"
    and multi_b["superseded_count"] == 0
    and multi_current["count"] == 2,
    str(multi_current),
)
check(
    "B7 invalid fields/timestamps raise MemoryValidationError (mapped to HTTP 400)",
    all(validation_results),
    str(validation_results),
)

# ==================== Scenario C: Temporal chains, as-of, retraction, graph ====================
print("\n--- Scenario C: Supersede Chains, As-Of Boundaries, Timeline & Graph ---")
reset_memory()
V1 = "2026-01-01T00:00:00Z"
V2 = "2026-03-01T00:00:00Z"
V3 = "2026-06-01T00:00:00Z"

with Session() as db:
    v1 = mg.add_memory_fact(
        db, "Editor", "uses", "SQLite", entity_type="tool", tags=["stack"], valid_from=V1
    )
    v1_id = v1["fact"]["id"]
    v1_row_initial = db.get(MemoryFact, v1_id)

    conflict = mg.add_memory_fact(
        db, "Editor", "uses", "PostgreSQL", entity_type="tool", tags=["stack"], valid_from=V2
    )
    after_conflict_count = db.query(MemoryFact).count()
    after_conflict_edges = db.query(MemoryEdge).count()
    v1_still_active = db.get(MemoryFact, v1_id).status == "active"

    v2 = mg.add_memory_fact(
        db,
        "Editor",
        "uses",
        "PostgreSQL",
        entity_type="tool",
        tags=["stack"],
        valid_from=V2,
        supersede_existing=True,
    )
    v2_id = v2["fact"]["id"]
    db.expire_all()
    v1_row = db.get(MemoryFact, v1_id)

    v3 = mg.add_memory_fact(
        db,
        "Editor",
        "uses",
        "MySQL",
        entity_type="tool",
        tags=["stack"],
        valid_from=V3,
        supersede_existing=True,
    )
    v3_id = v3["fact"]["id"]
    db.expire_all()
    v1_after_v3 = db.get(MemoryFact, v1_id)
    v2_after_v3 = db.get(MemoryFact, v2_id)
    v3_row = db.get(MemoryFact, v3_id)

    current = mg.query_current_facts(db, subject="editor")
    timeline = mg.get_fact_timeline(db, subject="Editor", predicate="uses")
    timeline_by_fact = mg.get_fact_timeline(db, fact_id=v1_id)
    timeline_missing = expect_raises(
        lambda: mg.get_fact_timeline(db, fact_id=999999), mg.MemoryNotFound
    )

    def _vals(at):
        return [f["object_value"] for f in mg.query_facts_as_of(db, at, subject="editor")["facts"]]

    as_of_checks = {
        "before_v1": _vals("2025-12-31T23:59:59Z"),
        "exact_v1": _vals(V1),
        "during_v1": _vals("2026-02-01T00:00:00Z"),
        "exact_v2": _vals(V2),
        "during_v2": _vals("2026-04-15T12:00:00Z"),
        "exact_v3": _vals(V3),
        "after_v3": _vals("2026-12-31T00:00:00Z"),
        "naive_utc": _vals("2026-03-01T00:00:00"),
        "offset_utc": _vals("2026-03-01T02:00:00+02:00"),
        "offset_previous": _vals("2026-02-28T23:00:00+02:00"),
    }
    bad_as_of = expect_raises(lambda: mg.query_facts_as_of(db, "bad-date"), mg.MemoryValidationError)
    filtered_as_of = mg.query_facts_as_of(db, "2026-04-15T00:00:00Z", q="postgres", subject="editor")
    mg_edges = list(db.scalars(select(MemoryEdge).order_by(MemoryEdge.id.asc())).all())
    graph_all = mg.get_graph_overview(db)
    graph_editor = mg.get_graph_overview(db, subject="editor")

    # Soft retraction on a separate fact, preserving history.
    tmp = mg.add_memory_fact(
        db, "Temporary", "status", "Draft", entity_type="project", valid_from="2020-01-01T00:00:00Z"
    )
    tmp_id = tmp["fact"]["id"]
    retracted = mg.retract_memory_fact(db, tmp_id, reason="No longer true")
    tmp_row = db.get(MemoryFact, tmp_id)
    retract_again = mg.retract_memory_fact(db, tmp_id)
    retract_missing = expect_raises(
        lambda: mg.retract_memory_fact(db, 999999), mg.MemoryNotFound
    )
    tmp_current = mg.query_current_facts(db, subject="temporary")
    tmp_asof_old = mg.query_facts_as_of(db, "2020-06-01T00:00:00Z", subject="temporary")
    tmp_asof_future = mg.query_facts_as_of(
        db, datetime.now(timezone.utc) + timedelta(days=1), subject="temporary"
    )
    tmp_timeline = mg.get_fact_timeline(db, subject="Temporary")
    graph_final = mg.get_graph_overview(db)

check(
    "C1 conflict without supersede writes nothing and returns conflicting_facts",
    conflict["status"] == "conflict"
    and conflict["created"] is False
    and conflict["fact"] is None
    and [f["id"] for f in conflict["conflicting_facts"]] == [v1_id]
    and after_conflict_count == 1
    and after_conflict_edges == 0
    and v1_still_active,
    str(conflict),
)
check(
    "C2 supersede v1->v2 marks old superseded with valid_to and superseded_by_id",
    v2["status"] == "superseded"
    and v2["created"] is True
    and v2["superseded_count"] == 1
    and v1_row.status == "superseded"
    and v1_row.superseded_by_id == v2_id
    and mg._iso(v1_row.valid_to) == v2["fact"]["valid_from"]
    and v2["fact"]["status"] == "active"
    and v2["fact"]["valid_to"] is None,
    f"v2={v2} v1={mg.fact_view(v1_row)}",
)
check(
    "C3 v2->v3 completes ordered v1 -> v2 -> v3 chain (superseded_by + valid_to)",
    v3["status"] == "superseded"
    and v3["superseded_count"] == 1
    and v1_after_v3.superseded_by_id == v2_id
    and v2_after_v3.status == "superseded"
    and v2_after_v3.superseded_by_id == v3_id
    and mg._iso(v2_after_v3.valid_to) == v3["fact"]["valid_from"]
    and v3_row.status == "active"
    and v3_row.valid_to is None,
        f"v2={mg.fact_view(v2_after_v3)} v3={mg.fact_view(v3_row)}",
)
check(
    "C4 supersedes edges are stored from new fact -> old fact",
    len(mg_edges) == 2
    and {(e.from_fact_id, e.to_fact_id, e.relation) for e in mg_edges}
    == {(v3_id, v2_id, "supersedes"), (v2_id, v1_id, "supersedes")},
    str([mg._edge_view(e) for e in mg_edges]),
)
check(
    "C5 query_current_facts returns active facts only",
    current["count"] == 1
    and current["facts"][0]["object_value"] == "MySQL"
    and current["facts"][0]["status"] == "active",
    str(current),
)
check(
    "C6 timeline returns v1/v2/v3 with changed_from/changed_to and source metadata",
    timeline["count"] == 3
    and [c["version"] for c in timeline["chain"]] == ["v1", "v2", "v3"]
    and [c["status"] for c in timeline["chain"]] == ["superseded", "superseded", "active"]
    and [c["object_value"] for c in timeline["chain"]] == ["SQLite", "PostgreSQL", "MySQL"]
    and [c["changed_from"] for c in timeline["chain"]] == [None, "SQLite", "PostgreSQL"]
    and [c["changed_to"] for c in timeline["chain"]] == ["SQLite", "PostgreSQL", "MySQL"]
    and [c["is_current"] for c in timeline["chain"]] == [False, False, True]
    and all(c["source_type"] == "manual" for c in timeline["chain"])
    and timeline_by_fact["count"] == 3
    and timeline_by_fact["fact_id"] == v1_id
    and timeline_missing,
    str(timeline)[:500],
)
check(
    "C7 as-of boundaries are exact: valid_from <= t < valid_to with naive/offset UTC handling",
    as_of_checks["before_v1"] == []
    and as_of_checks["exact_v1"] == ["SQLite"]
    and as_of_checks["during_v1"] == ["SQLite"]
    and as_of_checks["exact_v2"] == ["PostgreSQL"]
    and as_of_checks["during_v2"] == ["PostgreSQL"]
    and as_of_checks["exact_v3"] == ["MySQL"]
    and as_of_checks["after_v3"] == ["MySQL"]
    and as_of_checks["naive_utc"] == ["PostgreSQL"]
    and as_of_checks["offset_utc"] == ["PostgreSQL"]
    and as_of_checks["offset_previous"] == ["SQLite"]
    and bad_as_of
    and [f["object_value"] for f in filtered_as_of["facts"]] == ["PostgreSQL"],
    str(as_of_checks),
)
check(
    "C8 soft retraction preserves row/history, sets valid_to and keeps as-of history",
    retracted["status"] == "retracted"
    and retracted["changed"] is True
    and tmp_row is not None
    and tmp_row.status == "retracted"
    and tmp_row.valid_to is not None
    and retract_again["changed"] is False
    and retract_missing
    and tmp_current["count"] == 0
    and [f["object_value"] for f in tmp_asof_old["facts"]] == ["Draft"]
    and tmp_asof_future["count"] == 0
    and tmp_timeline["chain"][0]["status"] == "retracted"
    and tmp_timeline["chain"][0]["changed_to"] == "Draft",
    f"retracted={retracted} asof_old={tmp_asof_old}",
)
check(
    "C9 graph overview reports nodes/edges and active/superseded/retracted/links counts",
    graph_editor["counts"]["active"] == 1
    and graph_editor["counts"]["superseded"] == 2
    and graph_editor["counts"]["links"] == 2
    and graph_editor["counts"]["edges"] == 2
    and len(graph_editor["nodes"]) == 3
    and len(graph_editor["edges"]) == 2
    and graph_final["counts"]["total"] == 4
    and graph_final["counts"]["active"] == 1
    and graph_final["counts"]["superseded"] == 2
    and graph_final["counts"]["retracted"] == 1
    and graph_final["counts"]["links"] == 2
    and "conflicts" in graph_all["counts"],
    f"editor={graph_editor['counts']} final={graph_final['counts']}",
)

# ==================== Scenario D: Extractor & Capture Ingest ====================
print("\n--- Scenario D: Deterministic Extractor & Capture Preview/Apply ---")
reset_memory()
EXT_TEXT = (
    "I switched the database from SQLite to Postgres. "
    "Prefer dark mode over light mode for theme. "
    "Use uv for Python. "
    "Decided to use React for frontend. "
    "The API is now deployed. "
    "The API deadline is Friday."
)
candidates = mg.extract_candidate_facts(EXT_TEXT)
by_rule = {c["matched_rule"]: c for c in candidates}
extract_secret_blocked = False
try:
    mg.extract_candidate_facts(f"Remember this API key {SECRET_OPENAI}")
except mg.MemorySecretError as exc:
    extract_secret_blocked = SECRET_OPENAI not in str(exc) and "Blocked" in str(exc)

check(
    "D1 extractor matches all six deterministic rule families",
    {"switched_from_to", "prefer_over_for", "use_for", "decided_to_for", "is_now", "deadline_is"}
    <= set(by_rule.keys())
    and by_rule["switched_from_to"]["subject"] == "database"
    and by_rule["switched_from_to"]["object_value"] == "Postgres"
    and by_rule["switched_from_to"]["previous_value"] == "SQLite"
    and by_rule["switched_from_to"]["entity_type"] == "tool"
    and by_rule["prefer_over_for"]["subject"] == "theme"
    and by_rule["prefer_over_for"]["object_value"] == "dark mode"
    and by_rule["prefer_over_for"]["previous_value"] == "light mode"
    and by_rule["prefer_over_for"]["entity_type"] == "preference"
    and by_rule["use_for"]["subject"] == "Python"
    and by_rule["use_for"]["object_value"] == "uv"
    and by_rule["decided_to_for"]["subject"] == "frontend"
    and by_rule["decided_to_for"]["entity_type"] == "decision"
    and by_rule["is_now"]["subject"] == "API"
    and by_rule["is_now"]["object_value"] == "deployed"
    and by_rule["deadline_is"]["subject"] == "API"
    and by_rule["deadline_is"]["object_value"] == "Friday"
    and by_rule["deadline_is"]["entity_type"] == "schedule",
    str(candidates),
)
check(
    "D2 candidates are bounded/clean and extractor rejects secret-bearing text",
    mg.extract_candidate_facts("") == []
    and all(
        c["source_excerpt"] and len(c["source_excerpt"]) <= 240
        and 0.0 <= float(c["confidence"]) <= 1.0
        and c["cardinality"] == "single"
        for c in candidates
    )
    and extract_secret_blocked,
    str(candidates)[:400],
)

with Session() as db:
    cap1 = cs.create_capture(
        db,
        content="I switched the database from SQLite to Postgres. The API deadline is Friday.",
        source="desktop",
    )
    cap1_id = cap1["id"]
    facts_before_preview = db.query(MemoryFact).count()
    preview1 = mg.extract_from_capture(db, cap1_id, apply=False)
    facts_after_preview = db.query(MemoryFact).count()

    applied1 = mg.extract_from_capture(db, cap1_id, apply=True, supersede_existing=False)
    cap_facts1 = (
        db.query(MemoryFact)
        .filter(MemoryFact.source_type == "capture")
        .filter(MemoryFact.source_id == cap1_id)
        .all()
    )
    cap_facts1_ok = len(cap_facts1) > 0 and all(
        f.source_type == "capture"
        and f.source_id == cap1_id
        and f.source_excerpt
        and 0 < len(f.source_excerpt) <= 240
        for f in cap_facts1
    )
    facts_after_apply = db.query(MemoryFact).count()

    cap2 = cs.create_capture(db, content="The API is now deployed.", source="desktop")
    applied2 = mg.extract_from_capture(db, cap2["id"], apply=True)
    cap3 = cs.create_capture(db, content="The API is now staged.", source="desktop")
    preview3 = mg.extract_from_capture(db, cap3["id"], apply=False)
    applied3_no_supersede = mg.extract_from_capture(
        db, cap3["id"], apply=True, supersede_existing=False
    )
    active_after_conflict = mg.query_current_facts(db, subject="API")
    api_deployed = (
        db.query(MemoryFact)
        .filter(MemoryFact.subject_key == "api")
        .filter(MemoryFact.predicate_key == "status")
        .filter(MemoryFact.object_value == "deployed")
        .one()
    )
    applied3_supersede = mg.extract_from_capture(
        db, cap3["id"], apply=True, supersede_existing=True
    )
    db.expire_all()
    api_deployed_after = db.get(MemoryFact, api_deployed.id)
    api_staged = (
        db.query(MemoryFact)
        .filter(MemoryFact.subject_key == "api")
        .filter(MemoryFact.predicate_key == "status")
        .filter(MemoryFact.object_value == "staged")
        .filter(MemoryFact.status == "active")
        .one()
    )
    current_status_values = [
        f["object_value"]
        for f in mg.query_current_facts(db, subject="API")["facts"]
        if f["predicate"] == "status"
    ]

    missing_capture = expect_raises(
        lambda: mg.extract_from_capture(db, 999999), mg.MemoryNotFound
    )
    secret_capture = CaptureItem(
        kind="note", title="Secret capture", content=f"API key {SECRET_GROQ}", source="desktop"
    )
    db.add(secret_capture)
    db.commit()
    facts_before_secret_capture = db.query(MemoryFact).count()
    secret_capture_blocked = False
    try:
        mg.extract_from_capture(db, secret_capture.id, apply=True)
    except mg.MemorySecretError as exc:
        secret_capture_blocked = SECRET_GROQ not in str(exc) and "Blocked" in str(exc)
    facts_after_secret_capture = db.query(MemoryFact).count()

check(
    "D3 capture extract defaults to read-only preview (no facts written)",
    preview1["applied"] is False
    and preview1["capture_id"] == cap1_id
    and preview1["count"] >= 2
    and preview1["results"] == []
    and facts_before_preview == facts_after_preview,
    str(preview1)[:400],
)
check(
    "D4 applying capture creates facts with source_type='capture' + source_id",
    applied1["applied"] is True
    and applied1["counts"]["created"] >= 2
    and len(cap_facts1) == applied1["counts"]["created"]
    and facts_after_apply > facts_before_preview
    and cap_facts1_ok,
    str(applied1)[:400],
)
check(
    "D5 capture apply never silently overwrites; supersede_existing=True does",
    preview3["applied"] is False
    and any(c["object_value"] == "staged" for c in preview3["candidates"])
    and applied3_no_supersede["counts"]["conflict"] >= 1
    and any(r["result"]["status"] == "conflict" for r in applied3_no_supersede["results"])
    and [f["object_value"] for f in active_after_conflict["facts"] if f["predicate"] == "status"] == ["deployed"]
    and applied3_supersede["counts"]["superseded"] >= 1
    and api_deployed_after.status == "superseded"
    and api_deployed_after.superseded_by_id == api_staged.id
    and mg._iso(api_deployed_after.valid_to) == mg._iso(api_staged.valid_from)
    and current_status_values == ["staged"],
    f"no_sup={applied3_no_supersede['counts']} sup={applied3_supersede['counts']} active={current_status_values}",
)
check(
    "D6 missing capture raises 404 domain error; secret capture is blocked with no writes",
    missing_capture
    and secret_capture_blocked
    and facts_before_secret_capture == facts_after_secret_capture,
)

# ==================== Scenario E: /api/memory/* endpoints ====================
print("\n--- Scenario E: /api/memory/* API Validation & Flow ---")
reset_memory()
api_app = FastAPI()
api_app.include_router(memory_routes.router)
api_app.dependency_overrides[get_db] = db_dep
client = TestClient(api_app)
api_paths = set(api_app.openapi()["paths"].keys())

r_create = client.post(
    "/api/memory/facts",
    json={
        "subject": "  UI  Stack ",
        "predicate": "Uses",
        "object_value": "React",
        "entity_type": "tool",
        "tags": ["frontend", "web"],
        "valid_from": "2026-01-01T00:00:00Z",
    },
)
create_body = r_create.json() if r_create.status_code == 201 else {}
created_id = (create_body.get("fact") or {}).get("id")
r_dup = client.post(
    "/api/memory/facts",
    json={"subject": "ui stack", "predicate": "uses", "object_value": "React"},
)
dup_body = r_dup.json()
r_conflict = client.post(
    "/api/memory/facts",
    json={
        "subject": "UI Stack",
        "predicate": "uses",
        "object_value": "Vue",
        "entity_type": "tool",
        "tags": ["frontend"],
        "valid_from": "2026-02-01T00:00:00Z",
    },
)
conflict_body = r_conflict.json()
count_after_conflict = fact_count()
r_supersede = client.post(
    "/api/memory/facts",
    json={
        "subject": "UI Stack",
        "predicate": "uses",
        "object_value": "Vue",
        "entity_type": "tool",
        "tags": ["frontend"],
        "valid_from": "2026-02-01T00:00:00Z",
        "supersede_existing": True,
    },
)
supersede_body = r_supersede.json()
new_id = (supersede_body.get("fact") or {}).get("id")

r_secret = client.post(
    "/api/memory/facts",
    json={"subject": "Leak", "predicate": "token", "object_value": SECRET_GH},
)
count_after_secret = fact_count()
invalid_statuses = {}
for label, payload in (
    ("bad_entity", {"subject": "X", "predicate": "p", "object_value": "o", "entity_type": "bogus"}),
    ("blank_subject", {"subject": " ", "predicate": "p", "object_value": "o"}),
    ("bad_confidence", {"subject": "X", "predicate": "p", "object_value": "o", "confidence": 2.0}),
    ("bad_valid_from", {"subject": "X", "predicate": "p", "object_value": "o", "valid_from": "nope"}),
    ("bad_cardinality", {"subject": "X", "predicate": "p", "object_value": "o", "cardinality": "many"}),
):
    invalid_statuses[label] = client.post("/api/memory/facts", json=payload).status_code

g_active = client.get("/api/memory/facts")
g_superseded = client.get("/api/memory/facts?status=superseded")
g_all = client.get("/api/memory/facts?status=all")
g_subject = client.get("/api/memory/facts?subject=UI%20Stack")
g_entity = client.get("/api/memory/facts?entity_type=tool")
g_tag = client.get("/api/memory/facts?tag=frontend")
g_q = client.get("/api/memory/facts?q=vue")
g_limit = client.get("/api/memory/facts?status=all&limit=1")
g_bad_status = client.get("/api/memory/facts?status=bogus")

asof_old = client.get("/api/memory/as-of", params={"at": "2026-01-15T00:00:00Z"})
asof_new = client.get("/api/memory/as-of", params={"at": "2026-02-15T00:00:00Z"})
asof_bad = client.get("/api/memory/as-of", params={"at": "not-a-timestamp"})
asof_filtered = client.get(
    "/api/memory/as-of",
    params={"at": "2026-02-15T00:00:00Z", "q": "vue", "subject": "ui stack"},
)

tl_subject = client.get("/api/memory/timeline", params={"subject": "UI Stack"})
tl_fact = client.get("/api/memory/timeline", params={"fact_id": created_id})
tl_missing = client.get("/api/memory/timeline", params={"fact_id": 999999})
graph_resp = client.get("/api/memory/graph")
graph_subject = client.get("/api/memory/graph", params={"subject": "UI Stack"})

extract_resp = client.post("/api/memory/extract", json={"text": "The API deadline is Friday."})
extract_secret = client.post(
    "/api/memory/extract", json={"text": f"Use this key {SECRET_GROQ}"}
)
extract_empty = client.post("/api/memory/extract", json={"text": ""})

with Session() as db:
    api_cap = cs.create_capture(db, content="Prefer tabs over spaces for editor.", source="desktop")
    api_cap_id = api_cap["id"]
    pre_counts = db.query(MemoryFact).count()
ingest_preview = client.post(f"/api/memory/ingest-capture/{api_cap_id}")
after_preview_counts = fact_count()
ingest_apply = client.post(
    f"/api/memory/ingest-capture/{api_cap_id}",
    json={"apply": True, "supersede_existing": False},
)
ingest_missing = client.post("/api/memory/ingest-capture/999999")
with Session() as db:
    secret_db_cap = CaptureItem(
        kind="note", title="API secret capture", content=f"token {SECRET_OPENAI}", source="desktop"
    )
    db.add(secret_db_cap)
    db.commit()
    secret_cap_id = secret_db_cap.id
ingest_secret = client.post(f"/api/memory/ingest-capture/{secret_cap_id}")

retract_secret_reason = client.post(
    f"/api/memory/facts/{new_id}/retract", json={"reason": f"bad {SECRET_JWT}"}
)
retract_ok = client.post(
    f"/api/memory/facts/{new_id}/retract", json={"reason": "Replaced by design"}
)
retract_body = retract_ok.json()
retract_missing = client.post("/api/memory/facts/999999/retract", json={"reason": "n/a"})
after_retract_active = client.get("/api/memory/facts")

check(
    "E1 all /api/memory routes are mounted under the expected paths",
    {
        "/api/memory/facts",
        "/api/memory/facts/{fact_id}/retract",
        "/api/memory/as-of",
        "/api/memory/timeline",
        "/api/memory/graph",
        "/api/memory/extract",
        "/api/memory/ingest-capture/{capture_id}",
    }
    <= api_paths,
    str(sorted(api_paths)),
)
check(
    "E2 POST /facts returns 201 on create and 201 duplicate idempotently",
    r_create.status_code == 201
    and create_body.get("status") == "created"
    and create_body["fact"]["subject_key"] == "ui stack"
    and r_dup.status_code == 201
    and dup_body.get("status") == "duplicate"
    and dup_body["fact"]["id"] == created_id,
    f"create={r_create.status_code} {create_body} dup={r_dup.status_code} {dup_body}",
)
check(
    "E3 POST /facts conflict returns 409 with conflicting_facts and no write",
    r_conflict.status_code == 409
    and conflict_body.get("status") == "conflict"
    and len(conflict_body.get("conflicting_facts") or []) == 1
    and isinstance(conflict_body.get("detail"), str)
    and count_after_conflict == 1,
    f"status={r_conflict.status_code} body={conflict_body}",
)
check(
    "E4 POST /facts supersede_existing=true returns 201 superseded chain",
    r_supersede.status_code == 201
    and supersede_body.get("status") == "superseded"
    and supersede_body.get("superseded_count") == 1
    and supersede_body.get("created") is True
    and new_id is not None
    and new_id != created_id,
    f"status={r_supersede.status_code} body={supersede_body}",
)
check(
    "E5 POST /facts blocks secrets (400, no raw echo) and rejects invalid input with 400",
    r_secret.status_code == 400
    and "Blocked" in r_secret.text
    and SECRET_GH not in r_secret.text
    and count_after_secret == count_after_conflict + 1
    and all(code == 400 for code in invalid_statuses.values()),
    f"secret={r_secret.status_code} invalid={invalid_statuses}",
)
check(
    "E6 GET /facts filters status/subject/entity_type/tag/q/limit and validates status",
    g_active.status_code == 200
    and [f["object_value"] for f in g_active.json()["facts"]] == ["Vue"]
    and g_superseded.status_code == 200
    and [f["object_value"] for f in g_superseded.json()["facts"]] == ["React"]
    and g_all.json()["count"] == 2
    and g_subject.json()["count"] == 1
    and g_entity.json()["count"] == 1
    and g_tag.json()["count"] == 1
    and [f["object_value"] for f in g_q.json()["facts"]] == ["Vue"]
    and g_limit.json()["count"] == 1
    and g_bad_status.status_code == 400,
    f"active={g_active.text[:200]} bad={g_bad_status.status_code}",
)
check(
    "E7 GET /as-of returns time-travel facts and rejects bad timestamps with 400",
    asof_old.status_code == 200
    and [f["object_value"] for f in asof_old.json()["facts"]] == ["React"]
    and asof_new.status_code == 200
    and [f["object_value"] for f in asof_new.json()["facts"]] == ["Vue"]
    and asof_bad.status_code == 400
    and asof_filtered.json()["count"] == 1
    and asof_new.json()["as_of"].endswith("Z"),
    f"old={asof_old.text[:150]} new={asof_new.text[:150]} bad={asof_bad.status_code}",
)
check(
    "E8 GET /timeline returns ordered chain and 404 for missing fact_id",
    tl_subject.status_code == 200
    and [c["version"] for c in tl_subject.json()["chain"]] == ["v1", "v2"]
    and tl_fact.status_code == 200
    and tl_fact.json()["count"] == 2
    and tl_missing.status_code == 404,
    f"subject={tl_subject.text[:200]} missing={tl_missing.status_code}",
)
check(
    "E9 GET /graph returns nodes/edges/counts (all and subject-filtered)",
    graph_resp.status_code == 200
    and graph_resp.json()["counts"]["active"] == 1
    and graph_resp.json()["counts"]["superseded"] == 1
    and graph_resp.json()["counts"]["links"] == 1
    and len(graph_resp.json()["nodes"]) == 2
    and len(graph_resp.json()["edges"]) == 1
    and graph_subject.json()["counts"]["links"] == 1,
    graph_resp.text[:300],
)
check(
    "E10 POST /extract previews candidates, handles empty text, blocks secrets 400",
    extract_resp.status_code == 200
    and extract_resp.json()["count"] >= 1
    and extract_resp.json()["candidates"][0]["predicate"] == "deadline"
    and extract_empty.status_code == 200
    and extract_empty.json()["count"] == 0
    and extract_secret.status_code == 400
    and "Blocked" in extract_secret.text
    and SECRET_GROQ not in extract_secret.text,
    f"extract={extract_resp.text[:200]} secret={extract_secret.status_code}",
)
check(
    "E11 POST /ingest-capture defaults to apply=false, 404 missing, 400 secret",
    ingest_preview.status_code == 200
    and ingest_preview.json()["applied"] is False
    and ingest_preview.json()["count"] >= 1
    and pre_counts == after_preview_counts
    and ingest_apply.status_code == 200
    and ingest_apply.json()["applied"] is True
    and ingest_apply.json()["counts"]["created"] >= 1
    and ingest_missing.status_code == 404
    and ingest_secret.status_code == 400
    and "Blocked" in ingest_secret.text
    and SECRET_OPENAI not in ingest_secret.text,
    f"preview={ingest_preview.status_code} apply={ingest_apply.text[:200]} secret={ingest_secret.status_code}",
)
check(
    "E12 POST /facts/{id}/retract soft-retracts (reason secret blocked, missing 404)",
    retract_secret_reason.status_code == 400
    and retract_ok.status_code == 200
    and retract_body.get("status") == "retracted"
    and retract_body["fact"]["status"] == "retracted"
    and retract_body["fact"]["valid_to"] is not None
    and retract_missing.status_code == 404
    and all(f["object_value"] != "Vue" for f in after_retract_active.json()["facts"]),
    f"secret_reason={retract_secret_reason.status_code} ok={retract_ok.text[:200]} missing={retract_missing.status_code}",
)

# ==================== Scenario F: MCP tools ====================
print("\n--- Scenario F: MCP Tools, Flag Gating & Observability ---")
reset_memory()
os.environ["NEXUS_MEMORY_MCP_ENABLED"] = "0"
info_off = client_configs.build_mcp_info()
tools_off = [t["name"] for t in info_off.get("tools", [])]
os.environ["NEXUS_MEMORY_MCP_ENABLED"] = "1"
info_on = client_configs.build_mcp_info()
tools_on = [t["name"] for t in info_on.get("tools", [])]
memory_tool_names = {
    "query_memory_current",
    "query_memory_as_of",
    "get_memory_timeline",
    "remember_fact",
}
os.environ["NEXUS_MEMORY_MCP_ENABLED"] = "0"

check(
    "F1 /api/mcp/info exposes original 11 tools by default and 15 when memory flag=1",
    info_off["tool_count"] == 11
    and len(tools_off) == 11
    and not (memory_tool_names & set(tools_off))
    and info_off["memory"]["enabled"] is False
    and info_off["memory"]["env_flag"] == "NEXUS_MEMORY_MCP_ENABLED"
    and info_on["tool_count"] == 15
    and len(tools_on) == 15
    and memory_tool_names <= set(tools_on)
    and info_on["memory"]["enabled"] is True
    and len(client_configs.MCP_TOOLS) == 11
    and len(client_configs.MCP_MEMORY_TOOLS) == 4,
    f"off={info_off['tool_count']} on={info_on['tool_count']}",
)
check(
    "F2 client_configs catalog stays in sync with the 4 memory tool descriptors",
    {t["name"] for t in client_configs.MCP_MEMORY_TOOLS} == memory_tool_names
    and all(t.get("tier") in ("read_only", "safe_write") for t in client_configs.MCP_MEMORY_TOOLS)
    and next(t for t in client_configs.MCP_MEMORY_TOOLS if t["name"] == "remember_fact")["tier"] == "safe_write",
    str(client_configs.MCP_MEMORY_TOOLS),
)

os.environ["NEXUS_MEMORY_MCP_ENABLED"] = "0"
srv_off_tools = set(mcp_server.create_mcp_server()._tool_manager._tools.keys())
os.environ["NEXUS_MEMORY_MCP_ENABLED"] = "1"
srv_on_tools = set(mcp_server.create_mcp_server()._tool_manager._tools.keys())
os.environ["NEXUS_MEMORY_MCP_ENABLED"] = "0"
mcp_server.ensure_mcp_schema(migration_engine)
migration_tables_after_mcp = set(inspect(migration_engine).get_table_names())
with MigrationSession() as _mdb:
    kept_after_mcp = _mdb.scalars(select(Task)).first()

check(
    "F3 MCP server registers 11 default tools / 15 with flag and knows MemoryGraphError",
    len(srv_off_tools) == 11
    and not (memory_tool_names & srv_off_tools)
    and len(srv_on_tools) == 15
    and memory_tool_names <= srv_on_tools
    and mg.MemoryGraphError in mcp_server._EXPECTED_TOOL_ERRORS,
    f"off={sorted(srv_off_tools)} on={sorted(srv_on_tools)}",
)
check(
    "F4 ensure_mcp_schema creates memory tables on fresh DB without touching existing rows",
    {"memory_facts", "memory_edges"} <= migration_tables_after_mcp
    and kept_after_mcp is not None
    and kept_after_mcp.title == "Existing row before memory schema",
    str(sorted(migration_tables_after_mcp)),
)

with Session() as db:
    mg.add_memory_fact(
        db, "Database", "uses", "SQLite", entity_type="tool", tags=["db"], valid_from="2026-01-01T00:00:00Z"
    )
    mg.add_memory_fact(
        db,
        "Database",
        "uses",
        "Postgres",
        entity_type="tool",
        tags=["db"],
        valid_from="2026-02-01T00:00:00Z",
        supersede_existing=True,
    )
    mcp_cur = adapter.query_memory_current(db, subject="database")
    mcp_hist = adapter.query_memory_as_of(db, "2026-01-15T00:00:00Z", subject="database")
    mcp_tl = adapter.get_memory_timeline(db, subject="Database", predicate="uses")
    mcp_bad_asof = expect_raises(
        lambda: adapter.query_memory_as_of(db, "invalid"), mg.MemoryGraphError
    )

    remember_ok = adapter.remember_fact(db, "Theme", "prefers", "Dark", entity_type="preference")
    exec_ok = remember_ok.get("execution_id")
    ok_fact = db.get(MemoryFact, (remember_ok.get("fact") or {}).get("id"))
    wf_ok = db.get(AgentWorkflow, exec_ok) if exec_ok else None
    step_ok = (
        db.query(AgentWorkflowStep)
        .filter(AgentWorkflowStep.execution_id == exec_ok)
        .first()
        if exec_ok
        else None
    )
    remember_dup = adapter.remember_fact(db, "theme", "PREFERS", "Dark")
    remember_conflict = adapter.remember_fact(db, "Theme", "prefers", "Light")
    conflict_exec = remember_conflict.get("execution_id")
    theme_active_after_conflict = mg.query_current_facts(db, subject="Theme")
    remember_supersede = adapter.remember_fact(
        db, "Theme", "prefers", "Light", supersede_existing=True
    )
    remember_dup2 = adapter.remember_fact(db, "Theme", "prefers", "Light")

    secret_raised = False
    secret_message = ""
    try:
        adapter.remember_fact(db, "API", "token", SECRET_GH)
    except mg.MemorySecretError as exc:
        secret_raised = True
        secret_message = str(exc)
    secrets_in_facts = (
        db.query(MemoryFact)
        .filter(
            (MemoryFact.object_value.contains(SECRET_GH))
            | (MemoryFact.subject.contains(SECRET_GH))
        )
        .count()
    )
    workflows = db.query(AgentWorkflow).all()
    steps = db.query(AgentWorkflowStep).all()
    state_blob = json.dumps([w.state_json for w in workflows], ensure_ascii=False)
    step_blob = json.dumps([s.action for s in steps], ensure_ascii=False)
    workflow_sources = {w.source for w in workflows}
    remember_traces = [w for w in workflows if "remember_fact" in (w.state_json or "")]

good_run = mcp_server._run_adapter(adapter.remember_fact, "Editor", "uses", "Neovim")
blocked_run = mcp_server._run_adapter(adapter.remember_fact, "Leak", "token", SECRET_GROQ)
query_run = mcp_server._run_adapter(adapter.query_memory_current, "", "Theme", 20)
asof_run = mcp_server._run_adapter(adapter.query_memory_as_of, "2026-01-15T00:00:00Z", "", "database", 20)
timeline_run = mcp_server._run_adapter(adapter.get_memory_timeline, "Database", "uses")

check(
    "F5 read-only MCP memory tools return current/as-of/timeline JSON-safe results",
    mcp_cur["count"] == 1
    and mcp_cur["facts"][0]["object_value"] == "Postgres"
    and mcp_hist["count"] == 1
    and mcp_hist["facts"][0]["object_value"] == "SQLite"
    and str(mcp_hist["as_of"]).endswith("Z")
    and mcp_tl["count"] == 2
    and [c["version"] for c in mcp_tl["chain"]] == ["v1", "v2"]
    and mcp_bad_asof,
    f"cur={mcp_cur} hist={mcp_hist} tl={mcp_tl}",
)
check(
    "F6 remember_fact stores source='mcp', is duplicate-safe and conflict-safe",
    remember_ok["status"] == "created"
    and remember_ok["source"] == "mcp"
    and ok_fact is not None
    and ok_fact.source_type == "mcp"
    and remember_dup["status"] == "duplicate"
    and remember_dup["created"] is False
    and remember_conflict["status"] == "conflict"
    and remember_conflict["created"] is False
    and remember_conflict["source"] == "mcp"
    and len(remember_conflict["conflicting_facts"]) == 1
    and [f["object_value"] for f in theme_active_after_conflict["facts"]] == ["Dark"]
    and remember_supersede["status"] == "superseded"
    and remember_supersede["superseded_count"] == 1
    and remember_dup2["status"] == "duplicate",
    f"ok={remember_ok.get('status')} conflict={remember_conflict.get('status')} sup={remember_supersede.get('status')}",
)
check(
    "F7 remember_fact writes Observability AgentWorkflow/step traces with source='mcp'",
    exec_ok is not None
    and wf_ok is not None
    and wf_ok.source == "mcp"
    and step_ok is not None
    and step_ok.action == "remember_fact"
    and conflict_exec is not None
    and remember_supersede.get("execution_id") is not None
    and workflow_sources == {"mcp"}
    and workflow_sources == {"mcp"},
    f"exec={exec_ok} wf={getattr(wf_ok, 'source', None)} sources={workflow_sources}",
)
check(
    "F8 remember_fact blocks secrets with MemorySecretError, no fact/trace leakage",
    secret_raised
    and "Blocked" in secret_message
    and SECRET_GH not in secret_message
    and secrets_in_facts == 0
    and SECRET_GH not in state_blob
    and SECRET_GH not in step_blob
    and len(remember_traces) >= 3,
    f"raised={secret_raised} msg={secret_message[:120]}",
)
check(
    "F9 server _run_adapter returns structured results/errors without leaking secrets",
    isinstance(good_run, dict)
    and good_run.get("status") == "created"
    and good_run.get("source") == "mcp"
    and good_run.get("execution_id")
    and isinstance(blocked_run, dict)
    and blocked_run.get("success") is False
    and blocked_run.get("status") == "error"
    and "Blocked" in str(blocked_run.get("error"))
    and SECRET_GROQ not in json.dumps(blocked_run, ensure_ascii=False)
    and isinstance(query_run, dict)
    and query_run.get("count", 0) >= 1
    and isinstance(asof_run, dict)
    and asof_run.get("count") == 1
    and isinstance(timeline_run, dict)
    and timeline_run.get("count") == 2,
    f"good={good_run} blocked={blocked_run} query={str(query_run)[:120]}",
)

# ==================== Scenario G: Static wiring, UI, protected files, real DB ====================
print("\n--- Scenario G: Static Wiring, Frontend & Safety Invariants ---")
main_source = (BACKEND / "app" / "main.py").read_text(encoding="utf-8")
service_source = (BACKEND / "app" / "services" / "memory_graph_service.py").read_text(encoding="utf-8")
route_source = (BACKEND / "app" / "routes" / "memory.py").read_text(encoding="utf-8")
server_source = (BACKEND / "app" / "mcp" / "server.py").read_text(encoding="utf-8")
adapter_source = (BACKEND / "app" / "mcp" / "tools_adapter.py").read_text(encoding="utf-8")
config_source = (BACKEND / "app" / "mcp" / "client_configs.py").read_text(encoding="utf-8")
knowledge_jsx = (PROJECT_ROOT / "frontend" / "src" / "pages" / "Knowledge.jsx").read_text(encoding="utf-8")
memory_jsx = (PROJECT_ROOT / "frontend" / "src" / "components" / "MemoryGraph.jsx").read_text(encoding="utf-8")
api_js = (PROJECT_ROOT / "frontend" / "src" / "services" / "api.js").read_text(encoding="utf-8")
sidebar_jsx = (PROJECT_ROOT / "frontend" / "src" / "components" / "Sidebar.jsx").read_text(encoding="utf-8")

check(
    "G1 main.py wires ensure_memory_graph_schema(engine) and memory router",
    "ensure_memory_graph_schema(engine)" in main_source
    and "app.include_router(memory.router)" in main_source
    and "memory" in main_source.split("from app.routes import", 1)[1].split("\n", 1)[0],
)
check(
    "G2 service reuses clipboard secret scanner and has no LLM/network imports",
    "from app.services.clipboard_service import scan_and_redact_secrets" in service_source
    and "openai" not in service_source.lower()
    and "groq" not in service_source.lower()
    and "httpx" not in service_source.lower()
    and "requests" not in service_source.lower()
    and ".drop(" not in service_source.lower()
    and "drop_all" not in service_source.lower(),
)
check(
    "G3 service implements required public functions and route maps domain errors",
    all(
        f"def {name}(" in service_source
        for name in (
            "ensure_memory_graph_schema",
            "add_memory_fact",
            "retract_memory_fact",
            "query_current_facts",
            "query_facts_as_of",
            "get_fact_timeline",
            "get_graph_overview",
            "extract_candidate_facts",
            "extract_from_capture",
        )
    )
    and "HTTP_409_CONFLICT" in route_source
    and "MemoryGraphError" in route_source
    and "status_code=exc.status_code" in route_source,
)
check(
    "G4 MCP server/adapter/client_configs are wired for memory tools + flag gate",
    "ensure_memory_graph_schema(target)" in server_source
    and "MemoryGraphError" in server_source.split("_EXPECTED_TOOL_ERRORS = (", 1)[1].split(")", 1)[0]
    and "is_memory_mcp_enabled()" in server_source
    and all(f"def {name}(" in adapter_source for name in memory_tool_names)
    and "NEXUS_MEMORY_MCP_ENABLED" in config_source
    and "def is_memory_mcp_enabled" in config_source,
)
check(
    "G5 Knowledge.jsx hosts Memory Graph via segmented toggle (no new sidebar tab)",
    "Memory Graph" in knowledge_jsx
    and "Knowledge Search" in knowledge_jsx
    and "<MemoryGraph />" in knowledge_jsx
    and "memory" not in sidebar_jsx.lower(),
)
check(
    "G6 MemoryGraph.jsx includes KPI strip, As-Of bar, conflict banner, timeline drawer and retract",
    all(
        text in memory_jsx
        for text in (
            "Active Facts", "Superseded", "Retracted", "Links",
            "As-Of Time Travel", "View Current", "Keep Existing", "Supersede Old Fact",
            "Timeline", "Retract", "Conflict", "Add Fact", "Extract Candidates",
            "Blocked:", "→", "item.version",
        )
    )
    and "datetime-local" in memory_jsx
    and "conflicting_facts" in memory_jsx,
)
check(
    "G7 api.js exposes all /memory helpers and preserves structured error data",
    all(
        text in api_js
        for text in (
            "memoryFacts", "createMemoryFact", "retractMemoryFact", "memoryAsOf",
            "memoryTimeline", "memoryGraph", "extractMemory", "ingestMemoryCapture",
            "/memory/facts", "/memory/as-of", "/memory/timeline", "/memory/graph",
            "/memory/extract", "/memory/ingest-capture",
            "err.data = data",
        )
    ),
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


protected = {
    "backend/app/ai/openai_service.py": "1AC4CF",
    "backend/app/ai/agent_service.py": "6B63DF",
    "backend/app/ai/workflow_graph.py": "F4D573",
    "backend/app/automation/permissions.py": "5F7A92",
    "start_nexus.bat": "003E67",
    "stop_nexus.bat": "F2490A",
}
protected_now = {rel: _sha256(PROJECT_ROOT / rel) for rel in protected}
check(
    "G8 protected files remain byte-for-byte unchanged (SHA-256 prefixes)",
    all(protected_now[rel].startswith(prefix) for rel, prefix in protected.items()),
    str({rel: protected_now[rel][:6] for rel in protected}),
)

_real_db_stat_at_end = None
if REAL_DB.exists():
    _st_end = REAL_DB.stat()
    _real_db_stat_at_end = (_st_end.st_mtime_ns, _st_end.st_size)
check(
    "G9 real database/nexus.db was not modified by any Step 20 test",
    _real_db_stat_at_start == _real_db_stat_at_end,
    f"before={_real_db_stat_at_start} after={_real_db_stat_at_end}",
)

# Final safety: leave flags OFF for callers.
os.environ["NEXUS_MEMORY_MCP_ENABLED"] = "0"
os.environ["NEXUS_MCP_HTTP_ENABLED"] = "0"

print(f"\nTOTAL: {passed} passed, {failed} failed")
sys.exit(0 if failed == 0 else 1)
