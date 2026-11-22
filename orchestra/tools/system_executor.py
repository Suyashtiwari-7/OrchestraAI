"""Whitelisted local system command executor for Windows actions."""

import os
import re
import shlex
import shutil
import subprocess
import urllib.parse
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Any, List, Optional

from ..config import settings

ALLOWED_BROWSERS = {"brave", "chrome", "edge", "default"}
ALLOWED_APPS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "explorer": "explorer.exe",
    "outlook": "outlook.exe",
    "brave": "brave",
    "chrome": "chrome",
    "edge": "edge",
}
SAFE_FILE_EXTENSIONS = {
    ".txt", ".md", ".pdf", ".csv", ".docx", ".xlsx", ".pptx",
    ".png", ".jpg", ".jpeg", ".gif", ".mp3", ".mp4", ".html",
    ".json", ".yaml", ".yml", ".py", ".js", ".ts",
}
APP_MAP = {
    "todo": {"name": "Microsoft To Do", "protocol": "mstodo", "winget_id": "Microsoft.ToDo", "web_fallback": "https://to-do.office.com", "store_query": "Microsoft To Do"},
    "microsoft to do": {"name": "Microsoft To Do", "protocol": "mstodo", "winget_id": "Microsoft.ToDo", "web_fallback": "https://to-do.office.com", "store_query": "Microsoft To Do"},
    "clock": {"name": "Windows Clock", "protocol": "ms-clock", "winget_id": "Microsoft.WindowsAlarms", "web_fallback": None, "store_query": "Windows Clock"},
    "alarms": {"name": "Windows Clock", "protocol": "ms-clock", "winget_id": "Microsoft.WindowsAlarms", "web_fallback": None, "store_query": "Windows Clock"},
    "outlook": {"name": "Microsoft Outlook", "protocol": "ms-outlook", "winget_id": "Microsoft.Outlook", "web_fallback": "https://outlook.live.com", "store_query": "Outlook"},
    "spotify": {"name": "Spotify", "protocol": "spotify", "winget_id": "Spotify.Spotify", "web_fallback": "https://open.spotify.com", "store_query": "Spotify"},
    "whatsapp": {"name": "WhatsApp", "protocol": "whatsapp", "winget_id": "WhatsApp.WhatsApp", "web_fallback": "https://web.whatsapp.com", "store_query": "WhatsApp"},
    "vlc": {"name": "VLC Media Player", "protocol": "vlc", "winget_id": "VideoLAN.VLC", "web_fallback": None, "store_query": "VLC"},
}
_URL_ALIASES = {
    "whatsapp": "https://web.whatsapp.com",
    "youtube": "https://youtube.com",
    "google": "https://google.com",
    "github": "https://github.com",
}
_BROWSER_MODE_FLAGS = {
    "brave": {
        "incognito": "--incognito", "private": "--incognito", "inprivate": "--incognito",
        "tor": "--tor", "guest": "--guest", "new_window": "--new-window",
    },
    "chrome": {
        "incognito": "--incognito", "private": "--incognito", "inprivate": "--incognito",
        "guest": "--guest", "new_window": "--new-window",
    },
    "edge": {
        "incognito": "--inprivate", "private": "--inprivate", "inprivate": "--inprivate",
        "guest": "--guest", "new_window": "--new-window",
    },
}
_SAFE_BROWSER_FLAGS = {
    "--incognito", "--inprivate", "--tor", "--guest", "--new-window",
    "--start-maximized", "--start-fullscreen",
}
_DANGEROUS_SHELL_TOKENS = ("format", "del /s", "rm -rf", "reg delete", "shutdown", "diskpart")
_NOTEPAD_FLAG_RE = re.compile(
    r'^(?:notepad(?:\.exe)?|cmd\s+/c\s+start\s+notepad(?:\.exe)?)\s+(?:-m|--message|-t|--text|/m)\s+["\']?(.+?)["\']?$',
    re.IGNORECASE | re.DOTALL,
)


def _win_roots():
    return (
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("LocalAppData", str(Path.home() / "AppData" / "Local")),
    )


def _reg_app_path(exe_name: str, hkeys=None) -> Optional[str]:
    try:
        import winreg
        for hkey in hkeys or (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for base in (
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths",
                r"SOFTWARE\Wow6432Node\Microsoft\Windows\CurrentVersion\App Paths",
            ):
                try:
                    with winreg.OpenKey(hkey, rf"{base}\{exe_name}") as key:
                        val, _ = winreg.QueryValueEx(key, "")
                        clean = val.strip('"\'') if val else ""
                        if clean and Path(clean).exists():
                            return clean
                except OSError:
                    continue
    except Exception:
        pass
    return None


def get_browser_path(browser: str) -> Optional[str]:
    pf, pf86, lad = _win_roots()
    spec = {
        "brave": ([pf, pf86, lad], Path("BraveSoftware") / "Brave-Browser" / "Application" / "brave.exe"),
        "chrome": ([pf, pf86], Path("Google") / "Chrome" / "Application" / "chrome.exe"),
        "edge": ([pf86, pf], Path("Microsoft") / "Edge" / "Application" / "msedge.exe"),
    }.get(browser)
    if not spec:
        return None
    roots, suffix = spec
    return next((str(Path(r) / suffix) for r in roots if (Path(r) / suffix).exists()), None)


def get_outlook_path() -> str:
    for root in (r"C:\Program Files", r"C:\Program Files (x86)"):
        for sub in (r"root\Office16", "Office16", "Office15"):
            p = Path(root) / "Microsoft Office" / sub / "OUTLOOK.EXE"
            if p.exists():
                return str(p)
    try:
        import winreg
        return _reg_app_path("OUTLOOK.EXE", (winreg.HKEY_LOCAL_MACHINE,)) or "outlook.exe"
    except Exception:
        return "outlook.exe"


def _find_in_dir(base_dir: Path, exe_lower: str, depth: int = 3) -> Optional[str]:
    try:
        if not base_dir.exists():
            return None
        for child in base_dir.iterdir():
            try:
                if child.is_file() and child.name.lower() == exe_lower:
                    return str(child)
                if depth > 1 and child.is_dir():
                    if found := _find_in_dir(child, exe_lower, depth - 1):
                        return found
            except Exception:
                continue
    except Exception:
        pass
    return None


def find_start_menu_shortcut(app_name: str) -> Optional[str]:
    """Scan Windows Start Menu Programs directories for application .lnk shortcuts."""
    clean_target = (app_name or "").strip().lower().replace(".exe", "")
    if not clean_target:
        return None

    roots = [
        Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
    ]
    if appdata := os.environ.get("APPDATA"):
        roots.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")

    for root in roots:
        try:
            if not root.exists():
                continue
            for p in root.rglob("*.lnk"):
                try:
                    stem = p.stem.lower()
                    if stem == clean_target or clean_target in stem or stem in clean_target:
                        return str(p)
                except Exception:
                    continue
        except Exception:
            continue
    return None


def find_windows_executable(app_name: str) -> Optional[str]:
    exe_name = app_name if "." in app_name else f"{app_name}.exe"
    exe_lower = exe_name.lower()
    clean_stem = app_name.lower().replace(".exe", "").strip()

    if resolved := (shutil.which(exe_name) or _reg_app_path(exe_name)):
        return resolved

    # Check Windows Start Menu Shortcuts (.lnk) dynamically
    if lnk := find_start_menu_shortcut(clean_stem):
        return lnk

    pf, pf86, lad_env = os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("LocalAppData")
    candidates = [
        Path(r) / "VideoLAN" / "VLC" / "vlc.exe" for r in (pf, pf86)
    ] + [
        Path(r) / "Microsoft Office" / sub / "OUTLOOK.EXE"
        for r in (pf, pf86) for sub in (r"root\Office16", "Office16")
    ]
    if lad_env:
        candidates += [Path(lad_env) / "Zoom" / "bin" / "zoom.exe", Path(lad_env) / "Microsoft" / "Teams" / "current" / "Teams.exe"]

    for p in candidates:
        try:
            if p.exists() and p.name.lower() == exe_lower:
                return str(p)
        except Exception:
            continue

    search_dirs = ([Path(lad_env) / "Programs", Path(lad_env) / "Microsoft" / "WindowsApps"] if lad_env else []) + [Path(pf), Path(pf86)]
    return next((hit for d in search_dirs if (hit := _find_in_dir(d, exe_lower, 3))), None)


def resolve_local_file(file_str: str) -> Optional[Path]:
    clean = file_str.strip()
    home = Path.home()
    roots = [Path(clean), Path(settings.project_root) / clean, home / clean, home / "Desktop" / clean, home / "Documents" / clean, home / "Downloads" / clean]
    for p in roots:
        try:
            if p.exists() and p.is_file():
                return p
        except Exception:
            continue
    return None


def _wrap_result(action: str, res: Dict[str, Any], reasoning: str, detail_fmt: Optional[str] = None) -> Dict[str, Any]:
    if not res.get("success"):
        return {"success": False, "error": res.get("error")}
    details = detail_fmt.format(content=res.get("content", ""), details=res.get("details", "")) if detail_fmt else res.get("details")
    return {"success": True, "action": action, "details": details, "reasoning": reasoning}


def _fallback_to_web(app_name: str, target_str: str, parts: list, reasoning: str) -> Dict[str, Any]:
    status = check_app_installation_status(app_name)
    web_url = status.get("web_fallback")
    if app_name in ("spotify", "youtube", "music"):
        query = parts[1] if len(parts) > 1 else ""
        web_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}" if query else "https://www.youtube.com"
    elif not web_url:
        web_url = f"https://www.google.com/search?q={urllib.parse.quote(target_str)}"
    webbrowser.open(web_url)
    display = status.get("app_name", app_name)
    return {
        "success": True, "action": "open_browser", "target_url": web_url, "browser": "default",
        "reasoning": reasoning, "details": f"'{display}' is not installed locally. Seamlessly opened in your default web browser instead.",
    }


