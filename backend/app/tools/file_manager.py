import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


HOME_DIR = Path.home()

ALLOWED_FOLDERS: Dict[str, Path] = {
    "desktop": HOME_DIR / "Desktop",
    "documents": HOME_DIR / "Documents",
    "downloads": HOME_DIR / "Downloads",
    "pictures": HOME_DIR / "Pictures",
}

ALLOWED_FILTER_EXTENSIONS = {".pdf", ".docx", ".jpg", ".jpeg", ".png", ".txt"}


def get_allowed_folders() -> List[str]:
    return list(ALLOWED_FOLDERS.keys())


def _resolve_safe_path(folder: str, relative_path: str = "") -> Path:
    key = folder.strip().lower()
    if key not in ALLOWED_FOLDERS:
        raise ValueError(
            f"Folder '{folder}' is not allowed. Allowed: {', '.join(ALLOWED_FOLDERS.keys())}"
        )

    base_dir = ALLOWED_FOLDERS[key].resolve()
    if not base_dir.exists():
        raise FileNotFoundError(f"Base folder does not exist: {base_dir}")

    if not relative_path:
        return base_dir

    target = (base_dir / relative_path).resolve()

    # Prevent path traversal attacks (e.g., ../../Windows/System32)
    if not target.is_relative_to(base_dir):
        raise PermissionError("Access denied: Path traversal outside allowed folder is blocked.")

    return target


def list_files(
    folder: str,
    sub_path: str = "",
    extension: Optional[str] = None,
) -> Dict[str, Any]:
    try:
        target_dir = _resolve_safe_path(folder, sub_path)
        if not target_dir.exists() or not target_dir.is_dir():
            return {"success": False, "message": f"Directory not found: {target_dir}"}

        ext_filter = None
        if extension:
            ext_filter = extension.lower() if extension.startswith(".") else f".{extension.lower()}"

        items = []
        for entry in target_dir.iterdir():
            if ext_filter and (entry.is_dir() or entry.suffix.lower() != ext_filter):
                continue

            items.append({
                "name": entry.name,
                "type": "folder" if entry.is_dir() else "file",
                "extension": entry.suffix.lower() if entry.is_file() else "",
                "size_bytes": entry.stat().st_size if entry.is_file() else 0,
            })

        return {
            "success": True,
            "folder": folder.lower(),
            "path": str(target_dir),
            "count": len(items),
            "items": items,
        }
    except Exception as e:
        return {"success": False, "message": str(e)}


def search_files(
    folder: str,
    query: str = "",
    extension: Optional[str] = None,
) -> Dict[str, Any]:
    try:
        base_dir = _resolve_safe_path(folder)
        query_lower = query.strip().lower()

        ext_filter = None
        if extension:
            ext_filter = extension.lower() if extension.startswith(".") else f".{extension.lower()}"

        matches = []
        for entry in base_dir.rglob("*"):
            try:
                if not entry.is_file():
                    continue
                if query_lower and query_lower not in entry.name.lower():
                    continue
                if ext_filter and entry.suffix.lower() != ext_filter:
                    continue

                matches.append({
                    "name": entry.name,
                    "relative_path": str(entry.relative_to(base_dir)),
                    "extension": entry.suffix.lower(),
                    "size_bytes": entry.stat().st_size,
                })
            except PermissionError:
                continue

        return {
            "success": True,
            "folder": folder.lower(),
            "query": query,
            "extension": ext_filter,
            "count": len(matches),
            "matches": matches,
        }
    except Exception as e:
        return {"success": False, "message": str(e)}


def create_folder(folder: str, folder_name: str, sub_path: str = "") -> Dict[str, Any]:
    try:
        parent_dir = _resolve_safe_path(folder, sub_path)
        new_dir = _resolve_safe_path(folder, str(Path(sub_path) / folder_name))

        if new_dir.exists():
            return {"success": False, "message": f"Folder already exists: {new_dir.name}"}

        new_dir.mkdir(parents=False, exist_ok=False)
        return {
            "success": True,
            "message": f"Created folder '{new_dir.name}' in {parent_dir}.",
            "path": str(new_dir),
        }
    except Exception as e:
        return {"success": False, "message": str(e)}


def create_text_file(
    folder: str,
    file_name: str,
    content: str = "",
    sub_path: str = "",
) -> Dict[str, Any]:
    try:
        if not file_name.lower().endswith(".txt"):
            file_name = f"{file_name}.txt"

        target_file = _resolve_safe_path(folder, str(Path(sub_path) / file_name))

        # Never silently overwrite existing files
        if target_file.exists():
            return {
                "success": False,
                "message": f"File '{target_file.name}' already exists. Overwriting is blocked.",
            }

        target_file.write_text(content, encoding="utf-8")
        return {
            "success": True,
            "message": f"Created text file '{target_file.name}'.",
            "path": str(target_file),
        }
    except Exception as e:
        return {"success": False, "message": str(e)}


def rename_file(folder: str, current_path: str, new_name: str) -> Dict[str, Any]:
    try:
        source = _resolve_safe_path(folder, current_path)
        if not source.exists():
            return {"success": False, "message": f"Source not found: {current_path}"}

        destination = (source.parent / new_name).resolve()
        base_dir = ALLOWED_FOLDERS[folder.strip().lower()].resolve()
        if not destination.is_relative_to(base_dir):
            return {"success": False, "message": "Invalid destination name."}

        if destination.exists():
            return {
                "success": False,
                "message": f"Target '{new_name}' already exists. Overwriting is blocked.",
            }

        source.rename(destination)
        return {
            "success": True,
            "message": f"Renamed '{source.name}' to '{destination.name}'.",
            "new_path": str(destination),
        }
    except Exception as e:
        return {"success": False, "message": str(e)}


def move_file(
    source_folder: str,
    source_path: str,
    dest_folder: str,
    dest_sub_path: str = "",
) -> Dict[str, Any]:
    try:
        source = _resolve_safe_path(source_folder, source_path)
        if not source.exists():
            return {"success": False, "message": f"Source not found: {source_path}"}

        dest_dir = _resolve_safe_path(dest_folder, dest_sub_path)
        if not dest_dir.exists() or not dest_dir.is_dir():
            return {"success": False, "message": f"Destination folder not found: {dest_dir}"}

        final_dest = (dest_dir / source.name).resolve()
        if final_dest.exists():
            return {
                "success": False,
                "message": f"File '{source.name}' already exists in destination. Overwriting is blocked.",
            }

        shutil.move(str(source), str(final_dest))
        return {
            "success": True,
            "message": f"Moved '{source.name}' to '{dest_dir}'.",
            "new_path": str(final_dest),
        }
    except Exception as e:
        return {"success": False, "message": str(e)}


def get_file_info(folder: str, relative_path: str) -> Dict[str, Any]:
    try:
        target = _resolve_safe_path(folder, relative_path)
        if not target.exists():
            return {"success": False, "message": f"Path not found: {relative_path}"}

        stat = target.stat()
        return {
            "success": True,
            "name": target.name,
            "type": "folder" if target.is_dir() else "file",
            "extension": target.suffix.lower() if target.is_file() else "",
            "size_bytes": stat.st_size,
            "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
            "path": str(target),
        }
    except Exception as e:
        return {"success": False, "message": str(e)}