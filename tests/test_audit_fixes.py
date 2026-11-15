"""
OrchestraAI — Audit Regression Tests
=====================================
Covers bug fixes discovered during the full-codebase audit:
1. MCP Server notifications/initialized + tool error propagation.
2. A* Action Planner HTTP/HTTPS PDF URLs & AgenticExecutor gui_key / user_goal propagation.
3. FileManager protected system/user path blocking vs normal tmp_path ops.
4. Assistant & Memory compatibility (MorningBriefing + UserProfile, VIPFilter.vip_contacts, remove_fact).
5. Server API install_app app_id/app_name validation & @provider + /search | /image composition.
6. PII Scrubber short secret handling and deduplicated email placeholder numbering.
7. Desktop UI WingetInstallWorker JSON success=False handling & ReviewDialog file_delete dispatch.
"""

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from orchestra.assistant.morning_briefing import MorningBriefing
from orchestra.assistant.vip_filter import VIPFilter
from orchestra.classifier import ClassificationResult
from orchestra.config import TaskType
from orchestra.mcp.server import MCPServer
from orchestra.memory.database import MemoryDatabase
from orchestra.memory.session_memory import SessionMemory
from orchestra.memory.user_profile import UserProfileMemory
from orchestra.pii_scrubber import PIIScrubber
from orchestra.providers.base import GenerationResult
from orchestra.router import RoutingDecision
from orchestra.tools.action_planner import AStarActionPlanner, ExecutionModality
from orchestra.tools.agentic_executor import AgenticExecutor
from orchestra.tools.file_manager import create_file, delete_file, read_file_content


class TestMCPAndToolsAuditFixes:
    """Tests for MCP protocol edge cases, planner URL precedence, agentic actions & path guards."""

    def test_mcp_notifications_and_tool_error_propagation(self):
        srv = MCPServer()

        notif = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "notifications/initialized"})
        assert "error" not in notif or notif["error"] is None
        assert notif["result"] == {}

        srv.register_tool(
            name="failing_tool",
            description="Always fails cleanly via dict",
            input_schema={"type": "object", "properties": {}, "required": []},
            handler=lambda _args: {"success": False, "error": "boom"},
        )
        res = srv.handle_request({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "failing_tool", "arguments": {}},
        })
        assert res["result"]["isError"] is True
        assert "boom" in res["result"]["content"][0]["text"]

    def test_action_planner_preserves_http_pdf_urls(self):
        planner = AStarActionPlanner()
        node = planner.plan_optimal_action("", "https://example.com/report.pdf")
        assert node.modality == ExecutionModality.WEB_DEEP_LINK
        assert node.action == "open_browser"
        assert node.target == "https://example.com/report.pdf"

    def test_agentic_executor_gui_key_and_user_goal_propagation(self):
        mock_router = MagicMock()
        mock_router.route_text.side_effect = [
            (
                GenerationResult(
                    content='{"thought": "Open notepad", "action": "open_app_and_type", "target": "notepad.exe", "file_content": "hello"}',
                    model_used="mock",
                    provider="groq",
                ),
                MagicMock(),
            ),
            (
                GenerationResult(
                    content='{"thought": "Done", "action": "complete", "target": "Completed"}',
                    model_used="mock",
                    provider="groq",
                ),
                MagicMock(),
            ),
        ]

        executor = AgenticExecutor(mock_router)
        assert executor._validate_action_json({"thought": "press", "action": "gui_key", "target": "tab"}) is None

        with patch("orchestra.tools.gui_automation.press_key", return_value={"success": True}) as mock_key:
            obs = executor._execute_action("gui_key", "tab")
            mock_key.assert_called_once_with("tab")
            assert "Pressed key" in obs

        with patch.object(executor, "_execute_action", wraps=executor._execute_action) as spy_exec, \
             patch("orchestra.tools.gui_automation.open_app_and_type", return_value={"success": True, "details": "ok"}):
            final_text, _opts = executor.execute_chain("show me visually in notepad")
            assert "Completed" in final_text
            assert spy_exec.call_args.kwargs.get("user_goal") == "show me visually in notepad"

    def test_file_manager_blocks_protected_paths_and_allows_workspace_tmp(self, tmp_path: Path):
        win_res = create_file(r"C:\Windows\System32\test.txt", "nope")
        assert win_res["success"] is False
        assert "BLOCKED" in win_res["error"]

        ssh_res = delete_file(str(Path.home() / ".ssh" / "id_rsa"))
        assert ssh_res["success"] is False
        assert "BLOCKED" in ssh_res["error"]

        note = tmp_path / "note.txt"
        created = create_file(str(note), "hello audit")
        assert created["success"] is True
        read_res = read_file_content(str(note))
        assert read_res["success"] is True
        assert read_res["content"] == "hello audit"
        deleted = delete_file(str(note))
        assert deleted["success"] is True
        assert not note.exists()