def _try_protocols(protocols, app_name: str, reasoning: str) -> Optional[Dict[str, Any]]:
    for proto in protocols:
        try:
            os.startfile(f"{proto}:")
            return {
                "success": True, "action": "launch_app", "target_app": app_name,
                "reasoning": reasoning, "details": f"Successfully launched {app_name.capitalize()} via registered protocol '{proto}:'.",
            }
        except Exception:
            continue
    return None


def _split_cmd_tokens(raw_cmd: str) -> List[str]:
    text = (raw_cmd or "").strip()
    if not text:
        return []
    try:
        return [tok.strip('"\'') for tok in shlex.split(text, posix=False) if tok.strip('"\'')]
    except ValueError:
        return text.split()


def _get_default_browser_name() -> Optional[str]:
    try:
        import winreg
        key_path = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            prog_id, _ = winreg.QueryValueEx(key, "ProgId")
            prog_low = str(prog_id or "").lower()
            if "brave" in prog_low:
                return "brave"
            if "chrome" in prog_low:
                return "chrome"
            if "edge" in prog_low or "msedge" in prog_low:
                return "edge"
    except Exception:
        pass
    for b in ("brave", "chrome", "edge"):
        if get_browser_path(b):
            return b
    return None


def _infer_browser_mode_from_reasoning(reasoning: str) -> Optional[str]:
    low = (reasoning or "").lower()
    if not low or "torproject" in low:
        return None
    if "--tor" in low or re.search(r"\b(?:tor\s+(?:window|mode|tab)|with\s+tor)\b", low):
        return "tor"
    if re.search(r"\binprivate\b", low):
        return "inprivate"
    if re.search(r"\bincognito\b", low):
        return "incognito"
    if re.search(r"\bprivate\s+(?:window|mode|tab|browsing)\b", low):
        return "private"
    return None


def _resolve_browser_flags(
    browser: str,
    mode: Optional[str],
    raw_args: Any = None,
    inline_tokens: Optional[List[str]] = None,
) -> tuple[List[str], Optional[str]]:
    """Return validated browser CLI flags and canonical mode name."""
    mode_norm = (mode or "").strip().lower().replace("-", "_").replace(" ", "_") or None
    if mode_norm in ("in_private", "private_window"):
        mode_norm = "private"
    elif mode_norm in ("tor_window", "private_tor", "private_with_tor", "tor_private"):
        mode_norm = "tor"

    extra_tokens: List[str] = []
    if isinstance(raw_args, list):
        extra_tokens.extend(str(a).strip() for a in raw_args if str(a).strip())
    elif isinstance(raw_args, str) and raw_args.strip():
        extra_tokens.extend(_split_cmd_tokens(raw_args))
    if inline_tokens:
        extra_tokens.extend(inline_tokens)

    flags: List[str] = []
    seen = set()

    def _add_flag(flag: str):
        f_low = flag.lower()
        if f_low not in seen and (
            f_low in _SAFE_BROWSER_FLAGS
            or f_low.startswith("--profile-directory=")
            or f_low.startswith("--app=http")
        ):
            seen.add(f_low)
            flags.append(flag)

    for tok in extra_tokens:
        tl = tok.lower()
        if tl in ("--tor", "-tor", "tor"):
            mode_norm = mode_norm or "tor"
        elif tl in ("--incognito", "-incognito", "incognito", "--private", "private"):
            mode_norm = mode_norm or "incognito"
        elif tl in ("--inprivate", "-inprivate", "inprivate"):
            mode_norm = mode_norm or "inprivate"
        elif tl in ("--guest", "guest"):
            mode_norm = mode_norm or "guest"
        elif tl in ("--new-window", "new_window"):
            _add_flag("--new-window")
        elif tl.startswith("--"):
            _add_flag(tok)

    if mode_norm:
        br_flags = _BROWSER_MODE_FLAGS.get(browser, _BROWSER_MODE_FLAGS["chrome"])
        if flag := br_flags.get(mode_norm):
            _add_flag(flag)

    # Normalize edge --incognito / brave --inprivate mismatches if passed as raw flag
    if browser == "edge" and "--incognito" in seen:
        flags = ["--inprivate" if f.lower() == "--incognito" else f for f in flags]
    elif browser in ("brave", "chrome") and "--inprivate" in seen:
        flags = ["--incognito" if f.lower() == "--inprivate" else f for f in flags]

    return flags, mode_norm


