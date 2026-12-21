"""Quick Capture Inbox API (Phase 7 Step 2).

All classification, validation, tag parsing, filtering and RAG synchronization
live in `app.services.capture_service`; these routes only translate HTTP.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.capture import CaptureCreate, CaptureListOut, CaptureOut, CaptureUpdate
from app.services import capture_service as svc

router = APIRouter(prefix="/api/captures", tags=["Captures"])


def _http(exc: svc.CaptureError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("", response_model=CaptureListOut)
def list_captures(
    q: Optional[str] = Query(default=None, max_length=200),
    kind: Optional[str] = Query(default=None),
    tag: Optional[str] = Query(default=None),
    include_archived: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    try:
        return svc.list_captures(
            db,
            q=q,
            kind=kind,
            tag=tag,
            include_archived=include_archived,
        )
    except svc.CaptureError as exc:
        raise _http(exc) from None


@router.post("", response_model=CaptureOut, status_code=status.HTTP_201_CREATED)
def create_capture(data: CaptureCreate, db: Session = Depends(get_db)):
    try:
        return svc.create_capture(
            db,
            kind=data.kind,
            title=data.title,
            content=data.content,
            url=data.url,
            tags=data.tags,
            pinned=data.pinned,
            source="desktop",
        )
    except svc.CaptureError as exc:
        raise _http(exc) from None


@router.patch("/{capture_id}", response_model=CaptureOut)
def update_capture(capture_id: int, data: CaptureUpdate, db: Session = Depends(get_db)):
    changes = data.model_dump(exclude_unset=True)
    try:
        return svc.update_capture(db, capture_id, **changes)
    except svc.CaptureError as exc:
        raise _http(exc) from None


@router.delete("/{capture_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_capture(capture_id: int, db: Session = Depends(get_db)):
    try:
        svc.delete_capture(db, capture_id)
    except svc.CaptureError as exc:
        raise _http(exc) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)
