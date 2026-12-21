"""Smart File Auto-Organizer API (Phase 6 Step 4).

All path-safety checks, preview planning, apply and undo logic live in
`app.services.organizer_service`. Apply and undo always require an explicit
JSON body `{"confirm": true}`; anything else returns 400 before any file moves.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.organizer import (
    OrganizerConfirmIn,
    OrganizerDefaultsOut,
    OrganizerPreviewIn,
    OrganizerRuleCreate,
    OrganizerRuleOut,
    OrganizerRuleUpdate,
    OrganizerRunDetailOut,
    OrganizerRunSummaryOut,
)
from app.services import organizer_service as svc

router = APIRouter(prefix="/api/organizer", tags=["Organizer"])


def _http(exc: svc.OrganizerError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def _require_confirm(data: Optional[OrganizerConfirmIn]) -> None:
    if data is None or data.confirm is not True:
        raise HTTPException(
            status_code=400,
            detail='Explicit confirmation is required: send {"confirm": true}.',
        )


@router.get("/defaults", response_model=OrganizerDefaultsOut)
def get_defaults():
    return svc.get_defaults()


@router.get("/rules", response_model=list[OrganizerRuleOut])
def list_rules(db: Session = Depends(get_db)):
    return svc.list_rules(db)


@router.post("/rules", response_model=OrganizerRuleOut, status_code=status.HTTP_201_CREATED)
def create_rule(data: OrganizerRuleCreate, db: Session = Depends(get_db)):
    try:
        return svc.create_rule(
            db,
            name=data.name,
            source_dir=data.source_dir,
            category_map=data.category_map,
            ignore_patterns=data.ignore_patterns,
            min_age_hours=data.min_age_hours,
            enabled=data.enabled,
        )
    except svc.OrganizerError as exc:
        raise _http(exc) from None


@router.patch("/rules/{rule_id}", response_model=OrganizerRuleOut)
def update_rule(rule_id: int, data: OrganizerRuleUpdate, db: Session = Depends(get_db)):
    try:
        return svc.update_rule(db, rule_id, data.model_dump(exclude_unset=True))
    except svc.OrganizerError as exc:
        raise _http(exc) from None


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rule(rule_id: int, db: Session = Depends(get_db)):
    try:
        svc.delete_rule(db, rule_id)
    except svc.OrganizerError as exc:
        raise _http(exc) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/preview", response_model=OrganizerRunDetailOut)
def create_preview(data: OrganizerPreviewIn, db: Session = Depends(get_db)):
    try:
        run = svc.create_preview_run(
            db,
            source_dir=data.source_dir,
            rule_id=data.rule_id,
            category_map=data.category_map,
            ignore_patterns=data.ignore_patterns,
            min_age_hours=data.min_age_hours,
        )
    except svc.OrganizerError as exc:
        raise _http(exc) from None
    return svc.run_detail_view(run)


@router.post("/runs/{run_id}/apply", response_model=OrganizerRunDetailOut)
def apply_run(
    run_id: int,
    data: Optional[OrganizerConfirmIn] = None,
    db: Session = Depends(get_db),
):
    _require_confirm(data)
    try:
        run = svc.apply_preview_run(db, run_id)
    except svc.OrganizerError as exc:
        raise _http(exc) from None
    return svc.run_detail_view(run)


@router.get("/runs", response_model=list[OrganizerRunSummaryOut])
def list_runs(limit: int = Query(25, ge=1, le=100), db: Session = Depends(get_db)):
    return svc.list_runs(db, limit=limit)


@router.get("/runs/{run_id}", response_model=OrganizerRunDetailOut)
def get_run(run_id: int, db: Session = Depends(get_db)):
    try:
        return svc.get_run(db, run_id)
    except svc.OrganizerError as exc:
        raise _http(exc) from None


@router.post("/runs/{run_id}/undo", response_model=OrganizerRunDetailOut)
def undo_run(
    run_id: int,
    data: Optional[OrganizerConfirmIn] = None,
    db: Session = Depends(get_db),
):
    _require_confirm(data)
    try:
        run = svc.undo_run(db, run_id)
    except svc.OrganizerError as exc:
        raise _http(exc) from None
    return svc.run_detail_view(run)
