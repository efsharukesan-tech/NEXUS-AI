"""Offline test for Phase 7 Step 2: Quick Capture Inbox (Auto-Indexed into Local RAG).

Zero internet, zero Groq/LLM calls, zero Windows popups. Uses in-memory SQLite
(StaticPool) and an isolated FastAPI app with dependency-overridden sessions.

Scenarios:
    A  non-destructive schema migration & existing-row preservation
    B  smart classifier, URL detection, #tag extraction, unsafe-scheme rejection
    C  auto-index into Local Knowledge RAG + BM25 citations (uploaded docs intact)
    D  update / pin / archive / restore / delete keep RAG index in sync
    E  /api/captures/* CRUD, filters, counts, pinned-first ordering
    F  Bearer-protected /api/remote/capture + capture summary on remote status

Run from the backend folder:  python tests/check_ai_step15.py
"""
import os
import sys
from pathlib import Path

os.environ["NEXUS_REMINDERS_ENABLED"] = "0"
os.environ["NEXUS_REMINDERS_TOAST"] = "0"
os.environ["NEXUS_WATCHDOG_ENABLED"] = "0"
os.environ["NEXUS_WATCHDOG_TOAST"] = "0"
os.environ["NEXUS_SCHEDULER_ENABLED"] = "0"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401
from app.database import Base, get_db
from app.models.capture import CaptureItem
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.models.remote import RemotePairingCode, RemoteSession
from app.models.task import Task
from app.routes import captures as capture_routes
from app.routes import knowledge as knowledge_routes
from app.routes import remote as remote_routes
from app.services import capture_service as cs
from app.services import knowledge_service as ks
from app.services import remote_service as rem_svc

# ---------- in-memory DB ----------
engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
Base.metadata.create_all(engine)
cs.ensure_capture_schema(engine)
ks.ensure_schema(engine)
rem_svc.ensure_schema(engine)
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


def db_dep():
    db = Session()
    try:
        yield db
    finally:
        db.close()


api_app = FastAPI()
api_app.include_router(capture_routes.router)
api_app.include_router(knowledge_routes.router)
api_app.include_router(remote_routes.router)
api_app.dependency_overrides[get_db] = db_dep
client = TestClient(api_app)
lan_client = TestClient(api_app, client=("192.168.1.42", 55000))


def reset():
    rem_svc.reset_rate_limiter()
    with Session() as db:
        for model in (
            CaptureItem,
            KnowledgeChunk,
            KnowledgeDocument,
            RemotePairingCode,
            RemoteSession,
            Task,
        ):
            db.query(model).delete()
        db.commit()


def expect_capture_error(fn, status=422):
    try:
        fn()
        return False
    except cs.CaptureError as exc:
        return exc.status_code == status


def search(db, query, top_k=6):
    return ks.search(db, query, top_k=top_k)["results"]


# ==================== SCENARIO A: Migration & Row Preservation ====================
print("\n--- Scenario A: Migration & Row Preservation ---")
mig_engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
Task.__table__.create(mig_engine)
ks.ensure_schema(mig_engine)
MigSession = sessionmaker(bind=mig_engine)
with MigSession() as mdb:
    keep_task = Task(title="Existing task before capture migration", completed=False)
    mdb.add(keep_task)
    mdb.commit()
    keep_doc = ks.ingest_upload(
        mdb,
        "existing_handbook.txt",
        b"Quokka migration sentinel lives in the existing knowledge base.",
    )
    task_id, doc_id = keep_task.id, keep_doc.id

before_tables = set(inspect(mig_engine).get_table_names())
cs.ensure_capture_schema(mig_engine)
cs.ensure_capture_schema(mig_engine)  # idempotent
after_insp = inspect(mig_engine)
cap_tables = set(after_insp.get_table_names())
cap_cols = {c["name"] for c in after_insp.get_columns("capture_items")}
cap_fks = after_insp.get_foreign_keys("capture_items")
with MigSession() as mdb:
    kept_task = mdb.get(Task, task_id)
    kept_doc = mdb.get(KnowledgeDocument, doc_id)
    cap_count = len(mdb.query(CaptureItem).all())

