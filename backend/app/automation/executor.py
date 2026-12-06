import re
from typing import Any, Dict, Tuple
from sqlalchemy.orm import Session

from app.automation.permissions import check_permission
from app.automation.registry import get_tool
from app.models.automation_log import AutomationLog


def _save_log(
    db: Session,
    action: str,
    command: str,
    status: str,
    permission_level: str,
    result: str,
) -> None:
    log = AutomationLog(
        action=action,
        command=command,
        status=status,
        permission_level=permission_level,
        result=result[:1000],  # Prevent huge log entries
    )
    db.add(log)
    db.commit()


def execute_action(
    db: Session,
    action: str,
    params: Dict[str, Any],
    command_text: str,
    confirmed: bool = False,
) -> Dict[str, Any]:
    perm = check_permission(action, confirmed=confirmed)
    level = str(perm["level"])

    if not perm["allowed"]:
        status = "confirmation_required" if perm["requires_confirmation"] else "blocked"
        msg = str(perm["message"])
        _save_log(db, action, command_text, status, level, msg)
        return {
            "success": False,
            "action": action,
            "status": status,
            "permission_level": level,
            "message": msg,
            "requires_confirmation": bool(perm["requires_confirmation"]),
            "data": None,
        }

    try:
        tool_fn = get_tool(action)
        result = tool_fn(**params)
        is_ok = bool(result.get("success", False))
        status = "success" if is_ok else "failed"
        message = str(result.get("message", "Executed successfully." if is_ok else "Execution failed."))

        _save_log(db, action, command_text, status, level, message)
        return {
            "success": is_ok,
            "action": action,
            "status": status,
            "permission_level": level,
            "message": message,
            "requires_confirmation": False,
            "data": result,
        }
    except Exception as e:
        err_msg = f"Execution error: {str(e)}"
        _save_log(db, action, command_text, "failed", level, err_msg)
        return {
            "success": False,
            "action": action,
            "status": "failed",
            "permission_level": level,
            "message": err_msg,
            "requires_confirmation": False,
            "data": None,
        }


def parse_natural_command(command: str) -> Tuple[str, Dict[str, Any]]:
    text = command.strip()
    lower = text.lower()

    # 1. System status
    if any(k in lower for k in ["cpu", "ram", "system status", "battery", "disk usage"]):
        return "get_system_status", {}

    # 2. Running apps
    if "running" in lower and ("app" in lower or "application" in lower):
        return "list_running_apps", {}

    # 3. Screenshot
    if "screenshot" in lower:
        return "desktop_screenshot", {}

    # 4. Browser search
    search_match = re.match(r"^(?:search|google)\s+(.+)$", lower)
    if search_match:
        return "browser_search", {"query": text.split(" ", 1)[1].strip()}

    # 5. Open website (e.g., "open youtube in chrome" or "open https://github.com")
    if "youtube" in lower and "open" in lower:
        return "browser_open", {"url": "https://www.youtube.com"}
    if "http://" in lower or "https://" in lower or ".com" in lower or ".org" in lower:
        url_match = re.search(r"(https?://\S+|\b[\w-]+\.(?:com|org|net|in|io|ai)\S*)", text, re.IGNORECASE)
        if url_match:
            return "browser_open", {"url": url_match.group(1)}

    # 6. Find PDFs or files in folder
    if "find" in lower and "pdf" in lower:
        folder = "downloads"
        for f in ["desktop", "documents", "downloads", "pictures"]:
            if f in lower:
                folder = f
                break
        return "search_files", {"folder": folder, "extension": "pdf"}

    # 7. Create folder (e.g., "create a folder called AI Projects")
    folder_match = re.search(r"create\s+(?:a\s+)?folder\s+(?:called\s+|named\s+)?(.+)", text, re.IGNORECASE)
    if folder_match:
        folder_name = folder_match.group(1).strip().rstrip(".")
        target = "desktop"
        for f in ["desktop", "documents", "downloads", "pictures"]:
            if f"in {f}" in lower or f"on {f}" in lower:
                target = f
                folder_name = re.sub(rf"\s+(?:in|on)\s+(?:my\s+)?{f}$", "", folder_name, flags=re.IGNORECASE).strip()
                break
        return "create_folder", {"folder": target, "folder_name": folder_name}

    # 8. Open / Close app
    open_match = re.match(r"^open\s+(.+)$", lower)
    if open_match:
        app_name = open_match.group(1).strip().rstrip(".")
        return "open_app", {"app_name": app_name}

    close_match = re.match(r"^close\s+(.+)$", lower)
    if close_match:
        app_name = close_match.group(1).strip().rstrip(".")
        return "close_app", {"app_name": app_name}

    # 9. Restricted keywords fallback
    if any(k in lower for k in ["delete", "remove", "powershell", "cmd", "install"]):
        return "run_shell", {}

    return "unknown", {}