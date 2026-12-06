from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.automation.executor import execute_action, parse_natural_command
from app.automation.registry import list_registered_tools
from app.database import get_db
from app.models.automation_log import AutomationLog
from app.schemas.automation import (
    AppRequest,
    AutomationResponse,
    BrowserOpenRequest,
    BrowserSearchRequest,
    DesktopShortcutRequest,
    DesktopTypeRequest,
    ExecuteCommandRequest,
    FileCreateRequest,
    FileMoveRequest,
    FileSearchRequest,
    FolderCreateRequest,
)

router = APIRouter(prefix="/api/automation", tags=["Automation"])


@router.get("/status")
def automation_status():
    return {
        "status": "online",
        "registered_tools": list_registered_tools(),
    }


@router.post("/open-app", response_model=AutomationResponse)
def api_open_app(req: AppRequest, db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="open_app",
        params={"app_name": req.app_name},
        command_text=f"Open {req.app_name}",
        confirmed=req.confirmed,
    )


@router.post("/close-app", response_model=AutomationResponse)
def api_close_app(req: AppRequest, db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="close_app",
        params={"app_name": req.app_name},
        command_text=f"Close {req.app_name}",
        confirmed=req.confirmed,
    )


@router.get("/running-apps", response_model=AutomationResponse)
def api_running_apps(db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="list_running_apps",
        params={},
        command_text="List running apps",
    )


@router.get("/system", response_model=AutomationResponse)
def api_system_status(db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="get_system_status",
        params={},
        command_text="Check system status",
    )


@router.get("/files", response_model=AutomationResponse)
def api_list_files(
    folder: str = Query(..., description="desktop, documents, downloads, or pictures"),
    sub_path: str = "",
    extension: Optional[str] = None,
    db: Session = Depends(get_db),
):
    return execute_action(
        db=db,
        action="list_files",
        params={"folder": folder, "sub_path": sub_path, "extension": extension},
        command_text=f"List files in {folder}",
    )


@router.post("/create-folder", response_model=AutomationResponse)
def api_create_folder(req: FolderCreateRequest, db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="create_folder",
        params={"folder": req.folder, "folder_name": req.folder_name, "sub_path": req.sub_path},
        command_text=f"Create folder {req.folder_name} in {req.folder}",
        confirmed=req.confirmed,
    )


@router.post("/create-file", response_model=AutomationResponse)
def api_create_file(req: FileCreateRequest, db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="create_file",
        params={
            "folder": req.folder,
            "file_name": req.file_name,
            "content": req.content,
            "sub_path": req.sub_path,
        },
        command_text=f"Create file {req.file_name} in {req.folder}",
        confirmed=req.confirmed,
    )


@router.post("/search-files", response_model=AutomationResponse)
def api_search_files(req: FileSearchRequest, db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="search_files",
        params={"folder": req.folder, "query": req.query, "extension": req.extension},
        command_text=f"Search '{req.query}' in {req.folder}",
    )


@router.post("/move-file", response_model=AutomationResponse)
def api_move_file(req: FileMoveRequest, db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="move_file",
        params={
            "source_folder": req.source_folder,
            "source_path": req.source_path,
            "dest_folder": req.dest_folder,
            "dest_sub_path": req.dest_sub_path,
        },
        command_text=f"Move {req.source_path} from {req.source_folder} to {req.dest_folder}",
        confirmed=req.confirmed,
    )


@router.post("/browser/open", response_model=AutomationResponse)
def api_browser_open(req: BrowserOpenRequest, db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="browser_open",
        params={"url": req.url},
        command_text=f"Open URL {req.url}",
    )


@router.post("/browser/search", response_model=AutomationResponse)
def api_browser_search(req: BrowserSearchRequest, db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="browser_search",
        params={"query": req.query},
        command_text=f"Search Google for {req.query}",
    )


@router.post("/desktop/screenshot", response_model=AutomationResponse)
def api_desktop_screenshot(db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="desktop_screenshot",
        params={},
        command_text="Capture desktop screenshot",
    )


@router.post("/desktop/type", response_model=AutomationResponse)
def api_desktop_type(req: DesktopTypeRequest, db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="desktop_type",
        params={"text": req.text, "interval": req.interval},
        command_text="Type text on desktop",
        confirmed=req.confirmed,
    )


@router.post("/desktop/shortcut", response_model=AutomationResponse)
def api_desktop_shortcut(req: DesktopShortcutRequest, db: Session = Depends(get_db)):
    return execute_action(
        db=db,
        action="desktop_shortcut",
        params={"keys": req.keys},
        command_text=f"Shortcut {'+'.join(req.keys)}",
        confirmed=req.confirmed,
    )


@router.post("/execute", response_model=AutomationResponse)
def api_execute_command(req: ExecuteCommandRequest, db: Session = Depends(get_db)):
    action, params = parse_natural_command(req.command)
    if action == "unknown":
        return AutomationResponse(
            success=False,
            action="unknown",
            status="failed",
            permission_level="NONE",
            message=f"Could not understand command: '{req.command}'. Try 'Open Chrome', 'Check CPU usage', or 'Find PDF files in Downloads'.",
            requires_confirmation=False,
            data=None,
        )

    return execute_action(
        db=db,
        action=action,
        params=params,
        command_text=req.command,
        confirmed=req.confirmed,
    )


@router.get("/history")
def api_get_history(limit: int = 30, db: Session = Depends(get_db)):
    logs = (
        db.query(AutomationLog)
        .order_by(AutomationLog.timestamp.desc())
        .limit(limit)
        .all()
    )
    return {
        "count": len(logs),
        "history": [
            {
                "id": log.id,
                "action": log.action,
                "command": log.command,
                "status": log.status,
                "permission_level": log.permission_level,
                "result": log.result,
                "timestamp": log.timestamp.isoformat(),
            }
            for log in logs
        ],
    }