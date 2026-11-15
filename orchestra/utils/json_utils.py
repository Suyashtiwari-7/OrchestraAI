import json
import logging
from typing import Optional

logger = logging.getLogger("orchestra.utils.json_utils")

_VALID_ESCAPES = frozenset(('"', '\\', '/', 'b', 'f', 'n', 'r', 't'))
_HEX = frozenset("0123456789abcdefABCDEF")


def _find_json_block(text: str) -> Optional[str]:
    start = text.find("{")
    if start == -1:
        return None
    depth, in_str, esc = 0, False, False
    for idx in range(start, len(text)):
        ch = text[idx]
        if esc:
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == '"':
            in_str = not in_str
        elif not in_str:
            depth += (ch == "{") - (ch == "}")
            if depth == 0:
                return text[start:idx + 1]
    return None


def _repair_json_strings(raw: str) -> str:
    out, in_str, i, n = [], False, 0, len(raw)
    while i < n:
        ch = raw[i]
        if not in_str or ch == '"':
            if ch == '"':
                in_str = not in_str
            out.append(ch)
            i += 1
        elif ch == "\\":
            nxt = raw[i + 1] if i + 1 < n else ""
            if nxt in _VALID_ESCAPES:
                out.extend(("\\", nxt))
                i += 2
            elif nxt == "u" and i + 5 < n and all(c in _HEX for c in raw[i + 2:i + 6]):
                out.append(raw[i:i + 6])
                i += 6
            else:
                out.append("\\\\")
                i += 1
        else:
            out.append("\\n" if ch in ("\n", "\r") else ch)
            i += 1
    return "".join(out)


def extract_json(response: str) -> dict:
    """Robustly extract and parse the first balanced JSON object from a text response."""
    try:
        json_str = _find_json_block(response)
        if not json_str:
            raise ValueError("No JSON found in response")
        try:
            return json.loads(json_str)
        except json.JSONDecodeError:
            return json.loads(_repair_json_strings(json_str))
    except Exception as e:
        logger.error(f"Failed to extract JSON: {e}")
        raise ValueError(f"Failed to extract JSON: {e}")
