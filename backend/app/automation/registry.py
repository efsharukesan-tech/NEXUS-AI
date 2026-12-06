from typing import Any, Callable, Dict
from app.tools import (
    app_controller,
    browser_controller,
    desktop_controller,
    file_manager,
    system_monitor,
)


TOOL_REGISTRY: Dict[str, Callable[..., Dict[str, Any]]] = {
    # Application Controller
    "open_app": app_controller.open_app,
    "close_app": app_controller.close_app,
    "list_running_apps": app_controller.list_running_apps,
    "check_app_running": app_controller.is_app_running,

    # System Monitor
    "get_system_status": system_monitor.get_system_status,

    # File Manager
    "list_files": file_manager.list_files,
    "search_files": file_manager.search_files,
    "create_folder": file_manager.create_folder,
    "create_file": file_manager.create_text_file,
    "rename_file": file_manager.rename_file,
    "move_file": file_manager.move_file,
    "get_file_info": file_manager.get_file_info,

    # Browser Controller
    "browser_open": browser_controller.open_website,
    "browser_search": browser_controller.search_google,
    "browser_title": browser_controller.get_current_page_title,
    "browser_screenshot": browser_controller.take_browser_screenshot,
    "browser_close": browser_controller.close_browser,

    # Desktop Controller
    "desktop_screenshot": desktop_controller.capture_screenshot,
    "desktop_type": desktop_controller.type_text,
    "desktop_shortcut": desktop_controller.press_shortcut,
}


def get_tool(action_name: str) -> Callable[..., Dict[str, Any]]:
    if action_name not in TOOL_REGISTRY:
        raise KeyError(f"Unknown automation tool: '{action_name}'")
    return TOOL_REGISTRY[action_name]


def list_registered_tools() -> list[str]:
    return list(TOOL_REGISTRY.keys())