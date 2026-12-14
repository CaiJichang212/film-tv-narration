#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Standalone multi-engine TTS synthesizer with zero dependency on the NarratoAI repository."""

from __future__ import annotations

import asyncio
import base64
import random
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, TypeVar

_T = TypeVar("_T")
_THREAD_LOCAL = threading.local()
_ORIG_REQUESTS_POST: Any = None
_ORIG_REQUESTS_GET: Any = None


def _get_requests() -> Any:
    """Lazy-import requests on first network call while preserving monkeypatch detection."""
    global _ORIG_REQUESTS_POST, _ORIG_REQUESTS_GET
    import requests as _requests

    if _ORIG_REQUESTS_POST is None:
        _ORIG_REQUESTS_POST = _requests.post
    if _ORIG_REQUESTS_GET is None:
        _ORIG_REQUESTS_GET = _requests.get
    return _requests


def __getattr__(name: str) -> Any:
    if name == "requests":
        return _get_requests()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _get_http_session() -> Any:
    """Return a per-thread reusable requests.Session for connection pooling across TTS clips."""
    sess = getattr(_THREAD_LOCAL, "http_session", None)
    if sess is None:
        req = _get_requests()
        sess = req.Session()
        _THREAD_LOCAL.http_session = sess
    return sess


def _http_post(url: str, **kwargs: Any) -> Any:
    req = _get_requests()
    if req.post is not _ORIG_REQUESTS_POST:
        return req.post(url, **kwargs)
    return _get_http_session().post(url, **kwargs)


def _http_get(url: str, **kwargs: Any) -> Any:
    req = _get_requests()
    if req.get is not _ORIG_REQUESTS_GET:
        return req.get(url, **kwargs)
    return _get_http_session().get(url, **kwargs)


def _retry_tts(
    fn: Callable[[], _T],
    retries: int = 2,
    base_delay: float = 1.0,
) -> _T:
    """Execute TTS callable with exponential backoff + jitter on transient network/subprocess errors."""
    max_attempts = max(1, int(retries) + 1)
    last_exc: Optional[Exception] = None
    for attempt in range(max_attempts):
        try:
            return fn()
        except (ValueError, FileNotFoundError):
            raise
        except Exception as exc:
            req_mod = sys.modules.get("requests")
            http_err_cls = getattr(req_mod, "HTTPError", None) if req_mod is not None else None
            if http_err_cls is not None and isinstance(exc, http_err_cls):
                resp = getattr(exc, "response", None)
                status = resp.status_code if resp is not None else 0
                if 400 <= status < 500 and status not in {408, 429}:
                    raise
                last_exc = exc
            else:
                msg = str(exc)
                if isinstance(exc, RuntimeError) and ("requires '" in msg or "is missing" in msg):
                    raise
                last_exc = exc
        if attempt + 1 < max_attempts:
            delay = min(16.0, float(base_delay) * (2**attempt) + random.uniform(0.0, 0.35))
            time.sleep(delay)
    assert last_exc is not None
    raise last_exc


