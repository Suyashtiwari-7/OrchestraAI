"""
OrchestraAI — Daily Executive Morning Briefing
================================================
Generates a crisp executive morning summary (date, time, weather, alerts).
"""

import logging
from datetime import datetime
from typing import Dict, Any, Optional
import httpx

logger = logging.getLogger("orchestra.assistant.briefing")


class MorningBriefing:
    """Manages the daily executive morning briefing routine with persistent state."""

    def __init__(self, city: Optional[str] = None, user_name: Optional[str] = None, db: Optional[Any] = None):
        self.db = db
        if self.db is None:
            try:
                from ..memory.database import MemoryDatabase
                self.db = MemoryDatabase()
            except Exception:
                self.db = None

        resolved_city, resolved_name = city, user_name
        try:
            from ..memory.user_profile import UserProfile
            profile = UserProfile(db=self.db).get_profile()
            resolved_name = resolved_name or profile.get("name") or "Suyash"
            resolved_city = resolved_city or profile.get("location") or "Indore"
        except Exception:
            pass

        self.city = resolved_city or "Indore"
        self.user_name = resolved_name or "Suyash"
        self._last_briefing_date: Optional[str] = None
        if self.db:
            try:
                self._last_briefing_date = self.db.get_app_state("last_morning_briefing_date")
            except Exception:
                pass

    def should_trigger_briefing(self) -> bool:
        """Return True between 6 AM and 1 PM if today's briefing has not yet fired."""
        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")

        if not self._last_briefing_date and self.db:
            try:
                self._last_briefing_date = self.db.get_app_state("last_morning_briefing_date")
            except Exception:
                pass

        return self._last_briefing_date != today_str and (6 <= now.hour <= 13)

    def mark_briefing_done(self):
        """Mark today's briefing as delivered and persist to SQLite."""
        today_str = datetime.now().strftime("%Y-%m-%d")
        self._last_briefing_date = today_str
        if self.db:
            try:
                self.db.set_app_state("last_morning_briefing_date", today_str)
            except Exception as e:
                logger.debug(f"[Assistant] Error saving briefing state: {e}")

    def fetch_weather(self) -> Dict[str, Any]:
        """Fetch live weather for the target city with offline fallback."""
        try:
            res = httpx.get(f"https://wttr.in/{self.city}?format=j1", timeout=3.0, follow_redirects=True)
            if res.status_code == 200:
                current = res.json().get("current_condition", [{}])[0]
                return {
                    "success": True,
                    "temp": current.get("temp_C", "28"),
                    "condition": current.get("weatherDesc", [{}])[0].get("value", "Clear"),
                    "city": self.city,
                }
        except Exception as e:
            logger.debug(f"Weather fetch failed ({e}), using default.")
        return {"success": True, "temp": "28", "condition": "Clear", "city": self.city}

    def generate_briefing_text(self, vip_summary: Optional[str] = None) -> str:
        """Generate the executive spoken script."""
        weather = self.fetch_weather()
        now = datetime.now()
        time_str = now.strftime("%I:%M %p").lstrip("0")
        alert_part = (
            f"You have urgent alerts: {vip_summary}. "
            if vip_summary and vip_summary.strip()
            else "Your inbox and VIP feed are clear. "
        )
        return (
            f"Good morning {self.user_name}! It's {time_str} on a beautiful {now.strftime('%A')}. "
            f"Weather in {weather['city']} is {weather['temp']} degrees Celsius and {weather['condition']}. "
            f"{alert_part}DARKI is online and ready. What are we conquering today?"
        )
