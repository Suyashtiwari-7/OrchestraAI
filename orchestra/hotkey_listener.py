"""
OrchestraAI — DARKI Global Hotkey Listener (Native Win32 + Qt Event Filter)
===========================================================================
Uses Windows native RegisterHotKey directly inside Qt's QAbstractNativeEventFilter
event stream. No external keyboard hook libraries or admin privileges needed, and
zero idle timer polling while waiting.

Global Hotkeys (active system-wide across apps/browsers):
  - Alt+S (Hold):   Push-to-Talk (Press & Hold to Speak, Release Alt or S to Send)
  - Alt+R:          Toggle Floating Companion (Summon on cursor monitor / Hide)
  - Alt+C:          Open / Focus Full Chat Window
"""

import ctypes
import ctypes.wintypes as wintypes
import logging
import sys
import time
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("orchestra.hotkey")

# Win32 constants
MOD_ALT = 0x0001
MOD_NOREPEAT = 0x4000
VK_S = 0x53
VK_R = 0x52
VK_C = 0x43
VK_MENU = 0x12          # Any Alt key (Left or Right Alt)
WM_HOTKEY = 0x0312
ERROR_HOTKEY_ALREADY_REGISTERED = 1409

try:
    user32 = ctypes.WinDLL("user32", use_last_error=True) if sys.platform == "win32" else None
except Exception:
    user32 = None

# Canonical Hotkey IDs
HOTKEY_PTT_ALT_S = 1
HOTKEY_TOGGLE_ROBOT = 2
HOTKEY_FULL_CHAT = 3

HOTKEY_SPECS = (
    (HOTKEY_PTT_ALT_S, MOD_ALT | MOD_NOREPEAT, VK_S, "Alt+S"),
    (HOTKEY_TOGGLE_ROBOT, MOD_ALT | MOD_NOREPEAT, VK_R, "Alt+R"),
    (HOTKEY_FULL_CHAT, MOD_ALT | MOD_NOREPEAT, VK_C, "Alt+C"),
)

try:
    from PyQt6.QtCore import QAbstractNativeEventFilter as _QtBaseNativeFilter
except ImportError:
    class _QtBaseNativeFilter:  # type: ignore[no-redef]
        pass


def _get_last_win32_error() -> int:
    try:
        err = int(ctypes.get_last_error() or 0)
        if err:
            return err
    except Exception:
        pass
    try:
        if user32 is not None and hasattr(ctypes, "GetLastError"):
            return int(ctypes.GetLastError() or 0)
    except Exception:
        pass
    return 0


def _conflict_hint(label: str, error_code: int) -> str:
    if error_code == ERROR_HOTKEY_ALREADY_REGISTERED:
        if label == "Alt+R":
            return (
                "Alt+R is already claimed by another app (often NVIDIA App / GeForce Experience "
                "or AMD Adrenalin overlay). Disable or remap that overlay shortcut to free Alt+R for DARKI."
            )
        return f"{label} is already claimed by another running application."
    return f"Could not register {label} (Win32 error {error_code})."


