"""Turns the Phase 2 TOOL_REGISTRY into OpenAI function-calling tools.

Schemas are built from each tool function's real signature (names, type hints,
defaults), so they always match your Phase 2 code and need no manual upkeep.
"""
import inspect
import typing
from typing import Any, Callable, Dict, List, Optional

from pydantic import ConfigDict, ValidationError, create_model

from app.automation.registry import TOOL_REGISTRY

ACTION_HINTS: Dict[str, str] = {
    "open_app": "Open a desktop application on the laptop.",
    "close_app": "Close a running desktop application.",
    "list_running_apps": "List the applications currently running.",
    "check_app_running": "Check whether a specific application is running.",
    "get_system_status": "Get CPU, RAM, disk and battery status of the laptop.",
    "list_files": "List files in a known folder.",
    "search_files": "Search for files in a known folder, e.g. by extension.",
    "create_folder": "Create a new folder inside a known folder.",
    "create_file": "Create a new text file.",
    "rename_file": "Rename a file or folder.",
    "move_file": "Move a file to another folder.",
    "get_file_info": "Get information about a file.",
    "browser_open": "Open a website in the browser.",
    "browser_search": "Search Google in the browser.",
    "browser_title": "Get the title of the current browser page.",
    "browser_screenshot": "Take a screenshot of the browser page.",
    "browser_close": "Close the automation browser.",
    "desktop_screenshot": "Take a screenshot of the desktop.",
    "desktop_type": "Type text using the keyboard.",
    "desktop_shortcut": "Press a keyboard shortcut.",
}

PARAM_HINTS: Dict[str, str] = {
    "folder": "Known folder key: desktop, documents, downloads or pictures.",
    "folder_name": "Name of the folder to create.",
    "app_name": "Application name as the user said it, lowercase, e.g. chrome.",
    "query": "Search text.",
    "url": "Full website address, e.g. https://www.youtube.com",
    "extension": "File extension without the dot, e.g. pdf.",
}


class ToolArgumentError(ValueError):
    """The model sent arguments that do not match the tool's signature."""


def _fields(fn: Callable) -> Dict[str, tuple]:
    try:
        hints = typing.get_type_hints(fn)
    except Exception:
        hints = {}
    fields: Dict[str, tuple] = {}
    for name, p in inspect.signature(fn).parameters.items():
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) or name.startswith("_"):
            continue
        ann = hints.get(name)
        if ann is None:
            ann = type(p.default) if p.default not in (inspect.Parameter.empty, None) else str
        fields[name] = (ann, ... if p.default is inspect.Parameter.empty else p.default)
    return fields


def _strip_titles(node: Any) -> None:
    if isinstance(node, dict):
        if isinstance(node.get("title"), str):
            node.pop("title")
        for v in node.values():
            _strip_titles(v)
    elif isinstance(node, list):
        for v in node:
            _strip_titles(v)


class ToolCatalog:
    def __init__(self, registry: Optional[Dict[str, Callable]] = None):
        self.registry = TOOL_REGISTRY if registry is None else registry
        self._models: Dict[str, Any] = {}
        self._specs: List[dict] = []
        for name, fn in self.registry.items():
            model = create_model(f"{name}_args", __config__=ConfigDict(extra="forbid"), **_fields(fn))
            self._models[name] = model
            schema = model.model_json_schema()
            _strip_titles(schema)
            props = schema.get("properties", {})
            for pname, hint in PARAM_HINTS.items():
                if pname in props and "description" not in props[pname]:
                    props[pname]["description"] = hint
            doc = (inspect.getdoc(fn) or "").strip().splitlines()
            desc = ACTION_HINTS.get(name) or (doc[0] if doc else name.replace("_", " ").capitalize())
            self._specs.append({"type": "function", "function": {"name": name, "description": desc, "parameters": schema}})

    def specs(self) -> List[dict]:
        return self._specs

    def has(self, name: str) -> bool:
        return name in self._models

    def validate(self, name: str, raw: Any) -> Dict[str, Any]:
        """Validate model-supplied arguments. Returns kwargs for the tool."""
        if name not in self._models:
            raise ToolArgumentError(f"Unknown tool '{name}'")
        if not isinstance(raw, dict):
            raise ToolArgumentError("Arguments must be a JSON object")
        try:
            return self._models[name](**raw).model_dump(exclude_unset=True)
        except ValidationError as e:
            raise ToolArgumentError(
                "; ".join(f"{'.'.join(str(x) for x in err['loc']) or 'arguments'}: {err['msg']}" for err in e.errors())
            ) from None


def get_tool_specs(registry: Optional[Dict[str, Callable]] = None) -> List[dict]:
    return ToolCatalog(registry).specs()
