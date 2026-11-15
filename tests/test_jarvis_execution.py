"""
OrchestraAI — End-to-End JARVIS Execution Regression Tests
===========================================================
Verifies reliable desktop execution for `/system`, `/agent`, and natural prompts:
1. Direct media playback (`play_media` + YouTube search-URL interception + offline honesty).
2. Browser privacy/Tor/Guest CLI flags (`--tor`, `--incognito`, `--inprivate`, default resolution).
3. Reliable Notepad / GUI automation (process-stem ranking, HWND polling, foreground gating, clipboard restore).
4. Hallucination & safety guards (`notepad.exe -m "..."` diversion, dangerous shell command blocks, exit code errors).
5. Resilient parameter normalization (strings, percentages, relative volume/brightness, power modes, `~/` paths) & multi-step `sequence`.
6. Multi-turn `/system` follow-up conversation memory & response formatters.
7. Classifier deterministic shortcuts for browser privacy/Tor windows, Notepad typing, and media playback.
8. AgenticExecutor explicit Notepad typing vs silent file fallback & browser/media delegation.
"""

import json
import subprocess
import sys
import types
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from orchestra.classifier import ClassificationResult, TaskClassifier
from orchestra.config import TaskType
from orchestra.memory.database import MemoryDatabase
from orchestra.memory.session_memory import SessionMemory
from orchestra.memory.user_profile import UserProfileMemory
from orchestra.providers.base import GenerationResult
from orchestra.router import RoutingDecision
from orchestra.tools import system_executor as _sys_exec_mod
from orchestra.tools.action_planner import AStarActionPlanner
from orchestra.tools.agentic_executor import AgenticExecutor
from orchestra.tools.system_executor import (
    _expand_user_path,
    check_app_installation_status,
    execute_system_command,
)


@contextmanager
def _patch_executor_popen():
    """Patch `system_executor.subprocess.Popen` without intercepting background threads."""
    mock_popen = MagicMock()
    orig_sub = _sys_exec_mod.subprocess

    class _Proxy:
        Popen = mock_popen

        def __getattr__(self, name):
            return getattr(orig_sub, name)

    with patch.object(_sys_exec_mod, "subprocess", _Proxy()):
        yield mock_popen


@contextmanager
def _patch_global_popen_filtered():
    """Patch `subprocess.Popen` while letting unrelated security poll threads pass through."""
    recorder = MagicMock()
    orig_popen = subprocess.Popen

    def _dispatch(*args, **kwargs):
        cmd = args[0] if args else kwargs.get("args")
        if isinstance(cmd, (list, tuple)) and cmd and cmd[0] in ("arp", "qwinsta"):
            return orig_popen(*args, **kwargs)
        return recorder(*args, **kwargs)

    with patch("subprocess.Popen", side_effect=_dispatch):
        yield recorder


BRAVE_EXE = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"
EDGE_EXE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


