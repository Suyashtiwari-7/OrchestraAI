"""
OrchestraAI — GUI Automation Tool
=====================================
Gives DARKI direct control over the desktop: type into any app,
click anywhere on screen, press keyboard shortcuts, and focus windows.
This is the bridge that makes DARKI act like JARVIS — no limitations.
"""

import logging
import time
from typing import Optional

logger = logging.getLogger("orchestra.gui_automation")


_last_synthetic_pos: Optional[tuple] = None

_HOTKEY_ALIASES = {
    "control": "ctrl",
    "ctl": "ctrl",
    "return": "enter",
    "escape": "esc",
    "windows": "win",
    "super": "win",
    "cmd": "win",
    "spacebar": "space",
    "del": "delete",
}

_PROCESS_ALIASES = {
    "edge": "msedge",
    "msedge": "msedge",
    "brave": "brave",
    "chrome": "chrome",
    "notepad": "notepad",
    "calculator": "calculatorapp",
    "calc": "calculatorapp",
    "word": "winword",
    "winword": "winword",
    "excel": "excel",
    "vscode": "code",
    "code": "code",
    "explorer": "explorer",
    "powershell": "powershell",
    "cmd": "cmd",
}


def _normalize_key_name(key: str) -> str:
    cleaned = key.strip().lower()
    return _HOTKEY_ALIASES.get(cleaned, cleaned)


def _get_window_process_stem(hwnd: int) -> str:
    try:
        import win32process
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid:
            try:
                import psutil
                return psutil.Process(pid).name().rsplit(".", 1)[0].lower()
            except Exception:
                pass
    except Exception:
        pass
    return ""


def _find_matching_windows(query: str) -> list[dict]:
    """Return visible non-empty windows ranked by process-stem match then title match."""
    import win32gui

    clean_q = (query or "").strip().lower()
    stem_q = _PROCESS_ALIASES.get(clean_q.removesuffix(".exe"), clean_q.removesuffix(".exe"))
    matches = []

    def enum_callback(hwnd, _):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = win32gui.GetWindowText(hwnd) or ""
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            if (right - left) <= 0 or (bottom - top) <= 0:
                return
            proc_stem = _get_window_process_stem(hwnd)
            proc_hit = bool(stem_q and proc_stem and (proc_stem == stem_q or stem_q in proc_stem))
            title_low = title.lower()
            title_hit = bool(clean_q and clean_q in title_low) or bool(stem_q and stem_q in title_low)
            if not proc_hit and not title_hit:
                return
            if not title and not proc_hit:
                return
            # Rank: exact process match beats substring process match, which beats title-only match
            # (prevents a browser tab titled "Notepad chat" from stealing focus from notepad.exe)
            if proc_stem == stem_q and stem_q:
                score = 0
            elif proc_hit:
                score = 1
            elif title_low == clean_q:
                score = 2
            else:
                score = 3
            matches.append({"hwnd": hwnd, "title": title or proc_stem, "proc": proc_stem, "score": score})
        except Exception:
            pass

    win32gui.EnumWindows(enum_callback, None)
    matches.sort(key=lambda m: (m["score"], len(m["title"])))
    return matches


def _force_foreground(hwnd: int) -> bool:
    """Reliably bring `hwnd` to foreground even when called from a background server process."""
    import ctypes
    import win32con
    import win32gui
    import win32process

    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        else:
            win32gui.ShowWindow(hwnd, win32con.SW_SHOW)

        fg_hwnd = win32gui.GetForegroundWindow()
        if fg_hwnd == hwnd:
            return True

        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        fg_tid = win32process.GetWindowThreadProcessId(fg_hwnd)[0] if fg_hwnd else 0
        tgt_tid = win32process.GetWindowThreadProcessId(hwnd)[0]

        attached_cur = False
        attached_fg = False
        try:
            if cur_tid and tgt_tid and cur_tid != tgt_tid:
                attached_cur = bool(ctypes.windll.user32.AttachThreadInput(cur_tid, tgt_tid, True))
            if fg_tid and tgt_tid and fg_tid != tgt_tid:
                attached_fg = bool(ctypes.windll.user32.AttachThreadInput(fg_tid, tgt_tid, True))
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            # Windows foreground lock fallback: brief synthetic Alt tap unlocks SetForegroundWindow
            try:
                user32 = ctypes.windll.user32
                user32.keybd_event(0x12, 0, 0, 0)
                user32.keybd_event(0x12, 0, 2, 0)
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
        finally:
            if attached_fg:
                try:
                    ctypes.windll.user32.AttachThreadInput(fg_tid, tgt_tid, False)
                except Exception:
                    pass
            if attached_cur:
                try:
                    ctypes.windll.user32.AttachThreadInput(cur_tid, tgt_tid, False)
                except Exception:
                    pass

        time.sleep(0.08)
        new_fg = win32gui.GetForegroundWindow()
        if new_fg == hwnd:
            return True
        if new_fg and _get_window_process_stem(new_fg) and _get_window_process_stem(new_fg) == _get_window_process_stem(hwnd):
            return True
        return new_fg == 0  # Allow when desktop has no foreground owner (e.g. session-0/offscreen)
    except Exception:
        return False


