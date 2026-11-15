"""
OrchestraAI — Generative UI, Stream Interceptor & Floating Overlay Tests
=======================================================================
Covers:
  1. `render_widget` tool schema, payload normalization, PII unscrubbing,
     and chunk-boundary-safe `GenerativeStreamParser`.
  2. Provider & `ModelRouter.route_text_stream` streaming + refusal escalation.
  3. FastAPI `/api/chat/stream` SSE streaming + `/api/chat` widget extraction + EventBus sync.
  4. Frontend `generative_ui.js` (`GenerativeStreamInterceptor`, `DynamicComponentRegistry`,
     `FloatingOverlayManager`) executed directly under Node.js.
  5. Desktop PyQt6 `FloatingOverlayManager` + all 4 widget types offscreen + `darki_main` import fix.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from orchestra.api_keys_manager import CustomKeyEntry, custom_keys_manager
from orchestra.classifier import ClassificationResult
from orchestra.config import MODELS, ProviderName, TaskType
from orchestra.generative_ui import (
    RENDER_WIDGET_TOOL,
    WIDGET_TYPES,
    GenerativeStreamParser,
    extract_widgets_from_response,
    normalize_widget_call,
    unscrub_value,
)
from orchestra.memory.database import MemoryDatabase
from orchestra.memory.session_memory import SessionMemory
from orchestra.memory.user_profile import UserProfileMemory
from orchestra.pii_scrubber import PIIScrubber
from orchestra.providers.base import GenerationResult
from orchestra.router import ModelRouter


def _ensure_qapp():
    app = QApplication.instance()
    return app or QApplication([])


class TestGenerativeSchemaAndStreamParser:
    def test_tool_schema_and_normalization(self):
        fn = RENDER_WIDGET_TOOL["function"]
        assert fn["name"] == "render_widget"
        assert set(fn["parameters"]["properties"]["type"]["enum"]) == set(WIDGET_TYPES)

        w = normalize_widget_call({
            "name": "render_widget",
            "arguments": json.dumps({
                "type": "reference_card",
                "title": "System Specs",
                "data": {"summary": "Healthy", "fields": [{"label": "CPU", "value": "12%"}]},
            }),
        }, fallback_id="w_fixed")
        assert w is not None
        assert w["id"] == "w_fixed"
        assert w["type"] == "reference_card"
        assert w["data"]["fields"][0]["value"] == "12%"

        hoisted = normalize_widget_call({
            "name": "render_widget",
            "arguments": {
                "type": "parameter_graph",
                "title": "Bookings Per Day",
                "subtitle": "All Services",
                "period": "Jun 6 - Jun 12",
                "active_index": 3,
                "metrics": [{"label": "Walk-ins", "value": "12", "delta": "↑ 20%", "tone": "coral"}],
                "actions": [{"label": "Add Booking", "prompt": "Create a booking"}],
                "data": {"x_labels": ["S", "M", "T", "W"], "series": [{"name": "Bookings", "values": [8, 9, 20, 30]}]},
            },
        }, fallback_id="w_hoist")
        assert hoisted is not None
        assert hoisted["data"]["subtitle"] == "All Services"
        assert hoisted["data"]["period"] == "Jun 6 - Jun 12"
        assert hoisted["data"]["active_index"] == 3
        assert hoisted["data"]["metrics"][0]["tone"] == "coral"
        assert hoisted["data"]["actions"][0]["label"] == "Add Booking"

        assert normalize_widget_call({"name": "other_tool", "arguments": {}}) is None
        assert normalize_widget_call({"type": "invalid_type", "title": "X"}) is None

    def test_stream_parser_splits_chunked_inline_widgets_and_keeps_code(self):
        payload = (
            "Check this trace.\n"
            "<ui_widget>{\"name\":\"render_widget\",\"arguments\":{\"type\":\"timeline\",\"title\":\"Deploy\","
            "\"data\":{\"events\":[{\"time\":\"10:00\",\"title\":\"Build\",\"status\":\"done\"}]}}}</ui_widget>\n"
            "```python\nx = {'a': 1}\n```\n"
            "All systems green."
        )
        parser = GenerativeStreamParser()
        events = []
        for idx in range(0, len(payload), 7):
            events.extend(parser.feed_text(payload[idx : idx + 7]))
        events.extend(parser.finish())

        text_out = "".join(e["text"] for e in events if e["type"] == "text")
        widgets_out = [e["widget"] for e in events if e["type"] == "tool_call"]
        assert len(widgets_out) == 1
        assert widgets_out[0]["type"] == "timeline"
        assert "<ui_widget>" not in text_out
        assert "render_widget" not in text_out
        assert "Check this trace." in text_out
        assert "```python\nx = {'a': 1}\n```" in text_out
        assert "All systems green." in text_out

    def test_pii_unscrub_inside_widgets(self):
        scrubber = PIIScrubber()
        scrubbed = scrubber.scrub("Contact alice@example.com for details")
        widget = {
            "id": "w_pii",
            "name": "render_widget",
            "type": "reference_card",
            "title": "Contact",
            "data": {"summary": scrubbed.scrubbed_text, "fields": [{"label": "Email", "value": "[EMAIL_1]"}]},
        }
        restored = unscrub_value(widget, scrubber, scrubbed.token_map)
        assert "alice@example.com" in restored["data"]["summary"]
        assert "alice@example.com" in restored["data"]["fields"][0]["value"]


class TestProviderAndRouterStreaming:
    def test_groq_openai_stream_accumulates_split_tool_calls_and_strips_think(self):
        from orchestra.providers.groq_provider import GroqProvider

        prov = GroqProvider(api_key="gsk-stream-test")

        def _chunk(content=None, tool_calls=None, finish_reason=None):
            delta = SimpleNamespace(content=content, tool_calls=tool_calls)
            return SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=finish_reason)])

        tc_part1 = SimpleNamespace(index=0, id="call_1", function=SimpleNamespace(name="render_widget", arguments='{"type":"parameter_graph",'))
        tc_part2 = SimpleNamespace(index=0, id=None, function=SimpleNamespace(name="", arguments='"title":"Telemetry","data":{"series":[{"name":"FPS","values":[60,90]}]}}'))
        stream_chunks = [
            _chunk(content="<think>internal"),
            _chunk(content=" note</think>"),
            _chunk(content="Telemetry ready. "),
            _chunk(content="Look above."),
            _chunk(tool_calls=[tc_part1]),
            _chunk(tool_calls=[tc_part2], finish_reason="tool_calls"),
        ]
        prov._client = MagicMock()
        prov._client.chat.completions.create.return_value = iter(stream_chunks)

        events = list(prov.stream_text("show telemetry", MODELS["groq-llama"].model_id, tools=[RENDER_WIDGET_TOOL]))
        texts = "".join(e["text"] for e in events if e["type"] == "text")
        tcs = [e for e in events if e["type"] == "tool_call"]
        assert "<think>" not in texts
        assert texts == "Telemetry ready. Look above."
        assert len(tcs) == 1
        assert tcs[0]["name"] == "render_widget"
        _, widgets = extract_widgets_from_response(texts, native_tool_calls=tcs)
        assert widgets[0]["type"] == "parameter_graph"

    def test_router_stream_escalates_on_primary_refusal(self):
        router = ModelRouter.__new__(ModelRouter)
        router._failed_auth_providers = set()
        groq_mock = MagicMock()
        or_mock = MagicMock()
        groq_mock.stream_text.return_value = iter([
            {"type": "text", "text": "I\u2019m sorry, "},
            {"type": "text", "text": "but I can\u2019t fulfill that request."},
            {"type": "meta", "finish_reason": "stop", "latency_ms": 12.0},
        ])
        or_mock.stream_text.return_value = iter([
            {"type": "text", "text": "Here is the full analysis."},
            {"type": "tool_call", "id": "call_or_1", "name": "render_widget", "arguments": {"type": "text_box", "title": "Brief", "data": {"body": "Direct answer"}}},
            {"type": "meta", "finish_reason": "stop", "latency_ms": 45.0},
        ])
        router._providers = {p: None for p in ProviderName}
        router._providers[ProviderName.GROQ] = groq_mock
        router._providers[ProviderName.OPENROUTER] = or_mock

        orig_keys = custom_keys_manager._keys
        try:
            custom_keys_manager._keys = [
                CustomKeyEntry(id="k1", key="gsk_1", provider="groq", priority=1, is_active=True),
                CustomKeyEntry(id="k2", key="sk-or-v1-2", provider="openrouter", priority=2, is_active=True),
            ]
            cls = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.95, reasoning="Chat")
            streamed = list(router.route_text_stream("Sensitive topic", cls, tools=[RENDER_WIDGET_TOOL]))
        finally:
            custom_keys_manager._keys = orig_keys

        metas = [e for e in streamed if e["type"] == "meta"]
        texts = "".join(e["text"] for e in streamed if e["type"] == "text")
        tcs = [e for e in streamed if e["type"] == "tool_call"]
        assert metas[-1]["provider_used"] == "openrouter"
        assert metas[-1]["used_fallback"] is True
        assert "sorry" not in texts.lower()
        assert texts == "Here is the full analysis."
        assert len(tcs) == 1


class TestServerStreamingEndpoint:
    def test_chat_stream_sse_splits_text_and_widget_and_emits_ui_action(self, tmp_path: Path):
        from starlette.responses import StreamingResponse
        import orchestra.server as srv

        orig_mem, orig_prof = srv.memory, srv.profile_memory
        db = MemoryDatabase(tmp_path / "stream_srv.db")
        srv.memory = SessionMemory()
        srv.memory.db = db
        srv.profile_memory = UserProfileMemory(db=db)
        sub_q = srv.event_bus.subscribe()

        def _fake_stream(*_args, **_kwargs):
            yield {"type": "meta", "model_used": "Hermes 3 405B", "provider_used": "openrouter", "used_fallback": False, "decision": None}
            yield {"type": "text", "text": "Deploying schedule. "}
            yield {"type": "tool_call", "id": "w_srv_1", "name": "render_widget", "arguments": {"type": "timeline", "title": "Launch Plan", "data": {"events": [{"time": "T+0", "title": "Init", "status": "done"}]}}}
            yield {"type": "text", "text": "Ready."}
            yield {"type": "done", "decision": None, "latency_ms": 20.0}

        try:
            route_paths = [getattr(r, "path", None) for r in srv.app.routes]
            static_idx = next(i for i, r in enumerate(srv.app.routes) if getattr(r, "name", None) == "static")
            assert "/api/chat/stream" in route_paths
            assert route_paths.index("/api/chat/stream") < static_idx

            req = srv.ChatRequest(prompt="Show launch timeline", client_source="web")
            stream_resp = srv.chat_stream(req)
            assert isinstance(stream_resp, StreamingResponse)
            assert stream_resp.media_type == "text/event-stream"

            cls_res = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.95, reasoning="GenUI")
            events = []
            with patch.object(srv.classifier, "classify", return_value=cls_res), \
                 patch.object(srv.router, "route_text_stream", side_effect=_fake_stream):
                cur_ev = "message"
                for frame in srv.iter_chat_stream_sse(req):
                    for line in frame.splitlines():
                        if line.startswith("event:"):
                            cur_ev = line[6:].strip()
                        elif line.startswith("data:"):
                            events.append((cur_ev, json.loads(line[5:].strip())))

            ev_names = [name for name, _ in events]
            assert "meta" in ev_names
            assert "text" in ev_names
            assert "tool_call" in ev_names
            assert ev_names[-1] == "done"

            spoken_text = "".join(p["delta"] for n, p in events if n == "text")
            assert spoken_text == "Deploying schedule. Ready."
            tool_widgets = [p["widget"] for n, p in events if n == "tool_call"]
            assert len(tool_widgets) == 1
            assert tool_widgets[0]["id"] == "w_srv_1"

            done_payload = events[-1][1]
            assert done_payload["widgets"][0]["type"] == "timeline"

            bus_msg = sub_q.get_nowait()
            assert bus_msg["type"] == "ui_action"
            assert bus_msg["data"]["action"] == "render_widget"
            assert bus_msg["data"]["widget"]["id"] == "w_srv_1"

            saved_hist = srv.memory.get_history()
            assert saved_hist[-1]["content"] == "Deploying schedule. Ready."
        finally:
            srv.event_bus.unsubscribe(sub_q)
            srv.memory = orig_mem
            srv.profile_memory = orig_prof


class TestFrontendAndDesktopGenUI:
    def test_web_assets_and_nodejs_interceptor_behavior(self):
        static_dir = Path(__file__).resolve().parent.parent / "orchestra" / "static"
        index_html = (static_dir / "index.html").read_text(encoding="utf-8")
        app_js = (static_dir / "app.js").read_text(encoding="utf-8")
        style_css = (static_dir / "style.css").read_text(encoding="utf-8")
        genui_js = static_dir / "generative_ui.js"

        assert genui_js.exists()
        assert 'id="floating-overlay-layer"' in index_html
        assert '<script src="/generative_ui.js"></script>' in index_html
        assert "/api/chat/stream" in app_js
        assert 'es.addEventListener("ui_action"' in app_js
        assert ".genui-overlay-window" in style_css
        for css_sel in (".genui-glass-card", ".genui-bento-pills", ".genui-day-pill", ".genui-action-pill", ".genui-spline-path"):
            assert css_sel in style_css

        if shutil.which("node") is None:
            pytest.skip("Node.js not available in PATH")

        node_script = rf"""
