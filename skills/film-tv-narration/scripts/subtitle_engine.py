#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Standalone subtitle reader, multi-video combiner, ASR client, and strict script validator."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import requests

TIMESTAMP_RE = re.compile(r"^\d{2}:\d{2}:\d{2},\d{3}$")
SCRIPT_RANGE_RE = re.compile(
    r"^(?P<start>\d{2}:\d{2}:\d{2}[,.]\d{3})-(?P<end>\d{2}:\d{2}:\d{2}[,.]\d{3})$"
)
SRT_RANGE_RE = re.compile(
    r"(?P<start>\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*"
    r"(?P<end>\d{2}:\d{2}:\d{2}[,.]\d{3})"
)
VIDEO_HEADER_RE = re.compile(r"^#\s*视频\s*(?P<video_id>\d+)(?:\s*[:：]\s*(?P<video_name>.+?))?\s*$")

NARRATION_CHARS_PER_SECOND = 5.0
NARRATION_DURATION_TOLERANCE_SECONDS = 0.5
PUBLIC_SCRIPT_FIELDS = ["_id", "video_id", "video_name", "timestamp", "picture", "narration", "OST"]
_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_ASS_OVERRIDE_RE = re.compile(r"\{\\[^}]*\}")


def strip_subtitle_markup(text: str) -> str:
    """Remove HTML (<font ...>, <i>, <b>) and ASS ({\\...}) inline styling tags from subtitle text."""
    cleaned = _HTML_TAG_RE.sub("", str(text or ""))
    cleaned = _ASS_OVERRIDE_RE.sub("", cleaned)
    return cleaned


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


def read_subtitle_text(path: str | Path) -> str:
    """Read SRT/text subtitle file with automatic encoding detection."""
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def timestamp_to_ms(timestamp: str) -> int:
    value = str(timestamp or "").strip().replace(".", ",")
    if not TIMESTAMP_RE.match(value):
        raise ValueError(f"时间戳格式错误: {timestamp}")
    hh, mm, rest = value.split(":")
    ss, ms = rest.split(",")
    return ((int(hh) * 60 + int(mm)) * 60 + int(ss)) * 1000 + int(ms)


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


def combine_subtitles(
    subtitle_paths: Sequence[str],
    video_paths: Optional[Sequence[str]] = None,
    *,
    strip_tags: bool = True,
) -> str:
    """Combine one or more SRT files into multi-video '# 视频 N: filename' sections."""
    vpaths = [str(p).strip() for p in (video_paths or []) if str(p).strip()]
    sections: List[str] = []
    for index, sub_path in enumerate(subtitle_paths, start=1):
        if not os.path.exists(sub_path):
            raise FileNotFoundError(f"Subtitle file not found: {sub_path}")
        content = read_subtitle_text(sub_path).strip()
        if strip_tags:
            content = strip_subtitle_markup(content).strip()
        video_path = vpaths[index - 1] if index <= len(vpaths) else ""
        if video_path:
            header = f"# 视频 {index}: {os.path.basename(video_path)}\n字幕文件: {os.path.basename(sub_path)}"
        else:
            header = f"# 视频 {index}\n字幕文件: {os.path.basename(sub_path)}"
        sections.append(f"{header}\n{content}".strip())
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


def _count_narration_chars(text: str) -> int:
    return len(re.sub(r"\s+", "", str(text or "")))


def _max_narration_chars(start_ms: int, end_ms: int) -> int:
    duration_sec = max(0.0, (end_ms - start_ms) / 1000.0)
    return max(1, int((duration_sec + NARRATION_DURATION_TOLERANCE_SECONDS) * NARRATION_CHARS_PER_SECOND) + 10)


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
            if not vname and 1 <= vid <= len(video_paths):
                copy_item["video_name"] = os.path.basename(video_paths[vid - 1])
        normalized.append(copy_item)
    return normalized


def validate_narration_script_items(
    items: Any,
    subtitle_index: Sequence[SubtitleCue],
    video_paths: Optional[Iterable[str]] = None,
) -> ScriptValidationResult:
    """Validate Film & TV narration clip JSON against timestamps, overlaps, OST, and pacing rules."""
    errors: List[str] = []
    if not isinstance(items, list) or not items:
        return ScriptValidationResult(False, ["解说脚本 items 必须是非空数组"], [])

    vpaths = [str(p).strip() for p in (video_paths or []) if str(p).strip()]
    normalized_items = normalize_script_video_sources(items, vpaths)
    available_video_ids = {cue.video_id for cue in subtitle_index}
    if vpaths:
        available_video_ids.update(range(1, len(vpaths) + 1))

    ranges_by_video: Dict[int, List[Tuple[int, int, int]]] = {}
    seen_ids = set()
    required_fields = ["_id", "video_id", "video_name", "timestamp", "picture", "narration", "OST"]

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

                    cues_for_vid = [c for c in subtitle_index if c.video_id == vid]
                    if cues_for_vid:
                        min_s = min(c.start_ms for c in cues_for_vid)
                        max_e = max(c.end_ms for c in cues_for_vid)
                        if start_ms > max_e + 5000 or end_ms < max(0, min_s - 5000):
                            errors.append(f"片段 _id={item_id} 时间戳 {canonical_ts} 超出视频 {vid} 字幕范围")

                if ost == 0:
                    max_chars = _max_narration_chars(start_ms, end_ms)
                    actual_chars = _count_narration_chars(narration_text)
                    if actual_chars > max_chars:
                        errors.append(
                            f"片段 _id={item_id} 解说字数过密 ({actual_chars} 字 > 允许上限 {max_chars} 字，时长 {(end_ms - start_ms)/1000:.1f}s)"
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
    return ScriptValidationResult(valid=len(errors) == 0, errors=errors, items=cleaned)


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
    """Standalone ASR transcription client supporting MiMo ASR, local FunASR-Pack, and FireRedASR."""
    src = Path(video_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    out = Path(output_srt_path).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    backend = backend.strip().lower()

    if backend == "mimo":
        if not api_key:
            raise RuntimeError("MiMo ASR API key is missing. Configure config/mimo_tts.env or pass --api-key.")
        base = (api_url or "https://api.xiaomimimo.com/v1").rstrip("/")
        endpoint = base if base.endswith("/audio/transcriptions") else f"{base}/audio/transcriptions"
        headers = {"Authorization": f"Bearer {api_key}"}
        with src.open("rb") as fh:
            resp = requests.post(
                endpoint,
                headers=headers,
                files={"file": (src.name, fh, "application/octet-stream")},
                data={
                    "model": model or "mimo-v2.5-asr",
                    "language": language or "zh",
                    "response_format": "srt",
                },
                timeout=timeout,
            )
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
        default_url = "http://127.0.0.1:7867" if backend == "firered" else "http://127.0.0.1:7860"
        base = (api_url or default_url).rstrip("/")
        endpoint = base if base.endswith(("/asr", "/audio/transcriptions")) else f"{base}/asr"
        form_data: Dict[str, Any] = {}
        if backend == "local":
            if hotword:
                form_data["hotword"] = hotword
            form_data["enable_spk"] = str(bool(enable_spk)).lower()
        with src.open("rb") as fh:
            resp = requests.post(
                endpoint,
                files={"file": (src.name, fh, "application/octet-stream")},
                data=form_data,
                timeout=timeout,
            )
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

    raise ValueError(f"Unsupported standalone ASR backend '{backend}'. Choose from: mimo, local, firered")
