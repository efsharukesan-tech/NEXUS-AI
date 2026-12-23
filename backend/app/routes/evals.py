"""Agent Failure-Attribution & Regression Eval API (Phase 7 Step 5).

All endpoints are offline/deterministic and never execute a tool or call an LLM.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.eval import (
    EvalCasesOut,
    EvalCompareOut,
    EvalRunDetailOut,
    EvalRunOut,
    EvalRunRequest,
    TraceAttributionOut,
)
from app.services import eval_service as svc

router = APIRouter(prefix="/api/evals", tags=["Evals"])


def _http(exc: svc.EvalError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/cases", response_model=EvalCasesOut)
def list_eval_cases(
    category: Optional[str] = Query(None, max_length=60),
    tag: Optional[str] = Query(None, max_length=60),
):
    cases = svc.list_cases(category=category, tag=tag)
    meta = svc.dataset_metadata()
    return {
        "total": len(cases),
        "cases": cases,
        "categories": meta["categories"],
        "tags": meta["tags"],
    }


@router.post("/run", response_model=EvalRunDetailOut)
def run_eval(payload: Optional[EvalRunRequest] = None, db: Session = Depends(get_db)):
    data = payload or EvalRunRequest()
    try:
        return svc.run_eval(
            db,
            label=data.label,
            suite_name=data.suite_name,
            source=data.source,
            category=data.category,
            tag=data.tag,
            min_pass_rate=data.min_pass_rate,
            max_tool_error_rate=data.max_tool_error_rate,
            trace_overrides=data.trace_overrides,
        )
    except svc.EvalError as exc:
        raise _http(exc) from None


@router.get("/runs", response_model=list[EvalRunOut])
def list_eval_runs(
    limit: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
):
    return svc.list_runs(db, limit=limit)


@router.get("/runs/{run_id}", response_model=EvalRunDetailOut)
def get_eval_run(run_id: int, db: Session = Depends(get_db)):
    try:
        return svc.get_run_detail(db, run_id)
    except svc.EvalError as exc:
        raise _http(exc) from None


@router.get("/compare", response_model=EvalCompareOut)
def compare_eval_runs(
    baseline_id: int = Query(..., ge=1),
    candidate_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
):
    try:
        return svc.compare_eval_runs(db, baseline_id, candidate_id)
    except svc.EvalError as exc:
        raise _http(exc) from None


@router.post("/traces/{trace_id}/attribute", response_model=TraceAttributionOut)
def attribute_trace(trace_id: str, db: Session = Depends(get_db)):
    try:
        return svc.attribute_observability_trace(db, trace_id)
    except svc.EvalError as exc:
        raise _http(exc) from None