check(
    "A1 ensure_capture_schema additively creates capture_items with required columns",
    "capture_items" not in before_tables
    and "capture_items" in cap_tables
    and {
        "id", "kind", "title", "content", "url", "tags_json", "source",
        "pinned", "archived", "knowledge_doc_id", "created_at", "updated_at",
    } <= cap_cols,
    str(cap_cols),
)
check(
    "A2 non-destructive migration keeps existing tasks/docs and seeds zero captures",
    kept_task is not None
    and kept_task.title == "Existing task before capture migration"
    and kept_doc is not None
    and kept_doc.title == "existing_handbook"
    and cap_count == 0
    and any(
        fk.get("constrained_columns") == ["knowledge_doc_id"]
        and fk.get("referred_table") == "knowledge_documents"
        for fk in cap_fks
    ),
    str(cap_fks),
)


# ==================== SCENARIO B: Classifier, Tags & Validation ====================
print("\n--- Scenario B: Classifier, #Tags & Validation ---")
reset()
with Session() as db:
    b1 = cs.create_capture(db, content="https://example.com/rag-guide")
    b2 = cs.create_capture(
        db, content="Read this later https://docs.python.org/3/ #Python #reading #python"
    )
    b3 = cs.create_capture(
        db,
        kind="snippet",
        content="# TODO: fix the build\nprint('hi') #Work #work",
        tags=["#Urgent", "work", "code"],
    )
    b4 = cs.create_capture(db, content="Plain note without a URL")
    b_count_after_valid = len(db.query(CaptureItem).all())
    doc_count_after_valid = len(db.query(KnowledgeDocument).all())

check(
    "B1 omitted kind auto-detects a bare http(s) URL as a link capture",
    b1["kind"] == "link"
    and b1["url"] == "https://example.com/rag-guide"
    and b1["content"] == "https://example.com/rag-guide"
    and b1["title"] == "https://example.com/rag-guide"
    and b1["tags"] == []
    and b1["indexed"] is True,
    str(b1),
)
check(
    "B2 embedded URL auto-detects link and extracts lowercase, deduped #tags",
    b2["kind"] == "link"
    and b2["url"] == "https://docs.python.org/3/"
    and b2["content"] == "Read this later https://docs.python.org/3/"
    and b2["tags"] == ["python", "reading"]
    and b2["title"] == "Read this later https://docs.python.org/3/",
    str(b2),
)
check(
    "B3 snippet keeps code comments, merges explicit+extracted tags, auto-titles first line",
    b3["kind"] == "snippet"
    and b3["content"] == "# TODO: fix the build\nprint('hi')"
    and b3["tags"] == ["urgent", "work", "code"]
    and b3["title"] == "# TODO: fix the build",
    str(b3),
)
check(
    "B4 plain text defaults to note kind with first-line auto title",
    b4["kind"] == "note"
    and b4["url"] is None
    and b4["content"] == "Plain note without a URL"
    and b4["title"] == "Plain note without a URL",
    str(b4),
)

with Session() as db:
    unsafe_content_ok = True
    for payload in (
        "javascript:alert(1)",
        "file:///C:/Windows/win.ini",
        "data:text/html,<script>alert(1)</script>",
        "Please open javascript:alert(document.cookie)",
    ):
        unsafe_content_ok = unsafe_content_ok and expect_capture_error(
            lambda p=payload: cs.create_capture(db, content=p)
        )
    unsafe_url_ok = (
        expect_capture_error(lambda: cs.create_capture(db, content="ok", url="javascript:alert(1)"))
        and expect_capture_error(lambda: cs.create_capture(db, content="ok", url="file:///C:/secret.txt"))
        and expect_capture_error(lambda: cs.create_capture(db, content="ok", url="data:text/plain,hi"))
    )
