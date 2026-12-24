"""Temporal Personal Memory Graph service (Phase 8 Step 2).

Deterministic, offline, time-aware personal memory:

- Additive, non-destructive SQLite schema (`memory_facts`, `memory_edges`).
- Conflict-safe superseding for `cardinality="single"` facts. Conflicting writes
  never silently overwrite: callers must opt in with `supersede_existing=True`.
- Historical validity is explicit via `valid_from` / `valid_to`, so as-of
  queries and timelines stay correct after superseding and retraction.
- Every user-supplied text field is scanned with
  `clipboard_service.scan_and_redact_secrets` BEFORE any row is constructed or
  written. Credential-like content is rejected with a domain error (HTTP 400)
  that carries only rule labels — never the raw value.
- Zero extra dependencies, zero LLM calls, zero network calls.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.models.capture import CaptureItem
from app.models.memory_graph import MemoryEdge, MemoryFact
from app.services.clipboard_service import scan_and_redact_secrets

ENTITY_TYPES = ("preference", "decision", "project", "tool", "person", "schedule", "note")
CARDINALITIES = ("single", "multi")
STATUSES = ("active", "superseded", "retracted")
SOURCE_TYPES = ("manual", "capture", "mcp", "reminder")
EDGE_RELATIONS = ("supersedes", "related_to", "depends_on", "contradicts")

MAX_SUBJECT_CHARS = 200
MAX_PREDICATE_CHARS = 200
MAX_OBJECT_CHARS = 2000
MAX_EXCERPT_CHARS = 240
MAX_TAGS = 20
MAX_TAG_CHARS = 40
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


# ---------------------------------------------------------------------------
# Domain errors (mapped to HTTP status codes by the route layer)
# ---------------------------------------------------------------------------
class MemoryGraphError(Exception):
    """Base error with a safe user-facing message."""

    status_code = 400

    def __init__(self, message: str, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class MemoryValidationError(MemoryGraphError):
    status_code = 400


class MemorySecretError(MemoryGraphError):
    status_code = 400


class MemoryNotFound(MemoryGraphError):
    status_code = 404


# ---------------------------------------------------------------------------
# Time helpers — store naive UTC in SQLite, expose `...Z` ISO strings
# ---------------------------------------------------------------------------
def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _to_utc_naive(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    aware = _as_utc(value)
    return aware.isoformat().replace("+00:00", "Z")


def parse_datetime(raw: Any) -> datetime:
    """Parse ISO-8601 (naive, offset or `Z`) into naive UTC.

    Naive timestamps are interpreted as UTC for consistent comparisons.
    """
    if isinstance(raw, datetime):
        return _to_utc_naive(raw)  # type: ignore[return-value]
    if raw is None:
        raise MemoryValidationError("A timestamp is required.")
    text = str(raw).strip()
    if not text:
        raise MemoryValidationError("A timestamp is required.")
    candidate = text
    if candidate.endswith(("Z", "z")):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        raise MemoryValidationError(
            "Invalid timestamp. Use an ISO-8601 value such as 2026-01-31T09:00:00Z."
        ) from None
    if parsed.tzinfo is None:
        return parsed
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Normalization, validation & secret hygiene
# ---------------------------------------------------------------------------
def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return re.sub(r"\s+", " ", value.replace("\x00", "")).strip()


def _clean_multiline(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return value.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _norm_key(value: Any) -> str:
    """Lowercase, trim and collapse internal whitespace."""
    return _clean_text(value).lower()


def _scan_fields(fields: Iterable[Tuple[str, Any]]) -> None:
    """Reject credential-like content in any field; never return raw matches."""
    labels: List[str] = []
    for _name, value in fields:
        if value is None:
            continue
        text = value if isinstance(value, str) else str(value)
        if not text:
            continue
        result = scan_and_redact_secrets(text)
        if result.get("has_secret"):
            for label in result.get("labels") or []:
                labels.append(str(label))
    if labels:
        unique = ", ".join(sorted(set(labels)))
        raise MemorySecretError(
            "Blocked: credential-like content was detected "
            f"({unique}). Nothing was stored or logged."
        )


def _clean_tags(tags: Any) -> List[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raw_items: Sequence[Any] = [part for part in tags.split(",")]
    elif isinstance(tags, (list, tuple, set)):
        raw_items = list(tags)
    else:
        raise MemoryValidationError("tags must be a list of short labels.")
    cleaned: List[str] = []
    for item in raw_items:
        tag = _clean_text(item).lower().lstrip("#")
        if not tag:
            continue
        if len(tag) > MAX_TAG_CHARS:
            raise MemoryValidationError(f"Tags must be at most {MAX_TAG_CHARS} characters.")
        if tag not in cleaned:
            cleaned.append(tag)
    if len(cleaned) > MAX_TAGS:
        raise MemoryValidationError(f"At most {MAX_TAGS} tags are allowed.")
    return cleaned


def _load_tags(raw: Any) -> List[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return []
    if isinstance(parsed, list):
        return [str(item) for item in parsed if str(item).strip()]
    return []


def _clamp_limit(limit: Any, default: int = DEFAULT_LIMIT) -> int:
    try:
        number = int(limit)
    except (TypeError, ValueError):
        number = default
    return max(1, min(number, MAX_LIMIT))


def _validate_choice(value: Any, choices: Sequence[str], label: str, default: str) -> str:
    cleaned = _clean_text(value).lower()
    if not cleaned:
        cleaned = default
    if cleaned not in choices:
        raise MemoryValidationError(
            f"Invalid {label}. Expected one of: {', '.join(choices)}."
        )
    return cleaned


# ---------------------------------------------------------------------------
# Schema migration — additive only, never drops or seeds
# ---------------------------------------------------------------------------
def ensure_memory_graph_schema(engine: Engine) -> None:
    """Non-destructively create `memory_facts` and `memory_edges` if missing."""
    MemoryFact.__table__.create(bind=engine, checkfirst=True)
    MemoryEdge.__table__.create(bind=engine, checkfirst=True)


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------
def fact_view(row: MemoryFact) -> Dict[str, Any]:
    return {
        "id": row.id,
        "subject": row.subject,
        "subject_key": row.subject_key,
        "predicate": row.predicate,
        "predicate_key": row.predicate_key,
        "object_value": row.object_value,
        "entity_type": row.entity_type,
        "cardinality": row.cardinality,
        "status": row.status,
        "valid_from": _iso(row.valid_from),
        "valid_to": _iso(row.valid_to),
        "superseded_by_id": row.superseded_by_id,
        "source_type": row.source_type,
        "source_id": row.source_id,
        "source_excerpt": row.source_excerpt,
        "confidence": float(row.confidence if row.confidence is not None else 1.0),
        "tags": _load_tags(row.tags_json),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _edge_view(row: MemoryEdge) -> Dict[str, Any]:
    return {
        "id": row.id,
        "from_fact_id": row.from_fact_id,
        "to_fact_id": row.to_fact_id,
        "relation": row.relation,
        "note": row.note,
        "created_at": _iso(row.created_at),
    }


# ---------------------------------------------------------------------------
# Writes: add / supersede / retract
# ---------------------------------------------------------------------------
def add_memory_fact(
    db: Session,
    subject: str,
    predicate: str,
    object_value: str,
    *,
    entity_type: str = "note",
    cardinality: Optional[str] = None,
    source_type: str = "manual",
    source_id: Optional[int] = None,
    source_excerpt: Optional[str] = None,
    confidence: float = 1.0,
    tags: Optional[Sequence[str]] = None,
    valid_from: Any = None,
    supersede_existing: bool = False,
) -> Dict[str, Any]:
    """Add a time-bounded fact with duplicate detection and conflict-safe superseding.

    Returns a dict whose `status` is one of:
    - ``created``: new active fact inserted
    - ``duplicate``: an active exact duplicate already exists (no write)
    - ``conflict``: single-cardinality conflict and `supersede_existing=False` (no write)
    - ``superseded``: prior active fact(s) superseded atomically and new fact inserted
    """
    clean_subject = _clean_text(subject)
    clean_predicate = _clean_text(predicate)
    clean_object = _clean_text(object_value)
    clean_excerpt_raw = _clean_multiline(source_excerpt)

    _scan_fields(
        (
            ("subject", clean_subject),
            ("predicate", clean_predicate),
            ("object_value", clean_object),
            ("source_excerpt", clean_excerpt_raw),
            ("tags", ",".join(_clean_tags(tags))),
        )
    )

    if not clean_subject:
        raise MemoryValidationError("subject is required.")
    if not clean_predicate:
        raise MemoryValidationError("predicate is required.")
    if not clean_object:
        raise MemoryValidationError("object_value is required.")
    if len(clean_subject) > MAX_SUBJECT_CHARS:
        raise MemoryValidationError(f"subject must be at most {MAX_SUBJECT_CHARS} characters.")
    if len(clean_predicate) > MAX_PREDICATE_CHARS:
        raise MemoryValidationError(f"predicate must be at most {MAX_PREDICATE_CHARS} characters.")
    if len(clean_object) > MAX_OBJECT_CHARS:
        raise MemoryValidationError(f"object_value must be at most {MAX_OBJECT_CHARS} characters.")

    clean_entity = _validate_choice(entity_type, ENTITY_TYPES, "entity_type", "note")
    clean_cardinality = _validate_choice(cardinality, CARDINALITIES, "cardinality", "single")
    clean_source = _validate_choice(source_type, SOURCE_TYPES, "source_type", "manual")

    try:
        clean_confidence = float(confidence)
    except (TypeError, ValueError):
        raise MemoryValidationError("confidence must be a number between 0.0 and 1.0.") from None
    if clean_confidence < 0.0 or clean_confidence > 1.0:
        raise MemoryValidationError("confidence must be between 0.0 and 1.0.")

    if source_id is not None:
        try:
            source_id = int(source_id)
        except (TypeError, ValueError):
            raise MemoryValidationError("source_id must be an integer.") from None

    clean_excerpt = clean_excerpt_raw[:MAX_EXCERPT_CHARS] if clean_excerpt_raw else None
    clean_tags = _clean_tags(tags)
    now_naive = _to_utc_naive(_utcnow())
    start_naive = parse_datetime(valid_from) if valid_from is not None else now_naive
    subject_key = _norm_key(clean_subject)
    predicate_key = _norm_key(clean_predicate)

    # Exact active duplicate — return existing cleanly without writing.
    existing_active = list(
        db.scalars(
            select(MemoryFact)
            .where(MemoryFact.subject_key == subject_key)
            .where(MemoryFact.predicate_key == predicate_key)
            .where(MemoryFact.status == "active")
            .order_by(MemoryFact.valid_from.asc(), MemoryFact.id.asc())
        ).all()
    )
    for row in existing_active:
        if row.object_value == clean_object:
            return {
                "status": "duplicate",
                "created": False,
                "duplicate": True,
                "fact": fact_view(row),
                "conflicting_facts": [],
                "superseded_facts": [],
                "superseded_count": 0,
                "message": "An identical active fact already exists.",
            }

    conflicting: List[MemoryFact] = []
    if clean_cardinality == "single":
        conflicting = [row for row in existing_active if row.object_value != clean_object]
    if conflicting and not bool(supersede_existing):
        return {
            "status": "conflict",
            "created": False,
            "duplicate": False,
            "fact": None,
            "conflicting_facts": [fact_view(row) for row in conflicting],
            "superseded_facts": [],
            "superseded_count": 0,
            "message": (
                "A different active fact already exists for this subject and predicate. "
                "Choose Keep Existing or Supersede Old Fact."
            ),
        }

    # ---- Atomic write: insert new fact first (to obtain its id), then link/supersede ----
    new_row = MemoryFact(
        subject=clean_subject,
        subject_key=subject_key,
        predicate=clean_predicate,
        predicate_key=predicate_key,
        object_value=clean_object,
        entity_type=clean_entity,
        cardinality=clean_cardinality,
        status="active",
        valid_from=start_naive,
        valid_to=None,
        superseded_by_id=None,
        source_type=clean_source,
        source_id=source_id,
        source_excerpt=clean_excerpt,
        confidence=clean_confidence,
        tags_json=json.dumps(clean_tags, ensure_ascii=False),
        created_at=now_naive,
        updated_at=now_naive,
    )
    superseded_views: List[Dict[str, Any]] = []
    try:
        db.add(new_row)
        db.flush()
        for old in conflicting:
            old.status = "superseded"
            old.valid_to = start_naive
            old.superseded_by_id = new_row.id
            old.updated_at = now_naive
            db.add(
                MemoryEdge(
                    from_fact_id=new_row.id,
                    to_fact_id=old.id,
                    relation="supersedes",
                    note=f"{clean_subject} / {clean_predicate}: replaced '{old.object_value[:80]}'",
                    created_at=now_naive,
                )
            )
            superseded_views.append(fact_view(old))
        db.commit()
        db.refresh(new_row)
    except Exception:
        db.rollback()
        raise

    return {
        "status": "superseded" if superseded_views else "created",
        "created": True,
        "duplicate": False,
        "fact": fact_view(new_row),
        "conflicting_facts": [],
        "superseded_facts": superseded_views,
        "superseded_count": len(superseded_views),
        "message": (
            f"Saved and superseded {len(superseded_views)} previous fact(s)."
            if superseded_views
            else "Fact saved."
        ),
    }


def retract_memory_fact(
    db: Session,
    fact_id: int,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Soft-retract a fact, preserving every row and its history."""
    clean_reason = _clean_multiline(reason)
    _scan_fields((("reason", clean_reason),))
    try:
        target_id = int(fact_id)
    except (TypeError, ValueError):
        raise MemoryValidationError("fact_id must be an integer.") from None
    row = db.get(MemoryFact, target_id)
    if row is None:
        raise MemoryNotFound("Memory fact not found.")

    if row.status == "retracted":
        return {
            "status": "retracted",
            "changed": False,
            "fact": fact_view(row),
            "message": "Fact was already retracted.",
        }

    now_naive = _to_utc_naive(_utcnow())
    try:
        row.status = "retracted"
        if row.valid_to is None or _as_utc(row.valid_to) > _as_utc(now_naive):
            row.valid_to = now_naive
        row.updated_at = now_naive
        db.commit()
        db.refresh(row)
    except Exception:
        db.rollback()
        raise

    return {
        "status": "retracted",
        "changed": True,
        "fact": fact_view(row),
        "message": "Fact retracted. History was preserved.",
    }


