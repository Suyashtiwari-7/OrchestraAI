"""
OrchestraAI — A* Action Path Planner
====================================
An autonomous, cost-optimized executive decision engine.
Evaluates candidate execution paths for any user goal using an A* search heuristic:

    f(n) = g(n) + h(n)

where:
    g(n) = Friction & execution cost on the host OS:
           - Native app confirmed installed: 1.0 (fastest, high fidelity)
           - Native app NOT installed: infinity (pruned immediately)
           - Web browser deep link / streaming: 2.0 (universal, zero install)
           - Generic web portal / search: 3.0 (reliable fallback)
           - Interruption / asking user / installer dialog: 50.0 (high cognitive friction)

    h(n) = Heuristic distance to goal satisfaction:
           - Immediate zero-barrier outcome (e.g. instant playback): 0.0
           - Requires login / account setup: 1.5
           - User explicit platform match: -1.0 (reward preferred modality)

The planner selects the path with the minimal total cost f(n), acting like a true
executive partner: decisive, frictionless, and always prioritizing the user's time.
"""

import os
import re
import heapq
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Any, List, Optional, Tuple


class ActionDomain(Enum):
    MEDIA_PLAYBACK = "media_playback"       # Songs, music, video, audio, streams
    COMMUNICATION = "communication"         # Messaging, email, chat, calls, meetings
    PRODUCTIVITY = "productivity"           # Documents, notes, code, tasks, calendar
    SYSTEM_CONTROL = "system_control"       # Volume, brightness, settings, hardware
    WEB_INFORMATION = "web_information"     # Search, research, websites, news
    GENERAL_APP = "general_app"             # Generic application launch


class ExecutionModality(Enum):
    NATIVE_APP = "native_app"               # Local desktop application
    WEB_DEEP_LINK = "web_deep_link"         # Direct media or content URL in browser
    WEB_PORTAL = "web_portal"               # Official web application (e.g. web.whatsapp.com)
    SYSTEM_DIRECT = "system_direct"         # Direct Win32 / OS API call
    WEB_SEARCH_FALLBACK = "web_search"      # Grounded search fallback
    USER_INTERRUPTION = "user_interruption" # Prompting or blocking user (highest penalty)


@dataclass(order=True)
class ActionNode:
    cost_f: float                           # f(n) = g(n) + h(n)
    cost_g: float = field(compare=False)    # Friction cost
    cost_h: float = field(compare=False)    # Heuristic penalty
    modality: ExecutionModality = field(compare=False)
    action: str = field(compare=False)      # "open_browser", "launch_app", "run_terminal", etc.
    target: str = field(compare=False)
    browser: Optional[str] = field(default="default", compare=False)
    reasoning: str = field(default="", compare=False)
    executive_decision: str = field(default="", compare=False)
    params: Dict[str, Any] = field(default_factory=dict, compare=False)


# Known web portal mappings for popular desktop applications
WEB_PORTALS = {
    "spotify": "https://open.spotify.com",
    "whatsapp": "https://web.whatsapp.com",
    "slack": "https://app.slack.com",
    "discord": "https://discord.com/app",
    "teams": "https://teams.microsoft.com",
    "telegram": "https://web.telegram.org",
    "outlook": "https://outlook.live.com",
    "gmail": "https://mail.google.com",
    "youtube": "https://www.youtube.com",
    "netflix": "https://www.netflix.com",
    "prime video": "https://www.primevideo.com",
    "figma": "https://www.figma.com",
    "notion": "https://www.notion.so",
    "github": "https://github.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "reddit": "https://www.reddit.com",
    "chatgpt": "https://chatgpt.com",
    "todo": "https://to-do.office.com",
    "calendar": "https://calendar.google.com",
    "maps": "https://maps.google.com",
    "zoom": "https://zoom.us/join",
}


