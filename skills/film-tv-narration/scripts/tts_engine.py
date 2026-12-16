#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Standalone multi-engine TTS synthesizer with zero dependency on the NarratoAI repository."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import os
import random
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, TypeVar
from xml.sax.saxutils import escape as xml_escape, quoteattr as xml_quoteattr

try:
    from voice_profile import _redact_url_secrets, is_secret_key
except ImportError:
    _FALLBACK_SECRET_SUBSTR_RE = re.compile(
        r"(?:key|secret|token|password|passwd|auth|apikey|credential)", re.IGNORECASE
    )
    _FALLBACK_SECRET_WORD_RE = re.compile(r"(?:^|[_\-.\s])(?:sk|ak)(?:$|[_\-.\s])", re.IGNORECASE)

    def is_secret_key(key: str) -> bool:  # type: ignore[misc]
        k = str(key or "").strip().lower()
        if not k:
            return False
        return bool(_FALLBACK_SECRET_SUBSTR_RE.search(k) or _FALLBACK_SECRET_WORD_RE.search(k))

    def _redact_url_secrets(text: str) -> str:  # type: ignore[misc]
        if "://" not in text:
            return text
        try:
            parsed = urllib.parse.urlsplit(text)
        except ValueError:
            return text
        netloc = parsed.netloc
        changed = False
        if "@" in netloc:
            userinfo, hostport = netloc.rsplit("@", 1)
            netloc = f"***:***@{hostport}" if ":" in userinfo else f"***@{hostport}"
            changed = True
        query = parsed.query
        if query:
            pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
            new_pairs = []
            for qk, qv in pairs:
                if is_secret_key(qk) and qv:
                    new_pairs.append((qk, "***"))
                    changed = True
                else:
                    new_pairs.append((qk, qv))
            if changed:
                query = urllib.parse.urlencode(new_pairs, safe="*")
        if not changed:
            return text
        return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, query, parsed.fragment))

_T = TypeVar("_T")
_THREAD_LOCAL = threading.local()
_ORIG_REQUESTS_POST: Any = None
_ORIG_REQUESTS_GET: Any = None

_INTERNAL_OPTION_KEYS = frozenset({"api_key", "retries", "timeout", "env_file"})
_NON_SYNTHESIS_CACHE_KEYS = frozenset(
    {"api_url", "timeout", "retries", "env_file", "speech_region", "appid"}
)
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)

_ENGINE_VOICE_PREFIXES: Dict[str, str] = {
    "qwen3_tts": "qwen3:",
    "soulvoice": "soulvoice:",
    "indextts": "indextts:",
    "indextts_macos": "indextts_macos:",
    "indextts2": "indextts2:",
    "omnivoice": "omnivoice:",
    "voxcpm_05b": "voxcpm_05b:",
    "voxcpm_2b": "voxcpm_2b:",
}

_DOUBAO_TRANSIENT_CODES = frozenset({3003, 3005, 3030, 3031, 3032})


class _PermanentTTSError(RuntimeError):
    """Non-retryable TTS provider error (auth, invalid voice/params, quota)."""


def _safe_timeout(raw: Any, default: float = 60.0) -> float:
    try:
        val = float(raw)
        if math.isfinite(val) and val > 0:
            return val
    except (TypeError, ValueError):
        pass
    return default


def _strip_voice_prefix(engine_id: str, voice_name: str) -> str:
    text = str(voice_name or "").strip()
    prefix = _ENGINE_VOICE_PREFIXES.get(str(engine_id or "").strip().lower(), "")
    if prefix and text.lower().startswith(prefix.lower()):
        return text[len(prefix) :].strip()
    return text


def _resolve_effective_speed(options: Dict[str, Any], rate: float) -> float:
    opt_speed = options.get("speed")
    if opt_speed is not None and opt_speed != "":
        try:
            speed_val = float(opt_speed)
            if math.isfinite(speed_val) and speed_val > 0 and abs(speed_val - 1.0) > 1e-6:
                return speed_val
        except (TypeError, ValueError):
            pass
    return float(rate)


