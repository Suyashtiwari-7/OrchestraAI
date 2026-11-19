"""
OrchestraAI — DARKI Desktop Main Entry Point
===============================================
Launches the complete DARKI desktop assistant:
  1. Single-instance Win32 Mutex guard (summons active tray instance on duplicate launch)
  2. FastAPI server in background thread (API + Full Chat UI)
  3. DARKI floating companion widget (PyQt6) & System Tray icon
  4. Voice listener ("Hey DARKI" wake word + Alt+S Hold Push-to-Talk)
  5. System-wide native hotkeys (Alt+S, Alt+R, Alt+C)
"""

import ctypes
import ctypes.wintypes as wintypes
import logging
import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import List, Optional

# PyInstaller --noconsole sets stdout/stderr to None, which crashes uvicorn's isatty()
for _stream_name in ("stdout", "stderr"):
    if getattr(sys, _stream_name) is None:
        setattr(sys, _stream_name, open(os.devnull, "w", encoding="utf-8"))
    stream = getattr(sys, _stream_name)
    if hasattr(stream, "reconfigure"):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_handlers = [logging.StreamHandler(sys.stderr)]
for _log_dir in (Path.home() / ".orchestra_ai", PROJECT_ROOT / "output"):
    try:
        _log_dir.mkdir(parents=True, exist_ok=True)
        _handlers.insert(0, logging.FileHandler(str(_log_dir / "darki.log"), encoding="utf-8"))
        break
    except Exception:
        continue

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
    handlers=_handlers,
)
logger = logging.getLogger("orchestra.darki")

SINGLE_INSTANCE_MUTEX_NAME = "Local\\OrchestraAI_DARKI_Singleton"
ERROR_ALREADY_EXISTS = 183
RUN_REG_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "OrchestraAI_DARKI"

_full_chat_proc: Optional[subprocess.Popen] = None
_full_chat_lock = threading.Lock()


