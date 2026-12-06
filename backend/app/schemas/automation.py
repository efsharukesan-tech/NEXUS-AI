from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class AppRequest(BaseModel):
    app_name: str = Field(..., min_length=1)
    confirmed: bool = False


class FolderCreateRequest(BaseModel):
    folder: str
    folder_name: str
    sub_path: str = ""
    confirmed: bool = False


class FileCreateRequest(BaseModel):
    folder: str
    file_name: str
    content: str = ""
    sub_path: str = ""
    confirmed: bool = False


class FileSearchRequest(BaseModel):
    folder: str
    query: str = ""
    extension: Optional[str] = None


class FileMoveRequest(BaseModel):
    source_folder: str
    source_path: str
    dest_folder: str
    dest_sub_path: str = ""
    confirmed: bool = False


class BrowserOpenRequest(BaseModel):
    url: str


class BrowserSearchRequest(BaseModel):
    query: str


class DesktopTypeRequest(BaseModel):
    text: str
    interval: float = 0.02
    confirmed: bool = False


class DesktopShortcutRequest(BaseModel):
    keys: List[str]
    confirmed: bool = False


class ExecuteCommandRequest(BaseModel):
    command: str = Field(..., min_length=1)
    confirmed: bool = False


class AutomationResponse(BaseModel):
    success: bool
    action: str
    status: str  # "success", "failed", "confirmation_required", "blocked"
    permission_level: str
    message: str
    requires_confirmation: bool = False
    data: Optional[Dict[str, Any]] = None