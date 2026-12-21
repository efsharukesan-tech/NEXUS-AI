"""Event-Driven Trigger Chains API (Phase 7 Step 3).

All validation, recursion guards, cooldown deduplication, read-only folder
threshold checks, and action handlers live in `app.services.trigger_service`.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.trigger import (
    EvaluateFoldersOut,
    TriggerCreate,
    TriggerExecutionOut,
    TriggerOut,
    TriggerTestFireIn,
    TriggerTestFireOut,
    TriggerUpdate,
)
from app.services import trigger_service as svc

router = APIRouter(prefix="/api/triggers", tags=["Triggers"])


def _http(exc: svc.TriggerError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("", response_model=list[TriggerOut])
def list_trigger_chains(db: Session = Depends(get_db)):
    return svc.list_chains(db)


@router.post("", response_model=TriggerOut, status_code=status.HTTP_201_CREATED)
def create_trigger_chain(data: TriggerCreate, db: Session = Depends(get_db)):
    try:
        return svc.create_chain(db, data)
    except svc.TriggerError as exc:
        raise _http(exc) from None


@router.get("/executions", response_model=list[TriggerExecutionOut])
def list_trigger_executions(
    chain_id: Optional[int] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    return svc.list_executions(db, chain_id=chain_id, status=status_filter, limit=limit)


@router.post("/evaluate-folders", response_model=EvaluateFoldersOut)
def evaluate_folders_now(db: Session = Depends(get_db)):
    return svc.evaluate_folder_thresholds(db)


@router.patch("/{chain_id}", response_model=TriggerOut)
def update_trigger_chain(chain_id: int, data: TriggerUpdate, db: Session = Depends(get_db)):
    try:
        return svc.update_chain(db, chain_id, data)
    except svc.TriggerError as exc:
        raise _http(exc) from None


@router.delete("/{chain_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_trigger_chain(chain_id: int, db: Session = Depends(get_db)):
    try:
        svc.delete_chain(db, chain_id)
    except svc.TriggerError as exc:
        raise _http(exc) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{chain_id}/test-fire", response_model=TriggerTestFireOut)
def test_fire_trigger(
    chain_id: int,
    data: TriggerTestFireIn = TriggerTestFireIn(),
    db: Session = Depends(get_db),
):
    try:
        return svc.test_fire_chain(
            db,
            chain_id,
            payload=data.payload,
            dry_run=data.dry_run,
            confirm=data.confirm,
        )
    except svc.TriggerError as exc:
        raise _http(exc) from None
