#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Standalone, portable TTS voice profile manager for the NarratoAI Film & TV Narration plugin."""

from __future__ import annotations

import copy
import math
import os
import re
import stat
import sys
import threading
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover
    try:
        import tomli as tomllib  # type: ignore
    except ModuleNotFoundError:
        tomllib = None  # type: ignore

SCRIPT_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPT_DIR.parents[2]
PLUGIN_MIMO_ENV_PATH = PLUGIN_ROOT / "config" / "mimo_tts.env"
LEGACY_MIMO_ENV_PATH = Path.home() / ".config" / "video-recap" / "config.env"

DEFAULT_PROFILE_DIR = Path.home() / ".gemini" / "config" / "narratoai-film-narration"
DEFAULT_PROFILE_PATH = DEFAULT_PROFILE_DIR / "voice_config.toml"

SECRET_FIELD_NAMES = frozenset(
    {
        "api_key",
        "apikey",
        "access_key",
        "private_key",
        "secret",
        "secret_key",
        "speech_key",
        "token",
        "access_token",
        "auth_token",
        "authorization",
        "auth",
        "credential",
        "credentials",
        "password",
        "passwd",
        "client_secret",
        "sk",
        "ak",
    }
)

_SECRET_KEY_SUBSTR_RE = re.compile(
    r"(?:key|secret|token|password|passwd|auth|apikey|credential)", re.IGNORECASE
)
_SECRET_KEY_WORD_RE = re.compile(r"(?:^|[_\-.\s])(?:sk|ak)(?:$|[_\-.\s])", re.IGNORECASE)
_LEADING_ZERO_INT_RE = re.compile(r"^[+-]?0\d+$")

MIN_VOICE_RATE = 0.25
MAX_VOICE_RATE = 4.0
MIN_VOICE_PITCH = 0.25
MAX_VOICE_PITCH = 4.0
MIN_TTS_VOLUME = 0.01
MAX_TTS_VOLUME = 5.0
_TRANSIENT_PROFILE_KEYS = frozenset({"load_error", "warnings", "deployment", "needs_network"})

_EXPORT_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")
_VAR_REF_RE = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?")