class TestAssistantMemoryAndPIIFixes:
    """Tests for MorningBriefing, VIPFilter, UserProfileMemory & PIIScrubber edge cases."""

    def test_morning_briefing_and_user_profile_integration(self, tmp_path: Path):
        db = MemoryDatabase(tmp_path / "assistant_audit.db")
        profile = UserProfileMemory(db=db)
        facts = profile.extract_facts(
            "My name is Alex. I live in Pune. I am a Systems Engineer. "
            "My linkedin is linkedin.com/in/alex-dev and my github is github.com/alex-dev."
        )
        assert any("Alex" in f for f in facts)
        parsed = profile.get_profile()
        assert parsed["name"] == "Alex"
        assert parsed["location"] == "Pune"
        assert parsed["occupation"] == "Systems Engineer"
        assert "alex-dev" in (parsed["linkedin"] or "")
        assert "alex-dev" in (parsed["github"] or "")

        assert profile.remove_fact("I am a Systems Engineer") is True
        assert profile.get_profile()["occupation"] is None

        briefing = MorningBriefing(db=db)
        assert briefing.user_name == "Alex"
        assert briefing.city == "Pune"

    def test_vip_filter_vip_contacts_property(self, tmp_path: Path):
        db = MemoryDatabase(tmp_path / "vip_audit.db")
        vf = VIPFilter(db=db)
        vf.add_vip("Alice", "Manager")
        assert vf.vip_contacts == {"alice": "Manager"}

    def test_pii_scrubber_short_secrets_and_repeated_emails(self):
        scrubber = PIIScrubber()

        # Short secret (<6 chars) must not consume [SECRET_1] counter
        short_res = scrubber.scrub("password=abc secret=superlongtoken123")
        assert "password=abc" in short_res.scrubbed_text
        assert "[SECRET_1]" in short_res.scrubbed_text
        assert "[SECRET_2]" not in short_res.scrubbed_text
        assert short_res.token_map["[SECRET_1]"] == "superlongtoken123"

        # Repeated identical emails reuse the same placeholder; no 3rd counter allocated
        original = "Mail alice@example.com and cc alice@example.com and bob@example.com"
        email_res = scrubber.scrub(original)
        assert email_res.pii_count == 2
        assert "[EMAIL_3]" not in email_res.scrubbed_text
        alice_tok = next(k for k, v in email_res.token_map.items() if v == "alice@example.com")
        assert email_res.scrubbed_text.count(alice_tok) == 2
        assert scrubber.unscrub(email_res.scrubbed_text, email_res.token_map) == original