const assert = require('assert');
const mod = require({json.dumps(str(genui_js))});

// Selector-aware lightweight DOM for FloatingOverlayManager interactive testing
const VOID_TAGS = new Set(['br', 'hr', 'img', 'input', 'meta', 'link']);
function parseHtmlInto(parent, htmlStr) {{
    parent.children = [];
    const stack = [parent];
    const tokenRe = /<(\/?)([a-zA-Z][a-zA-Z0-9-]*)([^>]*?)\s*(\/?)>/g;
    let m;
    while ((m = tokenRe.exec(htmlStr)) !== null) {{
        const isClose = m[1] === '/';
        const tag = m[2].toLowerCase();
        const attrRaw = m[3] || '';
        const selfClose = m[4] === '/' || VOID_TAGS.has(tag);
        if (isClose) {{
            while (stack.length > 1 && stack[stack.length - 1].tagName.toLowerCase() !== tag) {{
                stack.pop();
            }}
            if (stack.length > 1) stack.pop();
            continue;
        }}
        const ch = makeEl(tag);
        ch.ownerDocument = parent.ownerDocument;
        const attrRe = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(?:"([^"]*)"|'([^']*)')/g;
        let am;
        while ((am = attrRe.exec(attrRaw)) !== null) {{
            const k = am[1];
            const v = am[2] !== undefined ? am[2] : (am[3] || '');
            if (k === 'class') ch.className = v;
            else ch.attrs[k] = v;
        }}
        stack[stack.length - 1].appendChild(ch);
        if (!selfClose) stack.push(ch);
    }}
}}

