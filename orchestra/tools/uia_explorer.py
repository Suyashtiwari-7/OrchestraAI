"""Windows UI Automation (UIA) element enumeration helper."""

import logging
from typing import List, Dict, Any

try:
    from pywinauto import Desktop
except ImportError:
    Desktop = None

logger = logging.getLogger("orchestra.uia_explorer")

_INTERACTIVE_TYPES = {
    "ButtonControl", "EditControl", "MenuItemControl", "ListItemControl",
    "CheckBoxControl", "RadioButtonControl", "HyperlinkControl", "TabItemControl", "DocumentControl",
}


def get_clickable_elements(window_title: str) -> List[Dict[str, Any]]:
    if not Desktop:
        logger.error("pywinauto is not installed. UIA is unavailable.")
        return []
    try:
        desktop = Desktop(backend="uia")
        windows = desktop.windows(title_re=f".*{window_title}.*", visible_only=True) or desktop.windows(title=window_title, visible_only=True)
        if not windows:
            logger.warning(f"No visible window found matching title: '{window_title}'")
            return []

        target = windows[0]
        logger.info(f"UIA Explorer: Scanning window '{target.window_text()}'")
        elements = []
        for desc in target.descendants():
            try:
                ctrl_type = desc.element_info.control_type
                if ctrl_type not in _INTERACTIVE_TYPES:
                    continue
                name = desc.window_text() or desc.element_info.name
                if not name:
                    continue
                r = desc.rectangle()
                elements.append({
                    "name": name.strip(),
                    "type": ctrl_type.replace("Control", ""),
                    "rect": {
                        "left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom,
                        "center_x": r.left + (r.right - r.left) // 2,
                        "center_y": r.top + (r.bottom - r.top) // 2,
                    },
                })
            except Exception:
                continue
        return elements
    except Exception as e:
        logger.error(f"UIA Explorer encountered an error: {e}")
        return []