SUPPORTED_TTS_ENGINES: Dict[str, Dict[str, Any]] = {
    "mimo_tts": {
        "display_name": "小米 MiMo 独立语音 (mimo-v2.5-tts)",
        "deployment": "cloud",
        "default_voice": "冰糖",
        "voice_prefix": "",
        "options": {
            "api_key": "",
            "api_url": "https://api.xiaomimimo.com/v1",
            "model": "mimo-v2.5-tts",
            "style_instruction": "",
            "audio_format": "mp3",
            "timeout": 90,
            "retries": 2,
            "env_file": "",
        },
    },
    "edge_tts": {
        "display_name": "Microsoft Edge TTS",
        "deployment": "cloud",
        "default_voice": "zh-CN-YunxiNeural",
        "voice_prefix": "",
        "options": {},
    },
    "doubaotts": {
        "display_name": "豆包语音 TTS (Volcengine)",
        "deployment": "cloud",
        "default_voice": "BV700_V2_streaming",
        "voice_prefix": "",
        "options": {
            "api_key": "",
            "appid": "",
            "token": "",
            "cluster": "volcano_tts",
            "volume": 1.0,
            "pitch": 1.0,
            "silence_duration": 0.125,
        },
    },
    "qwen3_tts": {
        "display_name": "通义千问 Qwen3 TTS",
        "deployment": "cloud",
        "default_voice": "Cherry",
        "voice_prefix": "qwen3:",
        "options": {
            "api_key": "",
            "model_name": "qwen3-tts-flash",
        },
    },
    "azure_speech": {
        "display_name": "Azure Speech Services",
        "deployment": "cloud",
        "default_voice": "zh-CN-XiaoxiaoMultilingualNeural",
        "voice_prefix": "",
        "options": {
            "speech_key": "",
            "speech_region": "",
        },
    },
    "soulvoice": {
        "display_name": "SoulVoice (CosyVoice2)",
        "deployment": "cloud",
        "default_voice": "",
        "voice_prefix": "soulvoice:",
        "options": {
            "api_key": "",
            "voice_uri": "",
            "api_url": "https://tts.scsmtech.cn/tts",
            "model": "FunAudioLLM/CosyVoice2-0.5B",
        },
    },
    "indextts": {
        "display_name": "IndexTTS-1.5",
        "deployment": "local",
        "default_voice": "",
        "voice_prefix": "indextts:",
        "options": {
            "api_url": "http://127.0.0.1:8081/tts",
            "reference_audio": "",
            "infer_mode": "普通推理",
        },
    },
    "indextts_macos": {
        "display_name": "IndexTTS-1.5 macOS MLX",
        "deployment": "local",
        "default_voice": "",
        "voice_prefix": "indextts_macos:",
        "options": {
            "api_url": "http://127.0.0.1:7866",
            "reference_audio": "",
            "speed": 1.0,
        },
    },
    "indextts2": {
        "display_name": "IndexTTS-2 MLX",
        "deployment": "local",
        "default_voice": "",
        "voice_prefix": "indextts2:",
        "options": {
            "api_url": "http://127.0.0.1:7860",
            "reference_audio": "",
            "emotion": "",
            "emo_alpha": 0.6,
            "speed": 1.0,
        },
    },
    "omnivoice": {
        "display_name": "OmniVoice",
        "deployment": "local",
        "default_voice": "auto",
        "voice_prefix": "omnivoice:",
        "options": {
            "api_url": "http://127.0.0.1:7866/tts",
            "language": "zh",
            "mode": "auto",
            "instruct": "",
            "reference_audio": "",
            "ref_text": "",
        },
    },
    "voxcpm_05b": {
        "display_name": "VoxCPM-0.5B",
        "deployment": "local",
        "default_voice": "",
        "voice_prefix": "voxcpm_05b:",
        "options": {
            "api_url": "http://127.0.0.1:7864",
            "reference_audio": "",
            "prompt_text": "",
        },
    },
    "voxcpm_2b": {
        "display_name": "VoxCPM-2B",
        "deployment": "local",
        "default_voice": "design",
        "voice_prefix": "voxcpm_2b:",
        "options": {
            "api_url": "http://127.0.0.1:7863",
            "mode": "design",
            "control": "",
            "reference_audio": "",
            "prompt_text": "",
            "output_48k": True,
        },
    },
}


def parse_shell_env_file(env_path: Path) -> Dict[str, str]:
    """Safely parse shell-style export KEY=VALUE files with simple $VAR expansion."""
    resolved: Dict[str, str] = {}
    try:
        if not env_path.exists():
            return resolved
        raw_text = env_path.read_text(encoding="utf-8")
    except OSError:
        return resolved

    def _expand_var(match: re.Match[str]) -> str:
        var_name = match.group(1)
        env_val = os.environ.get(var_name, "")
        if env_val != "":
            return env_val
        return resolved.get(var_name, "")

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _EXPORT_LINE_RE.match(line)
        if not match:
            continue
        key, raw_value = match.group(1), match.group(2).strip()
        if len(raw_value) >= 2 and raw_value[0] == raw_value[-1] and raw_value[0] in {'"', "'"}:
            quote = raw_value[0]
            value = raw_value[1:-1]
            if quote == '"':
                value = _VAR_REF_RE.sub(_expand_var, value)
        else:
            value = raw_value.split(" #", 1)[0].strip()
            value = _VAR_REF_RE.sub(_expand_var, value)
        resolved[key] = value
    return resolved


def discover_mimo_env_path(explicit_path: Optional[Path] = None) -> Optional[Path]:
    """Discover MiMo env config in portable priority order: explicit -> MIMO_ENV_FILE -> plugin config -> ~/.config."""
    candidates: List[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path))
    env_override = os.environ.get("MIMO_ENV_FILE", "").strip()
    if env_override:
        candidates.append(Path(env_override).expanduser())
    candidates.append(PLUGIN_MIMO_ENV_PATH)
    candidates.append(LEGACY_MIMO_ENV_PATH)

    for candidate in candidates:
        try:
            if candidate.exists():
                return candidate
        except OSError:
            continue
    return None


