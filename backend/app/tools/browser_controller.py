from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import quote_plus, urlparse
from playwright.sync_api import sync_playwright, Browser, Page, Playwright


SCREENSHOT_DIR = Path(__file__).resolve().parents[2] / "screenshots"
SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)


class BrowserSession:
    def __init__(self) -> None:
        self._playwright: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._page: Optional[Page] = None

    def is_open(self) -> bool:
        return self._browser is not None and self._page is not None and not self._page.is_closed()

    def launch(self, headless: bool = False) -> Dict[str, Any]:
        try:
            if self.is_open():
                return {"success": True, "message": "Browser is already open."}

            self._playwright = sync_playwright().start()
            self._browser = self._playwright.chromium.launch(headless=headless)
            self._page = self._browser.new_page()
            return {"success": True, "message": "Browser launched successfully."}
        except Exception as e:
            return {"success": False, "message": f"Failed to launch browser: {str(e)}"}

    def _validate_url(self, url: str) -> str:
        cleaned = url.strip()
        if not cleaned:
            raise ValueError("URL cannot be empty.")

        if not cleaned.startswith(("http://", "https://")):
            cleaned = f"https://{cleaned}"

        parsed = urlparse(cleaned)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Invalid or unsafe URL: {url}")

        return cleaned

    def open_url(self, url: str) -> Dict[str, Any]:
        try:
            safe_url = self._validate_url(url)
            if not self.is_open():
                launch_res = self.launch(headless=False)
                if not launch_res["success"]:
                    return launch_res

            self._page.goto(safe_url, wait_until="domcontentloaded", timeout=20000)
            title = self._page.title()
            return {
                "success": True,
                "url": self._page.url,
                "title": title,
                "message": f"Opened {safe_url}",
            }
        except Exception as e:
            return {"success": False, "message": f"Failed to open URL: {str(e)}"}

    def search_google(self, query: str) -> Dict[str, Any]:
        cleaned = query.strip()
        if not cleaned:
            return {"success": False, "message": "Search query cannot be empty."}

        search_url = f"https://www.google.com/search?q={quote_plus(cleaned)}"
        return self.open_url(search_url)

    def get_page_title(self) -> Dict[str, Any]:
        if not self.is_open():
            return {"success": False, "message": "Browser is not open."}
        try:
            return {
                "success": True,
                "title": self._page.title(),
                "url": self._page.url,
            }
        except Exception as e:
            return {"success": False, "message": str(e)}

    def take_screenshot(self, filename: Optional[str] = None) -> Dict[str, Any]:
        if not self.is_open():
            return {"success": False, "message": "Browser is not open."}
        try:
            if not filename:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                filename = f"browser_{timestamp}.png"
            if not filename.endswith(".png"):
                filename = f"{filename}.png"

            file_path = SCREENSHOT_DIR / filename
            self._page.screenshot(path=str(file_path))
            return {
                "success": True,
                "message": "Browser screenshot captured.",
                "path": str(file_path),
            }
        except Exception as e:
            return {"success": False, "message": f"Screenshot failed: {str(e)}"}

    def close(self) -> Dict[str, Any]:
        try:
            if self._browser:
                self._browser.close()
            if self._playwright:
                self._playwright.stop()
            self._browser = None
            self._page = None
            self._playwright = None
            return {"success": True, "message": "Browser closed."}
        except Exception as e:
            return {"success": False, "message": f"Failed to close browser: {str(e)}"}


# Shared browser session instance
_session = BrowserSession()


def launch_browser(headless: bool = False) -> Dict[str, Any]:
    return _session.launch(headless=headless)


def open_website(url: str) -> Dict[str, Any]:
    return _session.open_url(url)


def search_google(query: str) -> Dict[str, Any]:
    return _session.search_google(query)


def get_current_page_title() -> Dict[str, Any]:
    return _session.get_page_title()


def take_browser_screenshot(filename: Optional[str] = None) -> Dict[str, Any]:
    return _session.take_screenshot(filename)


def close_browser() -> Dict[str, Any]:
    return _session.close()