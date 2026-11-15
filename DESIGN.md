# DARKI // DESIGN SYSTEM (2026 FLAGSHIP EDITION)
*Dark Smoked Crystal Glassmorphism + Iridescent Chromatic Prism Architecture*

---

## 1. Executive Aesthetic Standard
* **Visual Identity:** Dark Smoked Crystal Glassmorphism fused with 60 FPS Rotating Iridescent Chromatic Rainbow Light Rings (optical dispersion of cyan, magenta, violet, amber, and specular white flare).
* **Reference Benchmark:** Apple visionOS spatial depth + USTA Agency Swiss editorial brutalism + Raycast AI / Linear command stream.
* **Core Primitives:**
  1. **Smoked Crystal Containers (`SmokedCrystalFrame` / `SpatialGlassFrame`):** Layered translucent dark glass (`rgba(18, 20, 26, 0.85)` to `rgba(10, 12, 16, 0.94)`), continuous squircle curvature, and a crisp 1.0px top-edge specular highlight (`rgba(255, 255, 255, 0.16)`).
  2. **Iridescent Prism Rings (`PrismRingWidget` / `paint_prism_ring`):** 60 FPS rotating conical rainbow light dispersion ring inside dark recessed circular wells with caustic bloom and directional white specular hot-spots.
  3. **Command-Stream Architecture:** Full-width prompt & response cards with rich Markdown / HTML typography, model badges (`[GPT-OSS 120B · Groq]`), and hover action strips (`[📋 Copy]`, `[🔊 Speak]`).
  4. **Collapsible Tool Execution Cards (`ToolExecutionCard`):** 1px glass status badge (`⚡ Launched YouTube` · `✓ 120ms` · `▾ Details`) replacing bulky walls of raw execution stdout.
  5. **Grounded Mascot Integration:** Soft downward atmospheric radial HUD reflection meeting an upward rotating chromatic prism aura beneath the companion to fuse window and mascot onto one desktop plane.

---

## 2. Master Color Matrix

| Token Name | Hex / RGBA | Role / Usage |
| :--- | :--- | :--- |
| `--bg-void` | `#07080A` | Deepest background void (pure obsidian with cold slate tint) |
| `--surface-smoked` | `rgba(18, 20, 26, 0.85)` | Main communicator smoked crystal surface |
| `--surface-card-user` | `rgba(20, 24, 34, 0.92)` | Elevated user prompt command cards |
| `--surface-card-bot` | `rgba(13, 15, 22, 0.94)` | Elevated AI assistant response cards |
| `--prism-flare` | `#FFFFFF` | Intense pure white caustic hot-spot / flare |
| `--prism-cyan` | `#00F2FE` / `#38BDF8` | Electric ice cyan in prism dispersion |
| `--prism-magenta` | `#EC4899` / `#D946EF` | Neon magenta / violet in chromatic refraction |
| `--prism-orange` | `#FF5B00` | Electric hyper-orange focal accent and send action |
| `--prism-amber` | `#F59E0B` | Warm golden glint in prism ring & reminder borders |
| `--prism-emerald` | `#10B981` | Execution latency badge & healthy system telemetry |
| `--ink-chalk` | `#F4F4F6` | Primary high-contrast dialogue text and headings |
| `--ink-muted` | `#94A3B8` | Secondary metadata tags, timestamps, descriptions |
| `--hairline-specular` | `rgba(255, 255, 255, 0.16)` | Top-edge directional specular highlight |
| `--hairline-border` | `rgba(255, 255, 255, 0.08)` | Standard 1.0px hairline perimeter |

---

## 3. Typography Hierarchy

* **Editorial Display & Command Stream:**
  * **Family:** `Segoe UI`, `Inter`, `SF Pro Text`, `Arial`, sans-serif
  * **H1 / Brand Tag:** `10.5px` Bold (`letter-spacing: 3.5px`, e.g. `DARKI // 01`)
  * **Body / Dialogue:** `13px` – `14px` (Regular weight, line-height `1.5`)
  * **User Prompt:** `13px` (Medium weight, high contrast)
  * **Code Spans:** `11px` (`Consolas`, `JetBrains Mono`, `monospace`, with `#38BDF8` tint)
* **Status & Telemetry:**
  * **Family:** `JetBrains Mono`, `Segoe UI`, `Consolas`
  * **Keycaps:** `8.5px` Bold (`[ ALT + SPACE ]`, dynamic auto-scaled width)
  * **Model Badges:** `7.5px` Bold (`[GPT-OSS 120B · Groq]`)
  * **Latency Pills:** `8.0px` Bold (`✓ 120ms`)

---

## 4. Key Component Blueprints

### A. Rotating Iridescent Prism Ring (`PrismRingWidget`)
* **Geometry:** Circular widget (16px, 32px, 36px, or 42px).
* **Layers:**
  1. Deep obsidian recessed circular groove (`#06070A` to `#12161E`).
  2. Rotating `QConicalGradient` with 10-stop spectral rainbow sequence.
  3. Soft chromatic bloom stroke (`width = radius * 0.20`).
  4. Crisp caustic line (`width = radius * 0.10`).
  5. Directional white specular flare hot-spot (`QRadialGradient` at current angle).
  6. Inner smoked crystal button disc with top specular arc.
  7. Center vector glyph / icon.

### B. Full-Width Command Stream (`CommandStreamCard`)
* **Layout:** Full-width structured command cards (abandoning mobile SMS bubbles and checkmarks).
* **User Query:** Top card tagged `YOU` with timestamp.
* **Assistant Response:** Smoked crystal card with `DARKI` avatar, model badge, rendered Markdown/HTML, and hover action buttons (`[📋 Copy]`, `[🔊 Speak]`).
* **Tool Executions:** Collapsible `ToolExecutionCard` showing single-line summary (`⚡ Launched YouTube` · `✓ 120ms` · `▾ Details`) and expandable dark terminal view.

### C. Smoked Crystal Input Dock
* **Base:** Capsule frame (`radius = 22px`) with 1px top specular hairline.
* **Audio Visualizer:** 7 dynamic chromatic equalizer bars reacting to microphone RMS energy.
* **Action Button:** Capsule button with directional prompt action (`SEND →`).

### D. Grounded Desktop Companion
* **Aura:** Rotating chromatic prism ground ring (`radius_x = s * 0.44`, `radius_y = s * 0.14`) beneath the mascot.
* **Contact Shadow:** Multi-stop radial obsidian falloff (`rgba(0,0,0,0.6)` to `rgba(0,0,0,0)`).
* **HUD Coupling:** Monolith frame casts a soft downward radial glow to physically anchor the companion to the window.
