# DARKI // HYBRID APPLICATION DESIGN SYSTEM (2026 BESPOKE EDITION)
*Locked Visual Identity, Palette, Typography, and Component Architecture*

---

## 1. Executive Philosophy & Vibe
* **Identity:** DARKI — Autonomous Cybernetic Intelligence Monolith.
* **Aesthetic Standard:** Awwwards-grade Swiss editorial brutalism (inspired by USTA Agency, Teenage Engineering, and Porsche Design) fused with modern Windows 11 Fluent micro-interactions.
* **Form Factor (Option 3 Hybrid):**
  1. **Floating Communicator Monolith:** High-speed, keyboard-driven floating window (`ALT+SPACE`) with 12px squircle geometry, 1px hairlines, and living organic wave mascot.
  2. **Desktop Mascot Companion:** 100% transparent, floating, draggable organic wave orb mascot with live microphone audio reactivity and procedural capsule-eye blinking.
  3. **Studio & Settings Console:** Full-featured, modern multi-tab management studio powered by `PyQt6-Fluent-Widgets` (acrylic dark material, card groups, smooth transitions).
  4. **Proactive Top HUD:** Sleek top-center sliding status and notification pill for timers, alerts, and proactive intelligence.

---

## 2. Master Color Palette (The Obsidian & Electric Orange Matrix)

| Token Name | Hex / RGBA | Role / Usage |
| :--- | :--- | :--- |
| `--bg-void` | `#07080A` | Deepest background void (pure obsidian with cold slate tint) |
| `--surface-monolith` | `#0D0E13` | Floating communicator window surface (smoked glass look) |
| `--surface-card` | `#15171F` | Elevated cards, dialog groups, input containers |
| `--surface-hover` | `#1C1F2B` | Hover state for interactive items, list rows, and ghost buttons |
| `--accent-primary` | `#FF5B00` | Electric Hyper-Orange: Send button, active switches, audio wave, focal points |
| `--accent-glow` | `rgba(255, 91, 0, 0.22)` | Subtle atmospheric radial glow around active elements |
| `--accent-subtle` | `rgba(255, 91, 0, 0.08)` | Background tint for selected items or badges |
| `--signal-emerald` | `#10B981` | System online, task completed, security active, healthy telemetry |
| `--signal-amber` | `#F59E0B` | Thinking state, warnings, background task in progress |
| `--ink-chalk` | `#F4F4F6` | Primary high-contrast text, dialogue body, main headings |
| `--ink-muted` | `#8E929E` | Secondary captions, timestamps, descriptions |
| `--ink-telemetry` | `#71717A` | Monospaced technical parameters, shortcuts, status codes |
| `--hairline-border` | `rgba(255, 255, 255, 0.08)` | Standard 1.0px hairline border across all surfaces and cards |
| `--hairline-hover` | `rgba(255, 255, 255, 0.22)` | Interactive border state on hover |

---

## 3. Typography Hierarchy

All typography is strictly governed by dual typefaces loaded with anti-aliasing:

* **Primary Editorial Display / Body:**
  * **Family:** `Inter`, `Segoe UI Variable Display`, or `Segoe UI`
  * **H1 / Hero Title:** `20px` – `22px` (Medium weight, letter-spacing `-0.5px`)
  * **H2 / Section Title:** `14px` (SemiBold weight, letter-spacing `0px`)
  * **Body / Dialogue:** `13px` – `14px` (Regular weight, line-height `1.45`)
  * **Action / Button Text:** `11.5px` (Bold Uppercase or Medium, letter-spacing `0.5px`)
* **Technical Monospace / Telemetry:**
  * **Family:** `JetBrains Mono`, `Geist Mono`, or `Consolas`
  * **Header Brand Tag:** `11px` Bold (`letter-spacing: 4px`, e.g. `DARKI // 01`)
  * **Status & Hotkeys:** `9.5px` – `10.5px` Regular (`[ALT+SPACE]`, `[● SYS.READY]`)
  * **Tool Execution Logs:** `11px` Regular (`[EXEC]`, `[TOOL.CALL]`, timestamps)