class TestMediaPlaybackExecution:
    """Direct playback resolution & honest offline search fallback."""

    def test_play_media_resolves_direct_watch_url_in_requested_browser(self, monkeypatch):
        monkeypatch.setattr(
            AStarActionPlanner,
            "resolve_youtube_playback_url",
            staticmethod(lambda q: "https://www.youtube.com/watch?v=JGwWNGJdvx8&autoplay=1"),
        )
        with patch("orchestra.tools.system_executor.get_browser_path", return_value=BRAVE_EXE), \
             _patch_executor_popen() as mock_popen:
            res = execute_system_command({
                "action": "play_media",
                "target": "shap of you",
                "browser": "brave",
                "reasoning": "Playing Shape of You in Brave",
            })

        assert res["success"] is True
        assert res["action"] == "play_media"
        assert res["resolved_direct"] is True
        assert res["target_url"] == "https://www.youtube.com/watch?v=JGwWNGJdvx8&autoplay=1"
        assert res["browser"] == "brave"
        mock_popen.assert_called_once_with([
            BRAVE_EXE,
            "https://www.youtube.com/watch?v=JGwWNGJdvx8&autoplay=1",
        ])

    def test_play_media_offline_reports_search_fallback_honestly(self, monkeypatch):
        import orchestra.server as srv

        monkeypatch.setattr(
            AStarActionPlanner,
            "resolve_youtube_playback_url",
            staticmethod(lambda q: "https://www.youtube.com/results?search_query=shape%20of%20you"),
        )
        with patch("orchestra.tools.system_executor.get_browser_path", return_value=BRAVE_EXE), \
             _patch_executor_popen():
            res = execute_system_command({
                "action": "play_media",
                "target": "shape of you",
                "browser": "brave",
                "reasoning": "Playing Shape of You",
            })

        assert res["success"] is True
        assert res["resolved_direct"] is False
        assert "could not auto-resolve direct video stream" in res["details"]

        rendered = srv.format_system_action_response(
            res, "play shape of you", ClassificationResult(TaskType.SYSTEM_COMMAND, 1.0, "play"), MagicMock(), MagicMock()
        )
        assert "Media Search Opened" in rendered

    def test_open_browser_youtube_search_url_auto_upgrades_to_direct_play(self, monkeypatch):
        monkeypatch.setattr(
            AStarActionPlanner,
            "resolve_youtube_playback_url",
            staticmethod(lambda q: "https://www.youtube.com/watch?v=JGwWNGJdvx8&autoplay=1"),
        )
        with patch("orchestra.tools.system_executor.get_browser_path", return_value=BRAVE_EXE), \
             _patch_executor_popen() as mock_popen:
            res = execute_system_command({
                "action": "open_browser",
                "target": "https://www.youtube.com/results?search_query=shape%20of%20you",
                "browser": "brave",
                "reasoning": "Playing Shape of You on YouTube via Brave browser",
            })

        assert res["success"] is True
        assert res["target_url"] == "https://www.youtube.com/watch?v=JGwWNGJdvx8&autoplay=1"
        mock_popen.assert_called_once_with([
            BRAVE_EXE,
            "https://www.youtube.com/watch?v=JGwWNGJdvx8&autoplay=1",
        ])


class TestBrowserPrivacyAndTorModes:
    """Browser flags (--tor, --incognito, --inprivate) & app detection."""

    def test_check_app_installation_status_detects_browsers_via_get_browser_path(self):
        with patch("orchestra.tools.system_executor.get_browser_path", return_value=BRAVE_EXE), \
             patch("orchestra.tools.system_executor.find_windows_executable", return_value=None):
            status = check_app_installation_status("brave")
        assert status["installed"] is True
        assert status["path"] == BRAVE_EXE

    def test_open_browser_brave_tor_and_private_windows_without_url(self):
        with patch("orchestra.tools.system_executor.get_browser_path", return_value=BRAVE_EXE), \
             _patch_executor_popen() as mock_popen:
            tor_res = execute_system_command({
                "action": "open_browser",
                "target": "",
                "browser": "brave",
                "mode": "tor",
                "reasoning": "Opening Brave Tor window",
            })
            priv_res = execute_system_command({
                "action": "open_browser",
                "target": "",
                "browser": "brave",
                "mode": "private",
                "reasoning": "Opening Brave private window",
            })

        assert tor_res["success"] is True
        assert tor_res["flags"] == ["--tor"]
        assert priv_res["success"] is True
        assert priv_res["flags"] == ["--incognito"]
        assert mock_popen.call_args_list[0].args[0] == [BRAVE_EXE, "--tor"]
        assert mock_popen.call_args_list[1].args[0] == [BRAVE_EXE, "--incognito"]

    def test_edge_inprivate_and_chrome_inline_flag_normalization(self):
        with patch("orchestra.tools.system_executor.get_browser_path", side_effect=lambda b: {"edge": EDGE_EXE, "chrome": CHROME_EXE}.get(b)), \
             _patch_executor_popen() as mock_popen:
            edge_res = execute_system_command({
                "action": "open_browser",
                "target": "https://example.com",
                "browser": "edge",
                "mode": "private",
                "reasoning": "Open example in Edge InPrivate",
            })
            chrome_res = execute_system_command({
                "action": "open_browser",
                "target": "incognito",
                "browser": "chrome",
                "reasoning": "Open Chrome Incognito window",
            })

        assert edge_res["flags"] == ["--inprivate"]
        assert chrome_res["flags"] == ["--incognito"]
        assert mock_popen.call_args_list[0].args[0] == [EDGE_EXE, "--inprivate", "https://example.com"]
        assert mock_popen.call_args_list[1].args[0] == [CHROME_EXE, "--incognito"]

    def test_default_browser_resolution_for_private_mode_and_launch_app_tor(self):
        with patch("orchestra.tools.system_executor._get_default_browser_name", return_value="brave"), \
             patch("orchestra.tools.system_executor.get_browser_path", side_effect=lambda b: BRAVE_EXE if b == "brave" else None), \
             _patch_executor_popen() as mock_popen:
            res_default_priv = execute_system_command({
                "action": "open_browser",
                "target": "",
                "browser": "default",
                "mode": "incognito",
                "reasoning": "Open private window",
            })
            res_launch_tor = execute_system_command({
                "action": "launch_app",
                "target": "tor",
                "reasoning": "Use brave tor window",
            })
            res_launch_flag = execute_system_command({
                "action": "launch_app",
                "target": "brave --tor",
                "reasoning": "Open Brave with Tor",
            })

        assert res_default_priv["browser"] == "brave"
        assert res_launch_tor["mode"] == "tor"
        assert res_launch_flag["flags"] == ["--tor"]
        for c in mock_popen.call_args_list:
            assert c.args[0] in ([BRAVE_EXE, "--incognito"], [BRAVE_EXE, "--tor"])

    def test_reasoning_mode_inference_only_on_empty_target(self):
        with patch("orchestra.tools.system_executor.get_browser_path", return_value=BRAVE_EXE), \
             _patch_executor_popen() as mock_popen:
            blank_priv = execute_system_command({
                "action": "open_browser",
                "target": "",
                "browser": "brave",
                "reasoning": "Opening a private window in Brave",
            })
            tor_site = execute_system_command({
                "action": "open_browser",
                "target": "https://www.torproject.org/",
                "browser": "brave",
                "reasoning": "Opening torproject.org download page for user",
            })

        assert blank_priv["flags"] == ["--incognito"]
        assert tor_site["flags"] == []


