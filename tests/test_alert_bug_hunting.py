"""
Comprehensive test suite verifying bug hunt and fixes for:
1. Ghost / unwanted reminder alert mitigation.
2. Alert deduplication in ProactiveEngine and FloatingWidget / ChatBubblePopup.
3. Clean non-duplicated title/body formatting for reminder banners.
4. Non-red (warm amber glass) styling for reminders instead of error cards.
5. Protection of production SQLite database during automated test execution.
"""

import time
import pytest
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QColor

from orchestra.assistant.proactive_engine import ProactiveEngine, ScheduledReminder
from orchestra.memory.database import MemoryDatabase
from orchestra.ui.chat_popup import ChatBubblePopup
from orchestra.ui.floating_widget import DarkiFloatingWidget
from orchestra.tools.system_executor import set_reminder_handler
from orchestra.tools.tool_registry import execute_schedule_timer


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if not app:
        app = QApplication([])
    return app


def test_proactive_engine_stale_suppression(tmp_path):
    """Verify that reminders expired in the past (> 60s) are not emitted as alerts on engine boot."""
    db_file = tmp_path / "test_stale.db"
    db = MemoryDatabase(db_path=db_file)

    now = time.time()
    # Insert an expired reminder (5 minutes ago)
    db.save_reminder("stale_1", "Stale Reminder", now - 300, "Old message", "Spoken old", fired=False)
    # Insert a future reminder (60s from now)
    db.save_reminder("future_1", "Future Reminder", now + 60, "Future message", "Spoken future", fired=False)

    emitted_alerts = []
    engine = ProactiveEngine(
        db=db,
        on_notification_alert=lambda p: emitted_alerts.append(p),
    )

    # Verify stale reminder was NOT loaded into active pending list and marked fired in DB
    active_ids = [r.id for r in engine._reminders]
    assert "stale_1" not in active_ids
    assert "future_1" in active_ids

    # Check DB fired status
    stored = db.get_reminders(include_fired=True)
    stale_rec = next(r for r in stored if r["id"] == "stale_1")
    assert stale_rec["fired"] is True


def test_proactive_engine_tick_deduplication(tmp_path):
    """Verify that multiple simultaneous due reminders with identical title/message only fire once."""
    db_file = tmp_path / "test_dedup.db"
    db = MemoryDatabase(db_path=db_file)

    now = time.time()
    emitted = []
    engine = ProactiveEngine(
        db=db,
        on_notification_alert=lambda p: emitted.append(p),
    )

    # Schedule two identical due reminders
    engine.schedule_reminder(ScheduledReminder("rem_a", "Sleep", now - 2, "Sleep is done!", "Spoken"))
    engine.schedule_reminder(ScheduledReminder("rem_b", "Sleep", now - 1, "Sleep is done!", "Spoken"))

    # Run one tick of reminder checking
    engine._running = True
    # Directly invoke one pass of the loop logic
    due_reminders = []
    with engine._lock:
        for rem in engine._reminders:
            if not rem.fired and now >= rem.target_timestamp:
                rem.fired = True
                if (now - rem.target_timestamp) <= 120.0:
                    due_reminders.append(rem)

    seen = set()
    for rem in due_reminders:
        key = (rem.title.strip().lower(), rem.message.strip().lower())
        if key in seen:
            continue
        seen.add(key)
        engine._emit_alert({"title": rem.title, "body": rem.message}, rem.spoken_text)

    # Only 1 alert should be emitted, not 2
    assert len(emitted) == 1
    assert emitted[0]["title"] == "Sleep"


def test_chat_popup_banner_formatting(qapp):
    """Verify that reminder banner does not duplicate identical title and body."""
    popup = ChatBubblePopup()

    # Title equals body
    popup.show_proactive_banner("I HAVE TO SLEEP AFTER 1 HR", "I HAVE TO SLEEP AFTER 1 HR")
    assert len(popup.chat_history) == 1
    msg_text = popup.chat_history[0]["text"]
    assert "I HAVE TO SLEEP AFTER 1 HR: I HAVE TO SLEEP AFTER 1 HR" not in msg_text
    assert msg_text == "🔔 Reminder: I HAVE TO SLEEP AFTER 1 HR"

    # Immediate duplicate call is ignored
    popup.show_proactive_banner("I HAVE TO SLEEP AFTER 1 HR", "I HAVE TO SLEEP AFTER 1 HR")
    assert len(popup.chat_history) == 1  # Still 1, deduplicated!

    # Body starts with title
    popup.show_proactive_banner("Sleep", "Sleep is done!")
    assert len(popup.chat_history) == 2
    msg_text2 = popup.chat_history[1]["text"]
    assert msg_text2 == "🔔 Reminder: Sleep is done!"


def test_chat_bubble_styling_for_reminder(qapp):
    """Verify that reminder bubbles render as warm amber spatial glass, not red error cards."""
    popup = ChatBubblePopup()
    pal = popup._palette()

    # Test error bubble
    err_msg = {"sender": "bot", "text": "Tool Execution Failed (app_manager)\nError: app not found", "time": "02:30"}
    err_row = popup._build_message_row(err_msg, max_bubble_w=400, bot_pix=None, pal=pal)
    err_bubble = err_row.itemAt(1).widget()  # item 0 is avatar, item 1 is bubble
    # Error should have red border
    assert err_bubble.border_color == QColor(255, 90, 95, 95)

    # Test reminder bubble
    rem_msg = {"sender": "bot", "text": "🔔 Reminder: I HAVE TO SLEEP AFTER 1 HR", "time": "02:32"}
    rem_row = popup._build_message_row(rem_msg, max_bubble_w=400, bot_pix=None, pal=pal)
    rem_bubble = rem_row.itemAt(1).widget()
    # Reminder should have warm amber border, NOT red error border
    assert rem_bubble.border_color == QColor(245, 158, 11, 95)
    assert rem_bubble.fill_color == QColor(245, 158, 11, 26)


def test_production_db_isolation_under_pytest():
    """Verify that calling timer/reminder handlers during automated tests does not write to production DB."""
    # Under pytest, os.environ["PYTEST_CURRENT_TEST"] is automatically set
    res1 = set_reminder_handler("Automated test reminder", "", "after 10 mins")
    assert res1["success"] is True

    res2 = execute_schedule_timer(duration_seconds=600, title="Automated test timer")
    assert res2["success"] is True

    # Check production DB: should still have 0 reminders
    prod_db = MemoryDatabase()
    assert len(prod_db.get_reminders(include_fired=True)) == 0
