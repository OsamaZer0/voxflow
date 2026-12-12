# VoxFlow

**Low-latency, Wispr-Flow-class AI voice dictation, live streaming transcription, and voice Command Mode for Linux (Wayland / Hyprland / Omarchy).**

Designed specifically to nail **natural bilingual & code-switching speech** (such as Egyptian Arabic + English technical terminology) without forcing formal MSA or mangling English terms—while keeping your data under your control and running with your own Gemini / Groq API keys.

---

## Why VoxFlow?

Local ASR engines (`whisper.cpp`, Parakeet, Cohere Transcribe) are fast for English, but struggle heavily with mixed dialects and technical code-switching. VoxFlow bridges [Voxtype](https://voxtype.io) and Wayland/Hyprland with an async **Gemini + Groq** engine:

- **Dual Dictation Modes (with mutual exclusion):**
  - **Batch High-Accuracy (`Alt_R` hold / `Alt+Space`):** Compresses WAV → mono 16 kHz Opus (~11× smaller, ~250 ms) and streams over a pre-warmed IPv4 Keep-Alive connection to `gemini-3-flash-preview` (with automatic `gemini-3.5-flash-lite` and Groq `whisper-large-v3-turbo` + LLM cleanup failover).
  - **Live Streaming (`F9` toggle):** Captures 16 kHz PCM from `t=0` and streams 100 ms chunks over WebSocket to `gemini-transcribe-live-1` (`SMART` mode) with live interim previews inside the single Quickshell capsule.
- **Wispr Flow Productivity Suite Included:**
  - **Flow Styles (Per-App Tone):** Adapts formatting per focused Hyprland window (`whatsapp` → `very_casual`, `slack`/`discord` → `casual`, `gmail`/`obsidian` → `formal`, `antigravity`/`foot` → `code`).
  - **Auto Cleanup Levels:** `none` (verbatim), `light` (fillers & self-corrections), `medium` (concise + structured lists).
  - **Command Mode (`Alt+Shift+C`):** Highlight text in any app, speak an edit instruction (*"Summarize in 3 bullets"*, *"Make this formal"*, *"Translate"*), and paste the replacement in place.
  - **Voice Snippets & Personal Dictionary:** Expand spoken triggers (`"my email signature"` → full template) and learn corrections directly from history.
  - **IDE Filename Awareness:** Reads active editor/terminal titles safely to keep project filenames accurate.
  - **Audio Safe + Retry (`Shift+F9`):** Saves every recording locally before upload so voice input is never lost.
  - **VoxFlow Hub GUI (`voxflow-ui`):** PyQt6 desktop app for WPM/time-saved analytics, searchable history, raw-text recovery, per-app styles, snippets, scratchpad transforms, and audio/video file import.

---

## Architecture

```text
  Hyprland Keys (F9 / Alt_R / Alt+Shift+C / Shift+F9)
                        │
                        ▼
                 [ dictation-ctl ]  (mutual exclusion + selection reader)
          ┌─────────────┼──────────────┐
          ▼             ▼              ▼
  live-transcribe    voxtype     Command Mode
  (16kHz PCM WS)   (PipeWire+VAD)  (parec WAV)
          │             │              │
          │             └──────┬───────┘
          │                    ▼
          │         [ voxtype-proxy :18290 ]
          │           • ffmpeg Opus VoIP (~11x smaller)
          │           • IPv4 Keep-Alive + TLS pre-warmer
          │           • Gemini 3 Flash -> Lite -> Groq
          │           • Styles, Snippets, SQLite History
          ▼                    │
  Quickshell Single Capsule ◄──┘  ($XDG_RUNTIME_DIR/dictation-guide.json)
```

---

## Quick Start (Arch / Omarchy / Hyprland)

### Prerequisites
- Linux with PipeWire (`parec`), Wayland (`wl-copy`, `wl-paste`, `wtype`), `ffmpeg`, `python3` (`aiohttp`, `websockets`, `PyQt6`), and `voxtype` (optional `playerctl` for live media ducking).

### Install
```bash
git clone https://github.com/OsamaZer0/voxflow.git voxflow
cd voxflow
./install.sh
```

Configure your Gemini (and optional Groq fallback) key:
```bash
voxtype-keys set-gemini "YOUR_GEMINI_API_KEY"
# Optional Groq failover keys:
voxtype-keys add-groq "YOUR_GROQ_API_KEY" "Primary"
```

Add the keybindings from [`hyprland/bindings.example.lua`](hyprland/bindings.example.lua) to `~/.config/hypr/bindings.lua`, then reload Hyprland:
```bash
hyprctl reload && hyprctl configerrors
```

Launch the desktop hub anytime:
```bash
voxflow-ui
```

---

## Default Shortcuts

| Shortcut | Action |
| :--- | :--- |
| **`F9`** | Toggle **Live Transcribe** (real-time WebSocket streaming + live pill preview) |
| **`Right Alt` (hold)** | **Voice Dictation** Push-to-Talk (high-accuracy Opus + Gemini 3 Flash) |
| **`Alt + Space`** | Toggle **Voice Dictation** |
| **`Alt + Shift + C`** | **Command Mode** (speak an instruction to transform selected/last text) |
| **`Shift + F9`** | Retry & paste last saved recording |

---

## Comparison

| Feature | Local-Only Tools (`Voxtype`, `Handy`, `hyprwhspr`) | Wispr Flow (Commercial) | **VoxFlow** |
| :--- | :---: | :---: | :---: |
| Mixed Dialects (e.g. Egyptian Arabic + English) | Limited | Good | **High (Gemini 3 + Live)** |
| Live Streaming + Batch Modes | Partial | Cloud only | **Both (Unified HUD)** |
| Per-App Styles & Cleanup Levels | Rare | Yes | **Yes** |
| Command Mode & Transforms | Rare | Yes | **Yes** |
| Snippets, Dictionary & Auto-Learn | Basic | Yes | **Yes** |
| History, Raw Recovery & WPM Stats | Rare | Yes | **Yes (Local SQLite)** |
| Native Wayland / Hyprland / Quickshell | Yes | No Linux app | **Yes** |
| 100% Free / BYO API Keys / Open Source | Yes | Paid subscription | **Yes (MIT)** |

---

## Documentation & Tests

- Full feature reference & configuration guide: **[FEATURES.md](FEATURES.md)**
- Run automated test suite:
  ```bash
  python3 -m unittest discover -s tests -v
  ```

## License

[MIT](LICENSE)
