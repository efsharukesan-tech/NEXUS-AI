"""LAN Mobile Remote Control API (Phase 5 Step 3).

Desktop management endpoints are restricted to the local loopback host.
Mobile client endpoints (except pairing verification) require a valid Bearer
session token whose SHA-256 hash is stored in `remote_sessions`.

Every AI chat prompt, confirmation, and routine run executes through the
existing `AgentService` + LangGraph workflow + 3-level permission gate.
"""
import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.agent_service import AgentService, PendingExpired, PendingNotFound
from app.ai.conversation_store import ConversationStore
from app.ai.openai_service import AIServiceError
from app.database import get_db
from app.models.agent_workflow import AgentWorkflow
from app.models.organizer import OrganizerRun
from app.models.remote import RemoteSession
from app.routes.agent_routes import get_agent_service
from app.schemas.remote import (
    PairStartOut,
    PairVerifyIn,
    PairVerifyOut,
    PendingOrganizerPreviewOut,
    RemoteCaptureIn,
    RemoteChatIn,
    RemoteChatOut,
    RemoteConfirmIn,
    RemoteConfirmOut,
    RemoteInfoOut,
    RemoteOrganizerApplyIn,
    RemoteSessionOut,
    RemoteStatusOut,
    RevokeAllOut,
)
from app.schemas.capture import CaptureOut
from app.schemas.routine import RoutineExecutionOut
from app.services import capture_service
from app.services import organizer_service
from app.services import reminder_service
from app.services import remote_service as svc
from app.services import routine_service
from app.services import watchdog_service

router = APIRouter(prefix="/api/remote", tags=["Remote Control"])


def _http(exc: svc.RemoteError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def _mark_workflow_remote(db: Session, row: AgentWorkflow) -> None:
    """Tag an AgentWorkflow row with `source='remote'` without altering graph code."""
    row.source = "remote"
    try:
        state = json.loads(row.state_json or "{}")
        if isinstance(state, dict):
            state["source"] = "remote"
            row.state_json = json.dumps(state)
    except (TypeError, ValueError):
        pass


# ---------------- Desktop management endpoints (local host only) ----------------
@router.get("/info", response_model=RemoteInfoOut, dependencies=[Depends(svc.require_local_host)])
def remote_info(db: Session = Depends(get_db)):
    lan_ip = svc.detect_lan_ip()
    return RemoteInfoOut(
        enabled=True,
        lan_ip=lan_ip,
        mobile_url=svc.mobile_url(lan_ip),
        active_sessions=svc.active_session_count(db),
    )


@router.post("/pair/start", response_model=PairStartOut, dependencies=[Depends(svc.require_local_host)])
def pair_start(db: Session = Depends(get_db)):
    return svc.start_pairing(db)


@router.get("/sessions", response_model=list[RemoteSessionOut], dependencies=[Depends(svc.require_local_host)])
def list_remote_sessions(db: Session = Depends(get_db)):
    return svc.list_sessions(db)


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(svc.require_local_host)],
)
def revoke_remote_session(session_id: int, db: Session = Depends(get_db)):
    try:
        svc.revoke_session(db, session_id)
    except svc.RemoteError as exc:
        raise _http(exc) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/sessions/revoke-all", response_model=RevokeAllOut, dependencies=[Depends(svc.require_local_host)])
def revoke_all_remote_sessions(db: Session = Depends(get_db)):
    return RevokeAllOut(revoked_count=svc.revoke_all_sessions(db))


# ---------------- Mobile client endpoints ----------------
@router.post("/pair/verify", response_model=PairVerifyOut)
def pair_verify(data: PairVerifyIn, request: Request, db: Session = Depends(get_db)):
    ip = svc.client_ip(request)
    try:
        return svc.verify_pairing(db, data.code, data.device_name, ip)
    except svc.RemoteError as exc:
        raise _http(exc) from None


@router.get("/status", response_model=RemoteStatusOut)
def remote_status(
    db: Session = Depends(get_db),
    session: RemoteSession = Depends(svc.require_remote_session),
):
    metrics = svc.get_remote_system_status(db)
    routines = routine_service.list_routines(db)
    alerts_info = watchdog_service.unacknowledged_summary(db, limit=5)
    reminders_info = reminder_service.upcoming_summary(db, limit=5)
    captures_info = capture_service.capture_summary(db, limit=5)
    preview_rows = db.scalars(
        select(OrganizerRun)
        .where(OrganizerRun.status == "preview")
        .where(OrganizerRun.planned_count > 0)
        .order_by(OrganizerRun.created_at.desc(), OrganizerRun.id.desc())
        .limit(5)
    ).all()
    pending_previews = [
        PendingOrganizerPreviewOut(
            id=r.id,
            source_dir=r.source_dir,
            planned_count=r.planned_count,
            created_at=r.created_at,
        )
        for r in preview_rows
    ]
    return RemoteStatusOut(
        **metrics,
        device_name=session.device_name,
        routines=routines,
        unacknowledged_alerts_count=alerts_info["unacknowledged_count"],
        active_alerts=alerts_info["events"],
        due_reminders_count=reminders_info["due_reminders_count"],
        upcoming_reminders=reminders_info["upcoming_reminders"],
        captures_count=captures_info["captures_count"],
        recent_captures=captures_info["recent_captures"],
        pending_organizer_previews=pending_previews,
    )


