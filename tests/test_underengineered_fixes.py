"""
OrchestraAI — Tests for 5 Under-Engineered Architecture Fixes
============================================================
1. Persistent Storage & Lightweight SQLite Caps (VIPs, Reminders, Morning Briefing)
2. Dual-Engine Web Search (DuckDuckGo + Lite/Wikipedia fallback, concise facts)
3. Strict Voice Wake Word Gating ("Hey DARKI" / "DARKI", dynamic ambient noise calibration)
4. Multi-Monitor & High-DPI Screen Bounds Positioning
5. Smart Extractive Scrape Compression (Eliminating token bloat)
"""

import time
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

from orchestra.memory.database import MemoryDatabase
from orchestra.assistant.vip_filter import VIPFilter, ContactTier
from orchestra.assistant.morning_briefing import MorningBriefing
from orchestra.assistant.proactive_engine import ProactiveEngine, ScheduledReminder
from orchestra.tools.web_search import search_duckduckgo, execute_web_search, search_wikipedia
from orchestra.tools.web_scraper import compress_scraped_content
from orchestra.voice.live_session import LiveVoiceSession, VoiceState
from orchestra.voice.stt_engine import STTEngine


class TestStorageAndPersistence:
    """Test 1: SQLite persistence, auto-pruning, and minimal storage footprint."""

    def setup_method(self):
        import tempfile
        self.temp_db_path = Path(tempfile.mktemp(suffix=".db"))
        self.db = MemoryDatabase(db_path=self.temp_db_path)

    def teardown_method(self):
        if self.temp_db_path.exists():
            try:
                self.temp_db_path.unlink()
            except Exception:
                pass

    def test_vip_persistence_and_capping(self):
        vip_filter = VIPFilter(router=None, db=self.db)
        vip_filter.add_vip("Ananya", "Sister")
        vip_filter.mute_group("Random Memes")

        # Create fresh instance pointing to same database
        reloaded_filter = VIPFilter(router=None, db=self.db)
        assert reloaded_filter.get_tier("Ananya") == ContactTier.TIER_1_VIP
        assert reloaded_filter.get_tier("Random Memes", is_group=True) == ContactTier.TIER_3_MUTED

    def test_morning_briefing_persistence(self):
        briefing = MorningBriefing(db=self.db)
        briefing.mark_briefing_done()

        # Restarting DARKI should remember it briefed today
        fresh_briefing = MorningBriefing(db=self.db)
        assert fresh_briefing.should_trigger_briefing() is False

    def test_reminder_persistence_and_pruning(self):
        engine = ProactiveEngine(router=None, db=self.db)
        rem = ScheduledReminder(
            id="rem_101",
            title="Interview Prep",
            target_timestamp=time.time() + 3600,
            message="Review system design",
            spoken_text="Time to review system design",
        )
        engine.schedule_reminder(rem)

        # Reload engine
        fresh_engine = ProactiveEngine(router=None, db=self.db)
        reminders = fresh_engine.get_all_reminders()
        assert len(reminders) == 1
        assert reminders[0]["id"] == "rem_101"

        # Check storage usage reporting
        usage = self.db.get_storage_usage()
        assert usage["size_kb"] > 0
        assert usage["size_kb"] < 500  # Extremely lightweight (<500 KB)

    def test_auto_prune_old_reminders(self):
        # Insert fired reminder
        self.db.save_reminder("old_fired", "Test", time.time() - 86400 * 10, "old", "old", fired=True)
        self.db.save_reminder("recent_active", "Test", time.time() + 100, "recent", "recent", fired=False)

        self.db.purge_old_reminders(days=7, max_records=50)
        reminders = self.db.get_reminders(include_fired=True)
        ids = [r["id"] for r in reminders]
        assert "old_fired" not in ids
        assert "recent_active" in ids


