"""Cross-platform package manager app installer (winget/brew)."""

import logging
import platform
import subprocess
from typing import Dict, Any, List

logger = logging.getLogger("orchestra.tools.app_installer")
_SYSTEM = platform.system()


def _run_cmd(args: List[str], timeout: int = 120) -> Dict[str, Any]:
    try:
        res = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW if _SYSTEM == "Windows" else 0,
        )
        return {"success": res.returncode == 0, "stdout": res.stdout.strip(), "stderr": res.stderr.strip(), "return_code": res.returncode}
    except subprocess.TimeoutExpired:
        return {"success": False, "error": f"Command timed out after {timeout}s"}
    except FileNotFoundError:
        return {"success": False, "error": "Package manager not found. Ensure winget/brew is installed."}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _err_msg(result: Dict[str, Any], default: str = "Unknown error") -> str:
    return result.get("stderr") or result.get("error") or result.get("stdout") or default


def _pkg_action_result(package_id: str, result: Dict[str, Any], verb: str, past: str) -> Dict[str, Any]:
    if result.get("success"):
        logger.info(f"[+] Successfully {past}: {package_id}")
        return {"success": True, "action": past, "details": result.get("stdout", "")[:500]}
    err = _err_msg(result)
    logger.error(f"[!] Failed to {verb} {package_id}: {err}")
    return {"success": False, "action": f"{verb}_failed", "error": err}


def check_installed(name: str) -> Dict[str, Any]:
    query = (name or "").strip()
    if not query:
        return {"installed": False, "error": "Empty package name."}
    if _SYSTEM == "Windows":
        res = _run_cmd(["winget", "list", "-e", "--name", query, "--accept-source-agreements"], timeout=30)
        if not res.get("success"):
            res = _run_cmd(["winget", "list", "--id", query, "-e", "--accept-source-agreements"], timeout=30)
    elif _SYSTEM == "Darwin":
        res = _run_cmd(["brew", "list", "--formula", query], timeout=15)
    else:
        return {"installed": False, "error": f"Unsupported OS: {_SYSTEM}"}

    stdout = res.get("stdout", "")
    if res.get("success") and stdout and "no installed package found" not in stdout.lower():
        return {"installed": True, "details": stdout[:500]}
    return {"installed": False, "details": _err_msg(res, "")}


def search_app(name: str) -> Dict[str, Any]:
    if _SYSTEM == "Windows":
        res = _run_cmd(["winget", "search", name, "--accept-source-agreements"], timeout=30)
    elif _SYSTEM == "Darwin":
        res = _run_cmd(["brew", "search", name], timeout=15)
    else:
        return {"success": False, "error": f"Unsupported OS: {_SYSTEM}"}
    return {"success": True, "results": res["stdout"][:2000]} if res.get("success") else {"success": False, "error": _err_msg(res, "Search failed")}


def install_app(package_id: str) -> Dict[str, Any]:
    logger.info(f"[*] Installing package: {package_id}")
    if check_installed(package_id).get("installed"):
        return {"success": True, "action": "already_installed", "details": f"{package_id} is already installed."}
    if _SYSTEM == "Windows":
        res = _run_cmd(["winget", "install", "--id", package_id, "-e", "--accept-source-agreements", "--accept-package-agreements", "--silent"], timeout=300)
    elif _SYSTEM == "Darwin":
        res = _run_cmd(["brew", "install", package_id], timeout=300)
    else:
        return {"success": False, "error": f"Unsupported OS: {_SYSTEM}"}
    return _pkg_action_result(package_id, res, "install", "installed")


def uninstall_app(package_id: str) -> Dict[str, Any]:
    logger.info(f"[*] Uninstalling package: {package_id}")
    if _SYSTEM == "Windows":
        res = _run_cmd(["winget", "uninstall", "--id", package_id, "-e", "--silent"], timeout=120)
    elif _SYSTEM == "Darwin":
        res = _run_cmd(["brew", "uninstall", package_id], timeout=60)
    else:
        return {"success": False, "error": f"Unsupported OS: {_SYSTEM}"}
    return _pkg_action_result(package_id, res, "uninstall", "uninstalled")