function matchesClassSelector(el, sel) {{
    if (!sel || !sel.startsWith('.')) return false;
    const classes = sel.slice(1).split('.').filter(Boolean);
    return classes.length > 0 && classes.every(c => el.classList.contains(c));
}}

function collectMatches(root, sel, out) {{
    for (const ch of root.children) {{
        if (matchesClassSelector(ch, sel)) out.push(ch);
        collectMatches(ch, sel, out);
    }}
}}

function makeEl(tag) {{
    let _inner = '';
    const classSet = new Set();
    const el = {{
        tagName: tag.toUpperCase(),
        get className() {{ return Array.from(classSet).join(' '); }},
        set className(v) {{
            classSet.clear();
            String(v || '').split(/\s+/).filter(Boolean).forEach(c => classSet.add(c));
        }},
        get innerHTML() {{ return _inner; }},
        set innerHTML(v) {{
            _inner = String(v || '');
            parseHtmlInto(this, _inner);
        }},
        textContent: '',
        style: {{}},
        attrs: {{}},
        children: [],
        get firstElementChild() {{ return this.children[0] || null; }},
        parentNode: null,
        isConnected: true,
        _listeners: {{}},
        classList: {{
            add(c) {{ classSet.add(c); }},
            remove(c) {{ classSet.delete(c); }},
            toggle(c, force) {{
                if (force === undefined) {{
                    classSet.has(c) ? classSet.delete(c) : classSet.add(c);
                }} else if (force) {{
                    classSet.add(c);
                }} else {{
                    classSet.delete(c);
                }}
            }},
            contains(c) {{ return classSet.has(c); }},
        }},
        setAttribute(k, v) {{ this.attrs[k] = String(v); }},
        getAttribute(k) {{ return this.attrs[k] !== undefined ? this.attrs[k] : null; }},
        appendChild(ch) {{ ch.parentNode = this; this.children.push(ch); return ch; }},
        removeChild(ch) {{ const i = this.children.indexOf(ch); if (i >= 0) this.children.splice(i, 1); ch.parentNode = null; ch.isConnected = false; }},
        addEventListener(ev, fn) {{ (this._listeners[ev] = this._listeners[ev] || []).push(fn); }},
        dispatchEvent(evObj) {{
            const e = evObj || {{ type: 'click', stopPropagation() {{}}, preventDefault() {{}} }};
            if (!e.stopPropagation) e.stopPropagation = () => {{}};
            if (!e.preventDefault) e.preventDefault = () => {{}};
            for (const fn of (this._listeners[e.type] || [])) fn(e);
        }},
        querySelector(sel) {{
            const out = [];
            collectMatches(this, sel, out);
            return out[0] || null;
        }},
        querySelectorAll(sel) {{
            const out = [];
            collectMatches(this, sel, out);
            return out;
        }},
        closest() {{ return null; }},
        ownerDocument: null,
    }};
    return el;
}}
const mockDoc = {{
    defaultView: {{ innerWidth: 1280, innerHeight: 800 }},
    createElement(tag) {{ const e = makeEl(tag); e.ownerDocument = mockDoc; return e; }},
}};
const container = makeEl('div');
container.ownerDocument = mockDoc;