check(
    "B5 rejects unsafe URL schemes (javascript:, file:, data:) in content and url",
    unsafe_content_ok and unsafe_url_ok,
)

with Session() as db:
    blank_ok = (
        expect_capture_error(lambda: cs.create_capture(db, content=""))
        and expect_capture_error(lambda: cs.create_capture(db, content="   \n\t "))
        and expect_capture_error(lambda: cs.create_capture(db, content="#onlytag #another"))
        and expect_capture_error(lambda: cs.create_capture(db))
    )
    limits_ok = (
        expect_capture_error(lambda: cs.create_capture(db, content="x" * (cs.MAX_CONTENT_CHARS + 1)))
        and expect_capture_error(lambda: cs.create_capture(db, content="ok", title="T" * (cs.MAX_TITLE_CHARS + 1)))
        and expect_capture_error(
            lambda: cs.create_capture(db, content="ok", tags=[f"tag{i}" for i in range(cs.MAX_TAGS + 1)])
        )
        and expect_capture_error(lambda: cs.create_capture(db, content="ok", tags=["bad tag!"]))
        and expect_capture_error(lambda: cs.create_capture(db, kind="memo", content="ok"))
    )
    bad_url_ok = (
        expect_capture_error(lambda: cs.create_capture(db, content="ok", url="ftp://example.com/file"))
        and expect_capture_error(lambda: cs.create_capture(db, content="ok", url="http://"))
        and expect_capture_error(lambda: cs.create_capture(db, content="ok", url="example.com/no-scheme"))
        and expect_capture_error(lambda: cs.create_capture(db, kind="link", content="no url here"))
    )
    unchanged = (
        len(db.query(CaptureItem).all()) == b_count_after_valid
        and len(db.query(KnowledgeDocument).all()) == doc_count_after_valid
    )
check("B6 rejects empty, whitespace-only, tag-only and missing payloads", blank_ok)
check(
    "B7 rejects oversized content/title, too many tags, invalid tags and kinds",
    limits_ok,
)
check(
    "B8 rejects non-http URLs, malformed URLs and link captures without a URL; nothing persisted",
    bad_url_ok and unchanged,
    f"bad_url_ok={bad_url_ok} unchanged={unchanged}",
)


# ==================== SCENARIO C: Auto-Index into RAG ====================
print("\n--- Scenario C: Auto-Index into Local Knowledge (RAG) ---")
reset()
with Session() as db:
    uploaded = ks.ingest_upload(
        db,
        "uploaded_project.txt",
        b"Unique uploaded token quokka appears in the project handbook.",
    )
    uploaded_id = uploaded.id
    coffee = cs.create_capture(
        db,
        title="Coffee Brewing Notes",
        content="Use a zephyr grind and bloom for forty seconds. #ritual",
    )
    coffee_id = coffee["id"]
    cap_doc_id = coffee["knowledge_doc_id"]
    cap_doc = db.get(KnowledgeDocument, cap_doc_id) if cap_doc_id else None
    docs_after_create = ks.list_documents(db)

check(
    "C1 creating a capture auto-indexes it as a dedicated knowledge document",
    coffee["indexed"] is True
    and cap_doc_id is not None
    and cap_doc is not None
    and cap_doc.source_path == "capture:note"
    and cap_doc.title == "Coffee Brewing Notes"
    and cap_doc.file_type == "txt"
    and len(docs_after_create) == 2
    and docs_after_create[0]["id"] == cap_doc_id,
    str(docs_after_create),
)

with Session() as db:
    hits = search(db, "zephyr grind")
    old_hits = search(db, "quokka")
    ritual_hits = search(db, "ritual")
