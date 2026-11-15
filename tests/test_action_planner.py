import gzip
import io
import urllib.error
from unittest.mock import patch

import pytest
from orchestra.tools.action_planner import AStarActionPlanner, ActionDomain, ExecutionModality


def test_music_playback_astar_routing_missing_app(monkeypatch):
    """When native desktop app (Spotify) is missing, A* must route directly to YouTube browser."""
    monkeypatch.setattr(
        AStarActionPlanner,
        "resolve_youtube_playback_url",
        staticmethod(lambda q: "https://www.youtube.com/results?search_query=shape%20of%20you"),
    )
    planner = AStarActionPlanner(app_checker_fn=lambda name: {"installed": False})

    plan = planner.plan_optimal_action(
        raw_action="launch_app",
        target="spotify:search:shape%20of%20you",
        reasoning="play Shape of You"
    )

    assert plan is not None
    assert plan.modality == ExecutionModality.WEB_DEEP_LINK
    assert plan.action == "open_browser"
    assert "youtube.com" in plan.target
    assert "shape" in plan.target.lower()
    assert plan.cost_f < 5.0

def test_music_playback_astar_routing_installed_app():
    """When native desktop app is present, A* picks native execution for zero extra browser tabs."""
    planner = AStarActionPlanner(app_checker_fn=lambda name: {"installed": True})
    
    plan = planner.plan_optimal_action(
        raw_action="launch_app",
        target="spotify:search:shape%20of%20you",
        reasoning="play Shape of You"
    )
    
    assert plan is not None
    assert plan.modality == ExecutionModality.NATIVE_APP
    assert plan.action == "launch_app"
    assert "spotify" in plan.target

def test_communication_whatsapp_routing_fallback():
    """WhatsApp message should fall back to Web WhatsApp if desktop app is not installed."""
    planner = AStarActionPlanner(app_checker_fn=lambda name: {"installed": False})
    
    plan = planner.plan_optimal_action(
        raw_action="launch_app",
        target="whatsapp",
        reasoning="open whatsapp to message"
    )
    
    assert plan is not None
    assert plan.modality == ExecutionModality.WEB_PORTAL
    assert plan.action == "open_browser"
    assert "web.whatsapp.com" in plan.target

def test_direct_url_preservation():
    """Direct web URLs should have minimal cost and be preserved immediately."""
    planner = AStarActionPlanner()
    plan = planner.plan_optimal_action(
        raw_action="open_browser",
        target="https://github.com/trending"
    )
    assert plan.modality == ExecutionModality.WEB_DEEP_LINK
    assert plan.target == "https://github.com/trending"
    assert plan.cost_f == 1.0

def test_explicit_browser_preference():
    """If user explicitly asks for YouTube or browser in reasoning, planner routes to browser even if app is installed."""
    planner = AStarActionPlanner(app_checker_fn=lambda name: {"installed": True})
    
    plan = planner.plan_optimal_action(
        raw_action="launch_app",
        target="spotify:search:shape%20of%20you",
        reasoning="play shape of you on youtube browser"
    )
    assert plan.modality == ExecutionModality.WEB_DEEP_LINK
    assert plan.action == "open_browser"
    assert "youtube.com" in plan.target

def test_user_profile_habit_preference_tunes_astar():
    """Learned habits in user profile memory dynamically lower A* heuristic costs."""
    # Even if spotify is installed, if user profile has "User prefers youtube for media" and "User prefers edge as browser"
    planner = AStarActionPlanner(
        app_checker_fn=lambda name: {"installed": True},
        user_profile_fn=lambda: ["User prefers youtube for media", "User prefers edge as browser"]
    )
    plan = planner.plan_optimal_action(
        raw_action="launch_app",
        target="spotify:search:shape%20of%20you",
        reasoning="play Shape of You"
    )
    assert plan.modality == ExecutionModality.WEB_DEEP_LINK
    assert plan.browser == "edge"
    assert "youtube.com" in plan.target

def test_media_key_system_execution():
    """Verify media_key action executes cleanly."""
    from orchestra.tools.system_executor import execute_system_command
    res = execute_system_command({
        "action": "media_key",
        "key": "play_pause",
        "reasoning": "pause background playback"
    })
    assert res.get("success") is True
    assert res.get("action") == "media_key"
    assert res.get("key") == "play_pause"

def test_screen_glance_execution(tmp_path, monkeypatch):
    """Verify screen_glance captures window details cleanly without cluttering output/images."""
    from orchestra.config import settings
    from orchestra.tools.system_executor import execute_system_command

    monkeypatch.setattr(settings, "output_images_dir", tmp_path)
    res = execute_system_command({
        "action": "screen_glance",
        "reasoning": "inspect current window"
    })
    assert res.get("success") is True
    assert res.get("action") == "screen_glance"
    assert "window" in res


