#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Pure-stdlib voice configuration reader, secret redactor, and CPS resolver.

Python 3.9+ compatible: uses stdlib `tomllib` on Python 3.11+ and falls back to
a tiny pure-stdlib flat/nested-table TOML parser on Python 3.9-3.10.
Zero `__file__` lookups of plugin repository files (safe inside `.pyz` zipapp).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

try:
    import tomllib  # Python 3.11+
except ImportError:
    tomllib = None  # type: ignore[assignment]

DEFAULT_VOICE_PROFILE_PATH = (
    Path.home() / ".gemini" / "config" / "narratoai-film-narration" / "voice_config.toml"
)

EXPECTED_CPS_AT_1_2X = 5.95
P10_SAFE_CPS_AT_1_2X = 4.85

ENGINE_DEPLOYMENTS: Dict[str, str] = {
    "mimo_tts": "cloud",
    "edge_tts": "cloud",
    "doubaotts": "cloud",
    "qwen3_tts": "cloud",
    "azure_speech": "cloud",
    "soulvoice": "cloud",
    "indextts": "local",
    "indextts_macos": "local",
    "indextts2": "local",
    "omnivoice": "local",
    "voxcpm_05b": "local",
    "voxcpm_2b": "local",
}

_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")
_KEY_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_SECRET_EXACT_KEYS = frozenset(
    {
        "sk",
        "ak",
        "key",
        "apikey",
        "appkey",
        "accesskey",
        "secretkey",
        "privatekey",
        "speechkey",
        "subscriptionkey",
        "ttskey",
        "mimokey",
        "token",
        "accesstoken",
        "refreshtoken",
        "authtoken",
        "apitoken",
        "idtoken",
        "sessiontoken",
        "bearertoken",
        "csrftoken",
        "xsrftoken",
        "password",
        "passwd",
        "pwd",
        "passphrase",
        "secret",
        "appsecret",
        "clientsecret",
        "apisecret",
        "credential",
        "credentials",
        "creds",
        "authorization",
        "auth",
        "bearer",
        "cookie",
        "cookies",
    }
)
_SECRET_SEGMENTS = frozenset(
    {
        "secret",
        "secrets",
        "password",
        "passwd",
        "pwd",
        "passphrase",
        "credential",
        "credentials",
        "apikey",
        "appkey",
        "accesskey",
        "secretkey",
        "privatekey",
        "speechkey",
        "subscriptionkey",
        "authorization",
        "auth",
        "bearer",
        "cookie",
        "cookies",
        "sk",
        "ak",
    }
)
_SECRET_KEY_PREFIXES = frozenset(
    {
        "api",
        "app",
        "access",
        "secret",
        "private",
        "speech",
        "subscription",
        "tts",
        "mimo",
        "client",
        "auth",
        "master",
        "signing",
    }
)
_NON_SECRET_TOKEN_PREFIXES = frozenset(
    {
        "max",
        "min",
        "num",
        "total",
        "input",
        "output",
        "prompt",
        "completion",
        "context",
        "chunk",
        "batch",
    }
)
_EXPORT_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")
_VAR_REF_RE = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?")


def is_secret_key(key: str) -> bool:
    """Return True if a config/env key name represents a secret or credential."""
    raw = str(key or "").strip()
    if not raw:
        return False
    norm = _CAMEL_BOUNDARY_RE.sub(r"\1_\2", raw).lower()
    parts = [p for p in _KEY_SPLIT_RE.split(norm) if p]
    if not parts:
        return False
    compact = "".join(parts)
    if norm in _SECRET_EXACT_KEYS or compact in _SECRET_EXACT_KEYS:
        return True
    if any(p in _SECRET_SEGMENTS for p in parts):
        return True
    if parts[-1] == "key":
        return True
    if parts[-1] == "token":
        if len(parts) == 1 or parts[-2] not in _NON_SECRET_TOKEN_PREFIXES:
            return True
    for idx in range(1, len(parts)):
        if parts[idx] == "key" and parts[idx - 1] in _SECRET_KEY_PREFIXES:
            return True
    return False


