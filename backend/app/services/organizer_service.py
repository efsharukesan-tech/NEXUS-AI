"""Smart File Auto-Organizer: dry-run preview, explicit apply and reversible undo (Phase 6 Step 4).

Safety-first filesystem helper around three additive SQLite tables:
- Preview is strictly read-only: it scans top-level files, classifies them by extension
  and stores the planned moves, without creating folders or touching any file.
- Apply moves files only from an existing preview run, never deletes and never overwrites.
  Name collisions are resolved with numeric suffixes ("name (1).ext").
- Undo moves files back in reverse order, refuses to overwrite an occupied source path,
  and records per-file results.

Rules never run automatically. Nothing here is registered as an AI tool or in the Phase 2
automation executor. All paths are validated against protected locations, traversal and
symlinks/reparse points before anything is read or written.
"""
import fnmatch
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.organizer import OrganizerMove, OrganizerRule, OrganizerRun

# ---------- limits ----------
MAX_NAME = 120
MAX_SOURCE_LEN = 500
MAX_CATEGORY_LEN = 60
MAX_PATTERNS = 100
MAX_PATTERN_LEN = 200
MAX_MIN_AGE_HOURS = 24 * 365 * 10

DEFAULT_CATEGORY_MAP: Dict[str, List[str]] = {
    "Images": ["jpg", "jpeg", "png", "gif", "bmp", "webp", "svg", "heic", "tif", "tiff"],
    "Documents": ["pdf", "doc", "docx", "txt", "rtf", "odt", "md"],
    "Spreadsheets": ["xls", "xlsx", "csv", "ods"],
    "Presentations": ["ppt", "pptx", "odp"],
    "Videos": ["mp4", "mkv", "avi", "mov", "wmv", "webm", "m4v"],
    "Audio": ["mp3", "wav", "flac", "aac", "ogg", "m4a"],
    "Archives": ["zip", "rar", "7z", "tar", "gz"],
    "Installers": ["exe", "msi", "msix", "appx"],
    "Code": ["py", "js", "ts", "tsx", "jsx", "java", "c", "cpp", "h", "cs", "go", "rs",
             "rb", "php", "html", "css", "json", "xml", "yaml", "yml", "sh", "bat", "ps1", "sql"],
}

IN_PROGRESS_EXTENSIONS = frozenset({".crdownload", ".part", ".tmp"})
SYSTEM_FILE_NAMES = frozenset({"desktop.ini", "thumbs.db"})

FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4
FILE_ATTRIBUTE_REPARSE_POINT = 0x400

_BAD_CATEGORY_CHARS = set('/\\:*?"<>|')
_RESERVED_WINDOWS_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)


class OrganizerError(Exception):
    """A validation, state or filesystem-safety problem with a user-facing message."""

    status_code = 422

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class OrganizerNotFound(OrganizerError):
    status_code = 404


# ---------------------------------------------------------------------------
# Schema (non-destructive, idempotent)
# ---------------------------------------------------------------------------
def ensure_organizer_schema(bind) -> None:
    """Create the three organizer tables on new and existing databases."""
    OrganizerRule.__table__.create(bind=bind, checkfirst=True)
    OrganizerRun.__table__.create(bind=bind, checkfirst=True)
    OrganizerMove.__table__.create(bind=bind, checkfirst=True)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _norm(path: Any) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _is_within(child: Any, parent: Any) -> bool:
    try:
        c, p = _norm(child), _norm(parent)
        return os.path.commonpath([c, p]) == p
    except (ValueError, OSError):
        return False


def _file_attributes(path: Any) -> int:
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return 0
    return int(getattr(st, "st_file_attributes", 0) or 0)


def _is_symlink_or_reparse(path: Any) -> bool:
    try:
        if os.path.islink(path):
            return True
    except OSError:
        pass
    return bool(_file_attributes(path) & FILE_ATTRIBUTE_REPARSE_POINT)


def _is_hidden_or_system(path: Any) -> bool:
    p = Path(path)
    if p.name.startswith(".") or p.name.lower() in SYSTEM_FILE_NAMES:
        return True
    return bool(_file_attributes(p) & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM))


