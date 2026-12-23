"""Zero-cost local knowledge engine: ingestion, chunking and BM25 search (Phase 5 Step 2).

No external vector database, no embeddings and no network calls: documents and
chunks live in two additive SQLite tables, and retrieval is pure-Python BM25
with a phrase boost. PDF extraction uses the optional `pypdf` package when it
is installed; every other supported format is plain text.

This module never executes tools or touches the laptop. It only reads/writes
NEXUS's own knowledge tables.
"""
import io
import json
import math
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.knowledge import KnowledgeChunk, KnowledgeDocument

try:  # optional, pure-Python PDF reader
    from pypdf import PdfReader
except Exception:  # pragma: no cover - exercised when pypdf is not installed
    PdfReader = None

# ---------- limits ----------
CHUNK_SIZE = 500
CHUNK_OVERLAP = 80
MAX_TITLE = 200
MAX_SOURCE_PATH = 500
MAX_TEXT_CHARS = 500_000
MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_QUERY_CHARS = 500
DEFAULT_TOP_K = 4
MAX_TOP_K = 15

ALLOWED_EXTENSIONS = ("txt", "md", "py", "json", "csv", "pdf")

# ---------- BM25 tuning ----------
BM25_K1 = 1.5
BM25_B = 0.75
PHRASE_BOOST = 1.5
TITLE_BOOST = 0.25

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_PARA_BREAK = re.compile(r"\n\s*\n")
_SENTENCE_END = re.compile(r"[.!?]\s")
_WS = re.compile(r"\s")


class KnowledgeError(Exception):
    """A validation or extraction problem with a user-facing message."""

    status_code = 422

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class KnowledgeNotFound(KnowledgeError):
    status_code = 404


# ---------------------------------------------------------------------------
# Schema (non-destructive, idempotent)
# ---------------------------------------------------------------------------
def ensure_schema(bind) -> None:
    """Create the two knowledge tables on new and existing databases."""
    KnowledgeDocument.__table__.create(bind=bind, checkfirst=True)
    KnowledgeChunk.__table__.create(bind=bind, checkfirst=True)


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------
def tokenize(text: str) -> List[str]:
    """Lowercase word tokens used by BM25, phrase matching and token counts."""
    return [m.group(0).casefold() for m in _TOKEN_RE.finditer(str(text or ""))]


def token_count(text: str) -> int:
    return len(tokenize(text))