def _focus_editor_control(hwnd: int) -> None:
    """Best-effort UIA focus on inner Document/Edit control (essential for Win11 tabbed Notepad)."""
    try:
        from pywinauto import Desktop
        win = Desktop(backend="uia").window(handle=hwnd)
        for ctrl_type in ("Document", "Edit"):
            try:
                desc = win.descendants(control_type=ctrl_type)
                if desc:
                    desc[0].set_focus()
                    return
            except Exception:
                continue
    except Exception:
        pass


def _paste_with_clipboard_restore(text: str, interval: float = 0.02) -> None:
    """Paste text reliably with Unicode support while restoring prior clipboard contents."""
    import pyautogui

    if not text:
        return

    try:
        import pyperclip
        prev_clip = None
        try:
            prev_clip = pyperclip.paste()
        except Exception:
            prev_clip = None

        pyperclip.copy(text)
        time.sleep(0.05)
        pyautogui.hotkey("ctrl", "v")
        time.sleep(0.15)
        if isinstance(prev_clip, str) and prev_clip != text:
            try:
                pyperclip.copy(prev_clip)
            except Exception:
                pass
        return
    except Exception:
        pyautogui.write(text, interval=interval)


def wait_for_human_idle(idle_seconds: float = 4.5, check_interval: float = 0.5):
    """
    Checks if the user moved the mouse. If human activity is detected,
    yields control and pauses execution until the mouse is steady for `idle_seconds`.
    """
    global _last_synthetic_pos
    try:
        import pyautogui
        current_pos = pyautogui.position()

        # If user moved the mouse away from where DARKI left it
        if _last_synthetic_pos is not None and current_pos != _last_synthetic_pos:
            logger.info(f"[GUI] Human mouse movement detected at {current_pos}. Yielding control to user...")

            still_time = 0.0
            last_check_pos = current_pos

            while still_time < idle_seconds:
                time.sleep(check_interval)
                new_pos = pyautogui.position()
                if new_pos == last_check_pos:
                    still_time += check_interval
                else:
                    still_time = 0.0
                    last_check_pos = new_pos

            logger.info(f"[GUI] Mouse stationary for {idle_seconds}s. Resuming autonomous action.")

        _last_synthetic_pos = pyautogui.position()
    except Exception as e:
        logger.debug(f"[GUI] Idle check bypassed: {e}")


def focus_window(title_substring: str) -> dict:
    """Find and bring a window to the foreground by process name or partial title match."""
    try:
        matches = _find_matching_windows(title_substring)
        if not matches:
            return {"success": False, "error": f"No window found matching '{title_substring}'."}

        target = matches[0]
        if not _force_foreground(target["hwnd"]):
            return {"success": False, "error": f"Found window '{target['title']}', but Windows prevented bringing it to the foreground."}
        return {"success": True, "window_title": target["title"], "process_name": target["proc"]}
    except Exception as e:
        return {"success": False, "error": str(e)}