@router.post("/organizer/runs/{run_id}/apply")
def remote_apply_organizer_run(
    run_id: int,
    data: RemoteOrganizerApplyIn,
    db: Session = Depends(get_db),
    session: RemoteSession = Depends(svc.require_remote_session),
):
    if not data.confirm:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit confirmation (confirm=true) is required to move files.",
        )
    try:
        run = organizer_service.apply_preview_run(db, run_id)
    except organizer_service.OrganizerError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None
    return organizer_service.run_detail_view(run)


@router.post("/capture", response_model=CaptureOut, status_code=status.HTTP_201_CREATED)
def remote_capture(
    data: RemoteCaptureIn,
    db: Session = Depends(get_db),
    session: RemoteSession = Depends(svc.require_remote_session),
):
    """Drop a quick note/link/snippet/idea from the phone into the Inbox + RAG index."""
    try:
        return capture_service.create_capture(
            db,
            kind=data.kind,
            title=data.title,
            content=data.content,
            url=data.url,
            tags=data.tags,
            pinned=data.pinned,
            source="mobile",
        )
    except capture_service.CaptureError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None


@router.post("/routines/{routine_id}/run", response_model=RoutineExecutionOut)
def remote_run_routine(
    routine_id: int,
    db: Session = Depends(get_db),
    session: RemoteSession = Depends(svc.require_remote_session),
    agent: AgentService = Depends(get_agent_service),
):
    conv_id = f"remote_{session.id}"
    try:
        state = agent.start_routine(db, routine_id, conversation_id=conv_id)
    except routine_service.RoutineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None

    wf = db.get(AgentWorkflow, state["execution_id"])
    if wf is not None:
        _mark_workflow_remote(db, wf)
        db.commit()
    return routine_service.execution_view(db, state["execution_id"])


@router.post("/chat", response_model=RemoteChatOut)
def remote_chat(
    data: RemoteChatIn,
    db: Session = Depends(get_db),
    session: RemoteSession = Depends(svc.require_remote_session),
    agent: AgentService = Depends(get_agent_service),
):
    conv_id = f"remote_{session.id}"
    memory = ConversationStore(db)
    history = memory.recent_for_llm(conv_id)
    existing_ids = set(
        db.scalars(select(AgentWorkflow.execution_id).where(AgentWorkflow.conversation_id == conv_id)).all()
    )
    try:
        result = agent.run(db, data.message, history, conversation_id=conv_id)
    except AIServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None

    new_workflows = db.scalars(
        select(AgentWorkflow).where(AgentWorkflow.conversation_id == conv_id)
    ).all()
    tagged = False
    for wf in new_workflows:
        if wf.execution_id not in existing_ids:
            _mark_workflow_remote(db, wf)
            tagged = True
    if tagged:
        db.commit()

    memory.add(conv_id, "user", data.message)
    memory.add(
        conv_id,
        "assistant",
        result["reply"],
        status=result["status"],
        tool_runs=result["tool_runs"],
        pending=result.get("pending_action"),
        plan=result.get("plan"),
    )
    return {**result, "source": "remote"}


@router.post("/confirm", response_model=RemoteConfirmOut)
def remote_confirm(
    data: RemoteConfirmIn,
    db: Session = Depends(get_db),
    session: RemoteSession = Depends(svc.require_remote_session),
    agent: AgentService = Depends(get_agent_service),
):
    memory = ConversationStore(db)
    row = memory.find_by_confirmation(data.confirmation_id)
    try:
        result = agent.confirm(db, data.confirmation_id, data.confirmed)
    except (PendingNotFound, PendingExpired) as exc:
        if row and row.pending_state == "waiting":
            memory.set_state(row, "expired")
        if isinstance(exc, PendingExpired):
            raise HTTPException(status_code=410, detail="That approval request expired. Ask NEXUS again.") from None
        raise HTTPException(
            status_code=404,
            detail="No pending action with that id (already used or unknown).",
        ) from None

    if row:
        state = {"executed": "approved", "failed": "approved", "rejected": "rejected"}.get(
            result["status"], "blocked"
        )
        memory.set_state(row, state)
        runs = result.get("tool_runs") or []
        plan = result.get("plan") or []
        memory.replace_runs(row, runs, plan)
        memory.add(
            row.conversation_id,
            "assistant",
            result["message"],
            status=result["status"],
            tool_runs=[result["tool_run"]] if result["tool_run"] else None,
            pending=result.get("pending_action"),
        )
    return {**result, "plan": result.get("plan") or [], "source": "remote"}
