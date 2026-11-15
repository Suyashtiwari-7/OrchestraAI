"""A* Action Path Planner evaluating execution modalities via f(n) = g(n) + h(n)."""

import gzip
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Dict, Any, List, Optional

from .system_executor import SAFE_FILE_EXTENSIONS


class ActionDomain(Enum):
    MEDIA_PLAYBACK = "media_playback"
    COMMUNICATION = "communication"
    PRODUCTIVITY = "productivity"
    SYSTEM_CONTROL = "system_control"
    WEB_INFORMATION = "web_information"
    GENERAL_APP = "general_app"


class ExecutionModality(Enum):
    NATIVE_APP = "native_app"
    WEB_DEEP_LINK = "web_deep_link"
    WEB_PORTAL = "web_portal"
    SYSTEM_DIRECT = "system_direct"
    WEB_SEARCH_FALLBACK = "web_search"
    USER_INTERRUPTION = "user_interruption"


@dataclass(order=True)
class ActionNode:
    cost_f: float
    cost_g: float = field(compare=False)
    cost_h: float = field(compare=False)
    modality: ExecutionModality = field(compare=False)
    action: str = field(compare=False)
    target: str = field(compare=False)
    browser: Optional[str] = field(default="default", compare=False)
    reasoning: str = field(default="", compare=False)
    executive_decision: str = field(default="", compare=False)
    params: Dict[str, Any] = field(default_factory=dict, compare=False)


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

_SYSTEM_DIRECT_ACTIONS = {
    "media_key", "media_play_pause", "media_pause", "media_play", "media_next", "media_previous",
    "media_stop", "media_mute", "media_skip", "screen_glance", "active_window", "look_at_screen",
    "system_volume", "system_brightness", "system_lock", "system_screenshot", "system_info",
    "system_power_mode", "clipboard_get", "clipboard_set", "run_terminal", "run_python",
    "draft_email", "send_email", "read_inbox", "reply_email",
    "file_create", "file_move", "file_rename", "file_delete", "file_read", "file_search",
    "schedule_meeting", "calendar_schedule", "set_reminder", "install_app", "search_app", "phone_call",
    "open_app_and_type", "gui_type", "gui_hotkey", "gui_focus", "gui_key", "gui_click", "gui_uia_click",
    "screenshot_vision", "sequence",
}

_SYSTEM_ACTIONS = {
    "system_volume", "system_brightness", "system_lock", "system_screenshot",
    "system_info", "clipboard", "run_terminal", "run_python",
}

_YT_VIDEO_ID_RE = re.compile(r"(?:watch\?v=|youtu\.be/)([a-zA-Z0-9_-]{11})")
_YT_TRAILING_QUALIFIERS_RE = re.compile(
    r"\s+\b(?:on|in|using|via|with)\s+(?:youtube|spotify|soundcloud|brave|chrome|edge|"
    r"(?:private|incognito|tor)\s*(?:window|tab|browser)?)\b(?:\s+(?:window|tab|browser))*\s*$",
    re.IGNORECASE,
)


def _is_youtube_search_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
        host = parsed.netloc.lower()
        return ("youtube.com" in host or "youtu.be" in host) and (
            parsed.path.rstrip("/") == "/results" or "search_query=" in parsed.query
        )
    except Exception:
        return False


def _resolve_youtube_via_duckduckgo(clean_query: str) -> Optional[str]:
    try:
        from .web_search import search_duckduckgo
        results = search_duckduckgo(f"site:youtube.com/watch {clean_query}", num_results=5)
        for item in results or ():
            url = item.get("url", "") if isinstance(item, dict) else ""
            if m := _YT_VIDEO_ID_RE.search(url):
                return m.group(1)
    except Exception:
        pass
    return None