def _append_crash_log(filename: str, banner: str) -> None:
    for base in (Path.home() / ".orchestra_ai", Path(".")):
        try:
            base.mkdir(parents=True, exist_ok=True)
            with open(base / filename, "a", encoding="utf-8") as f:
                f.write(f"\n--- {banner} AT {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
                traceback.print_exc(file=f)
            return
        except Exception:
            continue


def acquire_single_instance_mutex(
    mutex_name: str = SINGLE_INSTANCE_MUTEX_NAME,
    kernel32_dll=None,
) -> tuple[bool, Optional[int]]:
    """Acquire a named Win32 mutex so only one DARKI backend/tray process runs on port 8000."""
    if sys.platform != "win32" and kernel32_dll is None:
        return True, None
    try:
        k32 = kernel32_dll or ctypes.WinDLL("kernel32", use_last_error=True)
        if hasattr(ctypes, "set_last_error"):
            ctypes.set_last_error(0)
        handle = k32.CreateMutexW(None, True, mutex_name)
        err = int(ctypes.get_last_error() or 0) if kernel32_dll is None else int(getattr(k32, "last_error", ctypes.get_last_error() or 0) or 0)
        if not handle:
            return True, None
        if err == ERROR_ALREADY_EXISTS:
            try:
                k32.CloseHandle(handle)
            except Exception:
                pass
            return False, None
        return True, int(handle)
    except Exception as e:
        logger.debug(f"Single-instance mutex check skipped: {e}")
        return True, None


def release_single_instance_mutex(handle: Optional[int], kernel32_dll=None) -> None:
    if not handle:
        return
    try:
        k32 = kernel32_dll or ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CloseHandle(handle)
    except Exception:
        pass


def summon_running_instance(action: str = "summon_robot", api_base: str = "http://127.0.0.1:8000") -> bool:
    """Ping the already-running local DARKI instance to summon the robot cleanly."""
    try:
        import requests
        resp = requests.post(f"{api_base.rstrip('/')}/api/desktop/summon", json={"action": action}, timeout=1.5)
        return resp.status_code == 200
    except Exception:
        return False


def build_autostart_command(
    frozen: Optional[bool] = None,
    executable: Optional[str] = None,
    project_root: Optional[Path] = None,
) -> str:
    """Build the headless Windows Run command launching DARKI silently into the tray."""
    is_frozen = getattr(sys, "frozen", False) if frozen is None else bool(frozen)
    exe_path = Path(executable or sys.executable)
    if is_frozen:
        return f'"{exe_path}" --background'

    root = Path(project_root or PROJECT_ROOT)
    pythonw = exe_path.parent / "pythonw.exe"
    runner = pythonw if pythonw.is_file() else exe_path
    run_script = root / "run_darki.py"
    return f'"{runner}" "{run_script}" --background'


def _get_startup_folder_script_path() -> Optional[Path]:
    """Return the path to DARKI's silent VBS launcher in the Windows user Startup folder."""
    if sys.platform != "win32":
        return None
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    startup_dir = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    if startup_dir.is_dir():
        return startup_dir / "DARKI_Silent_Startup.vbs"
    return None


def is_autostart_enabled(reg_module=None) -> bool:
    """Return True if DARKI silent startup is configured in HKCU Windows Run or Startup folder."""
    vbs_path = _get_startup_folder_script_path()
    if vbs_path and vbs_path.is_file():
        return True

    if sys.platform != "win32" and reg_module is None:
        return False
    try:
        if reg_module is None:
            import winreg as reg_module  # type: ignore[no-redef]
        with reg_module.OpenKey(reg_module.HKEY_CURRENT_USER, RUN_REG_SUBKEY, 0, reg_module.KEY_READ) as key:
            val, _ = reg_module.QueryValueEx(key, RUN_VALUE_NAME)
            return bool(val and str(val).strip())
    except FileNotFoundError:
        return False
    except Exception:
        return False


def set_autostart_enabled(enabled: bool, reg_module=None, command: Optional[str] = None) -> bool:
    """Enable or disable DARKI's silent Windows login auto-start entry (HKCU Run & Startup folder)."""
    if sys.platform != "win32" and reg_module is None:
        return False

    success = False
    vbs_path = _get_startup_folder_script_path()

    # 1. Try Windows Registry (HKCU Run)
    try:
        if reg_module is None:
            import winreg as reg_module  # type: ignore[no-redef]
        if enabled:
            cmd = command or build_autostart_command()
            with reg_module.CreateKey(reg_module.HKEY_CURRENT_USER, RUN_REG_SUBKEY) as key:
                reg_module.SetValueEx(key, RUN_VALUE_NAME, 0, reg_module.REG_SZ, cmd)
            logger.info("Windows silent startup enabled (HKCU Run).")
            success = True
        else:
            try:
                with reg_module.OpenKey(reg_module.HKEY_CURRENT_USER, RUN_REG_SUBKEY, 0, reg_module.KEY_SET_VALUE) as key:
                    reg_module.DeleteValue(key, RUN_VALUE_NAME)
                logger.info("Windows silent startup disabled (HKCU Run removed).")
            except FileNotFoundError:
                pass
            success = True
    except Exception as e:
        logger.debug(f"Registry HKCU Run update note: {e}")

    # 2. Windows Startup Folder (VBScript headless launcher fallback)
    if vbs_path:
        try:
            if enabled:
                cmd = (command or build_autostart_command()).replace('"', '""')
                vbs_content = f'CreateObject("Wscript.Shell").Run "{cmd}", 0, False\n'
                vbs_path.write_text(vbs_content, encoding="utf-8")
                logger.info(f"Windows silent startup configured in Startup folder: {vbs_path}")
                success = True
            else:
                if vbs_path.is_file():
                    vbs_path.unlink(missing_ok=True)
                logger.info("Windows silent startup script removed from Startup folder.")
                success = True
        except Exception as e:
            logger.debug(f"Startup folder update note: {e}")

    return success


def _play_ptt_start_chime() -> None:
    """Play a subtle non-blocking Cyber-HUD cue when Alt+S Hold Push-to-Talk engages."""
    try:
        from orchestra.voice.sound_cues import play_ui_cue
        play_ui_cue("listen_start")
    except Exception:
        pass


def run_server():
    """Start the FastAPI/uvicorn server in a background thread and log crashes."""
    try:
        import uvicorn
        from orchestra.server import app
        logger.info("Uvicorn starting on 127.0.0.1:8000 ...")
        uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning", log_config=None)
    except Exception:
        _append_crash_log("server_crash.log", "SERVER CRASH")
        raise


def _install_excepthooks() -> None:
    def _log_exc(exc_type, exc_value, exc_tb, src: str):
        logger.critical(f"UNHANDLED EXCEPTION ({src}):")
        logger.critical("".join(traceback.format_exception(exc_type, exc_value, exc_tb)))

    sys.excepthook = lambda t, v, tb: _log_exc(t, v, tb, "main thread")
    threading.excepthook = lambda args: _log_exc(
        args.exc_type, args.exc_value, args.exc_traceback,
        f"thread '{args.thread.name if args.thread else '?'}'",
    )


def _focus_window_by_pid(pid: int, title_substring: str = "DARKI", user32_dll=None) -> bool:
    """Bring an open --chat-window HWND for `pid` to the foreground (restoring if minimized)."""
    if not pid or (sys.platform != "win32" and user32_dll is None):
        return False
    try:
        u32 = user32_dll or ctypes.WinDLL("user32", use_last_error=True)
        matched_hwnds: List[tuple[int, str]] = []
        enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd, _lparam):
            proc_id = wintypes.DWORD(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(proc_id))
            if int(proc_id.value) == int(pid) and u32.IsWindowVisible(hwnd):
                length = int(u32.GetWindowTextLengthW(hwnd) or 0)
                buf = ctypes.create_unicode_buffer(length + 1)
                if length > 0:
                    u32.GetWindowTextW(hwnd, buf, length + 1)
                matched_hwnds.append((hwnd, buf.value))
            return True

        u32.EnumWindows(enum_proc_type(_enum_cb), 0)
        if not matched_hwnds:
            return False

        needle = title_substring.lower()
        target_hwnd = next(
            (h for h, title in matched_hwnds if needle in title.lower()),
            matched_hwnds[0][0],
        )
        try:
            u32.AllowSetForegroundWindow(int(pid))
        except Exception:
            pass
        if u32.IsIconic(target_hwnd):
            u32.ShowWindow(target_hwnd, 9)  # SW_RESTORE
        try:
            u32.BringWindowToTop(target_hwnd)
        except Exception:
            pass
        u32.SetForegroundWindow(target_hwnd)
        return True
    except Exception as e:
        logger.debug(f"Could not focus existing Full Chat window (pid={pid}): {e}")
        return False