def _protected_roots() -> List[Path]:
    """System locations and the NEXUS-AI app repo that must never be organized."""
    roots: List[Path] = []
    if os.name == "nt":
        env = os.environ
        windir = env.get("WINDIR") or env.get("SystemRoot") or "C:\\Windows"
        drive = env.get("SystemDrive") or (os.path.splitdrive(windir)[0] or "C:")
        roots.append(Path(windir))
        roots.append(Path(drive + "\\Program Files"))
        roots.append(Path(drive + "\\Program Files (x86)"))
        for key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            value = env.get(key)
            if value:
                roots.append(Path(value))
    else:  # pragma: no cover - project targets Windows, kept safe on other OSes
        roots.extend(Path(p) for p in ("/etc", "/usr", "/bin", "/sbin", "/var", "/System", "/Library"))
    repo_root = Path(__file__).resolve().parents[2]
    roots.append(repo_root)
    seen = set()
    unique: List[Path] = []
    for root in roots:
        key = _norm(root)
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique


def _raw_has_traversal(text: str) -> bool:
    return any(part == ".." for part in text.replace("\\", "/").split("/"))


def validate_source_dir(raw: Any) -> Path:
    """Validate and resolve a folder to organize, rejecting protected locations."""
    if raw is None or not isinstance(raw, (str, os.PathLike)):
        raise OrganizerError("Folder path is required.")
    text = str(raw).strip().strip('"')
    if not text:
        raise OrganizerError("Folder path cannot be empty.")
    if "\x00" in text:
        raise OrganizerError("Folder path contains invalid characters.")
    if _raw_has_traversal(text):
        raise OrganizerError("Path traversal ('..') is not allowed.")
    if len(text) > MAX_SOURCE_LEN:
        raise OrganizerError(f"Folder path is too long (max {MAX_SOURCE_LEN} characters).")
    expanded = os.path.expandvars(os.path.expanduser(text))
    raw_path = Path(expanded)
    if not raw_path.is_absolute():
        raise OrganizerError("Folder path must be an absolute path.")
    try:
        resolved = raw_path.resolve(strict=False)
    except OSError:
        raise OrganizerError("Folder path could not be resolved.") from None

    if resolved.parent == resolved:
        raise OrganizerError(f"Drive roots cannot be organized ({resolved}). Choose a folder inside the drive.")
    if _is_symlink_or_reparse(raw_path) or _is_symlink_or_reparse(resolved):
        raise OrganizerError("Symbolic links and reparse points cannot be organized.")
    for root in _protected_roots():
        if _is_within(resolved, root):
            raise OrganizerError(f"This location is protected and cannot be organized: {root}")
    try:
        home = Path.home().resolve()
        if _norm(resolved) == _norm(home):
            raise OrganizerError(
                "The user home folder itself cannot be organized. Choose a folder such as Downloads or Desktop."
            )
    except OSError:
        pass

    if not raw_path.exists():
        raise OrganizerError(f"Folder does not exist: {raw_path}")
    if not raw_path.is_dir():
        raise OrganizerError(f"Path is not a folder: {raw_path}")
    try:
        resolved = raw_path.resolve(strict=True)
    except OSError:
        raise OrganizerError("Folder path could not be resolved.") from None
    if _is_symlink_or_reparse(resolved):
        raise OrganizerError("Symbolic links and reparse points cannot be organized.")
    for root in _protected_roots():
        if _is_within(resolved, root):
            raise OrganizerError(f"This location is protected and cannot be organized: {root}")
    return resolved


# ---------------------------------------------------------------------------
# Defaults, category map & ignore patterns
# ---------------------------------------------------------------------------
def get_default_paths() -> Dict[str, str]:
    """Detect the preset folders from the current OS user's home (no hardcoded usernames)."""
    home = Path.home()
    return {"downloads": str(home / "Downloads"), "desktop": str(home / "Desktop")}


def get_defaults() -> Dict[str, Any]:
    return {
        "presets": get_default_paths(),
        "category_map": {k: list(v) for k, v in DEFAULT_CATEGORY_MAP.items()},
        "ignore_patterns": [],
        "min_age_hours": 0,
        "in_progress_extensions": sorted(IN_PROGRESS_EXTENSIONS),
    }


