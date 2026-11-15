"""
OrchestraAI — Microphone, Hotkey & Multi-Tier STT Regression Tests
==================================================================
Covers root causes preventing spoken `"hi"` from reaching chat input across:
  1. STTEngine (non-discarding VAD calibration, short `"hi"` PTT, Groq SDK object
     handling, Faster-Whisper offline fallback, 48kHz->16kHz native resampling,
     and LocalMicCaptureSession tap/PTT modes).
  2. FastAPI Voice STT endpoints (/api/voice/transcribe, /api/voice/listen/*)
     registered before static "/" mount.
  3. Web UI (`app.js` in Node VM): visible mic controls without Web Speech API,
     PyWebView `--chat-window` local mic tap & PTT submit, Brave `'network'`
     failover in-flight, and wake-word short command `"Hey DARKI hi"`.
"""

import base64
import json
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from fastapi import HTTPException

from orchestra.voice import stt_engine as stt_mod


class TestSTTEngineFixes:
    """Backend STT fixes for spoken short words like 'hi' and quiet/native mics."""

    def test_vad_calibration_preserves_immediate_hi_speech(self):
        class ImmediateSpeechStream:
            def __init__(self, samplerate, channels, dtype, blocksize, callback):
                self.blocksize = blocksize
                self.callback = callback

            def __enter__(self):
                # Chunk 0: user says "hi" immediately at t=0.1s (RMS ~ 0.08)
                loud = np.full((self.blocksize, 1), 0.08, dtype=np.float32)
                self.callback(loud, self.blocksize, None, None)
                # Chunks 1..4: trailing silence (> 1.5s) to close utterance
                quiet = np.full((self.blocksize, 1), 0.001, dtype=np.float32)
                for _ in range(4):
                    self.callback(quiet, self.blocksize, None, None)
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        fake_sd = MagicMock()
        fake_sd.InputStream = ImmediateSpeechStream

        captured_buffers = []
        with patch.object(stt_mod, "_ensure_imports", return_value=True), \
             patch.object(stt_mod, "_sounddevice", fake_sd):
            stt = stt_mod.STTEngine(on_transcript=lambda _t: None)
            with patch.object(stt, "_transcribe_buffer", side_effect=lambda chunks: captured_buffers.append(list(chunks)) or True):
                stt.start(ptt_mode=False)
                deadline = time.time() + 2.0
                while time.time() < deadline and not captured_buffers:
                    time.sleep(0.02)
                stt.stop()

        assert len(captured_buffers) == 1
        assert stt._calibrating is False
        assert stt.speech_threshold <= 0.025
        first_chunk_peak = float(np.max(np.abs(captured_buffers[0][0])))
        assert first_chunk_peak >= 0.07

    def test_short_ptt_hi_groq_object_and_local_whisper_fallback(self):
        # 1. Groq returns Transcription(text="hi") object + short 0.14s quiet audio still normalizes & transcribes
        short_quiet = np.full(int(16000 * 0.14), 0.015, dtype=np.float32)
        wav_bytes = stt_mod.encode_wav_bytes(short_quiet, sample_rate=16000)

        fake_groq_client = MagicMock()
        fake_groq_client.audio.transcriptions.create.return_value = SimpleNamespace(text="hi")

        stt = stt_mod.STTEngine()
        with patch("orchestra.voice.stt_engine._resolve_groq_api_key", return_value="gsk-test-key"), \
             patch("groq.Groq", return_value=fake_groq_client):
            text, prov = stt.transcribe_wav_bytes(wav_bytes)
        assert text == "hi"
        assert prov == "groq"

        # 2. When Groq raises network/auth error, automatically falls back to local Faster-Whisper model
        fake_groq_client.audio.transcriptions.create.side_effect = RuntimeError("groq down")
        fake_local_model = MagicMock()
        fake_local_model.transcribe.return_value = ([SimpleNamespace(text=" hi ")], None)

        with patch("orchestra.voice.stt_engine._resolve_groq_api_key", return_value="gsk-test-key"), \
             patch("groq.Groq", return_value=fake_groq_client), \
             patch.object(stt, "_ensure_local_model", return_value=fake_local_model):
            text2, prov2 = stt.transcribe_audio(short_quiet)
        assert text2 == "hi"
        assert prov2 == "local"

    def test_native_sample_rate_fallback_and_resample_in_ptt(self):
        captured_arrays = []

        class Native48kStream:
            def __init__(self, samplerate, channels, dtype, blocksize, callback):
                self.samplerate = samplerate
                self.blocksize = blocksize
                self.callback = callback

            def __enter__(self):
                # Feed 0.25s of 48kHz audio (12000 samples)
                block = np.full((self.blocksize, 1), 0.09, dtype=np.float32)
                self.callback(block, self.blocksize, None, None)
                self.callback(block, self.blocksize, None, None)
                self.callback(block, self.blocksize, None, None)
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        def fake_input_stream(samplerate, channels, dtype, blocksize, callback):
            if samplerate == 16000:
                raise RuntimeError("Invalid sample rate 16000")
            return Native48kStream(samplerate, channels, dtype, blocksize, callback)

        fake_sd = MagicMock()
        fake_sd.InputStream.side_effect = fake_input_stream
        fake_sd.query_devices.return_value = {"default_samplerate": 48000.0}

        with patch.object(stt_mod, "_ensure_imports", return_value=True), \
             patch.object(stt_mod, "_sounddevice", fake_sd):
            stt = stt_mod.STTEngine()
            with patch.object(stt, "transcribe_audio", side_effect=lambda arr, vad_filter=False: (captured_arrays.append(arr) or "hi", "local")):
                stt.start(ptt_mode=True)
                time.sleep(0.15)
                stt.stop_ptt()
                if stt._thread:
                    stt._thread.join(timeout=2.0)

        assert len(captured_arrays) == 1
        # 0.3s of 48kHz resampled to 16kHz (~4800 samples)
        assert 4000 <= len(captured_arrays[0]) <= 5600

    def test_local_mic_capture_session_tap_vad_and_ptt(self):
        class FakeTapStream:
            def __init__(self, samplerate, channels, dtype, blocksize, callback):
                self.blocksize = blocksize
                self.callback = callback

            def __enter__(self):
                # 0.3s speech ("hi") followed by 1.3s silence to trigger auto-stop
                speech = np.full((self.blocksize, 1), 0.12, dtype=np.float32)
                silence = np.zeros((self.blocksize, 1), dtype=np.float32)
                for _ in range(3):
                    self.callback(speech, self.blocksize, None, None)
                for _ in range(13):
                    self.callback(silence, self.blocksize, None, None)
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        fake_sd = MagicMock()
        fake_sd.InputStream = FakeTapStream

        stt = stt_mod.STTEngine()
        with patch.object(stt_mod, "_ensure_imports", return_value=True), \
             patch.object(stt_mod, "_sounddevice", fake_sd), \
             patch.object(stt, "transcribe_audio", return_value=("hi", "local")):
            cap = stt_mod.LocalMicCaptureSession(stt_engine=stt)
            st = cap.start(mode="tap")
            assert st["state"] in ("listening", "processing", "done")
            deadline = time.time() + 3.0
            while time.time() < deadline:
                cur = cap.get_status()
                if cur["state"] == "done":
                    break
                time.sleep(0.03)
            final = cap.get_status()
            assert final["state"] == "done"
            assert final["transcript"] == "hi"
            assert final["provider"] == "local"


