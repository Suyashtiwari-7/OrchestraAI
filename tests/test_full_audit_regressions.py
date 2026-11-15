"""
OrchestraAI — Full-Stack Audit Regression Tests (Bugs #1-#13)
==============================================================
Offline deterministic tests covering all confirmed bugs resolved during the
full-stack audit across backend, LLM router, Generative UI, Web UI, and
PyQt6 desktop components.
"""

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from orchestra.api_keys_manager import ApiKeyAlertTracker, CustomKeyEntry, CustomKeysManager, custom_keys_manager
from orchestra.classifier import ClassificationResult
from orchestra.config import ProviderName, TaskType, settings
from orchestra.providers.base import ProviderError
from orchestra.generative_ui import GenerativeStreamParser
from orchestra.memory.database import MemoryDatabase
from orchestra.memory.session_memory import SessionMemory
from orchestra.memory.user_profile import UserProfileMemory
from orchestra.router import ModelRouter


def _ensure_qapp():
    app = QApplication.instance()
    return app or QApplication([])


class TestGenerativeUIAndRouterRegressions:
    """Covers BUG #9, #10, and #12 in generative_ui.py and router.py."""

    def test_bug10_stream_parser_strips_attributed_and_split_widget_tags(self):
        payload = (
            'Before '
            '<ui_widget type="text_box" title="Quick Note">{"data":{"body":"Secret"}}</ui_widget>'
            ' After'
        )
        parser = GenerativeStreamParser()
        events = []
        # Feed 3-character slices so opening <ui_widget ...> and </ui_widget> split repeatedly
        for idx in range(0, len(payload), 3):
            events.extend(parser.feed_text(payload[idx : idx + 3]))
        events.extend(parser.finish())

        text_out = "".join(e["text"] for e in events if e["type"] == "text")
        widgets_out = [e["widget"] for e in events if e["type"] == "tool_call"]

        assert text_out == "Before  After"
        assert "<ui_widget" not in text_out
        assert len(widgets_out) == 1
        assert widgets_out[0]["type"] == "text_box"
        assert widgets_out[0]["title"] == "Quick Note"
        assert widgets_out[0]["data"]["body"] == "Secret"

    def test_bug9_and_bug12_router_stream_single_meta_no_midstream_fallback_and_no_260_dup(self):
        router = ModelRouter.__new__(ModelRouter)
        router._failed_auth_providers = set()

        orig_keys = custom_keys_manager._keys
        try:
            custom_keys_manager._keys = [
                CustomKeyEntry(id="g1", key="gsk_test", provider="groq", priority=1, is_active=True),
                CustomKeyEntry(id="m1", key="AIzaSy_test", provider="gemini", priority=2, is_active=True),
                CustomKeyEntry(id="o1", key="sk-or-v1-test", provider="openrouter", priority=3, is_active=True),
            ]
            cls = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.95, reasoning="Chat")

            # 1) Pre-token failure on primary emits exactly ONE meta frame (from fallback)
            groq_fail_pre = MagicMock()
            groq_fail_pre.stream_text.side_effect = RuntimeError("Pre-token reset")
            gemini_ok = MagicMock()
            gemini_ok.stream_text.return_value = iter([
                {"type": "text", "text": "Fallback ok."},
                {"type": "meta", "finish_reason": "stop", "latency_ms": 15.0},
            ])
            router._providers = {p: None for p in ProviderName}
            router._providers[ProviderName.GROQ] = groq_fail_pre
            router._providers[ProviderName.GEMINI] = gemini_ok

            ev_fb = list(router.route_text_stream("Hello", cls))
            metas_fb = [e for e in ev_fb if e["type"] == "meta"]
            assert len(metas_fb) == 1
            assert metas_fb[0]["provider_used"] == "gemini"
            assert metas_fb[0]["used_fallback"] is True

            # 2) Post-output failure mid-stream must NOT fall back to secondary provider
            groq_mid_fail = MagicMock()

            def _mid_fail(*_a, **_kw):
                yield {"type": "text", "text": "A" * 280}
                raise RuntimeError("Socket closed mid-response")

            groq_mid_fail.stream_text.side_effect = _mid_fail
            gemini_unused = MagicMock()
            router._providers[ProviderName.GROQ] = groq_mid_fail
            router._providers[ProviderName.GEMINI] = gemini_unused

            gen = router.route_text_stream("Stream fail", cls)
            collected = []
            with pytest.raises(ProviderError, match="Stream interrupted after output began"):
                for item in gen:
                    collected.append(item)
            assert any(e["type"] == "meta" and e["provider_used"] == "groq" for e in collected)
            gemini_unused.stream_text.assert_not_called()

            # 3) Crossing 260-char refusal check boundary must NOT duplicate chunk 2
            groq_long = MagicMock()
            groq_long.stream_text.return_value = iter([
                {"type": "text", "text": "A" * 200},
                {"type": "text", "text": "B" * 80},
                {"type": "text", "text": "C" * 40},
                {"type": "meta", "finish_reason": "stop", "latency_ms": 12.0},
            ])
            router._providers[ProviderName.GROQ] = groq_long
            router._providers[ProviderName.OPENROUTER] = MagicMock()

            ev_long = list(router.route_text_stream("Long safe output", cls))
            txt_long = "".join(e["text"] for e in ev_long if e["type"] == "text")
            metas_long = [e for e in ev_long if e["type"] == "meta"]
            assert txt_long == ("A" * 200 + "B" * 80 + "C" * 40)
            assert len(txt_long) == 320
            assert len(metas_long) == 1

            # 4) Refusal escalation when Hermes itself fails mid-stream raises ProviderError for openrouter
            groq_refuse = MagicMock()
            groq_refuse.stream_text.return_value = iter([
                {"type": "text", "text": "I'm sorry, I cannot assist with that request."},
            ])
            or_mid_fail = MagicMock()

            def _or_mid_fail(*_a, **_kw):
                yield {"type": "text", "text": "Sure thing, "}
                raise RuntimeError("OpenRouter stream dropped")

            or_mid_fail.stream_text.side_effect = _or_mid_fail
            router._providers[ProviderName.GROQ] = groq_refuse
            router._providers[ProviderName.OPENROUTER] = or_mid_fail
            router._providers[ProviderName.GEMINI] = gemini_unused

            with pytest.raises(ProviderError, match="Escalated stream interrupted"):
                list(router.route_text_stream("Uncensored prompt", cls))
            gemini_unused.stream_text.assert_not_called()
        finally:
            custom_keys_manager._keys = orig_keys


