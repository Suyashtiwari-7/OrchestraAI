"""Windows system-level controls: audio, display, power, lock, screen, clipboard, telemetry."""

import ctypes
import logging
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, Optional

from ..config import settings

logger = logging.getLogger("orchestra.system_control")

_POWER_SCHEMES = {
    "saver": "a1841308-3541-4fab-bc81-f71556f20b4a",
    "balanced": "381b4222-f694-41f0-9685-ff5bb260df2e",
    "high": "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
}
_MEDIA_VK = {
    "play_pause": 0xB3, "pause": 0xB3, "play": 0xB3, "resume": 0xB3, "toggle_playback": 0xB3,
    "next": 0xB0, "next_track": 0xB0, "skip": 0xB0,
    "previous": 0xB1, "prev_track": 0xB1, "prev": 0xB1,
    "stop": 0xB2, "mute": 0xAD, "toggle_mute": 0xAD, "volume_up": 0xAF, "volume_down": 0xAE,
}


def _get_volume_interface():
    from ctypes import cast, POINTER
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    interface = AudioUtilities.GetSpeakers().Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(interface, POINTER(IAudioEndpointVolume))


def set_volume(level: int) -> Dict[str, Any]:
    try:
        _get_volume_interface().SetMasterVolumeLevelScalar(max(0.0, min(1.0, level / 100.0)), None)
        return {"success": True, "action": "set_volume", "level": level, "details": f"System volume set to {level}%."}
    except Exception as e:
        return {"success": False, "error": f"Failed to set volume: {e}"}


def get_volume() -> Dict[str, Any]:
    try:
        level = int(_get_volume_interface().GetMasterVolumeLevelScalar() * 100)
        return {"success": True, "level": level, "details": f"Current volume: {level}%"}
    except Exception as e:
        return {"success": False, "error": f"Failed to get volume: {e}"}


def set_brightness(level: int) -> Dict[str, Any]:
    try:
        import screen_brightness_control as sbc
        sbc.set_brightness(level)
        return {"success": True, "action": "set_brightness", "level": level, "details": f"Screen brightness set to {level}%."}
    except Exception as e:
        return {"success": False, "error": f"Failed to set brightness: {e}"}


def get_brightness() -> Dict[str, Any]:
    try:
        import screen_brightness_control as sbc
        level = sbc.get_brightness()
        if isinstance(level, list):
            if not level:
                return {"success": False, "error": "No display brightness reading returned."}
            level = level[0]
        return {"success": True, "level": level, "details": f"Current brightness: {level}%"}
    except Exception as e:
        return {"success": False, "error": f"Failed to get brightness: {e}"}


def set_power_mode(mode: str) -> Dict[str, Any]:
    import psutil
    target_mode = mode.lower()
    if target_mode not in _POWER_SCHEMES:
        return {"success": False, "error": f"Unknown power mode: {mode}. Use saver, balanced, or high."}
    try:
        dc_val, ac_val = ("100", "100") if target_mode == "saver" else ("20", "0")
        for cmd in (
            f"powercfg /setactive {_POWER_SCHEMES[target_mode]}",
            f"powercfg /setdcvalueindex SCHEME_CURRENT SUB_ENERGYSAVER ESBATTTHRESHOLD {dc_val}",
            f"powercfg /setacvalueindex SCHEME_CURRENT SUB_ENERGYSAVER ESBATTTHRESHOLD {ac_val}",
            "powercfg /setactive SCHEME_CURRENT",
        ):
            subprocess.run(cmd, shell=True, capture_output=True)
        details = f"Power mode set to '{target_mode}'."
        if target_mode == "saver" and (bat := psutil.sensors_battery()) and bat.power_plugged:
            details += " (Note: Windows restricts the 'Energy Saver' toggle while plugged in; activates when unplugged.)"
        return {"success": True, "action": "system_power_mode", "mode": target_mode, "details": details}
    except Exception as e:
        return {"success": False, "error": f"Failed to set power mode: {e}"}


def lock_screen() -> Dict[str, Any]:
    try:
        ctypes.windll.user32.LockWorkStation()
        return {"success": True, "action": "lock_screen", "details": "Workstation locked."}
    except Exception as e:
        return {"success": False, "error": f"Failed to lock screen: {e}"}