def _open_full_chat() -> None:
    """Open the full DARKI desktop webview window, or focus the existing one if already open."""
    global _full_chat_proc
    with _full_chat_lock:
        if _full_chat_proc is not None and _full_chat_proc.poll() is None:
            if _focus_window_by_pid(_full_chat_proc.pid):
                logger.info("Brought existing Full Chat window to foreground.")
                return
            logger.info("Existing Full Chat process still running; awaiting focus.")
            return

        try:
            cmd = (
                [sys.executable, "--chat-window"]
                if getattr(sys, "frozen", False)
                else [sys.executable, str(Path(__file__).resolve()), "--chat-window"]
            )
            _full_chat_proc = subprocess.Popen(cmd)
            logger.info(f"Full chat window launched as native desktop window (pid={_full_chat_proc.pid}).")
        except Exception as e:
            logger.error(f"Failed to open native chat window: {e}")
            try:
                import webbrowser
                webbrowser.open("http://127.0.0.1:8000")
            except Exception:
                pass


def _create_ui_dispatcher(widget):
    from PyQt6.QtCore import QObject, pyqtSignal

    class _UiThreadDispatcher(QObject):
        invoked = pyqtSignal(object)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.invoked.connect(self._run)

        @staticmethod
        def _run(fn):
            fn()

    parent = widget if isinstance(widget, QObject) else None
    dispatcher = _UiThreadDispatcher(parent=parent)

    def _dispatch(fn):
        try:
            dispatcher.invoked.emit(fn)
        except RuntimeError:
            pass

    _dispatch._dispatcher = dispatcher
    return _dispatch


