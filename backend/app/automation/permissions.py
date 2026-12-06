from enum import Enum
from typing import Dict


class PermissionLevel(str, Enum):
    LEVEL_1_SAFE = "LEVEL_1_SAFE"
    LEVEL_2_CONFIRM = "LEVEL_2_CONFIRMATION"
    LEVEL_3_RESTRICTED = "LEVEL_3_RESTRICTED"


ACTION_PERMISSIONS: Dict[str, PermissionLevel] = {
    # Level 1 - Safe
    "open_app": PermissionLevel.LEVEL_1_SAFE,
    "list_running_apps": PermissionLevel.LEVEL_1_SAFE,
    "check_app_running": PermissionLevel.LEVEL_1_SAFE,
    "list_files": PermissionLevel.LEVEL_1_SAFE,
    "search_files": PermissionLevel.LEVEL_1_SAFE,
    "get_file_info": PermissionLevel.LEVEL_1_SAFE,
    "get_system_status": PermissionLevel.LEVEL_1_SAFE,
    "browser_open": PermissionLevel.LEVEL_1_SAFE,
    "browser_search": PermissionLevel.LEVEL_1_SAFE,
    "browser_title": PermissionLevel.LEVEL_1_SAFE,
    "browser_screenshot": PermissionLevel.LEVEL_1_SAFE,
    "browser_close": PermissionLevel.LEVEL_1_SAFE,
    "desktop_screenshot": PermissionLevel.LEVEL_1_SAFE,

    # Level 2 - Confirmation required
    "close_app": PermissionLevel.LEVEL_2_CONFIRM,
    "create_folder": PermissionLevel.LEVEL_2_CONFIRM,
    "create_file": PermissionLevel.LEVEL_2_CONFIRM,
    "rename_file": PermissionLevel.LEVEL_2_CONFIRM,
    "move_file": PermissionLevel.LEVEL_2_CONFIRM,
    "desktop_type": PermissionLevel.LEVEL_2_CONFIRM,
    "desktop_shortcut": PermissionLevel.LEVEL_2_CONFIRM,

    # Level 3 - Restricted
    "delete_file": PermissionLevel.LEVEL_3_RESTRICTED,
    "overwrite_file": PermissionLevel.LEVEL_3_RESTRICTED,
    "run_shell": PermissionLevel.LEVEL_3_RESTRICTED,
    "install_software": PermissionLevel.LEVEL_3_RESTRICTED,
    "modify_system_settings": PermissionLevel.LEVEL_3_RESTRICTED,
}


def check_permission(action: str, confirmed: bool = False) -> Dict[str, object]:
    level = ACTION_PERMISSIONS.get(action, PermissionLevel.LEVEL_3_RESTRICTED)

    if level == PermissionLevel.LEVEL_3_RESTRICTED:
        return {
            "allowed": False,
            "requires_confirmation": False,
            "level": level.value,
            "message": f"Action '{action}' is restricted for security reasons.",
        }

    if level == PermissionLevel.LEVEL_2_CONFIRM and not confirmed:
        return {
            "allowed": False,
            "requires_confirmation": True,
            "level": level.value,
            "message": f"Action '{action}' requires user confirmation before execution.",
        }

    return {
        "allowed": True,
        "requires_confirmation": False,
        "level": level.value,
        "message": "Action permitted.",
    }