# ---------------------------------------------------------------------------
# Reads: current / as-of / timeline / graph
# ---------------------------------------------------------------------------
def _matches_query(row: MemoryFact, q: str) -> bool:
    if not q:
        return True
    needle = q.lower()
    return any(
        needle in str(part or "").lower()
        for part in (row.subject, row.predicate, row.object_value)
    )


def list_memory_facts(
    db: Session,
    *,
    status: str = "active",
    q: str = "",
    subject: str = "",
    entity_type: str = "",
    tag: str = "",
    limit: int = DEFAULT_LIMIT,
) -> Dict[str, Any]:
    """List facts with optional status / subject / entity / tag / text filters."""
    clean_status = _clean_text(status).lower() or "active"
    if clean_status not in (*STATUSES, "all"):
        raise MemoryValidationError(
            "Invalid status. Expected one of: active, superseded, retracted, all."
        )
    clean_entity = _clean_text(entity_type).lower()
    if clean_entity and clean_entity not in ENTITY_TYPES:
        raise MemoryValidationError(
            f"Invalid entity_type. Expected one of: {', '.join(ENTITY_TYPES)}."
        )
    clean_q = _clean_text(q)
    clean_tag = _clean_text(tag).lower().lstrip("#")
    clean_subject_key = _norm_key(subject)
    safe_limit = _clamp_limit(limit)

    stmt = select(MemoryFact)
    if clean_status != "all":
        stmt = stmt.where(MemoryFact.status == clean_status)
    if clean_subject_key:
        stmt = stmt.where(MemoryFact.subject_key == clean_subject_key)
    if clean_entity:
        stmt = stmt.where(MemoryFact.entity_type == clean_entity)
    rows = list(
        db.scalars(
            stmt.order_by(MemoryFact.valid_from.desc(), MemoryFact.id.desc())
        ).all()
    )
    filtered: List[MemoryFact] = []
    for row in rows:
        if clean_q and not _matches_query(row, clean_q):
            continue
        if clean_tag and clean_tag not in _load_tags(row.tags_json):
            continue
        filtered.append(row)
        if len(filtered) >= safe_limit:
            break
    return {
        "facts": [fact_view(row) for row in filtered],
        "count": len(filtered),
        "status_filter": clean_status,
        "limit": safe_limit,
    }


