#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Standalone, portable TTS voice profile manager for the NarratoAI Film & TV Narration plugin."""

from __future__ import annotations

import copy
import os
import re
import stat
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore

SCRIPT_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPT_DIR.parents[2]
PLUGIN_MIMO_ENV_PATH = PLUGIN_ROOT / "config" / "mimo_tts.env"
LEGACY_MIMO_ENV_PATH = Path.home() / ".config" / "video-recap" / "config.env"

DEFAULT_PROFILE_DIR = Path.home() / ".gemini" / "config" / "narratoai-film-narration"
DEFAULT_PROFILE_PATH = DEFAULT_PROFILE_DIR / "voice_config.toml"

SECRET_FIELD_NAMES = frozenset(
    {
        "api_key",
        "secret_key",
        "speech_key",
        "token",
        "sk",
        "ak",
    }
)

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
                value = _VAR_REF_RE.sub(
                    lambda m: resolved.get(m.group(1), os.environ.get(m.group(1), "")),
                    value,
                )
        else:
            value = raw_value.split(" #", 1)[0].strip()
            value = _VAR_REF_RE.sub(
                lambda m: resolved.get(m.group(1), os.environ.get(m.group(1), "")),
                value,
            )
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


def load_mimo_speech_from_env(env_path: Optional[Path] = None) -> Dict[str, Any]:
    """Load MiMo TTS & ASR settings from discovered config file or process environment."""
    discovered = discover_mimo_env_path(env_path)
    env_vars = parse_shell_env_file(discovered) if discovered else {}

    def _get(name: str, default: str = "") -> str:
        val = env_vars.get(name)
        if val is not None and val != "":
            return val
        return os.environ.get(name, default)

    tts_api_key = _get("MIMO_TTS_API_KEY") or _get("MIMO_SPEECH_API_KEY")
    asr_api_key = _get("MIMO_ASR_API_KEY") or _get("MIMO_SPEECH_API_KEY")

    return {
        "env_file": str(discovered) if discovered else "",
        "has_tts_key": bool(tts_api_key),
        "voice_name": _get("MIMO_TTS_VOICE", "冰糖"),
        "tts_options": {
            "api_key": tts_api_key,
            "api_url": _get("MIMO_TTS_API_URL", "https://api.xiaomimimo.com/v1"),
            "model": _get("MIMO_TTS_MODEL", "mimo-v2.5-tts"),
            "style_instruction": "",
            "audio_format": "mp3",
            "timeout": int(parse_typed_value(_get("TTS_TIMEOUT", "90"))),
            "retries": int(parse_typed_value(_get("TTS_RETRIES", "2"))),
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
    """Return default voice profile: MiMo TTS when configured, otherwise zero-config Edge TTS."""
    mimo = load_mimo_speech_from_env(mimo_env_path)
    if mimo["has_tts_key"]:
        return {
            "active": {
                "tts_engine": "mimo_tts",
                "voice_name": mimo["voice_name"],
                "voice_rate": 1.0,
                "voice_pitch": 1.0,
                "tts_volume": 1.0,
            },
            "engines": {
                "mimo_tts": mimo["tts_options"],
            },
        }
    return {
        "active": {
            "tts_engine": "edge_tts",
            "voice_name": "zh-CN-YunxiNeural",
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


def parse_typed_value(raw: str) -> Any:
    text = str(raw).strip()
    lower = text.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    try:
        if "." not in text and "e" not in lower:
            return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def mask_secret(value: Any) -> Any:
    if not isinstance(value, str) or not value:
        return value
    if len(value) <= 6:
        return "***"
    return f"{value[:3]}***{value[-3:]}"


def redact_profile(profile: Dict[str, Any]) -> Dict[str, Any]:
    clean = copy.deepcopy(profile)
    engines = clean.get("engines", {})
    if isinstance(engines, dict):
        for engine_cfg in engines.values():
            if not isinstance(engine_cfg, dict):
                continue
            for key, val in list(engine_cfg.items()):
                if key.lower() in SECRET_FIELD_NAMES and isinstance(val, str) and val:
                    engine_cfg[key] = mask_secret(val)
    return clean


def load_voice_profile(
    profile_path: Optional[Path] = None,
    mimo_env_path: Optional[Path] = None,
) -> Dict[str, Any]:
    path = Path(profile_path) if profile_path else DEFAULT_PROFILE_PATH
    profile = default_voice_profile(mimo_env_path=mimo_env_path)
    try:
        if not path.exists():
            return profile
        with path.open("rb") as fh:
            loaded = tomllib.load(fh)
    except OSError:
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


def _format_toml_key(key: str) -> str:
    if re.match(r"^[A-Za-z0-9_-]+$", key):
        return key
    escaped = key.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _format_toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        escaped = (
            value.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\b", "\\b")
            .replace("\t", "\\t")
            .replace("\n", "\\n")
            .replace("\f", "\\f")
            .replace("\r", "\\r")
        )
        return f'"{escaped}"'
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_format_toml_value(v) for v in value) + "]"
    if isinstance(value, dict):
        items = ", ".join(f"{_format_toml_key(str(k))} = {_format_toml_value(v)}" for k, v in value.items() if v is not None)
        return "{ " + items + " }"
    return _format_toml_value(str(value))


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
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import tomli_w  # Lazy import so voice_profile works in pure stdlib environments

        with path.open("wb") as fh:
            tomli_w.dump(profile, fh)
    except ModuleNotFoundError:
        path.write_text(_dump_toml_stdlib(profile), encoding="utf-8")
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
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
        active["voice_rate"] = float(voice_rate)
    if voice_pitch is not None:
        active["voice_pitch"] = float(voice_pitch)
    if tts_volume is not None:
        active["tts_volume"] = float(tts_volume)

    if options:
        engine_cfg = engines.setdefault(engine_id, {})
        for key, value in options.items():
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
    return {
        "active": {
            "tts_engine": "mimo_tts",
            "voice_name": mimo["voice_name"],
            "voice_rate": 1.0,
            "voice_pitch": 1.0,
            "tts_volume": 1.0,
        },
        "engines": {
            "mimo_tts": mimo["tts_options"],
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
) -> Tuple[str, str, float, float, float, Dict[str, Any]]:
    active = profile.get("active", {})
    engine_id = normalize_engine_name(override_engine or active.get("tts_engine", "edge_tts"))
    spec = SUPPORTED_TTS_ENGINES[engine_id]

    merged_options = copy.deepcopy(spec["options"])
    saved_options = profile.get("engines", {}).get(engine_id, {})
    if isinstance(saved_options, dict):
        merged_options.update(saved_options)
    if override_options:
        merged_options.update(override_options)

    if engine_id == "mimo_tts" and not merged_options.get("api_key"):
        env_hint = Path(merged_options["env_file"]) if merged_options.get("env_file") else None
        mimo = load_mimo_speech_from_env(env_hint)
        for k, v in mimo["tts_options"].items():
            if not merged_options.get(k) and v:
                merged_options[k] = v

    raw_voice = override_voice_name if override_voice_name is not None else active.get("voice_name", "")
    if override_engine and override_voice_name is None and normalize_engine_name(override_engine) != active.get("tts_engine"):
        raw_voice = spec["default_voice"]

    voice_name = str(raw_voice or spec["default_voice"]).strip()
    rate = float(override_rate if override_rate is not None else active.get("voice_rate", 1.0))
    pitch = float(override_pitch if override_pitch is not None else active.get("voice_pitch", 1.0))
    volume = float(override_volume if override_volume is not None else active.get("tts_volume", 1.0))
    return engine_id, voice_name, rate, pitch, volume, merged_options