class _FakeHTTPResponse(io.BytesIO):
    def __init__(self, body: bytes, headers: dict | None = None):
        super().__init__(body)
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_resolve_youtube_playback_url_extracts_gzip_video_id():
    payload = gzip.compress(
        b'<html><script>var ytInitialData = {"videoRenderer":{"videoId":"JGwWNGJdvx8"}};</script></html>'
    )
    with patch(
        "orchestra.tools.action_planner.urllib.request.urlopen",
        return_value=_FakeHTTPResponse(payload, {"Content-Encoding": "gzip"}),
    ):
        url = AStarActionPlanner.resolve_youtube_playback_url("shape of you")
    assert url == "https://www.youtube.com/watch?v=JGwWNGJdvx8&autoplay=1"


def test_resolve_youtube_duckduckgo_fallback_uses_num_results():
    with patch(
        "orchestra.tools.action_planner.urllib.request.urlopen",
        side_effect=urllib.error.URLError("offline"),
    ), patch(
        "orchestra.tools.web_search.search_duckduckgo",
        return_value=[{"title": "Ed Sheeran - Shape of You", "url": "https://www.youtube.com/watch?v=JGwWNGJdvx8"}],
    ) as mock_ddg:
        url = AStarActionPlanner.resolve_youtube_playback_url("shape of you")

    assert url == "https://www.youtube.com/watch?v=JGwWNGJdvx8&autoplay=1"
    mock_ddg.assert_called_once_with("site:youtube.com/watch shape of you", num_results=5)


def test_youtube_search_url_intercepted_for_playback_and_preserves_browser_mode(monkeypatch):
    monkeypatch.setattr(
        AStarActionPlanner,
        "resolve_youtube_playback_url",
        staticmethod(lambda q: f"https://www.youtube.com/watch?v=JGwWNGJdvx8&autoplay=1"),
    )
    planner = AStarActionPlanner(app_checker_fn=lambda name: {"installed": False})

    play_plan = planner.plan_optimal_action(
        raw_action="open_browser",
        target="https://www.youtube.com/results?search_query=shape%20of%20you",
        browser="brave",
        reasoning="Playing Shape of You on YouTube",
        extra_data={"mode": "incognito"},
    )
    assert play_plan.target == "https://www.youtube.com/watch?v=JGwWNGJdvx8&autoplay=1"
    assert play_plan.browser == "brave"
    assert play_plan.params.get("mode") == "incognito"

    browse_plan = planner.plan_optimal_action(
        raw_action="open_browser",
        target="https://www.youtube.com/results?search_query=shape%20of%20you",
        browser="brave",
        reasoning="Show search results page",
    )
    assert browse_plan.action == "open_browser"
    assert browse_plan.target == "https://www.youtube.com/results?search_query=shape%20of%20you"


def test_media_query_cleanup_and_installed_fact_vs_preference(monkeypatch):
    monkeypatch.setattr(
        AStarActionPlanner,
        "resolve_youtube_playback_url",
        staticmethod(lambda q: f"https://www.youtube.com/results?search_query={q}"),
    )
    planner = AStarActionPlanner(
        app_checker_fn=lambda name: {"installed": False},
        user_profile_fn=lambda: [
            "Edge browser is installed on this machine.",
            "User prefers brave as browser",
        ],
    )
    assert planner._extract_media_query("play shap of you in brave", "play song") == "shap of you"
    assert planner._extract_media_query("spotify:search:2002%20anne%20marie", "play 2002") == "2002 anne marie"

    plan = planner.plan_optimal_action(
        raw_action="play_media",
        target="shape of you on youtube",
        reasoning="play shape of you",
    )
    assert plan.action == "play_media"
    assert plan.browser == "brave"

    planner_no_pref = AStarActionPlanner(
        app_checker_fn=lambda name: {"installed": False},
        user_profile_fn=lambda: ["Edge browser is installed on this machine."],
    )
    plan2 = planner_no_pref.plan_optimal_action(raw_action="play_media", target="shape of you", reasoning="play")
    assert plan2.browser == "default"


def test_direct_gui_and_native_browser_planning():
    planner = AStarActionPlanner(app_checker_fn=lambda name: {"installed": False})

    gui_plan = planner.plan_optimal_action(
        raw_action="open_app_and_type",
        target="notepad",
        reasoning="Type greeting in Notepad",
        extra_data={"file_content": "im good", "window": "Notepad"},
    )
    assert gui_plan.modality == ExecutionModality.SYSTEM_DIRECT
    assert gui_plan.action == "open_app_and_type"
    assert gui_plan.params["file_content"] == "im good"

    brave_plan = planner.plan_optimal_action(
        raw_action="launch_app",
        target="brave",
        reasoning="Open Brave window",
    )
    assert brave_plan.modality == ExecutionModality.NATIVE_APP
    assert brave_plan.action == "launch_app"
    assert brave_plan.target == "brave"
