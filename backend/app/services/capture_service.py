"""Quick Capture Inbox service (Phase 7 Step 2).

Captures notes, links, code snippets and ideas from the desktop Inbox or the
mobile companion and auto-indexes every active capture into the existing Local
Knowledge Engine (BM25 RAG) through `app.services.knowledge_service`.

Design guarantees:
- Additive, non-destructive SQLite schema (`capture_items` only, no seed rows).
- Zero extra dependencies, zero network / LLM calls.
- Only `http` / `https` URLs are accepted; `javascript:`, `file:`, `data:` and
  other non-web schemes are rejected before anything is stored.
- RAG synchronization only ever deletes the single `knowledge_documents` row
  referenced by the capture via `knowledge_doc_id`; uploaded documents and
  documents owned by other captures are never touched.
"""
import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.capture import CaptureItem
from app.services import knowledge_service

KINDS = ("note", "link", "snippet", "idea")
SOURCES = ("desktop", "mobile", "mcp")

MAX_CONTENT_CHARS = 20_000
MAX_TITLE_CHARS = 200
MAX_URL_CHARS = 1000
MAX_TAGS = 20
MAX_TAG_CHARS = 40

DEFAULT_TITLE = "Untitled capture"
CAPTURE_SOURCE_PREFIX = "capture:"

_HTTP_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_UNSAFE_SCHEME_RE = re.compile(
    r"(?:^|[\s(\[{\"'])(?:javascript|file|data|vbscript|blob|ftp|about|chrome|ms-msdt):\S",
    re.IGNORECASE,
)
# A standalone hashtag token: start-of-string or whitespace, `#`, then a tag
# starting with an ASCII letter (so `# Heading`, `#1` and hex colours are left
# alone inside notes/code). Trailing sentence punctuation is preserved.
_AUTO_TAG_RE = re.compile(
    r"(?:^|\s+)#([A-Za-z][A-Za-z0-9_-]{0,39})(?=$|\s|[.,;:!?)\]}])"
)
_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")

_UNSET = object()


class CaptureError(Exception):
    """A validation problem with a user-facing message."""

    status_code = 422

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class CaptureNotFound(CaptureError):
    status_code = 404


# ---------------------------------------------------------------------------
# Time / schema
# ---------------------------------------------------------------------------
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_capture_schema(engine: Engine) -> None:
    """Non-destructive migration: create `capture_items` if it does not exist."""
    CaptureItem.__table__.create(bind=engine, checkfirst=True)


# ---------------------------------------------------------------------------
# Normalization & classification helpers
# ---------------------------------------------------------------------------
def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return value.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").strip()