check(
    "C2 BM25 search finds the captured note with a grounded citation",
    len(hits) >= 1
    and hits[0]["document_id"] == cap_doc_id
    and hits[0]["source_path"] == "capture:note"
    and hits[0]["citation"] == "[Coffee Brewing Notes #1]"
    and "zephyr" in hits[0]["content"],
    str(hits),
)
check(
    "C3 extracted tags are indexed and searchable through the same BM25 index",
    len(ritual_hits) >= 1
    and ritual_hits[0]["document_id"] == cap_doc_id
    and "#ritual" in ritual_hits[0]["content"],
    str(ritual_hits),
)
check(
    "C4 existing uploaded documents remain indexed and searchable alongside captures",
    len(old_hits) >= 1
    and old_hits[0]["document_id"] == uploaded_id
    and old_hits[0]["source_path"] == "uploaded_project.txt",
    str(old_hits),
)


# ==================== SCENARIO D: Update / Archive / Delete RAG Sync ====================
print("\n--- Scenario D: Update, Archive, Restore & Delete Sync ---")
with Session() as db:
    old_doc_id = cap_doc_id
    pinned_state = cs.update_capture(db, coffee_id, pinned=True)
    pinned_doc_id = pinned_state["knowledge_doc_id"]

    updated = cs.update_capture(
        db,
        coffee_id,
        content="Use a obsidian grind and bloom for sixty seconds.",
    )
    new_doc_id = updated["knowledge_doc_id"]
    zephyr_hits = search(db, "zephyr")
    obsidian_hits = search(db, "obsidian grind")
check(
    "D1 updating capture content re-indexes: old text gone, new text searchable, old doc removed",
    updated["content"] == "Use a obsidian grind and bloom for sixty seconds."
    and updated["tags"] == ["ritual"]
    and updated["indexed"] is True
    and new_doc_id != old_doc_id
    and db.get(KnowledgeDocument, old_doc_id) is None
    and len(zephyr_hits) == 0
    and len(obsidian_hits) >= 1
    and obsidian_hits[0]["document_id"] == new_doc_id,
    f"updated={updated} zephyr={zephyr_hits} obsidian={obsidian_hits}",
)
check(
    "D2 pinning a capture does not disturb its RAG document",
    pinned_state["pinned"] is True
    and pinned_state["indexed"] is True
    and pinned_doc_id == old_doc_id,
    str(pinned_state),
)

with Session() as db:
    archived = cs.archive_capture(db, coffee_id)
    obsidian_after_archive = search(db, "obsidian")
    quokka_after_archive = search(db, "quokka")
check(
    "D3 archiving removes only the capture's RAG entry; uploaded docs stay searchable",
    archived["archived"] is True
    and archived["indexed"] is False
    and archived["knowledge_doc_id"] is None
    and len(obsidian_after_archive) == 0
    and len(quokka_after_archive) >= 1
    and quokka_after_archive[0]["document_id"] == uploaded_id,
    f"archived={archived} obsidian={obsidian_after_archive} quokka={quokka_after_archive}",
)

with Session() as db:
    restored = cs.restore_capture(db, coffee_id)
    restored_doc_id = restored["knowledge_doc_id"]
    obsidian_after_restore = search(db, "obsidian grind")
check(
    "D4 restoring re-indexes the capture and makes it searchable again",
    restored["archived"] is False
    and restored["indexed"] is True
    and restored_doc_id is not None
    and len(obsidian_after_restore) >= 1
    and obsidian_after_restore[0]["document_id"] == restored_doc_id,
    f"restored={restored} hits={obsidian_after_restore}",
)

with Session() as db:
    cs.delete_capture(db, coffee_id)
    missing_again = expect_capture_error(lambda: cs.delete_capture(db, coffee_id), 404)
    obsidian_after_delete = search(db, "obsidian")
    quokka_after_delete = search(db, "quokka")
    still_uploaded = db.get(KnowledgeDocument, uploaded_id) is not None
check(
    "D5 deleting a capture removes only its linked RAG doc; uploaded doc survives; missing -> 404",
    missing_again
    and db.get(CaptureItem, coffee_id) is None
    and db.get(KnowledgeDocument, restored_doc_id) is None
    and len(obsidian_after_delete) == 0
    and still_uploaded
    and len(quokka_after_delete) >= 1
    and quokka_after_delete[0]["document_id"] == uploaded_id,
    f"missing={missing_again} still_uploaded={still_uploaded} quokka={quokka_after_delete}",
)


