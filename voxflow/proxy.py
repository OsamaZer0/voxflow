"""Async IPv4 Keep-Alive dictation proxy: Batch ASR, Command Mode, Transforms, and File Import."""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web

from .audio import (
    compress_to_ogg,
    save_audio_sync,
    transcode_media_file_to_ogg_chunks,
    wav_metrics,
)
from .config import (
    DEFAULT_GEMINI_MODEL,
    GEMINI_FALLBACK_MODEL,
    GROQ_CLEANUP_MODEL,
    RECORDINGS_DIR,
    load_dictionary,
    load_keys,
    load_settings,
    load_snippets,
    save_keys,
)
from .context import get_active_context
from .formatting import (
    apply_flow_style,
    build_command_prompt,
    build_dictation_prompt,
    expand_snippets,
)
from .history import log_dictation

PORT = 18290
HTTP_KEY: web.AppKey[aiohttp.ClientSession] = web.AppKey("http", aiohttp.ClientSession)
WARMER_KEY: web.AppKey[asyncio.Task[None]] = web.AppKey("warmer", asyncio.Task)
COOLDOWN_KEY: web.AppKey[dict[str, float]] = web.AppKey("cooldown", dict)
GEMINI_RATE_LIMIT_COOLDOWN_SECS = 180.0


def log(msg: str) -> None:
    sys.stderr.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    sys.stderr.flush()


def notify(title: str, message: str, urgency: str = "normal") -> None:
    try:
        subprocess.Popen(["notify-send", "-a", "VoxFlow", "-u", urgency, title, message])
    except Exception:
        pass


async def call_gemini(
    session: aiohttp.ClientSession,
    prompt: str,
    gemini_key: str,
    model: str,
    audio_bytes: bytes | None = None,
    mime_type: str = "audio/ogg",
    thinking_level: str = "minimal",
    timeout_secs: float = 20.0,
) -> str:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key.strip()}"
    parts: list[dict[str, Any]] = [{"text": prompt}]
    if audio_bytes is not None:
        parts.append({"inlineData": {"mimeType": mime_type, "data": base64.b64encode(audio_bytes).decode("utf-8")}})

    gen_cfg: dict[str, Any] = {"temperature": 0.0}
    if "gemini-3" in model and "3.5" not in model:
        lvl = thinking_level if thinking_level in ("minimal", "low") else "minimal"
        gen_cfg["thinkingConfig"] = {"thinkingLevel": lvl}

    async def _post(cfg_block: dict[str, Any]) -> tuple[int, str]:
        payload = {"contents": [{"parts": parts}], "generationConfig": cfg_block}
        async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=timeout_secs)) as resp:
            return resp.status, await resp.text()

    status, body = await _post(gen_cfg)
    if status == 400 and "thinkingConfig" in gen_cfg:
        status, body = await _post({"temperature": 0.0})

    if status != 200:
        raise RuntimeError(f"HTTP {status}: {body[:180]}")

    res = json.loads(body)
    candidates = res.get("candidates") or []
    if not candidates:
        return ""
    out_parts = candidates[0].get("content", {}).get("parts") or []
    return "".join(p.get("text", "") for p in out_parts).strip()


async def gemini_with_failover(
    session: aiohttp.ClientSession,
    prompt: str,
    gemini_key: str,
    primary_model: str,
    *,
    audio_bytes: bytes | None = None,
    mime_type: str = "audio/ogg",
    thinking_level: str = "minimal",
    timeout_secs: float = 20.0,
    cooldowns: dict[str, float] | None = None,
) -> tuple[str, str]:
    models = [primary_model]
    if GEMINI_FALLBACK_MODEL not in models:
        models.append(GEMINI_FALLBACK_MODEL)

    now = time.monotonic()
    active_models = [m for m in models if not cooldowns or cooldowns.get(m, 0.0) <= now]
    if not active_models:
        raise RuntimeError("All Gemini models are in 429 cooldown")

    last_err: Exception | None = None
    for idx, model in enumerate(active_models):
        t0 = time.monotonic()
        try:
            text = await call_gemini(
                session,
                prompt,
                gemini_key,
                model,
                audio_bytes=audio_bytes,
                mime_type=mime_type,
                thinking_level=thinking_level,
                timeout_secs=timeout_secs,
            )
            ms = int((time.monotonic() - t0) * 1000)
            log(f"Gemini ({model}) succeeded in {ms}ms ({len(text)} chars)")
            return text, model
        except Exception as e:
            err_msg = str(e) or type(e).__name__
            log(f"Gemini ({model}) error: {err_msg}")
            if cooldowns is not None and "HTTP 429" in err_msg:
                cooldowns[model] = time.monotonic() + GEMINI_RATE_LIMIT_COOLDOWN_SECS
            last_err = e
            if idx + 1 < len(active_models):
                continue
            raise
    if last_err:
        raise last_err
    return "", primary_model