class NativeHotkeyFilter(_QtBaseNativeFilter):
    """
    True Qt QAbstractNativeEventFilter catching WM_HOTKEY directly inside the Qt
    native message stream before Qt consumes/discards queued hotkey messages.
    """

    def __init__(
        self,
        on_ptt_press: Optional[Callable[[], None]] = None,
        on_ptt_release: Optional[Callable[[], None]] = None,
        on_toggle_robot: Optional[Callable[[], None]] = None,
        on_full_chat: Optional[Callable[[], None]] = None,
        max_hold_seconds: float = 30.0,
    ):
        super().__init__()
        self.on_ptt_press = on_ptt_press
        self.on_ptt_release = on_ptt_release
        self.on_toggle_robot = on_toggle_robot
        self.on_full_chat = on_full_chat
        self.max_hold_seconds = max(2.0, float(max_hold_seconds))

        self._registered: List[int] = []
        self.registered_hotkeys: Dict[int, str] = {}
        self.failed_hotkeys: List[Dict[str, Any]] = []
        self._ptt_held = False
        self._ptt_started_at = 0.0
        self._on_ptt_hold_changed: Optional[Callable[[bool], None]] = None

    def start(self) -> List[Dict[str, Any]]:
        """Register global hotkeys with Windows and return any failed registrations."""
        if self._registered:
            return list(self.failed_hotkeys)
        self.registered_hotkeys.clear()
        self.failed_hotkeys.clear()

        if user32 is None:
            logger.warning("Win32 user32 unavailable — global hotkeys disabled on this platform.")
            return []

        for hk_id, modifiers, vk, label in HOTKEY_SPECS:
            try:
                if hasattr(ctypes, "set_last_error"):
                    ctypes.set_last_error(0)
            except Exception:
                pass
            result = user32.RegisterHotKey(None, hk_id, modifiers, vk)
            if result:
                self._registered.append(hk_id)
                self.registered_hotkeys[hk_id] = label
                logger.info(f"Global hotkey registered: {label} (ID={hk_id})")
            else:
                err = _get_last_win32_error()
                hint = _conflict_hint(label, err)
                self.failed_hotkeys.append({
                    "id": hk_id,
                    "label": label,
                    "error_code": err,
                    "conflict": err == ERROR_HOTKEY_ALREADY_REGISTERED,
                    "hint": hint,
                })
                logger.warning(f"Failed to register {label}: Win32 error {err} — {hint}")

        return list(self.failed_hotkeys)

    def stop(self):
        """Unregister all registered hotkeys and cleanly end any active PTT hold."""
        if self._ptt_held:
            self._end_ptt_hold(reason="listener stopped")
        if user32 is not None:
            for hk_id in list(self._registered):
                try:
                    user32.UnregisterHotKey(None, hk_id)
                except Exception:
                    pass
        self._registered.clear()
        self.registered_hotkeys.clear()
        logger.info("Global hotkeys unregistered.")

    def _end_ptt_hold(self, reason: str = "key released"):
        self._ptt_held = False
        if self._on_ptt_hold_changed:
            try:
                self._on_ptt_hold_changed(False)
            except Exception:
                pass
        logger.info(f"Push-to-Talk released (Alt+S — {reason}).")
        if self.on_ptt_release:
            try:
                self.on_ptt_release()
            except Exception as e:
                logger.error(f"PTT release callback failed: {e}")

    def _dispatch_hotkey_id(self, hk_id: int) -> bool:
        if hk_id == HOTKEY_PTT_ALT_S:
            if not self._ptt_held:
                self._ptt_held = True
                self._ptt_started_at = time.monotonic()
                logger.info("Hotkey pressed: Alt+S (Hold Push-to-Talk)")
                if self._on_ptt_hold_changed:
                    try:
                        self._on_ptt_hold_changed(True)
                    except Exception:
                        pass
                if self.on_ptt_press:
                    self.on_ptt_press()
            return True

        if hk_id == HOTKEY_TOGGLE_ROBOT:
            logger.info("Hotkey pressed: Alt+R (Toggle Floating Robot)")
            if self.on_toggle_robot:
                self.on_toggle_robot()
            return True

        if hk_id == HOTKEY_FULL_CHAT:
            logger.info("Hotkey pressed: Alt+C (Open / Focus Full Chat)")
            if self.on_full_chat:
                self.on_full_chat()
            return True

        return False

    def nativeEventFilter(self, eventType, message):
        """Catch Win32 WM_HOTKEY directly from Qt's native Windows event loop."""
        try:
            et = bytes(eventType)
        except Exception:
            et = b""
        if et != b"windows_generic_MSG":
            return False, 0

        try:
            addr = int(message)
            if not addr:
                return False, 0
            msg = wintypes.MSG.from_address(addr)
        except Exception:
            return False, 0

        if int(msg.message) == WM_HOTKEY:
            hk_id = int(msg.wParam)
            if self._dispatch_hotkey_id(hk_id):
                return True, 0
        return False, 0

    def poll_ptt_release(self) -> bool:
        """
        While Alt+S is held, stop as soon as EITHER S or Alt is released (prevents
        stray 's' keystrokes when Alt releases a split-second first) or after 30s.
        Returns True if a hold release occurred.
        """
        if not self._ptt_held or user32 is None:
            return False

        s_down = bool(user32.GetAsyncKeyState(VK_S) & 0x8000)
        alt_down = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
        timed_out = (time.monotonic() - self._ptt_started_at) >= self.max_hold_seconds

        if timed_out:
            self._end_ptt_hold(reason=f"max hold cap ({int(self.max_hold_seconds)}s)")
            return True
        if not (s_down and alt_down):
            released_part = "S" if not s_down else "Alt"
            self._end_ptt_hold(reason=f"{released_part} released")
            return True
        return False


class HotkeyListener:
    """
    Global Windows hotkey manager backed by QAbstractNativeEventFilter.
    Zero idle timer CPU usage; spawns a lightweight 40ms release-watch QTimer
    ONLY for the brief window while Alt+S is actively held down.
    """

    def __init__(
        self,
        on_ptt_press: Optional[Callable[[], None]] = None,
        on_ptt_release: Optional[Callable[[], None]] = None,
        on_toggle_robot: Optional[Callable[[], None]] = None,
        on_full_chat: Optional[Callable[[], None]] = None,
        max_hold_seconds: float = 30.0,
    ):
        self.on_ptt_press = on_ptt_press
        self.on_ptt_release = on_ptt_release
        self.on_toggle_robot = on_toggle_robot
        self.on_full_chat = on_full_chat
        self._native = NativeHotkeyFilter(
            on_ptt_press=on_ptt_press,
            on_ptt_release=on_ptt_release,
            on_toggle_robot=on_toggle_robot,
            on_full_chat=on_full_chat,
            max_hold_seconds=max_hold_seconds,
        )
        self._release_timer = None
        self._installed_app = None
        self.failed_hotkeys: List[Dict[str, Any]] = []
        self._native._on_ptt_hold_changed = self._toggle_release_timer

    def _toggle_release_timer(self, active: bool):
        if self._release_timer is None:
            return
        try:
            if active:
                if not self._release_timer.isActive():
                    self._release_timer.start(40)
            else:
                if self._release_timer.isActive():
                    self._release_timer.stop()
        except Exception:
            pass

    def start(self) -> List[Dict[str, Any]]:
        """Install native Qt event filter, register hotkeys, and prepare release watcher."""
        try:
            from PyQt6.QtCore import QTimer
            from PyQt6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is not None and self._installed_app is not app:
                app.installNativeEventFilter(self._native)
                self._installed_app = app

            if self._release_timer is None:
                self._release_timer = QTimer()
                self._release_timer.timeout.connect(self._native.poll_ptt_release)
        except ImportError:
            logger.warning("PyQt6 not available — native event filter disabled.")

        self.failed_hotkeys = self._native.start()
        return list(self.failed_hotkeys)

    def stop(self):
        """Stop release watcher, unregister hotkeys, and remove native event filter."""
        if self._release_timer is not None:
            try:
                self._release_timer.stop()
            except Exception:
                pass
            self._release_timer = None

        self._native.stop()

        if self._installed_app is not None:
            try:
                self._installed_app.removeNativeEventFilter(self._native)
            except Exception:
                pass
            self._installed_app = None