def _safe_int(raw: Any, default: int, *, min_value: Optional[int] = None) -> int:
    try:
        text = str(raw).strip()
        if not text:
            return default
        val = int(float(text))
    except (TypeError, ValueError):
        return default
    if min_value is not None and val < min_value:
        return default
    return val


def load_mimo_speech_from_env(env_path: Optional[Path] = None) -> Dict[str, Any]:
    """Load MiMo TTS & ASR settings from discovered config file or process environment."""
    discovered = discover_mimo_env_path(env_path)
    env_vars = parse_shell_env_file(discovered) if discovered else {}

    def _get(name: str, default: str = "") -> str:
        env_val = os.environ.get(name)
        if env_val is not None and env_val != "":
            return env_val
        file_val = env_vars.get(name)
        if file_val is not None and file_val != "":
            return file_val
        return default

    tts_api_key = _get("MIMO_TTS_API_KEY") or _get("MIMO_SPEECH_API_KEY")
    asr_api_key = _get("MIMO_ASR_API_KEY") or _get("MIMO_SPEECH_API_KEY")

    raw_provider = _get("TTS_PROVIDER", "").strip()
    tts_provider = ""
    if raw_provider:
        try:
            tts_provider = normalize_engine_name(raw_provider)
        except ValueError:
            tts_provider = ""

    return {
        "env_file": str(discovered) if discovered else "",
        "has_tts_key": bool(tts_api_key),
        "tts_provider": tts_provider,
        "voice_name": _get("MIMO_TTS_VOICE", "冰糖"),
        "tts_options": {
            "api_key": tts_api_key,
            "api_url": _get("MIMO_TTS_API_URL", "https://api.xiaomimimo.com/v1"),
            "model": _get("MIMO_TTS_MODEL", "mimo-v2.5-tts"),
            "style_instruction": "",
            "audio_format": "mp3",
            "timeout": _safe_int(_get("TTS_TIMEOUT", "90"), 90, min_value=1),
            "retries": _safe_int(_get("TTS_RETRIES", "2"), 2, min_value=0),
            "env_file": str(discovered) if discovered else "",
        },
        "asr_options": {
            "api_key": asr_api_key,
            "api_url": _get("MIMO_ASR_API_URL", "https://api.xiaomimimo.com/v1"),
            "model": _get("MIMO_ASR_MODEL", "mimo-v2.5-asr"),
            "language": _get("MIMO_ASR_LANGUAGE", "zh"),
        },
    }


def default_voice_profile(mimo_env_path: Optional[Path] = None) -> Dict[str, Any]:
    """Return default voice profile: honor TTS_PROVIDER / MiMo env when configured, else zero-config Edge TTS.

    Credentials from mimo_tts.env are never seeded into profile['engines']; they are resolved
    dynamically inside resolve_effective_voice() so voice_config.toml does not persist env secrets.
    """
    mimo = load_mimo_speech_from_env(mimo_env_path)
    provider = mimo.get("tts_provider", "")
    if provider and provider != "mimo_tts":
        engine_id = provider
        voice_name = SUPPORTED_TTS_ENGINES[engine_id]["default_voice"]
    elif mimo["has_tts_key"]:
        engine_id = "mimo_tts"
        voice_name = mimo["voice_name"]
    else:
        engine_id = "edge_tts"
        voice_name = "zh-CN-YunxiNeural"
    return {
        "active": {
            "tts_engine": engine_id,
            "voice_name": voice_name,
            "voice_rate": 1.0,
            "voice_pitch": 1.0,
            "tts_volume": 1.0,
        },
        "engines": {},
    }


def normalize_engine_name(engine: str) -> str:
    value = str(engine or "").strip().lower()
    if value == "mimo-tts":
        value = "mimo_tts"
    if value not in SUPPORTED_TTS_ENGINES:
        supported = ", ".join(sorted(SUPPORTED_TTS_ENGINES.keys()))
        raise ValueError(f"Unsupported TTS engine '{engine}'. Supported engines: {supported}")
    return value


def is_secret_key(key: str) -> bool:
    """Return True if key name matches a secret/credential field pattern."""
    k = str(key or "").strip().lower()
    if not k:
        return False
    if k in SECRET_FIELD_NAMES:
        return True
    if _SECRET_KEY_SUBSTR_RE.search(k):
        return True
    if _SECRET_KEY_WORD_RE.search(k):
        return True
    return False