async def groq_transcribe(
    session: aiohttp.ClientSession,
    audio_bytes: bytes,
    mime_type: str,
    filename: str,
    api_key: str,
    model: str,
    prompt_hint: str,
) -> tuple[int, str]:
    form = aiohttp.FormData()
    form.add_field("model", model)
    form.add_field("prompt", prompt_hint)
    form.add_field("file", audio_bytes, filename=filename, content_type=mime_type)
    headers = {"Authorization": f"Bearer {api_key.strip()}", "User-Agent": "VoxFlow/1.0"}
    async with session.post(
        "https://api.groq.com/openai/v1/audio/transcriptions",
        data=form,
        headers=headers,
        timeout=aiohttp.ClientTimeout(total=30),
    ) as resp:
        return resp.status, await resp.text()


async def groq_chat(
    session: aiohttp.ClientSession,
    system_prompt: str,
    user_text: str,
    api_key: str,
    *,
    raise_on_error: bool = False,
) -> str:
    payload = {
        "model": GROQ_CLEANUP_MODEL,
        "temperature": 0.0,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
    }
    headers = {"Authorization": f"Bearer {api_key.strip()}", "User-Agent": "VoxFlow/1.0"}
    async with session.post(
        "https://api.groq.com/openai/v1/chat/completions",
        json=payload,
        headers=headers,
        timeout=aiohttp.ClientTimeout(total=18),
    ) as resp:
        if resp.status != 200:
            body = await resp.text()
            if raise_on_error:
                raise RuntimeError(f"Groq Chat HTTP {resp.status}: {body[:180]}")
            return user_text
        res_json = await resp.json()
        return (res_json["choices"][0]["message"]["content"] or "").strip() or user_text


async def _groq_transcribe_with_rotation(
    session: aiohttp.ClientSession,
    cfg: dict[str, Any],
    audio_bytes: bytes,
    mime_type: str,
    filename: str,
    prompt_hint: str,
) -> tuple[str, str, str] | None:
    """Try Groq Whisper across configured keys; returns (text, model, winning_key) or None."""
    groq_keys = [k for k in cfg.get("groq_keys", []) if k.get("key", "").strip()]
    if not groq_keys:
        return None
    groq_model = cfg.get("groq_model", "whisper-large-v3-turbo")
    active_idx = cfg.get("active_groq_index", 0) % len(groq_keys)

    for _ in range(len(groq_keys)):
        kentry = groq_keys[active_idx]
        kname = kentry.get("name", f"Key #{active_idx+1}")
        kval = kentry.get("key", "")
        try:
            status, resp_text = await groq_transcribe(
                session, audio_bytes, mime_type, filename, kval, groq_model, prompt_hint
            )
            if status == 200:
                asr_text = (json.loads(resp_text).get("text") or "").strip()
                cfg["active_groq_index"] = active_idx
                save_keys(cfg)
                return asr_text, groq_model, kval
            log(f"Groq Error {status} on '{kname}': {resp_text[:150]}")
            if status in (429, 401, 500, 503):
                active_idx = (active_idx + 1) % len(groq_keys)
                continue
            return None
        except Exception as e:
            log(f"Groq error on '{kname}': {e}")
            active_idx = (active_idx + 1) % len(groq_keys)
    return None