---

## 4. Component Standards

### A. Main Floating Communicator (`chat_popup.py`)
* **Geometry:** Rectangular 12px rounded squircle, 460px width, 680px height.
* **Border:** Strict 1.0px hairline at `rgba(255, 255, 255, 0.08)` with a subtle 0.5px top highlight at `rgba(255, 255, 255, 0.14)`. Zero faux-phone notches or skeuomorphic camera cutouts.
* **Header Bar:**
  * Left: `DARKI // 01` (monospaced) + `[● #FF5B00 // SYS.READY]`
  * Right: `[ALT+SPACE]` badge + `[⚙ STUDIO]` button + `[—]` + `[✕]`
  * Dragging: Entire header bar supports smooth click-and-drag.
* **Idle Hero Stage:**
  * Centered 160px living Organic Wave Mascot Orb (`#FF5B00` + obsidian core + blinking white capsule eyes).
  * 3 hairline quick-action rows below mascot (e.g. `→ Focus Session (25m)`, `→ Analyze Current Screen`, `→ Review System Health`).
* **Active Chat Stream:**
  * User messages: Right-aligned, minimal `#15171F` card with subtle titanium border.
  * DARKI messages: Left-aligned, accompanied by the 28px transparent wave orb avatar, editorial typography.
  * Tool Execution Cards: 1px wireframe cards displaying sequential tool runs with green status checks.
* **Flush Bottom Dock:**
  * Integrated single-line text input with ghost placeholder `Ask DARKI anything...`.
  * Live dynamic `#FF5B00` audio oscilloscope wave reflecting microphone input.
  * Action Buttons: Mic toggle button and solid `#FF5B00` `SEND →` capsule button.

### B. Fluent Settings & Studio Console (`dialogs.py`)
* **Engine:** Built with `qfluentwidgets` (`FluentWindow`, `Pivot`, `SettingCardGroup`, `SwitchSettingCard`, `OptionsSettingCard`, `ExpandSettingCard`, `PrimaryPushButton`).
* **Theme Styling:** `setTheme(Theme.DARK)` and `setThemeColor('#FF5B00')`.
* **Sidebar / Navigation Tabs:**
  1. `🧠 Intelligence & Models`: LLM provider picker (Groq, OpenAI, Ollama), model names, temperature slider.
  2. `⚡ Autonomy & Tools`: Vision observer toggle, GUI automation, bash execution safety switch.
  3. `🎙️ Voice & Audio`: TTS voice picker (Kokoro / Edge), speech rate, mic volume threshold, sound cues.
  4. `🎨 Display & Hotkeys`: Hotkey reassignment (`ALT+SPACE`, `ALT+S`), mascot size & opacity.
  5. `🛡️ Security & Memory`: Session database stats, Vector Vault status, Intruder Guard.

### C. Desktop Floating Mascot (`character_stage.py` & `floating_widget.py`)
* **Visual Form:** 100% transparent, background-free Organic Wave Orb.
* **Interactions:**
  * Single-click: Toggles Communicator window (`ALT+SPACE`).
  * Double-click: Launches the Fluent Settings & Studio Console.
  * Right-click: Minimalist context menu (`Mute Voice`, `Quick Vision`, `Settings`, `Exit`).

---

## 5. Development & Invariant Rules
1. **Never Break Backend Logic:** All PyQt signals (`clicked.connect`, `textChanged`, `returnPressed`), tool planners, worker threads, and memory vaults must remain 100% operational.
2. **Zero Faux Cutouts:** No phone cutouts, camera circles, or blue/brown chat bubbles.
3. **Strict 60 FPS Performance:** All paint events in custom widgets (particle web, wave orb, oscilloscope) must use integer-precomputed coordinates and optimized QPainter paths with `<1%` CPU utilization.
