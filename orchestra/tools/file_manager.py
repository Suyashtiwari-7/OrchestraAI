"""Protected file system operations: create, move, rename, search, delete, read."""

import logging
import re
import shutil
from pathlib import Path
from typing import Dict, Any, List

logger = logging.getLogger("orchestra.file_manager")

_HOME = Path.home()
PROTECTED_PATHS = {
    Path("C:/"), Path("C:/Windows"), Path("C:/Windows/System32"),
    Path("C:/Program Files"), Path("C:/Program Files (x86)"),
    _HOME, _HOME / "Desktop", _HOME / "Documents", _HOME / "Downloads", _HOME / "AppData", _HOME / ".ssh",
}
_PROTECTED_SUBTREES = {
    Path("C:/Windows"), Path("C:/Program Files"), Path("C:/Program Files (x86)"), _HOME / ".ssh",
}


def _is_path_protected(target: Path) -> bool:
    resolved = target.resolve()
    for subtree in _PROTECTED_SUBTREES:
        try:
            s_res = subtree.resolve()
            if resolved == s_res or resolved.is_relative_to(s_res):
                return True
        except Exception:
            continue
    for protected in PROTECTED_PATHS:
        try:
            p_res = protected.resolve()
            if resolved == p_res or p_res.parent == resolved:
                return True
        except Exception:
            continue
    return False


def _blocked(label: str) -> Dict[str, Any]:
    return {"success": False, "error": f"BLOCKED: '{label}' is a protected system path. DARKI cannot modify it."}


def process_response_for_files(response_text: str) -> List[Path]:
    saved = []
    for filename, content in re.findall(r"```file:([^\n]+)\n(.*?)```", response_text, re.DOTALL):
        try:
            res = create_file(filename.strip(), content)
            if res.get("success"):
                saved.append(Path(res["path"]))
        except Exception as e:
            logger.error(f"Error auto-writing file {filename.strip()}: {e}")
    return saved


def create_file(filepath: str, content: str = "") -> Dict[str, Any]:
    try:
        path = Path(filepath)
        if _is_path_protected(path):
            return _blocked(filepath)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return {"success": True, "action": "create_file", "path": str(path.resolve()), "details": f"File created: {path.name} ({len(content)} chars)"}
    except Exception as e:
        return {"success": False, "error": f"Failed to create file: {e}"}


def move_file(source: str, destination: str) -> Dict[str, Any]:
    try:
        src, dst = Path(source), Path(destination)
        if _is_path_protected(src) or _is_path_protected(dst):
            return {"success": False, "error": f"BLOCKED: '{source}' or '{destination}' is a protected system path. DARKI cannot move it."}
        if not src.exists():
            return {"success": False, "error": f"Source not found: {source}"}
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return {"success": True, "action": "move_file", "from": str(src), "to": str(dst), "details": f"Moved: {src.name} → {dst}"}
    except Exception as e:
        return {"success": False, "error": f"Failed to move file: {e}"}


def rename_file(filepath: str, new_name: str) -> Dict[str, Any]:
    try:
        path = Path(filepath)
        if _is_path_protected(path):
            return {"success": False, "error": f"BLOCKED: '{filepath}' is a protected system path. DARKI cannot rename it."}
        if not new_name or Path(new_name).name != new_name or new_name in (".", ".."):
            return {"success": False, "error": f"Invalid target filename: '{new_name}'."}
        if not path.exists():
            return {"success": False, "error": f"File not found: {filepath}"}
        new_path = path.parent / new_name
        if _is_path_protected(new_path):
            return {"success": False, "error": f"BLOCKED: '{new_path}' is a protected system path. DARKI cannot rename to it."}
        path.rename(new_path)
        return {"success": True, "action": "rename_file", "old_name": path.name, "new_name": new_name, "details": f"Renamed: {path.name} → {new_name}"}
    except Exception as e:
        return {"success": False, "error": f"Failed to rename file: {e}"}


def search_files(query: str, directory: str = None, max_results: int = 20) -> List[Dict[str, Any]]:
    root_dir = directory or str(Path.home())
    results, q_low = [], query.lower()
    try:
        for item in Path(root_dir).rglob("*"):
            if len(results) >= max_results:
                break
            try:
                if q_low in item.name.lower():
                    results.append({
                        "name": item.name, "path": str(item),
                        "type": "directory" if item.is_dir() else "file",
                        "size_bytes": item.stat().st_size if item.is_file() else 0,
                    })
            except (PermissionError, OSError):
                continue
    except Exception as e:
        logger.warning(f"Search error in {root_dir}: {e}")
    return results


def delete_file(filepath: str) -> Dict[str, Any]:
    try:
        path = Path(filepath)
        if _is_path_protected(path):
            return {"success": False, "error": f"BLOCKED: '{filepath}' is a protected system path. DARKI cannot delete it."}
        if not path.exists():
            return {"success": False, "error": f"File not found: {filepath}"}
        if path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(str(path))
        else:
            return {"success": False, "error": f"Unknown file type: {filepath}"}
        return {"success": True, "action": "delete_file", "path": str(path), "details": f"Deleted: {path.name}"}
    except Exception as e:
        return {"success": False, "error": f"Failed to delete: {e}"}


def read_file_content(filepath: str, max_chars: int = 5000) -> Dict[str, Any]:
    try:
        path = Path(filepath)
        if not path.exists() and not path.is_absolute():
            candidates = [Path.home() / filepath, Path.home() / "Desktop" / filepath, Path.home() / "Documents" / filepath, Path.home() / "Downloads" / filepath]
            try:
                from orchestra.config import settings
                candidates.insert(0, Path(settings.project_root) / filepath)
            except Exception:
                pass
            path = next((p for p in candidates if p.exists() and p.is_file()), path)

        if not path.exists():
            return {"success": False, "error": f"File not found: {filepath}"}
        if not path.is_file():
            return {"success": False, "error": f"Not a file: {filepath}"}

        content = path.read_text(encoding="utf-8", errors="replace")
        truncated = len(content) > max_chars
        if truncated:
            content = content[:max_chars] + "\n... [truncated]"
        return {"success": True, "action": "read_file", "path": str(path), "content": content, "truncated": truncated, "details": f"Read {path.name} ({len(content)} chars)"}
    except Exception as e:
        return {"success": False, "error": f"Failed to read file: {e}"}