class TestServerVoiceSTTEndpoints:
    """FastAPI endpoints powering Web / Brave / PyWebView voice fallback."""

    def test_voice_stt_routes_registered_before_static_mount_and_transcribe_wav(self):
        import orchestra.server as srv

        routes = [getattr(r, "path", None) for r in srv.app.routes]
        for ep in ("/api/voice/transcribe", "/api/voice/listen/start", "/api/voice/listen/status", "/api/voice/listen/stop"):
            assert ep in routes
            assert routes.index(ep) < routes.index("/")

        samples = np.full(int(16000 * 0.25), 0.1, dtype=np.float32)
        wav_b64 = base64.b64encode(stt_mod.encode_wav_bytes(samples, 16000)).decode("ascii")

        fake_stt = MagicMock()
        fake_stt.SAMPLE_RATE = 16000
        fake_stt.transcribe_wav_bytes.return_value = ("hi", "groq")

        fake_mic = MagicMock()
        fake_mic.start.return_value = {"success": True, "state": "listening"}
        fake_mic.get_status.return_value = {"success": True, "state": "done", "transcript": "hi", "provider": "local"}
        fake_mic.stop.return_value = {"success": True, "state": "done", "transcript": "hi", "provider": "groq"}

        with patch.object(srv, "_get_web_stt_engine", return_value=fake_stt), \
             patch.object(srv, "_get_web_mic_session", return_value=fake_mic):
            res = srv.api_voice_transcribe(srv.TranscribeAudioRequest(audio_base64=f"data:audio/wav;base64,{wav_b64}", format="wav"))
            assert res == {"success": True, "transcript": "hi", "provider": "groq", "empty": False}

            with pytest.raises(HTTPException) as exc:
                srv.api_voice_transcribe(srv.TranscribeAudioRequest(audio_base64="", format="wav"))
            assert exc.value.status_code == 400

            assert srv.api_voice_listen_start(srv.VoiceListenStartRequest(mode="ptt"))["state"] == "listening"
            assert srv.api_voice_listen_status()["transcript"] == "hi"
            assert srv.api_voice_listen_stop()["transcript"] == "hi"