def mask_secret_str(val: Any) -> Any:
    """Mask a secret string value while keeping short prefix/suffix for long tokens."""
    if val is None:
        return None
    text = val if isinstance(val, str) else str(val)
    if not text:
        return text
    if len(text) <= 12:
        return "***"
    return f"{text[:3]}***{text[-3:]}"


def redact_url_secrets(text: str) -> str:
    """Redact userinfo passwords and secret query parameters embedded in URLs."""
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
    return urllib.parse.urlunsplit(
        (parsed.scheme, netloc, parsed.path, query, parsed.fragment)
    )


def redact_recursive(obj: Any, *, force_mask: bool = False) -> Any:
    """Recursively redact secret keys and secret URL parameters in dicts/lists."""
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            is_sec = force_mask or is_secret_key(str(k))
            out[k] = redact_recursive(v, force_mask=is_sec)
        return out
    if isinstance(obj, list):
        return [redact_recursive(item, force_mask=force_mask) for item in obj]
    if force_mask:
        if obj is None or obj == "":
            return obj
        return mask_secret_str(obj)
    if isinstance(obj, str):
        return redact_url_secrets(obj)
    return obj


def _strip_toml_comment(raw: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(raw):
        if escaped:
            escaped = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "#":
                return raw[:idx].strip()
    return raw.strip()


def _parse_toml_scalar(raw: str) -> Any:
    val = _strip_toml_comment(raw)
    if not val:
        return ""
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        try:
            return json.loads(val)
        except Exception:
            return val[1:-1]
    if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
        return val[1:-1]
    if val == "true":
        return True
    if val == "false":
        return False
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        items: List[Any] = []
        buf: List[str] = []
        in_s = False
        in_d = False
        esc = False
        for ch in inner:
            if esc:
                buf.append(ch)
                esc = False
                continue
            if in_d:
                buf.append(ch)
                if ch == "\\":
                    esc = True
                elif ch == '"':
                    in_d = False
            elif in_s:
                buf.append(ch)
                if ch == "'":
                    in_s = False
            else:
                if ch == '"':
                    in_d = True
                    buf.append(ch)
                elif ch == "'":
                    in_s = True
                    buf.append(ch)
                elif ch == ",":
                    part = "".join(buf).strip()
                    if part:
                        items.append(_parse_toml_scalar(part))
                    buf = []
                else:
                    buf.append(ch)
        tail = "".join(buf).strip()
        if tail:
            items.append(_parse_toml_scalar(tail))
        return items
    if re.fullmatch(r"[+-]?\d+(?:_\d+)*", val):
        return int(val.replace("_", ""))
    if re.fullmatch(r"[+-]?\d+(?:_\d+)*(?:\.\d+(?:_\d+)*)?(?:[eE][+-]?\d+)?", val):
        return float(val.replace("_", ""))
    return val


def parse_toml_fallback(text: str) -> Dict[str, Any]:
    """Pure-stdlib fallback TOML reader for flat and dotted [table] configs (Py 3.9/3.10)."""
    root: Dict[str, Any] = {}
    current: Dict[str, Any] = root
    for raw_line in str(text or "").splitlines():
        line = _strip_toml_comment(raw_line)
        if not line:
            continue
        if line.startswith("[") and line.endswith("]") and not line.startswith("[["):
            section_path = [p.strip().strip('"').strip("'") for p in line[1:-1].split(".") if p.strip()]
            node = root
            for part in section_path:
                nxt = node.get(part)
                if not isinstance(nxt, dict):
                    nxt = {}
                    node[part] = nxt
                node = nxt
            current = node
            continue
        if "=" not in line:
            continue
        k_raw, v_raw = line.split("=", 1)
        key = k_raw.strip().strip('"').strip("'")
        if not key:
            continue
        current[key] = _parse_toml_scalar(v_raw)
    return root


def load_toml_file(path: Path) -> Dict[str, Any]:
    """Load a TOML file using stdlib tomllib (3.11+) or pure-stdlib fallback (3.9+)."""
    if tomllib is not None:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
            return data if isinstance(data, dict) else {}
    return parse_toml_fallback(path.read_text(encoding="utf-8"))


def get_engine_deployment(engine: str) -> Tuple[str, bool]:
    """Return (deployment, needs_network) for a TTS engine name."""
    eng = str(engine or "").strip().lower()
    deployment = ENGINE_DEPLOYMENTS.get(eng, "cloud")
    return deployment, deployment == "cloud"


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


def discover_mimo_env_path(
    explicit_path: Optional[Path] = None,
    profile_path: Optional[Path] = None,
) -> Optional[Path]:
    """Discover MiMo TTS env file in priority order without __file__ repo lookups."""
    candidates: List[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path).expanduser())
    env_override = os.environ.get("MIMO_ENV_FILE", "").strip()
    if env_override:
        candidates.append(Path(env_override).expanduser())
    for env_key in ("NARRATOAI_PLUGIN_DIR", "PLUGIN_ROOT"):
        p_dir = os.environ.get(env_key, "").strip()
        if p_dir:
            candidates.append(Path(p_dir).expanduser() / "config" / "mimo_tts.env")
    if profile_path is not None:
        candidates.append(profile_path.parent / "mimo_tts.env")
    candidates.extend(
        [
            Path.home() / ".gemini" / "config" / "plugins" / "narratoai-film-narration" / "config" / "mimo_tts.env",
            Path.home() / ".gemini" / "antigravity" / "plugins" / "narratoai-film-narration" / "config" / "mimo_tts.env",
            Path.home() / ".gemini" / "plugins" / "narratoai-film-narration" / "config" / "mimo_tts.env",
            Path.home() / ".config" / "video-recap" / "config.env",
        ]
    )
    seen: Set[str] = set()
    for cand in candidates:
        key = str(cand)
        if key in seen:
            continue
        seen.add(key)
        try:
            if cand.exists() and cand.is_file():
                return cand
        except OSError:
            continue
    return None


