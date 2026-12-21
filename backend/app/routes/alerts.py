"""Proactive System Alerts & Watchdog API (Phase 6 Step 2).

All metric collection, threshold checks, cooldown deduplication, and desktop
toast notifications live in `app.services.watchdog_service`.
"""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.alert import (
    AcknowledgeAllOut,
    AlertEventOut,
    AlertEventsOut,
    AlertRuleOut,
    AlertRuleUpdate,
    CheckNowOut,
)
from app.services import watchdog_service as svc

router = APIRouter(prefix="/api/alerts", tags=["Alerts"])


def _http(exc: svc.WatchdogError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/rules", response_model=list[AlertRuleOut])
def list_alert_rules(db: Session = Depends(get_db)):
    return svc.list_rules(db)


@router.patch("/rules/{rule_id}", response_model=AlertRuleOut)
def update_alert_rule(rule_id: int, data: AlertRuleUpdate, db: Session = Depends(get_db)):
    try:
        return svc.update_rule(db, rule_id, data)
    except svc.WatchdogError as exc:
        raise _http(exc) from None


@router.get("/events", response_model=AlertEventsOut)
def list_alert_events(
    unacknowledged_only: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    return svc.list_events(db, unacknowledged_only=unacknowledged_only, limit=limit)


@router.post("/events/{event_id}/acknowledge", response_model=AlertEventOut)
def acknowledge_alert_event(event_id: int, db: Session = Depends(get_db)):
    try:
        return svc.acknowledge_event(db, event_id)
    except svc.WatchdogError as exc:
        raise _http(exc) from None


@router.post("/events/acknowledge-all", response_model=AcknowledgeAllOut)
def acknowledge_all_alert_events(db: Session = Depends(get_db)):
    return AcknowledgeAllOut(acknowledged_count=svc.acknowledge_all_events(db))


@router.post("/check-now", response_model=CheckNowOut)
def check_alerts_now(db: Session = Depends(get_db)):
    return svc.evaluate_watchdog_rules(db)
