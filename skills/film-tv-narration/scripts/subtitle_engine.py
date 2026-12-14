#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Standalone subtitle reader, multi-video combiner, ASR client, and strict script validator."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple


def __getattr__(name: str) -> Any:
    if name == "requests":
        import requests as _requests

        return _requests
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

TIMESTAMP_RE = re.compile(r"^(?:\d{2}:)?\d{2}:\d{2},\d{3}$")
SCRIPT_RANGE_RE = re.compile(
    r"^(?P<start>\d{2}:\d{2}:\d{2}[,.]\d{3})-(?P<end>\d{2}:\d{2}:\d{2}[,.]\d{3})$"
)
SRT_RANGE_RE = re.compile(
    r"(?P<start>(?:\d{2}:)?\d{2}:\d{2}[,.]\d{3})\s*-->\s*"
    r"(?P<end>(?:\d{2}:)?\d{2}:\d{2}[,.]\d{3})"
)
VIDEO_HEADER_RE = re.compile(r"^#\s*视频\s*(?P<video_id>\d+)(?:\s*[:：]\s*(?P<video_name>.+?))?\s*$")

NARRATION_CHARS_PER_SECOND = 4.6
EXPECTED_CPS_AT_DEFAULT_RATE = 5.65
P10_SAFE_CPS_AT_DEFAULT_RATE = 4.85
DEFAULT_VALIDATION_VOICE_RATE = 1.2
NARRATION_DURATION_TOLERANCE_SECONDS = 0.5
PACING_FREEZE_RATIO_LIMIT = 1.55
PACING_P10_FREEZE_RATIO_LIMIT = 1.50
PACING_WARN_RATIO_LIMIT = 1.30
OVERLONG_SOURCE_TRIM_RATIO = 1.35
OVERLONG_SOURCE_TRIM_MIN_SEC = 6.0
PUBLIC_SCRIPT_FIELDS = ["_id", "video_id", "video_name", "timestamp", "picture", "narration", "OST"]
_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_VTT_TIMESTAMP_TAG_RE = re.compile(r"<(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3}>")
_ASS_OVERRIDE_RE = re.compile(r"\{[^}]*\\[^}]*\}")
_ASS_TIME_RE = re.compile(r"^(?P<h>\d+):(?P<m>\d{1,2}):(?P<s>\d{1,2})[.,](?P<frac>\d{1,3})$")
_ASS_DRAWING_RE = re.compile(
    r"\{[^}]*\\p[1-9]\d*(?![a-zA-Z])[^}]*\}.*?(?:\{[^}]*\\p0(?![a-zA-Z0-9])[^}]*\}|$)",
    re.IGNORECASE,
)


def strip_subtitle_markup(text: str) -> str:
    """Remove HTML (<font ...>, <i>, <b>), WebVTT (<00:00:12.500>), and ASS ({\\...}) inline styling tags from subtitle text."""
    cleaned = _HTML_TAG_RE.sub("", str(text or ""))
    cleaned = _VTT_TIMESTAMP_TAG_RE.sub("", cleaned)
    cleaned = _ASS_OVERRIDE_RE.sub("", cleaned)
    return cleaned


def _ass_timestamp_to_ms(raw: str) -> Optional[int]:
    m = _ASS_TIME_RE.match(str(raw or "").strip())
    if not m:
        return None
    h = int(m.group("h"))
    mm = int(m.group("m"))
    s = int(m.group("s"))
    frac = m.group("frac")
    if len(frac) == 1:
        ms = int(frac) * 100
    elif len(frac) == 2:
        ms = int(frac) * 10
    else:
        ms = int(frac[:3])
    return ((h * 60 + mm) * 60 + s) * 1000 + ms


def _looks_like_ass(content: str, sub_path: str = "") -> bool:
    raw = str(content or "")
    low = raw.lower()
    if sub_path and Path(sub_path).suffix.lower() in {".ass", ".ssa"}:
        return "dialogue:" in low or not SRT_RANGE_RE.search(raw)
    return "[events]" in low and "dialogue:" in low and not SRT_RANGE_RE.search(raw)