def query_current_facts(
    db: Session,
    *,
    q: str = "",
    subject: str = "",
    entity_type: str = "",
    tag: str = "",
    limit: int = DEFAULT_LIMIT,
) -> Dict[str, Any]:
    """Return active facts only, with optional filters."""
    return list_memory_facts(
        db,
        status="active",
        q=q,
        subject=subject,
        entity_type=entity_type,
        tag=tag,
        limit=limit,
    )


def query_facts_as_of(
    db: Session,
    as_of_dt: Any,
    *,
    q: str = "",
    subject: str = "",
    limit: int = DEFAULT_LIMIT,
) -> Dict[str, Any]:
    """Return facts valid at an instant: valid_from <= t < valid_to (or open)."""
    instant = parse_datetime(as_of_dt)
    clean_q = _clean_text(q)
    clean_subject_key = _norm_key(subject)
    safe_limit = _clamp_limit(limit)

    stmt = (
        select(MemoryFact)
        .where(MemoryFact.valid_from <= instant)
        .where(or_(MemoryFact.valid_to.is_(None), MemoryFact.valid_to > instant))
    )
    if clean_subject_key:
        stmt = stmt.where(MemoryFact.subject_key == clean_subject_key)
    rows = list(
        db.scalars(
            stmt.order_by(MemoryFact.valid_from.desc(), MemoryFact.id.desc())
        ).all()
    )
    filtered = [row for row in rows if _matches_query(row, clean_q)][:safe_limit]
    return {
        "as_of": _iso(instant),
        "facts": [fact_view(row) for row in filtered],
        "count": len(filtered),
    }