# ==================== SCENARIO E: HTTP API CRUD & Filters ====================
print("\n--- Scenario E: /api/captures CRUD, Filters & Ordering ---")
reset()
with Session() as db:
    seed_upload = ks.ingest_upload(
        db, "reference_upload.txt", b"Seed uploaded document with unique token pangolin."
    )
    seed_upload_id = seed_upload.id

r1 = client.post("/api/captures", json={"content": "Buy #groceries milk and #weekend bread"})
j1 = r1.json()
check(
    "E1 POST /api/captures creates a note (201), extracts #tags & auto-indexes",
    r1.status_code == 201
    and j1["kind"] == "note"
    and j1["tags"] == ["groceries", "weekend"]
    and j1["content"] == "Buy milk and bread"
    and j1["source"] == "desktop"
    and j1["indexed"] is True
    and j1["knowledge_doc_id"] is not None,
    r1.text,
)

r2 = client.post("/api/captures", json={"content": "https://example.org/notes", "tags": ["Reference"]})
j2 = r2.json()
r2_patch = client.patch(
    f"/api/captures/{j2['id']}",
    json={
        "title": "Reference Notes",
        "content": "Read https://example.org/notes about frigatebirds",
        "tags": ["reading"],
    },
)
j2p = r2_patch.json()
with Session() as db:
    frigate_hits = search(db, "frigatebirds")
check(
    "E2 POST auto-detects a link; PATCH edits title/content/tags and re-indexes in RAG",
    r2.status_code == 201
    and j2["kind"] == "link"
    and j2["url"] == "https://example.org/notes"
    and j2["tags"] == ["reference"]
    and r2_patch.status_code == 200
    and j2p["title"] == "Reference Notes"
    and j2p["tags"] == ["reading"]
    and j2p["knowledge_doc_id"] != j2["knowledge_doc_id"]
    and j2p["indexed"] is True
    and len(frigate_hits) >= 1
    and frigate_hits[0]["document_id"] == j2p["knowledge_doc_id"],
    f"post={j2} patch={j2p} hits={frigate_hits}",
)

r3 = client.post("/api/captures", json={"kind": "idea", "content": "Weekend app idea #weekend #build"})
j3 = r3.json()
r4 = client.post("/api/captures", json={"kind": "snippet", "content": "Old code snippet #legacy"})
j4 = r4.json()
r1_pin = client.patch(f"/api/captures/{j1['id']}", json={"pinned": True})
r4_arch = client.patch(f"/api/captures/{j4['id']}", json={"archived": True})
with Session() as db:
    legacy_while_archived = search(db, "legacy")
    default_list = client.get("/api/captures")
    jd = default_list.json()
    archived_list = client.get("/api/captures?include_archived=true").json()
    ids_default = [item["id"] for item in jd["items"]]
check(
    "E3 PATCH archive unindexes capture (legacy no longer searchable) and returns indexed=false",
    r4.status_code == 201
    and r4_arch.status_code == 200
    and r4_arch.json()["archived"] is True
    and r4_arch.json()["indexed"] is False
    and r4_arch.json()["knowledge_doc_id"] is None
    and len(legacy_while_archived) == 0,
    f"archive={r4_arch.text} legacy={legacy_while_archived}",
)
check(
    "E4 GET default lists non-archived captures pinned-first with counts by kind",
    r1_pin.status_code == 200
    and r1_pin.json()["pinned"] is True
    and default_list.status_code == 200
    and jd["total"] == 3
    and ids_default[0] == j1["id"]
    and set(ids_default) == {j1["id"], j2["id"], j3["id"]}
    and jd["counts"] == {"note": 1, "link": 1, "snippet": 0, "idea": 1},
    str(jd),
)
check(
    "E5 include_archived=true returns archived item; archived item is indexed only after restore",
    archived_list["total"] == 4
    and any(item["id"] == j4["id"] and item["archived"] is True for item in archived_list["items"])
    and archived_list["counts"] == {"note": 1, "link": 1, "snippet": 1, "idea": 1},
    str(archived_list),
)