def is_string_schema_option(key: str, engine_id: Optional[str] = None) -> bool:
    """Return True if option key is defined as str in SUPPORTED_TTS_ENGINES schema."""
    k = str(key or "").strip()
    if not k:
        return False
    if engine_id:
        try:
            norm_engine = normalize_engine_name(engine_id)
        except ValueError:
            norm_engine = ""
        if norm_engine and k in SUPPORTED_TTS_ENGINES[norm_engine]["options"]:
            return isinstance(SUPPORTED_TTS_ENGINES[norm_engine]["options"][k], str)
    for spec in SUPPORTED_TTS_ENGINES.values():
        opts = spec.get("options", {})
        if k in opts and isinstance(opts[k], str):
            return True
    return False


def validate_voice_rate(rate: Any) -> float:
    """Validate that voice_rate is a finite float within [0.25, 4.0]."""
    try:
        val = float(rate)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Invalid voice_rate {rate!r}: must be a number within [{MIN_VOICE_RATE}, {MAX_VOICE_RATE}]"
        ) from exc
    if not math.isfinite(val) or val < MIN_VOICE_RATE or val > MAX_VOICE_RATE:
        raise ValueError(
            f"Invalid voice_rate {rate!r}: must be finite and within [{MIN_VOICE_RATE}, {MAX_VOICE_RATE}]"
        )
    return val


def _validate_finite_float(name: str, value: Any) -> float:
    try:
        val = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid {name} {value!r}: must be a finite number") from exc
    if not math.isfinite(val):
        raise ValueError(f"Invalid {name} {value!r}: must be a finite number")
    return val


def validate_voice_pitch(pitch: Any) -> float:
    """Validate that voice_pitch is a finite float within [0.25, 4.0]."""
    val = _validate_finite_float("voice_pitch", pitch)
    if val < MIN_VOICE_PITCH or val > MAX_VOICE_PITCH:
        raise ValueError(
            f"Invalid voice_pitch {pitch!r}: must be finite and within [{MIN_VOICE_PITCH}, {MAX_VOICE_PITCH}]"
        )
    return val


def validate_tts_volume(volume: Any) -> float:
    """Validate that tts_volume is a finite float within [0.01, 5.0]."""
    val = _validate_finite_float("tts_volume", volume)
    if val < MIN_TTS_VOLUME or val > MAX_TTS_VOLUME:
        raise ValueError(
            f"Invalid tts_volume {volume!r}: must be finite and within [{MIN_TTS_VOLUME}, {MAX_TTS_VOLUME}]"
        )
    return val


def parse_typed_value(
    raw: str,
    *,
    key: Optional[str] = None,
    engine_id: Optional[str] = None,
) -> Any:
    text = str(raw).strip()
    if key is not None and (is_secret_key(key) or is_string_schema_option(key, engine_id)):
        return text
    lower = text.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    # Preserve leading-zero strings (e.g. "007", "00123") and scientific/hex-like strings (e.g. "48291e30")
    if _LEADING_ZERO_INT_RE.match(text) or "e" in lower:
        return text
    try:
        if "." not in text:
            return int(text)
    except ValueError:
        pass
    try:
        val = float(text)
        if not math.isfinite(val):
            return text
        return val
    except ValueError:
        return text


def parse_option_value(key: str, raw: str, engine_id: Optional[str] = None) -> Any:
    """Parse a CLI option value while preserving strings for secret keys and string-schema fields."""
    return parse_typed_value(raw, key=key, engine_id=engine_id)


def parse_kv_options(pairs: Optional[List[str]], engine_id: Optional[str] = None) -> Dict[str, Any]:
    """Parse key=value CLI option pairs without type-coercing string-schema or secret keys."""
    parsed: Dict[str, Any] = {}
    for item in pairs or []:
        if "=" not in item:
            raise ValueError(f"Invalid --option '{item}': expected key=value format")
        key, raw_val = item.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError(f"Invalid --option '{item}': empty key")
        parsed[key] = parse_option_value(key, raw_val, engine_id=engine_id)
    return parsed