def _validate_url(raw_url: Any) -> Optional[str]:
    """Return a clean http/https URL, or None when blank. Reject unsafe schemes."""
    if raw_url is None:
        return None
    if not isinstance(raw_url, str):
        raise CaptureError("URL must be text.")
    value = raw_url.strip()
    if not value:
        return None
    if len(value) > MAX_URL_CHARS:
        raise CaptureError(f"URL is too long (max {MAX_URL_CHARS} characters).")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise CaptureError("URL cannot contain spaces or control characters.")
    try:
        parts = urlsplit(value)
        # Accessing `.port` validates malformed ports such as `:abc`.
        _ = parts.port
    except ValueError:
        raise CaptureError("Invalid URL.") from None
    scheme = (parts.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise CaptureError("Only http:// and https:// URLs are supported.")
    if not parts.netloc or not parts.hostname:
        raise CaptureError("URL must include a host, e.g. https://example.com.")
    return scheme + value[len(parts.scheme):]


def _clean_url_candidate(candidate: str) -> str:
    return candidate.strip().rstrip(".,;:!?)]}>\"'")


def _single_http_url(text: str) -> Optional[str]:
    """If `text` is just one http/https URL, return it (validated)."""
    stripped = text.strip()
    if not stripped or any(ch.isspace() for ch in stripped):
        return None
    match = _HTTP_URL_RE.match(stripped)
    if not match or match.end() != len(stripped):
        return None
    candidate = _clean_url_candidate(stripped)
    try:
        return _validate_url(candidate)
    except CaptureError:
        return None


def _first_http_url(text: str) -> Optional[str]:
    match = _HTTP_URL_RE.search(text)
    if not match:
        return None
    candidate = _clean_url_candidate(match.group(0))
    try:
        return _validate_url(candidate)
    except CaptureError:
        return None


def _contains_unsafe_scheme(text: str) -> bool:
    return bool(_UNSAFE_SCHEME_RE.search(text))


def _extract_tags(content: str) -> Tuple[str, List[str]]:
    """Pull standalone `#tags` out of content, preserving code comments/headings."""
    if not content:
        return content, []
    found = [match.group(1).lower() for match in _AUTO_TAG_RE.finditer(content)]
    if not found:
        return content, []
    cleaned = _AUTO_TAG_RE.sub("", content)
    # Removing an inline tag can leave a doubled space or trailing indent.
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = "\n".join(line.rstrip() for line in cleaned.split("\n")).strip()
    return cleaned, found


def _normalize_tags(explicit: Any, extracted: Sequence[str]) -> List[str]:
    tags: List[str] = []
    seen = set()

    def add(raw: Any, is_explicit: bool) -> None:
        if raw is None:
            return
        if not isinstance(raw, str):
            if is_explicit:
                raise CaptureError("Tags must be strings.")
            return
        value = raw.strip()
        if value.startswith("#"):
            value = value[1:]
        value = value.strip().lower()
        if not value:
            if is_explicit:
                raise CaptureError("Tags cannot be empty.")
            return
        if len(value) > MAX_TAG_CHARS or not _TAG_RE.match(value):
            if is_explicit:
                raise CaptureError(
                    f"Invalid tag '{raw}'. Use letters, numbers, hyphens or underscores "
                    f"(max {MAX_TAG_CHARS} characters)."
                )
            return
        if value not in seen:
            seen.add(value)
            tags.append(value)

    if explicit is not None:
        if isinstance(explicit, str):
            explicit = [explicit]
        if not isinstance(explicit, (list, tuple, set)):
            raise CaptureError("Tags must be a list of strings.")
        for item in explicit:
            add(item, True)
    for item in extracted:
        add(item, False)
    if len(tags) > MAX_TAGS:
        raise CaptureError(f"Too many tags (max {MAX_TAGS}).")
    return tags


def _normalize_title(raw_title: Any, content: str, url: Optional[str]) -> str:
    title = ""
    if raw_title is not None:
        if not isinstance(raw_title, str):
            raise CaptureError("Title must be text.")
        title = " ".join(raw_title.split())
        if len(title) > MAX_TITLE_CHARS:
            raise CaptureError(f"Title is too long (max {MAX_TITLE_CHARS} characters).")
    if not title:
        for line in content.splitlines():
            candidate = line.strip()
            if candidate:
                title = candidate
                break
        if not title and url:
            title = url
        if not title:
            title = DEFAULT_TITLE
        if len(title) > MAX_TITLE_CHARS:
            title = title[:MAX_TITLE_CHARS].rstrip() or DEFAULT_TITLE
    return title


def _normalize_fields(
    *,
    kind: Optional[str],
    title: Optional[str],
    content: Optional[str],
    url: Optional[str],
    tags: Any,
) -> Dict[str, Any]:
    """Classify and validate user input into clean capture fields."""
    kind_value: Optional[str] = None
    if kind is not None:
        kind_value = str(kind).strip().lower()
        if kind_value not in KINDS:
            raise CaptureError(f"Invalid capture kind. Use one of: {', '.join(KINDS)}.")

    clean_content = _normalize_text(content)
    if len(clean_content) > MAX_CONTENT_CHARS:
        raise CaptureError(f"Capture is too long (max {MAX_CONTENT_CHARS:,} characters).")

    clean_url = _validate_url(url)
    if clean_content and _contains_unsafe_scheme(clean_content):
        raise CaptureError("Unsafe URL scheme is not allowed. Only http:// and https:// URLs are supported.")

    clean_content, extracted_tags = _extract_tags(clean_content)

    if kind_value is None:
        if clean_url is not None:
            kind_value = "link"
            if not clean_content:
                clean_content = clean_url
        else:
            detected = _first_http_url(clean_content)
            if detected is not None:
                kind_value = "link"
                clean_url = detected
            else:
                kind_value = "note"

    if kind_value == "link":
        if clean_url is None:
            detected = _first_http_url(clean_content)
            if detected is None:
                raise CaptureError("Link captures need an http:// or https:// URL.")
            clean_url = detected
        if not clean_content:
            clean_content = clean_url
    elif not clean_content:
        raise CaptureError("Capture content cannot be empty.")

    if not clean_content.strip():
        raise CaptureError("Capture content cannot be empty.")
    if len(clean_content) > MAX_CONTENT_CHARS:
        raise CaptureError(f"Capture is too long (max {MAX_CONTENT_CHARS:,} characters).")

    # Re-check after tag removal so a tag-stripped payload cannot smuggle a scheme.
    if _contains_unsafe_scheme(clean_content):
        raise CaptureError("Unsafe URL scheme is not allowed. Only http:// and https:// URLs are supported.")

    tag_list = _normalize_tags(tags, extracted_tags)
    title_value = _normalize_title(title, clean_content, clean_url)
    return {
        "kind": kind_value,
        "title": title_value,
        "content": clean_content,
        "url": clean_url,
        "tags": tag_list,
    }


# ---------------------------------------------------------------------------
# RAG synchronization
# ---------------------------------------------------------------------------
def _load_tags(tags_json: Optional[str]) -> List[str]:
    try:
        loaded = json.loads(tags_json or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(loaded, list):
        return []
    return [str(tag).lower() for tag in loaded if isinstance(tag, str) and str(tag).strip()]


def _build_index_text(item: Dict[str, Any]) -> str:
    parts: List[str] = [item["title"]]
    if item.get("url"):
        parts.append(f"URL: {item['url']}")
    if item.get("tags"):
        parts.append("Tags: " + " ".join(f"#{tag}" for tag in item["tags"]))
    parts.append(item["content"])
    return "\n\n".join(part for part in parts if part).strip()


def _index_capture(db: Session, item: Dict[str, Any]) -> int:
    """Create a dedicated knowledge document for an active capture."""
    doc = knowledge_service.ingest_text(
        db,
        title=item["title"],
        text=_build_index_text(item),
        source_path=f"{CAPTURE_SOURCE_PREFIX}{item['kind']}",
    )
    return doc.id


def _delete_linked_doc(db: Session, doc_id: Optional[int]) -> None:
    """Delete only the capture's own knowledge document (tolerate manual removal)."""
    if doc_id is None:
        return
    try:
        knowledge_service.delete_document(db, int(doc_id))
    except knowledge_service.KnowledgeNotFound:
        pass


def _safe_rollback_cleanup(db: Session, doc_id: Optional[int]) -> None:
    if doc_id is None:
        return
    try:
        db.rollback()
        _delete_linked_doc(db, doc_id)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass


def capture_view(row: CaptureItem) -> Dict[str, Any]:
    archived = bool(row.archived)
    doc_id = row.knowledge_doc_id
    return {
        "id": row.id,
        "kind": row.kind,
        "title": row.title or DEFAULT_TITLE,
        "content": row.content or "",
        "url": row.url,
        "tags": _load_tags(row.tags_json),
        "source": row.source,
        "pinned": bool(row.pinned),
        "archived": archived,
        "knowledge_doc_id": doc_id,
        "indexed": bool(doc_id is not None and not archived),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


# ---------------------------------------------------------------------------
# CRUD + filters
# ---------------------------------------------------------------------------
def create_capture(
    db: Session,
    *,
    kind: Optional[str] = None,
    title: Optional[str] = None,
    content: Optional[str] = None,
    url: Optional[str] = None,
    tags: Optional[List[str]] = None,
    pinned: bool = False,
    source: str = "desktop",
) -> Dict[str, Any]:
    """Validate, persist and auto-index a new capture item."""
    clean_source = str(source or "desktop").strip().lower()
    if clean_source not in SOURCES:
        raise CaptureError(f"Invalid capture source. Use one of: {', '.join(SOURCES)}.")
    if not isinstance(pinned, bool):
        raise CaptureError("pinned must be true or false.")

    item = _normalize_fields(kind=kind, title=title, content=content, url=url, tags=tags)
    doc_id: Optional[int] = None
    try:
        doc_id = _index_capture(db, item)
        now = _utcnow()
        row = CaptureItem(
            kind=item["kind"],
            title=item["title"],
            content=item["content"],
            url=item["url"],
            tags_json=json.dumps(item["tags"], ensure_ascii=False),
            source=clean_source,
            pinned=pinned,
            archived=False,
            knowledge_doc_id=doc_id,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return capture_view(row)
    except knowledge_service.KnowledgeError as exc:
        _safe_rollback_cleanup(db, doc_id)
        raise CaptureError(str(exc)) from None
    except Exception:
        _safe_rollback_cleanup(db, doc_id)
        raise


def update_capture(db: Session, capture_id: int, **changes: Any) -> Dict[str, Any]:
    """Update fields, pin state and/or archive state while keeping RAG in sync."""
    row = db.get(CaptureItem, int(capture_id))
    if row is None:
        raise CaptureNotFound("Capture not found.")

    allowed = {"kind", "title", "content", "url", "tags", "pinned", "archived"}
    unknown = sorted(set(changes) - allowed)
    if unknown:
        raise CaptureError(f"Unsupported capture field(s): {', '.join(unknown)}.")

    for flag in ("pinned", "archived"):
        if flag in changes:
            value = changes[flag]
            if not isinstance(value, bool):
                raise CaptureError(f"{flag} must be true or false.")

    if "kind" in changes and changes["kind"] is None:
        raise CaptureError("Invalid capture kind.")
    raw_kind = changes["kind"] if "kind" in changes else row.kind
    raw_title = changes["title"] if "title" in changes else row.title
    raw_content = changes["content"] if "content" in changes else row.content
    raw_url = changes["url"] if "url" in changes else row.url
    raw_tags = changes["tags"] if "tags" in changes else _load_tags(row.tags_json)

    item = _normalize_fields(
        kind=raw_kind,
        title=raw_title,
        content=raw_content,
        url=raw_url,
        tags=raw_tags,
    )

    old_tags = _load_tags(row.tags_json)
    content_changed = (
        item["kind"] != row.kind
        or item["title"] != row.title
        or item["content"] != row.content
        or item["url"] != row.url
        or item["tags"] != old_tags
    )
    was_archived = bool(row.archived)
    target_archived = changes.get("archived", was_archived)
    target_pinned = changes.get("pinned", bool(row.pinned))

    new_doc_id: Optional[int] = row.knowledge_doc_id
    old_doc_id = row.knowledge_doc_id
    created_doc_id: Optional[int] = None
    try:
        if target_archived:
            if old_doc_id is not None:
                _delete_linked_doc(db, old_doc_id)
            new_doc_id = None
        elif content_changed or was_archived or old_doc_id is None:
            # Ingest the replacement first so SQLite gives it a fresh id while
            # the previous document still exists, then remove the old one.
            created_doc_id = _index_capture(db, item)
            new_doc_id = created_doc_id
            if old_doc_id is not None and old_doc_id != created_doc_id:
                _delete_linked_doc(db, old_doc_id)

        row.kind = item["kind"]
        row.title = item["title"]
        row.content = item["content"]
        row.url = item["url"]
        row.tags_json = json.dumps(item["tags"], ensure_ascii=False)
        row.pinned = target_pinned
        row.archived = target_archived
        row.knowledge_doc_id = new_doc_id
        row.updated_at = _utcnow()
        db.commit()
        db.refresh(row)
        return capture_view(row)
    except knowledge_service.KnowledgeError as exc:
        _safe_rollback_cleanup(db, created_doc_id)
        raise CaptureError(str(exc)) from None
    except Exception:
        _safe_rollback_cleanup(db, created_doc_id)
        raise


def delete_capture(db: Session, capture_id: int) -> None:
    """Delete a capture and remove only its linked RAG document."""
    row = db.get(CaptureItem, int(capture_id))
    if row is None:
        raise CaptureNotFound("Capture not found.")
    doc_id = row.knowledge_doc_id
    try:
        _delete_linked_doc(db, doc_id)
    except knowledge_service.KnowledgeError as exc:
        raise CaptureError(str(exc)) from None
    # `delete_document` commits; re-fetch to avoid working with an expired row.
    row = db.get(CaptureItem, int(capture_id))
    if row is not None:
        db.delete(row)
        db.commit()


def pin_capture(db: Session, capture_id: int, pinned: bool = True) -> Dict[str, Any]:
    return update_capture(db, capture_id, pinned=bool(pinned))


def archive_capture(db: Session, capture_id: int) -> Dict[str, Any]:
    return update_capture(db, capture_id, archived=True)


def restore_capture(db: Session, capture_id: int) -> Dict[str, Any]:
    return update_capture(db, capture_id, archived=False)


def _matches_query(row: CaptureItem, tokens: List[str], tag: Optional[str]) -> bool:
    tags = _load_tags(row.tags_json)
    if tag is not None and tag not in tags:
        return False
    if tokens:
        haystack = " ".join(
            [row.title or "", row.content or "", row.url or "", " ".join(tags)]
        ).lower()
        if not all(token in haystack for token in tokens):
            return False
    return True


def list_captures(
    db: Session,
    *,
    q: Optional[str] = None,
    kind: Optional[str] = None,
    tag: Optional[str] = None,
    include_archived: bool = False,
) -> Dict[str, Any]:
    """List captures pinned-first/newest-first with optional keyword/kind/tag filters."""
    clean_kind: Optional[str] = None
    if kind is not None and str(kind).strip() != "":
        clean_kind = str(kind).strip().lower()
        if clean_kind not in KINDS:
            raise CaptureError(f"Invalid capture kind. Use one of: {', '.join(KINDS)}.")

    clean_tag: Optional[str] = None
    if tag is not None and str(tag).strip() != "":
        clean_tag = str(tag).strip().lower().lstrip("#")
        if not _TAG_RE.match(clean_tag or ""):
            raise CaptureError("Invalid tag filter.")

    tokens = [token for token in str(q or "").lower().split() if token]
    stmt = select(CaptureItem)
    if not include_archived:
        stmt = stmt.where(CaptureItem.archived.is_(False))
    rows = list(
        db.scalars(
            stmt.order_by(
                CaptureItem.pinned.desc(),
                CaptureItem.created_at.desc(),
                CaptureItem.id.desc(),
            )
        ).all()
    )

    matched = [row for row in rows if _matches_query(row, tokens, clean_tag)]
    counts = {key: 0 for key in KINDS}
    for row in matched:
        if row.kind in counts:
            counts[row.kind] += 1
    if clean_kind is not None:
        matched = [row for row in matched if row.kind == clean_kind]
    items = [capture_view(row) for row in matched]
    return {"items": items, "counts": counts, "total": len(items)}


def capture_summary(db: Session, limit: int = 5) -> Dict[str, Any]:
    """Compact active-capture summary for the Bearer-protected mobile status."""
    try:
        clean_limit = max(1, min(int(limit or 5), 20))
    except (TypeError, ValueError):
        clean_limit = 5
    rows = list(
        db.scalars(
            select(CaptureItem)
            .where(CaptureItem.archived.is_(False))
            .order_by(
                CaptureItem.pinned.desc(),
                CaptureItem.created_at.desc(),
                CaptureItem.id.desc(),
            )
        ).all()
    )
    return {
        "captures_count": len(rows),
        "recent_captures": [capture_view(row) for row in rows[:clean_limit]],
    }
