"""
OrchestraAI — Modular Desktop UI Package
"""

from .character_stage import CharacterStageWidget, RobotWidget, COLORS
from .character_switcher import (
    CharacterSelectWorker,
    CharacterCustomizeDialog,
    CharacterSwitcherPopup,
)
from .chat_popup import ChatBubblePopup, HoldToTalkButton
from .desktop_canvas_overlay import DesktopCanvasOverlay, GuideCaptionPill, ClearAllPill, detect_closed_loop
from .dialogs import (
    AppFallbackWizard,
    ReviewDialog,
    SettingsDialog,
    WingetInstallWorker,
    parse_edited_fields,
)
from .dpi_utils import (
    API_BASE,
    clamp_to_available_geometry,
    get_screen_dpr,
    get_screen_for_point,
    get_virtual_desktop_geometry,
    logical_rect_to_physical,
    physical_rect_to_logical,
)
from .floating_widget import ChatWorker, DarkiFloatingWidget
from .guide_runner import GuideRunner
from .overlay_manager import FloatingGenerativeOverlay, FloatingOverlayManager, ParameterGraphCanvas
from .setup_wizard import SetupWizardDialog
from .speech_callout import SpeechCalloutBubble
from .sse_client import BackendEventListener

__all__ = [
    "API_BASE",
    "COLORS",
    "CharacterStageWidget",
    "RobotWidget",
    "CharacterSelectWorker",
    "CharacterCustomizeDialog",
    "CharacterSwitcherPopup",
    "ChatBubblePopup",
    "HoldToTalkButton",
    "parse_edited_fields",
    "WingetInstallWorker",
    "AppFallbackWizard",
    "ReviewDialog",
    "SettingsDialog",
    "SetupWizardDialog",
    "get_screen_for_point",
    "get_virtual_desktop_geometry",
    "get_screen_dpr",
    "logical_rect_to_physical",
    "physical_rect_to_logical",
    "clamp_to_available_geometry",
    "ChatWorker",
    "DarkiFloatingWidget",
    "FloatingGenerativeOverlay",
    "FloatingOverlayManager",
    "ParameterGraphCanvas",
    "SpeechCalloutBubble",
    "BackendEventListener",
]
