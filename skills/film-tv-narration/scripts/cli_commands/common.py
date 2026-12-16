#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Shared stdlib helpers for NarratoAI CLI subcommands (compact emission, path parsing, runtime staging)."""

from __future__ import annotations

import importlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

CLI_VERSION = "3.0.0"
SCRIPTS_DIR = Path(__file__).resolve().parent.parent
SKILL_ROOT = SCRIPTS_DIR.parent
WORKERS_SRC_DIR = SKILL_ROOT / "references" / "workers"
CORE_SRC_DIR = SCRIPTS_DIR / "narration_core"

MAX_COMPACT_DIAGNOSTICS = 25


def _cap_list_field(obj: Dict[str, Any], key: str, limit: int = MAX_COMPACT_DIAGNOSTICS) -> None:
    val = obj.get(key)
    if isinstance(val, list) and len(val) > limit:
        overflow = len(val) - limit
        obj[key] = val[:limit]
        obj[f"{key}_truncated_count"] = overflow
        obj["truncated_count"] = int(obj.get("truncated_count", 0)) + overflow


def compactify_payload(payload: Dict[str, Any], *, limit: int = MAX_COMPACT_DIAGNOSTICS) -> Dict[str, Any]:
    """Return a shallow-copied payload with errors/warnings capped at `limit` items."""
    out = dict(payload)
    _cap_list_field(out, "errors", limit)
    _cap_list_field(out, "warnings", limit)
    val = out.get("validation")
    if isinstance(val, dict):
        val_copy = dict(val)
        _cap_list_field(val_copy, "errors", limit)
        _cap_list_field(val_copy, "warnings", limit)
        out["validation"] = val_copy
    return out