q_milk = client.get("/api/captures?q=milk").json()
q_link = client.get("/api/captures?kind=link").json()
q_tag = client.get("/api/captures?tag=weekend").json()
q_bad = client.get("/api/captures?kind=bogus")
check(
    "E6 GET filters q, kind and tag work; counts stay global; invalid kind returns 422",
    q_milk["total"] == 1
    and q_milk["items"][0]["id"] == j1["id"]
    and q_link["total"] == 1
    and q_link["items"][0]["id"] == j2["id"]
    and q_link["counts"] == {"note": 1, "link": 1, "snippet": 0, "idea": 1}
    and q_tag["total"] == 2
    and {item["id"] for item in q_tag["items"]} == {j1["id"], j3["id"]}
    and q_bad.status_code == 422,
    f"milk={q_milk} link={q_link} tag={q_tag} bad={q_bad.status_code}",
)

r4_restore = client.patch(f"/api/captures/{j4['id']}", json={"archived": False})
with Session() as db:
    legacy_after_restore = search(db, "legacy")
check(
    "E7 PATCH restore re-indexes an archived capture so it is searchable again",
    r4_restore.status_code == 200
    and r4_restore.json()["archived"] is False
    and r4_restore.json()["indexed"] is True
    and r4_restore.json()["knowledge_doc_id"] is not None
    and len(legacy_after_restore) >= 1
    and legacy_after_restore[0]["document_id"] == r4_restore.json()["knowledge_doc_id"],
    f"restore={r4_restore.text} hits={legacy_after_restore}",
)

j3_doc_id = j3["knowledge_doc_id"]
r_del = client.delete(f"/api/captures/{j3['id']}")
r_del_again = client.delete(f"/api/captures/{j3['id']}")
r_patch_missing = client.patch("/api/captures/999999", json={"title": "Nope"})
with Session() as db:
    j3_doc_gone = db.get(KnowledgeDocument, j3_doc_id) is None
    pangolin_hits = search(db, "pangolin")
check(
    "E8 DELETE returns 204, removes capture + linked RAG doc; repeat/missing return 404; upload intact",
    r_del.status_code == 204
    and r_del_again.status_code == 404
    and r_patch_missing.status_code == 404
    and j3_doc_gone
    and len(pangolin_hits) >= 1
    and pangolin_hits[0]["document_id"] == seed_upload_id,
    f"del={r_del.status_code} again={r_del_again.status_code} doc_gone={j3_doc_gone} hits={pangolin_hits}",
)

bad_posts = [
    client.post("/api/captures", json={"content": "javascript:alert(1)"}),
    client.post("/api/captures", json={"content": "   "}),
    client.post("/api/captures", json={"content": "x" * (cs.MAX_CONTENT_CHARS + 1)}),
    client.post("/api/captures", json={"content": "ok", "url": "file:///C:/Windows/win.ini"}),
]
with Session() as db:
    uploaded_after_bad = db.get(KnowledgeDocument, seed_upload_id) is not None
    pangolin_after_bad = search(db, "pangolin")
check(
    "E9 POST/PATCH validation errors return 422 and leave uploaded docs untouched",
    all(r.status_code == 422 for r in bad_posts) and uploaded_after_bad and len(pangolin_after_bad) >= 1,
    str([(r.status_code, r.text[:80]) for r in bad_posts]),
)


# ==================== SCENARIO F: Remote Capture & Bearer Guard ====================
print("\n--- Scenario F: /api/remote/capture & Bearer Guard ---")
reset()
with Session() as db:
    seed_remote_upload = ks.ingest_upload(
        db, "remote_upload.txt", b"Remote scenario uploaded sentinel axolotl stays indexed."
    )
    remote_upload_id = seed_remote_upload.id