def _normalize_text(text: Any) -> str:
    value = str(text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return value.strip()


def _clean_title(title: Any) -> str:
    value = " ".join(str(title or "").split())
    if not value:
        raise KnowledgeError("Title cannot be empty.")
    if len(value) > MAX_TITLE:
        raise KnowledgeError(f"Title is too long (max {MAX_TITLE} characters).")
    return value


def _clean_source(source_path: Any, default: str) -> str:
    value = " ".join(str(source_path or "").split()) or default
    if len(value) > MAX_SOURCE_PATH:
        raise KnowledgeError(f"Source path is too long (max {MAX_SOURCE_PATH} characters).")
    return value


def _safe_filename(filename: Any) -> str:
    raw = str(filename or "").replace("\\", "/")
    name = raw.rsplit("/", 1)[-1].strip()
    return name or "upload"


def pdf_supported() -> bool:
    return PdfReader is not None


def _extract_pdf(data: bytes) -> str:
    if PdfReader is None:
        raise KnowledgeError(
            "PDF support is not installed. Install the optional 'pypdf' package to ingest PDF files."
        )
    try:
        reader = PdfReader(io.BytesIO(data))
        if getattr(reader, "is_encrypted", False):
            try:
                unlocked = reader.decrypt("")
            except Exception:
                unlocked = 0
            if not unlocked:
                raise KnowledgeError("This PDF is password-protected, so its text cannot be extracted.")
        parts: List[str] = []
        for page in reader.pages:
            try:
                parts.append(page.extract_text() or "")
            except Exception:
                parts.append("")
        return "\n\n".join(part for part in parts if part.strip())
    except KnowledgeError:
        raise
    except Exception:
        raise KnowledgeError("Could not read this PDF file. It may be damaged or unsupported.") from None


# ---------------------------------------------------------------------------
# Overlapping chunker (~500 chars, ~80-char overlap, boundary-aware)
# ---------------------------------------------------------------------------
def _snap_chunk_end(text: str, start: int, candidate: int, chunk_size: int) -> int:
    """Prefer a paragraph/sentence/word boundary near the end of the window."""
    low = start + max(1, chunk_size // 2)
    if low >= candidate:
        low = start + 1

    last = None
    for match in _PARA_BREAK.finditer(text, low, candidate):
        last = match
    if last is not None and last.start() > start:
        return last.start()

    last = None
    for match in _SENTENCE_END.finditer(text, low, candidate):
        last = match
    if last is not None:
        end = last.start() + 1
        if end > start:
            return end

    newline = text.rfind("\n", low, candidate)
    if newline > start:
        return newline

    last = None
    for match in _WS.finditer(text, low, candidate):
        last = match
    if last is not None and last.start() > start:
        return last.start()

    return candidate


def _overlap_start(text: str, start: int, end: int, overlap: int) -> int:
    """Where the next chunk starts: inside the previous chunk's tail if possible."""
    if overlap <= 0:
        return end
    window_start = max(start + 1, end - overlap)

    # Prefer a clean sentence/paragraph start inside the overlap window.
    best: Optional[int] = None
    for pattern in (_PARA_BREAK, _SENTENCE_END):
        for match in pattern.finditer(text, window_start, end):
            pos = match.end()
            while pos < end and text[pos].isspace():
                pos += 1
            if window_start <= pos < end and (best is None or pos < best):
                best = pos
    if best is not None:
        return best

    # Otherwise start at the next whole word inside the overlap window.
    pos = window_start
    if pos > start and not text[pos - 1].isspace() and not text[pos].isspace():
        while pos < end and not text[pos].isspace():
            pos += 1
    while pos < end and text[pos].isspace():
        pos += 1
    if pos >= end:
        return window_start
    return pos


def chunk_text(text: Any, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> List[Dict[str, Any]]:
    """Split text into overlapping chunks that respect paragraph/sentence boundaries.

    Each chunk is at most `chunk_size` characters. Consecutive chunks share up
    to `overlap` characters from the previous chunk so answers do not lose
    context across a boundary. Returns `{content, char_start, char_end}` dicts.
    """
    normalized = _normalize_text(text)
    if not normalized:
        return []
    chunk_size = int(chunk_size)
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    overlap = max(0, min(int(overlap), chunk_size - 1))

    n = len(normalized)
    chunks: List[Dict[str, Any]] = []
    pos = 0
    while pos < n:
        while pos < n and normalized[pos].isspace():
            pos += 1
        if pos >= n:
            break
        start = pos
        candidate = min(n, start + chunk_size)
        end = n if candidate >= n else _snap_chunk_end(normalized, start, candidate, chunk_size)
        if end <= start:
            end = candidate
        content = normalized[start:end].strip()
        if content:
            chunks.append({"content": content, "char_start": start, "char_end": end})
        if end >= n:
            break
        next_pos = _overlap_start(normalized, start, end, overlap)
        if next_pos <= start:
            next_pos = min(end, start + 1)
        pos = next_pos
    return chunks


# ---------------------------------------------------------------------------
# Write path: ingest / list / delete
# ---------------------------------------------------------------------------
def document_view(row: KnowledgeDocument) -> Dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "source_path": row.source_path,
        "file_type": row.file_type,
        "chunk_count": row.chunk_count,
        "char_count": row.char_count,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _store_document(db: Session, title: str, source_path: str, file_type: str, text: Any) -> KnowledgeDocument:
    normalized = _normalize_text(text)
    if not normalized:
        raise KnowledgeError("Text cannot be empty.")
    if len(normalized) > MAX_TEXT_CHARS:
        raise KnowledgeError(f"Document is too large (max {MAX_TEXT_CHARS:,} characters).")
    pieces = chunk_text(normalized)
    if not pieces:
        raise KnowledgeError("No readable text was found to index.")

    doc = KnowledgeDocument(
        title=title,
        source_path=source_path,
        file_type=file_type,
        chunk_count=len(pieces),
        char_count=len(normalized),
    )
    db.add(doc)
    db.flush()
    for index, piece in enumerate(pieces, 1):
        metadata = {
            "file_type": file_type,
            "source_path": source_path,
            "char_start": piece["char_start"],
            "char_end": piece["char_end"],
        }
        db.add(KnowledgeChunk(
            document_id=doc.id,
            chunk_index=index,
            content=piece["content"],
            token_count=token_count(piece["content"]),
            metadata_json=json.dumps(metadata, ensure_ascii=False),
        ))
    db.commit()
    db.refresh(doc)
    return doc


def ingest_text(db: Session, title: Any, text: Any, source_path: Optional[str] = None) -> KnowledgeDocument:
    """Index a raw note / pasted text as a new document."""
    clean_title = _clean_title(title)
    source = _clean_source(source_path, "note")
    return _store_document(db, clean_title, source, "txt", text)


def ingest_upload(db: Session, filename: Any, data: bytes, title: Optional[str] = None) -> KnowledgeDocument:
    """Validate, extract and index an uploaded file (.txt/.md/.py/.json/.csv/.pdf)."""
    name = _safe_filename(filename)
    ext = name.rsplit(".", 1)[1].lower() if "." in name else ""
    if ext not in ALLOWED_EXTENSIONS:
        shown = f" .{ext}" if ext else ""
        allowed = ", ".join("." + e for e in ALLOWED_EXTENSIONS)
        raise KnowledgeError(f"Unsupported file type{shown}. Allowed types: {allowed}.")
    raw = bytes(data or b"")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise KnowledgeError(f"File is too large (max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")
    if not raw:
        raise KnowledgeError("The uploaded file is empty.")

    if ext == "pdf":
        text = _extract_pdf(raw)
    else:
        if b"\x00" in raw[:4096]:
            raise KnowledgeError("This looks like a binary file, not readable text.")
        text = raw.decode("utf-8-sig", errors="replace")

    text = _normalize_text(text)
    if not text:
        raise KnowledgeError("No readable text was found in this file.")

    stem = name.rsplit(".", 1)[0].strip() if "." in name else name
    if str(title or "").strip():
        clean_title = _clean_title(title)
    else:
        clean_title = _clean_title(stem or name or "upload")
    source = _clean_source(name, "uploaded")
    return _store_document(db, clean_title, source, ext, text)


def list_documents(db: Session) -> List[Dict[str, Any]]:
    rows = list(db.scalars(
        select(KnowledgeDocument).order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id.desc())
    ).all())
    return [document_view(row) for row in rows]


def delete_document(db: Session, doc_id: int) -> None:
    """Remove a document and all of its chunks (explicit cascade + FK)."""
    row = db.get(KnowledgeDocument, int(doc_id))
    if row is None:
        raise KnowledgeNotFound("Document not found")
    db.execute(delete(KnowledgeChunk).where(KnowledgeChunk.document_id == row.id))
    db.delete(row)
    db.commit()


# ---------------------------------------------------------------------------
# Retrieval: pure-Python BM25 + phrase + title boost
# ---------------------------------------------------------------------------
def _contains_sequence(haystack: List[str], needle: List[str]) -> bool:
    span = len(needle)
    if not span or span > len(haystack):
        return False
    first = needle[0]
    for i in range(len(haystack) - span + 1):
        if haystack[i] == first and haystack[i:i + span] == needle:
            return True
    return False


def _rank_chunks(rows: List[Tuple[KnowledgeChunk, KnowledgeDocument]],
                 query_tokens: List[str], top_k: int) -> List[Dict[str, Any]]:
    if not rows or not query_tokens:
        return []
    tokenized = [(chunk, doc, tokenize(chunk.content)) for chunk, doc in rows]
    n = len(tokenized)
    df: Counter = Counter()
    for _chunk, _doc, tokens in tokenized:
        for term in set(tokens):
            df[term] += 1
    total_len = sum(len(tokens) for _chunk, _doc, tokens in tokenized)
    avg_len = (total_len / n) if total_len else 1.0
    unique_query = list(dict.fromkeys(query_tokens))

    hits: List[Dict[str, Any]] = []
    for chunk, doc, tokens in tokenized:
        if not tokens:
            continue
        tf = Counter(tokens)
        score = 0.0
        for term in unique_query:
            freq = tf.get(term, 0)
            if not freq:
                continue
            doc_freq = df.get(term, 0)
            idf = math.log(1.0 + (n - doc_freq + 0.5) / (doc_freq + 0.5))
            denom = freq + BM25_K1 * (1.0 - BM25_B + BM25_B * len(tokens) / avg_len)
            score += idf * (freq * (BM25_K1 + 1.0)) / denom
        if score <= 0.0:
            continue

        # Phrase boost: an exact in-order match beats the same words scattered.
        if len(query_tokens) >= 2 and _contains_sequence(tokens, query_tokens):
            score += PHRASE_BOOST * len(query_tokens)

        # Small title boost so a title match can break close ties.
        title_tokens = set(tokenize(doc.title))
        if title_tokens:
            score += TITLE_BOOST * sum(1 for term in unique_query if term in title_tokens)

        hit = {
            "document_id": doc.id,
            "title": doc.title,
            "source_path": doc.source_path,
            "file_type": doc.file_type,
            "chunk_index": chunk.chunk_index,
            "content": chunk.content,
            "token_count": chunk.token_count,
            "score": score,
            "citation": f"[{doc.title} #{chunk.chunk_index}]",
        }
        hits.append(hit)

    hits.sort(key=lambda item: (-item["score"], item["document_id"], item["chunk_index"]))
    results = []
    for hit in hits[:top_k]:
        hit = dict(hit)
        hit["score"] = round(float(hit["score"]), 4)
        results.append(hit)
    return results


def search(db: Session, query: Any, top_k: Any = DEFAULT_TOP_K) -> Dict[str, Any]:
    """Query the local index and return ranked excerpts with citations."""
    text = " ".join(str(query or "").split())
    if not text:
        raise KnowledgeError("Search query cannot be empty.")
    if len(text) > MAX_QUERY_CHARS:
        raise KnowledgeError(f"Search query is too long (max {MAX_QUERY_CHARS} characters).")
    try:
        limit = int(top_k)
    except (TypeError, ValueError):
        limit = DEFAULT_TOP_K
    limit = max(1, min(limit, MAX_TOP_K))

    tokens = tokenize(text)
    if not tokens:
        raise KnowledgeError("Search query needs at least one searchable word.")

    rows = list(db.execute(
        select(KnowledgeChunk, KnowledgeDocument)
        .join(KnowledgeDocument, KnowledgeChunk.document_id == KnowledgeDocument.id)
        .order_by(KnowledgeChunk.document_id, KnowledgeChunk.chunk_index)
    ).all())
    results = _rank_chunks(rows, tokens, limit)
    return {"query": text, "top_k": limit, "count": len(results), "results": results}