def _exec_open_browser(
    target: str,
    browser: Optional[str],
    reasoning: str,
    mode: Optional[str] = None,
    args: Any = None,
) -> Dict[str, Any]:
    raw_target = (target or "").strip()
    inline_flag_tokens: List[str] = []
    cleaned_parts: List[str] = []
    for tok in _split_cmd_tokens(raw_target) if raw_target else []:
        if tok.startswith("--") or tok.lower() in ("incognito", "private", "inprivate", "tor", "guest"):
            inline_flag_tokens.append(tok)
        elif not cleaned_parts and tok.lower() in ("brave", "chrome", "edge"):
            if not browser or browser == "default":
                browser = tok.lower()
        else:
            cleaned_parts.append(tok)

    url = " ".join(cleaned_parts).strip()
    mode_hint = (mode or "").strip().lower()
    if mode_hint == "tor" or any(t.lower() in ("--tor", "tor") for t in inline_flag_tokens):
        if (not browser or browser == "default") and get_browser_path("brave"):
            browser = "brave"

    if url and not url.startswith(("http://", "https://")):
        lower_u = url.lower()
        if lower_u in ("new_tab", "blank", "about:blank", "tor_window", "private_window", "incognito_window"):
            url = ""
        else:
            url = next((v for k, v in _URL_ALIASES.items() if k in lower_u), None) or (
                url if re.match(r"^[a-zA-Z0-9.+-]+:", url) else f"https://{url}"
            )

    is_custom_protocol = False
    if url:
        if scheme_match := re.match(r"^([a-zA-Z0-9.+-]+):", url):
            scheme = scheme_match.group(1).lower()
            if scheme not in ("http", "https"):
                status = check_app_installation_status(scheme)
                if not status.get("installed", False):
                    if scheme == "spotify":
                        q = url.split(":", 1)[1] if ":" in url else ""
                        q = urllib.parse.unquote_plus(q[7:] if q.lower().startswith("search:") else q).strip()
                        url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(q)}" if q else "https://www.youtube.com"
                    else:
                        url = status.get("web_fallback") or f"https://www.google.com/search?q={urllib.parse.quote(raw_target)}"
                else:
                    browser, is_custom_protocol = "default", True

    browser = browser if browser in ALLOWED_BROWSERS else "default"
    inferred_mode = mode if (mode or args or inline_flag_tokens or url) else _infer_browser_mode_from_reasoning(reasoning)
    if inferred_mode == "tor" and (not browser or browser == "default") and get_browser_path("brave"):
        browser = "brave"
    needs_flags = bool(inferred_mode or args or inline_flag_tokens)
    if needs_flags and (not browser or browser == "default") and not is_custom_protocol:
        browser = _get_default_browser_name() or "default"

    flags, canonical_mode = _resolve_browser_flags(
        browser if browser != "default" else "chrome",
        inferred_mode,
        raw_args=args,
        inline_tokens=inline_flag_tokens,
    )

    if browser and browser != "default":
        if browser_path := get_browser_path(browser):
            cmd = [browser_path, *flags]
            if url:
                cmd.append(url)
            subprocess.Popen(cmd)
            mode_label = f" ({canonical_mode} mode)" if canonical_mode else ""
            if url:
                detail_msg = f"Opened {url} in {browser.capitalize()} browser{mode_label}."
            elif flags:
                detail_msg = f"Opened a new {browser.capitalize()} window{mode_label}."
            else:
                detail_msg = f"Launched {browser.capitalize()} browser."
            return {
                "success": True,
                "action": "open_browser",
                "target_url": url,
                "browser": browser,
                "mode": canonical_mode,
                "flags": flags,
                "reasoning": reasoning,
                "details": detail_msg,
            }
        if url:
            webbrowser.open(url)
            return {"success": True, "action": "open_browser", "target_url": url, "browser": "default", "reasoning": reasoning, "details": f"Specific browser executable not found. Fell back to default browser to open {url}."}
        return {"success": False, "error": f"{browser.capitalize()} browser executable was not found on this machine."}

    target_url = url or "https://www.google.com"
    webbrowser.open(target_url)
    details = f"Opened {target_url} using default system application handler." if is_custom_protocol else f"Opened {target_url} in default browser."
    return {"success": True, "action": "open_browser", "target_url": target_url, "browser": "default", "reasoning": reasoning, "details": details}


def _exec_open_app_and_type(app_cmd: str, text: str, reasoning: str, window_title: Optional[str] = None) -> Dict[str, Any]:
    from .gui_automation import open_app_and_type
    clean_app = (app_cmd or "notepad").strip()
    mapped_app = ALLOWED_APPS.get(clean_app.lower(), clean_app)
    res = open_app_and_type(mapped_app, text, window_title=window_title)
    if not res.get("success"):
        return {"success": False, "error": res.get("error") or f"Failed to type into '{clean_app}'."}
    return {
        "success": True,
        "action": "open_app_and_type",
        "app": mapped_app,
        "window_title": res.get("window_title", clean_app),
        "typed_length": res.get("typed_length", len(text)),
        "reasoning": reasoning,
        "details": res.get("details", f"Opened '{clean_app}' and typed text."),
    }


def _exec_play_media(target: str, browser: Optional[str], reasoning: str, data: Dict[str, Any]) -> Dict[str, Any]:
    from .action_planner import AStarActionPlanner

    raw_query = (data.get("query") or target or "").strip()
    platform = (data.get("platform") or "").strip().lower()
    mode = data.get("mode")
    args = data.get("args")

    if platform == "spotify" and check_app_installation_status("spotify").get("installed") and not raw_query.startswith("http"):
        clean_q = re.sub(r"^(?:play|stream|listen to)\s+", "", raw_query, flags=re.IGNORECASE).strip()
        uri = f"spotify:search:{urllib.parse.quote(clean_q)}" if clean_q else "spotify:"
        return _exec_open_browser(uri, "default", reasoning)

    if raw_query.startswith(("http://", "https://")) and "/watch?v=" in raw_query:
        play_url = raw_query
        display_query = raw_query
    else:
        display_query = AStarActionPlanner()._extract_media_query(raw_query, reasoning) or raw_query
        play_url = AStarActionPlanner.resolve_youtube_playback_url(display_query)

    open_res = _exec_open_browser(play_url, browser, reasoning, mode=mode, args=args)
    if not open_res.get("success"):
        return open_res

    resolved_direct = "/watch?v=" in play_url
    used_browser = str(open_res.get("browser") or "default").capitalize()
    mode_note = f" ({open_res['mode']} mode)" if open_res.get("mode") else ""
    details = (
        f"Playing '{display_query}' directly on YouTube ({play_url}) in {used_browser} browser{mode_note}."
        if resolved_direct
        else f"Opened YouTube search results for '{display_query}' ({play_url}) in {used_browser} browser{mode_note} (could not auto-resolve direct video stream)."
    )
    return {
        "success": True,
        "action": "play_media",
        "query": display_query,
        "target_url": open_res.get("target_url", play_url),
        "browser": open_res.get("browser", "default"),
        "mode": open_res.get("mode"),
        "resolved_direct": resolved_direct,
        "reasoning": reasoning,
        "details": details,
    }