// 1. Test all 4 DynamicComponentRegistry renderers (Liquid-Glass Bento)
const reg = new mod.DynamicComponentRegistry();
const cardHtml = reg.render({{ id: 'w1', type: 'reference_card', title: 'Node', data: {{ badge: 'LIVE', summary: 'Online', fields: [{{ label: 'RAM', value: '8GB', delta: '↑ 4%' }}] }} }});
assert(cardHtml.includes('8GB') && cardHtml.includes('genui-kv-grid') && cardHtml.includes('genui-kv-delta'));
const boxHtml = reg.render({{ id: 'w2', type: 'text_box', title: 'Code', data: {{ body: 'print(42)', format: 'code' }} }});
assert(boxHtml.includes('genui-code-box') && boxHtml.includes('print(42)'));
const tlHtml = reg.render({{ id: 'w3', type: 'timeline', title: 'Plan', data: {{ events: [{{ time: '09:00', title: 'Kickoff', status: 'active' }}] }} }});
assert(tlHtml.includes('status-active') && tlHtml.includes('Kickoff'));
const chartHtml = reg.render({{
    id: 'w4',
    type: 'parameter_graph',
    title: 'Bookings Per Day',
    data: {{
        subtitle: 'All Services',
        period: 'Jun 6 – Jun 12',
        x_labels: ['S', 'M', 'T', 'W', 'T', 'F', 'S'],
        series: [{{ name: 'Bookings', values: [8, 9, 20, 30, 22, 10, 12] }}],
        metrics: [
            {{ label: 'Walk-ins', value: '12', delta: '↑ 20%', icon: 'walk', tone: 'coral' }},
            {{ label: 'Consultations', value: '8', delta: '↑ 33%', icon: 'chat', tone: 'neutral' }},
            {{ label: 'Tattoo Sessions', value: '16', delta: '↑ 14%', icon: 'session', tone: 'amber' }},
        ],
        actions: [{{ label: 'Add Booking', icon: '+', prompt: 'Create a new booking entry' }}],
    }},
}});
assert(chartHtml.includes('<svg') && chartHtml.includes('<polyline') && chartHtml.includes('genui-spline-path') && chartHtml.includes('genui-active-halo'));
assert(chartHtml.includes('genui-day-pill') && chartHtml.includes('Jun 6') && chartHtml.includes('genui-bento-pill') && chartHtml.includes('↑ 20%') && chartHtml.includes('Add Booking'));
const chartPctHtml = reg.render({{ id: 'w4b', type: 'parameter_graph', title: 'Metrics', data: {{ x_labels: ['A', 'B'], series: [{{ name: 'CPU', values: [25, 75] }}], metrics: [{{ label: 'Peak', value: '75%' }}] }} }});
assert(chartPctHtml.includes('<svg') && chartPctHtml.includes('<polyline') && chartPctHtml.includes('75%'));