class TestWebUIMicFallbackNode:
    """Node VM verification of app.js voice capture in PyWebView & Brave error failover."""

    def test_app_js_mic_pywebview_and_brave_network_fallback(self):
        static_dir = Path(__file__).resolve().parent.parent / "orchestra" / "static"
        node_script = rf"""
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const STATIC_DIR = {json.dumps(str(static_dir))};
const rawAppJs = fs.readFileSync(path.join(STATIC_DIR, 'app.js'), 'utf8');
const patchedAppJs = rawAppJs.replace(/\}}\);\s*$/, '\nwindow.__VOICE_TEST__ = {{ matchWakeWordCommand }};\n}});');
const genUiMod = require(path.join(STATIC_DIR, 'generative_ui.js'));

function runScenario({{ hasSpeechApi, speechErrorCode, searchQuery, withWebAudio }}) {{
    const idMap = new Map();
    const makeEl = (tag, id = '') => {{
        const classes = new Set();
        const style = {{
            _props: {{}},
            setProperty(k, v) {{ this._props[k] = v; }},
            getPropertyValue(k) {{ return this._props[k] || ''; }},
        }};
        const el = {{
            tagName: tag.toUpperCase(),
            id,
            value: '',
            placeholder: 'Ask DARKI anything...',
            innerHTML: '',
            textContent: '',
            title: '',
            disabled: false,
            children: [],
            dataset: {{}},
            attrs: {{}},
            _listeners: {{}},
            style,
            classList: {{
                add(c) {{ classes.add(c); }},
                remove(c) {{ classes.delete(c); }},
                contains(c) {{ return classes.has(c); }},
                toggle(c, f) {{ if (f === undefined ? !classes.has(c) : f) classes.add(c); else classes.delete(c); }},
            }},
            setAttribute(k, v) {{ this.attrs[k] = String(v); }},
            getAttribute(k) {{ return this.attrs[k] || ''; }},
            appendChild(ch) {{ this.children.push(ch); return ch; }},
            remove() {{}},
            closest() {{ return null; }},
            scrollTo() {{}},
            addEventListener(ev, fn) {{ (this._listeners[ev] = this._listeners[ev] || []).push(fn); }},
            async dispatchEvent(evObj) {{
                for (const fn of (this._listeners[evObj.type] || [])) await fn(evObj);
            }},
            focus() {{}},
            querySelector() {{ return makeEl('div'); }},
            querySelectorAll() {{ return []; }},
            getBoundingClientRect() {{ return {{ left: 0, top: 0, width: 320, height: 180 }}; }},
        }};
        return el;
    }};

    const domListeners = {{}};
    const mockDoc = {{
        documentElement: makeEl('html'),
        body: makeEl('body'),
        hidden: false,
        defaultView: {{ innerWidth: 1280, innerHeight: 800 }},
        getElementById(id) {{
            if (!idMap.has(id)) idMap.set(id, makeEl('div', id));
            return idMap.get(id);
        }},
        createElement(tag) {{ return makeEl(tag); }},
        querySelector() {{ return null; }},
        querySelectorAll() {{ return []; }},
        addEventListener(ev, fn) {{ (domListeners[ev] = domListeners[ev] || []).push(fn); }},
    }};
    ['mic-btn', 'voice-toggle-btn', 'user-input', 'chat-form', 'chat-messages', 'welcome-screen', 'proactive-toast-container'].forEach(id => mockDoc.getElementById(id));

    const fetchCalls = [];
    let pollStep = 0;
    const mockFetch = async (url, init) => {{
        const body = init && init.body ? JSON.parse(init.body) : null;
        fetchCalls.push({{ url, body }});
        if (url === '/api/voice/listen/start') {{
            pollStep = 0;
            return {{ ok: true, json: async () => ({{ success: true, state: 'listening' }}) }};
        }}
        if (url === '/api/voice/listen/status') {{
            pollStep += 1;
            if (pollStep === 1) return {{ ok: true, json: async () => ({{ success: true, state: 'done', transcript: 'hi' }}) }};
            return {{ ok: true, json: async () => ({{ success: true, state: 'listening' }}) }};
        }}
        if (url === '/api/voice/listen/stop') {{
            return {{ ok: true, json: async () => ({{ success: true, state: 'done', transcript: 'hi' }}) }};
        }}
        if (url === '/api/voice/transcribe') {{
            return {{ ok: true, json: async () => ({{ success: true, transcript: 'hi', provider: 'groq' }}) }};
        }}
        if (url === '/api/chat/stream') {{
            const enc = new TextEncoder();
            let sent = false;
            const payload = 'event: done\ndata: {{"content":"Hey there!"}}\n\n';
            return {{
                ok: true,
                headers: {{ get: () => 'text/event-stream' }},
                body: {{ getReader: () => ({{ read: async () => sent ? {{ done: true }} : (sent = true, {{ done: false, value: enc.encode(payload) }}) }}) }},
            }};
        }}
        if (url === '/api/history') return {{ ok: true, json: async () => ({{ history: [] }}) }};
        if (url === '/api/keys') return {{ ok: true, json: async () => ({{ custom_keys: [] }}) }};
        if (url === '/api/status') return {{ ok: true, json: async () => ({{ providers: [], active_character: {{ id: 'darki', name: 'DARKI', theme: {{}} }} }}) }};
        if (url === '/api/character') return {{ ok: true, json: async () => ({{ characters: [], active: {{ id: 'darki', name: 'DARKI', theme: {{}} }} }}) }};
        return {{ ok: true, json: async () => ({{}}) }};
    }};

    function FakeSpeechRecognition() {{
        this.continuous = false;
        this.interimResults = false;
        this.lang = 'en-US';
        this.start = () => {{
            if (speechErrorCode) {{
                setTimeout(() => {{
                    if (this.onerror) this.onerror({{ error: speechErrorCode }});
                    if (this.onend) this.onend();
                }}, 15);
            }}
        }};
        this.stop = () => {{}};
    }}

    const context = {{
        console, setTimeout, clearTimeout, setInterval: () => 0, clearInterval,
        TextEncoder, TextDecoder, URL,
        Event: function(t) {{ this.type = t; this.preventDefault = () => {{}}; }},
        EventSource: function() {{ this.addEventListener = () => {{}}; }},
        btoa: (s) => Buffer.from(s, 'binary').toString('base64'),
        atob: (s) => Buffer.from(s, 'base64').toString('binary'),
        fetch: mockFetch,
        document: mockDoc,
        navigator: {{ clipboard: {{ writeText: async () => {{}} }} }},
        location: {{ hostname: '127.0.0.1', search: searchQuery || '' }},
        innerWidth: 1280,
        innerHeight: 800,
        addEventListener() {{}},
        window: {{}},
        OrchestraGenUI: genUiMod,
    }};
    if (withWebAudio) {{
        context.navigator.mediaDevices = {{
            getUserMedia: async () => ({{ getTracks: () => [{{ stop() {{}} }}] }}),
        }};
        context.AudioContext = function() {{
            this.sampleRate = 16000;
            this.currentTime = 0;
            this.destination = {{}};
            this.createOscillator = () => ({{ type: 'sine', frequency: {{ setValueAtTime() {{}}, exponentialRampToValueAtTime() {{}} }}, connect() {{}}, start() {{}}, stop() {{}} }});
            this.createGain = () => ({{ gain: {{ value: 1, setValueAtTime() {{}}, exponentialRampToValueAtTime() {{}} }}, connect() {{}}, disconnect() {{}} }});
            this.createMediaStreamSource = () => ({{ connect() {{}}, disconnect() {{}} }});
            this.createScriptProcessor = () => {{
                const proc = {{ connect() {{}}, disconnect() {{}}, onaudioprocess: null }};
                setTimeout(() => {{
                    if (proc.onaudioprocess) {{
                        const block = new Float32Array(2048);
                        block.fill(0.08);
                        proc.onaudioprocess({{ inputBuffer: {{ getChannelData: () => block }} }});
                    }}
                }}, 20);
                return proc;
            }};
            this.close = async () => {{}};
        }};
    }}
    if (hasSpeechApi) context.webkitSpeechRecognition = FakeSpeechRecognition;
    context.window = context;
    vm.createContext(context);
    vm.runInContext(patchedAppJs, context);
    return {{ context, mockDoc, domListeners, fetchCalls }};
}}

(async () => {{
    // Scenario A: PyWebView (--chat-window, no SpeechRecognition API) -> mic controls MUST remain visible and populate 'hi'
    const a = runScenario({{ hasSpeechApi: false, searchQuery: '?desktop=true' }});
    for (const fn of (a.domListeners['DOMContentLoaded'] || [])) await fn();
    await new Promise(r => setTimeout(r, 20));

    const micA = a.mockDoc.getElementById('mic-btn');
    const toggleA = a.mockDoc.getElementById('voice-toggle-btn');
    const inputA = a.mockDoc.getElementById('user-input');
    assert.notStrictEqual(micA.style.display, 'none', 'micBtn must stay visible in PyWebView');
    assert.notStrictEqual(toggleA.style.display, 'none', 'voiceToggleBtn must stay visible in PyWebView');

    // Tap to dictate "hi"
    await micA.dispatchEvent({{ type: 'click' }});
    await new Promise(r => setTimeout(r, 320));
    assert.strictEqual(inputA.value, 'hi', 'Tap mic must input transcribed "hi" into #user-input');
    assert(!a.fetchCalls.some(c => c.url === '/api/chat/stream'), 'Tap dictation should not auto-submit');

    // Hold >= 220ms (Push-to-Talk) and release -> auto-submits "hi" (clearing input after dispatch)
    inputA.value = '';
    const callsBeforePtt = a.fetchCalls.length;
    await micA.dispatchEvent({{ type: 'pointerdown', button: 0, pointerType: 'mouse' }});
    await new Promise(r => setTimeout(r, 270));
    assert(micA.classList.contains('ptt-holding'), 'micBtn should enter ptt-holding class while held');
    await micA.dispatchEvent({{ type: 'pointerup' }});
    await new Promise(r => setTimeout(r, 80));
    const pttChatCall = a.fetchCalls.slice(callsBeforePtt).find(c => c.url === '/api/chat/stream');
    assert(pttChatCall && pttChatCall.body.prompt === 'hi', 'PTT release must submit "hi" to /api/chat/stream');
    assert.strictEqual(inputA.value, '', 'Auto-submit consumes and clears #user-input cleanly');
    assert(!micA.classList.contains('recording') && !micA.classList.contains('ptt-holding'), 'micBtn resets visuals after PTT submit');

    // Scenario B: Brave browser where webkitSpeechRecognition fires 'network' error -> seamless failover fills 'hi'
    const b = runScenario({{ hasSpeechApi: true, speechErrorCode: 'network', searchQuery: '' }});
    for (const fn of (b.domListeners['DOMContentLoaded'] || [])) await fn();
    await new Promise(r => setTimeout(r, 20));
    const micB = b.mockDoc.getElementById('mic-btn');
    const toggleB = b.mockDoc.getElementById('voice-toggle-btn');
    const inputB = b.mockDoc.getElementById('user-input');
    await micB.dispatchEvent({{ type: 'click' }});
    await new Promise(r => setTimeout(r, 380));
    assert.strictEqual(inputB.value, 'hi', 'Brave network error must fail over seamlessly and transcribe "hi"');

    // Toggle wake-word button under SpeechRecognition 'network' error fails over without infinite restart spin
    await toggleB.dispatchEvent({{ type: 'click' }});
    await new Promise(r => setTimeout(r, 120));
    assert(toggleB.classList.contains('active'));
    await toggleB.dispatchEvent({{ type: 'click' }});
    assert(!toggleB.classList.contains('active'));

    // Scenario C: Browser getUserMedia WebAudio WAV capture -> POST /api/voice/transcribe -> inputs 'hi'
    const c = runScenario({{ hasSpeechApi: false, searchQuery: '', withWebAudio: true }});
    for (const fn of (c.domListeners['DOMContentLoaded'] || [])) await fn();
    await new Promise(r => setTimeout(r, 20));
    const micC = c.mockDoc.getElementById('mic-btn');
    const inputC = c.mockDoc.getElementById('user-input');
    await micC.dispatchEvent({{ type: 'click' }});
    await new Promise(r => setTimeout(r, 60));
    await micC.dispatchEvent({{ type: 'click' }});
    await new Promise(r => setTimeout(r, 60));
    assert.strictEqual(inputC.value, 'hi', 'Browser WebAudio WAV capture must transcribe "hi" via /api/voice/transcribe');
    assert(c.fetchCalls.some(x => x.url === '/api/voice/transcribe' && x.body.format === 'wav'));

    // Wake-word short query helper handles "Hey DARKI hi" instead of rejecting <=3 chars
    const wakeHi = b.context.__VOICE_TEST__.matchWakeWordCommand('Hey DARKI, hi!');
    assert.strictEqual(wakeHi.triggered, true);
    assert.strictEqual(wakeHi.query, 'hi!');
    console.log('WEB_VOICE_FALLBACK_OK');
}})().catch(err => {{ console.error(err); process.exit(1); }});
"""
        proc = subprocess.run(["node", "-e", node_script], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"Node voice fallback test failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        assert "WEB_VOICE_FALLBACK_OK" in proc.stdout
