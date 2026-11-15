"""
OrchestraAI — Generative UI Protocol, Tool Schema & Stream Interceptor
======================================================================
Defines the `render_widget` LLM tool schema, compact system directives,
payload normalization, and incremental `GenerativeStreamParser` that splits
natural prose (for chat/voice TTS) from structured `render_widget` JSON calls.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

WIDGET_TYPES: Tuple[str, ...] = (
    "reference_card",
    "text_box",
    "timeline",
    "parameter_graph",
    "image_card",
    "guide_checklist",
)

RENDER_WIDGET_TOOL: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "render_widget",
        "description": (
            "Render a stepped Cyber-HUD overlay over the workspace when structured "
            "visual information is clearer than plain chat text. Use reference_card for specs/entity facts, "
            "text_box for focused notes/drafts/code, timeline for chronological steps/roadmaps, "
            "parameter_graph for smooth spline charts, telemetry, analytics, and KPI tiles, "
            "image_card for Bayer 4x4 dithered diagrams/screenshots, or guide_checklist for multi-step task progress."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "enum": list(WIDGET_TYPES),
                    "description": "Component type in the dynamic UI registry.",
                },
                "title": {
                    "type": "string",
                    "description": "Short widget header title (e.g. 'Bookings Per Day', 'System Telemetry').",
                },
                "data": {
                    "type": "object",
                    "description": (
                        "Payload matching type: "
                        "parameter_graph={subtitle?,period?,unit?,chart_type?:'line'|'bar',active_index?,x_labels:[],series:[{name,values:[],color?}],periods?:[{label,values:[],x_labels?:[]}],metrics?:[{label,value,delta?,icon?,tone?:'coral'|'neutral'|'amber'|'emerald'}],actions?:[{label,prompt?,icon?}]}; "
                        "reference_card={summary,subtitle?,badge?,fields:[{label,value,delta?,icon?}],tags?,links?,metrics?:[{label,value,delta?,icon?,tone?}],actions?:[{label,prompt?,icon?}]}; "
                        "text_box={body,subtitle?,badge?,format?:'markdown'|'code'|'plain',metrics?:[...],actions?:[...]}; "
                        "timeline={summary?,subtitle?,events:[{time,title,description?,status?:'done'|'active'|'pending'}],metrics?:[...],actions?:[...]}; "
                        "image_card={image_base64?,image_url?,caption?,subtitle?,dither?:true}; "
                        "guide_checklist={subtitle?,steps:[{label,status?:'todo'|'now'|'ok'|'bad',reason?}]}."
                    ),
                },
            },
            "required": ["type", "title", "data"],
        },
    },
}

GUIDE_WALKTHROUGH_TOOL: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "guide_walkthrough",
        "description": (
            "Launch an interactive on-screen step-by-step desktop walkthrough that spotlights UI targets, "
            "animates a ghost cursor, and tracks a live Step-Trail checklist as the user clicks each step."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short title for the walkthrough checklist."},
                "app_hint": {"type": "string", "description": "Target window or application name hint (e.g. 'Settings', 'Chrome')."},
                "beats": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "say": {"type": "string", "description": "Spoken/shown instruction for this step."},
                            "target_hint": {"type": "string", "description": "Visible button, menu, or text label on screen to highlight."},
                            "label": {"type": "string", "description": "Short chip label beside the highlight ring."},
                            "wait": {"type": "string", "enum": ["click", "hover", "none"], "description": "How the step advances."},
                            "mark_type": {"type": "string", "enum": ["ring", "bracket", "arrow"]},
                        },
                        "required": ["say"],
                    },
                },
            },
            "required": ["title", "beats"],
        },
    },
}

GENERATIVE_UI_DIRECTIVE = (
    "\n\n[Generative UI & Interactive Walkthroughs — Stepped Cyber-HUD]:\n"
    "1. When structured visual info communicates better than prose (analytics charts, timelines, reference specs, code notes, or dithered diagrams), "
    "invoke `render_widget` (or emit `<ui_widget>{\"name\":\"render_widget\",\"arguments\":{\"type\":\"...\",\"title\":\"...\",\"data\":{...}}}</ui_widget>`). "
    "Allowed types: `reference_card`, `text_box`, `timeline`, `parameter_graph`, `image_card`, `guide_checklist`.\n"
    "2. When guiding a user step-by-step through an on-screen app workflow, invoke `guide_walkthrough` "
    "(`{title, app_hint?, beats:[{say, target_hint, label?, wait?:'click'|'hover'|'none', mark_type?:'ring'|'bracket'|'arrow'}]}`).\n"
    "Keep your conversational reply crisp (1-3 spoken sentences) so voice/chat stays fast. Do NOT trigger tools for casual greetings."
)

_WIDGET_OPEN_TAG = "<ui_widget>"
_WIDGET_CLOSE_TAG = "</ui_widget>"
_WIDGET_OPEN_TAG_RE = re.compile(r"<ui_widget(?:\s+([^>]*))?>", re.IGNORECASE)
_WIDGET_CLOSE_TAG_RE = re.compile(r"</ui_widget\s*>", re.IGNORECASE)
_WIDGET_PARTIAL_START_RE = re.compile(r"<ui_widget(?:\s+[^>]*)?$", re.IGNORECASE)
_WIDGET_ATTR_RE = re.compile(r"""([a-zA-Z_][a-zA-Z0-9_-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


def _parse_tag_attrs(attr_str: str) -> Dict[str, str]:
    attrs: Dict[str, str] = {}
    if not attr_str:
        return attrs
    for key, dq_val, sq_val in _WIDGET_ATTR_RE.findall(attr_str):
        attrs[key.lower()] = dq_val if dq_val != "" else sq_val
    return attrs


def _normalize_tag_widget(inner: str, attr_str: str = "") -> Optional[Dict[str, Any]]:
    attrs = _parse_tag_attrs(attr_str)
    if not attrs:
        return normalize_widget_call(inner)
    try:
        obj = json.loads((inner or "").strip())
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    obj = {**obj}
    target = obj
    if isinstance(obj.get("arguments"), dict):
        obj["arguments"] = {**obj["arguments"]}
        target = obj["arguments"]
    elif isinstance(obj.get("args"), dict):
        obj["args"] = {**obj["args"]}
        target = obj["args"]
    elif isinstance(obj.get("arguments"), str):
        try:
            parsed_args = json.loads(obj["arguments"])
            if isinstance(parsed_args, dict):
                obj["arguments"] = parsed_args
                target = parsed_args
        except Exception:
            pass
    attr_type = attrs.get("type") or attrs.get("widget_type")
    if attr_type and not target.get("type") and not target.get("widget_type"):
        target["type"] = attr_type
    if attrs.get("title") and not target.get("title"):
        target["title"] = attrs["title"]
    if attrs.get("id") and not obj.get("id") and not target.get("id"):
        target["id"] = attrs["id"]
    return normalize_widget_call(obj)


def _new_widget_id() -> str:
    return f"w_{uuid.uuid4().hex[:10]}"


def _extract_balanced_json(text: str, start: int) -> Tuple[Optional[str], int]:
    """Return `(json_substring, end_index)` for balanced JSON `{...}`, or `(None, -1)` if incomplete."""
    if start < 0 or start >= len(text) or text[start] != "{":
        return None, -1
    depth = 0
    in_str = False
    escaped = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if escaped:
            escaped = False
            continue
        if in_str:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1], idx + 1
    return None, -1


def normalize_widget_call(
    raw: Any,
    fallback_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Validate and normalize a `render_widget` payload from tool calling or inline JSON."""
    obj: Any = raw
    if isinstance(obj, str):
        stripped = obj.strip()
        if not stripped:
            return None
        try:
            obj = json.loads(stripped)
        except Exception:
            return None

    if not isinstance(obj, dict):
        return None

    fn_name = str(obj.get("name") or obj.get("tool") or "").strip()
    args = obj.get("arguments") or obj.get("args")
    if fn_name and fn_name != "render_widget":
        return None

    if args is not None:
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                return None
        if isinstance(args, dict):
            merged = {**args}
            if "id" in obj and "id" not in merged:
                merged["id"] = obj["id"]
            obj = merged

    w_type = str(obj.get("type") or obj.get("widget_type") or "").strip().lower()
    if w_type not in WIDGET_TYPES:
        return None

    title = str(obj.get("title") or w_type.replace("_", " ").title()).strip() or "Widget"
    data = obj.get("data")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            data = {"body": data} if w_type == "text_box" else {}
    if not isinstance(data, dict):
        # Allow top-level payload keys when LLM flattens data fields
        reserved = {"id", "name", "tool", "type", "widget_type", "title", "arguments", "args"}
        data = {k: v for k, v in obj.items() if k not in reserved}
    else:
        data = {**data}
        for hoist_key in ("subtitle", "period", "periods", "unit", "metrics", "actions", "active_index"):
            if hoist_key in obj and hoist_key not in data and obj[hoist_key] is not None:
                data[hoist_key] = obj[hoist_key]

    widget_id = str(obj.get("id") or fallback_id or _new_widget_id())
    return {
        "id": widget_id,
        "name": "render_widget",
        "type": w_type,
        "title": title,
        "data": data,
    }


def normalize_walkthrough_call(
    raw: Any,
    fallback_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Validate and normalize a `guide_walkthrough` payload into normalized beats."""
    obj: Any = raw
    if isinstance(obj, str):
        try:
            obj = json.loads(obj.strip())
        except Exception:
            return None
    if not isinstance(obj, dict):
        return None
    fn_name = str(obj.get("name") or obj.get("tool") or "").strip()
    if fn_name and fn_name != "guide_walkthrough":
        return None
    args = obj.get("arguments") or obj.get("args")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            return None
    if isinstance(args, dict):
        obj = {**args, **({"id": obj["id"]} if "id" in obj else {})}

    raw_beats = obj.get("beats") or obj.get("steps") or []
    if not isinstance(raw_beats, list) or not raw_beats:
        return None
    beats: List[Dict[str, str]] = []
    for idx, b in enumerate(raw_beats):
        if isinstance(b, str):
            beats.append({"say": b, "target_hint": "", "label": f"Step {idx + 1}", "wait": "click", "mark_type": "ring"})
        elif isinstance(b, dict):
            say = str(b.get("say") or b.get("instruction") or b.get("text") or "").strip()
            if not say:
                continue
            wait = str(b.get("wait") or "click").lower()
            if wait not in ("click", "hover", "none"):
                wait = "click"
            mark = str(b.get("mark_type") or "ring").lower()
            if mark not in ("ring", "bracket", "arrow"):
                mark = "ring"
            beats.append({
                "say": say,
                "target_hint": str(b.get("target_hint") or b.get("target") or "").strip(),
                "label": str(b.get("label") or b.get("target_hint") or f"Step {idx + 1}").strip()[:40],
                "wait": wait,
                "mark_type": mark,
            })
    if not beats:
        return None
    return {
        "id": str(obj.get("id") or fallback_id or f"g_{uuid.uuid4().hex[:8]}"),
        "name": "guide_walkthrough",
        "title": str(obj.get("title") or "Interactive Guide").strip(),
        "app_hint": str(obj.get("app_hint") or "").strip(),
        "beats": beats,
    }


def unscrub_value(value: Any, pii_scrubber: Any, token_map: Dict[str, str]) -> Any:
    """Recursively restore scrubbed PII tokens in text or widget payload structures."""
    if not token_map:
        return value
    if isinstance(value, str):
        return pii_scrubber.unscrub(value, token_map)
    if isinstance(value, list):
        return [unscrub_value(item, pii_scrubber, token_map) for item in value]
    if isinstance(value, dict):
        return {k: unscrub_value(v, pii_scrubber, token_map) for k, v in value.items()}
    return value


class GenerativeStreamParser:
    """
    Incremental stream interceptor splitting plain prose deltas from structured
    `render_widget` / `guide_walkthrough` tool calls, preventing partial tag/JSON leakage across chunk boundaries.
    """

    def __init__(self, max_prefix_hold: int = 4096):
        self._buf: str = ""
        self._max_hold = max_prefix_hold

    def feed_tool_call(
        self,
        name: str,
        arguments: Any,
        call_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clean_name = (name or "").strip()
        if clean_name == "guide_walkthrough":
            wt = normalize_walkthrough_call({"name": "guide_walkthrough", "arguments": arguments}, fallback_id=call_id)
            return [{"type": "tool_call", "walkthrough": wt}] if wt else []
        if clean_name != "render_widget":
            return []
        widget = normalize_widget_call({"name": "render_widget", "arguments": arguments}, fallback_id=call_id)
        return [{"type": "tool_call", "widget": widget}] if widget else []

    def feed_text(self, chunk: str) -> List[Dict[str, Any]]:
        if not chunk:
            return []
        self._buf += chunk
        return self._drain(final=False)

    def finish(self) -> List[Dict[str, Any]]:
        return self._drain(final=True)

    @staticmethod
    def _trailing_prefix_len(buf: str, markers: Tuple[str, ...]) -> int:
        max_len = 0
        lower = buf.lower()
        for marker in markers:
            limit = min(len(marker) - 1, len(lower))
            for k in range(limit, 0, -1):
                if lower.endswith(marker[:k]):
                    max_len = max(max_len, k)
                    break
        return max_len

    def _find_next_candidate(self, text: str) -> Tuple[Optional[str], int]:
        candidates: List[Tuple[int, str]] = []
        tag_m = _WIDGET_OPEN_TAG_RE.search(text)
        if tag_m:
            candidates.append((tag_m.start(), "tag"))
        else:
            partial_m = _WIDGET_PARTIAL_START_RE.search(text)
            if partial_m:
                candidates.append((partial_m.start(), "tag_partial"))
        fence_idx = text.find("```")
        if fence_idx != -1:
            candidates.append((fence_idx, "fence"))
        for marker in ('{"name"', '{"tool"', '{ "name"', '{ "tool"'):
            j_idx = text.find(marker)
            if j_idx != -1:
                candidates.append((j_idx, "json"))
        if not candidates:
            return None, -1
        idx, kind = min(candidates, key=lambda pair: pair[0])
        return kind, idx

    def _drain(self, final: bool) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []

        def emit_text(txt: str) -> None:
            if not txt:
                return
            if events and events[-1]["type"] == "text":
                events[-1]["text"] += txt
            else:
                events.append({"type": "text", "text": txt})

        while self._buf:
            kind, idx = self._find_next_candidate(self._buf)
            if kind is None:
                if not final:
                    hold = self._trailing_prefix_len(
                        self._buf,
                        (_WIDGET_OPEN_TAG, '{"name"', '{"tool"', '{ "name"', '{ "tool"', "```"),
                    )
                    if hold > 0:
                        emit_text(self._buf[:-hold])
                        self._buf = self._buf[-hold:]
                        break
                emit_text(self._buf)
                self._buf = ""
                break

            if idx > 0:
                emit_text(self._buf[:idx])
                self._buf = self._buf[idx:]

            if kind == "tag_partial":
                if final or len(self._buf) > min(512, self._max_hold):
                    emit_text(self._buf[0])
                    self._buf = self._buf[1:]
                    continue
                break

            if kind == "tag":
                open_m = _WIDGET_OPEN_TAG_RE.match(self._buf)
                if not open_m:
                    if not final and len(self._buf) <= self._max_hold:
                        break
                    emit_text(self._buf[0])
                    self._buf = self._buf[1:]
                    continue
                attr_str = open_m.group(1) or ""
                open_end = open_m.end()
                close_m = _WIDGET_CLOSE_TAG_RE.search(self._buf, open_end)
                if not close_m:
                    if final or len(self._buf) > self._max_hold:
                        emit_text(self._buf)
                        self._buf = ""
                    break
                inner = self._buf[open_end : close_m.start()].strip()
                widget = _normalize_tag_widget(inner, attr_str)
                walkthrough = normalize_walkthrough_call(inner) if not widget else None
                consumed_end = close_m.end()
                if widget:
                    events.append({"type": "tool_call", "widget": widget})
                    self._buf = self._buf[consumed_end:].lstrip("\r\n")
                elif walkthrough:
                    events.append({"type": "tool_call", "walkthrough": walkthrough})
                    self._buf = self._buf[consumed_end:].lstrip("\r\n")
                else:
                    emit_text(self._buf[:consumed_end])
                    self._buf = self._buf[consumed_end:]
                continue

            if kind == "fence":
                nl = self._buf.find("\n")
                if nl == -1:
                    if final:
                        emit_text(self._buf)
                        self._buf = ""
                    break
                header = self._buf[3:nl].strip().lower()
                close_fence = self._buf.find("\n```", nl)
                if close_fence == -1:
                    # Only buffer incomplete fences that look like JSON/widget payloads
                    if header in ("json", "widget", "ui_widget", "") and not final and len(self._buf) <= self._max_hold:
                        break
                    emit_text(self._buf[: nl + 1])
                    self._buf = self._buf[nl + 1 :]
                    continue
                body = self._buf[nl + 1 : close_fence].strip()
                widget = normalize_widget_call(body) if header in ("json", "widget", "ui_widget", "") else None
                walkthrough = normalize_walkthrough_call(body) if (not widget and header in ("json", "widget", "ui_widget", "")) else None
                end_pos = close_fence + 4
                if widget:
                    events.append({"type": "tool_call", "widget": widget})
                    self._buf = self._buf[end_pos:].lstrip("\n")
                elif walkthrough:
                    events.append({"type": "tool_call", "walkthrough": walkthrough})
                    self._buf = self._buf[end_pos:].lstrip("\n")
                else:
                    emit_text(self._buf[:end_pos])
                    self._buf = self._buf[end_pos:]
                continue

            # kind == "json"
            raw_json, end_pos = _extract_balanced_json(self._buf, 0)
            if raw_json is None:
                if final or len(self._buf) > self._max_hold:
                    emit_text(self._buf[0])
                    self._buf = self._buf[1:]
                else:
                    break
                continue
            widget = normalize_widget_call(raw_json)
            walkthrough = normalize_walkthrough_call(raw_json) if not widget else None
            if widget:
                events.append({"type": "tool_call", "widget": widget})
                self._buf = self._buf[end_pos:].lstrip("\n")
            elif walkthrough:
                events.append({"type": "tool_call", "walkthrough": walkthrough})
                self._buf = self._buf[end_pos:].lstrip("\n")
            else:
                emit_text(self._buf[:end_pos])
                self._buf = self._buf[end_pos:]

        return events


def extract_widgets_from_response(
    text: str,
    native_tool_calls: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, List[Dict[str, Any]]]:
    """Extract clean prose + deduplicated normalized widgets from a complete model response."""
    parser = GenerativeStreamParser()
    events: List[Dict[str, Any]] = []
    for tc in native_tool_calls or ():
        events.extend(
            parser.feed_tool_call(
                name=tc.get("name", ""),
                arguments=tc.get("arguments"),
                call_id=tc.get("id"),
            )
        )
    if text:
        events.extend(parser.feed_text(text))
    events.extend(parser.finish())

    text_parts: List[str] = []
    widgets: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for ev in events:
        if ev["type"] == "text":
            text_parts.append(ev["text"])
        elif ev["type"] == "tool_call":
            if w := ev.get("widget"):
                if w["id"] not in seen_ids:
                    seen_ids.add(w["id"])
                    widgets.append(w)

    clean_text = "".join(text_parts).strip()
    return clean_text, widgets


def extract_ui_outputs_from_response(
    text: str,
    native_tool_calls: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Extract clean prose, normalized widgets, and normalized walkthroughs."""
    parser = GenerativeStreamParser()
    events: List[Dict[str, Any]] = []
    for tc in native_tool_calls or ():
        events.extend(
            parser.feed_tool_call(
                name=tc.get("name", ""),
                arguments=tc.get("arguments"),
                call_id=tc.get("id"),
            )
        )
    if text:
        events.extend(parser.feed_text(text))
    events.extend(parser.finish())

    text_parts: List[str] = []
    widgets: List[Dict[str, Any]] = []
    walkthroughs: List[Dict[str, Any]] = []
    seen_w: set[str] = set()
    seen_g: set[str] = set()
    for ev in events:
        if ev["type"] == "text":
            text_parts.append(ev["text"])
        elif ev["type"] == "tool_call":
            if w := ev.get("widget"):
                if w["id"] not in seen_w:
                    seen_w.add(w["id"])
                    widgets.append(w)
            if wt := ev.get("walkthrough"):
                if wt["id"] not in seen_g:
                    seen_g.add(wt["id"])
                    walkthroughs.append(wt)

    return "".join(text_parts).strip(), widgets, walkthroughs