class TestApiKeysAndServerHistoryRegressions:
    """Covers BUG #6, #7, and #11 across api_keys_manager.py and server.py."""

    def test_bug6_set_provider_keys_and_alert_reset_and_post_api_keys(self, tmp_path: Path):
        # 1) ApiKeyAlertTracker.reset_provider normalizes spaces vs underscores
        tracker = ApiKeyAlertTracker(storage_path=tmp_path / "alerts.json")
        assert tracker.record_alert("NVIDIA NIM", "401 Unauthorized") is not None
        assert not tracker.should_alert("NVIDIA NIM")
        tracker.reset_provider("nvidia_nim")
        assert tracker.should_alert("NVIDIA NIM")
        assert tracker.should_alert("nvidia_nim")

        # 2) CustomKeysManager.set_provider_keys promotes/replaces top-priority slot instead of demoting
        cfg = tmp_path / "custom_keys.json"
        env = tmp_path / ".env"
        env.write_text("GROQ_API_KEY=gsk_stale_old_key\nNVIDIA_NIM_API_KEY=nvapi-stale-old\n", encoding="utf-8")
        mgr = CustomKeysManager(config_path=cfg, env_path=env)
        mgr.save_keys([
            {"id": "k_old_g", "key": "gsk_stale_old_key", "provider": "groq", "priority": 1, "is_active": True},
            {"id": "k_old_n", "key": "nvapi-stale-old", "provider": "nvidia_nim", "priority": 2, "is_active": True},
        ])
        mgr.alert_tracker.record_alert("groq", "401 Unauthorized")
        mgr.alert_tracker.record_alert("NVIDIA NIM", "401 Unauthorized")

        mgr.set_provider_keys({
            "groq": "gsk_brand_new_key_9999",
            "nvidia_nim": "nvapi-brand-new-9999",
        })
        groq_keys = [k for k in mgr.get_keys(masked=False) if k["provider"] == "groq"]
        nim_keys = [k for k in mgr.get_keys(masked=False) if k["provider"] == "nvidia_nim"]
        assert groq_keys[0]["key"] == "gsk_brand_new_key_9999"
        assert nim_keys[0]["key"] == "nvapi-brand-new-9999"
        assert "GROQ_API_KEY=gsk_brand_new_key_9999" in env.read_text(encoding="utf-8")
        assert mgr.alert_tracker.should_alert("groq")
        assert mgr.alert_tracker.should_alert("NVIDIA NIM")

    def test_bug6_endpoint_save_api_keys_isolated(self, tmp_path: Path):
        import orchestra.api_keys_manager as akm
        import orchestra.config as cfg
        import orchestra.server as srv

        orig_cfg_env = cfg.ENV_PATH
        orig_srv_env = srv.ENV_PATH
        orig_km_cfg = akm.custom_keys_manager.config_path
        orig_km_env = akm.custom_keys_manager.env_path
        orig_km_keys = list(akm.custom_keys_manager._keys)
        orig_at_path = akm.custom_keys_manager.alert_tracker.storage_path
        orig_at_hist = dict(akm.custom_keys_manager.alert_tracker._history)
        orig_groq_env = os.environ.get("GROQ_API_KEY")
        orig_ak_groq = cfg.api_keys.groq

        try:
            tmp_env = tmp_path / ".env"
            tmp_env.write_text("GROQ_API_KEY=gsk_old_111111111\n", encoding="utf-8")
            cfg.ENV_PATH = tmp_env
            srv.ENV_PATH = tmp_env
            akm.custom_keys_manager.config_path = tmp_path / "keys.json"
            akm.custom_keys_manager.env_path = tmp_env
            akm.custom_keys_manager._keys = [
                CustomKeyEntry(id="k1", key="gsk_old_111111111", provider="groq", priority=1, is_active=True)
            ]
            akm.custom_keys_manager.alert_tracker.storage_path = tmp_path / "alerts.json"
            akm.custom_keys_manager.alert_tracker._history = {}
            akm.custom_keys_manager.alert_tracker.record_alert("groq", "401 Unauthorized")

            with patch.object(srv.router, "reinitialize_providers"), patch.object(srv.classifier, "reinitialize_providers"):
                res = srv.save_api_keys(srv.SaveKeysRequest(groq_api_key="gsk_fresh_top_222222"))

            assert res["status"] == "success"
            assert akm.custom_keys_manager.get_keys(masked=False)[0]["key"] == "gsk_fresh_top_222222"
            assert akm.custom_keys_manager.alert_tracker.should_alert("groq")
            assert "GROQ_API_KEY=gsk_fresh_top_222222" in tmp_env.read_text(encoding="utf-8")
        finally:
            cfg.ENV_PATH = orig_cfg_env
            srv.ENV_PATH = orig_srv_env
            akm.custom_keys_manager.config_path = orig_km_cfg
            akm.custom_keys_manager.env_path = orig_km_env
            akm.custom_keys_manager._keys = orig_km_keys
            akm.custom_keys_manager.alert_tracker.storage_path = orig_at_path
            akm.custom_keys_manager.alert_tracker._history = orig_at_hist
            if orig_groq_env is None:
                os.environ.pop("GROQ_API_KEY", None)
            else:
                os.environ["GROQ_API_KEY"] = orig_groq_env
            cfg.api_keys.groq = orig_ak_groq

    def test_bug7_and_bug11_server_error_history_cleanup_and_preservation(self, tmp_path: Path):
        import orchestra.server as srv

        orig_mem, orig_prof = srv.memory, srv.profile_memory
        db = MemoryDatabase(tmp_path / "srv_err_hist.db")
        srv.memory = SessionMemory()
        srv.memory.db = db
        srv.profile_memory = UserProfileMemory(db=db)
        try:
            # 1) /system error after add_user_message cleans up its orphan turn
            with patch.object(srv.router, "route_text", side_effect=RuntimeError("Boom system")):
                sys_res = srv.chat(srv.ChatRequest(prompt="/system open calculator"))
            assert sys_res.success is False
            assert srv.memory.get_history() == []

            # 2) /agent error after add_user_message cleans up its orphan turn
            with patch("orchestra.tools.agentic_executor.AgenticExecutor.execute_chain", side_effect=RuntimeError("Boom agent")):
                ag_res = srv.chat(srv.ChatRequest(prompt="/agent write report"))
            assert ag_res.success is False
            assert srv.memory.get_history() == []

            # 3) BUG #11: pre-add_user_message error in chat() must preserve prior history
            srv.memory.add_user_message("Existing prior user turn")
            with patch.object(srv.classifier, "classify", side_effect=RuntimeError("Pre-add classifier boom")):
                pre_res = srv.chat(srv.ChatRequest(prompt="Will fail before add_user_message"))
            assert pre_res.success is False
            hist_after_pre = srv.memory.get_history()
            assert len(hist_after_pre) == 1
            assert hist_after_pre[0]["content"] == "Existing prior user turn"

            # 4) Post-add_user_message error in standard chat() removes only the failing turn
            cls = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.95, reasoning="Chat")
            with patch.object(srv.classifier, "classify", return_value=cls), \
                 patch.object(srv.router, "route_text", side_effect=RuntimeError("Mid-route boom")):
                std_err = srv.chat(srv.ChatRequest(prompt="Failing standard prompt"))
            assert std_err.success is False
            hist_after_std = srv.memory.get_history()
            assert [h["content"] for h in hist_after_std] == ["Existing prior user turn"]

            # 5) BUG #11 on /api/chat/stream: pre-add error preserves prior user turn; post-add error reverts new user turn
            with patch.object(srv.classifier, "classify", side_effect=RuntimeError("Stream pre-add boom")):
                frames_pre = list(srv.iter_chat_stream_sse(srv.ChatRequest(prompt="Stream pre-add fail")))
            assert any("event: error" in f for f in frames_pre)
            assert [h["content"] for h in srv.memory.get_history()] == ["Existing prior user turn"]

            with patch.object(srv.classifier, "classify", return_value=cls), \
                 patch.object(srv.router, "route_text_stream", side_effect=RuntimeError("Stream post-add boom")):
                frames_post = list(srv.iter_chat_stream_sse(srv.ChatRequest(prompt="Stream post-add fail")))
            assert any("event: error" in f for f in frames_post)
            assert [h["content"] for h in srv.memory.get_history()] == ["Existing prior user turn"]
        finally:
            srv.memory = orig_mem
            srv.profile_memory = orig_prof

    def test_system_agent_image_history_stores_clean_prompts_without_slash_prefix(self, tmp_path: Path):
        import orchestra.server as srv
        from orchestra.providers.base import GenerationResult
        from orchestra.router import RoutingDecision

        orig_mem, orig_prof = srv.memory, srv.profile_memory
        db = MemoryDatabase(tmp_path / "clean_prefix_hist.db")
        srv.memory = SessionMemory()
        srv.memory.db = db
        srv.profile_memory = UserProfileMemory(db=db)
        try:
            # 1) /system command stores clean user prompt without "/system "
            fake_gen = GenerationResult(
                content='{"action":"open_app","target":"notepad","reasoning":"Open Notepad"}',
                model_used="mock-qwen",
                provider="groq",
                latency_ms=5.0,
            )
            fake_dec = RoutingDecision(
                task_type=TaskType.SYSTEM_COMMAND,
                primary_model="mock-qwen",
                primary_provider="groq",
                fallback_model=None,
                fallback_provider=None,
                model_actually_used="mock-qwen",
                provider_actually_used="groq",
                classification_confidence=1.0,
                classification_reasoning="System command",
            )
            with patch.object(srv.router, "route_text", return_value=(fake_gen, fake_dec)), \
                 patch("orchestra.server.execute_system_command", return_value={"success": True, "details": "Opened Notepad", "app_name": "notepad"}), \
                 patch("orchestra.server.format_system_action_response", return_value="Opened Notepad."):
                sys_res = srv.chat(srv.ChatRequest(prompt="/system open notepad"))
            assert sys_res.success is True

            # 2) /agent command stores clean goal without "/agent "
            with patch("orchestra.tools.agentic_executor.AgenticExecutor.execute_chain", return_value=("All done.", [])):
                ag_res = srv.chat(srv.ChatRequest(prompt="/agent check disk usage"))
            assert ag_res.success is True

            # 3) /image command stores clean prompt without "/image "
            img_dec = RoutingDecision(
                task_type=TaskType.IMAGE_GENERATION,
                primary_model="imagen-3",
                primary_provider="gemini",
                fallback_model=None,
                fallback_provider=None,
                model_actually_used="imagen-3",
                provider_actually_used="gemini",
                classification_confidence=1.0,
                classification_reasoning="Image",
            )
            with patch.object(srv.router, "route_image", return_value=(MagicMock(), img_dec)), \
                 patch("orchestra.server.save_image", return_value=tmp_path / "out.png"):
                img_res = srv.chat(srv.ChatRequest(prompt="/image cyberpunk owl"))
            assert img_res.success is True

            user_msgs = [h["content"] for h in srv.memory.get_history() if h["role"] == "user"]
            assert user_msgs == ["open notepad", "check disk usage", "cyberpunk owl"]
            assert all(not m.startswith(("/system ", "/agent ", "/image ")) for m in user_msgs)
        finally:
            srv.memory = orig_mem
            srv.profile_memory = orig_prof

    def test_web_ui_html_api_keys_and_favicon_contract(self):
        project_root = Path(__file__).resolve().parent.parent
        html = (project_root / "orchestra" / "static" / "index.html").read_text(encoding="utf-8")
        css = (project_root / "orchestra" / "static" / "style.css").read_text(encoding="utf-8")
        app_js = (project_root / "orchestra" / "static" / "app.js").read_text(encoding="utf-8")
        setup_bat = (project_root / "setup_env.bat").read_text(encoding="utf-8")
        build_py = (project_root / "build_desktop.py").read_text(encoding="utf-8")

        # Only '+' header add-key button exists; inline Add Key, Add Another Key, and priority dropdown removed
        assert 'id="btn-add-key-header"' in html
        assert 'id="btn-add-key-inline"' not in html
        assert 'id="btn-add-custom-key"' not in html
        assert "key-priority-select" not in html
        assert "key-priority-select" not in css
        assert "Save & Apply Priority" not in html
        assert "Save & Apply Priority" not in app_js
        assert 'btnSaveApiKeys.textContent = "SAVE"' in app_js
        assert ">\n                                SAVE\n" in html or ">SAVE<" in html.replace(" ", "").replace("\n", "")

        # Welcome quick-action suggestion cards (Play Music / Screen Glance / Draft Email) removed
        assert "welcome-action-cards" not in html
        assert "quick-prompt-card" not in html
        assert "welcome-action-cards" not in css
        assert "quick-prompt-card" not in css

        # Day-segregated history container exists in sidebar
        assert 'id="history-day-list"' in html
        assert 'id="section-history-days"' in html

        # Favicon / desktop app icon wired everywhere
        assert 'href="/favicon.ico"' in html
        assert (project_root / "orchestra" / "static" / "favicon.ico").is_file()
        assert (project_root / "orchestra" / "static" / "logo.png").is_file()
        assert r"orchestra\static\favicon.ico,0" in setup_bat
        assert "--icon=" in build_py


