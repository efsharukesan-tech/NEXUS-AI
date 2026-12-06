from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import pyautogui


# Safety settings: moving mouse to top-left corner (0, 0) aborts execution
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.2

SCREENSHOT_DIR = Path(__file__).resolve().parents[2] / "screenshots"
SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_MOUSE_BUTTONS = {"left", "right", "middle"}


def get_screen_size() -> Dict[str, Any]:
    width, height = pyautogui.size()
    return {
        "success": True,
        "width": width,
        "height": height,
    }


def _validate_coordinates(x: int, y: int) -> None:
    width, height = pyautogui.size()
    if x < 0 or x >= width or y < 0 or y >= height:
        raise ValueError(
            f"Coordinates ({x}, {y}) are outside screen bounds ({width}x{height})."
        )


def move_mouse(x: int, y: int, duration: float = 0.2) -> Dict[str, Any]:
    try:
        _validate_coordinates(x, y)
        safe_duration = max(0.0, min(duration, 3.0))
        pyautogui.moveTo(x, y, duration=safe_duration)
        return {
            "success": True,
            "message": f"Moved mouse to ({x}, {y}).",
        }
    except Exception as e:
        return {"success": False, "message": str(e)}


def click_mouse(
    x: Optional[int] = None,
    y: Optional[int] = None,
    button: str = "left",
    clicks: int = 1,
) -> Dict[str, Any]:
    try:
        btn = button.strip().lower()
        if btn not in ALLOWED_MOUSE_BUTTONS:
            return {
                "success": False,
                "message": f"Invalid mouse button '{button}'. Allowed: left, right, middle.",
            }

        if clicks < 1 or clicks > 3:
            return {
                "success": False,
                "message": "Clicks must be between 1 and 3.",
            }

        if x is not None and y is not None:
            _validate_coordinates(x, y)
            pyautogui.click(x=x, y=y, clicks=clicks, button=btn)
            return {
                "success": True,
                "message": f"Clicked {btn} button {clicks} time(s) at ({x}, {y}).",
            }

        pyautogui.click(clicks=clicks, button=btn)
        return {
            "success": True,
            "message": f"Clicked {btn} button {clicks} time(s) at current position.",
        }
    except Exception as e:
        return {"success": False, "message": str(e)}


def type_text(text: str, interval: float = 0.02) -> Dict[str, Any]:
    try:
        if not text:
            return {"success": False, "message": "Text cannot be empty."}
        if len(text) > 500:
            return {"success": False, "message": "Text exceeds 500 character safety limit."}

        safe_interval = max(0.0, min(interval, 0.2))
        pyautogui.write(text, interval=safe_interval)
        return {
            "success": True,
            "message": f"Typed {len(text)} characters.",
        }
    except Exception as e:
        return {"success": False, "message": str(e)}


def press_shortcut(keys: List[str]) -> Dict[str, Any]:
    try:
        if not keys or len(keys) > 4:
            return {
                "success": False,
                "message": "Provide between 1 and 4 keys for a shortcut.",
            }

        cleaned_keys = [k.strip().lower() for k in keys if k.strip()]
        if not cleaned_keys:
            return {"success": False, "message": "No valid keys provided."}

        pyautogui.hotkey(*cleaned_keys)
        return {
            "success": True,
            "message": f"Executed shortcut: {' + '.join(cleaned_keys)}",
        }
    except Exception as e:
        return {"success": False, "message": str(e)}


def capture_screenshot(filename: Optional[str] = None) -> Dict[str, Any]:
    try:
        if not filename:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"desktop_{timestamp}.png"
        if not filename.endswith(".png"):
            filename = f"{filename}.png"

        file_path = SCREENSHOT_DIR / filename
        screenshot = pyautogui.screenshot()
        screenshot.save(str(file_path))
        return {
            "success": True,
            "message": "Desktop screenshot captured.",
            "path": str(file_path),
        }
    except Exception as e:
        return {"success": False, "message": f"Screenshot failed: {str(e)}"}