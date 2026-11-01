import pytest
from orchestra.tools.action_planner import AStarActionPlanner, ActionDomain, ExecutionModality

def test_music_playback_astar_routing_missing_app():
    """When native desktop app (Spotify) is missing, A* must route directly to YouTube browser."""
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

def test_screen_glance_execution():
    """Verify screen_glance captures window details cleanly."""
    from orchestra.tools.system_executor import execute_system_command
    res = execute_system_command({
        "action": "screen_glance",
        "reasoning": "inspect current window"
    })
    assert res.get("success") is True
    assert res.get("action") == "screen_glance"
    assert "window" in res