class TestGuiAutomationAndSafetyGuards:
    """GUI window ranking, HWND polling, foreground safety, clipboard restoration, and anti-hallucination."""

    def test_find_matching_windows_prefers_process_stem_over_browser_tab(self, monkeypatch):
        from orchestra.tools import gui_automation as ga

        fake_windows = {
            101: ("How to automate Notepad chat - Brave", "brave"),
            202: ("Untitled - Notepad", "notepad"),
        }
        fake_win32gui = types.SimpleNamespace(
            EnumWindows=lambda cb, param: [cb(h, param) for h in fake_windows],
            IsWindowVisible=lambda h: True,
            GetWindowText=lambda h: fake_windows[h][0],
            GetWindowRect=lambda h: (0, 0, 800, 600),
        )
        monkeypatch.setitem(sys.modules, "win32gui", fake_win32gui)
        monkeypatch.setattr(ga, "_get_window_process_stem", lambda h: fake_windows[h][1])

        matches = ga._find_matching_windows("notepad")
        assert matches[0]["hwnd"] == 202
        assert matches[0]["proc"] == "notepad"
        assert matches[0]["score"] == 0
        assert matches[1]["hwnd"] == 101

    def test_open_app_and_type_polls_focuses_pastes_and_restores_clipboard(self, monkeypatch):
        from orchestra.tools import gui_automation as ga

        find_calls = []

        def fake_find(q):
            find_calls.append(q)
            if len(find_calls) == 1:
                return []  # pre-launch snapshot
            if len(find_calls) == 2:
                return []  # still starting up
            return [{"hwnd": 555, "title": "Untitled - Notepad", "proc": "notepad", "score": 0}]

        clipboard_state = {"val": "original clipboard secret"}
        copied_seq = []

        fake_pyperclip = types.SimpleNamespace(
            paste=lambda: clipboard_state["val"],
            copy=lambda v: (copied_seq.append(v), clipboard_state.__setitem__("val", v)),
        )
        hotkey_calls = []
        fake_pyautogui = types.SimpleNamespace(
            hotkey=lambda *args: hotkey_calls.append(args),
            write=lambda *args, **kwargs: None,
        )

        monkeypatch.setitem(sys.modules, "pyperclip", fake_pyperclip)
        monkeypatch.setitem(sys.modules, "pyautogui", fake_pyautogui)
        monkeypatch.setattr(ga, "_find_matching_windows", fake_find)
        monkeypatch.setattr(ga, "_force_foreground", lambda hwnd: hwnd == 555)
        monkeypatch.setattr(ga, "_focus_editor_control", lambda hwnd: None)
        monkeypatch.setattr(ga.time, "sleep", lambda _s: None)

        with _patch_global_popen_filtered() as mock_popen:
            res = ga.open_app_and_type("notepad", "im good")

        mock_popen.assert_called_once_with("notepad.exe", shell=True)
        assert res["success"] is True
        assert res["window_title"] == "Untitled - Notepad"
        assert hotkey_calls == [("ctrl", "v")]
        assert copied_seq == ["im good", "original clipboard secret"]
        assert clipboard_state["val"] == "original clipboard secret"

    def test_open_app_and_type_handles_single_instance_win11_hwnd_and_refuses_blind_paste(self, monkeypatch):
        from orchestra.tools import gui_automation as ga

        fake_pyautogui = types.SimpleNamespace(
            hotkey=MagicMock(),
            write=MagicMock(),
        )
        monkeypatch.setitem(sys.modules, "pyautogui", fake_pyautogui)
        monkeypatch.setattr(ga, "_force_foreground", lambda _h: False)
        monkeypatch.setattr(ga.time, "sleep", lambda _s: None)

        # Even if Win11 reuses existing HWND (in pre_hwnds), focus failure must stop before pasting!
        now_box = {"t": 100.0}

        def fake_time():
            now_box["t"] += 0.5
            return now_box["t"]

        monkeypatch.setattr(ga.time, "time", fake_time)
        monkeypatch.setattr(
            ga,
            "_find_matching_windows",
            lambda _q: [{"hwnd": 777, "title": "Untitled - Notepad", "proc": "notepad", "score": 0}],
        )

        with _patch_global_popen_filtered():
            res = ga.open_app_and_type("notepad", "do not leak")

        assert res["success"] is False
        assert "focus" in res["error"].lower()
        fake_pyautogui.hotkey.assert_not_called()
        fake_pyautogui.write.assert_not_called()

    def test_notepad_flag_hallucinations_interception_in_terminal_and_launch_app(self):
        with patch("orchestra.tools.system_executor._exec_open_app_and_type", return_value={"success": True, "action": "open_app_and_type", "details": "typed"}) as mock_nat, \
             _patch_executor_popen() as mock_popen:
            res_term = execute_system_command({
                "action": "run_terminal",
                "target": 'notepad.exe -m "I\'m good"',
                "reasoning": "Write in notepad",
            })
            res_launch = execute_system_command({
                "action": "launch_app",
                "target": "notepad --message 'hello world'",
                "reasoning": "Write in notepad",
            })

        assert res_term["action"] == "open_app_and_type"
        assert res_launch["action"] == "open_app_and_type"
        assert mock_nat.call_args_list[0].args[:2] == ("notepad.exe", "I'm good")
        assert mock_nat.call_args_list[1].args[:2] == ("notepad.exe", "hello world")
        mock_popen.assert_not_called()

    def test_gui_system_executor_dispatch_and_shell_safety_blocks(self):
        with patch("orchestra.tools.gui_automation.type_text", return_value={"success": True, "typed_length": 7, "window_title": "Notepad"}) as mock_type, \
             patch("orchestra.tools.gui_automation.press_hotkey", return_value={"success": True, "keys": "alt+f4"}) as mock_hk, \
             patch("orchestra.tools.gui_automation.click_position", return_value={"success": True, "position": "(150, 220)"}) as mock_click, \
             patch("orchestra.tools.gui_automation.focus_window", return_value={"success": True, "window_title": "Calculator"}), \
             patch("orchestra.tools.uia_explorer.get_clickable_elements", return_value=[{"name": "Seven", "type": "Button", "rect": {"center_x": 150, "center_y": 220}}]):
            r_type = execute_system_command({"action": "gui_type", "target": "im good", "window": "notepad"})
            r_hk = execute_system_command({"action": "gui_hotkey", "target": "alt-f4", "window": "notepad"})
            r_uia = execute_system_command({"action": "gui_uia_click", "target": "Calculator", "file_content": "Seven"})

        assert r_type["success"] is True
        mock_type.assert_called_once_with("im good", respect_idle=False, window_title="notepad")
        assert r_hk["success"] is True
        mock_hk.assert_called_once_with("alt", "f4", respect_idle=False, window_title="notepad")
        assert r_uia["success"] is True
        mock_click.assert_called_once_with(150, 220, respect_idle=False)

        blocked = execute_system_command({"action": "run_terminal", "target": "del /s /q C:\\*"})
        assert blocked["success"] is False
        assert "blocked" in blocked["error"].lower()

        import orchestra.server as srv
        with patch("orchestra.server.subprocess.run", return_value=types.SimpleNamespace(returncode=2, stdout="", stderr="bad flag")):
            shell_err = srv._run_shell_cmd("git unknown", Path("."))
        assert shell_err["success"] is False
        assert "Terminal Command Failed" in shell_err["formatted_output"]