async def _groq_chat_with_rotation(
    session: aiohttp.ClientSession,
    cfg: dict[str, Any],
    system_prompt: str,
    user_text: str,
) -> tuple[str, str]:
    groq_keys = [k for k in cfg.get("groq_keys", []) if k.get("key", "").strip()]
    if not groq_keys:
        raise RuntimeError("No Groq API keys configured")
    active_idx = cfg.get("active_groq_index", 0) % len(groq_keys)
    last_err: Exception | None = None

    for _ in range(len(groq_keys)):
        kentry = groq_keys[active_idx]
        kval = kentry.get("key", "")
        try:
            out = await groq_chat(session, system_prompt, user_text, kval, raise_on_error=True)
            cfg["active_groq_index"] = active_idx
            save_keys(cfg)
            return out, GROQ_CLEANUP_MODEL
        except Exception as e:
            last_err = e
            active_idx = (active_idx + 1) % len(groq_keys)
    raise last_err or RuntimeError("Groq chat failed on all keys")


def _finalize_dictation(raw_text: str, ctx: dict[str, Any], settings: dict[str, Any]) -> str:
    text = raw_text.strip()
    if not text:
        return ""
    if settings.get("auto_snippets_enabled", True):
        snippets = load_snippets()
        text = expand_snippets(text, snippets)
    text = apply_flow_style(text, str(ctx.get("style") or "formal"))
    return text