def _setup_voice_session(widget):
    try:
        from orchestra.voice.live_session import LiveVoiceSession, VoiceState
        from orchestra.characters import character_registry

        dispatch_ui = _create_ui_dispatcher(widget)

        def on_state_change(state):
            state_map = {
                VoiceState.LISTENING: "listening",
                VoiceState.THINKING: "thinking",
                VoiceState.SPEAKING: "speaking",
                VoiceState.IDLE: "idle",
            }
            anim = state_map.get(state, "idle")
            is_ptt = bool(getattr(voice_session, "_ptt_active", False))

            def _apply():
                worker = getattr(widget, "_worker", None)
                if anim != "idle" or not (worker and worker.isRunning()):
                    widget.robot.set_state(anim)
                widget.set_voice_listening_ui(state == VoiceState.LISTENING, is_ptt=is_ptt)

            dispatch_ui(_apply)

        active_char = character_registry.get_active()
        voice_session = LiveVoiceSession(
            on_command=lambda text: dispatch_ui(lambda t=text: widget.submit_voice_command(t)) or "",
            on_state_change=on_state_change,
            tts_voice=active_char.kokoro_voice,
            edge_voice=active_char.edge_voice,
            on_error=lambda err: dispatch_ui(lambda m=err: widget._on_chat_error(m)),
            on_ptt_empty=lambda: dispatch_ui(widget.handle_ptt_empty),
            on_transcribing=lambda: dispatch_ui(widget.show_transcribing_state),
        )
        widget.set_voice_session(voice_session)
        voice_session.update_character(
            name=active_char.name,
            wake_phrases=active_char.wake_phrases,
            kokoro_voice=active_char.kokoro_voice,
            edge_voice=active_char.edge_voice,
        )

        def _sync_char(profile: dict):
            try:
                voice_session.update_character(
                    name=profile.get("name"),
                    wake_phrases=profile.get("wake_phrases"),
                    kokoro_voice=profile.get("kokoro_voice"),
                    edge_voice=profile.get("edge_voice"),
                )
            except Exception as exc:
                logger.debug(f"Voice character sync skipped: {exc}")

        widget.character_changed.connect(_sync_char)
        widget.request_voice_listen.connect(lambda: voice_session.trigger_hotkey_listen(timeout=8.0))
        widget.ptt_started.connect(voice_session.start_push_to_talk)
        widget.ptt_stopped.connect(voice_session.stop_push_to_talk)
        widget.speak_requested.connect(voice_session.tts.speak_text_async)
        logger.info(f"Live voice session ready in standby ({active_char.name} voice & wake phrases active).")
        return voice_session
    except Exception as e:
        logger.warning(f"Live voice session failed to initialize: {e}")
        return None


def _notify_hotkey_conflicts(tray_icon, failed_hotkeys: List[dict]) -> None:
    if not tray_icon or not failed_hotkeys:
        return
    try:
        from PyQt6.QtCore import QTimer
        from PyQt6.QtWidgets import QSystemTrayIcon

        hints = "\n".join(f"• {item.get('hint') or item.get('label')}" for item in failed_hotkeys)
        QTimer.singleShot(
            900,
            lambda: tray_icon.showMessage(
                "DARKI Hotkey Notice",
                hints,
                QSystemTrayIcon.MessageIcon.Warning,
                9000,
            ),
        )
    except Exception as e:
        logger.debug(f"Tray conflict notification skipped: {e}")


