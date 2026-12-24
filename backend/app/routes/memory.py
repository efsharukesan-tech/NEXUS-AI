"""Temporal Personal Memory Graph API (Phase 8 Step 2).

Thin HTTP layer: all normalization, secret scanning, conflict handling and
time-travel logic live in `app.services.memory_graph_service`.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.memory_graph import (
    MemoryAsOfOut,
    MemoryExtractIn,
    MemoryExtractOut,
    MemoryFactCreate,
    MemoryFactsOut,
    MemoryGraphOut,
    MemoryIngestCaptureIn,
    MemoryIngestCaptureOut,
    MemoryRetractIn,
    MemoryTimelineOut,
    MemoryWriteOut,
)
from app.services import memory_graph_service as svc

router = APIRouter(prefix="/api/memory", tags=["Memory"])


def _http(exc: svc.MemoryGraphError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/facts", response_model=MemoryFactsOut)
def list_facts(
    status_filter: str = Query(default="active", alias="status"),
    subject: str = Query(default=""),
    entity_type: str = Query(default=""),
    tag: str = Query(default=""),
    q: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    try:
        return svc.list_memory_facts(
            db,
            status=status_filter,
            subject=subject,
            entity_type=entity_type,
            tag=tag,
            q=q,
            limit=limit,
        )
    except svc.MemoryGraphError as exc:
        raise _http(exc) from None


@router.post("/facts", response_model=MemoryWriteOut, status_code=status.HTTP_201_CREATED)
def create_fact(data: MemoryFactCreate, db: Session = Depends(get_db)):
    try:
        result = svc.add_memory_fact(
            db,
            data.subject,
            data.predicate,
            data.object_value,
            entity_type=data.entity_type,
            cardinality=data.cardinality,
            source_type=data.source_type,
            source_id=data.source_id,
            source_excerpt=data.source_excerpt,
            confidence=data.confidence,
            tags=data.tags,
            valid_from=data.valid_from,
            supersede_existing=data.supersede_existing,
        )
    except svc.MemoryGraphError as exc:
        raise _http(exc) from None
    if result.get("status") == "conflict":
        payload = dict(result)
        payload.setdefault("detail", payload.get("message") or "Memory conflict")
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content=payload)
    return result


@router.post("/facts/{fact_id}/retract")
def retract_fact(
    fact_id: int,
    data: Optional[MemoryRetractIn] = None,
    db: Session = Depends(get_db),
):
    try:
        return svc.retract_memory_fact(
            db,
            fact_id,
            reason=data.reason if data is not None else None,
        )
    except svc.MemoryGraphError as exc:
        raise _http(exc) from None


@router.get("/as-of", response_model=MemoryAsOfOut)
def facts_as_of(
    at: str = Query(...),
    q: str = Query(default=""),
    subject: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    try:
        return svc.query_facts_as_of(db, at, q=q, subject=subject, limit=limit)
    except svc.MemoryGraphError as exc:
        raise _http(exc) from None


@router.get("/timeline", response_model=MemoryTimelineOut)
def fact_timeline(
    subject: str = Query(default=""),
    predicate: str = Query(default=""),
    fact_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
):
    try:
        return svc.get_fact_timeline(db, subject=subject, predicate=predicate, fact_id=fact_id)
    except svc.MemoryGraphError as exc:
        raise _http(exc) from None


@router.get("/graph", response_model=MemoryGraphOut)
def memory_graph(
    subject: str = Query(default=""),
    db: Session = Depends(get_db),
):
    try:
        return svc.get_graph_overview(db, subject=subject)
    except svc.MemoryGraphError as exc:
        raise _http(exc) from None


@router.post("/extract", response_model=MemoryExtractOut)
def extract_facts(data: MemoryExtractIn, db: Session = Depends(get_db)):
    try:
        candidates = svc.extract_candidate_facts(data.text)
    except svc.MemoryGraphError as exc:
        raise _http(exc) from None
    return {"candidates": candidates, "count": len(candidates)}


@router.post("/ingest-capture/{capture_id}", response_model=MemoryIngestCaptureOut)
def ingest_capture(
    capture_id: int,
    data: Optional[MemoryIngestCaptureIn] = None,
    db: Session = Depends(get_db),
):
    apply = bool(data.apply) if data is not None else False
    supersede = bool(data.supersede_existing) if data is not None else False
    try:
        return svc.extract_from_capture(
            db,
            capture_id,
            apply=apply,
            supersede_existing=supersede,
        )
    except svc.MemoryGraphError as exc:
        raise _http(exc) from None
