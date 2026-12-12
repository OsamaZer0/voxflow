# VoxFlow Features & Technical Reference

Every feature implemented in **VoxFlow**, how it works, and how to configure or invoke it.

---

## 1. Dual-Engine Dictation Pipeline

### A. Batch High-Accuracy Mode (`voxtype` → `voxtype-proxy`)
- **Compression & Audio Normalization (`voxflow/audio.py`):**
  - Converts 16 kHz WAV recordings to mono 16 kHz 24 kbps **OGG/Opus** using `ffmpeg -compression_level 0 -application voip` (~11× smaller uploads in ~250 ms).
  - Applies gentle voice filtering (`highpass=f=80,acompressor=threshold=-22dB:ratio=3:attack=5:release=50,volume=1.8`) so quiet laptop microphones remain clear without clipping.
- **Silence & Short-Audio Guard:**
  - Rejects clips shorter than `0.25s`, smaller than `2000` bytes, or below `silence_rms_threshold` (default `18.0`) locally in < 35 ms—preventing wasted API calls and silence hallucinations.
- **Persistent IPv4 Keep-Alive & TLS Pre-Warmer (`voxflow/proxy.py`):**
  - Uses `aiohttp.TCPConnector(family=socket.AF_INET, keepalive_timeout=120)` and a 50-second background keep-alive task so the first dictation avoids cold TCP/TLS handshake and IPv6 fallback delays.
- **Multi-Engine Failover (`voxflow/keys_cli.py`):**
  1. Primary: `gemini-3-flash-preview` (configurable `thinkingLevel`: `minimal` or `low`).
  2. Secondary Gemini failover: `gemini-3.5-flash-lite` on 404/429/500/503/timeout.
  3. Groq fallback: uploads compressed OGG to `whisper-large-v3-turbo` across a rotatable key pool, followed by `openai/gpt-oss-20b` LLM cleanup.

### B. Live Streaming Mode (`F9` → `voxflow/live.py`)
- Starts `parec` (16 kHz, 16-bit mono PCM) at `t=0` while opening an IPv4 WebSocket connection to **`gemini-transcribe-live-1`** in parallel, eliminating lost words at the start of speech.
- Applies configurable `2.5×` soft-clamped PCM gain (`mic_gain_live`).
- Streams 100 ms (`3200 B`) frames with `customVocabulary` and `mode: "SMART"` (or `"VERBATIM"` when `cleanup_level == "none"`).
- Updates the single Quickshell OSD capsule with live `interimInputTranscription` text as you speak, then sends `audioStreamEnd` on stop and pastes via `wl-copy` + `wtype`.
- **Media Ducking (`voxflow/media.py`):** Automatically pauses playing MPRIS players via `playerctl` (if installed) during Live Transcribe and resumes only those players on stop/cancel.

---

## 2. Unified Mutual-Exclusion Coordinator (`dictation-ctl`)
- Ensures **Voxtype**, **Live Transcribe**, and **Command Mode** never compete for the microphone or paste simultaneously.
- Starting any mode cleanly cancels/stops any other active recording mode first.
- Subcommands:
  - `dictation-ctl live-toggle`
  - `dictation-ctl voxtype <start|stop|toggle>`
  - `dictation-ctl command-toggle`
  - `dictation-ctl retry`
  - `dictation-ctl transcribe-file <path>`
  - `dictation-ctl learn <original> <edited>`

---

## 3. Single-Capsule Quickshell HUD (`quickshell/OsdSurface.qml`)
- Extends Voxtype's `dynamic-pill` Quickshell surface (`~/.local/share/voxtype/quickshell/OsdSurface.qml`)—no second floating window.
- Displays:
  - Animated waveform & clock during Voxtype Batch mode (`Alt_R` / `Alt+Space`).
  - Live streaming status + 1-line live interim text preview during `F9` Live Transcribe and `Alt+Shift+C` Command Mode.
  - A subtle, low-contrast shortcut legend inside the bottom of the pill:
    `F9 لايف  •  Alt_R مطوّل عادي  •  Alt+Shift+C أمر  •  Shift+F9 إعادة`