def _clean_category(name: Any) -> str:
    value = " ".join(str(name or "").split())
    if not value:
        raise OrganizerError("Category names cannot be empty.")
    if len(value) > MAX_CATEGORY_LEN:
        raise OrganizerError(f"Category name is too long (max {MAX_CATEGORY_LEN} characters): {value!r}")
    if value in (".", "..") or any(ch in _BAD_CATEGORY_CHARS for ch in value) or any(ord(ch) < 32 for ch in value):
        raise OrganizerError(f"Invalid category name: {value!r}")
    if value.upper() in _RESERVED_WINDOWS_NAMES:
        raise OrganizerError(f"Invalid category name: {value!r}")
    return value


def normalize_category_map(mapping: Any) -> Dict[str, List[str]]:
    """Validate an editable extension map: {Category: [ext, ...]}."""
    if mapping is None:
        return {}
    if not isinstance(mapping, dict):
        raise OrganizerError("category_map must be an object mapping category names to extension lists.")
    if len(mapping) > 40:
        raise OrganizerError("Too many categories (max 40).")
    cleaned: Dict[str, List[str]] = {}
    for raw_cat, raw_exts in mapping.items():
        category = _clean_category(raw_cat)
        if isinstance(raw_exts, (str, bytes)) or not isinstance(raw_exts, (list, tuple)):
            raise OrganizerError(f"Extensions for category '{category}' must be a list.")
        exts: List[str] = []
        for raw_ext in raw_exts:
            ext = str(raw_ext or "").strip().lower().lstrip(".")
            if not ext or any(ch in ext for ch in "./\\ ") or not all(ch.isalnum() or ch in "_-+" for ch in ext):
                raise OrganizerError(f"Invalid extension {raw_ext!r} for category '{category}'.")
            if len(ext) > 20:
                raise OrganizerError(f"Extension is too long for category '{category}'.")
            if ext not in exts:
                exts.append(ext)
        cleaned[category] = exts
    if not cleaned:
        return {}
    if "Others" not in cleaned:
        cleaned["Others"] = []
    return cleaned


def normalize_ignore_patterns(patterns: Any) -> List[str]:
    if patterns is None:
        return []
    if isinstance(patterns, (str, bytes)) or not isinstance(patterns, (list, tuple)):
        raise OrganizerError("ignore_patterns must be a list of glob patterns.")
    cleaned: List[str] = []
    for raw in patterns:
        pat = str(raw or "").strip()
        if not pat:
            continue
        if len(pat) > MAX_PATTERN_LEN:
            raise OrganizerError(f"Ignore pattern is too long (max {MAX_PATTERN_LEN} characters).")
        if "/" in pat or "\\" in pat or ".." in pat:
            raise OrganizerError(f"Ignore patterns match top-level file names only: {pat!r}")
        if pat not in cleaned:
            cleaned.append(pat)
    if len(cleaned) > MAX_PATTERNS:
        raise OrganizerError(f"Too many ignore patterns (max {MAX_PATTERNS}).")
    return cleaned


def _validate_min_age(value: Any) -> int:
    if isinstance(value, bool):
        raise OrganizerError("min_age_hours must be a whole number of hours (0 or more).")
    try:
        hours = int(value)
    except (TypeError, ValueError):
        raise OrganizerError("min_age_hours must be a whole number of hours (0 or more).") from None
    if hours < 0 or hours > MAX_MIN_AGE_HOURS:
        raise OrganizerError(f"min_age_hours must be between 0 and {MAX_MIN_AGE_HOURS}.")
    return hours


def _extension_lookup(category_map: Dict[str, List[str]]) -> Dict[str, str]:
    lookup: Dict[str, str] = {}
    for category, exts in category_map.items():
        for ext in exts:
            lookup.setdefault(ext, category)
    return lookup