def mask_secret(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        if not value:
            return value
        text = value
    else:
        text = str(value)
        if not text:
            return text
    if len(text) <= 12:
        return "***"
    return f"{text[:3]}***{text[-3:]}"


def _redact_url_secrets(text: str) -> str:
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
        if ":" in userinfo:
            netloc = f"***:***@{hostport}"
        else:
            netloc = f"***@{hostport}"
        changed = True
    query = parsed.query
    if query:
        pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
        new_pairs: List[Tuple[str, str]] = []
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


def _redact_recursive(value: Any, *, key: Optional[str] = None) -> Any:
    if isinstance(value, dict):
        return {k: _redact_recursive(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_recursive(item, key=key) for item in value]
    if isinstance(value, tuple):
        return [_redact_recursive(item, key=key) for item in value]
    if key is not None and is_secret_key(key):
        if value is None or value == "":
            return value
        return mask_secret(value)
    if isinstance(value, str) and "://" in value:
        return _redact_url_secrets(value)
    return value


def _infer_engine_deployment(profile: Dict[str, Any]) -> Tuple[str, bool]:
    active = profile.get("active") if isinstance(profile.get("active"), dict) else {}
    raw_engine = str(active.get("tts_engine") or "").strip().lower()
    if raw_engine == "mimo-tts":
        raw_engine = "mimo_tts"
    spec = SUPPORTED_TTS_ENGINES.get(raw_engine)
    deployment = str(spec.get("deployment") or "cloud") if spec else "cloud"
    if deployment not in {"cloud", "local"}:
        deployment = "cloud"
    return deployment, (deployment == "cloud")


def redact_profile(profile: Dict[str, Any]) -> Dict[str, Any]:
    clean = copy.deepcopy(profile)
    redacted = _redact_recursive(clean)
    if isinstance(redacted, dict) and isinstance(redacted.get("active"), dict):
        deployment, needs_network = _infer_engine_deployment(redacted)
        redacted["deployment"] = deployment
        redacted["needs_network"] = needs_network
    return redacted


def format_redacted_profile(profile: Dict[str, Any]) -> Dict[str, Any]:
    """Return a redacted profile summary enriched with deployment ('cloud'|'local') and needs_network."""
    redacted = redact_profile(profile)
    if isinstance(redacted, dict):
        deployment, needs_network = _infer_engine_deployment(redacted)
        redacted.setdefault("deployment", deployment)
        redacted.setdefault("needs_network", needs_network)
    return redacted


def load_voice_profile(
    profile_path: Optional[Path] = None,
    mimo_env_path: Optional[Path] = None,
) -> Dict[str, Any]:
    path = Path(profile_path) if profile_path else DEFAULT_PROFILE_PATH
    profile = default_voice_profile(mimo_env_path=mimo_env_path)
    try:
        if not path.exists():
            return profile
    except OSError as exc:
        warn_msg = f"Failed to access voice profile {path}: {exc}; falling back to defaults."
        print(f"[WARN] {warn_msg}", file=sys.stderr)
        profile["load_error"] = warn_msg
        profile["warnings"] = [warn_msg]
        return profile

    if tomllib is None:
        raise RuntimeError(
            f"Cannot read {path}: 'tomllib' requires Python 3.11+ (or install 'tomli')."
        )

    try:
        with path.open("rb") as fh:
            loaded = tomllib.load(fh)
    except OSError as exc:
        warn_msg = f"Failed to read voice profile {path}: {exc}; falling back to defaults."
        print(f"[WARN] {warn_msg}", file=sys.stderr)
        profile["load_error"] = warn_msg
        profile["warnings"] = [warn_msg]
        return profile
    except tomllib.TOMLDecodeError as exc:
        warn_msg = f"Failed to parse voice profile {path}: {exc}; falling back to defaults."
        print(f"[WARN] {warn_msg}", file=sys.stderr)
        profile["load_error"] = warn_msg
        profile["warnings"] = [warn_msg]
        return profile

    if isinstance(loaded.get("active"), dict):
        profile["active"].update(loaded["active"])
    if isinstance(loaded.get("engines"), dict):
        for engine_id, cfg in loaded["engines"].items():
            if isinstance(cfg, dict):
                merged = copy.deepcopy(profile["engines"].get(engine_id, {}))
                merged.update(cfg)
                profile["engines"][engine_id] = merged
    return profile


def _escape_toml_string(text: str) -> str:
    out: List[str] = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\f":
            out.append("\\f")
        elif ch == "\r":
            out.append("\\r")
        else:
            code = ord(ch)
            if code < 0x20 or code == 0x7F:
                out.append(f"\\u{code:04x}")
            else:
                out.append(ch)
    return "".join(out)


def _format_toml_key(key: str) -> str:
    if re.match(r"^[A-Za-z0-9_-]+$", key):
        return key
    return f'"{_escape_toml_string(key)}"'


def _format_toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float cannot be serialized to TOML: {value!r}")
        return repr(value)
    if isinstance(value, str):
        return f'"{_escape_toml_string(value)}"'
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_format_toml_value(v) for v in value if v is not None) + "]"
    if isinstance(value, dict):
        items = ", ".join(
            f"{_format_toml_key(str(k))} = {_format_toml_value(v)}"
            for k, v in value.items()
            if v is not None
        )
        return "{ " + items + " }"
    return _format_toml_value(str(value))


def _sanitize_for_toml(obj: Any) -> Any:
    """Recursively strip None values and validate finite floats before TOML serialization."""
    if isinstance(obj, dict):
        return {str(k): _sanitize_for_toml(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_for_toml(v) for v in obj if v is not None]
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError(f"Non-finite float cannot be serialized to TOML: {obj!r}")
        return obj
    return obj


def _dump_toml_stdlib(data: Dict[str, Any]) -> str:
    """Pure-stdlib TOML serializer fallback when tomli_w is unavailable."""
    lines: List[str] = []

    def _emit_table(table: Dict[str, Any], prefix: Tuple[str, ...] = ()) -> None:
        scalar_items: List[Tuple[str, Any]] = []
        nested_items: List[Tuple[str, Dict[str, Any]]] = []
        for k, v in table.items():
            if v is None:
                continue
            if isinstance(v, dict):
                nested_items.append((str(k), v))
            else:
                scalar_items.append((str(k), v))
        if prefix and (scalar_items or not nested_items):
            header = ".".join(_format_toml_key(p) for p in prefix)
            if lines and lines[-1] != "":
                lines.append("")
            lines.append(f"[{header}]")
        for k, v in scalar_items:
            lines.append(f"{_format_toml_key(k)} = {_format_toml_value(v)}")
        for k, sub in nested_items:
            _emit_table(sub, prefix + (k,))

    _emit_table(data)
    return "\n".join(lines) + ("\n" if lines else "")


def save_voice_profile(profile: Dict[str, Any], profile_path: Optional[Path] = None) -> Path:
    path = Path(profile_path) if profile_path else DEFAULT_PROFILE_PATH
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    persistable = {
        k: v
        for k, v in profile.items()
        if k not in _TRANSIENT_PROFILE_KEYS
    }
    clean_profile = _sanitize_for_toml(persistable)
    try:
        import tomli_w  # Lazy import so voice_profile works in pure stdlib environments

        payload_bytes = tomli_w.dumps(clean_profile).encode("utf-8")
    except ModuleNotFoundError:
        payload_bytes = _dump_toml_stdlib(clean_profile).encode("utf-8")

    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload_bytes)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp_path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return path


def update_voice_profile(
    profile: Dict[str, Any],
    *,
    engine: Optional[str] = None,
    voice_name: Optional[str] = None,
    voice_rate: Optional[float] = None,
    voice_pitch: Optional[float] = None,
    tts_volume: Optional[float] = None,
    options: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    updated = copy.deepcopy(profile)
    active = updated.setdefault("active", {})
    engines = updated.setdefault("engines", {})

    if engine is not None:
        engine_id = normalize_engine_name(engine)
        previous_engine = active.get("tts_engine")
        active["tts_engine"] = engine_id
        if voice_name is None and (not active.get("voice_name") or previous_engine != engine_id):
            active["voice_name"] = SUPPORTED_TTS_ENGINES[engine_id]["default_voice"]
    else:
        engine_id = normalize_engine_name(active.get("tts_engine", "edge_tts"))

    if voice_name is not None:
        active["voice_name"] = voice_name
    if voice_rate is not None:
        active["voice_rate"] = validate_voice_rate(voice_rate)
    if voice_pitch is not None:
        active["voice_pitch"] = validate_voice_pitch(voice_pitch)
    if tts_volume is not None:
        active["tts_volume"] = validate_tts_volume(tts_volume)

    if options:
        engine_cfg = engines.setdefault(engine_id, {})
        for key, value in options.items():
            if value is None:
                continue
            if (is_secret_key(key) or is_string_schema_option(key, engine_id)) and not isinstance(value, str):
                engine_cfg[key] = str(value)
            else:
                engine_cfg[key] = value

    return updated


def import_from_mimo_env(env_path: Optional[Path] = None) -> Dict[str, Any]:
    discovered = discover_mimo_env_path(env_path)
    if not discovered:
        raise FileNotFoundError(
            f"MiMo env file not found. Copy config/mimo_tts.env.example to {PLUGIN_MIMO_ENV_PATH} "
            "or pass --source-env <path>."
        )
    mimo = load_mimo_speech_from_env(discovered)
    # Strip all secret keys before returning/persisting; api_key is resolved dynamically at runtime
    # via env_file inside resolve_effective_voice().
    non_secret_opts = {
        k: v
        for k, v in (mimo.get("tts_options") or {}).items()
        if not is_secret_key(k)
    }
    non_secret_opts["env_file"] = str(discovered)
    return {
        "active": {
            "tts_engine": "mimo_tts",
            "voice_name": mimo["voice_name"],
            "voice_rate": 1.0,
            "voice_pitch": 1.0,
            "tts_volume": 1.0,
        },
        "engines": {
            "mimo_tts": non_secret_opts,
        },
    }


def resolve_effective_voice(
    profile: Dict[str, Any],
    *,
    override_engine: Optional[str] = None,
    override_voice_name: Optional[str] = None,
    override_rate: Optional[float] = None,
    override_pitch: Optional[float] = None,
    override_volume: Optional[float] = None,
    override_options: Optional[Dict[str, Any]] = None,
    mimo_env_path: Optional[Path] = None,
) -> Tuple[str, str, float, float, float, Dict[str, Any]]:
    active = profile.get("active", {})
    env_provider_raw = os.environ.get("TTS_PROVIDER", "").strip()
    env_provider = ""
    if env_provider_raw:
        try:
            env_provider = normalize_engine_name(env_provider_raw)
        except ValueError:
            env_provider = ""

    raw_engine = override_engine or active.get("tts_engine") or env_provider or "edge_tts"
    engine_id = normalize_engine_name(raw_engine)
    spec = SUPPORTED_TTS_ENGINES[engine_id]

    merged_options = copy.deepcopy(spec["options"])
    saved_options = profile.get("engines", {}).get(engine_id, {})
    saved_dict = saved_options if isinstance(saved_options, dict) else {}
    override_dict = override_options if isinstance(override_options, dict) else {}

    if engine_id == "mimo_tts":
        env_hint_raw = override_dict.get("env_file") or saved_dict.get("env_file")
        env_hint = Path(str(env_hint_raw)).expanduser() if env_hint_raw else mimo_env_path
        mimo = load_mimo_speech_from_env(env_hint)
        for k, v in mimo["tts_options"].items():
            if v is not None and v != "":
                merged_options[k] = v

    for k, v in saved_dict.items():
        if v is None:
            continue
        if isinstance(v, str) and v == "" and merged_options.get(k):
            continue
        merged_options[k] = v

    if override_dict:
        merged_options.update(override_dict)

    raw_voice = override_voice_name if override_voice_name is not None else active.get("voice_name", "")
    if override_engine and override_voice_name is None and normalize_engine_name(override_engine) != active.get("tts_engine"):
        raw_voice = spec["default_voice"]

    voice_name = str(raw_voice or spec["default_voice"]).strip()
    rate = validate_voice_rate(override_rate if override_rate is not None else active.get("voice_rate", 1.0))
    pitch = validate_voice_pitch(override_pitch if override_pitch is not None else active.get("voice_pitch", 1.0))
    volume = validate_tts_volume(override_volume if override_volume is not None else active.get("tts_volume", 1.0))
    return engine_id, voice_name, rate, pitch, volume, merged_options