def _is_cache_secret_key(key: str) -> bool:
    return is_secret_key(key)


def _redact_urls_in_text(text: str) -> str:
    if "://" not in text:
        return text
    return _URL_IN_TEXT_RE.sub(lambda m: _redact_url_secrets(m.group(0)), text)


def _raise_for_status_redacted(resp: Any) -> None:
    """Call resp.raise_for_status() and redact any URL credentials/query tokens from HTTPError."""
    try:
        resp.raise_for_status()
    except Exception as exc:
        raw_msg = str(exc)
        redacted_msg = _redact_urls_in_text(raw_msg)
        if redacted_msg != raw_msg:
            req_mod = sys.modules.get("requests")
            http_err_cls = getattr(req_mod, "HTTPError", None) if req_mod is not None else None
            if http_err_cls is not None and isinstance(exc, http_err_cls):
                raise http_err_cls(
                    redacted_msg,
                    response=getattr(exc, "response", None),
                    request=getattr(exc, "request", None),
                ) from None
            raise type(exc)(redacted_msg) from None
        raise


def _validate_audio_response(resp: Any, engine_label: str) -> bytes:
    """Reject JSON/HTML/text error bodies returned with HTTP 200 instead of writing bogus audio files."""
    headers = getattr(resp, "headers", None) or {}
    content_type = ""
    if hasattr(headers, "get"):
        content_type = str(headers.get("Content-Type") or headers.get("content-type") or "").strip().lower()
    if content_type:
        mime = content_type.split(";", 1)[0].strip()
        if (
            mime in {"application/json", "text/json", "text/html", "application/xhtml+xml", "text/plain", "application/xml", "text/xml"}
            or mime.startswith("text/")
        ):
            snippet = ""
            try:
                raw_bytes = getattr(resp, "content", b"") or b""
                snippet = _redact_urls_in_text(raw_bytes[:200].decode("utf-8", errors="replace").strip())
            except Exception:
                snippet = ""
            raise _PermanentTTSError(
                f"{engine_label} returned non-audio Content-Type '{mime}': {snippet}"
            )
    audio_bytes = getattr(resp, "content", b"") or b""
    if not audio_bytes:
        raise RuntimeError(f"{engine_label} returned empty audio response.")
    return audio_bytes