async def handle_health(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok", "service": "voxflow-smart-dictation-proxy"})


async def handle_transcribe(request: web.Request) -> web.Response:
    t_req = time.monotonic()
    body = await request.read()
    saved_file, wav_bytes = await asyncio.to_thread(save_audio_sync, body)
    if saved_file:
        log(f"Recording saved to {saved_file} ({len(wav_bytes or b'')} bytes)")

    settings = load_settings()
    if not wav_bytes or len(wav_bytes) < 2000:
        return web.json_response({"text": ""})

    dur_secs, rms = wav_metrics(wav_bytes)
    silence_thresh = float(settings.get("silence_rms_threshold", 18.0))
    if dur_secs < 0.25 or rms < silence_thresh:
        log(f"Skipping near-silent audio (dur={dur_secs:.2f}s rms={rms:.1f})")
        return web.json_response({"text": ""})

    gain_batch = float(settings.get("mic_gain_batch", 1.8))
    (audio_bytes, mime_type, filename), ctx = await asyncio.gather(
        compress_to_ogg(wav_bytes, gain=gain_batch),
        get_active_context(settings),
    )
    dictionary = load_dictionary()
    cleanup_level = str(settings.get("cleanup_level", "light"))
    thinking_level = str(settings.get("thinking_level", "minimal"))
    prompt = build_dictation_prompt(ctx, dictionary, cleanup_level=cleanup_level, is_text_cleanup=False)

    log(
        f"Prepared {mime_type} ({len(audio_bytes)}B, {len(wav_bytes)/max(1, len(audio_bytes)):.1f}x smaller) "
        f"| app={ctx['app']} style={ctx['style']} cleanup={cleanup_level}"
    )

    session = request.app[HTTP_KEY]
    cooldowns = request.app[COOLDOWN_KEY]
    cfg = load_keys()
    engine = cfg.get("engine", "gemini")
    raw_text: str | None = None
    used_engine = engine
    used_model = ""

    if engine == "gemini":
        gem_key = cfg.get("gemini_key", "").strip()
        gem_model = cfg.get("gemini_model", DEFAULT_GEMINI_MODEL)
        if gem_key:
            try:
                raw_text, used_model = await gemini_with_failover(
                    session,
                    prompt,
                    gem_key,
                    gem_model,
                    audio_bytes=audio_bytes,
                    mime_type=mime_type,
                    thinking_level=thinking_level,
                    timeout_secs=18.0,
                    cooldowns=cooldowns,
                )
            except Exception as e:
                log(f"Gemini failed ({str(e) or type(e).__name__}). Falling back to Groq...")

    if raw_text is None:
        prompt_hint = "Hello! دي محادثة باللغة الإنجليزية والعامية المصرية. " + ", ".join(dictionary[:15])
        groq_res = await _groq_transcribe_with_rotation(
            session, cfg, audio_bytes, mime_type, filename, prompt_hint
        )
        if groq_res is not None:
            asr_text, groq_model, winning_key = groq_res
            if cleanup_level != "none" and asr_text:
                clean_prompt = build_dictation_prompt(
                    ctx, dictionary, cleanup_level=cleanup_level, is_text_cleanup=True
                )
                try:
                    raw_text = await groq_chat(session, clean_prompt, asr_text, winning_key)
                except Exception:
                    raw_text = asr_text
            else:
                raw_text = asr_text
            used_engine = "groq"
            used_model = groq_model
            log(f"Groq dictation succeeded ({len(raw_text)} chars)")

    if raw_text is not None:
        final_text = _finalize_dictation(raw_text, ctx, settings)
        latency_ms = int((time.monotonic() - t_req) * 1000)
        await asyncio.to_thread(
            log_dictation,
            mode="batch",
            engine=used_engine,
            model=used_model,
            raw_text=raw_text,
            final_text=final_text,
            app_class=str(ctx.get("app") or ""),
            style=str(ctx.get("style") or ""),
            cleanup_level=cleanup_level,
            duration_ms=int(dur_secs * 1000),
            latency_ms=latency_ms,
        )
        return web.json_response({"text": final_text})

    failed_target = RECORDINGS_DIR / "last_failed.wav"
    if saved_file and saved_file.exists():
        try:
            failed_target.write_bytes(saved_file.read_bytes())
        except OSError:
            pass

    notify(
        "⚠️ فشل التحويل - التسجيل محفوظ",
        "تعذر الاتصال بـ Gemini و Groq. اضغط Shift+F9 لإعادة المحاولة.",
        "critical",
    )
    return web.json_response(
        {"error": {"message": "Transcription failed on all engines. Audio preserved."}},
        status=503,
    )


async def handle_command(request: web.Request) -> web.Response:
    """Command Mode: apply spoken instruction (from WAV upload) or text instruction to source_text."""
    t_req = time.monotonic()
    content_type = request.headers.get("Content-Type", "")
    settings = load_settings()
    cfg = load_keys()
    session = request.app[HTTP_KEY]

    source_text = ""
    instruction_text: str | None = None
    wav_bytes: bytes | None = None

    if "application/json" in content_type:
        data = await request.json()
        source_text = str(data.get("source_text") or "")
        instruction_text = str(data.get("instruction") or "").strip() or None
    else:
        reader = await request.multipart()
        async for part in reader:
            if part.name == "source_text":
                source_text = await part.text()
            elif part.name == "instruction":
                instruction_text = (await part.text()).strip() or None
            elif part.name == "file":
                wav_bytes = await part.read()

    audio_bytes: bytes | None = None
    mime_type = "audio/ogg"
    dur_secs = 0.0
    if wav_bytes:
        dur_secs, rms = wav_metrics(wav_bytes)
        if dur_secs < 0.2 or rms < float(settings.get("silence_rms_threshold", 18.0)):
            return web.json_response({"text": ""})
        audio_bytes, mime_type, _ = await compress_to_ogg(wav_bytes, gain=float(settings.get("mic_gain_batch", 1.8)))

    if not instruction_text and not audio_bytes:
        return web.json_response({"error": {"message": "Missing instruction or audio"}}, status=400)

    prompt = build_command_prompt(source_text, instruction_text)
    gem_key = cfg.get("gemini_key", "").strip()
    gem_model = cfg.get("gemini_model", DEFAULT_GEMINI_MODEL)
    cooldowns = request.app[COOLDOWN_KEY]

    result_text: str | None = None
    used_engine = "gemini"
    used_model = gem_model

    if gem_key:
        try:
            result_text, used_model = await gemini_with_failover(
                session,
                prompt,
                gem_key,
                gem_model,
                audio_bytes=audio_bytes,
                mime_type=mime_type,
                thinking_level="low",
                timeout_secs=16.0,
                cooldowns=cooldowns,
            )
        except Exception as e:
            log(f"Command Gemini failed ({str(e) or type(e).__name__}); trying Groq fallback...")

    if result_text is None:
        effective_instruction = instruction_text
        if not effective_instruction and audio_bytes is not None:
            groq_asr = await _groq_transcribe_with_rotation(
                session, cfg, audio_bytes, mime_type, "command.ogg", "Voice editing command."
            )
            if groq_asr:
                effective_instruction = groq_asr[0]
        if not effective_instruction:
            return web.json_response({"error": {"message": "Command failed on Gemini and Groq"}}, status=503)
        try:
            cmd_prompt = build_command_prompt(source_text, effective_instruction)
            result_text, used_model = await _groq_chat_with_rotation(
                session, cfg, "Execute the editing/generation command cleanly. Return ONLY final text.", cmd_prompt
            )
            used_engine = "groq"
        except Exception as e:
            return web.json_response({"error": {"message": str(e) or type(e).__name__}}, status=503)

    latency_ms = int((time.monotonic() - t_req) * 1000)
    await asyncio.to_thread(
        log_dictation,
        mode="command",
        engine=used_engine,
        model=used_model,
        raw_text=instruction_text or "[voice command]",
        final_text=result_text,
        duration_ms=int(dur_secs * 1000),
        latency_ms=latency_ms,
    )
    return web.json_response({"text": result_text})


async def handle_transform(request: web.Request) -> web.Response:
    """Apply a named preset transform or custom prompt to text."""
    t_req = time.monotonic()
    data = await request.json()
    text = str(data.get("text") or "").strip()
    preset = str(data.get("preset") or "polish").strip()
    custom = str(data.get("instruction") or "").strip()
    if not text:
        return web.json_response({"error": {"message": "No text provided"}}, status=400)

    settings = load_settings()
    presets: dict[str, str] = settings.get("transforms") or {}
    instruction = custom or presets.get(preset) or presets.get("polish") or "Polish this text cleanly."

    cfg = load_keys()
    gem_key = cfg.get("gemini_key", "").strip()
    gem_model = cfg.get("gemini_model", DEFAULT_GEMINI_MODEL)
    session = request.app[HTTP_KEY]
    cooldowns = request.app[COOLDOWN_KEY]

    prompt = build_command_prompt(text, instruction)
    out: str | None = None
    used_engine = "gemini"
    used_model = gem_model

    if gem_key:
        try:
            out, used_model = await gemini_with_failover(
                session,
                prompt,
                gem_key,
                gem_model,
                thinking_level="minimal",
                timeout_secs=10.0,
                cooldowns=cooldowns,
            )
        except Exception as e:
            log(f"Transform Gemini failed ({str(e) or type(e).__name__}); falling back to Groq...")

    if out is None:
        try:
            out, used_model = await _groq_chat_with_rotation(
                session,
                cfg,
                f"{instruction} Return ONLY the transformed text.",
                text,
            )
            used_engine = "groq"
        except Exception as e:
            return web.json_response({"error": {"message": str(e) or type(e).__name__}}, status=503)

    await asyncio.to_thread(
        log_dictation,
        mode=f"transform:{preset}",
        engine=used_engine,
        model=used_model,
        raw_text=text,
        final_text=out,
        latency_ms=int((time.monotonic() - t_req) * 1000),
    )
    return web.json_response({"text": out})


async def handle_transcribe_file(request: web.Request) -> web.Response:
    """Transcribe an imported audio/video file (auto-chunked for long recordings)."""
    t_req = time.monotonic()
    data = await request.json()
    file_path = Path(str(data.get("path") or "")).expanduser()
    if not file_path.exists() or not file_path.is_file():
        return web.json_response({"error": {"message": f"File not found: {file_path}"}}, status=404)

    settings = load_settings()
    dictionary = load_dictionary()
    cleanup_level = str(settings.get("cleanup_level", "light"))
    cfg = load_keys()
    gem_key = cfg.get("gemini_key", "").strip()
    gem_model = cfg.get("gemini_model", DEFAULT_GEMINI_MODEL)
    if not gem_key:
        return web.json_response({"error": {"message": "Gemini API key required for file import"}}, status=400)

    try:
        chunks = await asyncio.to_thread(transcode_media_file_to_ogg_chunks, file_path)
    except Exception as e:
        return web.json_response({"error": {"message": f"ffmpeg error: {e}"}}, status=400)

    session = request.app[HTTP_KEY]
    cooldowns = request.app[COOLDOWN_KEY]
    prompt = build_dictation_prompt(
        {"style": "formal", "ide_files": []}, dictionary, cleanup_level=cleanup_level
    )

    transcripts: list[str] = []
    used_engine = "gemini"
    used_model = gem_model
    for idx, chunk in enumerate(chunks):
        part_text: str | None = None
        if gem_key:
            try:
                part_text, used_model = await gemini_with_failover(
                    session,
                    prompt,
                    gem_key,
                    gem_model,
                    audio_bytes=chunk,
                    mime_type="audio/ogg",
                    thinking_level="low",
                    timeout_secs=35.0,
                    cooldowns=cooldowns,
                )
            except Exception as e:
                log(f"File chunk {idx+1} Gemini failed ({str(e) or type(e).__name__}); trying Groq...")

        if part_text is None:
            groq_res = await _groq_transcribe_with_rotation(
                session,
                cfg,
                chunk,
                "audio/ogg",
                f"chunk_{idx}.ogg",
                "Hello! دي محادثة باللغة الإنجليزية والعامية المصرية.",
            )
            if groq_res is None:
                return web.json_response({"error": {"message": "File transcription failed on all engines"}}, status=503)
            part_text, used_model, _ = groq_res
            used_engine = "groq"

        if part_text:
            transcripts.append(part_text)

    combined = "\n\n".join(transcripts).strip()
    await asyncio.to_thread(
        log_dictation,
        mode="file",
        engine=used_engine,
        model=used_model,
        raw_text=combined,
        final_text=combined,
        app_class=file_path.name,
        cleanup_level=cleanup_level,
        latency_ms=int((time.monotonic() - t_req) * 1000),
    )
    return web.json_response({"text": combined, "chunks": len(chunks)})


async def warmup_tls_loop(app: web.Application) -> None:
    session = app[HTTP_KEY]
    while True:
        try:
            cfg = load_keys()
            gem_key = cfg.get("gemini_key", "").strip()
            if gem_key:
                async with session.get(
                    f"https://generativelanguage.googleapis.com/v1beta/models?key={gem_key}",
                    timeout=aiohttp.ClientTimeout(total=8),
                ) as resp:
                    await resp.read()
        except asyncio.CancelledError:
            break
        except Exception:
            pass
        await asyncio.sleep(50)


async def on_startup(app: web.Application) -> None:
    connector = aiohttp.TCPConnector(
        family=socket.AF_INET,
        limit=16,
        keepalive_timeout=120,
        ttl_dns_cache=300,
    )
    app[HTTP_KEY] = aiohttp.ClientSession(connector=connector)
    app[COOLDOWN_KEY] = {}
    app[WARMER_KEY] = asyncio.create_task(warmup_tls_loop(app))
    log(f"VoxFlow Smart Dictation Proxy running on 127.0.0.1:{PORT}")


async def on_cleanup(app: web.Application) -> None:
    warmer = app.get(WARMER_KEY)
    if warmer:
        warmer.cancel()
        try:
            await warmer
        except asyncio.CancelledError:
            pass
    session = app.get(HTTP_KEY)
    if session:
        await session.close()


def create_app() -> web.Application:
    app = web.Application(client_max_size=48 * 1024 * 1024)
    app.router.add_get("/", handle_health)
    app.router.add_get("/health", handle_health)
    app.router.add_post("/v1/audio/transcriptions", handle_transcribe)
    app.router.add_post("/v1/command", handle_command)
    app.router.add_post("/v1/transform", handle_transform)
    app.router.add_post("/v1/transcribe-file", handle_transcribe_file)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


def main() -> None:
    web.run_app(create_app(), host="127.0.0.1", port=PORT, access_log=None, print=None)