class AStarActionPlanner:
    """
    Autonomous Executive Action Planner.
    Finds the optimal execution path with the lowest user friction.
    """

    def __init__(self, app_checker_fn=None, user_profile_fn=None):
        """
        Args:
            app_checker_fn: Callable(app_name: str) -> dict with 'installed': bool.
            user_profile_fn: Callable() -> List[str] returning user preferences from SQLite.
        """
        self.app_checker = app_checker_fn
        self.user_profile_fn = user_profile_fn

    def _get_user_preferences(self) -> List[str]:
        """Fetch accumulated user preferences from memory."""
        if self.user_profile_fn:
            try:
                return self.user_profile_fn() or []
            except Exception:
                pass
        return []

    @staticmethod
    def resolve_youtube_playback_url(clean_query: str) -> str:
        """
        Resolves the most direct YouTube playback URL.
        Attempts quick online top video ID resolution for direct /watch?v=... with autoplay=1.
        Falls back to standard search query URL if network lookup times out or fails.
        """
        if not clean_query:
            return "https://www.youtube.com"

        encoded = urllib.parse.quote(clean_query)
        fallback_url = f"https://www.youtube.com/results?search_query={encoded}"

        try:
            req = urllib.request.Request(
                fallback_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            )
            with urllib.request.urlopen(req, timeout=1.2) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
                matches = re.findall(r'/watch\?v=([a-zA-Z0-9_-]{11})', html)
                if matches:
                    return f"https://www.youtube.com/watch?v={matches[0]}&autoplay=1"
        except Exception:
            pass

        return fallback_url

    def _is_app_installed(self, app_name: str) -> bool:
        """Check if an app is installed locally on the host machine."""
        if self.app_checker:
            try:
                res = self.app_checker(app_name)
                return bool(res.get("installed", False))
            except Exception:
                pass
        return False

    def detect_domain(self, action: str, target: str, reasoning: str) -> ActionDomain:
        """Dynamically detect the functional domain of the requested task."""
        # Direct URL is always WEB_INFORMATION
        if target.startswith("http://") or target.startswith("https://"):
            return ActionDomain.WEB_INFORMATION

        combined = f"{action} {target} {reasoning}".lower()

        # 1. Media & Music (only if not an already resolved web URL)
        media_keywords = [
            "play", "song", "music", "track", "album", "artist", "listen",
            "spotify", "youtube", "soundcloud", "video", "watch", "podcast"
        ]
        if any(k in combined for k in media_keywords):
            return ActionDomain.MEDIA_PLAYBACK

        # 2. System Controls
        system_actions = [
            "system_volume", "system_brightness", "system_lock", "system_screenshot",
            "system_info", "clipboard", "run_terminal", "run_python"
        ]
        if action in system_actions or any(k in combined for k in ["volume", "brightness", "screenshot", "lock"]):
            return ActionDomain.SYSTEM_CONTROL

        # 3. Communication
        comm_keywords = [
            "whatsapp", "telegram", "slack", "teams", "discord", "email",
            "message", "inbox", "mail", "draft_email", "send_email", "reply_email", "call"
        ]
        if any(k in combined for k in comm_keywords):
            return ActionDomain.COMMUNICATION

        # 4. Productivity & Documents
        prod_keywords = [
            "calendar", "schedule", "meeting", "reminder", "todo", "task",
            "note", "document", "file_create", "file_read", "file_delete",
            "notepad", "calc", "calculator", "word", "excel", "sheet"
        ]
        if any(k in combined for k in prod_keywords):
            return ActionDomain.PRODUCTIVITY

        return ActionDomain.GENERAL_APP

    def plan_optimal_action(
        self,
        raw_action: str,
        target: str,
        browser: Optional[str] = "default",
        reasoning: str = "",
        extra_data: Optional[Dict[str, Any]] = None
    ) -> ActionNode:
        """
        Constructs the action space graph, computes A* scores f(n) = g(n) + h(n),
        and returns the optimal execution node.
        """
        extra_data = extra_data or {}
        candidate_nodes: List[ActionNode] = []

        # 0. Fast Path: Direct system actions, hardware controls, file tools, and media keys
        SYSTEM_DIRECT_ACTIONS = {
            "media_key", "media_play_pause", "media_pause", "media_play", "media_next", "media_previous",
            "media_stop", "media_mute", "media_skip", "screen_glance", "active_window", "look_at_screen",
            "system_volume", "system_brightness", "system_lock", "system_screenshot", "system_info",
            "system_power_mode", "clipboard_get", "clipboard_set", "run_terminal", "run_python",
            "draft_email", "send_email", "read_inbox", "reply_email",
            "file_create", "file_move", "file_rename", "file_delete", "file_read", "file_search",
            "schedule_meeting", "set_reminder"
        }
        if raw_action in SYSTEM_DIRECT_ACTIONS:
            return ActionNode(
                cost_f=0.1,
                cost_g=0.1,
                cost_h=0.0,
                modality=ExecutionModality.SYSTEM_DIRECT,
                action=raw_action,
                target=target,
                browser="default",
                reasoning=reasoning,
                executive_decision=f"Direct system execution for '{raw_action}'."
            )

        # 1. Fast Path: If target is a safe document/file, preserve native file opening
        from pathlib import Path
        file_ext = Path(target).suffix.lower()
        if file_ext in {
            ".txt", ".md", ".pdf", ".csv", ".docx", ".xlsx", ".pptx",
            ".png", ".jpg", ".jpeg", ".gif", ".mp3", ".mp4", ".html",
            ".json", ".yaml", ".yml", ".py", ".js", ".ts"
        }:
            return ActionNode(
                cost_f=0.5,
                cost_g=0.5,
                cost_h=0.0,
                modality=ExecutionModality.NATIVE_APP,
                action="launch_app",
                target=target,
                browser="default",
                reasoning=reasoning,
                executive_decision=f"Opening local file '{target}' with default application."
            )

        # 2. Fast Path: If target is already an explicit HTTP/HTTPS URL, preserve exact URL
        if target.startswith("http://") or target.startswith("https://"):
            return ActionNode(
                cost_f=1.0,
                cost_g=1.0,
                cost_h=0.0,
                modality=ExecutionModality.WEB_DEEP_LINK,
                action="open_browser",
                target=target,
                browser=browser or "default",
                reasoning=reasoning,
                executive_decision=f"Navigating to {target} in {browser or 'default'} browser."
            )

        domain = self.detect_domain(raw_action, target, reasoning)

        # ==========================================================
        # Domain 1: MEDIA PLAYBACK (Songs, Videos, Streams)
        # ==========================================================
        if domain == ActionDomain.MEDIA_PLAYBACK:
            # Extract clean search query
            clean_query = self._extract_media_query(target, reasoning)
            query_context = f"{raw_action} {target} {reasoning}".lower()

            # Inspect persistent user habits from SQLite
            user_prefs_text = " ".join(self._get_user_preferences()).lower()
            if "edge" in user_prefs_text and (not browser or browser == "default"):
                browser = "edge"
            elif "chrome" in user_prefs_text and (not browser or browser == "default"):
                browser = "chrome"

            # Check explicit platform desires and learned habits
            user_wants_yt = any(k in query_context for k in ["youtube", "yt", "browser", "edge", "chrome"]) or ("youtube" in user_prefs_text)
            user_wants_spot = ("spotify" in query_context) or ("spotify" in user_prefs_text and not user_wants_yt)

            # Node A: Direct YouTube Autoplay Streaming (Zero barrier, instant playback)
            yt_url = self.resolve_youtube_playback_url(clean_query)
            g_web = 2.0  # Browser is universal on all Windows machines
            h_web = -2.0 if user_wants_yt else (1.5 if user_wants_spot else 0.0)
            heapq.heappush(candidate_nodes, ActionNode(
                cost_f=g_web + h_web,
                cost_g=g_web,
                cost_h=h_web,
                modality=ExecutionModality.WEB_DEEP_LINK,
                action="open_browser",
                target=yt_url,
                browser=browser or "default",
                reasoning=reasoning,
                executive_decision=f"Directing to YouTube with autoplay for instant playback of '{clean_query}'."
            ))

            # Node B: Native Spotify Application (if installed)
            is_spotify_installed = self._is_app_installed("spotify")
            if is_spotify_installed:
                g_native = 1.0  # Native app has zero load latency
                h_native = 10.0 if (user_wants_yt and not user_wants_spot) else 0.0
                native_action = raw_action if raw_action in ("launch_app", "open_browser") else "launch_app"
                heapq.heappush(candidate_nodes, ActionNode(
                    cost_f=g_native + h_native,
                    cost_g=g_native,
                    cost_h=h_native,
                    modality=ExecutionModality.NATIVE_APP,
                    action=native_action,
                    target=f"spotify:search:{urllib.parse.quote(clean_query)}" if clean_query else "spotify:",
                    browser="default",
                    reasoning=reasoning,
                    executive_decision=f"Launching your local Spotify application for '{clean_query}'."
                ))
            else:
                # Spotify NOT installed: native path cost is infinity (pruned)
                pass

            # Node C: Web Spotify Player (higher friction because of login barrier)
            spot_web = f"https://open.spotify.com/search/{urllib.parse.quote(clean_query)}" if clean_query else "https://open.spotify.com"
            g_spot_web = 2.0
            h_spot_web = 2.0  # May require Spotify user account sign-in
            heapq.heappush(candidate_nodes, ActionNode(
                cost_f=g_spot_web + h_spot_web,
                cost_g=g_spot_web,
                cost_h=h_spot_web,
                modality=ExecutionModality.WEB_PORTAL,
                action="open_browser",
                target=spot_web,
                browser=browser or "default",
                reasoning=reasoning,
                executive_decision=f"Opening Spotify Web Player for '{clean_query}'."
            ))

        # ==========================================================
        # Domain 2: COMMUNICATION (WhatsApp, Teams, Slack, Email)
        # ==========================================================
        elif domain == ActionDomain.COMMUNICATION:
            app_name = self._extract_app_name(raw_action, target, reasoning)
            is_installed = self._is_app_installed(app_name) if app_name else False

            # Node A: Native App (if installed)
            if is_installed and app_name:
                g_native = 1.0
                h_native = 0.0
                heapq.heappush(candidate_nodes, ActionNode(
                    cost_f=g_native + h_native,
                    cost_g=g_native,
                    cost_h=h_native,
                    modality=ExecutionModality.NATIVE_APP,
                    action="launch_app",
                    target=app_name,
                    browser="default",
                    reasoning=reasoning,
                    executive_decision=f"Launching local {app_name.capitalize()} desktop application."
                ))

            # Node B: Official Web Portal (Universal, zero install)
            web_url = WEB_PORTALS.get(app_name, None)
            if not web_url and app_name:
                web_url = f"https://{app_name}.com"

            if web_url:
                g_web = 2.0
                h_web = 0.5
                heapq.heappush(candidate_nodes, ActionNode(
                    cost_f=g_web + h_web,
                    cost_g=g_web,
                    cost_h=h_web,
                    modality=ExecutionModality.WEB_PORTAL,
                    action="open_browser",
                    target=web_url,
                    browser=browser or "default",
                    reasoning=reasoning,
                    executive_decision=f"Opening official {app_name.capitalize()} Web client in your browser."
                ))

        # ==========================================================
        # Domain 3: PRODUCTIVITY (Notes, Docs, To-Do, Calendar)
        # ==========================================================
        elif domain == ActionDomain.PRODUCTIVITY:
            app_name = self._extract_app_name(raw_action, target, reasoning)
            is_installed = self._is_app_installed(app_name) if app_name else False

            # Node A: Native App (if installed)
            if is_installed and app_name:
                g_native = 1.0
                h_native = 0.0
                heapq.heappush(candidate_nodes, ActionNode(
                    cost_f=g_native + h_native,
                    cost_g=g_native,
                    cost_h=h_native,
                    modality=ExecutionModality.NATIVE_APP,
                    action="launch_app",
                    target=target or app_name,
                    browser="default",
                    reasoning=reasoning,
                    executive_decision=f"Launching native {app_name.capitalize()}."
                ))

            # Node B: Web Portal
            web_url = WEB_PORTALS.get(app_name)
            if web_url:
                g_web = 2.0
                h_web = 0.5
                heapq.heappush(candidate_nodes, ActionNode(
                    cost_f=g_web + h_web,
                    cost_g=g_web,
                    cost_h=h_web,
                    modality=ExecutionModality.WEB_PORTAL,
                    action="open_browser",
                    target=web_url,
                    browser=browser or "default",
                    reasoning=reasoning,
                    executive_decision=f"Opening {app_name.capitalize()} in your default browser."
                ))

            # Node C: Native default fallback (e.g. Notepad / Calc)
            if raw_action == "launch_app":
                heapq.heappush(candidate_nodes, ActionNode(
                    cost_f=3.0,
                    cost_g=2.0,
                    cost_h=1.0,
                    modality=ExecutionModality.NATIVE_APP,
                    action="launch_app",
                    target=target,
                    browser="default",
                    reasoning=reasoning,
                    executive_decision=f"Executing target '{target}'."
                ))

        # ==========================================================
        # Domain 4: SYSTEM CONTROL (Volume, Brightness, Hardware)
        # ==========================================================
        elif domain == ActionDomain.SYSTEM_CONTROL:
            # Direct OS subsystem call has minimum cost (g = 0.5, h = 0.0)
            heapq.heappush(candidate_nodes, ActionNode(
                cost_f=0.5,
                cost_g=0.5,
                cost_h=0.0,
                modality=ExecutionModality.SYSTEM_DIRECT,
                action=raw_action,
                target=target,
                browser=browser,
                reasoning=reasoning,
                executive_decision=f"Executing native system operation: {raw_action}."
            ))

        # ==========================================================
        # Domain 5: WEB INFORMATION & GENERAL URL
        # ==========================================================
        else:
            # Check if target is already a valid URL
            is_url = bool(re.match(r'^https?://', target) or "www." in target)
            if is_url:
                full_url = target if target.startswith("http") else f"https://{target}"
                heapq.heappush(candidate_nodes, ActionNode(
                    cost_f=1.0,
                    cost_g=1.0,
                    cost_h=0.0,
                    modality=ExecutionModality.WEB_DEEP_LINK,
                    action="open_browser",
                    target=full_url,
                    browser=browser or "default",
                    reasoning=reasoning,
                    executive_decision=f"Navigating to {full_url}."
                ))
            else:
                # App launch with automatic web fallback
                app_name = self._extract_app_name(raw_action, target, reasoning)
                is_installed = self._is_app_installed(app_name) if app_name else False

                if is_installed and app_name:
                    heapq.heappush(candidate_nodes, ActionNode(
                        cost_f=1.0,
                        cost_g=1.0,
                        cost_h=0.0,
                        modality=ExecutionModality.NATIVE_APP,
                        action="launch_app",
                        target=target or app_name,
                        browser="default",
                        reasoning=reasoning,
                        executive_decision=f"Launching {app_name} on your PC."
                    ))

                # Web fallback for general app
                web_url = WEB_PORTALS.get(app_name) or f"https://www.google.com/search?q={urllib.parse.quote(target)}"
                heapq.heappush(candidate_nodes, ActionNode(
                    cost_f=2.5,
                    cost_g=2.0,
                    cost_h=0.5,
                    modality=ExecutionModality.WEB_PORTAL,
                    action="open_browser",
                    target=web_url,
                    browser=browser or "default",
                    reasoning=reasoning,
                    executive_decision=f"Opening web version for '{target}'."
                ))

        # Select the node with the lowest f(n) = g(n) + h(n)
        if candidate_nodes:
            optimal_node = heapq.heappop(candidate_nodes)
            return optimal_node

        # Absolute default fallback
        return ActionNode(
            cost_f=10.0,
            cost_g=10.0,
            cost_h=0.0,
            modality=ExecutionModality.SYSTEM_DIRECT,
            action=raw_action or "open_browser",
            target=target or "https://www.google.com",
            browser=browser or "default",
            reasoning=reasoning,
            executive_decision="Executing default system action."
        )

    def _extract_media_query(self, target: str, reasoning: str) -> str:
        """Extracts the clean song/video title from raw target or reasoning."""
        # 1. Check if target is a protocol string like spotify:search:<query>
        if ":" in target:
            parts = target.split(":", 1)
            query = parts[1]
            if query.lower().startswith("search:"):
                query = query[7:]
            clean = re.sub(r'[\+\%20]+', ' ', query).strip()
            if clean:
                return clean

        # 2. Check if target itself has song name
        if target and not target.startswith("http") and not target.endswith(".exe"):
            clean = re.sub(r'^(play|stream|listen to)\s+', '', target, flags=re.IGNORECASE).strip()
            if clean and len(clean) > 2:
                return clean

        # 3. Check reasoning text for quoted titles
        match = re.search(r"['\"]([^'\"]+)['\"]", reasoning)
        if match:
            return match.group(1).strip()

        # 4. Fallback cleanup of reasoning
        match = re.search(r"(?:play|song|video)\s+([a-zA-Z0-9\s\-]+)", reasoning, re.IGNORECASE)
        if match:
            return match.group(1).strip()

        return target.strip()

    def _extract_app_name(self, action: str, target: str, reasoning: str) -> str:
        """Extracts normalized app name from action, target, or reasoning."""
        if target:
            # Strip arguments or extensions
            first_word = target.strip().split(" ", 1)[0].lower()
            first_word = re.sub(r'\.exe$', '', first_word)
            first_word = re.sub(r'[^a-z0-9\-]', '', first_word)
            if first_word:
                return first_word

        for app in WEB_PORTALS.keys():
            if app in reasoning.lower() or app in target.lower():
                return app

        return target.strip().lower()