def _synthesize_mimo_tts(text: str, voice_name: str, output_file: Path, options: Dict[str, Any]) -> None:
    api_key = str(options.get("api_key", "") or "").strip()
    if not api_key:
        raise RuntimeError(
            "MiMo TTS API key is missing. Set it in plugin config/mimo_tts.env or run "
            "'voice-config set --engine mimo_tts --option api_key=...'."
        )

    base_url = str(options.get("api_url", "https://api.xiaomimimo.com/v1") or "https://api.xiaomimimo.com/v1").rstrip("/")
    endpoint = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    model = str(options.get("model", "mimo-v2.5-tts") or "mimo-v2.5-tts")
    timeout = int(options.get("timeout", 90) or 90)
    style_instruction = str(options.get("style_instruction", "") or "").strip()

    ext = output_file.suffix.lstrip(".").lower()
    audio_format = ext if ext in {"wav", "mp3", "pcm", "pcm16"} else str(options.get("audio_format", "mp3") or "mp3")

    messages: List[Dict[str, str]] = []
    if style_instruction:
        messages.append({"role": "user", "content": style_instruction})
    messages.append({"role": "assistant", "content": text.strip()})

    payload = {
        "model": model,
        "messages": messages,
        "audio": {
            "format": audio_format,
            "voice": str(voice_name or "冰糖").strip() or "冰糖",
        },
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    resp = _http_post(endpoint, headers=headers, json=payload, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    audio_b64 = (
        (data.get("choices") or [{}])[0]
        .get("message", {})
        .get("audio", {})
        .get("data", "")
    )
    if not audio_b64:
        raise RuntimeError(f"MiMo TTS response missing audio data: {str(data)[:200]}")
    audio_bytes = base64.b64decode(audio_b64)
    if not audio_bytes:
        raise RuntimeError("MiMo TTS response decoded to empty audio data.")

    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(audio_bytes)


def _synthesize_edge_tts(
    text: str,
    voice_name: str,
    output_file: Path,
    *,
    rate: float = 1.0,
    pitch: float = 1.0,
) -> None:
    import edge_tts

    voice = str(voice_name or "zh-CN-YunxiNeural").strip()
    for suffix in ("-Female", "-Male"):
        if voice.endswith(suffix):
            voice = voice[: -len(suffix)]

    rate_pct = int(round((float(rate) - 1.0) * 100))
    rate_str = f"{rate_pct:+d}%"
    pitch_hz = int(round((float(pitch) - 1.0) * 20))
    pitch_str = f"{pitch_hz:+d}Hz"

    output_file.parent.mkdir(parents=True, exist_ok=True)

    async def _run() -> None:
        comm = edge_tts.Communicate(text=text.strip(), voice=voice, rate=rate_str, pitch=pitch_str)
        await comm.save(str(output_file))

    asyncio.run(_run())


def _synthesize_doubao_tts(
    text: str,
    voice_name: str,
    output_file: Path,
    options: Dict[str, Any],
    *,
    rate: float = 1.0,
) -> None:
    api_key = str(options.get("api_key", "") or "").strip()
    token = str(options.get("token", "") or "").strip()
    appid = str(options.get("appid", "") or "").strip()
    cluster = str(options.get("cluster", "volcano_tts") or "volcano_tts").strip()

    if not api_key and not (appid and token):
        raise RuntimeError("Doubao TTS requires 'api_key' (or legacy 'appid' + 'token').")

    url = "https://openspeech.bytedance.com/api/v1/tts"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["x-api-key"] = api_key
    else:
        headers["Authorization"] = f"Bearer;{token}"

    payload = {
        "app": {"appid": appid, "token": token or api_key, "cluster": cluster},
        "user": {"uid": "narratoai-plugin"},
        "audio": {
            "voice_type": str(voice_name or "BV700_V2_streaming").strip(),
            "encoding": "mp3",
            "speed_ratio": float(rate),
            "volume_ratio": float(options.get("volume", 1.0)),
            "pitch_ratio": float(options.get("pitch", 1.0)),
        },
        "request": {
            "reqid": str(uuid.uuid4()),
            "text": text.strip(),
            "operation": "query",
        },
    }
    resp = _http_post(url, headers=headers, json=payload, timeout=60)
    resp.raise_for_status()
    data = resp.json()
    audio_b64 = data.get("data", "")
    if not audio_b64:
        raise RuntimeError(f"Doubao TTS error: {data.get('message', str(data)[:200])}")
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(base64.b64decode(audio_b64))


def _synthesize_qwen3_tts(text: str, voice_name: str, output_file: Path, options: Dict[str, Any]) -> None:
    api_key = str(options.get("api_key", "") or "").strip()
    if not api_key:
        raise RuntimeError("Qwen3 TTS requires 'api_key' (DashScope API Key).")
    voice = str(voice_name or "Cherry").replace("qwen3:", "").strip()
    model = str(options.get("model_name", "qwen3-tts-flash") or "qwen3-tts-flash")
    resp = _http_post(
        "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"model": model, "input": {"text": text.strip(), "voice": voice}},
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()
    audio_url = data.get("output", {}).get("audio", {}).get("url", "")
    if not audio_url:
        raise RuntimeError(f"Qwen3 TTS did not return audio URL: {str(data)[:200]}")
    audio_resp = _http_get(audio_url, timeout=60)
    audio_resp.raise_for_status()
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(audio_resp.content)


def _synthesize_azure_speech(
    text: str,
    voice_name: str,
    output_file: Path,
    options: Dict[str, Any],
    *,
    rate: float = 1.0,
) -> None:
    key = str(options.get("speech_key", "") or "").strip()
    region = str(options.get("speech_region", "") or "").strip()
    if not key or not region:
        raise RuntimeError("Azure Speech requires 'speech_key' and 'speech_region'.")
    voice = str(voice_name or "zh-CN-XiaoxiaoMultilingualNeural").strip()
    rate_pct = int(round((float(rate) - 1.0) * 100))
    ssml = (
        f"<speak version='1.0' xml:lang='zh-CN'>"
        f"<voice name='{voice}'><prosody rate='{rate_pct:+d}%'>{text.strip()}</prosody></voice></speak>"
    )
    resp = _http_post(
        f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
        headers={
            "Ocp-Apim-Subscription-Key": key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
        },
        data=ssml.encode("utf-8"),
        timeout=60,
    )
    resp.raise_for_status()
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(resp.content)


def _synthesize_local_http_tts(
    engine_id: str,
    text: str,
    voice_name: str,
    output_file: Path,
    options: Dict[str, Any],
    *,
    rate: float = 1.0,
) -> None:
    api_url = str(options.get("api_url", "") or "").strip()
    if not api_url:
        raise RuntimeError(f"{engine_id} requires 'api_url' pointing to your local TTS service.")

    ref_audio = str(options.get("reference_audio", "") or "").strip()
    if not ref_audio and ":" in voice_name:
        candidate = voice_name.split(":", 1)[1].strip()
        if Path(candidate).exists():
            ref_audio = candidate

    if engine_id in {"indextts_macos", "indextts2"} and ref_audio and Path(ref_audio).exists():
        endpoint = api_url.rstrip("/")
        if not endpoint.endswith("/v1/audio/speech/upload"):
            endpoint = f"{endpoint}/v1/audio/speech/upload"
        form_data: Dict[str, Any] = {
            "input": text.strip(),
            "speed": str(options.get("speed", rate)),
        }
        if options.get("emotion"):
            form_data["emotion"] = str(options["emotion"])
        with Path(ref_audio).open("rb") as fh:
            resp = _http_post(endpoint, data=form_data, files={"reference_audio": fh}, timeout=120)
        resp.raise_for_status()
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(resp.content)
        return

    payload = {
        "text": text.strip(),
        "voice": voice_name,
        "speed": float(options.get("speed", rate)),
        **{k: v for k, v in options.items() if k != "api_url" and v != ""},
    }
    if ref_audio:
        payload["reference_audio"] = ref_audio
    resp = _http_post(api_url, json=payload, timeout=120)
    resp.raise_for_status()
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(resp.content)


def build_atempo_filter_chain(rate: float) -> str:
    """Build FFmpeg atempo filter chain for any positive playback speed rate (empty string if ~1.0)."""
    speed = float(rate)
    if abs(speed - 1.0) <= 0.01:
        return ""
    factors: List[float] = []
    remaining = speed
    while remaining > 2.0:
        factors.append(2.0)
        remaining /= 2.0
    while remaining < 0.5:
        factors.append(0.5)
        remaining /= 0.5
    factors.append(remaining)
    return ",".join(f"atempo={f:.3f}" for f in factors)


def engine_uses_post_atempo(engine_id: str) -> bool:
    """Return True when the TTS engine relies on FFmpeg atempo post-processing rather than native API rate."""
    return str(engine_id or "").strip().lower() in {"mimo_tts", "mimo-tts"}


def _apply_atempo(audio_path: Path, rate: float) -> None:
    """Adjust audio tempo cleanly via FFmpeg atempo without altering pitch."""
    filter_chain = build_atempo_filter_chain(rate)
    if not filter_chain:
        return
    tmp_path = audio_path.with_name(f"{audio_path.stem}_tempo{audio_path.suffix}")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(audio_path),
            "-af",
            filter_chain,
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    tmp_path.replace(audio_path)


def synthesize_tts(
    *,
    text: str,
    engine_id: str,
    voice_name: str,
    output_file: str | Path,
    options: Dict[str, Any],
    rate: float = 1.0,
    pitch: float = 1.0,
    apply_atempo: bool = True,
) -> Path:
    """Dispatch TTS synthesis across all supported standalone engines."""
    out = Path(output_file).expanduser().resolve()
    engine = str(engine_id or "").strip().lower()

    retries = max(0, int(options.get("retries", 2) if options.get("retries") is not None else 2))

    if engine in {"mimo_tts", "mimo-tts"}:
        _retry_tts(lambda: _synthesize_mimo_tts(text, voice_name, out, options), retries=retries)
        if apply_atempo:
            _apply_atempo(out, rate)
    elif engine == "edge_tts":
        _retry_tts(lambda: _synthesize_edge_tts(text, voice_name, out, rate=rate, pitch=pitch), retries=retries)
    elif engine == "doubaotts":
        _retry_tts(lambda: _synthesize_doubao_tts(text, voice_name, out, options, rate=rate), retries=retries)
    elif engine == "qwen3_tts":
        _retry_tts(lambda: _synthesize_qwen3_tts(text, voice_name, out, options), retries=retries)
    elif engine == "azure_speech":
        _retry_tts(lambda: _synthesize_azure_speech(text, voice_name, out, options, rate=rate), retries=retries)
    elif engine in {"soulvoice", "indextts", "indextts_macos", "indextts2", "omnivoice", "voxcpm_05b", "voxcpm_2b"}:
        _retry_tts(lambda: _synthesize_local_http_tts(engine, text, voice_name, out, options, rate=rate), retries=retries)
    else:
        raise ValueError(f"Unsupported TTS engine: {engine_id}")

    if not out.exists() or out.stat().st_size == 0:
        raise RuntimeError(f"TTS engine '{engine_id}' completed without generating audio at {out}")
    return out