---

## 4. Wispr Flow Productivity Features

| Feature | Module / File | Details |
| :--- | :--- | :--- |
| **Flow Styles (Per-App Tone)** | `voxflow/context.py`, `voxflow/formatting.py`, `settings.json` | Reads `hyprctl activewindow -j` and applies category styles: `very_casual` (WhatsApp/Telegram — drops trailing period, light casing), `casual` (Discord/Slack), `formal` (Email/Obsidian), `code` (IDEs/Terminals). |
| **Auto Cleanup Levels** | `voxflow/formatting.py`, `settings.json` | Switch between `none` (verbatim), `light` (removes fillers & resolves self-corrections), and `medium` (tightens prose + formats lists). |
| **Command Mode** | `voxflow/ctl.py`, `POST /v1/command` | Reads highlighted selection (`wl-paste -p`, fallback clipboard / last dictation), records voice instruction (`Alt+Shift+C`), rewrites in place, and pastes replacement. |
| **Transforms** | `POST /v1/transform`, Hub UI | One-click or custom-prompt text rewriting (`polish`, `formal`, `summarize`, `prompt_engineer`). |
| **Voice Snippets** | `snippets.json`, `expand_snippets()` | Deterministic trigger-to-expansion replacement (exact phrase or multi-word boundary match). |
| **Personal Dictionary & Auto-Learn** | `dictionary.txt`, `voxflow/history.py` | Anti-hallucination spelling reference (`ONLY if heard`) + diff-based `learn_from_correction()` from the History UI or CLI. |
| **IDE Filename Awareness** | `extract_ide_files()` | Safely extracts visible filenames from IDE/terminal window titles (never reads file contents). |
| **Audio Safe & Retry** | `RECORDINGS_DIR`, `voxtype-retry` | Saves every recording to `latest.wav` / `latest_live.wav` and rotates the last 25 `rec_*.wav` clips; `Shift+F9` retries any failed clip. |
| **History, Recovery & Analytics** | `history.db`, `voxflow/history.py` | SQLite log of `raw_text` vs `final_text`, app, style, duration, latency, avg WPM, estimated minutes saved (vs 40 WPM typing), and daily streak. |
| **Scratchpad & File Import** | `voxflow/ui.py`, `POST /v1/transcribe-file` | Built-in editor tab for drafting/transforming + chunked transcription of `.wav`, `.mp3`, `.ogg`, `.m4a`, `.mp4`, `.mkv` files. |
| **VoxFlow Hub GUI** | `bin/voxflow-ui` (`PyQt6`) | 6-tab desktop dashboard for stats, history recovery, per-app styles, dictionary/snippets, scratchpad/import, API keys, and PipeWire mic selection. |

---

## 5. Configuration Files (`~/.config/voxtype/`)

- **`keys.json`**: Active engine (`gemini` / `groq`), `gemini_key`, `gemini_model`, `groq_model`, and `groq_keys` pool (`chmod 600`).
- **`settings.json`**: `cleanup_level`, `thinking_level`, `default_style`, `app_styles`, `transforms`, `mic_gain_batch`, `mic_gain_live`, `silence_rms_threshold`, `ide_context_enabled`, `auto_snippets_enabled`, `pause_media_in_live`.
- **`snippets.json`**: JSON map of `"spoken trigger": "expanded text"`.
- **`dictionary.txt`**: One custom word or name per line.

## 6. HTTP Endpoints (`127.0.0.1:18290`)

- `GET /health` — Health check.
- `POST /v1/audio/transcriptions` — OpenAI-compatible multipart WAV transcription endpoint.
- `POST /v1/command` — Command Mode (multipart audio + `source_text`, or JSON `instruction` + `source_text`).
- `POST /v1/transform` — JSON `{"text", "preset", "instruction"}`.
- `POST /v1/transcribe-file` — JSON `{"path"}` for chunked media file transcription.