def ass_to_srt_text(content: str, *, strip_tags: bool = True) -> str:
    """Convert ASS/SSA subtitle text to canonical SRT blocks in pure Python."""
    in_events = False
    field_names: List[str] = [
        "layer",
        "start",
        "end",
        "style",
        "name",
        "marginl",
        "marginr",
        "marginv",
        "effect",
        "text",
    ]
    parsed: List[Tuple[int, int, int, str]] = []

    for order_idx, raw_line in enumerate(str(content or "").splitlines()):
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            in_events = line.lower() == "[events]"
            continue
        if not in_events:
            # Also tolerate standalone Dialogue: snippets without an [Events] header
            if not line.lower().startswith("dialogue:"):
                continue
        if line.lower().startswith("format:"):
            cols = [c.strip().lower() for c in line.split(":", 1)[1].split(",") if c.strip()]
            if cols:
                field_names = cols
            continue
        if not line.lower().startswith("dialogue:"):
            continue

        body = line.split(":", 1)[1].lstrip()
        max_splits = max(1, len(field_names) - 1)
        parts = body.split(",", max_splits)
        if len(parts) < len(field_names):
            continue
        row = {field_names[i]: parts[i].strip() for i in range(len(field_names))}
        start_ms = _ass_timestamp_to_ms(row.get("start", ""))
        end_ms = _ass_timestamp_to_ms(row.get("end", ""))
        if start_ms is None or end_ms is None or end_ms <= start_ms:
            continue

        raw_text = row.get("text", "")
        cleaned_raw = _ASS_DRAWING_RE.sub("", raw_text)
        text = cleaned_raw.replace("\\N", " ").replace("\\n", " ").replace("\\h", " ")
        if strip_tags:
            text = strip_subtitle_markup(text)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        parsed.append((start_ms, end_ms, order_idx, text))

    parsed.sort(key=lambda item: (item[0], item[1], item[2]))
    blocks: List[str] = []
    seen_cues: set[Tuple[int, int, str]] = set()
    cue_idx = 0
    for s_ms, e_ms, _ord, text in parsed:
        cue_key = (s_ms, e_ms, text)
        if cue_key in seen_cues:
            continue
        seen_cues.add(cue_key)
        cue_idx += 1
        blocks.append(f"{cue_idx}\n{ms_to_timestamp(s_ms)} --> {ms_to_timestamp(e_ms)}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


@dataclass(frozen=True)
class SubtitleCue:
    video_id: int
    video_name: str
    start_ms: int
    end_ms: int
    text: str
    timestamp: str


@dataclass(frozen=True)
class ScriptValidationResult:
    valid: bool
    errors: List[str]
    items: List[Dict[str, Any]]
    warnings: List[str] = field(default_factory=list)


def _flexible_time_to_ms(raw: str) -> int:
    text = str(raw or "").strip().replace(",", ".")
    if not text:
        raise ValueError("Empty timestamp value")
    if text.startswith("-") or text.startswith("+"):
        raise ValueError(f"Invalid signed timestamp: {raw}")
    if ":" not in text:
        val = float(text)
        if not math.isfinite(val) or val < 0:
            raise ValueError(f"Invalid seconds timestamp: {raw}")
        return int(round(val * 1000))
    parts = text.split(":")
    if len(parts) == 2:
        if not re.match(r"^\d+$", parts[0]):
            raise ValueError(f"Invalid minutes in timestamp: {raw}")
        mm = int(parts[0])
        ss = float(parts[1])
        if not math.isfinite(ss) or ss < 0 or ss >= 60:
            raise ValueError(f"Invalid seconds in timestamp: {raw}")
        return int(round((mm * 60 + ss) * 1000))
    if len(parts) == 3:
        if not re.match(r"^\d+$", parts[0]) or not re.match(r"^\d+$", parts[1]):
            raise ValueError(f"Invalid HH:MM in timestamp: {raw}")
        hh = int(parts[0])
        mm = int(parts[1])
        ss = float(parts[2])
        if not math.isfinite(ss) or mm < 0 or mm >= 60 or ss < 0 or ss >= 60:
            raise ValueError(f"Invalid HH:MM:SS timestamp: {raw}")
        return int(round((hh * 3600 + mm * 60 + ss) * 1000))
    raise ValueError(f"Unsupported timestamp format: {raw}")


_EXCLUDE_VID_AT_RE = re.compile(r"^(?:v|ep)?([1-9]\d*)$", re.IGNORECASE)
_EXCLUDE_VID_PREFIX_RE = re.compile(r"^(?:v|ep)([1-9]\d*):(.*)$", re.IGNORECASE)


def parse_exclude_ranges(raw: str) -> List[Tuple[Optional[int], int, int]]:
    """Parse comma/semicolon-separated hard-exclusion ranges into [(video_id_or_None, start_ms, end_ms), ...].

    Supports formats like:
      - '00:00:00-00:00:08,00:03:29-00:04:33,00:49:19-00:51:51'
      - '1:00:39:00,500-00:42:00,000' (millisecond commas preserved)
      - '1:00:00:00-00:00:08', '1@00:00:00-00:00:08', 'v1:00:00:00-00:00:08'
      - '0-8.5,209-273' (seconds)

    Raises ValueError on any malformed token, prefix, or timestamp.
    """
    text = str(raw or "").strip()
    if not text:
        return []
    # Protect SRT millisecond commas (e.g. ':00,500') before splitting on ',' or ';'
    protected = re.sub(r"(:\d{1,2}),(\d{3})(?=\D|$)", r"\1.\2", text)
    tokens = [t.strip() for t in re.split(r"[;,]", protected) if t.strip()]
    ranges: List[Tuple[Optional[int], int, int]] = []
    for tok in tokens:
        vid: Optional[int] = None
        range_part = tok
        if "@" in tok:
            vid_raw, rest = tok.split("@", 1)
            if "@" in rest:
                raise ValueError(f"排除区间包含多余 '@' 符号: {tok}")
            m_at = _EXCLUDE_VID_AT_RE.match(vid_raw.strip())
            if not m_at:
                raise ValueError(f"排除区间视频前缀无效 (应为正整数或 vN@): {tok}")
            vid = int(m_at.group(1))
            range_part = rest.strip()
        else:
            m_vp = _EXCLUDE_VID_PREFIX_RE.match(tok)
            if m_vp:
                vid = int(m_vp.group(1))
                range_part = m_vp.group(2).strip()

        parts = range_part.split("-")
        if len(parts) != 2:
            raise ValueError(f"排除区间格式应为 'start-end'，收到: {tok}")
        s_raw, e_raw = parts[0].strip(), parts[1].strip()
        if not s_raw or not e_raw:
            raise ValueError(f"排除区间缺少开始或结束时间: {tok}")

        # Detect explicit numeric video_id prefix (e.g. '1:00:00:00-00:00:08' or '2:10-20'):
        # left side has strictly more colons than right side.
        if vid is None and s_raw.count(":") > e_raw.count(":") and ":" in s_raw:
            cand_vid, cand_s = s_raw.split(":", 1)
            cand_vid_s = cand_vid.strip()
            if not re.match(r"^[1-9]\d*$", cand_vid_s):
                raise ValueError(f"排除区间视频编号必须为正整数: {tok}")
            vid = int(cand_vid_s)
            s_raw = cand_s.strip()

        s_ms = _flexible_time_to_ms(s_raw)
        e_ms = _flexible_time_to_ms(e_raw)
        if e_ms <= s_ms:
            raise ValueError(f"排除区间结束时间必须大于开始时间: {tok}")
        ranges.append((vid, s_ms, e_ms))
    return ranges


def parse_per_video_float_map(
    raw: str | float | int | None,
    *,
    default: float = 0.0,
) -> Tuple[float, Dict[int, float]]:
    """Parse a scalar float ('-5.3') or per-episode map ('1:0.0,2:-5.3') into (default_scalar, {video_id: value})."""
    if raw is None:
        return float(default), {}
    if isinstance(raw, (int, float)):
        val = float(raw)
        if not math.isfinite(val):
            raise ValueError(f"Invalid float value: {raw}")
        return val, {}
    text = str(raw).strip()
    if not text:
        return float(default), {}
    tokens = [t.strip() for t in re.split(r"[;,]", text) if t.strip()]
    if len(tokens) == 1 and ":" not in tokens[0] and "=" not in tokens[0]:
        val = float(tokens[0])
        if not math.isfinite(val):
            raise ValueError(f"Invalid scalar float value: {raw}")
        return val, {}

    scalar_default = float(default)
    per_video: Dict[int, float] = {}
    for tok in tokens:
        sep = ":" if ":" in tok else ("=" if "=" in tok else "")
        if not sep:
            val = float(tok)
            if not math.isfinite(val):
                raise ValueError(f"Invalid float token: {tok}")
            scalar_default = val
            continue
        k_raw, v_raw = tok.split(sep, 1)
        k_clean = k_raw.strip()
        if k_clean.lower() in {"default", "*"}:
            val = float(v_raw.strip())
            if not math.isfinite(val):
                raise ValueError(f"Invalid default float value: {tok}")
            scalar_default = val
            continue
        m_vid = _EXCLUDE_VID_AT_RE.match(k_clean)
        if not m_vid:
            raise ValueError(f"Invalid per-video key '{k_raw}' in '{raw}' (expected positive integer video_id)")
        val = float(v_raw.strip())
        if not math.isfinite(val):
            raise ValueError(f"Invalid float value in '{tok}'")
        per_video[int(m_vid.group(1))] = val
    return scalar_default, per_video


def detect_subtitle_encoding(path: str | Path) -> str:
    """Detect subtitle file text encoding with BOM-first UTF-32/UTF-16/UTF-8 priority."""
    raw = Path(path).read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if raw.startswith(b"\xff\xfe\x00\x00") or raw.startswith(b"\x00\x00\xfe\xff"):
        return "utf-32"
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return "utf-16"
    # Detect BOM-less UTF-16 by checking NUL byte density on even/odd positions
    sample = raw[:4096]
    if len(sample) >= 8:
        even_nuls = sum(1 for i in range(0, len(sample), 2) if sample[i] == 0)
        odd_nuls = sum(1 for i in range(1, len(sample), 2) if sample[i] == 0)
        half = len(sample) / 2.0
        if odd_nuls / half > 0.25 and even_nuls / half < 0.05:
            return "utf-16-le"
        if even_nuls / half > 0.25 and odd_nuls / half < 0.05:
            return "utf-16-be"
    for enc in ("utf-8", "gb18030", "big5", "cp1252", "latin-1"):
        try:
            raw.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    return "utf-8"


def read_subtitle_text(path: str | Path) -> str:
    """Read SRT/ASS/SSA/VTT/text subtitle file with BOM-first automatic encoding detection."""
    raw = Path(path).read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    if raw.startswith(b"\xff\xfe\x00\x00") or raw.startswith(b"\x00\x00\xfe\xff"):
        return raw.decode("utf-32", errors="replace")
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    enc = detect_subtitle_encoding(path)
    try:
        return raw.decode(enc)
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace")


def timestamp_to_ms(timestamp: str) -> int:
    value = str(timestamp or "").strip().replace(".", ",")
    if not TIMESTAMP_RE.match(value):
        raise ValueError(f"时间戳格式错误: {timestamp}")
    parts = value.split(":")
    if len(parts) == 2:
        hh = 0
        mm, rest = parts
    else:
        hh_s, mm, rest = parts
        hh = int(hh_s)
    ss, ms = rest.split(",")
    return ((hh * 60 + int(mm)) * 60 + int(ss)) * 1000 + int(ms)


def ms_to_timestamp(ms: int) -> str:
    if ms < 0:
        raise ValueError("毫秒时间不能为负数")
    hours, rem = divmod(int(ms), 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def parse_script_timestamp_range(timestamp_range: str) -> Tuple[int, int, str]:
    value = str(timestamp_range or "").strip().replace(".", ",")
    match = SCRIPT_RANGE_RE.match(value)
    if not match:
        raise ValueError("时间戳格式应为 'HH:MM:SS,mmm-HH:MM:SS,mmm'")
    start = timestamp_to_ms(match.group("start"))
    end = timestamp_to_ms(match.group("end"))
    return start, end, f"{ms_to_timestamp(start)}-{ms_to_timestamp(end)}"


def _ms_to_ass_timestamp(ms: int) -> str:
    clamped = max(0, int(ms))
    total_cs = int(round(clamped / 10.0))
    hours, rem = divmod(total_cs, 360_000)
    minutes, rem = divmod(rem, 6_000)
    seconds, centis = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centis:02d}"


def transform_srt_timestamps(
    content: str,
    *,
    scale: float = 1.0,
    offset_seconds: float = 0.0,
    time_map_fn: Optional[Callable[[float], float]] = None,
) -> str:
    """Apply affine transform (t_new = t * scale + offset_seconds) or custom time_map_fn(old_sec -> new_sec) to all SRT/VTT timestamp ranges."""
    sc = float(scale if scale is not None else 1.0)
    if time_map_fn is None and sc <= 0.0:
        raise ValueError(f"Subtitle time scale must be > 0, got {sc}")
    offset_ms = float(offset_seconds or 0.0) * 1000.0
    if time_map_fn is None and abs(sc - 1.0) <= 1e-7 and abs(offset_ms) <= 1e-3:
        return str(content or "")

    def _replace(match: re.Match[str]) -> str:
        s_ms = timestamp_to_ms(match.group("start"))
        e_ms = timestamp_to_ms(match.group("end"))
        if time_map_fn is not None:
            new_s = max(0, int(round(float(time_map_fn(s_ms / 1000.0)) * 1000.0)))
            new_e = max(0, int(round(float(time_map_fn(e_ms / 1000.0)) * 1000.0)))
            if new_e <= new_s:
                new_e = new_s + 100
        else:
            dur_ms = max(100, int(round((e_ms - s_ms) * sc)))
            new_s = max(0, int(round(s_ms * sc + offset_ms)))
            new_e = max(new_s + min(dur_ms, 100), int(round(e_ms * sc + offset_ms)))
            if new_e <= new_s:
                new_e = new_s + 100
        return f"{ms_to_timestamp(new_s)} --> {ms_to_timestamp(new_e)}"

    return SRT_RANGE_RE.sub(_replace, str(content or ""))


def transform_ass_timestamps(
    content: str,
    *,
    scale: float = 1.0,
    offset_seconds: float = 0.0,
    time_map_fn: Optional[Callable[[float], float]] = None,
) -> Tuple[str, int]:
    """Apply affine transform (t_new = t * scale + offset_seconds) or custom time_map_fn(old_sec -> new_sec) to ASS/SSA Dialogue/Comment cues while preserving styles/tags."""
    sc = float(scale if scale is not None else 1.0)
    if time_map_fn is None and sc <= 0.0:
        raise ValueError(f"Subtitle time scale must be > 0, got {sc}")
    offset_ms = float(offset_seconds or 0.0) * 1000.0

    in_events = False
    start_idx = 1
    end_idx = 2
    field_count = 10
    changed = 0
    out_lines: List[str] = []

    for raw_line in str(content or "").splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_events = stripped.lower() == "[events]"
            out_lines.append(raw_line)
            continue
        if in_events and stripped.lower().startswith("format:"):
            cols = [c.strip().lower() for c in stripped.split(":", 1)[1].split(",") if c.strip()]
            if "start" in cols and "end" in cols:
                start_idx = cols.index("start")
                end_idx = cols.index("end")
                field_count = len(cols)
            out_lines.append(raw_line)
            continue

        low = stripped.lower()
        if low.startswith("dialogue:") or low.startswith("comment:"):
            prefix, rest = raw_line.split(":", 1)
            leading_ws = " " if rest.startswith(" ") else ""
            body = rest.lstrip()
            parts = body.split(",", max(1, field_count - 1))
            if len(parts) > max(start_idx, end_idx):
                s_ms = _ass_timestamp_to_ms(parts[start_idx])
                e_ms = _ass_timestamp_to_ms(parts[end_idx])
                if s_ms is not None and e_ms is not None:
                    if time_map_fn is not None:
                        new_s = max(0, int(round(float(time_map_fn(s_ms / 1000.0)) * 1000.0)))
                        new_e = max(0, int(round(float(time_map_fn(e_ms / 1000.0)) * 1000.0)))
                        if new_e <= new_s and e_ms > s_ms:
                            new_e = new_s + 100
                        parts[start_idx] = _ms_to_ass_timestamp(new_s)
                        parts[end_idx] = _ms_to_ass_timestamp(new_e)
                    elif abs(sc - 1.0) > 1e-7 or abs(offset_ms) > 1e-3:
                        dur_ms = max(100, int(round(max(0, e_ms - s_ms) * sc)))
                        new_s = max(0, int(round(s_ms * sc + offset_ms)))
                        new_e = max(new_s + min(dur_ms, 100), int(round(e_ms * sc + offset_ms)))
                        if new_e <= new_s and e_ms > s_ms:
                            new_e = new_s + 100
                        parts[start_idx] = _ms_to_ass_timestamp(new_s)
                        parts[end_idx] = _ms_to_ass_timestamp(new_e)
                    changed += 1
                    raw_line = f"{prefix}:{leading_ws}{','.join(parts)}"
        out_lines.append(raw_line)

    return "\n".join(out_lines) + ("\n" if out_lines else ""), changed


def calibrate_subtitle_file(
    subtitle_path: str | Path,
    *,
    scale: float = 1.0,
    offset_seconds: float = 0.0,
    output_path: Optional[str | Path] = None,
    backup_dir: Optional[str | Path] = None,
    from_backup: bool = False,
) -> Dict[str, Any]:
    """Calibrate an .srt/.ass/.ssa file in-place (with non-destructive backup) or to output_path, normalizing to UTF-8."""
    import shutil

    src = Path(subtitle_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Subtitle file not found: {subtitle_path}")
    dst = Path(output_path).expanduser().resolve() if output_path else src
    dst.parent.mkdir(parents=True, exist_ok=True)

    backup_path = ""
    read_src = src
    if backup_dir is not None:
        bdir = Path(backup_dir).expanduser().resolve()
        bdir.mkdir(parents=True, exist_ok=True)
        bak = bdir / src.name
        if not bak.exists():
            shutil.copy2(src, bak)
        backup_path = str(bak)
        if from_backup and bak.exists():
            read_src = bak

    enc_before = detect_subtitle_encoding(read_src)
    raw_text = read_subtitle_text(read_src)
    is_ass = _looks_like_ass(raw_text, str(read_src))

    if is_ass:
        transformed, cue_count = transform_ass_timestamps(
            raw_text,
            scale=scale,
            offset_seconds=offset_seconds,
        )
        fmt = "ass"
    else:
        transformed = transform_srt_timestamps(
            raw_text,
            scale=scale,
            offset_seconds=offset_seconds,
        )
        cue_count = len(SRT_RANGE_RE.findall(transformed))
        fmt = "srt"

    dst.write_text(transformed, encoding="utf-8", newline="\n")
    return {
        "status": "ok",
        "path": str(dst),
        "source": str(read_src),
        "backup_path": backup_path,
        "format": fmt,
        "encoding_before": enc_before,
        "encoding_after": "utf-8",
        "cues_transformed": cue_count,
        "scale": round(float(scale), 6),
        "offset_seconds": round(float(offset_seconds), 3),
    }


def combine_subtitles(
    subtitle_paths: Sequence[str],
    video_paths: Optional[Sequence[str]] = None,
    *,
    strip_tags: bool = True,
    offset_seconds: float | Dict[int, float] | str = 0.0,
    time_scale: float | Dict[int, float] | str = 1.0,
    offset_sec: Optional[float | Dict[int, float] | str] = None,
    scale: Optional[float | Dict[int, float] | str] = None,
) -> str:
    """Combine one or more SRT/ASS/SSA files into multi-video '# 视频 N: filename' sections.

    Supports both scalar and per-episode dict/string offsets and time scales
    (e.g., offset_sec={1: 0.0, 2: -5.3} or offset_seconds='1:0.0,2:-5.3').
    """
    vpaths = [str(p).strip() for p in (video_paths or []) if str(p).strip()]
    sections: List[str] = []

    raw_offset = offset_sec if offset_sec is not None else offset_seconds
    raw_scale = scale if scale is not None else time_scale

    if isinstance(raw_offset, dict):
        off_default = 0.0
        off_map = {int(k): float(v) for k, v in raw_offset.items()}
    else:
        off_default, off_map = parse_per_video_float_map(raw_offset, default=0.0)

    if isinstance(raw_scale, dict):
        sc_default = 1.0
        sc_map = {int(k): float(v) for k, v in raw_scale.items()}
    else:
        sc_default, sc_map = parse_per_video_float_map(raw_scale, default=1.0)

    for index, sub_path in enumerate(subtitle_paths, start=1):
        if not os.path.exists(sub_path):
            raise FileNotFoundError(f"Subtitle file not found: {sub_path}")
        raw_content = read_subtitle_text(sub_path).strip()
        if _looks_like_ass(raw_content, str(sub_path)):
            content = ass_to_srt_text(raw_content, strip_tags=strip_tags).strip()
        else:
            content = strip_subtitle_markup(raw_content).strip() if strip_tags else raw_content
        sc = float(sc_map.get(index, sc_default))
        off = float(off_map.get(index, off_default))
        if abs(sc - 1.0) > 1e-7 or abs(off) > 1e-6:
            content = transform_srt_timestamps(content, scale=sc, offset_seconds=off)
        video_path = vpaths[index - 1] if index <= len(vpaths) else ""
        if video_path:
            header = f"# 视频 {index}: {os.path.basename(video_path)}\n字幕文件: {os.path.basename(sub_path)}"
        else:
            header = f"# 视频 {index}\n字幕文件: {os.path.basename(sub_path)}"
        sections.append(f"{header}\n\n{content}".strip() if content else header)
    return "\n\n".join(sections)


def _split_subtitle_sections(
    subtitle_content: str,
    video_paths: Sequence[str],
) -> List[Tuple[int, str, str]]:
    sections: List[Tuple[int, str, str]] = []
    current_video_id = 1
    current_video_name = os.path.basename(video_paths[0]) if video_paths else ""
    current_lines: List[str] = []
    saw_header = False

    for line in str(subtitle_content or "").splitlines():
        header_match = VIDEO_HEADER_RE.match(line.strip())
        if header_match:
            if current_lines or saw_header:
                sections.append((current_video_id, current_video_name, "\n".join(current_lines)))
                current_lines = []
            saw_header = True
            current_video_id = int(header_match.group("video_id"))
            header_name = str(header_match.group("video_name") or "").strip()
            fallback_name = (
                os.path.basename(video_paths[current_video_id - 1])
                if 1 <= current_video_id <= len(video_paths)
                else ""
            )
            current_video_name = header_name or fallback_name
            continue
        current_lines.append(line)

    if current_lines or not sections:
        sections.append((current_video_id, current_video_name, "\n".join(current_lines)))
    return sections


def build_subtitle_index(
    subtitle_content: str,
    video_paths: Optional[Iterable[str]] = None,
) -> List[SubtitleCue]:
    """Parse combined or single SRT content into structured SubtitleCue list."""
    vpaths = [str(p).strip() for p in (video_paths or []) if str(p).strip()]
    cues: List[SubtitleCue] = []
    for video_id, video_name, section_text in _split_subtitle_sections(subtitle_content, vpaths):
        if _looks_like_ass(section_text):
            section_text = ass_to_srt_text(section_text, strip_tags=True)
        lines = section_text.splitlines()
        i = 0
        while i < len(lines):
            match = SRT_RANGE_RE.search(lines[i])
            if not match:
                i += 1
                continue
            start_ms = timestamp_to_ms(match.group("start"))
            end_ms = timestamp_to_ms(match.group("end"))
            i += 1
            text_lines: List[str] = []
            while i < len(lines) and lines[i].strip() != "" and not SRT_RANGE_RE.search(lines[i]):
                text_lines.append(lines[i].strip())
                i += 1
            if end_ms > start_ms:
                clean_text = strip_subtitle_markup(" ".join(text_lines)).strip()
                cues.append(
                    SubtitleCue(
                        video_id=video_id,
                        video_name=video_name,
                        start_ms=start_ms,
                        end_ms=end_ms,
                        text=clean_text,
                        timestamp=f"{ms_to_timestamp(start_ms)}-{ms_to_timestamp(end_ms)}",
                    )
                )
    return cues


def _coerce_positive_int(value: Any) -> Optional[int]:
    try:
        num = int(value)
        return num if num >= 1 else None
    except (TypeError, ValueError):
        return None


_INTERNAL_PAUSE_PUNCT_RE = re.compile(r"(?:…+|—+|[，。！？；：、,!?;:])")
_TRAILING_PUNCT_STRIP = "，。！？；：、—…,.!?;: \t\r\n"
_QUOTE_BRACKET_CHARS = "“”\"'‘’()（）[]【】《》<>·~-"
_SPOKEN_TOKEN_RE = re.compile(
    r"(?P<pct>\d+(?:\.\d+)?%)"
    r"|(?P<year>(?:1[89]|20)\d{2})(?=\s*年)"
    r"|(?P<num>\d+(?:\.\d+)?)"
    r"|(?P<word>[A-Za-z]+)"
    r"|(?P<cjk>[\u4e00-\u9fff])"
    r"|(?P<other>[^\s，。！？；：、—…,.!?;:])"
)


def _int_to_zh_syllables(n: int) -> int:
    """Estimate spoken Chinese syllable count for a non-negative integer."""
    if n < 0:
        return 1 + _int_to_zh_syllables(-n)
    if n <= 10:
        return 1
    if n < 20:
        return 2
    if n < 100:
        return 2 if n % 10 == 0 else 3
    if n < 1000:
        rem = n % 100
        if rem == 0:
            return 2
        if rem < 10:
            return 4
        return 2 + _int_to_zh_syllables(rem)
    if n < 10_000:
        rem = n % 1000
        if rem == 0:
            return 2
        if rem < 100:
            return 3 + _int_to_zh_syllables(rem)
        return 2 + _int_to_zh_syllables(rem)
    if n < 100_000_000:
        wan = n // 10_000
        rem = n % 10_000
        base = _int_to_zh_syllables(wan) + 1
        if rem == 0:
            return base
        if rem < 1000:
            return base + 1 + _int_to_zh_syllables(rem)
        return base + _int_to_zh_syllables(rem)
    yi = n // 100_000_000
    rem = n % 100_000_000
    base = _int_to_zh_syllables(yi) + 1
    if rem == 0:
        return base
    return base + _int_to_zh_syllables(rem)


def _number_str_to_zh_syllables(num_str: str) -> int:
    if "." in num_str:
        int_part, frac_part = num_str.split(".", 1)
        return _int_to_zh_syllables(int(int_part or "0")) + 1 + len(frac_part)
    n = int(num_str)
    # 4-digit years like 1989 / 2012 are read digit-by-digit ("一九八九" = 4)
    if len(num_str) == 4 and 1800 <= n <= 2099:
        return 4
    # Leading-zero codes (e.g. 007) are read digit-by-digit
    if len(num_str) > 1 and num_str.startswith("0"):
        return len(num_str)
    return _int_to_zh_syllables(n)


def spoken_equivalent_chars(text: str) -> float:
    """Compute spoken-equivalent Chinese character count for TTS duration & pacing estimation.

    - Expands multi-digit numbers/years (1800-2099)/leading-zero codes/percentages/>=10^8 亿 to spoken Chinese syllables.
    - Weights non-quote/non-bracket symbols at 0.5 equivalent chars.
    - Weights internal Chinese/ASCII pause punctuation (，。！？；：、—… / ,!?;:) at 1.8
      equivalent chars each (1.0 base char + 0.8 pause weight) plus 1.0 for trailing punctuation.
    """
    raw = str(text or "").strip()
    if not raw:
        return 0.0

    spoken_units = 0.0
    for m in _SPOKEN_TOKEN_RE.finditer(raw):
        if m.group("pct"):
            num_part = m.group("pct")[:-1]
            spoken_units += 3 + _number_str_to_zh_syllables(num_part)
        elif m.group("year"):
            # Spoken digit-by-digit ("一九八九" = 4 syllables) plus natural year cadence
            spoken_units += 4.0
        elif m.group("num"):
            spoken_units += float(_number_str_to_zh_syllables(m.group("num")))
        elif m.group("word"):
            w = m.group("word")
            if w.isupper() and len(w) <= 5:
                spoken_units += float(len(w))
            else:
                spoken_units += max(1.0, len(w) * 0.5)
        elif m.group("cjk"):
            spoken_units += 1.0
        elif m.group("other"):
            if m.group("other") not in _QUOTE_BRACKET_CHARS:
                spoken_units += 0.5

    # Weight internal pause clusters at 1.8 (1.0 base char + 0.8 pause) and trailing punctuation at 1.0
    body_for_pauses = raw.rstrip(_TRAILING_PUNCT_STRIP)
    internal_pauses = len(_INTERNAL_PAUSE_PUNCT_RE.findall(body_for_pauses))
    trailing_punct = 1.0 if len(body_for_pauses) < len(raw) else 0.0
    total = spoken_units + internal_pauses * 1.8 + trailing_punct
    return round(max(total, float(spoken_units)), 3)


def estimate_tts_duration_sec(
    text: str,
    *,
    voice_rate: float = DEFAULT_VALIDATION_VOICE_RATE,
    expected_cps: float = 0.0,
) -> float:
    """Estimate TTS narration duration in seconds using spoken_equivalent_chars and effective CPS."""
    cps = (
        float(expected_cps)
        if (expected_cps and float(expected_cps) > 0)
        else effective_narration_cps(voice_rate)
    )
    eq_chars = spoken_equivalent_chars(text)
    if eq_chars <= 0.0 or cps <= 0.0:
        return 0.0
    return round(eq_chars / cps, 3)


def _count_narration_chars(text: str) -> int:
    return len(re.sub(r"\s+", "", str(text or "")))


def effective_narration_cps(voice_rate: float = DEFAULT_VALIDATION_VOICE_RATE) -> float:
    """Expected mean spoken CJK chars/sec calibrated for TTS voice_rate (~5.65 chars/s at 1.2x)."""
    rate = max(0.5, min(2.5, float(voice_rate or DEFAULT_VALIDATION_VOICE_RATE)))
    return round(EXPECTED_CPS_AT_DEFAULT_RATE * (rate / DEFAULT_VALIDATION_VOICE_RATE), 3)


def p10_safe_narration_cps(
    voice_rate: float = DEFAULT_VALIDATION_VOICE_RATE,
    *,
    expected_cps: float = 0.0,
) -> float:
    """Slow-tail p10 safety floor CPS (~4.85 chars/s at 1.2x, or 0.85x expected_cps) to prevent tpad freeze-frames."""
    if expected_cps and float(expected_cps) > 0:
        return round(float(expected_cps) * 0.85, 3)
    rate = max(0.5, min(2.5, float(voice_rate or DEFAULT_VALIDATION_VOICE_RATE)))
    return round(P10_SAFE_CPS_AT_DEFAULT_RATE * (rate / DEFAULT_VALIDATION_VOICE_RATE), 3)


def _max_narration_chars(
    start_ms: int,
    end_ms: int,
    voice_rate: float = DEFAULT_VALIDATION_VOICE_RATE,
    *,
    p10_safe_cps: float = 0.0,
) -> int:
    """Hard ceiling using slow-tail p10_safe_cps preventing >1.50x slowdown / tpad freeze-frames."""
    duration_sec = max(0.0, (end_ms - start_ms) / 1000.0)
    cps = float(p10_safe_cps) if (p10_safe_cps and float(p10_safe_cps) > 0) else p10_safe_narration_cps(voice_rate)
    return max(2, int(duration_sec * cps * PACING_P10_FREEZE_RATIO_LIMIT))


def _warn_narration_chars(
    start_ms: int,
    end_ms: int,
    voice_rate: float = DEFAULT_VALIDATION_VOICE_RATE,
    *,
    expected_cps: float = 0.0,
) -> int:
    """Soft warning ceiling (~1.30x slowdown against expected_cps) to keep visual pacing smooth."""
    duration_sec = max(0.0, (end_ms - start_ms) / 1000.0)
    cps = float(expected_cps) if (expected_cps and float(expected_cps) > 0) else effective_narration_cps(voice_rate)
    return max(2, int(duration_sec * cps * PACING_WARN_RATIO_LIMIT))


def normalize_script_video_sources(
    items: Sequence[Dict[str, Any]],
    video_paths: Sequence[str],
) -> List[Dict[str, Any]]:
    normalized: List[Dict[str, Any]] = []
    name_to_id = {os.path.basename(p): idx for idx, p in enumerate(video_paths, start=1)}
    for item in items:
        if not isinstance(item, dict):
            normalized.append(item)
            continue
        copy_item = dict(item)
        vid = _coerce_positive_int(copy_item.get("video_id"))
        vname = str(copy_item.get("video_name") or "").strip()
        if vid is None and vname in name_to_id:
            vid = name_to_id[vname]
        if vid is None and len(video_paths) == 1:
            vid = 1
        if vid is not None:
            copy_item["video_id"] = vid
            if 1 <= vid <= len(video_paths):
                copy_item["video_name"] = Path(video_paths[vid - 1]).name
        normalized.append(copy_item)
    return normalized


def validate_narration_script_items(
    items: Any,
    subtitle_index: Sequence[SubtitleCue],
    video_paths: Optional[Iterable[str]] = None,
    *,
    exclude_ranges: Optional[Sequence[Tuple[Optional[int], int, int]]] = None,
    video_durations_ms: Optional[Dict[int, int]] = None,
    long_clip_warn_chars: int = 45,
    voice_rate: float = DEFAULT_VALIDATION_VOICE_RATE,
    expected_cps: float = 0.0,
    p10_safe_cps: float = 0.0,
) -> ScriptValidationResult:
    """Validate Film & TV narration clip JSON against timestamps, overlaps, exclusions, OST, and pacing rules."""
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(items, list) or not items:
        return ScriptValidationResult(False, ["解说脚本 items 必须是非空数组"], [], [])

    vpaths = [str(p).strip() for p in (video_paths or []) if str(p).strip()]
    normalized_items = normalize_script_video_sources(items, vpaths)
    available_video_ids = {cue.video_id for cue in subtitle_index}
    if vpaths:
        available_video_ids.update(range(1, len(vpaths) + 1))

    ranges_by_video: Dict[int, List[Tuple[int, int, int]]] = {}
    seen_ids = set()
    required_fields = ["_id", "video_id", "video_name", "timestamp", "picture", "narration", "OST"]
    ex_ranges = list(exclude_ranges or [])
    dur_map = dict(video_durations_ms or {})

    for index, item in enumerate(normalized_items):
        if not isinstance(item, dict):
            errors.append(f"第 {index + 1} 个片段必须是对象")
            continue

        item_id = _coerce_positive_int(item.get("_id", index + 1))
        if item_id is None:
            errors.append(f"第 {index + 1} 个片段缺少有效 _id")
            item_id = index + 1
        elif item_id in seen_ids:
            errors.append(f"片段 _id={item_id} 重复")
        seen_ids.add(item_id)

        for field in required_fields:
            if field not in item or item[field] is None or (isinstance(item[field], str) and not item[field].strip()):
                errors.append(f"片段 _id={item_id} 缺少必填字段 '{field}'")

        vid = _coerce_positive_int(item.get("video_id"))
        if vid is None:
            errors.append(f"片段 _id={item_id} 的 video_id 无效")
        elif available_video_ids and vid not in available_video_ids:
            errors.append(f"片段 _id={item_id} 的 video_id={vid} 超出可用视频范围 {sorted(available_video_ids)}")

        ost_val = item.get("OST")
        try:
            ost = int(ost_val)
            if ost not in (0, 1):
                raise ValueError()
        except (TypeError, ValueError):
            errors.append(f"片段 _id={item_id} 的 OST 必须为 0 或 1")
            ost = None

        if index == 0 and ost == 1:
            errors.append("第 1 个片段必须是 OST=0 开场解说钩子，不能直接播放原片")

        narration_text = str(item.get("narration") or "").strip()
        if ost == 1 and not narration_text.startswith("播放原片"):
            errors.append(f"片段 _id={item_id} 为 OST=1，narration 应以 '播放原片' 开头")

        ts_raw = str(item.get("timestamp") or "").strip()
        try:
            start_ms, end_ms, canonical_ts = parse_script_timestamp_range(ts_raw)
            item["timestamp"] = canonical_ts
            if end_ms <= start_ms:
                errors.append(f"片段 _id={item_id} 结束时间必须大于开始时间: {ts_raw}")
            else:
                if vid is not None:
                    for prev_start, prev_end, prev_id in ranges_by_video.get(vid, []):
                        if start_ms < prev_end and end_ms > prev_start:
                            errors.append(
                                f"视频 {vid} 内片段 _id={item_id} 与 _id={prev_id} 时间段重叠 ({canonical_ts})"
                            )
                    ranges_by_video.setdefault(vid, []).append((start_ms, end_ms, item_id))

                    for ex_vid, ex_start, ex_end in ex_ranges:
                        if (ex_vid is None or ex_vid == vid) and start_ms < ex_end and end_ms > ex_start:
                            errors.append(
                                f"片段 _id={item_id} 时间戳 {canonical_ts} 命中硬排除区间 ({ms_to_timestamp(ex_start)}-{ms_to_timestamp(ex_end)})"
                            )

                    vid_dur_ms = dur_map.get(vid, 0)
                    if vid_dur_ms > 0:
                        if start_ms >= vid_dur_ms or end_ms > vid_dur_ms + 1000:
                            errors.append(
                                f"片段 _id={item_id} 时间戳 {canonical_ts} 超出视频 {vid} 总时长 ({ms_to_timestamp(vid_dur_ms)})"
                            )
                    else:
                        cues_for_vid = [c for c in subtitle_index if c.video_id == vid]
                        if cues_for_vid:
                            min_s = min(c.start_ms for c in cues_for_vid)
                            max_e = max(c.end_ms for c in cues_for_vid)
                            if start_ms > max_e + 5000 or end_ms < max(0, min_s - 5000):
                                errors.append(f"片段 _id={item_id} 时间戳 {canonical_ts} 超出视频 {vid} 字幕范围")

                if ost == 0:
                    clip_dur_sec = max(0.01, (end_ms - start_ms) / 1000.0)
                    eff_expected_cps = (
                        float(expected_cps)
                        if (expected_cps and float(expected_cps) > 0)
                        else effective_narration_cps(voice_rate)
                    )
                    eff_p10_cps = (
                        float(p10_safe_cps)
                        if (p10_safe_cps and float(p10_safe_cps) > 0)
                        else p10_safe_narration_cps(voice_rate, expected_cps=expected_cps)
                    )
                    max_chars = _max_narration_chars(start_ms, end_ms, voice_rate=voice_rate, p10_safe_cps=eff_p10_cps)
                    warn_chars = _warn_narration_chars(start_ms, end_ms, voice_rate=voice_rate, expected_cps=eff_expected_cps)
                    actual_chars = _count_narration_chars(narration_text)
                    eq_chars = spoken_equivalent_chars(narration_text)
                    est_tts_sec = estimate_tts_duration_sec(
                        narration_text,
                        voice_rate=voice_rate,
                        expected_cps=eff_expected_cps,
                    )
                    est_ratio = est_tts_sec / clip_dur_sec
                    p10_tts_sec = eq_chars / eff_p10_cps
                    p10_ratio = p10_tts_sec / clip_dur_sec
                    if p10_ratio > PACING_P10_FREEZE_RATIO_LIMIT and eq_chars > max_chars:
                        errors.append(
                            f"片段 _id={item_id} 解说字数触发慢尾静帧红线，将触发减速定格 ({actual_chars} 字 / 等效 {eq_chars:.1f} 字 > p10安全上限 {max_chars} 字，"
                            f"窗口 {clip_dur_sec:.1f}s，均速 {eff_expected_cps:.2f}字/s 预估 {est_ratio:.2f}x，"
                            f"p10底速 {eff_p10_cps:.2f}字/s 预估 {p10_ratio:.2f}x > {PACING_P10_FREEZE_RATIO_LIMIT:.2f}x)"
                        )
                    elif eq_chars > warn_chars:
                        warnings.append(
                            f"片段 _id={item_id} 预估语速偏紧 ({actual_chars} 字 / 等效 {eq_chars:.1f} 字 / {clip_dur_sec:.1f}s，"
                            f"均速预估 {est_ratio:.2f}x > {PACING_WARN_RATIO_LIMIT:.2f}x，p10预估 {p10_ratio:.2f}x)，"
                            f"建议适度扩窗或拆句以防轻微减速"
                        )
                    elif long_clip_warn_chars > 0 and actual_chars > long_clip_warn_chars:
                        warnings.append(
                            f"片段 _id={item_id} 解说字数较长 ({actual_chars} 字 > {long_clip_warn_chars} 字)，建议按句号/逗号拆分以提升音画节奏"
                        )
                    if (
                        est_tts_sec > 0.01
                        and clip_dur_sec > OVERLONG_SOURCE_TRIM_MIN_SEC
                        and (clip_dur_sec / est_tts_sec) > OVERLONG_SOURCE_TRIM_RATIO
                    ):
                        warnings.append(
                            f"OVERLONG_SOURCE_TRIM: 片段 _id={item_id} 画面窗口过长 ({clip_dur_sec:.1f}s vs 预估配音 {est_tts_sec:.1f}s，"
                            f"src/tts={clip_dur_sec / est_tts_sec:.2f}x > {OVERLONG_SOURCE_TRIM_RATIO:.2f}x)，建议收紧窗口减少 heavy_trim"
                        )
        except ValueError as exc:
            errors.append(f"片段 _id={item_id} 时间戳无效: {exc}")

    # Continuity checks: no 3+ consecutive OST=1, no OST=1 across video_id switch
    consecutive_ost1 = 0
    prev_item: Optional[Dict[str, Any]] = None
    for item in normalized_items:
        if not isinstance(item, dict):
            continue
        try:
            ost = int(item.get("OST", -1))
        except (TypeError, ValueError):
            ost = -1
        if ost == 1:
            consecutive_ost1 += 1
            if consecutive_ost1 >= 3:
                errors.append(f"片段 _id={item.get('_id')} 触发连续 3 个及以上 OST=1，需插入 OST=0 解说承接")
        else:
            consecutive_ost1 = 0

        if prev_item is not None:
            try:
                prev_ost = int(prev_item.get("OST", -1))
            except (TypeError, ValueError):
                prev_ost = -1
            if (
                prev_ost == 1
                and ost == 1
                and _coerce_positive_int(prev_item.get("video_id")) != _coerce_positive_int(item.get("video_id"))
            ):
                errors.append(
                    f"跨视频切换（_id={prev_item.get('_id')} -> _id={item.get('_id')}）前后不能均为 OST=1"
                )
        prev_item = item

    cleaned = [
        {field: item[field] for field in PUBLIC_SCRIPT_FIELDS if field in item}
        for item in normalized_items
        if isinstance(item, dict)
    ]
    return ScriptValidationResult(valid=len(errors) == 0, errors=errors, items=cleaned, warnings=warnings)


def _seconds_to_srt(seconds: float) -> str:
    return ms_to_timestamp(max(0, int(round(float(seconds) * 1000))))


def segments_to_srt(segments: Sequence[Dict[str, Any]]) -> str:
    blocks: List[str] = []
    for idx, seg in enumerate(segments, start=1):
        start = _seconds_to_srt(seg.get("start", 0.0))
        end = _seconds_to_srt(seg.get("end", 0.0))
        text = str(seg.get("text", "")).strip()
        if text:
            blocks.append(f"{idx}\n{start} --> {end}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


_MEDIA_EXTS = frozenset({
    ".srt", ".ass", ".ssa", ".vtt",
    ".mp4", ".mkv", ".mov", ".avi", ".ts", ".flv", ".webm", ".m4v", ".wmv",
})
_LANG_SUFFIX_RE = re.compile(
    r"(?:[._\-\s]+(?:chs|cht|zh(?:[-_]?(?:cn|tw|hans|hant))?|en(?:g)?|ja|jpn|ko|kor|bilingual|dual|sc|tc|cn|tw|sub|subs|default|forced|sdh))+$",
    re.IGNORECASE,
)
_MEDIA_TAG_TOKEN_RE = re.compile(
    r"(?:^|[._\-\s\[\(])(?:480p|576p|720p|1080p|1440p|2160p|4k|8k|uhd|fhd|hd|x264|x265|h\.?264|h\.?265|hevc|avc|av1|10bit|8bit|hdr10?|dv|web[-_.]?dl|webrip|bluray|bdrip|remux|aac|ddp\d*(?:\.\d)?|atmos|chs|cht|zh(?:[-_]?(?:cn|tw|hans|hant))?|en(?:g)?|bilingual|dual|sc|tc)(?=$|[._\-\s\]\)])",
    re.IGNORECASE,
)
_SEASON_EP_RE = re.compile(r"S(\d{1,2})[._\-\s]*E(\d{1,4})", re.IGNORECASE)
_ZH_SEASON_EP_RE = re.compile(r"第\s*(\d{1,2})\s*季.*?第\s*(\d{1,4})\s*[集话回期]")
_EP_ONLY_RE = re.compile(r"(?<![A-Za-z0-9])(?:EP|E)\s*(\d{1,4})(?![A-Za-z0-9])", re.IGNORECASE)
_ZH_EP_ONLY_RE = re.compile(r"第\s*(\d{1,4})\s*[集话回期]")


def normalize_media_stem(path_or_name: str | Path) -> str:
    """Normalize a video/subtitle filename by stripping extensions, language tags, and resolution/codec tags."""
    name = Path(str(path_or_name)).name
    # Strip trailing known media/subtitle extensions (handles chained .chs.srt, etc.)
    stem = name
    while True:
        p = Path(stem)
        if p.suffix.lower() in _MEDIA_EXTS and p.stem != stem:
            stem = p.stem
        else:
            break
    # Repeatedly strip trailing language suffixes
    prev = None
    while prev != stem:
        prev = stem
        stem = _LANG_SUFFIX_RE.sub("", stem)
    # Strip resolution/codec/source/language tokens
    cleaned = _MEDIA_TAG_TOKEN_RE.sub(" ", stem)
    cleaned = re.sub(r"[\[\]\(\)（）【】._\-]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    return cleaned


def extract_episode_key(path_or_name: str | Path) -> Optional[Tuple[Optional[int], int]]:
    """Extract (season_or_None, episode_int) from a filename using SxxExx / EPxx / Exx / 第N集 patterns."""
    name = Path(str(path_or_name)).name
    m = _SEASON_EP_RE.search(name)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = _ZH_SEASON_EP_RE.search(name)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = _EP_ONLY_RE.search(name)
    if m:
        return None, int(m.group(1))
    m = _ZH_EP_ONLY_RE.search(name)
    if m:
        return None, int(m.group(1))
    return None


def _episode_keys_compatible(
    vid_key: Optional[Tuple[Optional[int], int]],
    sub_key: Optional[Tuple[Optional[int], int]],
) -> bool:
    if vid_key is None or sub_key is None:
        return False
    vs, ve = vid_key
    ss, se = sub_key
    if ve != se:
        return False
    if vs is not None and ss is not None and vs != ss:
        return False
    return True


def _canonical_path_key(path: str | Path) -> str:
    p = Path(path).expanduser()
    try:
        return str(p.resolve())
    except OSError:
        return str(p)


def discover_subtitle_for_video(
    video_path: str | Path,
    *,
    search_dirs: Optional[Sequence[str | Path]] = None,
    extensions: Sequence[str] = (".srt", ".ass", ".ssa", ".vtt"),
    exclude_paths: Optional[Iterable[str | Path]] = None,
) -> Optional[Path]:
    """Discover the best matching subtitle file for a video.

    Matching priority:
      1. Exact stem match (`vp.with_suffix(ext)` in video dir or search_dirs).
      2. Normalized stem match after stripping resolution/codec/language suffixes
         (`-576P`, `-720P`, `-1080P`, `-2160P`, `-4K`, `.chs`, `.cht`, `.zh`, `.en`, `.bilingual`, etc.).
      3. Prefix/containment match on normalized stem (when episode key is compatible or absent).
      4. Episode-number regex match (`SxxExx`, `EPxx`, `Exx`, `第N集`).
    """
    vp = Path(video_path).expanduser()
    ext_list = [e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensions]
    ext_rank = {e: idx for idx, e in enumerate(ext_list)}
    excluded: set[str] = {_canonical_path_key(p) for p in (exclude_paths or ())}

    dirs: List[Path] = []
    seen_dirs: set[str] = set()
    for d in [vp.parent, *(Path(sd).expanduser() for sd in (search_dirs or ()))]:
        key = _canonical_path_key(d)
        if key not in seen_dirs and d.is_dir():
            seen_dirs.add(key)
            dirs.append(d)

    # Priority 1: exact stem match
    for d in dirs:
        for ext in ext_list:
            cand = d / f"{vp.stem}{ext}"
            if cand.is_file() and _canonical_path_key(cand) not in excluded:
                return cand

    # Collect all candidate subtitle files across search dirs
    candidates: List[Tuple[int, Path]] = []
    for dir_idx, d in enumerate(dirs):
        try:
            for entry in sorted(d.iterdir()):
                if (
                    entry.is_file()
                    and entry.suffix.lower() in ext_rank
                    and _canonical_path_key(entry) not in excluded
                ):
                    candidates.append((dir_idx, entry))
        except OSError:
            continue
    if not candidates:
        return None

    vid_norm = normalize_media_stem(vp.name)
    vid_ep = extract_episode_key(vp.name)

    def _sort_key(item: Tuple[int, Path]) -> Tuple[int, int, str]:
        dir_idx, p = item
        return (dir_idx, ext_rank.get(p.suffix.lower(), 99), p.name.lower())

    # Priority 2: exact normalized stem match
    if vid_norm:
        norm_matches = [item for item in candidates if normalize_media_stem(item[1].name) == vid_norm]
        if norm_matches:
            norm_matches.sort(key=_sort_key)
            return norm_matches[0][1]

    # Priority 3: normalized stem containment (respecting episode key if present)
    if vid_norm and len(vid_norm) >= 3:
        contain_matches = []
        for item in candidates:
            sub_norm = normalize_media_stem(item[1].name)
            if not sub_norm or len(sub_norm) < 3:
                continue
            if vid_norm in sub_norm or sub_norm in vid_norm:
                sub_ep = extract_episode_key(item[1].name)
                if vid_ep is not None and sub_ep is not None and not _episode_keys_compatible(vid_ep, sub_ep):
                    continue
                contain_matches.append(item)
        if contain_matches:
            contain_matches.sort(key=_sort_key)
            return contain_matches[0][1]

    # Priority 4: episode-number regex fallback
    if vid_ep is not None:
        ep_matches = [
            item for item in candidates if _episode_keys_compatible(vid_ep, extract_episode_key(item[1].name))
        ]
        if ep_matches:
            ep_matches.sort(key=_sort_key)
            return ep_matches[0][1]

    return None


def pair_subtitles_to_videos(
    video_paths: Sequence[str | Path],
    subtitle_paths: Optional[Sequence[str | Path]] = None,
    *,
    search_dirs: Optional[Sequence[str | Path]] = None,
    extensions: Sequence[str] = (".srt", ".ass", ".ssa", ".vtt"),
) -> Dict[str, Optional[Path]]:
    """Pair each video path with its best matching subtitle path (from explicit pool or directory discovery)."""
    if not subtitle_paths:
        used_paths: set[str] = set()
        result: Dict[str, Optional[Path]] = {}
        for vp in video_paths:
            matched = discover_subtitle_for_video(
                vp,
                search_dirs=search_dirs,
                extensions=extensions,
                exclude_paths=used_paths,
            )
            result[str(vp)] = matched
            if matched is not None:
                used_paths.add(_canonical_path_key(matched))
        return result

    pool = [Path(sp).expanduser() for sp in subtitle_paths]
    used: set[int] = set()
    result = {}
    for vp_raw in video_paths:
        vp = Path(vp_raw).expanduser()
        vid_norm = normalize_media_stem(vp.name)
        vid_ep = extract_episode_key(vp.name)
        chosen_idx: Optional[int] = None

        # Tier 1: exact stem
        for i, sp in enumerate(pool):
            if i not in used and sp.stem.lower() == vp.stem.lower():
                chosen_idx = i
                break
        # Tier 2: normalized stem
        if chosen_idx is None and vid_norm:
            for i, sp in enumerate(pool):
                if i not in used and normalize_media_stem(sp.name) == vid_norm:
                    chosen_idx = i
                    break
        # Tier 3: normalized stem containment (respecting episode key if present)
        if chosen_idx is None and vid_norm and len(vid_norm) >= 3:
            for i, sp in enumerate(pool):
                if i in used:
                    continue
                sub_norm = normalize_media_stem(sp.name)
                if not sub_norm or len(sub_norm) < 3:
                    continue
                if vid_norm in sub_norm or sub_norm in vid_norm:
                    sub_ep = extract_episode_key(sp.name)
                    if vid_ep is not None and sub_ep is not None and not _episode_keys_compatible(vid_ep, sub_ep):
                        continue
                    chosen_idx = i
                    break
        # Tier 4: episode key
        if chosen_idx is None and vid_ep is not None:
            for i, sp in enumerate(pool):
                if i not in used and _episode_keys_compatible(vid_ep, extract_episode_key(sp.name)):
                    chosen_idx = i
                    break

        if chosen_idx is not None:
            used.add(chosen_idx)
            result[str(vp_raw)] = pool[chosen_idx]
        else:
            result[str(vp_raw)] = None
    return result


_AUDIO_ONLY_EXTS = frozenset({".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".opus"})


def _extract_temp_audio_16k(src: Path, *, timeout: int = 300) -> Tuple[Path, Optional[str]]:
    """Extract temporary 16kHz mono WAV audio via ffmpeg to avoid loading multi-GB video files into RAM."""
    if src.suffix.lower() in _AUDIO_ONLY_EXTS:
        return src, None
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return src, None
    tmp_dir = tempfile.mkdtemp(prefix="narratoai_asr_")
    wav_path = Path(tmp_dir) / f"{src.stem}_16k.wav"
    cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-i",
        str(src),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        str(wav_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=max(60, int(timeout)),
            check=False,
        )
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    if proc.returncode != 0 or not wav_path.exists() or wav_path.stat().st_size == 0:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        stderr_tail = (proc.stderr or "").strip()[-400:]
        raise RuntimeError(f"ffmpeg failed extracting 16kHz mono audio from {src.name}: {stderr_tail}")
    return wav_path, tmp_dir


def transcribe_video(
    video_path: str,
    output_srt_path: str,
    *,
    backend: str = "mimo",
    api_url: str = "",
    api_key: str = "",
    model: str = "mimo-v2.5-asr",
    language: str = "zh",
    hotword: str = "",
    enable_spk: bool = False,
    timeout: int = 300,
) -> str:
    """Standalone ASR transcription client supporting MiMo ASR, local FunASR-Pack, FireRedASR, and Apple Silicon MLX Whisper."""
    src = Path(video_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    out = Path(output_srt_path).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    backend = backend.strip().lower()

    if backend == "mlx":
        try:
            import mlx_whisper  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "mlx_whisper is not installed. Install with: pip install mlx-whisper"
            ) from exc
        audio_path, tmp_dir = _extract_temp_audio_16k(src, timeout=timeout)
        try:
            mlx_kwargs: Dict[str, Any] = {}
            if model and model.strip() and model.strip() != "mimo-v2.5-asr":
                mlx_kwargs["path_or_hf_repo"] = model.strip()
            if language and language.strip() and language.strip().lower() != "auto":
                mlx_kwargs["language"] = language.strip()
            result = mlx_whisper.transcribe(str(audio_path), **mlx_kwargs)
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)
        segments = (result or {}).get("segments") or []
        if segments:
            srt_text = segments_to_srt(segments)
        else:
            raw_text = str((result or {}).get("text") or "").strip()
            srt_text = f"1\n00:00:00,000 --> 00:00:05,000\n{raw_text}\n" if raw_text else ""
        out.write_text(srt_text, encoding="utf-8")
        return str(out)

    if backend == "mimo":
        if not api_key:
            raise RuntimeError("MiMo ASR API key is missing. Configure config/mimo_tts.env or pass --api-key.")
        import requests

        base = (api_url or "https://api.xiaomimimo.com/v1").rstrip("/")
        endpoint = base if base.endswith("/audio/transcriptions") else f"{base}/audio/transcriptions"
        headers = {"Authorization": f"Bearer {api_key}"}
        upload_path, tmp_dir = _extract_temp_audio_16k(src, timeout=timeout)
        try:
            mime = "audio/wav" if upload_path.suffix.lower() == ".wav" else "application/octet-stream"
            with upload_path.open("rb") as fh:
                resp = requests.post(
                    endpoint,
                    headers=headers,
                    files={"file": (upload_path.name, fh, mime)},
                    data={
                        "model": model or "mimo-v2.5-asr",
                        "language": language or "zh",
                        "response_format": "srt",
                    },
                    timeout=timeout,
                )
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)
        resp.raise_for_status()
        content_type = resp.headers.get("content-type", "")
        if "json" in content_type:
            data = resp.json()
            srt_text = data.get("srt") or segments_to_srt(data.get("segments", [])) or data.get("text", "")
        else:
            srt_text = resp.text
        out.write_text(srt_text, encoding="utf-8")
        return str(out)

    if backend in {"local", "firered"}:
        import requests

        default_url = "http://127.0.0.1:7867" if backend == "firered" else "http://127.0.0.1:7860"
        base = (api_url or default_url).rstrip("/")
        endpoint = base if base.endswith(("/asr", "/audio/transcriptions")) else f"{base}/asr"
        form_data: Dict[str, Any] = {}
        if backend == "local":
            if hotword:
                form_data["hotword"] = hotword
            form_data["enable_spk"] = str(bool(enable_spk)).lower()
        upload_path, tmp_dir = _extract_temp_audio_16k(src, timeout=timeout)
        try:
            mime = "audio/wav" if upload_path.suffix.lower() == ".wav" else "application/octet-stream"
            with upload_path.open("rb") as fh:
                resp = requests.post(
                    endpoint,
                    files={"file": (upload_path.name, fh, mime)},
                    data=form_data,
                    timeout=timeout,
                )
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)
        resp.raise_for_status()
        if "json" in resp.headers.get("content-type", ""):
            data = resp.json()
            if isinstance(data.get("srt"), str) and data["srt"].strip():
                srt_text = data["srt"]
            elif isinstance(data.get("segments"), list):
                srt_text = segments_to_srt(data["segments"])
            else:
                raise RuntimeError(f"Unexpected ASR JSON response: {str(data)[:200]}")
        else:
            srt_text = resp.text
        out.write_text(srt_text, encoding="utf-8")
        return str(out)

    raise ValueError(f"Unsupported standalone ASR backend '{backend}'. Choose from: mimo, local, firered, mlx")