def discover_series_profile_voice_rate(
    series_profile: str = "",
    search_dirs: Sequence[Path] = (),
) -> Optional[float]:
    """Read voice_rate from an explicit series_profile.json or auto-discovered *_series_profile.json."""
    candidates: List[Path] = []
    if series_profile:
        candidates.append(Path(series_profile).expanduser().resolve())
    else:
        seen_dirs: Set[Path] = set()
        for raw_d in search_dirs:
            try:
                d = Path(raw_d).expanduser().resolve()
            except Exception:
                continue
            if d in seen_dirs or not d.is_dir():
                continue
            seen_dirs.add(d)
            for p in sorted(d.glob("*_series_profile.json")):
                if p.is_file():
                    candidates.append(p)
            sp_plain = d / "series_profile.json"
            if sp_plain.is_file():
                candidates.append(sp_plain)
    for cand in candidates:
        try:
            if not cand.exists() or not cand.is_file():
                continue
            data = json.loads(cand.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            ropts = data.get("render_options") or {}
            raw_rate = ropts.get("voice_rate") if isinstance(ropts, dict) else None
            if raw_rate is None:
                raw_rate = data.get("voice_rate")
            if raw_rate is not None:
                r = float(raw_rate)
                if 0.25 <= r <= 4.0:
                    return max(0.5, min(2.5, r))
        except Exception:
            continue
    return None


def resolve_validation_voice_rate(
    voice_rate: float = 0.0,
    *,
    profile_path: Optional[Path] = None,
    series_profile: str = "",
    search_dirs: Sequence[Path] = (),
) -> float:
    """Resolve effective voice_rate: explicit (>0) -> series_profile -> voice_config.toml -> 1.0."""
    try:
        explicit = float(voice_rate or 0.0)
    except (TypeError, ValueError):
        explicit = 0.0
    if explicit > 0:
        return max(0.5, min(2.5, explicit))
    sp_rate = discover_series_profile_voice_rate(
        series_profile=series_profile, search_dirs=search_dirs
    )
    if sp_rate is not None:
        return sp_rate
    pp = profile_path or DEFAULT_VOICE_PROFILE_PATH
    try:
        if pp.exists():
            prof = load_toml_file(pp)
            active = prof.get("active") or {}
            raw_rate = active.get("voice_rate")
            if raw_rate is not None and float(raw_rate) > 0:
                return max(0.5, min(2.5, float(raw_rate)))
    except OSError:
        pass
    except Exception as exc:
        print(f"[WARN] Failed to parse voice_config.toml ({pp}): {exc}", file=sys.stderr)
    return 1.0


def resolve_validation_cps_pair(
    voice_rate: float = 0.0,
    *,
    expected_cps: float = 0.0,
    p10_safe_cps: float = 0.0,
    profile_path: Optional[Path] = None,
    series_profile: str = "",
    search_dirs: Sequence[Path] = (),
) -> Tuple[float, float]:
    """Resolve (expected_cps, p10_safe_cps) from explicit args -> series_profile -> voice_config.toml -> defaults."""
    rate = resolve_validation_voice_rate(
        voice_rate,
        profile_path=profile_path,
        series_profile=series_profile,
        search_dirs=search_dirs,
    )
    exp = float(expected_cps or 0.0)
    p10 = float(p10_safe_cps or 0.0)
    if exp <= 0 or p10 <= 0:
        pp = profile_path or DEFAULT_VOICE_PROFILE_PATH
        try:
            if pp.exists():
                prof = load_toml_file(pp)
                active = prof.get("active") or {}
                eng = str(active.get("tts_engine") or active.get("engine") or "")
                eng_cfg = (prof.get("engines") or {}).get(eng) or {}
                if exp <= 0:
                    raw_exp = active.get("expected_cps") or eng_cfg.get("expected_cps") or 0.0
                    if float(raw_exp) > 0:
                        exp = float(raw_exp)
                if p10 <= 0:
                    raw_p10 = active.get("p10_safe_cps") or eng_cfg.get("p10_safe_cps") or 0.0
                    if float(raw_p10) > 0:
                        p10 = float(raw_p10)
        except OSError:
            pass
        except Exception as exc:
            print(f"[WARN] Failed to read CPS overrides from {pp}: {exc}", file=sys.stderr)
    exp_custom = exp > 0
    if exp <= 0:
        exp = round(EXPECTED_CPS_AT_1_2X * (rate / 1.2), 3)
    if p10 <= 0:
        p10 = (
            round(exp * 0.85, 3)
            if exp_custom
            else round(P10_SAFE_CPS_AT_1_2X * (rate / 1.2), 3)
        )
    return round(exp, 3), round(p10, 3)


def build_voice_config_show_payload(
    *,
    profile: str = "",
    mimo_env: str = "",
) -> Dict[str, Any]:
    """Build redacted voice-config-show payload with deployment and needs_network flags."""
    profile_path = Path(profile).expanduser().resolve() if profile else DEFAULT_VOICE_PROFILE_PATH
    sandbox_restricted = False
    profile_error = ""
    exists = False
    raw_profile: Dict[str, Any] = {}
    try:
        exists = profile_path.exists()
        if exists:
            raw_profile = load_toml_file(profile_path)
    except OSError as exc:
        sandbox_restricted = True
        profile_error = str(exc)
        exists = False
        raw_profile = {}
    except Exception as exc:
        print(f"[WARN] Failed to parse voice_config.toml ({profile_path}): {exc}", file=sys.stderr)
        profile_error = str(exc)
        raw_profile = {}

    explicit_mimo = Path(mimo_env).expanduser().resolve() if mimo_env else None
    mimo_env_path = discover_mimo_env_path(explicit_mimo, profile_path=profile_path)
    mimo_vars: Dict[str, str] = {}
    if mimo_env_path:
        try:
            mimo_vars = parse_shell_env_file(mimo_env_path)
            if not mimo_vars and mimo_env_path.exists():
                mimo_env_path.open("rb").close()
        except OSError as exc:
            sandbox_restricted = True
            if not profile_error:
                profile_error = str(exc)
            mimo_vars = {}
    elif explicit_mimo is not None:
        try:
            explicit_mimo.exists()
        except OSError as exc:
            sandbox_restricted = True
            if not profile_error:
                profile_error = str(exc)

    mimo_tts_key = (
        mimo_vars.get("MIMO_TTS_API_KEY")
        or mimo_vars.get("MIMO_SPEECH_API_KEY")
        or os.environ.get("MIMO_TTS_API_KEY")
        or os.environ.get("MIMO_SPEECH_API_KEY")
        or ""
    )
    has_mimo_key = bool(mimo_tts_key)

    redacted_profile = redact_recursive(raw_profile)
    filtered_mimo_vars = {
        k: v for k, v in mimo_vars.items() if str(k).startswith(("MIMO_", "TTS_"))
    }
    redacted_mimo = redact_recursive(filtered_mimo_vars)
    if exists and raw_profile:
        active = raw_profile.get("active") or {}
        eff_engine = str(active.get("tts_engine") or active.get("engine") or "").strip()
        if not eff_engine:
            eff_engine = "mimo_tts" if has_mimo_key else "edge_tts"
        eff_hint = f"{eff_engine} (voice_config.toml)"
    elif has_mimo_key:
        eff_engine = "mimo_tts"
        eff_hint = f"mimo_tts ({mimo_env_path.name})" if mimo_env_path else "mimo_tts (env)"
        redacted_profile = redact_recursive(
            {
                "active": {
                    "tts_engine": "mimo_tts",
                    "voice_name": mimo_vars.get("MIMO_TTS_VOICE")
                    or os.environ.get("MIMO_TTS_VOICE")
                    or "冰糖",
                    "voice_rate": 1.0,
                },
                "engines": {
                    "mimo_tts": {
                        "api_key": mimo_tts_key,
                        "api_url": mimo_vars.get("MIMO_TTS_API_URL")
                        or os.environ.get("MIMO_TTS_API_URL")
                        or "https://api.xiaomimimo.com/v1",
                        "model": mimo_vars.get("MIMO_TTS_MODEL")
                        or os.environ.get("MIMO_TTS_MODEL")
                        or "mimo-v2.5-tts",
                        "env_file": str(mimo_env_path) if mimo_env_path else "",
                    }
                },
            }
        )
    elif sandbox_restricted:
        eff_engine = "unknown"
        eff_hint = "sandbox_restricted (run `film-narration voice-config show` outside sandbox)"
    else:
        eff_engine = "edge_tts"
        eff_hint = "edge_tts (default)"

    deployment, needs_network = get_engine_deployment(eff_engine)

    payload: Dict[str, Any] = {
        "status": "ok",
        "profile_path": str(profile_path),
        "exists": exists,
        "effective_engine": eff_engine,
        "effective_engine_hint": eff_hint,
        "deployment": deployment,
        "needs_network": needs_network,
        "mimo_env_detected": bool(mimo_env_path and has_mimo_key) or has_mimo_key,
        "mimo_env_path": str(mimo_env_path) if mimo_env_path else "",
        "profile": redacted_profile,
    }
    if sandbox_restricted:
        payload["sandbox_restricted"] = True
    if profile_error:
        payload["profile_error"] = profile_error
    if redacted_mimo:
        payload["mimo_env_config"] = redacted_mimo
    return payload


def cmd_voice_config_show(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    payload = build_voice_config_show_payload(
        profile=getattr(args, "profile", "") or "",
        mimo_env=getattr(args, "mimo_env", "") or "",
    )
    emit_fn(payload, 0)