class TestServerCompositionAndDesktopUI:
    """Tests for server API endpoints/prefix composition & Qt dialog/widget bugfixes."""

    def test_api_install_app_validation_and_app_id_support(self):
        import orchestra.server as srv

        with pytest.raises(HTTPException) as exc_info:
            srv.api_install_app(srv.InstallAppRequest())
        assert exc_info.value.status_code == 400

        with patch("orchestra.tools.system_executor.install_application", return_value={"success": True, "details": "installed"}) as mock_inst:
            res = srv.api_install_app(srv.InstallAppRequest(app_id="VideoLAN.VLC"))
            mock_inst.assert_called_once_with("VideoLAN.VLC")
            assert res["success"] is True

    def test_provider_override_composes_with_search_and_image_slash_commands(self, tmp_path: Path):
        import orchestra.server as srv

        db = MemoryDatabase(tmp_path / "srv_audit.db")
        orig_mem, orig_profile = srv.memory, srv.profile_memory
        temp_mem = SessionMemory()
        temp_mem.db = db
        srv.memory = temp_mem
        srv.profile_memory = UserProfileMemory(db=db)
        try:
            mock_gen = GenerationResult(content="Grounded reply", model_used="llama", provider="groq", latency_ms=10.0)
            mock_dec = RoutingDecision(
                task_type=TaskType.WEB_SEARCH,
                primary_model="groq-llama",
                primary_provider="groq",
                fallback_model=None,
                fallback_provider=None,
                model_actually_used="llama",
                provider_actually_used="groq",
                classification_confidence=1.0,
                classification_reasoning="Search",
            )
            with patch("orchestra.server.execute_web_search", return_value={"success": True, "context_text": "Python 3.13 released"}) as mock_search, \
                 patch.object(srv.router, "route_text", return_value=(mock_gen, mock_dec)) as mock_route:
                res = srv.chat(srv.ChatRequest(prompt="@groq /search latest python release"))
                assert res.success is True
                mock_search.assert_called_once_with("latest python release")
                cls_arg = mock_route.call_args.kwargs["classification"]
                assert cls_arg.provider_override == "groq"

            fake_img = tmp_path / "fox.png"
            fake_img.write_bytes(b"\x89PNG\r\n")
            img_dec = RoutingDecision(
                task_type=TaskType.IMAGE_GENERATION,
                primary_model="gemini-imagen",
                primary_provider="gemini",
                fallback_model=None,
                fallback_provider=None,
                model_actually_used="imagen",
                provider_actually_used="gemini",
                classification_confidence=1.0,
                classification_reasoning="Image",
            )
            with patch.object(srv.router, "route_image", return_value=(b"\x89PNG\r\n", img_dec)) as mock_img, \
                 patch("orchestra.server.save_image", return_value=fake_img):
                img_res = srv.chat(srv.ChatRequest(prompt="@groq /image a red fox"))
                assert img_res.success is True
                mock_img.assert_called_once_with("a red fox")
                assert img_res.image_url == "/output/images/fox.png"
        finally:
            srv.memory = orig_mem
            srv.profile_memory = orig_profile

    def test_winget_worker_and_floating_widget_file_delete_review(self, tmp_path: Path):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        import orchestra.ui.dialogs as dialogs
        import orchestra.ui.floating_widget as fw

        app = QApplication.instance() or QApplication([])
        assert app is not None

        # 1. WingetInstallWorker surfaces success=False even on HTTP 200 JSON payload
        worker = dialogs.WingetInstallWorker("VideoLAN.VLC")
        captured = []
        worker.finished.connect(lambda ok, msg: captured.append((ok, msg)))
        mock_resp = MagicMock(status_code=200)
        mock_resp.json.return_value = {"success": False, "error": "winget not found"}
        with patch("orchestra.ui.dialogs.requests.post", return_value=mock_resp):
            worker.run()
        assert captured == [(False, "winget not found")]

        # 2. DarkiFloatingWidget._show_review routes file_delete cleanly to /api/files/delete
        target_path = str(tmp_path / "bye.txt")
        with patch.object(fw.BackendEventListener, "start", lambda self: None), \
             patch.object(fw.DarkiFloatingWidget, "_sync_characters_from_server", lambda self: None), \
             patch.object(fw.DarkiFloatingWidget, "_speak_startup_greeting", lambda self: None), \
             patch.object(fw.ChatBubblePopup, "load_recent_history", lambda self: None):
            widget = fw.DarkiFloatingWidget()
            try:
                fake_dialog = MagicMock()
                fake_dialog.was_approved.return_value = True
                fake_dialog.get_edited_content.return_value = target_path
                with patch("orchestra.ui.floating_widget.ReviewDialog", return_value=fake_dialog), \
                     patch.object(widget, "_post_json", return_value={"details": "File deleted"}) as mock_post, \
                     patch.object(widget, "_handle_chat") as mock_chat:
                    widget._show_review("Delete File?", target_path, target_path, "file_delete")
                    mock_chat.assert_not_called()
                    mock_post.assert_called_once_with("/api/files/delete", {"path": target_path})
            finally:
                widget.robot._hover_timer.stop()
                widget.robot._blink_timer.stop()
                widget.cleanup()
                widget.close()