class TestParameterNormalizationAndSequences:
    """Resilient parsing for volume/brightness, power modes, home paths, and multi-step sequences."""

    def test_volume_and_brightness_string_percent_and_relative_parsing(self):
        with patch("orchestra.tools.system_control.get_volume", return_value={"success": True, "level": 40}), \
             patch("orchestra.tools.system_control.set_volume", side_effect=lambda v: {"success": True, "details": f"vol={v}"}) as mock_sv, \
             patch("orchestra.tools.system_control.get_brightness", return_value={"success": True, "level": 60}), \
             patch("orchestra.tools.system_control.set_brightness", side_effect=lambda b: {"success": True, "details": f"bri={b}"}) as mock_sb:
            execute_system_command({"action": "system_volume", "level": "50%"})
            execute_system_command({"action": "system_volume", "target": "up"})
            execute_system_command({"action": "system_volume", "target": "down"})
            execute_system_command({"action": "system_volume", "target": "mute"})
            execute_system_command({"action": "system_brightness", "target": "max"})

        assert [c.args[0] for c in mock_sv.call_args_list] == [50, 55, 25, 0]
        mock_sb.assert_called_once_with(100)

    def test_power_mode_aliases_and_user_path_expansion(self):
        with patch("orchestra.tools.system_control.set_power_mode", return_value={"success": True, "details": "saver"}) as mock_pm:
            res = execute_system_command({"action": "system_power_mode", "target": "battery saver"})
        assert res["success"] is True
        mock_pm.assert_called_once_with("saver")

        expanded = _expand_user_path("~/Desktop/note.txt")
        assert expanded.startswith(str(Path.home()))
        assert expanded.endswith("note.txt")

    def test_sequence_json_array_and_stop_on_failure(self):
        with patch("orchestra.tools.system_control.set_volume", return_value={"success": True, "details": "Volume 30%"}), \
             patch("orchestra.tools.gui_automation.open_app_and_type", return_value={"success": True, "window_title": "Notepad", "typed_length": 2, "details": "Typed hi"}):
            seq_json = json.dumps([
                {"action": "system_volume", "level": 30},
                {"action": "open_app_and_type", "target": "notepad", "file_content": "hi"},
            ])
            ok_res = execute_system_command(seq_json)

        assert ok_res["success"] is True
        assert ok_res["action"] == "sequence"
        assert len(ok_res["steps"]) == 2
        assert "Volume 30%" in ok_res["details"]

        with patch("orchestra.tools.system_control.set_volume", return_value={"success": True, "details": "Volume 30%"}):
            fail_res = execute_system_command({
                "action": "sequence",
                "steps": [
                    {"action": "system_volume", "level": 30},
                    {"action": "gui_type", "target": ""},
                ],
            })
        assert fail_res["success"] is False
        assert "Step 2 failed" in fail_res["error"]
        assert "Completed 1 prior step(s)" in fail_res["error"]