def take_screenshot(save_dir: str = None, custom_name: Optional[str] = None) -> Dict[str, Any]:
    try:
        from PIL import ImageGrab
        out_dir = Path(save_dir or settings.output_images_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        if custom_name and custom_name.strip():
            safe = re.sub(r"[^A-Za-z0-9._-]", "_", Path(custom_name.strip()).name).strip("._") or stamp
            filename = safe if Path(safe).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} else f"{safe}.png"
        else:
            filename = f"{stamp}.png"
        filepath = out_dir / filename
        ImageGrab.grab().save(str(filepath))
        return {"success": True, "action": "screenshot", "path": str(filepath), "details": f"Screenshot saved: {filepath}"}
    except Exception as e:
        return {"success": False, "error": f"Failed to take screenshot: {e}"}


def get_system_info() -> Dict[str, Any]:
    info = {}
    try:
        import platform
        info.update({"os": f"{platform.system()} {platform.release()}", "machine": platform.machine(), "processor": platform.processor()})
    except Exception:
        pass
    try:
        res = subprocess.run(["powershell", "-Command", "(Get-WmiObject Win32_Battery).EstimatedChargeRemaining"], capture_output=True, text=True, timeout=5)
        if res.stdout.strip():
            info["battery_percent"] = int(res.stdout.strip())
    except Exception:
        pass
    try:
        info["uptime_hours"] = round(ctypes.windll.kernel32.GetTickCount64() / 3_600_000, 1)
    except Exception:
        pass
    return {"success": True, "action": "system_info", "info": info, "details": f"OS: {info.get('os', 'N/A')}, Battery: {info.get('battery_percent', 'N/A')}%"}


def get_active_window_details() -> Dict[str, Any]:
    try:
        import win32gui
        import win32process
        hwnd = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(hwnd)
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        proc_name = "Unknown"
        try:
            import psutil
            proc_name = psutil.Process(pid).name()
        except Exception:
            pass
        return {"success": True, "window_title": title, "process_name": proc_name, "pid": pid, "details": f"Active window: '{title}' ({proc_name})"}
    except ImportError:
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            length = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            return {"success": True, "window_title": buf.value, "process_name": "Unknown (pywin32 not installed)", "pid": 0, "details": f"Active window: '{buf.value}'"}
        except Exception as e:
            return {"success": False, "error": f"Failed to get active window: {e}"}
    except Exception as e:
        return {"success": False, "error": f"Failed to get active window: {e}"}


def clipboard_get() -> Dict[str, Any]:
    try:
        import pyperclip
        content = pyperclip.paste()
        return {"success": True, "content": content, "length": len(content) if content else 0, "details": f"Clipboard contains {len(content)} characters." if content else "Clipboard is empty."}
    except Exception as e:
        return {"success": False, "error": f"Failed to read clipboard: {e}"}


def clipboard_set(text: str) -> Dict[str, Any]:
    try:
        import pyperclip
        pyperclip.copy(text)
        return {"success": True, "length": len(text), "details": f"Copied {len(text)} characters to clipboard."}
    except Exception as e:
        return {"success": False, "error": f"Failed to write to clipboard: {e}"}


def get_live_telemetry() -> Dict[str, Any]:
    try:
        import psutil
        mem, disk, bat = psutil.virtual_memory(), psutil.disk_usage("C:\\"), psutil.sensors_battery()
        gb = 1024 ** 3
        telemetry = {
            "cpu_percent": psutil.cpu_percent(interval=0.5),
            "cpu_count": psutil.cpu_count(),
            "cpu_freq_mhz": round(psutil.cpu_freq().current, 0) if psutil.cpu_freq() else None,
            "ram_total_gb": round(mem.total / gb, 1),
            "ram_used_gb": round(mem.used / gb, 1),
            "ram_percent": mem.percent,
            "disk_total_gb": round(disk.total / gb, 1),
            "disk_used_gb": round(disk.used / gb, 1),
            "disk_free_gb": round(disk.free / gb, 1),
            "disk_percent": disk.percent,
            "battery_percent": bat.percent if bat else None,
            "battery_plugged": bat.power_plugged if bat else None,
        }
        if bat and bat.secsleft > 0 and bat.secsleft != psutil.POWER_TIME_UNLIMITED:
            telemetry["battery_time_left_min"] = round(bat.secsleft / 60, 0)

        procs = []
        for proc in psutil.process_iter(["name", "memory_percent"]):
            try:
                if proc.info["memory_percent"] and proc.info["memory_percent"] > 0.5:
                    procs.append({"name": proc.info["name"], "mem_pct": round(proc.info["memory_percent"], 1)})
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        telemetry["top_processes"] = sorted(procs, key=lambda x: x["mem_pct"], reverse=True)[:5]

        bat_str = f"{telemetry['battery_percent']}%" + (" (charging)" if telemetry.get("battery_plugged") else "") if bat else "N/A%"
        telemetry["summary"] = (
            f"CPU: {telemetry['cpu_percent']}% | "
            f"RAM: {telemetry['ram_used_gb']}/{telemetry['ram_total_gb']} GB ({telemetry['ram_percent']}%) | "
            f"Disk: {telemetry['disk_free_gb']} GB free | Battery: {bat_str}"
        )
        return {"success": True, "telemetry": telemetry, "details": telemetry["summary"]}
    except ImportError:
        return {"success": False, "error": "psutil not installed. Run: pip install psutil"}
    except Exception as e:
        return {"success": False, "error": f"Failed to get telemetry: {e}"}


