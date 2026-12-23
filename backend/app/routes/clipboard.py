"""Opt-In Smart Clipboard & Error Watchman API (Phase 7 Step 6).

All analysis is deterministic and offline. Background polling is double-gated
OFF by default; manual paste analysis works even when watching is disabled.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.clipboard import (
    ClipboardAnalyzeIn,
    ClipboardAnalyzeOut,
    ClipboardDeleteOut,
    ClipboardDiagnoseOut,
    ClipboardEventOut,
    ClipboardEventsOut,
    ClipboardFormatJsonOut,
    ClipboardPurgeOut,
    ClipboardSaveInboxOut,
    ClipboardSettingsOut,
    ClipboardSettingsUpdate,
)
from app.services import clipboard_service as svc

router = APIRouter(prefix="/api/clipboard", tags=["Clipboard"])


def _http(exc: svc.ClipboardError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/settings", response_model=ClipboardSettingsOut)
def get_clipboard_settings(db: Session = Depends(get_db)):
    return svc.get_settings(db)


@router.patch("/settings", response_model=ClipboardSettingsOut)
def update_clipboard_settings(
    payload: ClipboardSettingsUpdate, db: Session = Depends(get_db)
):
    try:
        return svc.update_settings(db, payload.model_dump(exclude_unset=True))
    except svc.ClipboardError as exc:
        raise _http(exc) from None


@router.post("/analyze", response_model=ClipboardAnalyzeOut)
def analyze_clipboard(
    payload: ClipboardAnalyzeIn, db: Session = Depends(get_db)
):
    try:
        return svc.analyze_text(
            db,
            payload.text,
            source_app=payload.source_app,
            save=payload.save,
        )
    except svc.ClipboardError as exc:
        raise _http(exc) from None


@router.get("/events", response_model=ClipboardEventsOut)
def list_clipboard_events(
    kind: Optional[str] = Query(None, max_length=40),
    status: Optional[str] = Query(None, max_length=40),
    include_dismissed: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    try:
        return svc.list_events(
            db,
            kind=kind,
            status=status,
            include_dismissed=include_dismissed,
            limit=limit,
        )
    except svc.ClipboardError as exc:
        raise _http(exc) from None


@router.post("/events/{event_id}/format-json", response_model=ClipboardFormatJsonOut)
def format_clipboard_event_json(event_id: int, db: Session = Depends(get_db)):
    try:
        return svc.format_event_json(db, event_id)
    except svc.ClipboardError as exc:
        raise _http(exc) from None


@router.post("/events/{event_id}/save-inbox", response_model=ClipboardSaveInboxOut)
def save_clipboard_event_inbox(event_id: int, db: Session = Depends(get_db)):
    try:
        return svc.save_event_to_inbox(db, event_id)
    except svc.ClipboardError as exc:
        raise _http(exc) from None


@router.post("/events/{event_id}/diagnose", response_model=ClipboardDiagnoseOut)
def diagnose_clipboard_event(event_id: int, db: Session = Depends(get_db)):
    try:
        return svc.diagnose_event(db, event_id)
    except svc.ClipboardError as exc:
        raise _http(exc) from None


@router.post("/events/{event_id}/dismiss", response_model=ClipboardEventOut)
def dismiss_clipboard_event(event_id: int, db: Session = Depends(get_db)):
    try:
        return svc.dismiss_event(db, event_id)
    except svc.ClipboardError as exc:
        raise _http(exc) from None


@router.delete("/events/{event_id}", response_model=ClipboardDeleteOut)
def delete_clipboard_event(event_id: int, db: Session = Depends(get_db)):
    try:
        return svc.delete_event(db, event_id)
    except svc.ClipboardError as exc:
        raise _http(exc) from None


@router.post("/purge", response_model=ClipboardPurgeOut)
def purge_clipboard_events(db: Session = Depends(get_db)):
    return svc.purge_events(db)