def compute_tts_cache_key(
    provider: str,
    voice: str,
    speed: float,
    pitch: Any,
    text: str,
    extra_options: Optional[Dict[str, Any]] = None,
) -> str:
    """Compute deterministic sha256 content-addressed TTS cache key.

    Preserves 5-argument backward compatibility when extra_options is None (or contains no
    synthesis-affecting non-secret options). When extra_options is provided, appends canonical
    JSON of non-secret synthesis options and reference_audio (resolved_path, size, mtime_ns).
    """
    norm_provider = str(provider or "").strip().lower()
    norm_voice = str(voice or "").strip()
    try:
        norm_speed = f"{float(speed):.3f}"
    except (TypeError, ValueError):
        norm_speed = "1.000"
    norm_pitch = str(pitch if pitch is not None else "").strip()
    norm_text = re.sub(r"\s+", " ", str(text or "").strip())
    payload = f"{norm_provider}|{norm_voice}|{norm_speed}|{norm_pitch}|{norm_text}"

    if extra_options:
        canonical_opts: Dict[str, Any] = {}
        for raw_k, raw_v in extra_options.items():
            k = str(raw_k or "").strip()
            if not k or raw_v is None or raw_v == "":
                continue
            kl = k.lower()
            if kl in _NON_SYNTHESIS_CACHE_KEYS or _is_cache_secret_key(k):
                continue
            if kl == "reference_audio":
                ref_path = Path(str(raw_v).strip()).expanduser()
                try:
                    resolved_ref = str(ref_path.resolve())
                except OSError:
                    resolved_ref = str(ref_path)
                try:
                    st = ref_path.stat()
                    canonical_opts[k] = {
                        "path": resolved_ref,
                        "size": st.st_size,
                        "mtime_ns": st.st_mtime_ns,
                    }
                except OSError:
                    canonical_opts[k] = {
                        "path": resolved_ref,
                        "size": None,
                        "mtime_ns": None,
                    }
            else:
                canonical_opts[k] = raw_v
        if canonical_opts:
            opts_json = json.dumps(canonical_opts, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            payload = f"{payload}|{opts_json}"

    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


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
    if req.post is not _ORIG_REQUESTS_POST or getattr(req.post, "__module__", "") != "requests.api":
        return req.post(url, **kwargs)
    return _get_http_session().post(url, **kwargs)


def _http_get(url: str, **kwargs: Any) -> Any:
    req = _get_requests()
    if req.get is not _ORIG_REQUESTS_GET or getattr(req.get, "__module__", "") != "requests.api":
        return req.get(url, **kwargs)
    return _get_http_session().get(url, **kwargs)


def _is_dns_resolution_error(exc: BaseException) -> bool:
    """Return True if exc (or any chained/wrapped cause) is a DNS resolution failure."""
    markers = (
        "nameresolutionerror",
        "nodename nor servname",
        "temporary failure in name resolution",
        "failed to resolve",
        "getaddrinfo failed",
    )
    seen: set[int] = set()
    stack: List[BaseException] = [exc]
    while stack:
        cur = stack.pop()
        if id(cur) in seen:
            continue
        seen.add(id(cur))
        if isinstance(cur, socket.gaierror) or type(cur).__name__ == "NameResolutionError":
            return True
        msg_low = str(cur).lower()
        if any(m in msg_low for m in markers):
            return True
        for nxt in (getattr(cur, "__cause__", None), getattr(cur, "__context__", None)):
            if isinstance(nxt, BaseException):
                stack.append(nxt)
        for arg in getattr(cur, "args", ()):
            if isinstance(arg, BaseException):
                stack.append(arg)
    return False


def _resolve_tts_endpoint_host_port(
    engine: str,
    extra_options: Optional[Dict[str, Any]] = None,
) -> tuple[str, int]:
    """Resolve (host, port) for a TTS engine so preflight_tts_network can probe DNS fast."""
    eng = str(engine or "").strip().lower()
    opts = dict(extra_options or {})
    url = ""
    if eng in {"mimo_tts", "mimo-tts"}:
        url = str(opts.get("api_url") or "https://api.xiaomimimo.com/v1").strip()
    elif eng == "edge_tts":
        return ("speech.platform.bing.com", 443)
    elif eng == "doubaotts":
        url = str(opts.get("api_url") or "https://openspeech.bytedance.com/api/v1/tts").strip()
    elif eng == "qwen3_tts":
        url = str(
            opts.get("api_url")
            or "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
        ).strip()
    elif eng == "azure_speech":
        region = str(opts.get("speech_region") or "").strip()
        if region:
            return (f"{region}.tts.speech.microsoft.com", 443)
        return ("", 0)
    elif eng == "soulvoice":
        url = str(opts.get("api_url") or "https://tts.scsmtech.cn/tts").strip()
    elif eng in {"indextts", "indextts_macos", "indextts2", "omnivoice", "voxcpm_05b", "voxcpm_2b"}:
        url = str(opts.get("api_url") or "").strip()
    else:
        url = str(opts.get("api_url") or "").strip()

    if not url:
        return ("", 0)
    parsed = urllib.parse.urlsplit(url if "://" in url else f"https://{url}")
    host = (parsed.hostname or "").strip()
    if not host:
        return ("", 0)
    port = parsed.port or (80 if parsed.scheme == "http" else 443)
    return (host, int(port))


def preflight_tts_network(
    engine: str,
    extra_options: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fast DNS preflight for cloud TTS endpoints before launching worker pools.

    Raises `_PermanentTTSError` immediately on `socket.gaierror` so sandboxed runs fail in <0.2s
    instead of retrying across multiple worker threads.
    """
    eng = str(engine or "").strip().lower()
    host, port = _resolve_tts_endpoint_host_port(eng, extra_options)
    if not host or host.lower() in {"localhost", "127.0.0.1", "::1"}:
        return {"ok": True, "skipped": True, "engine": eng, "host": host, "port": port}
    try:
        socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise _PermanentTTSError(
            f"SANDBOX_DNS_BLOCKED: TTS network preflight failed resolving {host}:{port} "
            f"for engine '{eng}': {exc}"
        ) from exc
    return {"ok": True, "skipped": False, "engine": eng, "host": host, "port": port}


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
        except (ValueError, FileNotFoundError, _PermanentTTSError):
            raise
        except Exception as exc:
            if _is_dns_resolution_error(exc):
                raise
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
    timeout = _safe_timeout(options.get("timeout"), 90.0)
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
    _raise_for_status_redacted(resp)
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
    timeout: float = 60.0,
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
        await asyncio.wait_for(comm.save(str(output_file)), timeout=timeout)

    asyncio.run(_run())


def _synthesize_doubao_tts(
    text: str,
    voice_name: str,
    output_file: Path,
    options: Dict[str, Any],
    *,
    rate: float = 1.0,
    pitch: float = 1.0,
) -> None:
    api_key = str(options.get("api_key", "") or "").strip()
    token = str(options.get("token", "") or "").strip()
    appid = str(options.get("appid", "") or "").strip()
    cluster = str(options.get("cluster", "volcano_tts") or "volcano_tts").strip()

    if not api_key and not (appid and token):
        raise RuntimeError("Doubao TTS requires 'api_key' (or legacy 'appid' + 'token').")

    url = str(options.get("api_url") or "https://openspeech.bytedance.com/api/v1/tts").strip()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["x-api-key"] = api_key
    else:
        headers["Authorization"] = f"Bearer;{token}"

    eff_pitch = float(pitch)
    if abs(eff_pitch - 1.0) <= 1e-6 and options.get("pitch") is not None and options.get("pitch") != "":
        eff_pitch = float(options["pitch"])

    timeout = _safe_timeout(options.get("timeout"), 60.0)
    payload = {
        "app": {"appid": appid, "token": token or api_key, "cluster": cluster},
        "user": {"uid": "narratoai-plugin"},
        "audio": {
            "voice_type": str(voice_name or "BV700_V2_streaming").strip(),
            "encoding": "mp3",
            "speed_ratio": float(rate),
            "volume_ratio": float(options.get("volume", 1.0)),
            "pitch_ratio": eff_pitch,
        },
        "request": {
            "reqid": str(uuid.uuid4()),
            "text": text.strip(),
            "operation": "query",
        },
    }
    resp = _http_post(url, headers=headers, json=payload, timeout=timeout)
    _raise_for_status_redacted(resp)
    data = resp.json()
    audio_b64 = data.get("data", "")
    if not audio_b64:
        code = data.get("code")
        msg = f"Doubao TTS error (code={code}): {data.get('message', str(data)[:200])}"
        try:
            code_int = int(code) if code is not None else None
        except (TypeError, ValueError):
            code_int = None
        if code_int is not None and code_int != 3000 and code_int not in _DOUBAO_TRANSIENT_CODES:
            raise _PermanentTTSError(msg)
        raise RuntimeError(msg)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(base64.b64decode(audio_b64))


def _synthesize_qwen3_tts(text: str, voice_name: str, output_file: Path, options: Dict[str, Any]) -> None:
    api_key = str(options.get("api_key", "") or "").strip()
    if not api_key:
        raise RuntimeError("Qwen3 TTS requires 'api_key' (DashScope API Key).")
    voice = _strip_voice_prefix("qwen3_tts", voice_name) or "Cherry"
    model = str(options.get("model_name", "qwen3-tts-flash") or "qwen3-tts-flash")
    timeout = _safe_timeout(options.get("timeout"), 60.0)
    api_url = str(
        options.get("api_url")
        or "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"
    ).strip()
    resp = _http_post(
        api_url,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={"model": model, "input": {"text": text.strip(), "voice": voice}},
        timeout=timeout,
    )
    _raise_for_status_redacted(resp)
    data = resp.json()
    audio_url = data.get("output", {}).get("audio", {}).get("url", "")
    if not audio_url:
        raise RuntimeError(f"Qwen3 TTS did not return audio URL: {str(data)[:200]}")
    audio_resp = _http_get(audio_url, timeout=timeout)
    _raise_for_status_redacted(audio_resp)
    audio_bytes = _validate_audio_response(audio_resp, "Qwen3 TTS")
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(audio_bytes)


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
    safe_voice = xml_quoteattr(voice)
    safe_text = xml_escape(text.strip())
    ssml = (
        f"<speak version='1.0' xml:lang='zh-CN'>"
        f"<voice name={safe_voice}><prosody rate='{rate_pct:+d}%'>{safe_text}</prosody></voice></speak>"
    )
    timeout = _safe_timeout(options.get("timeout"), 60.0)
    resp = _http_post(
        f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
        headers={
            "Ocp-Apim-Subscription-Key": key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
        },
        data=ssml.encode("utf-8"),
        timeout=timeout,
    )
    _raise_for_status_redacted(resp)
    audio_bytes = _validate_audio_response(resp, "Azure Speech")
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(audio_bytes)


def _synthesize_soulvoice_tts(
    text: str,
    voice_name: str,
    output_file: Path,
    options: Dict[str, Any],
    *,
    rate: float = 1.0,
) -> None:
    api_url = str(options.get("api_url", "https://tts.scsmtech.cn/tts") or "https://tts.scsmtech.cn/tts").strip()
    if not api_url:
        raise RuntimeError("soulvoice requires 'api_url'.")
    api_key = str(options.get("api_key", "") or "").strip()
    voice = _strip_voice_prefix("soulvoice", voice_name)
    timeout = _safe_timeout(options.get("timeout"), 120.0)
    effective_speed = _resolve_effective_speed(options, rate)

    headers: Dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload: Dict[str, Any] = {
        "text": text.strip(),
        "speed": effective_speed,
    }
    if voice:
        payload["voice"] = voice
    for k, v in options.items():
        if k in _INTERNAL_OPTION_KEYS or k in {"api_url", "speed"} or is_secret_key(k) or v == "" or v is None:
            continue
        payload[k] = v

    resp = _http_post(api_url, headers=headers, json=payload, timeout=timeout)
    _raise_for_status_redacted(resp)
    audio_bytes = _validate_audio_response(resp, "SoulVoice TTS")
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(audio_bytes)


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

    timeout = _safe_timeout(options.get("timeout"), 120.0)
    effective_speed = _resolve_effective_speed(options, rate)
    clean_voice = _strip_voice_prefix(engine_id, voice_name)

    raw_ref_audio = str(options.get("reference_audio", "") or "").strip()
    ref_path: Optional[Path] = None
    if raw_ref_audio:
        ref_path = Path(raw_ref_audio).expanduser()
    elif ":" in str(voice_name or ""):
        candidate = str(voice_name).split(":", 1)[1].strip()
        if candidate:
            cand_path = Path(candidate).expanduser()
            if cand_path.exists():
                ref_path = cand_path
    ref_audio = str(ref_path) if ref_path is not None else ""

    if engine_id in {"indextts_macos", "indextts2"} and ref_path is not None and ref_path.exists():
        endpoint = api_url.rstrip("/")
        if not endpoint.endswith("/v1/audio/speech/upload"):
            endpoint = f"{endpoint}/v1/audio/speech/upload"
        form_data: Dict[str, Any] = {
            "input": text.strip(),
            "speed": str(effective_speed),
        }
        if options.get("emotion"):
            form_data["emotion"] = str(options["emotion"])
        with ref_path.open("rb") as fh:
            resp = _http_post(endpoint, data=form_data, files={"reference_audio": fh}, timeout=timeout)
        _raise_for_status_redacted(resp)
        audio_bytes = _validate_audio_response(resp, engine_id)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(audio_bytes)
        return

    endpoint_url = api_url
    if engine_id in {"voxcpm_05b", "voxcpm_2b"}:
        parsed = urllib.parse.urlsplit(endpoint_url)
        if not parsed.path or parsed.path == "/":
            endpoint_url = endpoint_url.rstrip("/") + "/tts"

    payload: Dict[str, Any] = {
        "text": text.strip(),
        "voice": clean_voice,
        "speed": effective_speed,
    }
    for k, v in options.items():
        if (
            k in _INTERNAL_OPTION_KEYS
            or k in {"api_url", "speed", "reference_audio"}
            or is_secret_key(k)
            or v == ""
            or v is None
        ):
            continue
        payload[k] = v
    if ref_audio:
        payload["reference_audio"] = ref_audio
    resp = _http_post(endpoint_url, json=payload, timeout=timeout)
    _raise_for_status_redacted(resp)
    audio_bytes = _validate_audio_response(resp, engine_id)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_bytes(audio_bytes)


def build_atempo_filter_chain(rate: float) -> str:
    """Build FFmpeg atempo filter chain for any positive playback speed rate (empty string if ~1.0)."""
    try:
        speed = float(rate)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid playback speed rate: {rate!r}") from exc
    if not math.isfinite(speed) or speed <= 0:
        raise ValueError(f"Invalid playback speed rate: {rate!r}")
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
    return str(engine_id or "").strip().lower() in {"mimo_tts", "mimo-tts", "qwen3_tts"}


def _apply_atempo(audio_path: Path, rate: float) -> None:
    """Adjust audio tempo cleanly via FFmpeg atempo without altering pitch."""
    filter_chain = build_atempo_filter_chain(rate)
    if not filter_chain:
        return
    tmp_path = audio_path.with_name(
        f".{audio_path.stem}_tempo_{os.getpid()}_{threading.get_ident()}{audio_path.suffix}"
    )
    try:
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
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
        os.replace(tmp_path, audio_path)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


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
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out.with_name(f".{out.stem}.tmp_{os.getpid()}_{threading.get_ident()}{out.suffix}")

    try:
        if engine in {"mimo_tts", "mimo-tts"}:
            _retry_tts(lambda: _synthesize_mimo_tts(text, voice_name, tmp_out, options), retries=retries)
            if apply_atempo:
                _apply_atempo(tmp_out, rate)
        elif engine == "edge_tts":
            edge_timeout = _safe_timeout(options.get("timeout"), 60.0)
            _retry_tts(
                lambda: _synthesize_edge_tts(
                    text, voice_name, tmp_out, rate=rate, pitch=pitch, timeout=edge_timeout
                ),
                retries=retries,
            )
        elif engine == "doubaotts":
            _retry_tts(
                lambda: _synthesize_doubao_tts(text, voice_name, tmp_out, options, rate=rate, pitch=pitch),
                retries=retries,
            )
        elif engine == "qwen3_tts":
            _retry_tts(lambda: _synthesize_qwen3_tts(text, voice_name, tmp_out, options), retries=retries)
            if apply_atempo:
                _apply_atempo(tmp_out, rate)
        elif engine == "azure_speech":
            _retry_tts(
                lambda: _synthesize_azure_speech(text, voice_name, tmp_out, options, rate=rate),
                retries=retries,
            )
        elif engine == "soulvoice":
            _retry_tts(
                lambda: _synthesize_soulvoice_tts(text, voice_name, tmp_out, options, rate=rate),
                retries=retries,
            )
        elif engine in {"indextts", "indextts_macos", "indextts2", "omnivoice", "voxcpm_05b", "voxcpm_2b"}:
            _retry_tts(
                lambda: _synthesize_local_http_tts(engine, text, voice_name, tmp_out, options, rate=rate),
                retries=retries,
            )
        else:
            raise ValueError(f"Unsupported TTS engine: {engine_id}")

        if not tmp_out.exists() or tmp_out.stat().st_size == 0:
            raise RuntimeError(f"TTS engine '{engine_id}' completed without generating audio at {out}")
        os.replace(tmp_out, out)
    finally:
        try:
            tmp_out.unlink(missing_ok=True)
        except OSError:
            pass

    return out
