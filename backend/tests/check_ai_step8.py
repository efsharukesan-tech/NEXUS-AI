"""Offline test for Phase 5 Step 2: Local Knowledge Engine (RAG).

No Groq/OpenAI call, no internet, no real app launch, no filesystem change.
Real SQLite tables/routes/LangGraph workflow are used; the model transport is a
fake HTTP client and every document is created in an in-memory database.

Scenarios:
    A  schema migration, overlapping chunker, text/file/PDF ingestion, cascade delete
    B  pure-Python BM25 + phrase-boost retrieval accuracy and query handling
    C  /api/knowledge/* HTTP endpoints and validation
    D  search_knowledge / list_knowledge_docs Level 1 agent tools + observability

Run from the backend folder:  python tests/check_ai_step8.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401  (registers every table)
from app.ai import agent_service as ag
from app.ai import knowledge_tools as kt
from app.ai.ai_settings import AISettings
from app.ai.openai_service import OpenAIService
from app.ai.tool_schemas import ToolArgumentError, ToolCatalog
from app.ai.workflow_store import ensure_schema as ensure_workflow_schema
from app.database import Base, get_db
from app.models.agent_workflow import AgentWorkflow, AgentWorkflowStep
from app.models.automation_log import AutomationLog
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.models.routine import Routine
from app.models.task import Task
from app.models.user_memory import UserMemory
from app.routes import agent_routes, knowledge as knowledge_routes, observability as obs_routes
from app.services import knowledge_service as ks

# ---------- in-memory DB (same schemas as production) ----------
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(engine)
ensure_workflow_schema(engine)
Session = sessionmaker(bind=engine)

failed = 0


def check(name, cond, extra=""):
    global failed
    failed += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"   [{extra}]" if (extra and not cond) else ""))


def db_dep():
    db = Session()
    try:
        yield db
    finally:
        db.close()


# ---------- fake model transport (no Groq call, no internet) ----------
def completion(message, finish):
    return {"id": "c", "object": "chat.completion", "created": 1, "model": "m",
            "choices": [{"index": 0, "finish_reason": finish, "message": message}]}


def text_reply(content):
    return httpx.Response(200, json=completion({"role": "assistant", "content": content}, "stop"))


def tool_reply(*calls):
    tcs = [{"id": f"call_{i + 1}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}
           for i, (name, args) in enumerate(calls)]
    return httpx.Response(200, json=completion(
        {"role": "assistant", "content": None, "tool_calls": tcs}, "tool_calls"))


class FakeOpenAI:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, request):
        self.requests.append(json.loads(request.content))
        if not self.replies:
            return httpx.Response(500, json={"error": {"message": "unexpected extra model call"}})
        return self.replies.pop(0)


SERVICE = [None]

api_app = FastAPI()
api_app.include_router(knowledge_routes.router)
api_app.include_router(agent_routes.router)
api_app.include_router(obs_routes.router)
api_app.dependency_overrides[get_db] = db_dep
api_app.dependency_overrides[agent_routes.get_agent_service] = lambda: SERVICE[0]
client = TestClient(api_app)


def reset():
    with Session() as db:
        for model in (KnowledgeChunk, KnowledgeDocument, AgentWorkflowStep, AgentWorkflow,
                      Routine, Task, AutomationLog, UserMemory):
            db.query(model).delete()
        db.commit()


def build(*replies):
    fake = FakeOpenAI(replies)
    settings = AISettings(openai_api_key="sk-test", openai_model="test-model", openai_max_retries=0)
    ai = OpenAIService(settings, http_client=httpx.Client(transport=httpx.MockTransport(fake)))
    SERVICE[0] = ag.AgentService(ai, registry={}, store=ag.PendingStore())
    return fake


def ask(message, conversation="default"):
    return client.post("/api/ai/agent", json={"message": message, "conversation_id": conversation})


def ingest_text(title, body, source_path=None):
    payload = {"title": title, "text": body}
    if source_path is not None:
        payload["source_path"] = source_path
    return client.post("/api/knowledge/ingest/text", json=payload)


def upload_file(filename, data, title=None):
    files = {"file": (filename, data, "application/octet-stream")}
    form = {"title": title} if title is not None else {}
    return client.post("/api/knowledge/ingest/upload", files=files, data=form)


def docs_api():
    r = client.get("/api/knowledge/documents")
    assert r.status_code == 200, r.text
    return r.json()


def search_api(query, top_k=None, **extra):
    payload = {"query": query, **extra}
    if top_k is not None:
        payload["top_k"] = top_k
    return client.post("/api/knowledge/search", json=payload)


def latest_execution():
    r = client.get("/api/observability/executions?limit=1")
    assert r.status_code == 200 and r.json(), r.text
    return r.json()[0]


def expect_knowledge_error(fn, status=422, contains=""):
    try:
        fn()
    except ks.KnowledgeError as exc:
        return exc.status_code == status and contains.lower() in str(exc).lower()
    return False


def make_pdf(pdf_text: str) -> bytes:
    """Tiny valid single-page PDF with a real text stream (for optional pypdf)."""
    safe = pdf_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


# ============================================================
# Scenario A — schema, chunking, ingestion, cascade delete
# ============================================================
old = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
with old.begin() as conn:
    conn.execute(text("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title VARCHAR(200))"))
    conn.execute(text("INSERT INTO tasks (id, title) VALUES (1, 'keep me')"))
ks.ensure_schema(old)
ks.ensure_schema(old)  # idempotent
old_insp = inspect(old)
doc_cols = {c["name"] for c in old_insp.get_columns("knowledge_documents")}
chunk_cols = {c["name"] for c in old_insp.get_columns("knowledge_chunks")}
fks = old_insp.get_foreign_keys("knowledge_chunks")
fk_cascade = any(
    fk["constrained_columns"] == ["document_id"] and fk["referred_table"] == "knowledge_documents"
    and str((fk.get("options") or {}).get("ondelete", "")).upper() == "CASCADE"
    for fk in fks
)
with old.connect() as conn:
    task_kept = conn.execute(text("SELECT title FROM tasks WHERE id = 1")).scalar_one() == "keep me"
check("A1 startup migration creates both knowledge tables non-destructively (FK cascade)",
      {"knowledge_documents", "knowledge_chunks"} <= set(old_insp.get_table_names()) and
      {"id", "title", "source_path", "file_type", "chunk_count", "char_count",
       "created_at", "updated_at"} <= doc_cols and
      {"id", "document_id", "chunk_index", "content", "token_count", "metadata_json"} <= chunk_cols and
      fk_cascade and task_kept,
      (sorted(doc_cols), sorted(chunk_cols), fks, task_kept))

long_text = ("Alpha sentence about local knowledge engines and retrieval. " * 8 + "\n\n" +
             "Beta paragraph explains overlapping chunks and citations. " * 8)
pieces = ks.chunk_text(long_text)
overlaps = [a["char_end"] - b["char_start"] for a, b in zip(pieces, pieces[1:])]
hard_pieces = ks.chunk_text("x" * 1200)
hard_overlaps = [a["char_end"] - b["char_start"] for a, b in zip(hard_pieces, hard_pieces[1:])]
check("A2 overlapping chunker keeps <=500 chars, sentence/paragraph boundaries and ~80 overlap",
      len(pieces) >= 2 and
      all(0 < len(p["content"]) <= ks.CHUNK_SIZE for p in pieces) and
      all(0 < o <= ks.CHUNK_OVERLAP for o in overlaps) and
      pieces[0]["content"].startswith("Alpha") and pieces[0]["content"].endswith(".") and
      pieces[-1]["content"].endswith("citations.") and
      ks.chunk_text(long_text) == pieces and ks.chunk_text("  \n  ") == [] and
      len(hard_pieces) == 3 and all(len(p["content"]) <= ks.CHUNK_SIZE for p in hard_pieces) and
      hard_overlaps == [80, 80],
      (len(pieces), [len(p["content"]) for p in pieces], overlaps,
       [len(p["content"]) for p in hard_pieces], hard_overlaps))

reset()
with Session() as db:
    row = ks.ingest_text(db, "  My   First Note  ", long_text, source_path=None)
    doc_id, normalized = row.id, ks._normalize_text(long_text)
    stored = list(db.scalars(
        select(KnowledgeChunk).where(KnowledgeChunk.document_id == doc_id)
        .order_by(KnowledgeChunk.chunk_index)).all())
    meta = [json.loads(c.metadata_json) for c in stored]
    text_ingest_ok = (
        row.title == "My First Note" and row.source_path == "note" and row.file_type == "txt" and
        row.chunk_count == len(pieces) == len(stored) and row.char_count == len(normalized) and
        [c.chunk_index for c in stored] == list(range(1, len(stored) + 1)) and
        [c.content for c in stored] == [p["content"] for p in pieces] and
        all(c.token_count == len(ks.tokenize(c.content)) > 0 for c in stored) and
        all(set(m) == {"file_type", "source_path", "char_start", "char_end"} and
            m["file_type"] == "txt" and m["source_path"] == "note" and
            m["char_start"] == p["char_start"] and m["char_end"] == p["char_end"]
            for m, p in zip(meta, pieces))
    )
    row_title, row_chunks = row.title, row.chunk_count
    row2 = ks.ingest_text(db, "Second Note", "Short second document about backup policies.", source_path="notes/ops.md")
    second_id = row2.id
    second_ok = row2.source_path == "notes/ops.md" and row2.file_type == "txt"
check("A3 raw text ingestion normalizes, chunks and stores ordered chunks with metadata",
      text_ingest_ok and second_ok, (row_title, row_chunks, len(pieces), second_ok))

with Session() as db:
    samples = [
        ("readme.md", "# Guide\n\nLocal retrieval notes for markdown files.", "md", "readme"),
        ("script.py", "def hello():\n    return 'local python knowledge'\n", "py", "script"),
        ("data.json", '{"topic": "json knowledge", "ok": true}', "json", "data"),
        ("table.csv", "name,topic\nalpha,knowledge engine\nbeta,retrieval\n", "csv", "table"),
        ("C:\\Users\\someone\\plain_file.txt", "Plain text upload about onboarding.", "txt", "plain_file"),
    ]
    upload_rows = []
    for filename, body, ext, stem in samples:
        uploaded = ks.ingest_upload(db, filename, body.encode("utf-8"))
        upload_rows.append((uploaded.title == stem and uploaded.file_type == ext and
                            uploaded.source_path == filename.replace("\\", "/").rsplit("/", 1)[-1] and
                            uploaded.chunk_count >= 1))
    bad_ext = expect_knowledge_error(lambda: ks.ingest_upload(db, "tool.exe", b"MZ...."), 422, "Unsupported file type")
    empty = expect_knowledge_error(lambda: ks.ingest_upload(db, "empty.txt", b""), 422, "empty")
    binary = expect_knowledge_error(lambda: ks.ingest_upload(db, "bin.txt", b"abc\x00def"), 422, "binary")
    too_big = expect_knowledge_error(lambda: ks.ingest_upload(db, "big.txt", b"a" * (ks.MAX_UPLOAD_BYTES + 1)),
                                     422, "too large")
    blank_note = expect_knowledge_error(lambda: ks.ingest_text(db, "Note", "   "), 422, "Text cannot be empty")
    blank_title = expect_knowledge_error(lambda: ks.ingest_text(db, "   ", "hello"), 422, "Title cannot be empty")
check("A4 uploads support md/py/json/csv/txt and unsupported/empty/binary/oversize are rejected",
      all(upload_rows) and len(upload_rows) == 5 and bad_ext and empty and binary and too_big and
      blank_note and blank_title,
      (upload_rows, bad_ext, empty, binary, too_big, blank_note, blank_title))

with Session() as db:
    if ks.pdf_supported():
        pdf_row = ks.ingest_upload(db, "sample.pdf", make_pdf("Local knowledge PDF sample about retrieval."))
        pdf_text_ok = (pdf_row.file_type == "pdf" and pdf_row.chunk_count >= 1 and
                       any("knowledge" in c.content.lower() for c in pdf_row.chunks))
        damaged_ok = expect_knowledge_error(lambda: ks.ingest_upload(db, "bad.pdf", b"not a pdf at all"),
                                            422, "PDF")
        saved_reader = ks.PdfReader
        try:
            ks.PdfReader = None
            missing_ok = expect_knowledge_error(
                lambda: ks.ingest_upload(db, "x.pdf", make_pdf("hello")), 422, "PDF support")
        finally:
            ks.PdfReader = saved_reader
        pdf_ok = ks.pdf_supported() and pdf_text_ok and damaged_ok and missing_ok
    else:
        missing_ok = expect_knowledge_error(
            lambda: ks.ingest_upload(db, "x.pdf", make_pdf("hello")), 422, "PDF support")
        pdf_ok = missing_ok and not ks.pdf_supported()
check("A5 PDF ingestion extracts text when pypdf is available and fails clearly otherwise/damaged",
      pdf_ok, (ks.pdf_supported(), locals().get("pdf_text_ok"), locals().get("damaged_ok"),
               locals().get("missing_ok")))

with Session() as db:
    chunks_before = len(db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.document_id == doc_id)).all())
    ks.delete_document(db, doc_id)
with Session() as db:
    gone = db.get(KnowledgeDocument, doc_id) is None
    chunks_after = len(db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.document_id == doc_id)).all())
    other_ok = len(db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.document_id == second_id)).all()) >= 1
    missing_delete = expect_knowledge_error(lambda: ks.delete_document(db, doc_id), 404, "not found")
check("A6 deleting a document cascades to all its chunks and leaves other documents intact",
      chunks_before >= 2 and gone and chunks_after == 0 and other_ok and missing_delete,
      (chunks_before, gone, chunks_after, other_ok, missing_delete))

# ============================================================
# Scenario B — BM25 + phrase-boost retrieval
# ============================================================
reset()
with Session() as db:
    ks.ingest_text(db, "Orion Deployment Handbook",
                   "The orion deployment handbook describes staging rollout steps, database backups, "
                   "and rollback checks for the release team. " * 3)
    ks.ingest_text(db, "Banana Bread Recipe",
                   "Mash ripe bananas, mix flour sugar butter and bake the banana bread loaf until golden brown.")
    ks.ingest_text(db, "Garden Notes",
                   "Water the tomato plants every morning and keep the herbs near the sunny window.")
r = search_api("orion deployment staging rollback")
payload = r.json() if r.status_code == 200 else {}
top = (payload.get("results") or [{}])[0]
check("B1 relevant document ranks #1 with score, citation, title and chunk index",
      r.status_code == 200 and payload.get("count") == 1 and
      top.get("title") == "Orion Deployment Handbook" and top.get("chunk_index") == 1 and
      top.get("citation") == "[Orion Deployment Handbook #1]" and
      isinstance(top.get("score"), (int, float)) and top.get("score", 0) > 0 and
      "staging rollout" in top.get("content", "") and payload.get("top_k") == 4,
      (r.status_code, payload))
r2 = search_api("ORION, DEPLOYMENT handbook!")
check("B2 retrieval is case/punctuation insensitive and no-match queries return cleanly",
      r2.status_code == 200 and r2.json()["results"][0]["title"] == "Orion Deployment Handbook" and
      search_api("banana bread").json()["results"][0]["title"] == "Banana Bread Recipe" and
      search_api("unrelatedxyzterm").json()["count"] == 0,
      (r2.status_code, r2.text))
r_blank = search_api("   ")
r_missing = client.post("/api/knowledge/search", json={})
r_symbols = search_api("!!!")
r_top0 = search_api("orion", top_k=0)
r_top11 = search_api("orion", top_k=11)
check("B3 empty, missing, symbol-only and out-of-range top_k queries are rejected cleanly",
      r_blank.status_code == 422 and "empty" in r_blank.text.lower() and
      r_missing.status_code == 422 and
      r_symbols.status_code == 422 and "searchable word" in r_symbols.text.lower() and
      r_top0.status_code == 422 and r_top11.status_code == 422,
      (r_blank.status_code, r_blank.text, r_missing.status_code, r_symbols.status_code,
       r_symbols.text, r_top0.status_code, r_top11.status_code))

reset()
with Session() as db:
    scattered = ks.ingest_text(db, "Doc Scattered", "alpha secure beta local gamma vault delta")
    exact = ks.ingest_text(db, "Doc Exact", "alpha secure local vault beta gamma delta")
    scattered_id, exact_id = scattered.id, exact.id
phrase_res = search_api("secure local vault").json()
phrase_hits = phrase_res.get("results") or []
check("B4 exact phrase boost outranks the same words scattered (BM25 tied before boost)",
      len(phrase_hits) == 2 and exact_id > scattered_id and
      phrase_hits[0]["document_id"] == exact_id and phrase_hits[0]["title"] == "Doc Exact" and
      phrase_hits[1]["document_id"] == scattered_id and
      phrase_hits[0]["score"] > phrase_hits[1]["score"],
      (scattered_id, exact_id, phrase_hits))

reset()
with Session() as db:
    filler = "routine status updates for the weekly operations meeting. " * 12
    middle = "Zephyr calibration procedure requires three blue valves and a pressure check. "
    closing = "final notes about schedules and attendance for next month. " * 6
    long_doc = ks.ingest_text(db, "Long Manual", filler + middle + closing)
    ks.ingest_text(db, "Topic Alpha", "shared telemetry dashboard metrics overview")
    ks.ingest_text(db, "Topic Beta", "shared telemetry dashboard metrics guide")
    ks.ingest_text(db, "Topic Gamma", "shared telemetry notes")
    long_chunks = long_doc.chunk_count
multi = search_api("zephyr calibration valves pressure").json()["results"]
multi_top = multi[0] if multi else {}
limited = search_api("shared telemetry dashboard", top_k=2).json()
limited_again = search_api("shared telemetry dashboard", top_k=2).json()
short = search_api("shared telemetry dashboard", top_k=1).json()
check("B5 multi-chunk citations target the right chunk and top_k limits deterministically",
      long_chunks >= 2 and multi_top.get("title") == "Long Manual" and
      multi_top.get("chunk_index", 0) > 1 and
      multi_top.get("citation") == f"[Long Manual #{multi_top.get('chunk_index')}]" and
      "Zephyr calibration" in multi_top.get("content", "") and
      limited.get("top_k") == 2 and limited.get("count") == 2 and
      len(limited.get("results") or []) == 2 and
      [h["document_id"] for h in limited["results"]] == [h["document_id"] for h in limited_again["results"]] and
      short.get("count") == 1 and len(short.get("results") or []) == 1,
      (long_chunks, multi_top, limited.get("count"), short.get("count")))

reset()
empty_res = search_api("anything at all")
check("B6 searching an empty knowledge base returns 200 with zero results",
      empty_res.status_code == 200 and empty_res.json() ==
      {"query": "anything at all", "top_k": 4, "count": 0, "results": []},
      (empty_res.status_code, empty_res.text))

# ============================================================
# Scenario C — HTTP API & validation
# ============================================================
reset()
initial = client.get("/api/knowledge/documents")
r_a = ingest_text("  Team   Runbook  ", "The team runbook covers morning standups and release etiquette.")
r_b = ingest_text("Backup Policy", "Backups run nightly and are verified every Monday morning.", source_path="docs/backup.txt")
listed = docs_api()
check("C1 document list is empty first, then newest-first with chunk counts and timestamps",
      initial.status_code == 200 and initial.json() == [] and
      r_a.status_code == 201 and r_b.status_code == 201 and
      [d["title"] for d in listed] == ["Backup Policy", "Team Runbook"] and
      listed[0]["source_path"] == "docs/backup.txt" and
      listed[1]["title"] == "Team Runbook" and listed[1]["source_path"] == "note" and
      all(d["chunk_count"] >= 1 and d["char_count"] > 0 and d["created_at"] and d["updated_at"]
          for d in listed),
      (initial.status_code, initial.text, r_a.status_code, r_a.text, listed))
runbook_body = r_a.json() if r_a.status_code == 201 else {}
check("C2 ingest/text validates title/text/extra fields and returns the stored document",
      runbook_body.get("title") == "Team Runbook" and runbook_body.get("file_type") == "txt" and
      runbook_body.get("chunk_count") == 1 and
      ingest_text("   ", "body").status_code == 422 and
      ingest_text("Title", "   ").status_code == 422 and
      ingest_text("T" * 201, "body").status_code == 422 and
      client.post("/api/knowledge/ingest/text",
                  json={"title": "X", "text": "body", "bogus": 1}).status_code == 422 and
      client.post("/api/knowledge/ingest/upload", data={}).status_code == 422,
      (runbook_body,))

md_body = b"# Release Notes\n\nVersion five adds local knowledge retrieval and zebra protocol citations."
r_md = upload_file("my_notes.md", md_body, title="Release Notes")
r_plain = upload_file("plain.txt", b"Plain uploaded text about onboarding steps.")
r_exe = upload_file("tool.exe", b"MZ not allowed")
r_empty = upload_file("empty.txt", b"")
md_json = r_md.json() if r_md.status_code == 201 else {}
plain_json = r_plain.json() if r_plain.status_code == 201 else {}
check("C3 multipart upload indexes files, derives default title and rejects bad uploads",
      r_md.status_code == 201 and md_json.get("title") == "Release Notes" and
      md_json.get("source_path") == "my_notes.md" and md_json.get("file_type") == "md" and
      md_json.get("chunk_count") >= 1 and
      r_plain.status_code == 201 and plain_json.get("title") == "plain" and
      plain_json.get("file_type") == "txt" and
      r_exe.status_code == 422 and "Unsupported file type" in r_exe.text and
      r_empty.status_code == 422,
      (r_md.status_code, r_md.text, r_plain.status_code, r_plain.text,
       r_exe.status_code, r_exe.text, r_empty.status_code, r_empty.text))

r_search = search_api("local knowledge retrieval zebra protocol", top_k=3)
s_body = r_search.json() if r_search.status_code == 200 else {}
s_top = (s_body.get("results") or [{}])[0]
check("C4 /search returns ranked excerpts with citations, scores and HTTP validation",
      r_search.status_code == 200 and s_body.get("query") == "local knowledge retrieval zebra protocol" and
      s_body.get("top_k") == 3 and s_body.get("count", 0) >= 1 and
      s_top.get("title") == "Release Notes" and s_top.get("citation") == "[Release Notes #1]" and
      s_top.get("document_id") == md_json.get("id") and
      s_top.get("file_type") == "md" and s_top.get("source_path") == "my_notes.md" and
      s_top.get("token_count", 0) > 0 and s_top.get("score", 0) > 0 and
      "zebra protocol" in s_top.get("content", "") and
      search_api("   ").status_code == 422 and
      client.post("/api/knowledge/search", json={"query": "x", "top_k": 1, "bogus": True}).status_code == 422,
      (r_search.status_code, r_search.text))

md_id = md_json.get("id")
before_delete = search_api("zebra protocol").json()
r_del = client.delete(f"/api/knowledge/documents/{md_id}")
r_del_again = client.delete(f"/api/knowledge/documents/{md_id}")
after_delete = search_api("zebra protocol").json()
remaining_titles = [d["title"] for d in docs_api()]
with Session() as db:
    orphan_chunks = len(db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.document_id == md_id)).all())
check("C5 DELETE removes the document and its chunks; repeat delete is 404 and search forgets it",
      before_delete["count"] >= 1 and r_del.status_code == 204 and r_del.content == b"" and
      r_del_again.status_code == 404 and "not found" in r_del_again.text.lower() and
      after_delete["count"] == 0 and "Release Notes" not in remaining_titles and
      orphan_chunks == 0,
      (before_delete.get("count"), r_del.status_code, r_del_again.status_code,
       r_del_again.text, after_delete, remaining_titles, orphan_chunks))

# ============================================================
# Scenario D — Level 1 agent tools + observability
# ============================================================
reset()
catalog = ToolCatalog(kt.KNOWLEDGE_REGISTRY)
specs = {s["function"]["name"]: s["function"] for s in catalog.specs()}
svc = ag.AgentService(object(), registry={})
offered_names = {s["function"]["name"] for s in svc.specs}
try:
    catalog.validate("search_knowledge", {"query": "hi", "bogus": 1})
    bad_args_rejected = False
except ToolArgumentError:
    bad_args_rejected = True
check("D1 knowledge tools are internal Level 1 tools with real schemas and defaults",
      set(kt.KNOWLEDGE_REGISTRY) == {"search_knowledge", "list_knowledge_docs"} and
      set(specs) == {"search_knowledge", "list_knowledge_docs"} and
      specs["search_knowledge"]["parameters"].get("required") == ["query"] and
      specs["search_knowledge"]["parameters"]["properties"]["top_k"].get("default") == 4 and
      catalog.validate("search_knowledge", {"query": "hi"}) == {"query": "hi"} and bad_args_rejected and
      {"search_knowledge", "list_knowledge_docs", "save_memory", "list_routines"} <= offered_names and
      svc.internal.has("search_knowledge") and svc.internal.has("list_knowledge_docs") and
      not svc.catalog.has("search_knowledge"),
      (sorted(offered_names), specs))

with Session() as db:
    ks.ingest_text(db, "Ops Handbook",
                   "The deployment checklist covers staging backups and rollback verification.")
    found = kt.run_knowledge_tool(db, "search_knowledge", {"query": "deployment checklist rollback", "top_k": 3})
    docs_res = kt.run_knowledge_tool(db, "list_knowledge_docs", {})
    empty_res = kt.run_knowledge_tool(db, "search_knowledge", {"query": "   "})
    unknown_res = kt.run_knowledge_tool(db, "drop_everything", {})
    found_data = found.get("data") or {}
    found_hits = found_data.get("results") or []
    docs_data = docs_res.get("data") or []
check("D2 tools return cited excerpts / document lists and fail safely on bad input",
      found.get("success") is True and found.get("status") == "success" and
      found.get("permission_level") == "LEVEL_1_SAFE" and
      len(found_hits) == 1 and found_hits[0]["citation"] == "[Ops Handbook #1]" and
      found_hits[0]["score"] > 0 and "staging backups" in found_hits[0]["content"] and
      docs_res.get("success") is True and len(docs_data) == 1 and
      docs_data[0]["title"] == "Ops Handbook" and docs_data[0]["chunk_count"] == 1 and
      empty_res.get("success") is False and empty_res.get("status") == "failed" and
      "empty" in empty_res.get("message", "").lower() and
      unknown_res.get("success") is False and "Unknown knowledge tool" in unknown_res.get("message", ""),
      (found, docs_res, empty_res, unknown_res))

# D3: mocked chat calls search_knowledge and receives the excerpt + citation
seed = ingest_text(
    "Project Handbook",
    "The deployment checklist includes rotating staging keys and notifying the release team before rollout.",
)
fake = build(
    tool_reply(("search_knowledge", {"query": "deployment checklist staging keys"})),
    text_reply("Rotate staging keys before rollout [Project Handbook #1]."),
)
r_agent = ask("What does the project handbook say about deployment?")
body = r_agent.json() if r_agent.status_code == 200 else {}
runs = body.get("tool_runs") or []
offered = [t["function"]["name"] for t in fake.requests[0]["tools"]] if fake.requests else []
tool_messages = [m for m in fake.requests[1]["messages"] if m.get("role") == "tool"] if len(fake.requests) > 1 else []
tool_payload = {}
if tool_messages:
    try:
        tool_payload = json.loads(tool_messages[0]["content"])
    except Exception:
        tool_payload = {}
tool_hits = (tool_payload.get("data") or {}).get("results") or [] if isinstance(tool_payload, dict) else []
search_exec_id = latest_execution()["execution_id"] if r_agent.status_code == 200 else None
check("D3 chat search_knowledge tool feeds cited excerpts back to the model (no approval needed)",
      r_agent.status_code == 200 and seed.status_code == 201 and body.get("status") == "completed" and
      body.get("requires_confirmation") is False and body.get("pending_action") is None and
      len(fake.requests) == 2 and {"search_knowledge", "list_knowledge_docs"} <= set(offered) and
      "Local knowledge base" in (fake.requests[0]["messages"][0].get("content") or "") and
      len(runs) == 1 and runs[0]["action"] == "search_knowledge" and runs[0]["status"] == "success" and
      runs[0]["success"] is True and runs[0]["permission_level"] == "LEVEL_1_SAFE" and
      "Found 2 relevant excerpt" in runs[0]["message"] and
      len(tool_hits) == 2 and tool_hits[0]["citation"] == "[Project Handbook #1]" and
      "rotating staging keys" in tool_hits[0]["content"],
      (r_agent.status_code, body, offered, tool_payload, len(fake.requests)))

# D4: mocked chat calls list_knowledge_docs
fake2 = build(
    tool_reply(("list_knowledge_docs", {})),
    text_reply("You have two indexed documents: Ops Handbook and Project Handbook."),
)
r_docs = ask("What documents are in my knowledge base?")
body2 = r_docs.json() if r_docs.status_code == 200 else {}
runs2 = body2.get("tool_runs") or []
tool_msgs2 = [m for m in fake2.requests[1]["messages"] if m.get("role") == "tool"] if len(fake2.requests) > 1 else []
docs_payload = {}
if tool_msgs2:
    try:
        docs_payload = json.loads(tool_msgs2[0]["content"])
    except Exception:
        docs_payload = {}
listed_items = docs_payload.get("data") if isinstance(docs_payload, dict) else None
listed_titles = {d.get("title") for d in (listed_items or []) if isinstance(d, dict)}
list_exec_id = latest_execution()["execution_id"] if r_docs.status_code == 200 else None
check("D4 chat list_knowledge_docs returns the indexed documents through the graph",
      r_docs.status_code == 200 and body2.get("status") == "completed" and
      len(fake2.requests) == 2 and len(runs2) == 1 and
      runs2[0]["action"] == "list_knowledge_docs" and runs2[0]["status"] == "success" and
      runs2[0]["permission_level"] == "LEVEL_1_SAFE" and
      listed_titles == {"Ops Handbook", "Project Handbook"} and
      all(d.get("chunk_count", 0) >= 1 for d in (listed_items or [])),
      (r_docs.status_code, body2, docs_payload, fake2.requests[1] if len(fake2.requests) > 1 else None))

# D5: a failing knowledge tool (blank query) is recorded and the chat still answers
fake3 = build(
    tool_reply(("search_knowledge", {"query": "   "})),
    text_reply("I need a search phrase before I can look that up."),
)
r_fail = ask("search my notes for nothing")
body3 = r_fail.json() if r_fail.status_code == 200 else {}
runs3 = body3.get("tool_runs") or []
tool_msgs3 = [m for m in fake3.requests[1]["messages"] if m.get("role") == "tool"] if len(fake3.requests) > 1 else []
fail_payload = {}
if tool_msgs3:
    try:
        fail_payload = json.loads(tool_msgs3[0]["content"])
    except Exception:
        fail_payload = {}
fail_exec_id = latest_execution()["execution_id"] if r_fail.status_code == 200 else None
check("D5 blank search_knowledge input fails safely and the model gets the error message",
      r_fail.status_code == 200 and body3.get("status") == "completed" and
      len(fake3.requests) == 2 and len(runs3) == 1 and
      runs3[0]["action"] == "search_knowledge" and runs3[0]["status"] == "failed" and
      runs3[0]["success"] is False and "empty" in runs3[0]["message"].lower() and
      fail_payload.get("success") is False and "empty" in str(fail_payload.get("message", "")).lower() and
      "search phrase" in body3.get("reply", ""),
      (r_fail.status_code, body3, fail_payload))

summary = client.get("/api/observability/summary").json()
by_tool = {t["tool_name"]: t for t in summary.get("tools", [])}
search_metrics = by_tool.get("search_knowledge") or {}
list_metrics = by_tool.get("list_knowledge_docs") or {}
check("D6 observability summary counts knowledge tool calls, failures and success rates",
      summary.get("total_executions") == 3 and
      search_metrics.get("calls") == 2 and search_metrics.get("failures") == 1 and
      search_metrics.get("success_rate") == 50.0 and search_metrics.get("avg_latency_ms", -1) >= 0 and
      list_metrics.get("calls") == 1 and list_metrics.get("failures") == 0 and
      list_metrics.get("success_rate") == 100.0 and list_metrics.get("avg_latency_ms", -1) >= 0,
      (summary,))

search_detail = client.get(f"/api/observability/executions/{search_exec_id}").json()
fail_detail = client.get(f"/api/observability/executions/{fail_exec_id}").json()
list_detail = client.get(f"/api/observability/executions/{list_exec_id}").json()
replay_res = client.post(f"/api/observability/executions/{search_exec_id}/replay")
s_step = (search_detail.get("steps") or [{}])[0]
f_step = (fail_detail.get("steps") or [{}])[0]
l_step = (list_detail.get("steps") or [{}])[0]
check("D7 execution traces record knowledge steps as completed/failed Level 1 and replay skips internals",
      search_detail.get("status") == "completed" and search_detail.get("source") == "chat" and
      s_step.get("tool_name") == "search_knowledge" and s_step.get("status") == "completed" and
      s_step.get("permission_level") == 1 and s_step.get("approval_required") is False and
      s_step.get("error_message") is None and s_step.get("duration_ms", -1) >= 0 and
      l_step.get("tool_name") == "list_knowledge_docs" and l_step.get("status") == "completed" and
      l_step.get("permission_level") == 1 and
      f_step.get("tool_name") == "search_knowledge" and f_step.get("status") == "failed" and
      f_step.get("permission_level") == 1 and
      "empty" in (f_step.get("error_message") or "").lower() and
      replay_res.status_code == 409,
      (search_detail, list_detail, fail_detail, replay_res.status_code, replay_res.text))

print("\nALL PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