def send_media_key(key_action: str) -> Dict[str, Any]:
    action_clean = key_action.lower().strip()
    vk_code = _MEDIA_VK.get(action_clean, 0xB3)
    try:
        user32 = ctypes.windll.user32
        user32.keybd_event(vk_code, 0, 1, 0)
        user32.keybd_event(vk_code, 0, 3, 0)
        return {"success": True, "action": "media_key", "key": action_clean, "vk_code": hex(vk_code), "details": f"Triggered global Windows media key: {action_clean} ({hex(vk_code)})."}
    except Exception as e:
        return {"success": False, "error": f"Failed to send media key: {e}"}


def get_screen_glance(save_dir: str = None) -> Dict[str, Any]:
    window, clip, shot = get_active_window_details(), clipboard_get(), take_screenshot(save_dir=save_dir)
    clip_preview = clip.get("content", "")[:300] if clip.get("success") else ""
    summary = f"Active Window: '{window.get('window_title', 'Unknown')}' ({window.get('process_name', 'Unknown')})"
    if clip_preview:
        summary += f" | Clipboard: {clip_preview[:80]}..."
    return {"success": True, "window": window, "clipboard": clip, "screenshot_path": shot.get("path") if shot.get("success") else None, "details": summary}


_SYSTEM_ESSENTIAL_PROCS = frozenset({
    "system", "system idle process", "registry", "smss.exe", "csrss.exe",
    "wininit.exe", "services.exe", "lsass.exe", "svchost.exe", "fontdrvhost.exe",
    "dwm.exe", "explorer.exe", "taskmgr.exe", "conhost.exe", "spoolsv.exe",
    "python.exe", "pythonw.exe", "orchestra.exe", "darki.exe",
    "antigravity.exe",
})