def _setup_hotkeys(widget, voice_session, settings, tray_icon=None):
    try:
        from orchestra.hotkey_listener import HotkeyListener

        dispatch_ui = _create_ui_dispatcher(widget)

        def _on_ptt_press():
            _play_ptt_start_chime()
            widget.begin_external_ptt()
            if voice_session:
                voice_session.start_push_to_talk()

        def _on_ptt_release():
            widget.end_external_ptt()
            if voice_session:
                voice_session.stop_push_to_talk()

        listener = HotkeyListener(
            on_ptt_press=lambda: dispatch_ui(_on_ptt_press),
            on_ptt_release=lambda: dispatch_ui(_on_ptt_release),
            on_toggle_robot=lambda: dispatch_ui(widget.toggle_visibility_on_cursor_monitor),
            on_full_chat=lambda: dispatch_ui(_open_full_chat),
        )
        failed = listener.start()
        if failed:
            _notify_hotkey_conflicts(tray_icon, failed)
        logger.info("Global hotkeys initialized: Alt+S (Hold-to-Talk), Alt+R (Toggle Robot), Alt+C (Full Chat)")
        return listener
    except Exception as e:
        logger.warning(f"Hotkey listener failed: {e}")
        return None


def _resolve_static_asset(filename: str) -> Optional[Path]:
    """Locate an icon/logo asset under frozen _MEIPASS or workspace static dir."""
    candidates = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "orchestra" / "static" / filename)
    candidates.append(PROJECT_ROOT / "orchestra" / "static" / filename)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def terminate_running_instance(api_base: str = "http://127.0.0.1:8000") -> bool:
    """Politely terminate existing running DARKI process so a fresh instance can start."""
    try:
        import requests
        requests.post(f"{api_base.rstrip('/')}/api/desktop/quit", timeout=1.0)
        time.sleep(0.4)
        return True
    except Exception:
        pass
    return False