def classify_extension(filename: Any, category_map: Optional[Dict[str, List[str]]] = None) -> str:
    """Return the destination category folder for a file name / extension."""
    mapping = normalize_category_map(category_map) if category_map else DEFAULT_CATEGORY_MAP
    lookup = _extension_lookup(mapping)
    name = str(filename or "")
    ext = os.path.splitext(name)[1].lower().lstrip(".")
    return lookup.get(ext, "Others")


def _clean_rule_name(name: Any) -> str:
    value = " ".join(str(name or "").split())
    if not value:
        raise OrganizerError("Rule name cannot be empty.")
    if len(value) > MAX_NAME:
        raise OrganizerError(f"Rule name is too long (max {MAX_NAME} characters).")
    return value


def _load_json(raw: Any, fallback: Any) -> Any:
    try:
        value = json.loads(raw) if raw else fallback
    except (TypeError, ValueError):
        return fallback
    return value if isinstance(value, type(fallback)) else fallback


def _rule_map(rule: OrganizerRule) -> Dict[str, List[str]]:
    return _load_json(rule.category_map_json, {})


def _rule_patterns(rule: OrganizerRule) -> List[str]:
    return _load_json(rule.ignore_patterns_json, [])


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------
def rule_view(rule: OrganizerRule) -> Dict[str, Any]:
    return {
        "id": rule.id,
        "name": rule.name,
        "source_dir": rule.source_dir,
        "category_map": _rule_map(rule),
        "ignore_patterns": _rule_patterns(rule),
        "min_age_hours": rule.min_age_hours,
        "enabled": bool(rule.enabled),
        "last_run_at": rule.last_run_at,
        "created_at": rule.created_at,
        "updated_at": rule.updated_at,
    }


def move_view(move: OrganizerMove) -> Dict[str, Any]:
    return {
        "id": move.id,
        "run_id": move.run_id,
        "name": Path(move.src_path).name,
        "src_path": move.src_path,
        "dst_path": move.dst_path,
        "category": move.category,
        "size_bytes": move.size_bytes,
        "status": move.status,
        "error_message": move.error_message,
    }