def emit_json(payload: Dict[str, Any], exit_code: int = 0, *, compact: bool = True) -> None:
    """Emit JSON to stdout (compact by default, indented when compact=False) and exit if exit_code != 0."""
    if compact:
        out = compactify_payload(payload)
        print(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    if exit_code != 0:
        sys.exit(exit_code)


def make_emitter(args: Any) -> Callable[[Dict[str, Any], int], None]:
    """Create a narration_core-compatible emit_fn(payload, exit_code) honoring args.compact."""
    compact = bool(getattr(args, "compact", True))

    def _emit_fn(payload: Dict[str, Any], exit_code: int = 0) -> None:
        emit_json(payload, exit_code=exit_code, compact=compact)

    return _emit_fn


def extract_script_items(raw_data: Any) -> List[Dict[str, Any]]:
    if isinstance(raw_data, list):
        return raw_data
    if isinstance(raw_data, dict):
        if isinstance(raw_data.get("items"), list):
            return raw_data["items"]
        if isinstance(raw_data.get("clips"), list):
            return raw_data["clips"]
    raise ValueError("Script JSON must be a list of clip objects or an object containing an 'items' or 'clips' list")


def renumber_script_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for idx, item in enumerate(items, start=1):
        new_item = dict(item)
        new_item["_id"] = idx
        if int(new_item.get("OST", 0)) == 1:
            new_item["narration"] = f"播放原片+{idx}"
        out.append(new_item)
    return out


def parse_time_arg_to_seconds(raw: str) -> float:
    text = str(raw or "").strip()
    if not text:
        return 0.0
    if ":" not in text:
        return float(text)
    parts = text.replace(",", ".").split(":")
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    raise ValueError(f"Unsupported timestamp format: {raw}")


def split_path_list_safe(entries: Optional[Sequence[str]]) -> List[str]:
    """Expand CLI path arguments without splitting existing file paths that contain commas."""
    out: List[str] = []
    for entry in entries or []:
        s = str(entry or "").strip()
        if not s:
            continue
        if s.startswith("[") and s.endswith("]"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    for item in parsed:
                        p = str(item or "").strip()
                        if p:
                            out.append(p)
                    continue
            except Exception:
                pass
        if Path(s).expanduser().exists():
            out.append(s)
            continue
        if "," in s:
            parts = [p.strip() for p in s.split(",") if p.strip()]
            if parts and all(Path(p).expanduser().exists() for p in parts):
                out.extend(parts)
            elif len(parts) > 1:
                out.extend(parts)
            else:
                out.append(s)
        else:
            out.append(s)
    return out


def resolve_video_map(video_arg: str = "", videos_arg: Optional[Sequence[str]] = None) -> Dict[int, str]:
    """Build 1-based video_id -> video_path mapping from --video and/or --videos."""
    raw_list: List[str] = split_path_list_safe(videos_arg)
    if video_arg and str(video_arg).strip():
        v_str = str(video_arg).strip()
        if not raw_list:
            raw_list.append(v_str)
    return {idx: str(Path(p).expanduser().resolve()) for idx, p in enumerate(raw_list, start=1)}


def safe_parse_per_video_float_map(raw: Any, *, default_scalar: float = 0.0) -> Tuple[float, Dict[int, float]]:
    """Parse scalar float or per-episode '1:0.0,2:-5.3' map."""
    if raw is None or str(raw).strip() == "":
        return default_scalar, {}
    text = str(raw).strip()
    if ":" not in text and "@" not in text:
        return float(text), {}
    mapping_out: Dict[int, float] = {}
    for tok in re.split(r"[,;]+", text):
        tok = tok.strip()
        if not tok:
            continue
        m = re.match(r"^[vV]?(\d+)\s*[:@=]\s*([+-]?\d+(?:\.\d+)?)$", tok)
        if not m:
            raise ValueError(f"Invalid per-video float token: {tok}")
        mapping_out[int(m.group(1))] = float(m.group(2))
    return default_scalar, mapping_out


def transform_combined_subtitles_per_video(
    raw_sub: str,
    *,
    default_offset: float = 0.0,
    offset_map: Optional[Dict[int, float]] = None,
    default_scale: float = 1.0,
    scale_map: Optional[Dict[int, float]] = None,
) -> str:
    """Apply scalar or per-episode (video_id -> offset/scale) transforms to combined_subtitles.txt."""
    from narration_core.episode_splitter import transform_srt_timestamps

    off_map = offset_map or {}
    sc_map = scale_map or {}
    if not off_map and not sc_map:
        return transform_srt_timestamps(raw_sub, scale=default_scale, offset_seconds=default_offset)

    vid_re = re.compile(r"^\s*#\s*视频\s*(\d+)(?:\s*[:：]|$)")
    sections: List[Tuple[int, List[str]]] = []
    cur_vid = 1
    cur_lines: List[str] = []
    for line in str(raw_sub or "").splitlines(keepends=True):
        m = vid_re.match(line)
        if m:
            if cur_lines:
                sections.append((cur_vid, cur_lines))
            cur_vid = int(m.group(1))
            cur_lines = [line]
        else:
            cur_lines.append(line)
    if cur_lines:
        sections.append((cur_vid, cur_lines))

    out_chunks: List[str] = []
    for vid, lines in sections:
        chunk = "".join(lines)
        off_v = off_map.get(vid, default_offset)
        sc_v = sc_map.get(vid, default_scale)
        if abs(off_v) > 1e-6 or abs(sc_v - 1.0) > 1e-7:
            chunk = transform_srt_timestamps(chunk, scale=sc_v, offset_seconds=off_v)
        out_chunks.append(chunk)
    return "".join(out_chunks)


def resolve_override(mod_name: str, attr_name: str) -> Any:
    """Lazy-import `mod_name.attr_name`, honoring any test monkeypatch set on `film_narration_cli`."""
    cli_mod = sys.modules.get("film_narration_cli")
    if cli_mod is not None and attr_name in cli_mod.__dict__:
        return cli_mod.__dict__[attr_name]
    return getattr(importlib.import_module(mod_name), attr_name)


def stage_worker_runtime_for_dir(work_dir: Path) -> Dict[str, Any]:
    """Stage `<work_dir>/.narratoai/wt.pyz` + `<work_dir>/_workers/*.md` (never emits legacy _worker_tools.py)."""
    from narration_core.zipapp_builder import stage_worker_runtime

    workers_src = WORKERS_SRC_DIR if WORKERS_SRC_DIR.is_dir() else None
    core_src = CORE_SRC_DIR if CORE_SRC_DIR.is_dir() else None
    return stage_worker_runtime(
        work_dir,
        workers_src_dir=workers_src,
        core_src_dir=core_src,
    )