def main(argv: Optional[List[str]] = None):
    """Main entry point for DARKI desktop application."""
    _install_excepthooks()
    args = list(sys.argv[1:] if argv is None else argv)
    background_mode = "--background" in args
    restart_mode = "--restart" in args or "--force" in args or "-r" in args

    if restart_mode:
        logger.info("Restart requested: terminating existing background instance...")
        terminate_running_instance()
        time.sleep(0.4)

    acquired, mutex_handle = acquire_single_instance_mutex()
    if not acquired and restart_mode:
        time.sleep(0.4)
        acquired, mutex_handle = acquire_single_instance_mutex()

    if not acquired:
        logger.info("DARKI is already running — summoning active instance instead of starting a duplicate.")
        if not background_mode:
            summon_running_instance("summon_robot")
        return

    try:
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import Qt, QTimer
        from PyQt6.QtGui import QIcon
        from orchestra.ui import DarkiFloatingWidget
        from orchestra.config import settings

        if sys.platform == "win32" and not os.environ.get("PYTEST_CURRENT_TEST"):
            if getattr(settings, "autostart_enabled", True) and not is_autostart_enabled():
                set_autostart_enabled(True)

        threading.Thread(target=lambda: __import__("orchestra.tools.system_control", fromlist=["set_power_mode"]).set_power_mode("balanced"), daemon=True).start()
        threading.Thread(target=run_server, daemon=True, name="FastAPIServer").start()

        try:
            QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        except Exception:
            pass

        app = QApplication(sys.argv)
        app.setQuitOnLastWindowClosed(False)
        app.setApplicationName("DARKI")
        if icon_path := (_resolve_static_asset("favicon.ico") or _resolve_static_asset("logo.png")):
            app.setWindowIcon(QIcon(str(icon_path)))

        try:
            from orchestra.ui.pixel_theme import ensure_cyber_fonts_loaded
            from orchestra.voice.sound_cues import get_sound_player
            ensure_cyber_fonts_loaded()
            get_sound_player(app)
        except Exception as exc:
            logger.debug(f"Cyber-HUD font/audio warm-up skipped: {exc}")

        widget = DarkiFloatingWidget(silent_start=background_mode)
        if background_mode:
            widget.hide()
            logger.info("Started silently in System Tray (--background). Hotkeys Alt+S / Alt+R / Alt+C active.")
        else:
            widget.show()

        if (
            not background_mode
            and not os.environ.get("PYTEST_CURRENT_TEST")
            and not getattr(settings, "wizard_completed", False)
        ):
            try:
                from orchestra.config import api_keys
                has_cloud_key = any(v for k, v in api_keys.validate().items() if k.name != "OLLAMA")
                if not has_cloud_key:
                    from orchestra.ui.setup_wizard import SetupWizardDialog
                    wiz = SetupWizardDialog(
                        characters=widget._characters_cache or None,
                        active_character_id=widget._active_character.get("id", "darki"),
                        parent=widget,
                    )
                    wiz.setup_completed.connect(lambda p: widget.switch_character_by_id(p["character_id"]) if p.get("character_id") else None)
                    wiz.exec()
            except Exception as wiz_err:
                logger.debug(f"First-run setup wizard skipped: {wiz_err}")

        tray_icon = _create_tray_icon(app, widget)
        if tray_icon:
            tray_icon.show()
            widget.set_tray_icon(tray_icon)

        widget.request_full_chat.connect(_open_full_chat)
        voice_session = _setup_voice_session(widget)
        hotkey_listener = _setup_hotkeys(widget, voice_session, settings, tray_icon=tray_icon)

        keepalive = QTimer()
        keepalive.timeout.connect(lambda: None)
        keepalive.start(5000)

        logger.info("OrchestraAI DARKI is running! Entering Qt event loop...")
        exit_code = app.exec()

        if voice_session:
            voice_session.stop()
        if hotkey_listener:
            hotkey_listener.stop()
        widget.cleanup()
        sys.exit(exit_code)
    except Exception as e:
        logger.critical(f"FATAL ERROR in main(): {e}")
        logger.critical(traceback.format_exc())
        _append_crash_log("darki_crash.log", "FATAL CRASH")
        sys.exit(1)
    finally:
        release_single_instance_mutex(mutex_handle)