class TestDualEngineWebSearch:
    """Test 2: Dual engine fallback and concise factual context."""

    @patch("orchestra.tools.web_search.httpx.get")
    def test_wikipedia_fallback_when_duckduckgo_fails(self, mock_get):
        # First call (DDG HTML) fails
        ddg_fail = MagicMock()
        ddg_fail.status_code = 500
        
        # Second call (Wikipedia) succeeds
        wiki_success = MagicMock()
        wiki_success.status_code = 200
        wiki_success.json.return_value = [
            "quantum computing",
            ["Quantum Computing"],
            ["Quantum computing is a rapidly-emerging technology."],
            ["https://en.wikipedia.org/wiki/Quantum_computing"]
        ]

        # Patch DDG Lite to fail as well
        with patch("orchestra.tools.web_search.search_duckduckgo_lite", return_value=[]):
            mock_get.side_effect = [ddg_fail, wiki_success]
            results = search_duckduckgo("quantum computing")
            assert len(results) >= 1
            assert results[0]["title"] == "Quantum Computing"

    @patch("orchestra.tools.web_search.search_duckduckgo")
    def test_execute_web_search_concise_directive(self, mock_search):
        mock_search.return_value = [
            {"title": "Weather Indore", "url": "https://indoreweather.org", "snippet": "Indore is 28C, sunny."}
        ]
        with patch("orchestra.tools.web_search.scrape_url", return_value={"success": False}):
            res = execute_web_search("Indore weather")
            assert res["success"] is True
            assert "SYSTEM DIRECTIVE: Deliver strictly the concise factual answer" in res["context_text"]


class TestStrictVoiceWakeWord:
    """Test 3: Voice strictly triggers on wake word, with multi-turn window."""

    def test_strict_wake_word_gating(self):
        command_captured = []
        session = LiveVoiceSession(on_command=lambda cmd: command_captured.append(cmd) or "OK")

        # 1. Random chatter without wake word should be ignored
        session._handle_transcript("hey everyone let's grab coffee")
        time.sleep(0.1)
        assert len(command_captured) == 0

        # 2. Strict wake word triggers DARKI
        session._handle_transcript("Hey DARKI turn up the volume")
        time.sleep(0.1)
        assert len(command_captured) == 1
        assert "turn up the volume" in command_captured[0]

        # 3. Follow-up within conversation window without wake word is accepted
        session._handle_transcript("make it 80 percent")
        time.sleep(0.1)
        assert len(command_captured) == 2
        assert "make it 80 percent" in command_captured[1]

    def test_ambient_noise_calibration(self):
        stt = STTEngine()
        assert stt._calibrating is True
        assert stt.speech_threshold == 0.015

    def test_hotkey_voice_listen_and_timeout(self):
        session = LiveVoiceSession(on_command=lambda cmd: "OK")
        assert session.state == VoiceState.IDLE

        with patch.object(session.stt, "start") as mock_start, patch.object(session.stt, "stop") as mock_stop:
            # Hotkey press triggers listening window
            session.trigger_hotkey_listen(timeout=0.2)
            assert session.state == VoiceState.LISTENING
            mock_start.assert_called_once()

            # Wait for timeout
            time.sleep(0.3)
            assert session.state == VoiceState.IDLE
            mock_stop.assert_called_once()


class TestOrganicLearningAndProfile:
    """Test Organic Learning: dynamic parsing of short-form conversational answers into UserProfile."""

    def setup_method(self):
        import tempfile
        self.temp_db_path = Path(tempfile.mktemp(suffix=".db"))
        self.db = MemoryDatabase(db_path=self.temp_db_path)

    def teardown_method(self):
        if self.temp_db_path.exists():
            try:
                self.temp_db_path.unlink()
            except Exception:
                pass

    def test_organic_learning_from_short_replies(self):
        from orchestra.memory.user_profile import UserProfileMemory
        profile_mem = UserProfileMemory(db=self.db)

        # User gives short natural answers to DARKI's questions
        profile_mem.extract_facts("personal: suyash@gmail.com")
        profile_mem.extract_facts("official: suyash.work@techcorp.com")
        profile_mem.extract_facts("phone: +919876543210")
        profile_mem.extract_facts("use personal email")

        profile = profile_mem.get_profile()
        assert profile["personal_email"] == "suyash@gmail.com"
        assert profile["work_email"] == "suyash.work@techcorp.com"
        assert profile["phone"] == "+919876543210"
        assert profile["preferred_form_email"] == "personal"


class TestExtractiveScrapeCompressor:
    """Test 5: Extractive snippet relevance compression to eliminate token bloat."""

    def test_compress_scraped_content_query_relevance(self):
        sample_page = """
        Accept all cookies and manage privacy settings here.
        Terms of Service - All rights reserved 2026.
        The capital of Madhya Pradesh is Bhopal, known as the City of Lakes.
        Indore is the commercial capital of Madhya Pradesh, famous for its street food at Sarafa.
        Subscribe to our newsletter for daily updates.
        Click here to sign in.
        """
        # Search specifically for Indore street food
        compressed = compress_scraped_content(sample_page, query="Indore street food", max_chars=500)

        assert "Indore is the commercial capital" in compressed
        assert "Accept all cookies" not in compressed
        assert "Subscribe to our newsletter" not in compressed
        assert len(compressed) <= 500