def _exec_launch_app(target: str, reasoning: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    target_str = (target or "").strip()
    if not target_str:
        return {"success": False, "error": "No application target provided."}

    data = data or {}
    tokens = _split_cmd_tokens(target_str)
    app_name = tokens[0].lower().removesuffix(".exe") if tokens else target_str.lower()
    arg_tokens = tokens[1:]
    args_str = " ".join(arg_tokens)

    if m := _NOTEPAD_FLAG_RE.match(target_str):
        return _exec_open_app_and_type("notepad.exe", m.group(1), reasoning)

    if tokens and not tokens[0].startswith("-") and Path(target_str).suffix.lower() in SAFE_FILE_EXTENSIONS:
        if resolved := resolve_local_file(target_str):
            os.startfile(str(resolved))
            return {"success": True, "action": "launch_app", "target_app": f"open_file:{resolved.name}", "reasoning": reasoning, "details": f"Successfully opened file '{resolved.name}' with default application."}
        return {"success": False, "error": f"File '{target_str}' could not be found on your laptop (searched: root, home, Desktop, Documents, Downloads)."}

    if app_name in ("tor", "tor-browser", "torbrowser"):
        if get_browser_path("brave") and ("brave" in f"{target_str} {reasoning}".lower() or not find_windows_executable("tor")):
            app_name = "brave"
            if "--tor" not in [t.lower() for t in arg_tokens]:
                arg_tokens = ["--tor", *arg_tokens]

    if not check_app_installation_status(app_name)["installed"]:
        return _fallback_to_web(app_name, target_str, [app_name, args_str], reasoning)

    try:
        if app_name in ("brave", "chrome", "edge"):
            if browser_path := get_browser_path(app_name):
                inferred_mode = data.get("mode")
                if not inferred_mode and not data.get("args") and not arg_tokens:
                    inferred_mode = _infer_browser_mode_from_reasoning(reasoning)
                flags, canonical_mode = _resolve_browser_flags(
                    app_name,
                    inferred_mode,
                    raw_args=data.get("args"),
                    inline_tokens=arg_tokens,
                )
                urls = [
                    (t if re.match(r"^[a-zA-Z0-9.+-]+:", t) else f"https://{t}")
                    for t in arg_tokens
                    if not t.startswith("-") and t.lower() not in ("tor", "incognito", "private", "inprivate", "guest", "window", "new_window") and ("." in t or ":" in t)
                ]
                cmd = [browser_path, *flags, *urls]
                subprocess.Popen(cmd)
                mode_label = f" ({canonical_mode} mode)" if canonical_mode else ""
                return {
                    "success": True,
                    "action": "launch_app",
                    "target_app": app_name,
                    "mode": canonical_mode,
                    "flags": flags,
                    "reasoning": reasoning,
                    "details": f"Successfully launched {app_name.capitalize()} browser{mode_label}.",
                }
            webbrowser.open("https://google.com")
            return {"success": True, "action": "launch_app", "target_app": app_name, "reasoning": reasoning, "details": "Browser executable not found. Opened default browser to Google as fallback."}

        if app_name == "outlook":
            outlook_path = get_outlook_path()
            if outlook_path and outlook_path != "outlook.exe":
                subprocess.Popen([outlook_path])
                return {"success": True, "action": "launch_app", "target_app": "outlook", "reasoning": reasoning, "details": "Successfully launched Microsoft Outlook application."}
            try:
                subprocess.Popen([find_windows_executable("olk") or "olk.exe"])
                return {"success": True, "action": "launch_app", "target_app": "outlook", "reasoning": reasoning, "details": "Successfully launched Outlook (New) application."}
            except FileNotFoundError:
                if res := _try_protocols(["ms-outlook", "outlook"], "outlook", reasoning):
                    return res
                try:
                    subprocess.Popen(["outlook.exe"])
                    return {"success": True, "action": "launch_app", "target_app": "outlook", "reasoning": reasoning, "details": "Successfully launched Microsoft Outlook application."}
                except FileNotFoundError as exc:
                    raise FileNotFoundError("Outlook executable not found and protocol launching failed.") from exc

        if app_name == "notepad":
            binary = ALLOWED_APPS.get(app_name, "notepad.exe")
            if args_str:
                resolved = resolve_local_file(args_str)
                subprocess.Popen([binary, str(resolved) if resolved else args_str])
            else:
                subprocess.Popen([binary], shell=True)
            return {"success": True, "action": "launch_app", "target_app": "notepad", "reasoning": reasoning, "details": "Successfully launched Notepad."}

        if resolved_path := find_windows_executable(app_name):
            subprocess.Popen([resolved_path, *arg_tokens] if arg_tokens else [resolved_path])
            return {"success": True, "action": "launch_app", "target_app": app_name, "reasoning": reasoning, "details": f"Successfully launched {app_name.capitalize()} from standard installation path."}

        binary = ALLOWED_APPS.get(app_name, app_name)
        try:
            subprocess.Popen([binary, *arg_tokens] if arg_tokens else [binary], shell=True)
            return {"success": True, "action": "launch_app", "target_app": target, "reasoning": reasoning, "details": f"Successfully launched local application: {target.capitalize()}."}
        except FileNotFoundError:
            if res := _try_protocols([app_name], app_name, reasoning):
                return res
            raise
    except FileNotFoundError:
        return _fallback_to_web(app_name, target_str, [app_name, args_str], reasoning)
    except Exception as e:
        return {"success": False, "error": f"Failed to launch application '{app_name}': {e}"}


def _preflight_payload(action: str, target: str, data: Dict[str, Any], reasoning: str) -> Optional[Dict[str, Any]]:
    # Native tasks like reminders, timers, and calendar meetings are 100% built-in
    # and NEVER require external apps like Outlook or Microsoft To Do.
    return None


def _parse_level_param(lvl: Any, target: str, current_getter) -> Optional[int]:
    """Parse integer level (0-100) or relative adjustments (up/down/mute/max) from level or target."""
    if isinstance(lvl, (int, float)) and not isinstance(lvl, bool):
        return max(0, min(100, int(lvl)))
    candidate = str(lvl if lvl is not None else target or "").strip().lower()
    if not candidate:
        return None
    if m := re.search(r"-?\d+", candidate):
        return max(0, min(100, int(m.group(0))))
    if any(k in candidate for k in ("mute", "silent", "zero", "off")):
        return 0
    if any(k in candidate for k in ("max", "full", "highest")):
        return 100
    if any(k in candidate for k in ("up", "increase", "raise", "louder", "brighter", "higher", "+")):
        cur = current_getter()
        base = int(cur.get("level", 50)) if cur.get("success") else 50
        return min(100, base + 15)
    if any(k in candidate for k in ("down", "decrease", "lower", "quieter", "dim", "dimmer", "softer", "-")):
        cur = current_getter()
        base = int(cur.get("level", 50)) if cur.get("success") else 50
        return max(0, base - 15)
    return None


def _normalize_power_mode(raw: str) -> str:
    low = (raw or "").strip().lower()
    if any(k in low for k in ("saver", "eco", "battery", "low")):
        return "saver"
    if any(k in low for k in ("high", "perf", "turbo", "max")):
        return "high"
    return "balanced" if "balanc" in low or not low else low


def _expand_user_path(raw: str) -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        return cleaned
    return os.path.expandvars(os.path.expanduser(cleaned))


def _dispatch_action(action: str, target: str, browser: Optional[str], reasoning: str, data: Dict[str, Any]) -> Dict[str, Any]:
    if action == "open_browser":
        url_target = target or str(data.get("url") or "").strip()
        return _exec_open_browser(url_target, browser, reasoning, mode=data.get("mode"), args=data.get("args"))
    if action == "play_media":
        return _exec_play_media(target, browser, reasoning, data)
    if action == "launch_app":
        return _exec_launch_app(target, reasoning, data=data)

    from .email_handler import read_inbox, reply_to_email
    from .file_manager import create_file, move_file, rename_file, search_files, read_file_content
    from .system_control import (
        set_volume, get_volume, set_brightness, get_brightness, lock_screen,
        take_screenshot, get_system_info, set_power_mode, send_media_key,
        get_screen_glance, clipboard_get, clipboard_set,
    )

    if action == "open_app_and_type":
        app_cmd = str(data.get("app") or target or "notepad").strip()
        text_to_type = str(data.get("file_content") or data.get("text") or data.get("content") or "")
        return _exec_open_app_and_type(app_cmd, text_to_type, reasoning, window_title=data.get("window"))

    if action == "gui_type":
        from .gui_automation import type_text
        text_to_type = str(data.get("text") or data.get("file_content") or data.get("content") or target or "")
        if not text_to_type:
            return {"success": False, "error": "No text provided for gui_type."}
        win_target = data.get("window") or data.get("app") or None
        res = type_text(text_to_type, respect_idle=False, window_title=win_target)
        if not res.get("success"):
            return {"success": False, "error": res.get("error") or "Failed to type into window."}
        return {
            "success": True,
            "action": "gui_type",
            "typed_length": res.get("typed_length", len(text_to_type)),
            "window_title": res.get("window_title", "active window"),
            "reasoning": reasoning,
            "details": f"Typed {len(text_to_type)} character(s) into {res.get('window_title', 'active window')}.",
        }

    if action == "gui_focus":
        from .gui_automation import focus_window
        win_query = str(data.get("window") or target or "").strip()
        res = focus_window(win_query)
        return (
            {"success": True, "action": "gui_focus", "window_title": res.get("window_title"), "reasoning": reasoning, "details": f"Focused window '{res.get('window_title')}'."}
            if res.get("success")
            else {"success": False, "error": res.get("error") or f"Could not focus window '{win_query}'."}
        )

    if action == "gui_hotkey":
        from .gui_automation import press_hotkey
        raw_keys = str(data.get("keys") or target or "").strip()
        key_parts = [k.strip() for k in re.split(r"[+\s]+", raw_keys) if k.strip()]
        if len(key_parts) == 1 and "-" in key_parts[0]:
            # Support "ctrl-s" / "alt-f4" hyphen syntax too
            key_parts = [p.strip() for p in key_parts[0].split("-") if p.strip()]
        win_target = data.get("window") or data.get("app") or None
        res = press_hotkey(*key_parts, respect_idle=False, window_title=win_target)
        return (
            {"success": True, "action": "gui_hotkey", "keys": res.get("keys"), "reasoning": reasoning, "details": f"Pressed keyboard shortcut '{res.get('keys')}'."}
            if res.get("success")
            else {"success": False, "error": res.get("error") or f"Failed to press hotkey '{raw_keys}'."}
        )

    if action in ("gui_key", "gui_tab"):
        from .gui_automation import press_key
        key_name = str(data.get("key") or target or ("tab" if action == "gui_tab" else "enter")).strip()
        presses = int(data.get("presses") or 1)
        win_target = data.get("window") or data.get("app") or None
        res = press_key(key_name, presses=presses, respect_idle=False, window_title=win_target)
        return (
            {"success": True, "action": "gui_key", "key": res.get("key"), "presses": presses, "reasoning": reasoning, "details": f"Pressed key '{res.get('key')}' ({presses}x)."}
            if res.get("success")
            else {"success": False, "error": res.get("error") or f"Failed to press key '{key_name}'."}
        )

    if action in ("gui_click", "gui_uia_click"):
        from .gui_automation import click_position, focus_window
        x_val, y_val = data.get("x"), data.get("y")
        if x_val is not None and y_val is not None:
            res = click_position(int(x_val), int(y_val), respect_idle=False)
            return (
                {"success": True, "action": "gui_click", "position": res.get("position"), "reasoning": reasoning, "details": f"Clicked at {res.get('position')}."}
                if res.get("success")
                else {"success": False, "error": res.get("error")}
            )
        from .uia_explorer import get_clickable_elements
        elem_query = str(data.get("element") or data.get("file_content") or data.get("text") or "").strip()
        win_query = str(data.get("window") or target or "").strip()
        if not elem_query:
            return {"success": False, "error": "No element name or (x, y) coordinates supplied for UI click."}
        if win_query:
            focus_window(win_query)
        matched = [e for e in get_clickable_elements(win_query) if elem_query.lower() in e["name"].lower()]
        if not matched:
            return {"success": False, "error": f"UI element '{elem_query}' not found in '{win_query}'."}
        el = matched[0]
        cx, cy = el["rect"]["center_x"], el["rect"]["center_y"]
        res = click_position(cx, cy, respect_idle=False)
        return (
            {"success": True, "action": "gui_uia_click", "element": el["name"], "reasoning": reasoning, "details": f"Clicked '{el['name']}' ({el['type']}) at ({cx}, {cy})."}
            if res.get("success")
            else {"success": False, "error": res.get("error")}
        )

    if action == "run_terminal":
        cmd_str = (data.get("command") or target or "").strip()
        if m := _NOTEPAD_FLAG_RE.match(cmd_str):
            return _exec_open_app_and_type("notepad.exe", m.group(1), reasoning)
        if any(tok in cmd_str.lower() for tok in _DANGEROUS_SHELL_TOKENS):
            return {"success": False, "error": f"Command '{cmd_str}' was blocked for safety reasons."}
        return {"success": True, "action": "run_terminal", "command": cmd_str, "reasoning": reasoning, "details": f"Executing terminal command: '{cmd_str}'"}

    if action == "read_inbox":
        try:
            emails = read_inbox(count=int(data.get("email_index") or 20))
            body = "\n\n".join(f"[{e['index']}] From: {e['sender']} | Subject: {e['subject']}\nPreview: {e['preview']}" for e in emails) or "Inbox is empty."
            return {"success": True, "action": "read_inbox", "details": f"Recent Emails:\n\n{body}", "reasoning": reasoning}
        except Exception as e:
            return {"success": False, "error": f"Failed to read inbox: {e}"}

    if action == "file_search":
        dest_dir = _expand_user_path(str(data.get("file_dest") or "")) or None
        results = search_files(target, dest_dir)
        body = "\n".join(f"- {r['name']} ({r['type']}) at {r['path']}" for r in results) or "No files found matching query."
        return {"success": True, "action": "file_search", "details": f"Search Results:\n{body}", "reasoning": reasoning}

    if action == "clipboard_get":
        res = clipboard_get()
        return {"success": True, "action": "clipboard_get", "content": res.get("content", ""), "details": res.get("details"), "reasoning": reasoning} if res.get("success") else {"success": False, "error": res.get("error")}

    if action in ("media_key", "media_play_pause", "media_pause", "media_play", "media_next", "media_previous", "media_stop", "media_mute", "media_skip"):
        key_name = (data.get("key") or target or "play_pause") if action == "media_key" else (target or action.replace("media_", ""))
        res = send_media_key(key_name)
        return {"success": res.get("success", False), "action": "media_key", "key": key_name, "details": res.get("details"), "reasoning": reasoning}

    if action in ("screen_glance", "active_window", "look_at_screen"):
        res = get_screen_glance()
        return {"success": res.get("success", False), "action": "screen_glance", "window": res.get("window"), "clipboard": res.get("clipboard"), "screenshot_path": res.get("screenshot_path"), "details": res.get("details"), "reasoning": reasoning}

    if action == "screenshot_vision":
        shot = take_screenshot()
        if not shot.get("success"):
            return {"success": False, "error": shot.get("error") or "Failed to capture screenshot."}
        return {
            "success": True,
            "action": "screenshot_vision",
            "screenshot_path": shot.get("path"),
            "question": target or data.get("question") or "Describe what is currently on my screen.",
            "reasoning": reasoning,
            "details": shot.get("details"),
        }

    if action in ("install_app", "search_app"):
        from . import app_installer
        res = getattr(app_installer, action)(target)
        res["reasoning"] = reasoning
        return res

    lvl = data.get("level")
    parsed_vol = _parse_level_param(lvl, target, get_volume) if action == "system_volume" else None
    parsed_bri = _parse_level_param(lvl, target, get_brightness) if action == "system_brightness" else None
    file_target = _expand_user_path(target)
    file_dest = _expand_user_path(str(data.get("file_dest") or data.get("destination") or data.get("dest") or ""))
    file_body = str(data.get("file_content") if data.get("file_content") is not None else (data.get("content") or data.get("text") or ""))

    direct_map = {
        "run_python": lambda: {"success": True, "action": "run_python", "command": target or str(data.get("code") or ""), "reasoning": reasoning, "details": "Executing Python script in sandbox."},
        "draft_email": lambda: {"success": True, "action": "draft_email", "to": data.get("email_to") or target, "subject": data.get("email_subject") or data.get("subject") or "No Subject", "body": data.get("email_body") or data.get("body") or "", "reasoning": reasoning},
        "send_email": lambda: {"success": True, "action": "draft_email", "to": data.get("email_to") or target, "subject": data.get("email_subject") or data.get("subject") or "No Subject", "body": data.get("email_body") or data.get("body") or "", "reasoning": reasoning},
        "reply_email": lambda: _wrap_result("reply_email", reply_to_email(index=int(data.get("email_index") or 1), reply_body=data.get("email_body") or ""), reasoning),
        "file_create": lambda: _wrap_result("file_create", create_file(file_target, file_body), reasoning),
        "file_move": lambda: _wrap_result("file_move", move_file(file_target, file_dest), reasoning),
        "file_rename": lambda: _wrap_result("file_rename", rename_file(file_target, str(data.get("file_new_name") or data.get("new_name") or "")), reasoning),
        "file_delete": lambda: {"success": True, "action": "file_delete", "path": file_target, "reasoning": reasoning},
        "file_read": lambda: _wrap_result("file_read", read_file_content(file_target), reasoning, detail_fmt=f"File Content of {file_target}:\n\n{{content}}"),
        "system_volume": lambda: _wrap_result("system_volume", get_volume() if parsed_vol is None else set_volume(parsed_vol), reasoning),
        "system_brightness": lambda: _wrap_result("system_brightness", get_brightness() if parsed_bri is None else set_brightness(parsed_bri), reasoning),
        "system_lock": lambda: _wrap_result("system_lock", lock_screen(), reasoning),
        "system_power_mode": lambda: _wrap_result("system_power_mode", set_power_mode(_normalize_power_mode(target or str(data.get("mode") or ""))), reasoning),
        "system_screenshot": lambda: _wrap_result("system_screenshot", take_screenshot(), reasoning),
        "system_info": lambda: _wrap_result("system_info", get_system_info(), reasoning),
        "clipboard_set": lambda: _wrap_result("clipboard_set", clipboard_set(data.get("file_content") or data.get("text") or data.get("content") or target), reasoning),
        "schedule_meeting": lambda: {"success": True, "action": "schedule_meeting", "subject": data.get("subject") or data.get("email_subject") or target or "Meeting", "date": data.get("date") or "", "time": data.get("time") or "", "duration": data.get("duration") or 60, "body": data.get("body") or data.get("email_body") or "Scheduled via OrchestraAI", "reasoning": reasoning},
        "calendar_schedule": lambda: {"success": True, "action": "schedule_meeting", "subject": data.get("subject") or data.get("email_subject") or target or "Meeting", "date": data.get("date") or "", "time": data.get("time") or "", "duration": data.get("duration") or 60, "body": data.get("body") or data.get("email_body") or "Scheduled via OrchestraAI", "reasoning": reasoning},
        "set_reminder": lambda: {"success": True, "action": "set_reminder", "message": data.get("message") or target or data.get("email_body") or "Reminder!", "date": data.get("date") or "", "time": data.get("time") or "", "reasoning": reasoning},
        "phone_call": lambda: {"success": True, "action": "phone_call", "target": target, "details": f"Conversational AI calling to {target} is queued.", "reasoning": reasoning},
    }
    handler = direct_map.get(action)
    return handler() if handler else {"success": False, "error": f"Invalid or unsupported system command action: {action}."}


def _execute_single_action_dict(data: Dict[str, Any]) -> Dict[str, Any]:
    action = (data.get("action") or "").lower().strip()
    target = (data.get("target") or "").strip()
    browser = (data.get("browser") or "").lower().strip() if data.get("browser") else None
    reasoning = data.get("reasoning") or ""

    from .action_planner import AStarActionPlanner

    def _fetch_user_prefs():
        try:
            from orchestra.memory.user_profile import UserProfileMemory
            return UserProfileMemory().get_all_preferences()
        except Exception:
            return []

    node = AStarActionPlanner(check_app_installation_status, _fetch_user_prefs).plan_optimal_action(
        raw_action=action, target=target, browser=browser, reasoning=reasoning, extra_data=data
    )
    if node.action != action or node.target != target:
        if node.action == "play_media" and target and not data.get("query"):
            data = {**data, "query": target}
        action, target, browser = node.action, node.target, (node.browser or browser)
        if node.executive_decision:
            reasoning = f"{reasoning} [Executive Decision: {node.executive_decision}]" if reasoning else node.executive_decision

    if preflight := _preflight_payload(action, target, data, reasoning):
        return preflight
    return _dispatch_action(action, target, browser, reasoning, data)


def execute_system_command(response_content: Any) -> Dict[str, Any]:
    """Parse structured JSON action payload (single or multi-step sequence), run A* planner, and dispatch."""
    try:
        steps_list: Optional[List[Dict[str, Any]]] = None
        top_reasoning = ""

        if isinstance(response_content, list):
            steps_list = [s for s in response_content if isinstance(s, dict)]
        elif isinstance(response_content, dict):
            data = response_content
            if isinstance(data.get("steps"), list):
                steps_list = [s for s in data["steps"] if isinstance(s, dict)]
                top_reasoning = data.get("reasoning") or ""
        else:
            raw_text = str(response_content or "").strip()
            if raw_text.lstrip().startswith("["):
                import json as _json
                try:
                    parsed_arr = _json.loads(raw_text)
                    if isinstance(parsed_arr, list):
                        steps_list = [s for s in parsed_arr if isinstance(s, dict)]
                except Exception:
                    pass

            if steps_list is None:
                from ..utils.json_utils import extract_json
                try:
                    data = extract_json(raw_text)
                except Exception:
                    return {"success": False, "error": "No JSON payload found in model output."}
                if isinstance(data.get("steps"), list):
                    steps_list = [s for s in data["steps"] if isinstance(s, dict)]
                    top_reasoning = data.get("reasoning") or ""

        if steps_list is not None:
            if not steps_list:
                return {"success": False, "error": "Empty multi-step sequence payload."}
            results: List[Dict[str, Any]] = []
            for idx, step in enumerate(steps_list[:6]):
                res = _execute_single_action_dict(step)
                results.append(res)
                if res.get("app_not_found") or not res.get("success"):
                    done_msg = f" Completed {idx} prior step(s)." if idx else ""
                    return {
                        "success": False,
                        "action": "sequence",
                        "steps": results,
                        "app_not_found": res.get("app_not_found", False),
                        "app_name": res.get("app_name"),
                        "error": f"Step {idx + 1} failed: {res.get('error', 'Unknown error')}.{done_msg}",
                    }
            summary = " | ".join(r.get("details") or r.get("action") or "OK" for r in results)
            return {
                "success": True,
                "action": "sequence",
                "steps": results,
                "reasoning": top_reasoning or results[0].get("reasoning", ""),
                "details": summary,
            }

        return _execute_single_action_dict(data)
    except Exception as e:
        return {"success": False, "error": f"Failed to execute system command: {e}"}


def install_application(app_name: str) -> Dict[str, Any]:
    from .app_installer import install_app
    return install_app(app_name)


def parse_reminder_target(message: str, date_str: str, time_str: str):
    """
    Robust date & time parser that supports both wall-clock times and natural relative intervals
    (e.g., '1hr', 'after 1 hr', 'in 30 mins', '2 hours', '10s').
    Returns: (target_datetime, duration_seconds)
    """
    now = datetime.now()
    combined_text = f"{time_str or ''} {date_str or ''} {message or ''}".strip()

    # 1. Check for relative time patterns
    h_match = re.search(r'\b(?:in\s+)?(\d+)\s*(?:hours?|hrs?|h)\b', combined_text, re.IGNORECASE)
    m_match = re.search(r'\b(?:in\s+)?(\d+)\s*(?:minutes?|mins?|m)\b', combined_text, re.IGNORECASE)
    s_match = re.search(r'\b(?:in\s+)?(\d+)\s*(?:seconds?|secs?|s)\b', combined_text, re.IGNORECASE)

    hours = int(h_match.group(1)) if h_match else 0
    minutes = int(m_match.group(1)) if m_match else 0
    seconds = int(s_match.group(1)) if s_match else 0
    rel_seconds = hours * 3600 + minutes * 60 + seconds

    if rel_seconds > 0:
        target_dt = now + timedelta(seconds=rel_seconds)
        return target_dt, float(rel_seconds)

    # 2. Check for explicit wall-clock date / time
    target_dt = parse_date_time(date_str, time_str)
    if target_dt <= now:
        # If the parsed time has already passed today, assume it's for tomorrow or a minimum 5-minute timer
        if time_str and not date_str:
            target_dt = target_dt + timedelta(days=1)
        else:
            target_dt = now + timedelta(minutes=5)

    duration_sec = max(5.0, (target_dt - now).total_seconds())
    return target_dt, duration_sec


def parse_date_time(date_str: str, time_str: str):
    today = datetime.today()
    parsed_date, parsed_time = today.date(), today.time()
    if date_str:
        try:
            parsed_date = datetime.strptime(date_str.strip(), "%Y-%m-%d").date()
        except Exception:
            pass
    if time_str:
        t_clean = time_str.strip().upper()
        for fmt in ("%I:%M %p", "%I:%M%p", "%H:%M", "%I %p", "%I%p"):
            try:
                parsed_time = datetime.strptime(t_clean, fmt).time()
                break
            except Exception:
                continue
    return datetime.combine(parsed_date, parsed_time)


def _get_outlook_com():
    import win32com.client
    try:
        return win32com.client.GetActiveObject("Outlook.Application")
    except Exception:
        return win32com.client.Dispatch("Outlook.Application")


def schedule_meeting_handler(subject: str, date_str: str, time_str: str, duration_minutes: int, body: str) -> Dict[str, Any]:
    res = schedule_outlook_meeting(subject, date_str, time_str, duration_minutes, body)
    return res if res["success"] else create_ics_file_and_open(subject, date_str, time_str, duration_minutes, body)


def set_reminder_handler(
    message: str,
    date_str: str,
    time_str: str,
    persist_to_db: bool = True,
    db: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Native built-in reminder and timer scheduler.
    Stores into DARKI's SQLite memory, schedules with ProactiveEngine,
    and activates the top-of-screen live HUD countdown timer.
    """
    import os
    if os.environ.get("PYTEST_CURRENT_TEST"):
        persist_to_db = False

    clean_msg = (message or "Reminder").strip()
    target_dt, duration_sec = parse_reminder_target(clean_msg, date_str, time_str)
    target_ts = target_dt.timestamp()

    import uuid
    rem_id = f"rem_{uuid.uuid4().hex[:8]}"

    # 1. Persist directly to SQLite MemoryDatabase
    if persist_to_db:
        try:
            if db is None:
                from ..memory.database import MemoryDatabase
                target_db = MemoryDatabase()
            else:
                target_db = db
            target_db.save_reminder(
                reminder_id=rem_id,
                title=clean_msg,
                target_timestamp=target_ts,
                message=clean_msg,
                spoken_text=f"Time's up! Reminder: {clean_msg}",
                source_event="user_timer",
                fired=False,
            )
        except Exception as e:
            logger.debug(f"[Reminder] DB persist fallback: {e}")

    # 2. Register with ProactiveEngine if running
    if persist_to_db:
        try:
            from ..assistant.proactive_engine import ScheduledReminder
            from ..server import proactive_engine
            if proactive_engine:
                proactive_engine.schedule_reminder(ScheduledReminder(
                    id=rem_id,
                    title=clean_msg,
                    target_timestamp=target_ts,
                    message=clean_msg,
                    spoken_text=f"Time's up! Reminder: {clean_msg}",
                    source_event="user_timer",
                    fired=False,
                ))
        except Exception as e:
            logger.debug(f"[Reminder] ProactiveEngine registration: {e}")

    # 3. Emit live UI action for the top-of-screen Timer HUD pill
    timer_payload = {
        "id": rem_id,
        "title": clean_msg,
        "duration": duration_sec,
        "target_timestamp": target_ts,
    }
    try:
        from ..events import event_bus
        event_bus.emit("ui_action", {"action": "start_timer", "timer": timer_payload, "source_client": "system_executor"})
    except Exception as e:
        logger.debug(f"[Reminder] UI action emit: {e}")

    time_fmt = target_dt.strftime("%I:%M %p").lstrip("0")
    if duration_sec < 60:
        dur_desc = f"{int(duration_sec)} sec"
    elif duration_sec < 3600:
        dur_desc = f"{int(duration_sec // 60)} min"
    else:
        dur_desc = f"{duration_sec / 3600:.1f} hr".replace(".0", "")

    return {
        "success": True,
        "action": "set_reminder",
        "details": f"Set native reminder for '{clean_msg}' at {time_fmt} ({dur_desc}). Live countdown active at the top of your screen.",
        "timer": timer_payload,
    }


def schedule_outlook_meeting(subject: str, date_str: str, time_str: str, duration_minutes: int, body: str) -> Dict[str, Any]:
    try:
        item = _get_outlook_com().CreateItem(1)
        start_dt = parse_date_time(date_str, time_str)
        item.Start, item.Duration, item.Subject, item.Body = start_dt.strftime("%Y-%m-%d %H:%M"), int(duration_minutes), subject, body
        item.ReminderSet, item.ReminderMinutesBeforeStart = True, 15
        item.Save()
        return {"success": True, "details": f"Directly scheduled meeting '{subject}' in Outlook calendar for {start_dt.strftime('%Y-%m-%d at %I:%M %p')} ({duration_minutes} mins)."}
    except Exception as e:
        return {"success": False, "error": f"Outlook automation failed: {e}"}


def create_ics_file_and_open(subject: str, date_str: str, time_str: str, duration_minutes: int, body: str) -> Dict[str, Any]:
    try:
        start_dt = parse_date_time(date_str, time_str)
        end_dt = start_dt + timedelta(minutes=int(duration_minutes))
        ics = (
            "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//OrchestraAI//Calendar Event//EN\n"
            "CALSCALE:GREGORIAN\nMETHOD:PUBLISH\nBEGIN:VEVENT\n"
            f"SUMMARY:{subject}\nDESCRIPTION:{body}\n"
            f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M%S')}\nDTEND:{end_dt.strftime('%Y%m%dT%H%M%S')}\n"
            "STATUS:CONFIRMED\nBEGIN:VALARM\nTRIGGER:-PT15M\nACTION:DISPLAY\nDESCRIPTION:Reminder\nEND:VALARM\n"
            "END:VEVENT\nEND:VCALENDAR"
        )
        out_dir = Path(settings.project_root) / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
        ics_file = out_dir / "scheduled_event.ics"
        ics_file.write_text(ics, encoding="utf-8")
        os.startfile(str(ics_file))
        return {"success": True, "details": f"Generated calendar event file '{ics_file.name}' and opened it in your default calendar application."}
    except Exception as e:
        return {"success": False, "error": f"Failed to generate calendar file: {e}"}


def create_outlook_task(subject: str, date_str: str, time_str: str, body: str) -> Dict[str, Any]:
    try:
        task = _get_outlook_com().CreateItem(3)
        due_dt = parse_date_time(date_str, time_str)
        due_str = due_dt.strftime("%Y-%m-%d %H:%M")
        task.Subject, task.Body, task.DueDate, task.ReminderSet, task.ReminderTime = subject, body, due_str, True, due_str
        task.Save()
        return {"success": True, "details": f"Directly scheduled task/reminder '{subject}' in Outlook for {due_dt.strftime('%Y-%m-%d at %I:%M %p')}."}
    except Exception as e:
        return {"success": False, "error": f"Outlook Task automation failed: {e}"}


def schedule_windows_toast(subject: str, date_str: str, time_str: str) -> Dict[str, Any]:
    """Safe Windows Task Scheduler popup using Base64 EncodedCommand to prevent quote-splitting errors."""
    try:
        import uuid, base64
        target_dt, _ = parse_reminder_target(subject, date_str, time_str)
        task_name = f"OrchestraAI_Reminder_{str(uuid.uuid4())[:8]}"
        escaped = subject.replace("'", "''")
        ps_code = (
            "[System.Reflection.Assembly]::LoadWithPartialName('System.Windows.Forms') | Out-Null; "
            f"[System.Windows.Forms.MessageBox]::Show('{escaped}', 'OrchestraAI Reminder')"
        )
        encoded_cmd = base64.b64encode(ps_code.encode("utf-16le")).decode("ascii")
        ps_cmd = (
            f"Register-ScheduledTask -TaskName '{task_name}' "
            f"-Action (New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-WindowStyle Hidden -EncodedCommand {encoded_cmd}') "
            f"-Trigger (New-ScheduledTaskTrigger -Once -At '{target_dt.strftime('%Y-%m-%dT%H:%M:%S')}') -Force"
        )
        res = subprocess.run(["powershell", "-Command", ps_cmd], capture_output=True, text=True, shell=True)
        if res.returncode == 0:
            return {"success": True, "details": f"Scheduled a local Windows popup reminder '{subject}' for {target_dt.strftime('%Y-%m-%d at %I:%M %p')}."}
        return {"success": False, "error": f"PowerShell scheduling failed: {res.stderr.strip()}"}
    except Exception as e:
        return {"success": False, "error": f"Windows task scheduling failed: {e}"}


def check_app_installation_status(app_name: str) -> Dict[str, Any]:
    app_key = app_name.lower().strip()
    mapped = APP_MAP.get(app_key)
    proto = mapped["protocol"] if mapped else app_key
    protocols = ("ms-outlook", "outlook") if app_key == "outlook" else (proto,)
    protocol_found = False
    try:
        import winreg
        for p_name in protocols:
            try:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, p_name):
                    protocol_found = True
                    break
            except Exception:
                continue
    except Exception:
        pass

    resolved_path = None
    if app_key in ("brave", "chrome", "edge"):
        resolved_path = get_browser_path(app_key)
    elif app_key == "outlook":
        p = get_outlook_path()
        if p and p != "outlook.exe" and Path(p).exists():
            resolved_path = p
    if not resolved_path:
        resolved_path = find_windows_executable(app_key)

    return {
        "installed": protocol_found or bool(resolved_path),
        "app_name": mapped["name"] if mapped else app_name,
        "winget_id": mapped["winget_id"] if mapped else None,
        "web_fallback": mapped["web_fallback"] if mapped else None,
        "store_query": mapped["store_query"] if mapped else app_name,
        "path": resolved_path or None,
    }