def _create_tray_icon(app, widget):
    """Create a system tray icon with context menu."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QSystemTrayIcon, QMenu
    from PyQt6.QtGui import QIcon, QAction, QPixmap, QPainter, QColor

    if not QSystemTrayIcon.isSystemTrayAvailable():
        logger.warning("System tray not available.")
        return None

    if icon_path := (_resolve_static_asset("favicon.ico") or _resolve_static_asset("logo.png")):
        tray_qicon = QIcon(str(icon_path))
    else:
        pixmap = QPixmap(32, 32)
        pixmap.fill(QColor(0, 0, 0, 0))
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(59, 130, 246))
        painter.drawEllipse(2, 2, 28, 28)
        painter.setBrush(QColor(0, 220, 220))
        painter.drawEllipse(10, 10, 12, 12)
        painter.end()
        tray_qicon = QIcon(pixmap)

    tray = QSystemTrayIcon(tray_qicon, app)
    tray.setToolTip("DARKI — ALT+S (Talk/Circle) • ALT+R (Companion) • ALT+C (Full Chat)")
    menu = QMenu()
    menu.setStyleSheet(
        "QMenu { background: #051214; color: #e8fffa; border: 2px solid #2f7c74; border-radius: 0px; padding: 4px; }"
        "QMenu::item { padding: 6px 14px; background: transparent; }"
        "QMenu::item:selected { background: #0e5c60; color: #78ffe2; }"
        "QMenu::separator { height: 1px; background: #1d4a48; margin: 4px 6px; }"
    )

    for label, slot in (
        ("👁 Show/Hide Companion (ALT+R)", widget.toggle_visibility_on_cursor_monitor),
        ("💬 Open Full Chat (ALT+C)", widget.request_full_chat.emit),
        ("⚙ Settings...", widget._open_settings_dialog),
    ):
        act = QAction(label, menu)
        act.triggered.connect(slot)
        menu.addAction(act)

    def _run_setup_wizard():
        try:
            from orchestra.ui.setup_wizard import SetupWizardDialog
            wiz = SetupWizardDialog(
                characters=widget._characters_cache or None,
                active_character_id=widget._active_character.get("id", "darki"),
                parent=widget,
            )
            wiz.exec()
        except Exception as exc:
            logger.debug(f"Setup wizard open failed: {exc}")

    wiz_act = QAction("🎛 Run Setup Wizard...", menu)
    wiz_act.triggered.connect(_run_setup_wizard)
    menu.addAction(wiz_act)

    def _toggle_hud_sfx(checked: bool):
        try:
            from orchestra.config import PROJECT_ROOT, settings, write_env_updates
            settings.ui_sound_effects_enabled = bool(checked)
            write_env_updates(PROJECT_ROOT / ".env", {"UI_SOUND_EFFECTS_ENABLED": "true" if checked else "false"}, sync_os_env=True)
        except Exception:
            pass

    sfx_act = QAction("🔊 Cyber-HUD Sound Cues", menu)
    sfx_act.setCheckable(True)
    try:
        from orchestra.config import settings as _cfg
        sfx_act.setChecked(bool(getattr(_cfg, "ui_sound_effects_enabled", True)))
    except Exception:
        sfx_act.setChecked(True)
    sfx_act.toggled.connect(_toggle_hud_sfx)
    menu.addAction(sfx_act)

    switch_menu = menu.addMenu("🎭 Switch Companion")
    try:
        from orchestra.characters import character_registry
        char_entries = [(c.id, f"{c.avatar_emoji} {c.name} ({c.role_badge})") for c in character_registry.list_characters()]
    except Exception:
        char_entries = []
    if not char_entries:
        char_entries = [
            ("jarvis", "🔷 J.A.R.V.I.S. (Work & Research)"),
            ("darki", "🤖 DARKI (Fun & Creative)"),
            ("anime", "🌸 Aiko (Anime Companion)"),
        ]
    for cid, label in char_entries:
        act = QAction(label, switch_menu)
        act.triggered.connect(lambda _=False, target=cid: widget.switch_character_by_id(target))
        switch_menu.addAction(act)

    menu.addSeparator()
    quit_action = QAction("❌ Quit", menu)
    quit_action.triggered.connect(app.quit)
    menu.addAction(quit_action)

    tray.setContextMenu(menu)
    tray._context_menu = menu

    def _on_tray_activated(reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            widget.show_robot_on_cursor_monitor()
            widget.activate_popup()

    tray.activated.connect(_on_tray_activated)
    return tray


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--chat-window":
        try:
            import webview

            class _DesktopWindowApi:
                def __init__(self):
                    self._win = None

                def bind_window(self, win):
                    self._win = win

                def close(self):
                    if self._win:
                        self._win.destroy()

                def minimize(self):
                    if self._win:
                        self._win.minimize()

                def maximize(self):
                    if self._win:
                        try:
                            if getattr(self._win, "maximized", False):
                                self._win.restore()
                            else:
                                self._win.maximize()
                        except Exception:
                            pass

            api = _DesktopWindowApi()
            win = webview.create_window(
                title="DARKI",
                url="http://127.0.0.1:8000?desktop=true",
                width=1160,
                height=860,
                min_size=(800, 600),
                resizable=True,
                easy_drag=True,
                frameless=True,
                transparent=True,
                background_color="#05070B",
                js_api=api,
            )
            api.bind_window(win)
            ico_asset = _resolve_static_asset("favicon.ico")
            if ico_asset:
                webview.start(icon=str(ico_asset))
            else:
                webview.start()
        except Exception as e:
            print(f"Failed to launch native webview window: {e}")
        sys.exit(0)
    main()