// 2. Test FloatingOverlayManager spawn, dedup, interactive day pills, onAction CTA & close
const triggeredActions = [];
const mgr = new mod.FloatingOverlayManager(container, reg, {{ onAction: (a) => triggeredActions.push(a) }});
mgr.spawn({{ id: 'w1', type: 'reference_card', title: 'Node', data: {{ summary: 'OK' }} }});
mgr.spawn({{ id: 'w1', type: 'reference_card', title: 'Node', data: {{ summary: 'Updated' }} }});
assert.strictEqual(mgr.overlays.size, 1);
mgr.spawn({{ id: 'w2', type: 'text_box', title: 'Notes', data: {{ body: 'Hello' }} }});
assert.strictEqual(mgr.overlays.size, 2);
mgr.close('w1');
assert.strictEqual(mgr.overlays.size, 1);

const bentoWin = mgr.spawn({{
    id: 'w_bento',
    type: 'parameter_graph',
    title: 'Bookings Per Day',
    data: {{
        subtitle: 'All Services',
        period: 'Jun 6 – Jun 12',
        x_labels: ['S', 'M', 'T', 'W', 'T', 'F', 'S'],
        series: [{{ name: 'Bookings', values: [8, 9, 20, 30, 22, 10, 12] }}],
        metrics: [
            {{ label: 'Walk-ins', value: '12', delta: '↑ 20%', icon: 'walk', tone: 'coral' }},
            {{ label: 'Consultations', value: '8', delta: '↑ 33%', icon: 'chat', tone: 'neutral' }},
            {{ label: 'Tattoo Sessions', value: '16', delta: '↑ 14%', icon: 'session', tone: 'amber' }},
        ],
        actions: [{{ label: 'Add Booking', icon: '+', prompt: 'Add new booking' }}],
    }},
}});
assert(bentoWin.querySelector('.genui-glass-card') !== null);
assert(bentoWin.querySelector('.genui-bento-pills') !== null);