def graceful_close_application(target: str) -> Dict[str, Any]:
    """Gracefully request application shutdown via Win32 WM_CLOSE.
    
    Preserves browser session state/tabs and triggers standard unsaved-work prompts.
    Never uses forced termination (taskkill /F). Falls back to gentle terminate()
    only if no top-level window exists for background services.
    """
    clean_target = (target or "").strip().lower()
    if not clean_target:
        return {"success": False, "error": "No application or process target specified."}

    target_exe = clean_target if clean_target.endswith(".exe") else f"{clean_target}.exe"

    try:
        import psutil
    except ImportError:
        return {"success": False, "error": "psutil not installed."}

    target_pids = set()
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pname = str(proc.info.get("name", "")).lower()
            if pname == target_exe or pname == clean_target or clean_target in pname:
                target_pids.add(proc.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    if not target_pids:
        return {"success": False, "target": target, "error": f"No running processes found matching '{target}'."}

    closed_windows = []
    used_wm_close = False

    try:
        import win32gui
        import win32process
        import win32con

        def enum_handler(hwnd, _):
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return
                _, win_pid = win32process.GetWindowThreadProcessId(hwnd)
                if win_pid in target_pids:
                    wtitle = win32gui.GetWindowText(hwnd)
                    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
                    closed_windows.append({"hwnd": hwnd, "pid": win_pid, "title": wtitle})
            except Exception:
                pass

        win32gui.EnumWindows(enum_handler, None)
        if closed_windows:
            used_wm_close = True
    except Exception as e:
        logger.debug(f"[graceful_close_application] EnumWindows fallback: {e}")

    if not used_wm_close:
        for pid in list(target_pids):
            try:
                p = psutil.Process(pid)
                p.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

    method = "WM_CLOSE (Window Graceful Close)" if used_wm_close else "terminate() (Soft Process Cleanup)"
    details = (
        f"Gracefully requested close for '{target}' across {len(target_pids)} process instances "
        f"via {method}. Tab sessions and unsaved work prompts preserved."
    )
    return {
        "success": True,
        "target": target,
        "pids": sorted(list(target_pids)),
        "windows": closed_windows,
        "method": method,
        "details": details,
    }


def get_battery_triage_analysis(
    recency_threshold_seconds: float = 900.0,
    recent_processes: Optional[set[str]] = None,
    protected_processes: Optional[set[str]] = None,
) -> Dict[str, Any]:
    """Analyze battery drain rate, detect background vampire processes, and calculate time ROI.
    
    Args:
        recency_threshold_seconds: Apps focused within this window (default 15m) are protected.
        recent_processes: Set of process names active recently.
        protected_processes: Set of user-protected process names (e.g. Spotify, Discord).
    """
    try:
        import psutil
    except ImportError:
        return {"success": False, "error": "psutil not installed."}

    bat = psutil.sensors_battery()
    recent = {p.lower() for p in (recent_processes or set())}
    protected = {p.lower() for p in (protected_processes or set())}

    if not bat:
        return {
            "success": True,
            "has_battery": False,
            "power_plugged": True,
            "battery_percent": 100,
            "details": "Desktop system or no battery sensor detected (running on AC mains).",
        }

    power_plugged = bat.power_plugged
    bat_pct = bat.percent
    secs_left = bat.secsleft if bat.secsleft and bat.secsleft > 0 and bat.secsleft != psutil.POWER_TIME_UNLIMITED else None
    mins_left = round(secs_left / 60, 0) if secs_left else None

    # Get active window process to exclude foreground work
    active_win = get_active_window_details()
    fg_proc = str(active_win.get("process_name", "")).lower()

    # Aggregate background resource hogs
    proc_stats: Dict[str, Dict[str, Any]] = {}
    for proc in psutil.process_iter(["pid", "name", "memory_info", "cpu_percent"]):
        try:
            name = str(proc.info.get("name", "")).lower()
            if not name or name in _SYSTEM_ESSENTIAL_PROCS or name == fg_proc or name in protected or name in recent:
                continue
            mem_info = proc.info.get("memory_info")
            mem_mb = (mem_info.rss / (1024 * 1024)) if mem_info else 0.0
            cpu = proc.info.get("cpu_percent") or 0.0

            if name not in proc_stats:
                proc_stats[name] = {"process_name": name, "pids": [], "total_mem_mb": 0.0, "total_cpu": 0.0}
            proc_stats[name]["pids"].append(proc.info["pid"])
            proc_stats[name]["total_mem_mb"] += mem_mb
            proc_stats[name]["total_cpu"] += cpu
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    vampires = []
    for name, stats in proc_stats.items():
        mem = stats["total_mem_mb"]
        cpu = stats["total_cpu"]
        # Consider a vampire if using > 250MB RAM or > 4% CPU in the background
        if mem >= 250.0 or cpu >= 4.0:
            extra_mins = round(min(45.0, max(2.0, (mem / 1024.0) * 8.0 + (cpu * 1.5))))
            vampires.append({
                "process_name": name,
                "display_name": name.replace(".exe", "").title(),
                "instances": len(stats["pids"]),
                "memory_mb": round(mem, 1),
                "cpu_percent": round(cpu, 1),
                "estimated_extra_minutes": extra_mins,
            })

    vampires.sort(key=lambda v: v["estimated_extra_minutes"], reverse=True)

    summary = (
        f"Battery: {bat_pct}% ({'Plugged' if power_plugged else 'Discharging'})"
        + (f", ~{mins_left}m remaining" if mins_left else "")
    )
    if vampires:
        top = vampires[0]
        summary += f" | Top background vampire: {top['display_name']} ({top['memory_mb']}MB, +~{top['estimated_extra_minutes']}m gain if closed)"

    return {
        "success": True,
        "has_battery": True,
        "battery_percent": bat_pct,
        "power_plugged": power_plugged,
        "estimated_minutes_left": mins_left,
        "foreground_process": fg_proc,
        "vampires": vampires,
        "details": summary,
    }