class AStarActionPlanner:
    def __init__(self, app_checker_fn=None, user_profile_fn=None):
        self.app_checker = app_checker_fn
        self.user_profile_fn = user_profile_fn

    def _get_user_preferences(self) -> List[str]:
        if self.user_profile_fn:
            try:
                return self.user_profile_fn() or []
            except Exception:
                pass
        return []

    @staticmethod
    def resolve_youtube_playback_url(clean_query: str) -> str:
        query = re.sub(r"\s+", " ", (clean_query or "").strip())
        if not query:
            return "https://www.youtube.com"
        fallback_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}"
        try:
            req = urllib.request.Request(
                fallback_url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                    "Accept-Language": "en-US,en;q=0.9",
                    "Accept-Encoding": "identity",
                    "Cookie": "CONSENT=YES+cb.20210328-17-p0.en+FX+999; SOCS=CAESEwgDEgk0ODE3Nzk3MjQaAmVuIAEaBgiA_LyaBg",
                },
            )
            with urllib.request.urlopen(req, timeout=4.5) as resp:
                raw_bytes = resp.read()
                if (resp.headers.get("Content-Encoding") or "").lower() == "gzip":
                    raw_bytes = gzip.decompress(raw_bytes)
                html = raw_bytes.decode("utf-8", errors="ignore")
                for pattern in (
                    r'"videoRenderer"\s*:\s*\{\s*"videoId"\s*:\s*"([a-zA-Z0-9_-]{11})"',
                    r"/watch\?v=([a-zA-Z0-9_-]{11})",
                    r'"videoId"\s*:\s*"([a-zA-Z0-9_-]{11})"',
                ):
                    if match := re.search(pattern, html):
                        return f"https://www.youtube.com/watch?v={match.group(1)}&autoplay=1"
        except Exception:
            pass

        if ddg_vid := _resolve_youtube_via_duckduckgo(query):
            return f"https://www.youtube.com/watch?v={ddg_vid}&autoplay=1"
        return fallback_url

    def _is_app_installed(self, app_name: str) -> bool:
        if self.app_checker:
            try:
                return bool(self.app_checker(app_name).get("installed", False))
            except Exception:
                pass
        return False

    @staticmethod
    def _node(
        g: float,
        h: float,
        modality: ExecutionModality,
        action: str,
        target: str,
        browser: Optional[str],
        reasoning: str,
        decision: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> ActionNode:
        return ActionNode(
            cost_f=g + h,
            cost_g=g,
            cost_h=h,
            modality=modality,
            action=action,
            target=target,
            browser=browser,
            reasoning=reasoning,
            executive_decision=decision,
            params=dict(params or {}),
        )

    def detect_domain(self, action: str, target: str, reasoning: str) -> ActionDomain:
        if target.startswith(("http://", "https://")) and not _is_youtube_search_url(target):
            return ActionDomain.WEB_INFORMATION
        combined = f"{action} {target} {reasoning}".lower()
        target_head = (target or "").strip().split(" ", 1)[0].lower().removesuffix(".exe")
        if target_head in ("brave", "chrome", "edge", "tor", "notepad", "calc", "calculator", "winword", "excel", "code"):
            return ActionDomain.PRODUCTIVITY if target_head in ("notepad", "calc", "calculator", "winword", "excel", "code") else ActionDomain.GENERAL_APP
        if any(k in combined for k in ("play", "song", "music", "track", "album", "artist", "listen", "spotify", "youtube", "soundcloud", "video", "watch", "podcast")):
            return ActionDomain.MEDIA_PLAYBACK
        if action in _SYSTEM_ACTIONS or any(k in combined for k in ("volume", "brightness", "screenshot", "lock")):
            return ActionDomain.SYSTEM_CONTROL
        if any(k in combined for k in ("whatsapp", "telegram", "slack", "teams", "discord", "email", "inbox", "mail", "draft_email", "send_email", "reply_email", "call")) or re.search(r"\bmessage\b", combined):
            return ActionDomain.COMMUNICATION
        if any(k in combined for k in ("calendar", "schedule", "meeting", "reminder", "todo", "task", "note", "document", "file_create", "file_read", "file_delete", "notepad", "calc", "calculator", "word", "excel", "sheet")):
            return ActionDomain.PRODUCTIVITY
        return ActionDomain.GENERAL_APP

    def _add_app_or_web_candidates(
        self, candidates: List[ActionNode], raw_action: str, target: str, browser: Optional[str], reasoning: str, *,
        allow_guess_domain: bool = False, allow_default_launch: bool = False,
        use_target_for_native: bool = False, web_h: float = 0.5, web_fallback_search: bool = False,
        extra_data: Optional[Dict[str, Any]] = None,
    ) -> None:
        app_name = self._extract_app_name(raw_action, target, reasoning)
        is_browser_or_tor = app_name in ("brave", "chrome", "edge") or (
            app_name in ("tor", "tor-browser", "torbrowser") and self._is_app_installed("brave")
        )
        if app_name and (self._is_app_installed(app_name) or (raw_action == "launch_app" and is_browser_or_tor)):
            keep_full_target = use_target_for_native or (" " in (target or "").strip())
            native_target = (target or app_name) if keep_full_target else app_name
            candidates.append(self._node(1.0, 0.0, ExecutionModality.NATIVE_APP, "launch_app", native_target, browser or "default", reasoning, f"Launching local {app_name.capitalize()} application.", params=extra_data))

        web_url = WEB_PORTALS.get(app_name)
        if not web_url and allow_guess_domain and app_name:
            web_url = f"https://{app_name}.com"
        elif not web_url and web_fallback_search and (target or "").strip():
            web_url = f"https://www.google.com/search?q={urllib.parse.quote(target)}"

        if web_url:
            candidates.append(self._node(2.0, web_h, ExecutionModality.WEB_PORTAL, "open_browser", web_url, browser or "default", reasoning, f"Opening web client for '{app_name or target}' in your browser.", params=extra_data))
        if allow_default_launch and raw_action == "launch_app":
            candidates.append(self._node(2.0, 1.0, ExecutionModality.NATIVE_APP, "launch_app", target, browser or "default", reasoning, f"Executing target '{target}'.", params=extra_data))

    def _plan_media_candidates(
        self,
        raw_action: str,
        target: str,
        browser: Optional[str],
        reasoning: str,
        extra_data: Optional[Dict[str, Any]] = None,
    ) -> List[ActionNode]:
        clean_query = self._extract_media_query(target, reasoning)
        data = extra_data or {}
        platform = str(data.get("platform") or "").lower().strip()
        ctx = f"{raw_action} {platform} {target} {reasoning}".lower()
        prefs_list = [p.lower() for p in self._get_user_preferences()]
        prefs_text = " ".join(prefs_list)

        if not browser or browser == "default":
            # Only infer browser preference from explicit "prefer(s) <browser>" preferences, not "is installed" facts
            browser = next(
                (
                    b
                    for b in ("brave", "edge", "chrome")
                    if any(("prefer" in p and b in p) for p in prefs_list)
                ),
                browser,
            )

        wants_yt = (
            raw_action == "play_media" and platform != "spotify"
        ) or any(k in ctx for k in ("youtube", "yt", "browser", "brave", "edge", "chrome")) or (
            "youtube" in prefs_text and platform != "spotify"
        )
        wants_spot = (platform == "spotify" or "spotify" in ctx) or ("spotify" in prefs_text and not wants_yt)
        h_web = -2.0 if wants_yt else (1.5 if wants_spot else 0.0)
        br = browser or "default"

        yt_url = self.resolve_youtube_playback_url(clean_query)
        yt_action = "play_media" if raw_action == "play_media" else "open_browser"
        nodes = [
            self._node(
                2.0,
                h_web,
                ExecutionModality.WEB_DEEP_LINK,
                yt_action,
                yt_url,
                br,
                reasoning,
                f"Directing to YouTube with autoplay for instant playback of '{clean_query}'.",
                params=data,
            )
        ]
        if self._is_app_installed("spotify"):
            h_nat = 10.0 if (wants_yt and not wants_spot) else 0.0
            nat_act = raw_action if raw_action in ("launch_app", "open_browser") else "launch_app"
            nat_tgt = f"spotify:search:{urllib.parse.quote(clean_query)}" if clean_query else "spotify:"
            nodes.append(self._node(1.0, h_nat, ExecutionModality.NATIVE_APP, nat_act, nat_tgt, "default", reasoning, f"Launching your local Spotify application for '{clean_query}'.", params=data))
        spot_web = f"https://open.spotify.com/search/{urllib.parse.quote(clean_query)}" if clean_query else "https://open.spotify.com"
        nodes.append(self._node(2.0, 2.0, ExecutionModality.WEB_PORTAL, "open_browser", spot_web, br, reasoning, f"Opening Spotify Web Player for '{clean_query}'.", params=data))
        return nodes

    def plan_optimal_action(self, raw_action: str, target: str, browser: Optional[str] = "default", reasoning: str = "", extra_data: Optional[Dict[str, Any]] = None) -> ActionNode:
        data = extra_data or {}
        if raw_action in _SYSTEM_DIRECT_ACTIONS:
            return self._node(0.1, 0.0, ExecutionModality.SYSTEM_DIRECT, raw_action, target, browser or "default", reasoning, f"Direct system execution for '{raw_action}'.", params=data)

        if target.startswith(("http://", "https://")):
            if _is_youtube_search_url(target) and (
                raw_action == "play_media"
                or any(k in reasoning.lower() for k in ("play", "listen", "song", "music", "track", "video", "watch"))
            ):
                candidates = self._plan_media_candidates(raw_action, target, browser, reasoning, extra_data=data)
                if candidates:
                    return min(candidates, key=lambda n: n.cost_f)
            return self._node(1.0, 0.0, ExecutionModality.WEB_DEEP_LINK, "open_browser", target, browser or "default", reasoning, f"Navigating to {target} in {browser or 'default'} browser.", params=data)

        if raw_action == "open_browser" and (
            not target
            or target.startswith("-")
            or target.lower() in ("incognito", "private", "inprivate", "tor", "guest", "new_window", "new_tab", "blank")
            or data.get("mode")
            or data.get("args")
        ):
            return self._node(1.0, 0.0, ExecutionModality.WEB_DEEP_LINK, "open_browser", target, browser or "default", reasoning, f"Opening {browser or 'default'} browser window.", params=data)

        if target and Path(target.split(" ", 1)[0]).suffix.lower() in SAFE_FILE_EXTENSIONS and not target.startswith("-"):
            return self._node(0.5, 0.0, ExecutionModality.NATIVE_APP, "launch_app", target, "default", reasoning, f"Opening local file '{target}' with default application.", params=data)

        if raw_action == "play_media":
            candidates = self._plan_media_candidates(raw_action, target, browser, reasoning, extra_data=data)
            if candidates:
                return min(candidates, key=lambda n: n.cost_f)

        domain = self.detect_domain(raw_action, target, reasoning)
        candidates: List[ActionNode] = []
        if domain == ActionDomain.MEDIA_PLAYBACK:
            candidates = self._plan_media_candidates(raw_action, target, browser, reasoning, extra_data=data)
        elif domain == ActionDomain.COMMUNICATION:
            self._add_app_or_web_candidates(candidates, raw_action, target, browser, reasoning, allow_guess_domain=True, extra_data=data)
        elif domain == ActionDomain.PRODUCTIVITY:
            self._add_app_or_web_candidates(candidates, raw_action, target, browser, reasoning, use_target_for_native=True, allow_default_launch=True, extra_data=data)
        elif domain == ActionDomain.SYSTEM_CONTROL:
            candidates.append(self._node(0.5, 0.0, ExecutionModality.SYSTEM_DIRECT, raw_action, target, browser, reasoning, f"Executing native system operation: {raw_action}.", params=data))
        elif re.match(r"^https?://", target) or "www." in target:
            full_url = target if target.startswith("http") else f"https://{target}"
            candidates.append(self._node(1.0, 0.0, ExecutionModality.WEB_DEEP_LINK, "open_browser", full_url, browser or "default", reasoning, f"Navigating to {full_url}.", params=data))
        else:
            self._add_app_or_web_candidates(candidates, raw_action, target, browser, reasoning, use_target_for_native=True, web_fallback_search=True, extra_data=data)

        if candidates:
            return min(candidates, key=lambda n: n.cost_f)
        return self._node(10.0, 0.0, ExecutionModality.SYSTEM_DIRECT, raw_action or "open_browser", target or "https://www.google.com", browser or "default", reasoning, "Executing default system action.", params=data)

    def _extract_media_query(self, target: str, reasoning: str) -> str:
        if target.startswith(("http://", "https://")):
            try:
                parsed = urllib.parse.urlparse(target)
                qs = urllib.parse.parse_qs(parsed.query)
                for key in ("search_query", "q", "query"):
                    if qs.get(key):
                        q = qs[key][0].strip()
                        return _YT_TRAILING_QUALIFIERS_RE.sub("", q).strip()
            except Exception:
                pass
        if ":" in target and not target.startswith(("http://", "https://")):
            q = target.split(":", 1)[1]
            q = urllib.parse.unquote_plus(q[7:] if q.lower().startswith("search:") else q).strip()
            if q:
                return _YT_TRAILING_QUALIFIERS_RE.sub("", q).strip()
        if target and not target.startswith("http") and not target.endswith(".exe"):
            clean = re.sub(r"^(?:play|stream|listen to)\s+", "", target, flags=re.IGNORECASE).strip()
            clean = _YT_TRAILING_QUALIFIERS_RE.sub("", clean).strip()
            if len(clean) >= 2:
                return clean
        for pattern in (r"['\"]([^'\"]+)['\"]", r"(?:play|song|video)\s+([a-zA-Z0-9\s\-]+)"):
            if match := re.search(pattern, reasoning, re.IGNORECASE):
                return _YT_TRAILING_QUALIFIERS_RE.sub("", match.group(1).strip()).strip()
        return target.strip()

    def _extract_app_name(self, action: str, target: str, reasoning: str) -> str:
        if target:
            word = re.sub(r"[^a-z0-9\-]", "", re.sub(r"\.exe$", "", target.strip().split(" ", 1)[0].lower()))
            if word:
                return word
        return next((app for app in WEB_PORTALS if app in reasoning.lower() or app in target.lower()), target.strip().lower())