def type_text(
    text: str,
    interval: float = 0.02,
    respect_idle: bool = True,
    window_title: Optional[str] = None,
) -> dict:
    """Type text into the target window (or currently focused window) using keyboard simulation."""
    try:
        if window_title:
            foc = focus_window(window_title)
            if not foc.get("success"):
                return foc
            time.sleep(0.2)

        if respect_idle:
            wait_for_human_idle()

        time.sleep(0.2)
        _paste_with_clipboard_restore(text, interval=interval)
        return {"success": True, "typed_length": len(text), "window_title": window_title or "active window"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def press_hotkey(*keys, respect_idle: bool = True, window_title: Optional[str] = None) -> dict:
    """Press a keyboard shortcut (e.g., ctrl+s, alt+f4, ctrl+shift+n)."""
    try:
        if window_title:
            foc = focus_window(window_title)
            if not foc.get("success"):
                return foc
            time.sleep(0.15)

        if respect_idle:
            wait_for_human_idle()
        import pyautogui
        normalized = [_normalize_key_name(k) for k in keys if k and k.strip()]
        if not normalized:
            return {"success": False, "error": "No valid hotkey keys specified."}
        time.sleep(0.15)
        pyautogui.hotkey(*normalized)
        return {"success": True, "keys": "+".join(normalized)}
    except Exception as e:
        return {"success": False, "error": str(e)}


def press_key(
    key: str,
    presses: int = 1,
    respect_idle: bool = True,
    window_title: Optional[str] = None,
) -> dict:
    """Press a single key (e.g., enter, tab, escape, down, up)."""
    try:
        if window_title:
            foc = focus_window(window_title)
            if not foc.get("success"):
                return foc
            time.sleep(0.15)

        if respect_idle:
            wait_for_human_idle()
        import pyautogui
        norm_key = _normalize_key_name(key)
        time.sleep(0.1)
        pyautogui.press(norm_key, presses=max(1, int(presses)))
        return {"success": True, "key": norm_key, "presses": presses}
    except Exception as e:
        return {"success": False, "error": str(e)}


def click_position(x: int, y: int, button: str = "left", respect_idle: bool = True) -> dict:
    """Click at a specific screen coordinate."""
    global _last_synthetic_pos
    try:
        if respect_idle:
            wait_for_human_idle()
        import pyautogui
        time.sleep(0.1)
        pyautogui.click(x, y, button=button)
        _last_synthetic_pos = (x, y)
        return {"success": True, "position": f"({x}, {y})", "button": button}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _derive_window_query(app_command: str, window_title: Optional[str]) -> str:
    if window_title and window_title.strip():
        return window_title.strip()
    token = (app_command or "").strip().strip('"\'').split(" ", 1)[0]
    stem = token.rsplit("\\", 1)[-1].rsplit("/", 1)[-1].lower()
    return stem.removesuffix(".exe") or "notepad"


def open_app_and_type(
    app_command: str,
    text: str,
    wait_seconds: float = 1.5,
    window_title: Optional[str] = None,
) -> dict:
    """
    Open an application, actively wait until its window appears and holds foreground focus,
    then paste/type text directly into it (restoring prior clipboard afterwards).
    """
    try:
        import subprocess

        win_query = _derive_window_query(app_command, window_title)
        try:
            pre_hwnds = {m["hwnd"] for m in _find_matching_windows(win_query)}
        except Exception:
            pre_hwnds = set()

        cmd = (app_command or "").strip() or "notepad.exe"
        if cmd.lower() == "notepad":
            cmd = "notepad.exe"

        subprocess.Popen(cmd, shell=True)
        logger.info(f"Launched '{cmd}', polling for '{win_query}' window (up to {max(wait_seconds * 4, 6.0):.1f}s)...")

        deadline = time.time() + max(wait_seconds * 4.0, 6.0)
        settled_fallback_at = time.time() + min(wait_seconds, 1.2)
        target_match = None

        while time.time() < deadline:
            try:
                current = _find_matching_windows(win_query)
            except Exception:
                current = []

            fresh = [m for m in current if m["hwnd"] not in pre_hwnds]
            if fresh:
                target_match = fresh[0]
                break
            if current and time.time() >= settled_fallback_at:
                # Single-instance tabbed apps (e.g. Win11 Notepad) reuse an existing HWND with a new tab
                target_match = current[0]
                break
            time.sleep(0.15)

        if not target_match:
            return {
                "success": False,
                "error": f"Launched '{cmd}', but no visible window matching '{win_query}' appeared within timeout.",
            }

        if not _force_foreground(target_match["hwnd"]):
            return {
                "success": False,
                "error": f"Opened '{target_match['title']}', but could not bring it into focus before typing.",
            }

        # Give newly created WinUI3 / desktop edit canvas a short settle window and focus inner editor
        time.sleep(0.35)
        _focus_editor_control(target_match["hwnd"])

        if text:
            _paste_with_clipboard_restore(text)

        return {
            "success": True,
            "action": "open_app_and_type",
            "app": cmd,
            "window_title": target_match["title"],
            "typed_length": len(text),
            "details": f"Opened '{target_match['title']}' and typed {len(text)} character(s) directly into it.",
        }
    except Exception as e:
        return {"success": False, "error": str(e)}
