"""Offline test for Phase 6 Step 4: Smart File Auto-Organizer (Dry-Run + Undo).

No internet, no Groq key, no real Downloads/Desktop/Documents or repo files are touched.
Every filesystem check runs inside `tempfile.TemporaryDirectory()`; SQLite is in-memory.

Scenarios:
    A  non-destructive migration + existing-row preservation
    B  extension classification, skip rules (in-progress/hidden/subfolder/ignore/min-age), read-only preview
    C  protected locations, traversal, symlink/reparse rejection, safe presets
    D  apply (confirm semantics live in API), collisions, per-file errors, undo & occupied src_path
    E  /api/organizer/* rules CRUD, preview, runs, apply/undo validation

Run from the backend folder:  python tests/check_ai_step13.py
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401  (registers every table)
from app.database import Base, get_db
from app.models.organizer import OrganizerMove, OrganizerRule, OrganizerRun
from app.models.task import Task
from app.routes import organizer as org_routes
from app.services import organizer_service as svc

failed = 0


def check(name, cond, extra=""):
    global failed
    failed += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"   [{extra}]" if (extra and not cond) else ""))


# ---------- in-memory DB ----------
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(engine)
Session = sessionmaker(bind=engine)


def db_dep():
    db = Session()
    try:
        yield db
    finally:
        db.close()


api = FastAPI()
api.include_router(org_routes.router)
api.dependency_overrides[get_db] = db_dep
client = TestClient(api)


def reset():
    with Session() as db:
        for model in (OrganizerMove, OrganizerRun, OrganizerRule, Task):
            db.query(model).delete()
        db.commit()


def expect_error(fn, status=422, contains=""):
    try:
        fn()
    except svc.OrganizerError as exc:
        return exc.status_code == status and contains.lower() in str(exc).lower()
    return False


def make_file(folder: Path, name: str, content: bytes = b"sample", age_hours: float = 5.0) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if age_hours is not None:
        stamp = time.time() - age_hours * 3600
        os.utime(path, (stamp, stamp))
    return path


def names_with_status(detail_or_run, status):
    moves = detail_or_run["moves"] if isinstance(detail_or_run, dict) else detail_or_run.moves
    return sorted(Path(m["src_path"] if isinstance(m, dict) else m.src_path).name
                  for m in moves if (m["status"] if isinstance(m, dict) else m.status) == status)


# ============================================================
# Scenario A — non-destructive migration + row preservation
# ============================================================
old2 = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
with old2.begin() as conn:
    conn.execute(text("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title VARCHAR(200))"))
    conn.execute(text("INSERT INTO tasks (id, title) VALUES (1, 'keep me')"))
svc.ensure_organizer_schema(old2)
svc.ensure_organizer_schema(old2)  # idempotent
insp = inspect(old2)
rule_cols = {c["name"] for c in insp.get_columns("organizer_rules")}
run_cols = {c["name"] for c in insp.get_columns("organizer_runs")}
move_cols = {c["name"] for c in insp.get_columns("organizer_moves")}
run_fks = insp.get_foreign_keys("organizer_runs")
move_fks = insp.get_foreign_keys("organizer_moves")
rule_fk_ok = any(
    fk["constrained_columns"] == ["rule_id"] and fk["referred_table"] == "organizer_rules"
    and str((fk.get("options") or {}).get("ondelete", "")).upper() == "SET NULL"
    for fk in run_fks
)
move_fk_ok = any(
    fk["constrained_columns"] == ["run_id"] and fk["referred_table"] == "organizer_runs"
    and str((fk.get("options") or {}).get("ondelete", "")).upper() == "CASCADE"
    for fk in move_fks
)
with old2.connect() as conn:
    task_kept = conn.execute(text("SELECT title FROM tasks WHERE id = 1")).scalar_one() == "keep me"
check("A1 ensure_organizer_schema creates all 3 tables non-destructively with exact columns and FK actions",
      {"organizer_rules", "organizer_runs", "organizer_moves"} <= set(insp.get_table_names()) and
      rule_cols == {"id", "name", "source_dir", "category_map_json", "ignore_patterns_json",
                    "min_age_hours", "enabled", "last_run_at", "created_at", "updated_at"} and
      run_cols == {"id", "rule_id", "source_dir", "status", "planned_count", "moved_count",
                   "skipped_count", "error_count", "created_at", "reverted_at"} and
      move_cols == {"id", "run_id", "src_path", "dst_path", "category", "size_bytes", "status",
                    "error_message"} and
      rule_fk_ok and move_fk_ok and task_kept,
      (sorted(rule_cols), sorted(run_cols), sorted(move_cols), run_fks, move_fks, task_kept))

# rules default to disabled and startup never creates/moves files
reset()
with Session() as db:
    cols_defaults = OrganizerRule.__table__.c.enabled.default.arg is False
    no_rules_or_runs = db.scalars(select(OrganizerRule)).all() == [] and db.scalars(select(OrganizerRun)).all() == []
check("A2 migration seeds nothing and rules default to enabled=false (no auto-move on startup)",
      cols_defaults and no_rules_or_runs, (cols_defaults, no_rules_or_runs))

# ============================================================
# Scenario B — classification, skip rules, read-only preview
# ============================================================
expected_classes = {
    "photo.HEIC": "Images",
    "report.DOCX": "Documents",
    "budget.xlsx": "Spreadsheets",
    "deck.pptx": "Presentations",
    "clip.mov": "Videos",
    "song.flac": "Audio",
    "bundle.7z": "Archives",
    "setup.msi": "Installers",
    "main.py": "Code",
    "mystery.xyz": "Others",
    "README": "Others",
}
classified = {name: svc.classify_extension(name) for name in expected_classes}
custom_map = {"Notes": ["txt", "md"], "Images": ["png", "jpg"]}
custom_classes = {
    "a.TXT": svc.classify_extension("a.TXT", custom_map),
    "b.png": svc.classify_extension("b.png", custom_map),
    "c.pdf": svc.classify_extension("c.pdf", custom_map),
}
check("B1 default + editable category map classify every supported category with Others fallback",
      classified == expected_classes and set(svc.DEFAULT_CATEGORY_MAP) ==
      {"Images", "Documents", "Spreadsheets", "Presentations", "Videos", "Audio", "Archives",
       "Installers", "Code"} and
      custom_classes == {"a.TXT": "Notes", "b.png": "Images", "c.pdf": "Others"} and
      expect_error(lambda: svc.normalize_category_map({"../bad": ["txt"]}), 422, "Invalid category") and
      expect_error(lambda: svc.normalize_category_map({"Docs": ["t/xt"]}), 422, "Invalid extension"),
      (classified, custom_classes))

reset()
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    keep = [
        make_file(folder, "photo.png", b"png"),
        make_file(folder, "notes.txt", b"txt"),
        make_file(folder, "clip.mp4", b"mp4"),
        make_file(folder, "mystery.bin", b"bin"),
    ]
    make_file(folder, "movie.mp4.crdownload", b"partial")
    make_file(folder, "archive.zip.part", b"partial")
    make_file(folder, "draft.tmp", b"tmp")
    make_file(folder, ".hidden.txt", b"hidden")
    make_file(folder, "Thumbs.db", b"system")
    make_file(folder, "old.log", b"log")
    make_file(folder, "fresh.txt", b"fresh", age_hours=None)
    make_file(folder / "Project", "inside.txt", b"inside")
    hidden_attr_ok = True
    if os.name == "nt":
        import ctypes
        attr_file = make_file(folder, "attr_hidden.txt", b"attr")
        hidden_attr_ok = bool(ctypes.windll.kernel32.SetFileAttributesW(str(attr_file), 0x2))

    before_children = sorted(p.name for p in folder.iterdir())
    before_stats = {p.name: p.stat().st_mtime_ns for p in folder.iterdir() if p.is_file()}

    with Session() as db:
        run = svc.create_preview_run(db, str(folder), ignore_patterns=["*.log"], min_age_hours=1)
        run_id = run.id
        detail = svc.run_detail_view(run)
        planned_names = names_with_status(detail, "planned")
        skipped_names = names_with_status(detail, "skipped")
        reasons = {Path(m["src_path"]).name: m["error_message"] for m in detail["moves"] if m["status"] == "skipped"}
        planned_cats = {Path(m["src_path"]).name: m["category"] for m in detail["moves"] if m["status"] == "planned"}
        planned_dsts = {Path(m["src_path"]).name: Path(m["dst_path"]).parent.name for m in detail["moves"]
                        if m["status"] == "planned"}
    after_children = sorted(p.name for p in folder.iterdir())
    after_stats = {p.name: p.stat().st_mtime_ns for p in folder.iterdir() if p.is_file()}
    check("B2 in-progress downloads, hidden/system files, subfolders, ignore globs and fresh files are skipped",
          planned_names == ["clip.mp4", "mystery.bin", "notes.txt", "photo.png"] and
          skipped_names == sorted(["movie.mp4.crdownload", "archive.zip.part", "draft.tmp", ".hidden.txt",
                                   "Thumbs.db", "old.log", "fresh.txt", "Project", "attr_hidden.txt"]) and
          "in-progress" in reasons["movie.mp4.crdownload"] and
          "in-progress" in reasons["archive.zip.part"] and "in-progress" in reasons["draft.tmp"] and
          "hidden" in reasons[".hidden.txt"] and "hidden" in reasons["Thumbs.db"] and
          "hidden" in reasons["attr_hidden.txt"] and
          "subfolder" in reasons["Project"] and "ignore" in reasons["old.log"] and
          "min age" in reasons["fresh.txt"] and hidden_attr_ok and
          detail["planned_count"] == 4 and detail["skipped_count"] == 9 and
          planned_cats == {"photo.png": "Images", "notes.txt": "Documents", "clip.mp4": "Videos",
                           "mystery.bin": "Others"} and
          planned_dsts == {"photo.png": "Images", "notes.txt": "Documents", "clip.mp4": "Videos",
                           "mystery.bin": "Others"} and
          detail["category_breakdown"] == {"Images": 1, "Documents": 1, "Videos": 1, "Others": 1} and
          (folder / "Project" / "inside.txt").read_bytes() == b"inside",
          (planned_names, skipped_names, reasons, planned_cats, planned_dsts, hidden_attr_ok))
    check("B3 preview is strictly read-only: no folders created, no file moved or modified",
          before_children == after_children == sorted(p.name for p in folder.iterdir()) and
          before_stats == after_stats and
          all(p.exists() for p in keep) and not (folder / "Images").exists() and
          not (folder / "Documents").exists() and not (folder / "Videos").exists() and
          not (folder / "Others").exists(),
          (before_children, after_children))
    with Session() as db:
        stored = db.get(OrganizerRun, run_id)
        stored_ok = stored is not None and stored.status == "preview" and stored.moved_count == 0 and \
            stored.reverted_at is None and len(stored.moves) == 13
        stored_moves = db.scalars(select(OrganizerMove).where(OrganizerMove.run_id == run_id)).all()
        statuses_ok = sorted(m.status for m in stored_moves) == ["planned"] * 4 + ["skipped"] * 9
    check("B4 preview persists one run (status=preview) + planned/skipped move rows only",
          stored_ok and statuses_ok, (stored_ok, statuses_ok))

    # custom category map is honoured on a preview
    reset()
    with tempfile.TemporaryDirectory() as tmp2:
        folder2 = Path(tmp2)
        make_file(folder2, "a.txt", b"a")
        make_file(folder2, "b.png", b"b")
        make_file(folder2, "c.pdf", b"c")
        with Session() as db:
            custom_run = svc.create_preview_run(
                db, str(folder2), category_map={"Text": ["txt"], "Others": []}, ignore_patterns=["*.pdf"]
            )
            custom_detail = svc.run_detail_view(custom_run)
        custom_dst = {Path(m["src_path"]).name: (m["category"], Path(m["dst_path"]).parent.name)
                      for m in custom_detail["moves"] if m["status"] == "planned"}
        custom_skipped = names_with_status(custom_detail, "skipped")
    check("B5 custom category_map and ignore_patterns override the defaults for a preview",
          custom_dst == {"a.txt": ("Text", "Text"), "b.png": ("Others", "Others")} and
          custom_skipped == ["c.pdf"] and not (folder2 / "Text").exists(),
          (custom_dst, custom_skipped))

# ============================================================
# Scenario C — protected locations, traversal, symlink, presets
# ============================================================
repo_root = Path(svc.__file__).resolve().parents[2]
defaults = svc.get_defaults()
with tempfile.TemporaryDirectory() as tmp3:
    tmp_path = Path(tmp3)
    not_dir = make_file(tmp_path, "file.txt", b"x")
    traversal = str(tmp_path / "sub" / ".." / "x")
    checks_protected = {
        "windows": expect_error(lambda: svc.validate_source_dir(r"C:\Windows"), 422, "protected"),
        "windows_sub": expect_error(lambda: svc.validate_source_dir(r"C:\Windows\System32"), 422, "protected"),
        "program_files": expect_error(lambda: svc.validate_source_dir(r"C:\Program Files"), 422, "protected"),
        "program_files_x86": expect_error(lambda: svc.validate_source_dir(r"C:\Program Files (x86)"), 422, "protected"),
        "drive_root": expect_error(lambda: svc.validate_source_dir("C:\\"), 422, "drive roots"),
        "other_drive_root": expect_error(lambda: svc.validate_source_dir("D:\\"), 422, "drive roots"),
        "repo": expect_error(lambda: svc.validate_source_dir(str(repo_root)), 422, "protected"),
        "repo_sub": expect_error(lambda: svc.validate_source_dir(str(repo_root / "backend")), 422, "protected"),
        "traversal": expect_error(lambda: svc.validate_source_dir(traversal), 422, "traversal"),
        "relative": expect_error(lambda: svc.validate_source_dir("Downloads"), 422, "absolute"),
        "missing": expect_error(lambda: svc.validate_source_dir(str(tmp_path / "missing")), 422, "does not exist"),
        "file": expect_error(lambda: svc.validate_source_dir(str(not_dir)), 422, "not a folder"),
    }
    saved = svc._is_symlink_or_reparse
    try:
        svc._is_symlink_or_reparse = lambda p: True
        symlink_rejected = expect_error(lambda: svc.validate_source_dir(str(tmp_path)), 422, "Symbolic links")
    finally:
        svc._is_symlink_or_reparse = saved
    r_protected = client.post("/api/organizer/preview", json={"source_dir": r"C:\Windows"})
    r_traversal = client.post("/api/organizer/preview", json={"source_dir": traversal})
    check("C1 protected system/repo locations, drive roots, traversal, relative/missing/file and symlinks rejected",
          all(checks_protected.values()) and symlink_rejected and
          r_protected.status_code == 422 and r_traversal.status_code == 422 and
          svc.validate_source_dir(str(tmp_path)) == tmp_path.resolve(),
          (checks_protected, symlink_rejected, r_protected.status_code, r_protected.text,
           r_traversal.status_code, r_traversal.text))

home = Path.home()
check("C2 defaults detect Downloads/Desktop from the current user home and expose the default map",
      defaults["presets"] == {"downloads": str(home / "Downloads"), "desktop": str(home / "Desktop")} and
      set(defaults["category_map"]) == {"Images", "Documents", "Spreadsheets", "Presentations", "Videos",
                                        "Audio", "Archives", "Installers", "Code"} and
      defaults["min_age_hours"] == 0 and
      {"Images", "Documents", "Spreadsheets", "Presentations", "Videos", "Audio", "Archives",
       "Installers", "Code", "Others"} <= set(defaults["category_map"]) | {"Others"} and
      svc.get_default_paths() == defaults["presets"],
      (defaults.get("presets"), defaults.get("category_map")))

# ============================================================
# Scenario D — apply, collisions, per-file errors, undo
# ============================================================
reset()
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    make_file(folder / "Images", "photo.jpg", b"existing photo")  # collision target already on disk
    src_photo = make_file(folder, "photo.jpg", b"new photo")
    src_song = make_file(folder, "song.mp3", b"new song")
    with Session() as db:
        run = svc.create_preview_run(db, str(folder))
        planned = {Path(m.src_path).name: m for m in run.moves if m.status == "planned"}
        photo_dst = planned["photo.jpg"].dst_path
        song_dst = planned["song.mp3"].dst_path
        preview_ok = (Path(photo_dst).name == "photo (1).jpg" and
                      Path(photo_dst).parent == folder.resolve() / "Images" and
                      Path(song_dst) == folder.resolve() / "Audio" / "song.mp3" and
                      src_photo.exists() and src_song.exists())
        run_moves = list(run.moves)
        applied = svc.apply_preview_run(db, run.id)
        apply_ok = (
            applied.status == "applied" and applied.moved_count == 2 and applied.error_count == 0 and
            sorted(m.status for m in applied.moves) == ["moved", "moved", "skipped"] and
            not src_photo.exists() and not src_song.exists() and
            Path(photo_dst).read_bytes() == b"new photo" and
            Path(song_dst).read_bytes() == b"new song" and
            (folder / "Images" / "photo.jpg").read_bytes() == b"existing photo"
        )
        apply_twice = expect_error(lambda: svc.apply_preview_run(db, run.id), 409, "preview")
        undone = svc.undo_run(db, run.id)
        undo_ok = (
            undone.status == "reverted" and undone.reverted_at is not None and
            undone.error_count == 0 and
            sorted(m.status for m in undone.moves) == ["reverted", "reverted", "skipped"] and
            src_photo.read_bytes() == b"new photo" and src_song.read_bytes() == b"new song" and
            not Path(photo_dst).exists() and not Path(song_dst).exists() and
            (folder / "Images" / "photo.jpg").read_bytes() == b"existing photo"
        )
        undo_twice = expect_error(lambda: svc.undo_run(db, run.id), 409, "applied")
    check("D1 preview collision picks 'photo (1).jpg'; apply moves without overwriting; undo restores everything",
          preview_ok and apply_ok and apply_twice and undo_ok and undo_twice,
          (preview_ok, apply_ok, apply_twice, undo_ok, undo_twice))

reset()
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    a = make_file(folder, "a.txt", b"alpha")
    b = make_file(folder, "b.pdf", b"beta")
    with Session() as db:
        run = svc.create_preview_run(db, str(folder))
        applied = svc.apply_preview_run(db, run.id)
        apply_status, apply_moved, apply_errors = applied.status, applied.moved_count, applied.error_count
        blocker = folder / "a.txt"
        blocker.write_bytes(b"new occupant")
        partial = svc.undo_run(db, run.id)
        by_name = {Path(m.src_path).name: m for m in partial.moves}
        check("D2 undo refuses to overwrite an occupied src_path, restores the rest and marks partial_error",
              apply_status == "applied" and apply_moved == 2 and apply_errors == 0 and
              partial.status == "partial_error" and
              partial.error_count == 1 and partial.reverted_at is not None and
              by_name["a.txt"].status == "error" and "already exists" in (by_name["a.txt"].error_message or "") and
              by_name["b.pdf"].status == "reverted" and
              blocker.read_bytes() == b"new occupant" and b.read_bytes() == b"beta" and
              not (folder / "Documents" / "b.pdf").exists() and
              (folder / "Documents" / "a.txt").read_bytes() == b"alpha",
              (apply_status, apply_moved, apply_errors, partial.status, partial.error_count,
               [(m.src_path, m.status, m.error_message) for m in partial.moves],
               (folder / "Documents" / "a.txt").exists()))

reset()
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    keep_file = make_file(folder, "keep.txt", b"keep")
    gone_file = make_file(folder, "gone.txt", b"gone")
    with Session() as db:
        run = svc.create_preview_run(db, str(folder))
        gone_file.unlink()  # disappears between preview and apply
        applied = svc.apply_preview_run(db, run.id)
        by_name = {Path(m.src_path).name: m for m in applied.moves}
        apply_partial_ok = (
            applied.status == "partial_error" and applied.moved_count == 1 and applied.error_count == 1 and
            by_name["keep.txt"].status == "moved" and by_name["gone.txt"].status == "error" and
            "no longer exists" in (by_name["gone.txt"].error_message or "").lower() and
            (folder / "Documents" / "keep.txt").read_bytes() == b"keep" and not keep_file.exists()
        )
        undone = svc.undo_run(db, run.id)
        reverted_moves = [m for m in undone.moves if m.status == "reverted"]
        undo_partial_ok = (
            undone.reverted_at is not None and undone.status == "partial_error" and
            undone.error_count == 1 and len(reverted_moves) == 1 and
            Path(reverted_moves[0].src_path) == (folder / "keep.txt").resolve() and
            keep_file.read_bytes() == b"keep" and
            not (folder / "Documents" / "keep.txt").exists()
        )
    check("D3 apply handles a missing source per-file (partial_error), moves the rest and undo reverts what moved",
          apply_partial_ok and undo_partial_ok,
          (apply_partial_ok, undo_partial_ok,
           [(m.src_path, m.status, m.error_message) for m in undone.moves],
           str(keep_file), undone.status, undone.error_count, undone.reverted_at,
           keep_file.exists(), (folder / "Documents" / "keep.txt").exists()))

reset()
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    late = make_file(folder, "late.txt", b"late content")
    with Session() as db:
        run = svc.create_preview_run(db, str(folder))
        planned_dst = Path(run.moves[0].dst_path)
        (folder / "Documents").mkdir()
        (folder / "Documents" / "late.txt").write_bytes(b"appeared after preview")
        applied = svc.apply_preview_run(db, run.id)
        move = applied.moves[0]
        ok = (
            applied.status == "applied" and applied.moved_count == 1 and
            Path(move.dst_path).name == "late (1).txt" and
            Path(move.dst_path).read_bytes() == b"late content" and
            (folder / "Documents" / "late.txt").read_bytes() == b"appeared after preview" and
            not late.exists() and planned_dst.name == "late.txt"
        )
    check("D4 a destination file created after the preview is never overwritten (fresh numeric suffix)",
          ok, (applied.status, move.dst_path, move.status, move.error_message))

# ============================================================
# Scenario E — /api/organizer/* CRUD + preview/apply/undo validation
# ============================================================
reset()
r_defaults = client.get("/api/organizer/defaults")
d_body = r_defaults.json() if r_defaults.status_code == 200 else {}
check("E1 GET /defaults returns preset paths, default category map and limits",
      r_defaults.status_code == 200 and
      set(d_body.get("presets", {})) == {"downloads", "desktop"} and
      {"Images", "Documents", "Spreadsheets", "Presentations", "Videos", "Audio", "Archives",
       "Installers", "Code"} <= set(d_body.get("category_map", {})) and
      d_body.get("min_age_hours") == 0 and ".crdownload" in d_body.get("in_progress_extensions", []),
      (r_defaults.status_code, r_defaults.text))

with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    make_file(folder, "photo.jpg", b"jpg")
    make_file(folder, "report.pdf", b"pdf")

    r_empty = client.get("/api/organizer/rules")
    r_create = client.post("/api/organizer/rules", json={
        "name": "  My   Downloads  ",
        "source_dir": str(folder),
        "category_map": {"Pictures": ["jpg"], "Docs": ["pdf"]},
        "ignore_patterns": ["*.log"],
        "min_age_hours": 2,
        "enabled": True,
    })
    rule_body = r_create.json() if r_create.status_code == 201 else {}
    rule_id = rule_body.get("id")
    r_list = client.get("/api/organizer/rules")
    create_ok = (
        r_empty.status_code == 200 and r_empty.json() == [] and r_create.status_code == 201 and
        rule_body.get("name") == "My Downloads" and
        rule_body.get("source_dir") == str(folder.resolve()) and
        rule_body.get("category_map") == {"Pictures": ["jpg"], "Docs": ["pdf"], "Others": []} and
        rule_body.get("ignore_patterns") == ["*.log"] and rule_body.get("min_age_hours") == 2 and
        rule_body.get("enabled") is True and rule_body.get("last_run_at") is None and
        r_list.status_code == 200 and len(r_list.json()) == 1
    )
    r_patch = client.patch(f"/api/organizer/rules/{rule_id}", json={
        "name": "Renamed", "ignore_patterns": ["*.tmp"], "min_age_hours": 0, "enabled": False,
        "category_map": None,
    })
    patch_body = r_patch.json() if r_patch.status_code == 200 else {}
    patch_ok = (
        r_patch.status_code == 200 and patch_body.get("name") == "Renamed" and
        patch_body.get("ignore_patterns") == ["*.tmp"] and patch_body.get("min_age_hours") == 0 and
        patch_body.get("enabled") is False and patch_body.get("category_map") == {}
    )
    bad_path = client.post("/api/organizer/rules", json={"name": "Bad", "source_dir": r"C:\Windows"})
    bad_traversal = client.post("/api/organizer/rules", json={"name": "Bad", "source_dir": str(folder) + "\\..\\x"})
    bad_name = client.post("/api/organizer/rules", json={"name": "   ", "source_dir": str(folder)})
    extra = client.post("/api/organizer/rules", json={"name": "X", "source_dir": str(folder), "bogus": 1})
    bad_map = client.post("/api/organizer/rules", json={
        "name": "Bad map", "source_dir": str(folder), "category_map": {"../escape": ["txt"]}})
    missing_field = client.post("/api/organizer/rules", json={"name": "No folder"})
    unknown_patch = client.patch("/api/organizer/rules/9999", json={"name": "Ghost"})
    unknown_delete = client.delete("/api/organizer/rules/9999")
    check("E2 rules CRUD: create/list/patch validated; protected paths, traversal, bad names/maps and extras rejected",
          create_ok and patch_ok and
          bad_path.status_code == 422 and "protected" in bad_path.text.lower() and
          bad_traversal.status_code == 422 and "traversal" in bad_traversal.text.lower() and
          bad_name.status_code == 422 and extra.status_code == 422 and bad_map.status_code == 422 and
          missing_field.status_code == 422 and unknown_patch.status_code == 404 and unknown_delete.status_code == 404,
          (create_ok, patch_ok, bad_path.status_code, bad_path.text, bad_traversal.status_code,
           bad_name.status_code, extra.status_code, bad_map.status_code, bad_map.text,
           missing_field.status_code, unknown_patch.status_code, unknown_delete.status_code))

    # Preview using the saved rule (enabled=false is fine; rules never auto-run)
    r_prev_rule = client.post("/api/organizer/preview", json={"rule_id": rule_id})
    prev_rule = r_prev_rule.json() if r_prev_rule.status_code == 200 else {}
    prev_ok = (
        r_prev_rule.status_code == 200 and prev_rule.get("rule_id") == rule_id and
        prev_rule.get("status") == "preview" and prev_rule.get("planned_count") == 2 and
        prev_rule.get("category_breakdown") == {"Images": 1, "Documents": 1} and
        {Path(m["src_path"]).name: m["status"] for m in prev_rule.get("moves", [])} ==
        {"photo.jpg": "planned", "report.pdf": "planned"} and
        (folder / "photo.jpg").exists() and (folder / "report.pdf").exists()
    )
    check("E3 POST /preview with rule_id plans from the rule's folder and creates no folders",
          prev_ok and not (folder / "Images").exists() and not (folder / "Documents").exists(),
          (r_prev_rule.status_code, r_prev_rule.text, (folder / "Images").exists()))

    run_id = prev_rule.get("id")
    no_body = client.post(f"/api/organizer/runs/{run_id}/apply")
    confirm_false = client.post(f"/api/organizer/runs/{run_id}/apply", json={"confirm": False})
    confirm_empty = client.post(f"/api/organizer/runs/{run_id}/apply", json={})
    confirm_string = client.post(f"/api/organizer/runs/{run_id}/apply", json={"confirm": "true"})
    still_preview = client.get(f"/api/organizer/runs/{run_id}").json()
    check("E4 apply requires explicit confirm=true (400 for missing/false/empty; non-bool 422) and moves nothing",
          no_body.status_code == 400 and confirm_false.status_code == 400 and
          confirm_empty.status_code == 400 and confirm_string.status_code == 422 and
          still_preview.get("status") == "preview" and
          (folder / "photo.jpg").exists() and (folder / "report.pdf").exists() and
          not (folder / "Images").exists(),
          (no_body.status_code, no_body.text, confirm_false.status_code, confirm_empty.status_code,
           confirm_string.status_code, still_preview.get("status")))

    r_apply = client.post(f"/api/organizer/runs/{run_id}/apply", json={"confirm": True})
    applied_body = r_apply.json() if r_apply.status_code == 200 else {}
    r_rules_after = client.get("/api/organizer/rules").json()
    rule_after = next((r for r in r_rules_after if r["id"] == rule_id), {})
    apply_ok = (
        r_apply.status_code == 200 and applied_body.get("status") == "applied" and
        applied_body.get("moved_count") == 2 and applied_body.get("error_count") == 0 and
        {Path(m["src_path"]).name: (m["status"], Path(m["dst_path"]).parent.name)
         for m in applied_body.get("moves", [])} ==
        {"photo.jpg": ("moved", "Images"), "report.pdf": ("moved", "Documents")} and
        (folder / "Images" / "photo.jpg").read_bytes() == b"jpg" and
        (folder / "Documents" / "report.pdf").read_bytes() == b"pdf" and
        not (folder / "photo.jpg").exists() and rule_after.get("last_run_at") is not None
    )
    check("E5 apply with confirm=true moves files per preview and updates the linked rule's last_run_at",
          apply_ok, (r_apply.status_code, r_apply.text, rule_after))

    r_apply_again = client.post(f"/api/organizer/runs/{run_id}/apply", json={"confirm": True})
    r_runs = client.get("/api/organizer/runs")
    runs_body = r_runs.json() if r_runs.status_code == 200 else []
    r_detail = client.get(f"/api/organizer/runs/{run_id}")
    detail_body = r_detail.json() if r_detail.status_code == 200 else {}
    r_runs_limit0 = client.get("/api/organizer/runs?limit=0")
    r_unknown_run = client.get("/api/organizer/runs/9999")
    r_apply_unknown = client.post("/api/organizer/runs/9999/apply", json={"confirm": True})
    check("E6 runs list/detail return counts + per-file log; repeat apply, bad limit and unknown runs handled",
          r_apply_again.status_code == 409 and
          r_runs.status_code == 200 and len(runs_body) == 1 and
          runs_body[0]["id"] == run_id and runs_body[0]["status"] == "applied" and
          runs_body[0]["planned_count"] == 2 and runs_body[0]["moved_count"] == 2 and
          runs_body[0]["skipped_count"] == 0 and runs_body[0]["error_count"] == 0 and
          "moves" not in runs_body[0] and
          r_detail.status_code == 200 and detail_body.get("status") == "applied" and
          len(detail_body.get("moves", [])) == 2 and
          all(m["status"] == "moved" and m["size_bytes"] > 0 for m in detail_body["moves"]) and
          r_runs_limit0.status_code == 422 and r_unknown_run.status_code == 404 and
          r_apply_unknown.status_code == 404 and
          client.post("/api/organizer/preview", json={"rule_id": 9999}).status_code == 404 and
          client.post("/api/organizer/preview", json={}).status_code == 422 and
          client.post("/api/organizer/preview", json={"source_dir": r"C:\Windows"}).status_code == 422,
          (r_apply_again.status_code, r_runs.status_code, runs_body, r_detail.status_code,
           detail_body, r_runs_limit0.status_code, r_unknown_run.status_code, r_apply_unknown.status_code))

    # Deleting the rule keeps run history with rule_id cleared
    r_del_rule = client.delete(f"/api/organizer/rules/{rule_id}")
    after_rule_delete = client.get(f"/api/organizer/runs/{run_id}").json()
    check("E7 deleting a rule clears rule_id on history runs without deleting their move log",
          r_del_rule.status_code == 204 and r_del_rule.content == b"" and
          client.get("/api/organizer/rules").json() == [] and
          after_rule_delete.get("rule_id") is None and after_rule_delete.get("status") == "applied" and
          len(after_rule_delete.get("moves", [])) == 2,
          (r_del_rule.status_code, r_del_rule.text, after_rule_delete))

    no_confirm_undo = client.post(f"/api/organizer/runs/{run_id}/undo")
    false_confirm_undo = client.post(f"/api/organizer/runs/{run_id}/undo", json={"confirm": False})
    still_applied = client.get(f"/api/organizer/runs/{run_id}").json()
    r_undo = client.post(f"/api/organizer/runs/{run_id}/undo", json={"confirm": True})
    undo_body = r_undo.json() if r_undo.status_code == 200 else {}
    undo_ok = (
        no_confirm_undo.status_code == 400 and false_confirm_undo.status_code == 400 and
        still_applied.get("status") == "applied" and
        r_undo.status_code == 200 and undo_body.get("status") == "reverted" and
        undo_body.get("reverted_at") is not None and undo_body.get("error_count") == 0 and
        all(m["status"] == "reverted" for m in undo_body.get("moves", [])) and
        (folder / "photo.jpg").read_bytes() == b"jpg" and
        (folder / "report.pdf").read_bytes() == b"pdf" and
        not (folder / "Images" / "photo.jpg").exists() and
        not (folder / "Documents" / "report.pdf").exists()
    )
    r_undo_again = client.post(f"/api/organizer/runs/{run_id}/undo", json={"confirm": True})
    r_undo_unknown = client.post("/api/organizer/runs/9999/undo", json={"confirm": True})
    check("E8 undo requires confirm=true (400 otherwise), restores files and rejects repeat/unknown undo",
          undo_ok and r_undo_again.status_code == 409 and r_undo_unknown.status_code == 404,
          (no_confirm_undo.status_code, false_confirm_undo.status_code, r_undo.status_code,
           r_undo.text, r_undo_again.status_code, r_undo_unknown.status_code))

    # Empty folder preview -> apply is a safe 409, undo preview is 409
    empty_dir = folder / "Empty"
    empty_dir.mkdir()
    r_empty_preview = client.post("/api/organizer/preview", json={"source_dir": str(empty_dir)})
    empty_run = r_empty_preview.json() if r_empty_preview.status_code == 200 else {}
    r_apply_empty = client.post(f"/api/organizer/runs/{empty_run.get('id')}/apply", json={"confirm": True})
    r_undo_preview = client.post(f"/api/organizer/runs/{empty_run.get('id')}/undo", json={"confirm": True})
    check("E9 empty preview is read-only; apply and undo on non-applied runs return 409",
          r_empty_preview.status_code == 200 and empty_run.get("planned_count") == 0 and
          empty_run.get("moves") == [] and r_apply_empty.status_code == 409 and
          r_undo_preview.status_code == 409 and
          not (folder / "Empty").exists() is False,
          (r_empty_preview.status_code, r_empty_preview.text, empty_run,
           r_apply_empty.status_code, r_apply_empty.text, r_undo_preview.status_code, r_undo_preview.text))

print("\nALL PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