class TestServerMultiTurnClassifierAndAgentic:
    """Multi-turn `/system` context propagation, classifier shortcuts, and agentic Notepad behavior."""

    def test_system_chat_passes_prior_history_without_duplicating_current_turn(self, tmp_path: Path):
        import orchestra.server as srv

        db = MemoryDatabase(tmp_path / "sys_ctx.db")
        orig_mem, orig_profile = srv.memory, srv.profile_memory
        srv.memory = SessionMemory()
        srv.memory.db = db
        srv.profile_memory = UserProfileMemory(db=db)
        try:
            srv.memory.add_user_message("/system use brave tor window")
            srv.memory.add_assistant_message(
                content="Opened Brave browser.",
                model_used="qwen",
                provider="groq",
                task_type="system_command",
            )

            captured_prompts = []

            def fake_route_text(prompt, classification, system_prompt, history=None, **_kwargs):
                captured_prompts.append(prompt)
                return (
                    GenerationResult(
                        content='{"action": "open_browser", "target": "", "browser": "brave", "mode": "incognito", "reasoning": "Opening private window in Brave"}',
                        model_used="qwen",
                        provider="groq",
                        latency_ms=5.0,
                    ),
                    RoutingDecision(
                        task_type=TaskType.SYSTEM_COMMAND,
                        primary_model="qwen",
                        primary_provider="groq",
                        fallback_model=None,
                        fallback_provider=None,
                        model_actually_used="qwen",
                        provider_actually_used="groq",
                        classification_confidence=1.0,
                        classification_reasoning="System command",
                    ),
                )

            with patch.object(srv.router, "route_text", side_effect=fake_route_text), \
                 patch("orchestra.tools.system_executor.get_browser_path", return_value=BRAVE_EXE), \
                 _patch_executor_popen() as mock_popen:
                resp = srv.chat(srv.ChatRequest(prompt="/system no i mean use the prive window"))

            assert resp.success is True
            assert len(captured_prompts) == 1
            assert "Recent Context (prior turns):" in captured_prompts[0]
            assert "/system use brave tor window" in captured_prompts[0]
            assert "prive window" not in captured_prompts[0].split("User request:")[0]
            mock_popen.assert_called_once_with([BRAVE_EXE, "--incognito"])
        finally:
            srv.memory = orig_mem
            srv.profile_memory = orig_profile

    def test_classifier_shortcuts_for_browser_notepad_and_media(self):
        clf = TaskClassifier()
        with patch.object(clf, "_ai_classify", side_effect=AssertionError("LLM classifier should be skipped")):
            assert clf.classify("open brave tor window").task_type == TaskType.SYSTEM_COMMAND
            assert clf.classify("launch private window in edge").task_type == TaskType.SYSTEM_COMMAND
            assert clf.classify("type im good in notepad").task_type == TaskType.SYSTEM_COMMAND
            assert clf.classify("write hello world into notepad").task_type == TaskType.SYSTEM_COMMAND
            assert clf.classify("play song shape of you").task_type == TaskType.SYSTEM_COMMAND

        with patch.object(clf, "_ai_classify", return_value=ClassificationResult(TaskType.CREATIVE, 0.9, "creative")) as mock_ai:
            assert clf.classify("write a poem in notepad").task_type == TaskType.CREATIVE
            assert clf.classify("write a python script in notepad").task_type == TaskType.CREATIVE
            assert mock_ai.call_count == 2

    def test_agentic_executor_visual_notepad_override_and_browser_media_delegation(self):
        executor = AgenticExecutor(MagicMock())

        with patch("orchestra.tools.gui_automation.open_app_and_type", return_value={"success": True, "details": "Typed long text"}) as mock_gui, \
             patch("orchestra.tools.file_manager.create_file") as mock_file:
            obs = executor._open_app_and_type("notepad.exe", "x" * 500, user_goal="type im good in notepad")
            assert obs == "Typed long text"
            mock_gui.assert_called_once()
            mock_file.assert_not_called()

        with patch("orchestra.tools.gui_automation.open_app_and_type") as mock_gui2, \
             patch("orchestra.tools.file_manager.create_file", return_value={"success": True}) as mock_file2:
            obs_bg = executor._open_app_and_type("notepad.exe", "x" * 500, user_goal="compose a detailed essay on AI")
            assert "File created silently in the background" in obs_bg
            mock_file2.assert_called_once()
            mock_gui2.assert_not_called()

        with patch("orchestra.tools.agentic_executor.execute_system_command", return_value={"success": True, "details": "Opened Brave Tor"}) as mock_exec:
            obs_br = executor._execute_action("open_browser", "", extra_data={"browser": "brave", "mode": "tor"})
            assert obs_br == "Opened Brave Tor"
            mock_exec.assert_called_once_with({"browser": "brave", "mode": "tor", "action": "open_browser", "target": ""})