def get_fact_timeline(
    db: Session,
    *,
    subject: str = "",
    predicate: str = "",
    fact_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Return the ordered evolution of fact groups with v1..vN labels."""
    anchor: Optional[MemoryFact] = None
    if fact_id is not None:
        try:
            anchor_id = int(fact_id)
        except (TypeError, ValueError):
            raise MemoryValidationError("fact_id must be an integer.") from None
        anchor = db.get(MemoryFact, anchor_id)
        if anchor is None:
            raise MemoryNotFound("Memory fact not found.")
        subject_key = anchor.subject_key
        predicate_key = anchor.predicate_key
    else:
        subject_key = _norm_key(subject)
        predicate_key = _norm_key(predicate)

    stmt = select(MemoryFact)
    if anchor is not None:
        stmt = stmt.where(MemoryFact.subject_key == subject_key).where(
            MemoryFact.predicate_key == predicate_key
        )
    else:
        if subject_key:
            stmt = stmt.where(MemoryFact.subject_key == subject_key)
        if predicate_key:
            stmt = stmt.where(MemoryFact.predicate_key == predicate_key)
    rows = list(
        db.scalars(
            stmt.order_by(
                MemoryFact.subject_key.asc(),
                MemoryFact.predicate_key.asc(),
                MemoryFact.valid_from.asc(),
                MemoryFact.id.asc(),
            )
        ).all()
    )

    groups: Dict[Tuple[str, str], List[MemoryFact]] = {}
    for row in rows:
        groups.setdefault((row.subject_key, row.predicate_key), []).append(row)

    chain: List[Dict[str, Any]] = []
    for (group_subject_key, group_predicate_key), group_rows in groups.items():
        previous_value: Optional[str] = None
        for index, row in enumerate(group_rows, start=1):
            item = fact_view(row)
            item.update(
                {
                    "version": f"v{index}",
                    "version_number": index,
                    "changed_from": previous_value,
                    "changed_to": row.object_value,
                    "is_current": row.status == "active",
                }
            )
            chain.append(item)
            previous_value = row.object_value

    single_group = len(groups) == 1
    first_row = rows[0] if rows and single_group else None
    return {
        "fact_id": anchor.id if anchor is not None else None,
        "subject": anchor.subject if anchor is not None else (first_row.subject if first_row else _clean_text(subject)),
        "predicate": anchor.predicate if anchor is not None else (first_row.predicate if first_row else _clean_text(predicate)),
        "chain": chain,
        "count": len(chain),
    }


def get_graph_overview(db: Session, *, subject: str = "") -> Dict[str, Any]:
    """Return lightweight graph nodes/edges plus status and conflict counters."""
    subject_key = _norm_key(subject)
    fact_stmt = select(MemoryFact).order_by(MemoryFact.id.asc())
    if subject_key:
        fact_stmt = fact_stmt.where(MemoryFact.subject_key == subject_key)
    rows = list(db.scalars(fact_stmt).all())
    nodes = [fact_view(row) for row in rows]
    node_ids = {row.id for row in rows}

    edge_stmt = select(MemoryEdge).order_by(MemoryEdge.id.asc())
    edges_all = list(db.scalars(edge_stmt).all())
    if subject_key:
        edges_all = [
            edge for edge in edges_all
            if edge.from_fact_id in node_ids and edge.to_fact_id in node_ids
        ]
    edges = [_edge_view(edge) for edge in edges_all]

    active_groups: Dict[Tuple[str, str], List[MemoryFact]] = {}
    for row in rows:
        if row.status == "active" and row.cardinality == "single":
            active_groups.setdefault((row.subject_key, row.predicate_key), []).append(row)
    active_conflicts = sum(
        1
        for group_rows in active_groups.values()
        if len({r.object_value for r in group_rows}) > 1
    )
    contradict_edges = sum(1 for edge in edges if edge["relation"] == "contradicts")

    counts = {
        "total": len(rows),
        "active": sum(1 for row in rows if row.status == "active"),
        "superseded": sum(1 for row in rows if row.status == "superseded"),
        "retracted": sum(1 for row in rows if row.status == "retracted"),
        "conflicts": active_conflicts + contradict_edges,
        "links": len(edges),
        "edges": len(edges),
    }
    return {"nodes": nodes, "edges": edges, "counts": counts}


# ---------------------------------------------------------------------------
# Deterministic offline extractor (regex only, zero LLM)
# ---------------------------------------------------------------------------
_SWITCH_RE = re.compile(
    r"\b(?:switched|migrated)\s+(?:the\s+)?(?P<subject>[A-Za-z0-9][A-Za-z0-9 _./-]{0,60}?)\s+"
    r"from\s+(?P<old>[^.\n;]+?)\s+to\s+(?P<new>[^.\n;]+)",
    re.IGNORECASE,
)
_PREFER_RE = re.compile(
    r"\b(?:i\s+)?prefer\s+(?P<new>[^.\n;]+?)\s+over\s+(?P<old>[^.\n;]+?)\s+"
    r"for\s+(?P<subject>[A-Za-z0-9][A-Za-z0-9 _./-]{0,60})",
    re.IGNORECASE,
)
_USE_FOR_RE = re.compile(
    r"\b(?:i\s+)?use\s+(?P<new>[^.\n;]+?)\s+for\s+"
    r"(?P<subject>[A-Za-z0-9][A-Za-z0-9 _./-]{0,60})",
    re.IGNORECASE,
)
_DECIDED_FOR_RE = re.compile(
    r"\bdecided\s+to\s+(?P<new>[^.\n;]+?)\s+for\s+"
    r"(?P<subject>[A-Za-z0-9][A-Za-z0-9 _./-]{0,60})",
    re.IGNORECASE,
)
_DECIDED_RE = re.compile(
    r"\bdecided\s+to\s+(?P<new>[^.\n;]+)",
    re.IGNORECASE,
)
_IS_NOW_RE = re.compile(
    r"(?:^|[.\n;]\s*|\b)(?P<subject>[A-Za-z][A-Za-z0-9 _./-]{0,60}?)\s+is\s+now\s+"
    r"(?P<new>[^.\n;]+)",
    re.IGNORECASE,
)
_DEADLINE_RE = re.compile(
    r"(?:^|[.\n;]\s*|\b)(?P<subject>[A-Za-z][A-Za-z0-9 _./-]{0,60}?)\s+deadline\s+is\s+"
    r"(?P<new>[^.\n;]+)",
    re.IGNORECASE,
)


def _clean_phrase(value: Any) -> str:
    text = _clean_text(value)
    text = text.strip("`'\"()[]{}")
    text = re.sub(r"^(?:the|a|an)\s+", "", text, flags=re.IGNORECASE)
    text = text.strip(" .,;:!?")
    text = text.strip("`'\"")
    return re.sub(r"\s+", " ", text).strip()


def _bounded_excerpt(value: str, limit: int = MAX_EXCERPT_CHARS) -> str:
    line = _clean_text(value)
    if len(line) > limit:
        return line[: limit - 1].rstrip() + "…"
    return line


_SENTENCE_SEGMENT_RE = re.compile(r"[^\n.!?;]+")


def extract_candidate_facts(text: Any) -> List[Dict[str, Any]]:
    """Extract candidate facts from free text using deterministic regex rules.

    Text is processed sentence-by-sentence so patterns never bleed across
    sentence boundaries. Raises `MemorySecretError` if the text contains
    credential-like content so no raw secret ever reaches a candidate.
    """
    raw = text if isinstance(text, str) else ""
    raw = raw.replace("\x00", "")
    _scan_fields((("text", raw),))
    if not raw.strip():
        return []

    candidates: List[Dict[str, Any]] = []
    seen: set[Tuple[str, str, str]] = set()

    def _add(
        *,
        rule: str,
        subject: Any,
        predicate: str,
        obj: Any,
        entity_type: str,
        segment: str,
        previous_value: Optional[str] = None,
        confidence: float = 0.7,
    ) -> None:
        clean_subject = _clean_phrase(subject)
        clean_object = _clean_phrase(obj)
        if not clean_subject or not clean_object:
            return
        if len(clean_subject) > MAX_SUBJECT_CHARS:
            clean_subject = clean_subject[:MAX_SUBJECT_CHARS]
        if len(clean_object) > MAX_OBJECT_CHARS:
            clean_object = clean_object[:MAX_OBJECT_CHARS]
        key = (_norm_key(clean_subject), _norm_key(predicate), clean_object)
        if key in seen:
            return
        seen.add(key)
        candidate: Dict[str, Any] = {
            "subject": clean_subject,
            "predicate": predicate,
            "object_value": clean_object,
            "entity_type": entity_type,
            "cardinality": "single",
            "confidence": confidence,
            "source_excerpt": _bounded_excerpt(segment),
            "matched_rule": rule,
        }
        if previous_value:
            cleaned_prev = _clean_phrase(previous_value)
            if cleaned_prev:
                candidate["previous_value"] = cleaned_prev
        # Final defensive validation: never return a secret-bearing candidate.
        _scan_fields(
            (
                ("subject", candidate["subject"]),
                ("object_value", candidate["object_value"]),
                ("source_excerpt", candidate["source_excerpt"]),
            )
        )
        candidates.append(candidate)

    for segment_match in _SENTENCE_SEGMENT_RE.finditer(raw):
        segment = segment_match.group(0).strip()
        if len(segment) < 4:
            continue
        lower_segment = segment.lower()

        for match in _SWITCH_RE.finditer(segment):
            _add(
                rule="switched_from_to",
                subject=match.group("subject"),
                predicate="uses",
                obj=match.group("new"),
                entity_type="tool",
                segment=segment,
                previous_value=match.group("old"),
            )

        for match in _PREFER_RE.finditer(segment):
            _add(
                rule="prefer_over_for",
                subject=match.group("subject"),
                predicate="prefers",
                obj=match.group("new"),
                entity_type="preference",
                segment=segment,
                previous_value=match.group("old"),
            )

        for match in _USE_FOR_RE.finditer(segment):
            # Avoid double-extracting the verb from "decided to use X for Y".
            prefix = segment[: match.start()].lower()
            if prefix.rstrip().endswith("decided to"):
                continue
            _add(
                rule="use_for",
                subject=match.group("subject"),
                predicate="uses",
                obj=match.group("new"),
                entity_type="tool",
                segment=segment,
            )

        decided_for_matches = list(_DECIDED_FOR_RE.finditer(segment))
        covered_decided_spans: List[Tuple[int, int]] = [
            (m.start(), m.end()) for m in decided_for_matches
        ]
        for match in decided_for_matches:
            _add(
                rule="decided_to_for",
                subject=match.group("subject"),
                predicate="decided",
                obj=match.group("new"),
                entity_type="decision",
                segment=segment,
            )
        if "decided to" in lower_segment:
            for match in _DECIDED_RE.finditer(segment):
                if any(start <= match.start() < end for start, end in covered_decided_spans):
                    continue
                _add(
                    rule="decided_to",
                    subject="general",
                    predicate="decided",
                    obj=match.group("new"),
                    entity_type="decision",
                    segment=segment,
                )

        for match in _DEADLINE_RE.finditer(segment):
            _add(
                rule="deadline_is",
                subject=match.group("subject"),
                predicate="deadline",
                obj=match.group("new"),
                entity_type="schedule",
                segment=segment,
                confidence=0.8,
            )

        for match in _IS_NOW_RE.finditer(segment):
            _add(
                rule="is_now",
                subject=match.group("subject"),
                predicate="status",
                obj=match.group("new"),
                entity_type="project",
                segment=segment,
            )

    return candidates


def extract_from_capture(
    db: Session,
    capture_id: int,
    *,
    apply: bool = False,
    supersede_existing: bool = False,
) -> Dict[str, Any]:
    """Preview (`apply=False`, default) or apply facts extracted from a capture."""
    try:
        target_id = int(capture_id)
    except (TypeError, ValueError):
        raise MemoryValidationError("capture_id must be an integer.") from None
    capture = db.get(CaptureItem, target_id)
    if capture is None:
        raise MemoryNotFound("Capture not found.")

    title = _clean_text(capture.title)
    content = capture.content or ""
    combined = content if not title else f"{title}\n{content}"
    candidates = extract_candidate_facts(combined)

    counts = {
        "candidates": len(candidates),
        "created": 0,
        "duplicate": 0,
        "conflict": 0,
        "superseded": 0,
        "error": 0,
    }
    results: List[Dict[str, Any]] = []
    if not apply:
        return {
            "capture_id": target_id,
            "capture_title": title,
            "applied": False,
            "candidates": candidates,
            "count": len(candidates),
            "results": [],
            "counts": counts,
        }

    for candidate in candidates:
        try:
            outcome = add_memory_fact(
                db,
                candidate["subject"],
                candidate["predicate"],
                candidate["object_value"],
                entity_type=candidate.get("entity_type") or "note",
                cardinality=candidate.get("cardinality") or "single",
                source_type="capture",
                source_id=target_id,
                source_excerpt=candidate.get("source_excerpt"),
                confidence=candidate.get("confidence", 0.7),
                tags=["extracted"],
                supersede_existing=bool(supersede_existing),
            )
            outcome_status = str(outcome.get("status") or "error")
            if outcome_status in counts and outcome_status != "candidates":
                counts[outcome_status] += 1
            results.append({"candidate": candidate, "result": outcome})
        except MemoryGraphError as exc:
            counts["error"] += 1
            results.append(
                {
                    "candidate": candidate,
                    "result": {
                        "status": "error",
                        "created": False,
                        "error": str(exc),
                    },
                }
            )

    return {
        "capture_id": target_id,
        "capture_title": title,
        "applied": True,
        "candidates": candidates,
        "count": len(candidates),
        "results": results,
        "counts": counts,
    }