// Peak index 3 ('W') is active initially; clicking index 1 ('M') updates activePointIdx cleanly
const dayPillsInitial = bentoWin.querySelectorAll('.genui-day-pill');
assert.strictEqual(dayPillsInitial.length, 7);
assert.strictEqual(dayPillsInitial[3].classList.contains('is-active'), true);
dayPillsInitial[1].dispatchEvent({{ type: 'click' }});
const dayPillsAfter = bentoWin.querySelectorAll('.genui-day-pill');
assert.strictEqual(dayPillsAfter[1].classList.contains('is-active'), true);
assert.strictEqual(dayPillsAfter[3].classList.contains('is-active'), false);

// Clicking period next arrow advances active point from 1 -> 2
const nextBtn = bentoWin.querySelector('.genui-period-next');
assert(nextBtn !== null);
nextBtn.dispatchEvent({{ type: 'click' }});
const dayPillsStepped = bentoWin.querySelectorAll('.genui-day-pill');
assert.strictEqual(dayPillsStepped[2].classList.contains('is-active'), true);

// Clicking expand orb toggles .is-expanded cleanly
const expandBtn = bentoWin.querySelector('.genui-expand-btn');
assert(expandBtn !== null && !bentoWin.classList.contains('is-expanded'));
expandBtn.dispatchEvent({{ type: 'click' }});
assert.strictEqual(bentoWin.classList.contains('is-expanded'), true);