def _category_breakdown(moves: List[OrganizerMove]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for move in moves:
        if move.status == "skipped" or not move.category:
            continue
        counts[move.category] = counts.get(move.category, 0) + 1
    return counts


def run_summary_view(run: OrganizerRun) -> Dict[str, Any]:
    moves = list(run.moves)
    return {
        "id": run.id,
        "rule_id": run.rule_id,
        "source_dir": run.source_dir,
        "status": run.status,
        "planned_count": run.planned_count,
        "moved_count": run.moved_count,
        "skipped_count": run.skipped_count,
        "error_count": run.error_count,
        "created_at": run.created_at,
        "reverted_at": run.reverted_at,
        "category_breakdown": _category_breakdown(moves),
    }


def run_detail_view(run: OrganizerRun) -> Dict[str, Any]:
    data = run_summary_view(run)
    data["moves"] = [move_view(move) for move in run.moves]
    return data


# ---------------------------------------------------------------------------
# Rules CRUD
# ---------------------------------------------------------------------------
def list_rules(db: Session) -> List[Dict[str, Any]]:
    rows = db.scalars(select(OrganizerRule).order_by(OrganizerRule.id.asc())).all()
    return [rule_view(row) for row in rows]


def create_rule(
    db: Session,
    *,
    name: Any,
    source_dir: Any,
    category_map: Any = None,
    ignore_patterns: Any = None,
    min_age_hours: Any = 0,
    enabled: Any = False,
) -> Dict[str, Any]:
    clean_name = _clean_rule_name(name)
    clean_source = str(validate_source_dir(source_dir))
    clean_map = normalize_category_map(category_map) if category_map else {}
    clean_patterns = normalize_ignore_patterns(ignore_patterns)
    age = _validate_min_age(min_age_hours)
    now = _utcnow()
    rule = OrganizerRule(
        name=clean_name,
        source_dir=clean_source,
        category_map_json=json.dumps(clean_map, ensure_ascii=False) if clean_map else "{}",
        ignore_patterns_json=json.dumps(clean_patterns, ensure_ascii=False),
        min_age_hours=age,
        enabled=bool(enabled),
        last_run_at=None,
        created_at=now,
        updated_at=now,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule_view(rule)


def _get_rule(db: Session, rule_id: int) -> OrganizerRule:
    rule = db.get(OrganizerRule, int(rule_id))
    if rule is None:
        raise OrganizerNotFound("Organizer rule not found")
    return rule


def get_rule(db: Session, rule_id: int) -> Dict[str, Any]:
    return rule_view(_get_rule(db, rule_id))


def update_rule(db: Session, rule_id: int, changes: Dict[str, Any]) -> Dict[str, Any]:
    rule = _get_rule(db, rule_id)
    if "name" in changes:
        rule.name = _clean_rule_name(changes["name"])
    if "source_dir" in changes:
        rule.source_dir = str(validate_source_dir(changes["source_dir"]))
    if "category_map" in changes:
        mapping = normalize_category_map(changes["category_map"]) if changes["category_map"] else {}
        rule.category_map_json = json.dumps(mapping, ensure_ascii=False) if mapping else "{}"
    if "ignore_patterns" in changes:
        patterns = normalize_ignore_patterns(changes["ignore_patterns"])
        rule.ignore_patterns_json = json.dumps(patterns, ensure_ascii=False)
    if "min_age_hours" in changes:
        rule.min_age_hours = _validate_min_age(changes["min_age_hours"])
    if "enabled" in changes:
        if not isinstance(changes["enabled"], bool):
            raise OrganizerError("enabled must be true or false.")
        rule.enabled = changes["enabled"]
    rule.updated_at = _utcnow()
    db.commit()
    db.refresh(rule)
    return rule_view(rule)


def delete_rule(db: Session, rule_id: int) -> None:
    rule = _get_rule(db, rule_id)
    # Keep run history; the nullable rule_id simply becomes NULL.
    db.execute(update(OrganizerRun).where(OrganizerRun.rule_id == rule.id).values(rule_id=None))
    db.delete(rule)
    db.commit()


# ---------------------------------------------------------------------------
# Destination planning
# ---------------------------------------------------------------------------
def _unique_destination(dest_dir: Path, filename: str, reserved: set) -> Path:
    stem, ext = os.path.splitext(filename)
    candidate = dest_dir / filename
    counter = 1
    while _norm(candidate) in reserved or os.path.lexists(candidate):
        candidate = dest_dir / f"{stem} ({counter}){ext}"
        counter += 1
    return candidate


# ---------------------------------------------------------------------------
# Preview (strictly read-only)
# ---------------------------------------------------------------------------
def create_preview_run(
    db: Session,
    source_dir: Optional[Any] = None,
    rule_id: Optional[int] = None,
    category_map: Any = None,
    ignore_patterns: Any = None,
    min_age_hours: Any = None,
) -> OrganizerRun:
    """Inspect a folder and persist a dry-run plan. Zero filesystem modifications."""
    rule: Optional[OrganizerRule] = None
    if rule_id is not None:
        rule = _get_rule(db, rule_id)

    raw_source = str(source_dir).strip() if source_dir is not None else ""
    if not raw_source:
        if rule is None:
            raise OrganizerError("Folder path is required.")
        raw_source = rule.source_dir
    root = validate_source_dir(raw_source)

    if category_map is not None and category_map != {}:
        effective_map = normalize_category_map(category_map)
    elif rule is not None and _rule_map(rule):
        effective_map = normalize_category_map(_rule_map(rule))
    else:
        effective_map = DEFAULT_CATEGORY_MAP
    lookup = _extension_lookup(effective_map)

    if ignore_patterns is not None:
        effective_patterns = normalize_ignore_patterns(ignore_patterns)
    elif rule is not None:
        effective_patterns = _rule_patterns(rule)
    else:
        effective_patterns = []
    lowered_patterns = [p.lower() for p in effective_patterns]

    if min_age_hours is not None:
        age_hours = _validate_min_age(min_age_hours)
    elif rule is not None:
        age_hours = _validate_min_age(rule.min_age_hours)
    else:
        age_hours = 0

    try:
        entries = sorted(os.scandir(root), key=lambda e: e.name.lower())
    except OSError as exc:
        raise OrganizerError(f"Could not read folder: {exc}") from None

    now = time.time()
    min_age_seconds = age_hours * 3600
    reserved: set = set()
    planned: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    for entry in entries:
        path = Path(entry.path)
        name = entry.name
        if entry.is_symlink() or _is_symlink_or_reparse(path):
            skipped.append({"path": str(path), "reason": "symbolic link or reparse point", "size": 0})
            continue
        try:
            is_dir = entry.is_dir(follow_symlinks=False)
            is_file = entry.is_file(follow_symlinks=False)
        except OSError:
            skipped.append({"path": str(path), "reason": "could not inspect entry", "size": 0})
            continue
        if is_dir:
            skipped.append({"path": str(path), "reason": "subfolder (not scanned)", "size": 0})
            continue
        if not is_file:
            skipped.append({"path": str(path), "reason": "not a regular file", "size": 0})
            continue
        if _is_hidden_or_system(path):
            skipped.append({"path": str(path), "reason": "hidden or system file", "size": 0})
            continue
        suffix = path.suffix.lower()
        if suffix in IN_PROGRESS_EXTENSIONS:
            skipped.append({"path": str(path), "reason": "in-progress download", "size": 0})
            continue
        if any(fnmatch.fnmatchcase(name.lower(), pat) for pat in lowered_patterns):
            skipped.append({"path": str(path), "reason": "matched ignore pattern", "size": 0})
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            skipped.append({"path": str(path), "reason": "could not read file info", "size": 0})
            continue
        if min_age_seconds > 0 and (now - st.st_mtime) < min_age_seconds:
            skipped.append({
                "path": str(path),
                "reason": f"newer than min age ({age_hours}h)",
                "size": int(st.st_size),
            })
            continue

        ext = suffix.lstrip(".")
        category = lookup.get(ext, "Others")
        dest_dir = root / category
        destination = _unique_destination(dest_dir, name, reserved)
        reserved.add(_norm(destination))
        planned.append({
            "src_path": str(path),
            "dst_path": str(destination),
            "category": category,
            "size": int(st.st_size),
        })

    run = OrganizerRun(
        rule_id=rule.id if rule is not None else None,
        source_dir=str(root),
        status="preview",
        planned_count=len(planned),
        moved_count=0,
        skipped_count=len(skipped),
        error_count=0,
        created_at=_utcnow(),
    )
    db.add(run)
    db.flush()
    for item in planned:
        db.add(OrganizerMove(
            run_id=run.id,
            src_path=item["src_path"],
            dst_path=item["dst_path"],
            category=item["category"],
            size_bytes=item["size"],
            status="planned",
            error_message=None,
        ))
    for item in skipped:
        db.add(OrganizerMove(
            run_id=run.id,
            src_path=item["path"],
            dst_path="",
            category="",
            size_bytes=item["size"],
            status="skipped",
            error_message=item["reason"],
        ))
    db.commit()
    db.refresh(run)
    return run


# ---------------------------------------------------------------------------
# Apply (move from an existing preview; never delete, never overwrite)
# ---------------------------------------------------------------------------
def _get_run(db: Session, run_id: int) -> OrganizerRun:
    run = db.get(OrganizerRun, int(run_id))
    if run is None:
        raise OrganizerNotFound("Organizer run not found")
    return run


def apply_preview_run(db: Session, run_id: int) -> OrganizerRun:
    run = _get_run(db, run_id)
    if run.status != "preview":
        raise OrganizerError(
            f"Only preview runs can be applied (this run is '{run.status}').", 409
        )
    planned = [move for move in run.moves if move.status == "planned"]
    if not planned:
        raise OrganizerError("This preview has no planned moves to apply.", 409)
    root = validate_source_dir(run.source_dir)

    moved = 0
    errors = 0
    for move in planned:
        try:
            src = Path(move.src_path)
            if not os.path.lexists(src):
                raise OrganizerError("Source file no longer exists.")
            if _is_symlink_or_reparse(src) or not src.is_file():
                raise OrganizerError("Source is not a regular file.")
            src_res = src.resolve(strict=False)
            if _norm(src_res.parent) != _norm(root) or not _is_within(src_res, root):
                raise OrganizerError("Source path is outside the previewed folder.")

            original_dst = Path(move.dst_path)
            if not _is_within(original_dst.resolve(strict=False), root):
                raise OrganizerError("Destination path is outside the previewed folder.")
            category = _clean_category(move.category or "Others")
            dest_dir = root / category
            # Re-check on disk: a new file may have appeared since the preview.
            actual_dst = _unique_destination(dest_dir, original_dst.name, set())
            os.makedirs(dest_dir, exist_ok=True)
            if os.path.lexists(actual_dst):
                raise OrganizerError("Destination already exists; refusing to overwrite.")
            os.rename(src, actual_dst)

            move.dst_path = str(actual_dst)
            move.category = category
            move.size_bytes = int(actual_dst.stat().st_size)
            move.status = "moved"
            move.error_message = None
            moved += 1
        except Exception as exc:  # per-file failure is recorded, never fatal
            move.status = "error"
            move.error_message = str(exc) or "Move failed."
            errors += 1

    run.moved_count = moved
    run.error_count = errors
    run.status = "applied" if errors == 0 else "partial_error"
    if run.rule_id is not None:
        rule = db.get(OrganizerRule, run.rule_id)
        if rule is not None:
            rule.last_run_at = _utcnow()
    db.commit()
    db.refresh(run)
    return run


# ---------------------------------------------------------------------------
# Undo (move back in reverse order; refuse to overwrite)
# ---------------------------------------------------------------------------
def undo_run(db: Session, run_id: int) -> OrganizerRun:
    run = _get_run(db, run_id)
    if run.status not in ("applied", "partial_error"):
        raise OrganizerError(
            f"Only applied runs can be undone (this run is '{run.status}').", 409
        )
    moved_moves = [move for move in run.moves if move.status == "moved"]
    if not moved_moves:
        raise OrganizerError("This run has no moved files to undo.", 409)
    root = validate_source_dir(run.source_dir)

    for move in sorted(moved_moves, key=lambda m: m.id, reverse=True):
        try:
            src = Path(move.src_path)
            dst = Path(move.dst_path)
            src_res = src.resolve(strict=False)
            dst_res = dst.resolve(strict=False)
            if _norm(src_res.parent) != _norm(root) or not _is_within(src_res, root):
                raise OrganizerError("Original source path is outside the previewed folder.")
            if not _is_within(dst_res, root):
                raise OrganizerError("Moved destination is outside the previewed folder.")
            if not os.path.lexists(dst):
                raise OrganizerError("Moved file is no longer at its recorded destination.")
            if _is_symlink_or_reparse(dst) or not dst.is_file():
                raise OrganizerError("Moved destination is not a regular file.")
            if os.path.lexists(src):
                raise OrganizerError(f"Cannot restore: a file already exists at {src}.")
            os.makedirs(src.parent, exist_ok=True)
            os.rename(dst, src)
            move.status = "reverted"
            move.error_message = None
        except Exception as exc:  # per-file failure is recorded, never fatal
            move.status = "error"
            move.error_message = str(exc) or "Undo failed."

    error_count = sum(1 for move in run.moves if move.status == "error")
    run.error_count = error_count
    run.status = "reverted" if error_count == 0 else "partial_error"
    run.reverted_at = _utcnow()
    db.commit()
    db.refresh(run)
    return run


# ---------------------------------------------------------------------------
# Runs queries
# ---------------------------------------------------------------------------
def list_runs(db: Session, limit: int = 25) -> List[Dict[str, Any]]:
    try:
        capped = max(1, min(int(limit), 100))
    except (TypeError, ValueError):
        capped = 25
    rows = db.scalars(
        select(OrganizerRun).order_by(OrganizerRun.created_at.desc(), OrganizerRun.id.desc()).limit(capped)
    ).all()
    return [run_summary_view(run) for run in rows]


def get_run(db: Session, run_id: int) -> Dict[str, Any]:
    return run_detail_view(_get_run(db, run_id))