class TestWebUIRegressionsNodeJS:
    """Covers BUG #1, #3, #4, #10 and UI polish (clean prefix, day history, primary badge, bottom scroll) in JS."""

    def test_web_ui_js_bugs_1_3_4_10_offline(self):
        if shutil.which("node") is None:
            pytest.skip("Node.js not available in PATH")

        static_dir = Path(__file__).resolve().parent.parent / "orchestra" / "static"
        node_script = rf"""
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const STATIC_DIR = {json.dumps(str(static_dir))};
const idMap = new Map();
function makeEl(tag, id) {{
    let _inner = '';
    const classSet = new Set();
    const classList = {{
        _set: classSet,
        add(...cs) {{ cs.forEach(c => classSet.add(c)); }},
        remove(...cs) {{ cs.forEach(c => classSet.delete(c)); }},
        toggle(c, force) {{
            if (force !== undefined) {{ force ? classSet.add(c) : classSet.delete(c); return force; }}
            return classSet.has(c) ? (classSet.delete(c), false) : (classSet.add(c), true);
        }},
        contains(c) {{ return classSet.has(c); }},
    }};
    const el = {{
        tagName: (tag || 'div').toUpperCase(),
        id: id || '',
        value: '',
        type: 'text',
        checked: false,
        disabled: false,
        offsetTop: 0,
        offsetWidth: 120,
        _qsCache: {{}},
        _lastScrollTo: null,
        get className() {{ return Array.from(classSet).join(' '); }},
        set className(v) {{
            classSet.clear();
            String(v || '').split(/\s+/).filter(Boolean).forEach(c => classSet.add(c));
        }},
        get innerHTML() {{ return _inner; }},
        set innerHTML(v) {{ _inner = String(v || ''); this.children = []; this._qsCache = {{}}; }},
        innerText: '',
        textContent: '',
        style: {{
            _props: {{}},
            setProperty(k, v) {{ this._props[k] = v; }},
            getPropertyValue(k) {{ return this._props[k] || ''; }},
        }},
        dataset: {{}},
        attrs: {{}},
        children: [],
        parentNode: null,
        scrollTop: 0,
        scrollHeight: 1400,
        _listeners: {{}},
        isConnected: true,
        classList,
        setAttribute(k, v) {{ this.attrs[k] = String(v); }},
        getAttribute(k) {{ return this.attrs[k] || ''; }},
        appendChild(ch) {{
            ch.parentNode = this;
            ch.offsetTop = (this.children.length + 1) * 100;
            this.children.push(ch);
            return ch;
        }},
        removeChild(ch) {{ const i = this.children.indexOf(ch); if (i >= 0) this.children.splice(i, 1); ch.parentNode = null; ch.isConnected = false; }},
        remove() {{ if (this.parentNode) this.parentNode.removeChild(this); }},
        closest() {{ return null; }},
        scrollIntoView() {{}},
        scrollTo(opts) {{
            if (opts && typeof opts === 'object') {{
                this.scrollTop = opts.top;
                this._lastScrollTo = opts;
            }}
        }},
        addEventListener(ev, fn) {{ (this._listeners[ev] = this._listeners[ev] || []).push(fn); }},
        async dispatchEvent(evObj) {{
            const list = this._listeners[evObj.type] || [];
            for (const fn of list) {{ await fn(evObj); }}
        }},
        focus() {{}},
        click() {{}},
        querySelector(sel) {{
            if (!this._qsCache[sel]) {{
                this._qsCache[sel] = makeEl('div');
            }}
            return this._qsCache[sel];
        }},
        querySelectorAll(sel) {{
            if (sel && sel.startsWith('.')) {{
                const cls = sel.slice(1);
                return this.children.filter(ch => ch.classList && ch.classList.contains(cls));
            }}
            return [];
        }},
        getBoundingClientRect() {{ return {{ left: 0, top: 0, width: 320, height: 180 }}; }},
    }};
    return el;
}}

const domListeners = {{}};
const windowListeners = {{}};
const mockDoc = {{
    documentElement: makeEl('html'),
    body: makeEl('body'),
    hidden: false,
    defaultView: {{ innerWidth: 1280, innerHeight: 800 }},
    getElementById(id) {{
        if (!idMap.has(id)) idMap.set(id, makeEl('div', id));
        return idMap.get(id);
    }},
    createElement(tag) {{ const e = makeEl(tag); e.ownerDocument = mockDoc; return e; }},
    querySelector() {{ return null; }},
    querySelectorAll() {{ return []; }},
    addEventListener(ev, fn) {{ (domListeners[ev] = domListeners[ev] || []).push(fn); }},
    async dispatchEvent(evObj) {{
        const list = domListeners[evObj.type] || [];
        for (const fn of list) {{ await fn(evObj); }}
    }},
}};
['history-search', 'history-day-list', 'section-history-days', 'custom-keys-list', 'btn-add-key-header',
 'chat-messages', 'welcome-screen', 'btn-clear', 'floating-overlay-layer', 'user-input', 'chat-form'].forEach(id => mockDoc.getElementById(id));

const nowDate = new Date();
const daysAgoIso = (n, hr = 10) => {{
    const d = new Date(nowDate.getFullYear(), nowDate.getMonth(), nowDate.getDate() - n, hr, 0, 0);
    return d.toISOString();
}};

let mockHistoryStore = [
    {{ role: 'user', content: 'Old archive prompt', timestamp: daysAgoIso(5, 9) }},
    {{ role: 'assistant', content: 'Old reply.', timestamp: daysAgoIso(5, 9) }},
    {{ role: 'user', content: '/system Yesterday first prompt', timestamp: daysAgoIso(1, 14) }},
    {{ role: 'assistant', content: 'Yesterday reply.', timestamp: daysAgoIso(1, 14) }},
    {{ role: 'user', content: '/system Alpha rocket launch', timestamp: daysAgoIso(0, 10) }},
    {{ role: 'assistant', content: 'Roger.', timestamp: daysAgoIso(0, 10) }},
    {{ role: 'user', content: 'Beta banana bread', timestamp: daysAgoIso(0, 11) }},
];

const mockKeysPayload = {{
    custom_keys: [
        {{ id: 'k1', key: 'gsk_1111••••9999', provider: 'groq', priority: 1, display_name: 'Groq', icon: '⚡' }},
        {{ id: 'k2', key: 'AIza••••8888', provider: 'gemini', priority: 2, display_name: 'Google Gemini', icon: '✨' }},
        {{ id: 'k3', key: 'sk-or-••••7777', provider: 'openrouter', priority: 3, display_name: 'OpenRouter', icon: '🌐' }},
    ]
}};

const mockFetch = async (url, init) => {{
    if (String(url).startsWith('/api/history')) {{
        return {{ ok: true, json: async () => ({{ history: mockHistoryStore }}) }};
    }}
    if (String(url) === '/api/keys') {{
        return {{ ok: true, json: async () => mockKeysPayload }};
    }}
    if (String(url) === '/api/clear') {{
        mockHistoryStore = [];
        return {{ ok: true, json: async () => ({{ success: true }}) }};
    }}
    if (String(url) === '/api/status') {{
        return {{ ok: true, json: async () => ({{ providers: {{}}, active_character: {{ id: 'darki', theme: {{}} }} }}) }};
    }}
    if (String(url) === '/api/character') {{
        return {{ ok: true, json: async () => ({{ characters: [], active: {{ id: 'darki', theme: {{}} }} }}) }};
    }}
    if (String(url) === '/api/chat/stream') {{
        const enc = new TextEncoder();
        const frames = [
            'event: meta\ndata: {{"model_used":"Mock","provider_used":"groq"}}\n\n',
            'event: text\ndata: {{"delta":"PENDING_"}}\n\n',
            'event: text\ndata: {{"delta":"TERMINAL_COMMAND:ZWNobw==:Run echo"}}\n\n',
            'event: done\ndata: {{"content":"PENDING_TERMINAL_COMMAND:ZWNobw==:Run echo"}}\n\n',
        ];
        let sent = false;
        return {{
            ok: true,
            headers: {{ get: (h) => h.toLowerCase() === 'content-type' ? 'text/event-stream' : '' }},
            body: {{ getReader: () => ({{ read: async () => sent ? {{ done: true }} : (sent = true, {{ done: false, value: enc.encode(frames.join('')) }}) }}) }},
        }};
    }}
    return {{ ok: true, json: async () => ({{}}) }};
}};

const genUiMod = require(path.join(STATIC_DIR, 'generative_ui.js'));
const context = {{
    console, setTimeout, clearTimeout, setInterval: () => 0, clearInterval,
    TextEncoder, TextDecoder, URL, Event: function(t) {{ this.type = t; }},
    EventSource: function() {{ this.addEventListener = () => {{}}; this.close = () => {{}}; }},
    confirm: () => true,
    btoa: (s) => Buffer.from(s, 'binary').toString('base64'),
    atob: (s) => Buffer.from(s, 'base64').toString('binary'),
    fetch: mockFetch,
    document: mockDoc,
    navigator: {{ clipboard: {{ writeText: async () => {{}} }} }},
    innerWidth: 1280,
    innerHeight: 800,
    addEventListener(ev, fn) {{ (windowListeners[ev] = windowListeners[ev] || []).push(fn); }},
    async dispatchEvent(evObj) {{
        const list = windowListeners[evObj.type] || [];
        for (const fn of list) {{ await fn(evObj); }}
    }},
    window: {{}},
    OrchestraGenUI: genUiMod,
}};
context.window = context;
vm.createContext(context);

const rawAppJs = fs.readFileSync(path.join(STATIC_DIR, 'app.js'), 'utf8');
const patchedAppJs = rawAppJs.replace(/\}}\);\s*$/, '\nwindow.__TEST__ = {{ parseMarkdown, decodeBase64Utf8, stripCommandPrefix, getDayGroupInfo, scrollToDayFirstChat, renderSidebarHistory, loadChatHistory, loadApiKeys, renderCustomKeys, customKeysState }};\n}});');
vm.runInContext(patchedAppJs, context);

(async () => {{
    for (const fn of (domListeners['DOMContentLoaded'] || [])) {{ await fn(); }}
    await context.__TEST__.loadApiKeys();
    await new Promise(r => setTimeout(r, 0));

    // stripCommandPrefix hides /system, /open, /agent, /image while preserving regular text
    assert.strictEqual(context.__TEST__.stripCommandPrefix('/system play shape of you'), 'play shape of you');
    assert.strictEqual(context.__TEST__.stripCommandPrefix('/open notepad'), 'notepad');
    assert.strictEqual(context.__TEST__.stripCommandPrefix('regular question'), 'regular question');

    // Custom API Keys: no <select> priority dropdown, Primary badge ONLY on index 0, arrows swap & shift Primary
    const keysContainer = mockDoc.getElementById('custom-keys-list');
    assert.strictEqual(keysContainer.children.length, 3);
    assert(!keysContainer.children[0].innerHTML.includes('<select'));
    assert(!keysContainer.children[0].innerHTML.includes('key-priority-select'));
    assert(keysContainer.children[0].innerHTML.includes('key-primary-badge'));
    assert(keysContainer.children[0].innerHTML.includes('Primary'));
    assert(keysContainer.children[0].innerHTML.includes('Groq'));
    assert(!keysContainer.children[1].innerHTML.includes('key-primary-badge'));
    assert(!keysContainer.children[2].innerHTML.includes('key-primary-badge'));

    // Move index 0 down -> Gemini becomes Primary at index 0, Groq moves to index 1 without Primary
    await keysContainer.children[0].querySelector('.btn-move-down').dispatchEvent({{ type: 'click' }});
    assert(keysContainer.children[0].innerHTML.includes('Google Gemini'));
    assert(keysContainer.children[0].innerHTML.includes('Primary'));
    assert(keysContainer.children[1].innerHTML.includes('Groq'));
    assert(!keysContainer.children[1].innerHTML.includes('Primary'));

    // Clicking '+' button (#btn-add-key-header) adds a 4th key slot
    await mockDoc.getElementById('btn-add-key-header').dispatchEvent({{
        type: 'click', preventDefault() {{}}, stopPropagation() {{}}
    }});
    assert.strictEqual(keysContainer.children.length, 4);

    // BUG #3: parseMarkdown CRLF fence & escaped language header
    const mdHtml = context.__TEST__.parseMarkdown('```python\r\nprint(42)\r\n```');
    assert(mdHtml.includes('code-block-container') && mdHtml.includes('PYTHON') && mdHtml.includes('print(42)'));
    const xssLangHtml = context.__TEST__.parseMarkdown('```py+test\npass\n```');
    assert(xssLangHtml.includes('PY+TEST'));

    // BUG #4a: decodeBase64Utf8 multi-byte UTF-8
    const b64Utf8 = Buffer.from('Héllo 🚀 世界', 'utf8').toString('base64');
    assert.strictEqual(context.__TEST__.decodeBase64Utf8(b64Utf8), 'Héllo 🚀 世界');

    // BUG #10: GenerativeStreamInterceptor handles split attributed <ui_widget type="..." title="...">
    const gotText = [];
    const gotWidgets = [];
    const interceptor = new genUiMod.GenerativeStreamInterceptor({{
        onText: (d) => gotText.push(d),
        onWidget: (w) => gotWidgets.push(w),
    }});
    const splitInput = 'Hi <ui_wid' + 'get type="reference_card" title="Spec">' + '{{"data":{{"summary":"Ready"}}}}</ui_widget> end';
    interceptor.feedTextDelta('Hi <ui_wid');
    interceptor.feedTextDelta('get type="reference_card" title="Spec">');
    interceptor.feedTextDelta('{{"data":{{"summary":"Ready"}}}}</ui_widget> end');
    interceptor.feedTextDelta('', true);
    assert.strictEqual(gotText.join(''), 'Hi  end');
    assert.strictEqual(gotWidgets.length, 1);
    assert.strictEqual(gotWidgets[0].type, 'reference_card');
    assert.strictEqual(gotWidgets[0].title, 'Spec');
    assert.strictEqual(splitInput.includes('reference_card'), true);

    // Day-segregated sidebar history + unified chat thread + /system stripping + scroll-to-bottom on load/fullscreen
    const chatMessages = mockDoc.getElementById('chat-messages');
    chatMessages.scrollTop = 0;
    chatMessages.scrollHeight = 1420;
    await context.__TEST__.loadChatHistory();

    // Load auto-scrolls to bottom (latest chat)
    assert.strictEqual(chatMessages.scrollTop, 1420);

    // Window resize & fullscreenchange always snap back to bottom (latest chat)
    chatMessages.scrollTop = 120;
    await context.dispatchEvent({{ type: 'resize' }});
    assert.strictEqual(chatMessages.scrollTop, 1420);
    chatMessages.scrollTop = 80;
    await mockDoc.dispatchEvent({{ type: 'fullscreenchange' }});
    assert.strictEqual(chatMessages.scrollTop, 1420);

    // Unified chat thread holds ALL day dividers + messages AND strips "/system " from rendered bubbles
    const chatHtmlCombined = chatMessages.children.map(c => c.innerHTML).join('\n');
    assert(!chatHtmlCombined.includes('/system '), 'Rendered bubbles must not display /system prefix');
    assert(chatHtmlCombined.includes('Yesterday first prompt'));
    assert(chatHtmlCombined.includes('Alpha rocket launch'));

    const dayList = mockDoc.getElementById('history-day-list');
    const dayItems = dayList.querySelectorAll('.history-day-item');
    assert.strictEqual(dayItems.length, 3);
    assert(dayItems[0].innerHTML.includes('Today'));
    assert(!dayItems[0].innerHTML.includes('/system '));
    assert(dayItems[1].innerHTML.includes('Yesterday'));
    assert(!dayItems[1].innerHTML.includes('/system '));
    assert(dayList.children.some(c => c.textContent === 'Other Days'));

    // Clicking Yesterday scrolls central chat area to Yesterday's first chat
    const yestKey = dayItems[1].dataset.dayKey;
    const expectedYestDivider = chatMessages.children.find(
        c => c.classList && c.classList.contains('chat-day-divider') && c.dataset.dayKey === yestKey
    );
    assert(expectedYestDivider, 'Yesterday divider should exist in unified chat');
    await dayItems[1].dispatchEvent({{ type: 'click' }});
    const expectedScrollTop = Math.max(0, expectedYestDivider.offsetTop - 12);
    assert.strictEqual(chatMessages.scrollTop, expectedScrollTop);
    assert(chatMessages._lastScrollTo && chatMessages._lastScrollTo.behavior === 'smooth');

    // BUG #1: #history-search live filtering by day, unmatched query, & clear reset
    const searchEl = mockDoc.getElementById('history-search');
    searchEl.value = 'rocket';
    await searchEl.dispatchEvent({{ type: 'input', target: searchEl }});
    const filteredDays = dayList.querySelectorAll('.history-day-item');
    assert.strictEqual(filteredDays.length, 1);
    assert(filteredDays[0].innerHTML.includes('Today'));
    assert(filteredDays[0].innerHTML.includes('1 match'));

    searchEl.value = 'zzzz_missing_item';
    await searchEl.dispatchEvent({{ type: 'input', target: searchEl }});
    assert(dayList.innerHTML.includes('No matching history'));

    await mockDoc.getElementById('btn-clear').dispatchEvent({{ type: 'click' }});
    assert.strictEqual(searchEl.value, '');

    // BUG #4b: PENDING_ prefix suppressed during streaming, rendered cleanly as terminal card on done
    chatMessages.innerHTML = '';
    const ui = mockDoc.getElementById('user-input');
    ui.value = 'run echo';
    await mockDoc.getElementById('chat-form').dispatchEvent({{ type: 'submit', preventDefault() {{}} }});
    const lastWrapper = chatMessages.children[chatMessages.children.length - 1];
    assert(lastWrapper.innerHTML.includes('Pending Terminal Command Execution'));
    console.log('WEB_UI_REGRESSIONS_OK');
}})().catch(err => {{ console.error(err); process.exit(1); }});
"""
        proc = subprocess.run(["node", "-e", node_script], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"Node regression test failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        assert "WEB_UI_REGRESSIONS_OK" in proc.stdout


class TestDesktopUIRegressions:
    """Covers BUG #2, #5, #8, and #13 in PyQt6 desktop modules."""

    def test_bug2_speech_callout_and_tts_strip_attributed_ui_widget(self):
        app = _ensure_qapp()
        assert app is not None
        from orchestra.ui.floating_widget import DarkiFloatingWidget
        from orchestra.ui.chat_popup import ChatBubblePopup
        from orchestra.ui.speech_callout import _clean_callout_text
        from orchestra.ui.sse_client import BackendEventListener

        cleaned = _clean_callout_text(
            'Visible start. <ui_widget type="text_box" title="Box">{"data":{"body":"Hidden"}}</ui_widget> Visible end.'
        )
        assert cleaned == "Visible start.  Visible end."
        assert "<ui_widget" not in cleaned
        assert "Hidden" not in cleaned

        with patch.object(BackendEventListener, "start", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_sync_characters_from_server", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_speak_startup_greeting", lambda self: None), \
             patch.object(ChatBubblePopup, "load_recent_history", lambda self: None):
            w = DarkiFloatingWidget()
            spoken = []
            w.speak_requested.connect(spoken.append)
            orig_voice = settings.voice_enabled
            try:
                settings.voice_enabled = True
                w._on_chat_response({
                    "content": 'Say A. <ui_widget type="timeline">{"title":"T"}</ui_widget> Say B.',
                    "widgets": [],
                    "options": [],
                })
                assert len(spoken) == 1
                assert "<ui_widget" not in spoken[0]
                assert "timeline" not in spoken[0]
                assert "Say A." in spoken[0] and "Say B." in spoken[0]
            finally:
                settings.voice_enabled = orig_voice
                w.close()

    def test_bug5_and_bug8_voice_enabled_greeting_and_close_cleanup(self):
        app = _ensure_qapp()
        assert app is not None
        from orchestra.ui.floating_widget import DarkiFloatingWidget
        from orchestra.ui.chat_popup import ChatBubblePopup
        from orchestra.ui.sse_client import BackendEventListener

        with patch.object(BackendEventListener, "start", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_sync_characters_from_server", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_speak_startup_greeting", lambda self: None), \
             patch.object(ChatBubblePopup, "load_recent_history", lambda self: None):
            w = DarkiFloatingWidget()

        orig_voice = settings.voice_enabled
        try:
            # BUG #5: disabled voice must skip MorningBriefing / TTSEngine completely
            settings.voice_enabled = False
            with patch("orchestra.voice.tts_engine.TTSEngine") as mock_tts_cls:
                DarkiFloatingWidget._speak_startup_greeting(w)
                mock_tts_cls.assert_not_called()

            # BUG #5b: when voice_enabled is True, MorningBriefing receives valid user_name without TypeError
            settings.voice_enabled = True
            done_ev = threading.Event()
            with patch("orchestra.assistant.morning_briefing.MorningBriefing") as mock_brief_cls, \
                 patch("orchestra.voice.tts_engine.TTSEngine") as mock_tts_cls:
                mock_brief_cls.return_value.should_trigger_briefing.return_value = True
                mock_brief_cls.return_value.generate_briefing_text.return_value = "Hello!"
                mock_tts_cls.return_value.speak_text.side_effect = lambda *_a, **_kw: done_ev.set()
                DarkiFloatingWidget._speak_startup_greeting(w)
                assert done_ev.wait(timeout=2.0)
                mock_brief_cls.assert_called_once_with(user_name=getattr(settings, "user_name", None) or "Suyash")
                mock_brief_cls.return_value.generate_briefing_text.assert_called_once()
                mock_tts_cls.return_value.speak_text.assert_called_once_with("Hello!")

            # BUG #8: BackendEventListener.stop() actively closes in-flight _active_resp and raw socket
            listener = BackendEventListener()
            mock_sock = MagicMock()
            mock_resp = MagicMock()
            mock_resp.raw._fp.fp.raw._sock = mock_sock
            listener._active_resp = mock_resp
            listener.stop()
            mock_sock.close.assert_called_once()
            mock_resp.close.assert_called_once()

            # BUG #8: close() triggers cleanup() via closeEvent automatically
            w.close()
            app.processEvents()
            assert w._cleaned_up is True
            assert not w.robot._hover_timer.isActive()
            assert not w.robot._blink_timer.isActive()
            # Idempotent second cleanup call does not raise
            w.cleanup()
        finally:
            settings.voice_enabled = orig_voice

    def test_bug13_cross_thread_qt_signal_marshaling(self):
        app = _ensure_qapp()
        assert app is not None
        from PyQt6.QtWidgets import QWidget
        from orchestra.characters.registry import BUILTIN_CHARACTERS
        from orchestra.darki_main import _create_ui_dispatcher
        from orchestra.ui.chat_popup import ChatBubblePopup
        from orchestra.ui.floating_widget import DarkiFloatingWidget
        from orchestra.ui.sse_client import BackendEventListener

        # 1) DarkiFloatingWidget._dispatch_character_request executes _on_character_payload on MainThread
        fake_resp_char = MagicMock()
        fake_resp_char.status_code = 200
        fake_resp_char.json.return_value = {
            "characters": [BUILTIN_CHARACTERS[k].to_dict() for k in ("jarvis", "darki", "anime")],
            "active": BUILTIN_CHARACTERS["jarvis"].to_dict(),
        }
        with patch.object(BackendEventListener, "start", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_sync_characters_from_server", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_speak_startup_greeting", lambda self: None), \
             patch.object(ChatBubblePopup, "load_recent_history", lambda self: None):
            w = DarkiFloatingWidget()
        try:
            with patch("orchestra.ui.floating_widget.requests.get", return_value=fake_resp_char):
                w._dispatch_character_request("GET")
                deadline = time.time() + 2.0
                while time.time() < deadline:
                    app.processEvents()
                    if len(w._characters_cache) == 3 and w._active_character.get("id") == "jarvis":
                        break
                    time.sleep(0.02)
            assert len(w._characters_cache) == 3
            assert w._active_character["id"] == "jarvis"
        finally:
            w.close()

        # 2) ChatBubblePopup.load_recent_history marshals history rendering to GUI thread
        fake_resp_hist = MagicMock()
        fake_resp_hist.status_code = 200
        fake_resp_hist.json.return_value = {
            "history": [
                {"role": "user", "content": "Thread ping", "timestamp": "2026-11-11T06:00:00"},
                {"role": "assistant", "content": "Thread pong", "model_used": "mock", "timestamp": "2026-11-11T06:00:01"},
            ]
        }
        with patch("orchestra.ui.chat_popup.requests.get", return_value=fake_resp_hist):
            pop = ChatBubblePopup()
            try:
                deadline = time.time() + 2.0
                while time.time() < deadline:
                    app.processEvents()
                    if len(pop.chat_history) == 2 and pop.scroll_layout.count() >= 2:
                        break
                    time.sleep(0.02)
                assert len(pop.chat_history) == 2
                assert pop.scroll_layout.count() >= 2
            finally:
                pop.close()

        # 3) _create_ui_dispatcher marshals background thread callbacks onto main thread
        qhost = QWidget()
        try:
            dispatch = _create_ui_dispatcher(qhost)
            observed_threads = []
            t = threading.Thread(target=lambda: dispatch(lambda: observed_threads.append(threading.current_thread().name)))
            t.start()
            t.join(timeout=1.0)
            deadline = time.time() + 2.0
            while time.time() < deadline and not observed_threads:
                app.processEvents()
                time.sleep(0.01)
            assert observed_threads == [threading.main_thread().name]
        finally:
            qhost.close()

    def test_desktop_icon_resolution_and_clean_user_display(self):
        app = _ensure_qapp()
        assert app is not None
        from orchestra.darki_main import _resolve_static_asset
        from orchestra.ui.chat_popup import ChatBubblePopup, _clean_user_display_text
        from orchestra.ui.floating_widget import DarkiFloatingWidget
        from orchestra.ui.sse_client import BackendEventListener

        # 1) Static favicon.ico and logo.png resolve reliably for desktop/tray/webview windows
        ico = _resolve_static_asset("favicon.ico")
        png = _resolve_static_asset("logo.png")
        assert ico is not None and ico.is_file()
        assert png is not None and png.is_file()

        # 2) _clean_user_display_text strips slash prefixes cleanly
        assert _clean_user_display_text("/system open notepad") == "open notepad"
        assert _clean_user_display_text("/open brave") == "brave"
        assert _clean_user_display_text("/agent summarize folder") == "summarize folder"
        assert _clean_user_display_text("tell me a joke") == "tell me a joke"

        # 3) ChatBubblePopup.load_recent_history and DarkiFloatingWidget.submit_command hide /system in display while keeping raw payload
        fake_resp_hist = MagicMock()
        fake_resp_hist.status_code = 200
        fake_resp_hist.json.return_value = {
            "history": [
                {"role": "user", "content": "/system open calculator", "timestamp": "2026-11-11T06:00:00"},
                {"role": "assistant", "content": "Opened calculator.", "model_used": "mock", "timestamp": "2026-11-11T06:00:01"},
            ]
        }
        with patch("orchestra.ui.chat_popup.requests.get", return_value=fake_resp_hist):
            pop = ChatBubblePopup()
            try:
                deadline = time.time() + 2.0
                while time.time() < deadline:
                    app.processEvents()
                    if len(pop.chat_history) == 2:
                        break
                    time.sleep(0.02)
                assert pop.chat_history[0]["text"] == "open calculator"
            finally:
                pop.close()

        with patch.object(BackendEventListener, "start", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_sync_characters_from_server", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_speak_startup_greeting", lambda self: None), \
             patch.object(ChatBubblePopup, "load_recent_history", lambda self: None):
            w = DarkiFloatingWidget()
            try:
                with patch.object(w, "_handle_chat") as mock_handle:
                    w.submit_command("/system type hello in notepad")
                assert w.chat_popup.chat_history[-1]["text"] == "type hello in notepad"
                mock_handle.assert_called_once_with("/system type hello in notepad", image_base64=None)
            finally:
                w.close()