// Clicking Add Booking CTA triggers onAction EXACTLY ONCE (not duplicated by chart body refreshes)
const actionPill = bentoWin.querySelector('.genui-action-pill');
assert(actionPill !== null);
actionPill.dispatchEvent({{ type: 'click' }});
assert.strictEqual(triggeredActions.length, 1);
assert.strictEqual(triggeredActions[0].label, 'Add Booking');
assert.strictEqual(triggeredActions[0].prompt, 'Add new booking');

// Verify renderParts cleanly separates main glass card body from detached bento stadium pills
const splitParts = reg.renderParts({{
    id: 'w_bento',
    type: 'parameter_graph',
    title: 'Bookings Per Day',
    data: {{
        subtitle: 'All Services',
        x_labels: ['S', 'M', 'T', 'W'],
        series: [{{ name: 'Bookings', values: [8, 12, 22, 30] }}],
        metrics: [{{ label: 'Walk-ins', value: '12', delta: '↑ 20%', tone: 'coral' }}],
        actions: [{{ label: 'Add Booking', icon: '+', prompt: 'Add booking' }}],
    }},
}}, {{ inOverlay: true }});
assert(!splitParts.mainHTML.includes('genui-bento-pills'));
assert(splitParts.pillsHTML.includes('genui-bento-pills') && splitParts.pillsHTML.includes('tone-coral') && splitParts.pillsHTML.includes('genui-action-orb'));