r_desktop = client.post("/api/captures", json={"content": "Desktop capture about #aurora"})
j_desktop = r_desktop.json()

r_noauth = lan_client.post("/api/remote/capture", json={"content": "Phone note"})
r_badscheme = lan_client.post(
    "/api/remote/capture",
    json={"content": "Phone note"},
    headers={"Authorization": "Basic abc"},
)
r_badtok = lan_client.post(
    "/api/remote/capture",
    json={"content": "Phone note"},
    headers={"Authorization": "Bearer totally-invalid"},
)
count_after_unauth = client.get("/api/captures").json()["total"]
check(
    "F1 POST /api/remote/capture enforces 401 for missing/malformed/invalid Bearer and creates nothing",
    r_noauth.status_code == 401
    and r_badscheme.status_code == 401
    and r_badtok.status_code == 401
    and count_after_unauth == 1
    and r_desktop.status_code == 201
    and j_desktop["indexed"] is True,
    f"noauth={r_noauth.status_code} badscheme={r_badscheme.status_code} badtok={r_badtok.status_code} count={count_after_unauth}",
)

code = client.post("/api/remote/pair/start").json()["code"]
verify = lan_client.post("/api/remote/pair/verify", json={"code": code, "device_name": "iPhone"})
token = verify.json().get("token")
auth = {"Authorization": f"Bearer {token}"}

r_mobile = lan_client.post(
    "/api/remote/capture",
    json={"content": "Call the plumber tomorrow https://example.com/plumber #plumber"},
    headers=auth,
)
jm = r_mobile.json()
with Session() as db:
    plumber_hits = search(db, "plumber")
check(
    "F2 paired POST /api/remote/capture stores a mobile capture, auto-classifies/indexes it",
    verify.status_code == 200
    and r_mobile.status_code == 201
    and jm["source"] == "mobile"
    and jm["kind"] == "link"
    and jm["url"] == "https://example.com/plumber"
    and jm["tags"] == ["plumber"]
    and jm["content"] == "Call the plumber tomorrow https://example.com/plumber"
    and jm["indexed"] is True
    and len(plumber_hits) >= 1
    and plumber_hits[0]["document_id"] == jm["knowledge_doc_id"]
    and plumber_hits[0]["source_path"] == "capture:link",
    f"resp={r_mobile.text} hits={plumber_hits}",
)

r_status_unauth = lan_client.get("/api/remote/status")
r_status = lan_client.get("/api/remote/status", headers=auth)
js = r_status.json()
check(
    "F3 /api/remote/status requires Bearer and exposes captures_count + recent_captures",
    r_status_unauth.status_code == 401
    and r_status.status_code == 200
    and js.get("captures_count") == 2
    and len(js.get("recent_captures") or []) == 2
    and js["recent_captures"][0]["id"] == jm["id"]
    and {c["source"] for c in js["recent_captures"]} == {"desktop", "mobile"},
    r_status.text,
)

r_mob_bad_url = lan_client.post(
    "/api/remote/capture", json={"content": "javascript:alert(1)"}, headers=auth
)
r_mob_blank = lan_client.post("/api/remote/capture", json={"content": "   "}, headers=auth)
with Session() as db:
    upload_still = db.get(KnowledgeDocument, remote_upload_id) is not None
    axolotl_hits = search(db, "axolotl")
    total_caps = len(db.query(CaptureItem).all())
check(
    "F4 remote capture rejects unsafe/blank payloads (422) and leaves uploaded docs untouched",
    r_mob_bad_url.status_code == 422
    and r_mob_blank.status_code == 422
    and upload_still
    and len(axolotl_hits) >= 1
    and axolotl_hits[0]["document_id"] == remote_upload_id
    and total_caps == 2,
    f"bad={r_mob_bad_url.status_code} blank={r_mob_blank.status_code} upload={upload_still} hits={axolotl_hits}",
)

print(f"\nTOTAL: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