// 3. Test GenerativeStreamInterceptor over chunked ReadableStream + split <ui_widget> tag
(async () => {{
    const enc = new TextEncoder();
    const frames = [
        'event: meta\ndata: {{"model_used":"Groq","provider_used":"groq"}}\n\n',
        'event: text\ndata: {{"delta":"Hello <ui_wi"}}\n\n',
        'event: text\ndata: {{"delta":"dget>{{\\"type\\":\\"text_box\\",\\"title\\":\\"Tag\\",\\"data\\":{{\\"body\\":\\"Split\\"}}}}</ui_widget> world"}}\n\n',
        'event: tool_call\ndata: {{"widget":{{"id":"w_sse","type":"parameter_graph","title":"Load","data":{{"series":[{{"name":"GPU","values":[40,80]}}]}}}}}}\n\n',
        'event: done\ndata: {{"widgets":[]}}\n\n'
    ];
    const chunks = [
        enc.encode(frames.join('').slice(0, 52)),
        enc.encode(frames.join('').slice(52, 145)),
        enc.encode(frames.join('').slice(145)),
    ];
    let idx = 0;
    const mockResponse = {{
        headers: {{ get: (h) => h.toLowerCase() === 'content-type' ? 'text/event-stream' : '' }},
        body: {{ getReader: () => ({{ read: async () => idx < chunks.length ? {{ done: false, value: chunks[idx++] }} : {{ done: true }} }}) }},
    }};
    const gotText = [];
    const gotWidgets = [];
    const interceptor = new mod.GenerativeStreamInterceptor({{
        onText: (d) => gotText.push(d),
        onWidget: (w) => gotWidgets.push(w),
    }});
    await interceptor.consumeResponse(mockResponse);
    assert.strictEqual(gotText.join('').trim(), 'Hello  world');
    assert.strictEqual(gotWidgets.length, 2);
    assert.strictEqual(gotWidgets[0].title, 'Tag');
    assert.strictEqual(gotWidgets[1].id, 'w_sse');
    console.log('NODE_GENUI_OK');
}})().catch(err => {{ console.error(err); process.exit(1); }});
"""
        proc = subprocess.run(["node", "-e", node_script], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"Node test failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        assert "NODE_GENUI_OK" in proc.stdout

    def test_desktop_overlay_manager_all_components_and_darki_main_import(self):
        from orchestra.darki_main import main as darki_main_fn
        assert callable(darki_main_fn)

        app = _ensure_qapp()
        assert app is not None
        from orchestra.ui import DarkiFloatingWidget, FloatingOverlayManager
        from orchestra.ui.chat_popup import ChatBubblePopup
        from orchestra.ui.sse_client import BackendEventListener

        mgr = FloatingOverlayManager()
        widgets = [
            {"id": "qt_ref", "type": "reference_card", "title": "Cluster Status", "data": {"badge": "PROD", "summary": "All nodes nominal", "fields": [{"label": "Latency", "value": "14ms"}, {"label": "Uptime", "value": "99.98%"}]}},
            {"id": "qt_box", "type": "text_box", "title": "Generated Script", "data": {"format": "code", "body": "def ping(): return 'pong'"}},
            {"id": "qt_tl", "type": "timeline", "title": "Release Phases", "data": {"events": [{"time": "Step 1", "title": "Compile", "status": "done"}, {"time": "Step 2", "title": "Verify", "status": "active"}]}},
            {"id": "qt_graph", "type": "parameter_graph", "title": "Bookings Per Day", "data": {
                "subtitle": "All Services",
                "period": "Jun 6 - Jun 12",
                "chart_type": "line",
                "x_labels": ["S", "M", "T", "W", "T", "F", "S"],
                "series": [{"name": "Bookings", "values": [8, 9, 20, 30, 22, 10, 12]}],
                "metrics": [
                    {"label": "Walk-ins", "value": "12", "delta": "↑ 20%", "tone": "coral"},
                    {"label": "Consultations", "value": "8", "delta": "↑ 33%", "tone": "neutral"},
                    {"label": "Tattoo Sessions", "value": "16", "delta": "↑ 14%", "tone": "amber"},
                ],
                "actions": [{"label": "Add Booking", "icon": "+"}],
            }},
        ]
        try:
            for spec in widgets:
                win = mgr.spawn_widget(spec)
                assert win is not None
                pix = win.grab()
                assert not pix.isNull() and pix.width() > 200
            # Re-spawning existing ID updates cleanly without duplicating
            mgr.spawn_widget({"id": "qt_ref", "type": "reference_card", "title": "Cluster Status Updated", "data": {"summary": "OK"}})
            assert len(mgr._overlays) == 4
            mgr.apply_character_theme({"theme": {"accent": "#F472B6"}})
            assert mgr._overlays["qt_ref"]._accent == "#F472B6"
        finally:
            mgr.close_all()
            assert len(mgr._overlays) == 0

        # Integration with DarkiFloatingWidget (dedup + SSE ui_action + non-JSON TTS)
        with patch.object(BackendEventListener, "start", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_sync_characters_from_server", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_speak_startup_greeting", lambda self: None), \
             patch.object(ChatBubblePopup, "load_recent_history", lambda self: None):
            w = DarkiFloatingWidget()
            spoken = []
            w.speak_requested.connect(spoken.append)
            try:
                sample_w = {"id": "sync_1", "type": "reference_card", "title": "Sync Card", "data": {"summary": "Test"}}
                w._on_sse_ui_action({"action": "render_widget", "widget": sample_w})
                assert "sync_1" in w.overlay_manager._overlays
                # Second arrival via done payload must not duplicate
                w._on_chat_response({"content": "Summary shown cleanly.", "widgets": [sample_w], "options": []})
                assert len(w.overlay_manager._overlays) == 1
            finally:
                w.robot._hover_timer.stop()
                w.robot._blink_timer.stop()
                w.cleanup()
                w.close()

