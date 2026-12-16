#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Pure FFmpeg/FFprobe standalone video clipping, mixing, subtitle burn-in, and rendering engine."""

from __future__ import annotations

import array
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from subtitle_engine import (
    SRT_RANGE_RE,
    VIDEO_HEADER_RE,
    _flexible_time_to_ms,
    build_subtitle_index,
    detect_subtitle_encoding,
    effective_narration_cps,
    ms_to_timestamp,
    pair_subtitles_to_videos,
    parse_script_timestamp_range,
    read_subtitle_text,
    resolve_cached_mlx_whisper_repo,
    spoken_equivalent_chars,
    transform_ass_timestamps,
    transform_srt_timestamps,
)
from tts_engine import build_atempo_filter_chain, compute_tts_cache_key, preflight_tts_network

ASPECT_BASE_RESOLUTIONS = {
    "16:9": (1920, 1080),
    "landscape": (1920, 1080),
    "9:16": (1080, 1920),
    "portrait": (1080, 1920),
    "1:1": (1080, 1080),
    "square": (1080, 1080),
}

QUALITY_SCALE = {
    "480p": 480 / 1080,
    "576p": 576 / 1080,
    "720p": 720 / 1080,
    "1080p": 1.0,
    "1440p": 1440 / 1080,
    "2160p": 2160 / 1080,
}


def resolve_resolution(aspect: str = "16:9", quality: str = "1080p") -> Tuple[int, int]:
    base_w, base_h = ASPECT_BASE_RESOLUTIONS.get(str(aspect or "16:9").lower(), (1920, 1080))
    scale = QUALITY_SCALE.get(str(quality or "1080p").lower(), 1.0)
    width = max(2, int(round(base_w * scale / 2)) * 2)
    height = max(2, int(round(base_h * scale / 2)) * 2)
    return width, height


def probe_video(video_path: str) -> Dict[str, Any]:
    path = Path(video_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=30)
    data = json.loads(result.stdout or "{}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    raw_fps = str(video_stream.get("avg_frame_rate") or "").strip()
    if not raw_fps or raw_fps == "0/0":
        raw_fps = str(video_stream.get("r_frame_rate") or "").strip()
    return {
        "path": str(path),
        "filename": path.name,
        "duration_seconds": round(float(fmt.get("duration", 0.0) or 0.0), 3),
        "size_bytes": int(fmt.get("size", 0) or 0),
        "width": int(video_stream.get("width", 0) or 0),
        "height": int(video_stream.get("height", 0) or 0),
        "fps": raw_fps,
        "video_codec": video_stream.get("codec_name", ""),
        "has_audio": audio_stream is not None,
        "audio_codec": audio_stream.get("codec_name", "") if audio_stream else "",
    }


def probe_media_duration(media_path: str | Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "csv=p=0",
        str(media_path),
    ]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=30)
    return max(0.0, float((proc.stdout or "0").strip() or 0.0))


def extract_frames(
    video_path: str,
    output_dir: str,
    *,
    timestamps: Optional[Sequence[float]] = None,
    count: int = 6,
) -> List[Dict[str, Any]]:
    src = Path(video_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")
    out_dir = Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    ts_list = [float(t) for t in timestamps] if timestamps else []
    if not ts_list:
        duration = probe_video(str(src))["duration_seconds"]
        n = max(1, int(count))
        step = duration / (n + 1) if duration > 0 else 0.0
        ts_list = [round(step * (i + 1), 2) for i in range(n)]

    extracted: List[Dict[str, Any]] = []
    for idx, ts in enumerate(ts_list, start=1):
        frame_path = out_dir / f"frame_{idx:03d}_{int(ts)}s.jpg"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-ss",
                str(ts),
                "-i",
                str(src),
                "-frames:v",
                "1",
                "-q:v",
                "3",
                str(frame_path),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        extracted.append({"timestamp_seconds": ts, "path": str(frame_path)})
    return extracted


def _format_hms(ts_sec: float) -> str:
    total_cs = max(0, int(round(ts_sec * 100)))
    h, rem = divmod(total_cs, 360_000)
    m, rem = divmod(rem, 6_000)
    s, cs = divmod(rem, 100)
    return f"{h:02d}:{m:02d}:{s:02d}.{cs:02d}"


_CJK_FONT_CANDIDATES = (
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
)


def _find_cjk_font_file() -> Optional[Path]:
    for candidate in _CJK_FONT_CANDIDATES:
        p = Path(candidate)
        if p.exists():
            return p
    return None


def _resolve_cjk_font_config(font_name: str) -> Tuple[str, str, Optional[Path]]:
    """Resolve CJK font file, libass fontsdir, and platform-safe font family name before rendering."""
    font_file = _find_cjk_font_file()
    fonts_dir = str(font_file.parent) if font_file is not None else ""
    effective_name = str(font_name or "Hiragino Sans GB").strip() or "Hiragino Sans GB"
    if font_file is not None and sys.platform != "darwin" and effective_name == "Hiragino Sans GB":
        fname_lower = font_file.name.lower()
        if "notosanscjk" in fname_lower:
            effective_name = "Noto Sans CJK SC"
        elif "wqy-zenhei" in fname_lower:
            effective_name = "WenQuanYi Zen Hei"
        elif "wqy-microhei" in fname_lower:
            effective_name = "WenQuanYi Micro Hei"
        elif "msyh" in fname_lower:
            effective_name = "Microsoft YaHei"
        elif "simhei" in fname_lower:
            effective_name = "SimHei"
    return effective_name, fonts_dir, font_file


def _resolve_and_validate_framing(
    width: int,
    height: int,
    *,
    src_width: int,
    src_height: int,
    video_y: Optional[int] = None,
    auto_bottom_bar: bool = False,
    no_upscale: bool = False,
    framing_mode: str = "auto",
) -> Tuple[Optional[int], Dict[str, Any]]:
    """Resolve optional auto ultrawide video_y and enforce framing invariants before rendering."""
    box_w = max(2, int(width))
    box_h = max(2, int(round(height * 0.92 / 2)) * 2) if auto_bottom_bar else max(2, int(height))
    effective_video_y: Optional[int] = int(video_y) if video_y is not None else None
    active_w = box_w
    active_h = box_h

    if src_width > 0 and src_height > 0:
        scale = min(box_w / float(src_width), box_h / float(src_height))
        if no_upscale:
            scale = min(1.0, scale)
        active_w = max(2, min(width, int(round(src_width * scale / 2.0)) * 2))
        active_h = max(2, min(box_h, int(round(src_height * scale / 2.0)) * 2))

        if no_upscale and active_w < width and active_h < height:
            raise ValueError(
                f"4-sided black bars detected with no_upscale=True: source {src_width}x{src_height} "
                f"fits as {active_w}x{active_h} inside {width}x{height} canvas. "
                "Disable --no-upscale or choose a matching --quality (e.g. 576p/720p)."
            )

        norm_mode = str(framing_mode or "auto").strip().lower()
        if (
            norm_mode == "auto"
            and effective_video_y is None
            and not auto_bottom_bar
            and (src_width / float(src_height)) >= 2.15
        ):
            slack_h = height - active_h
            if slack_h >= 40:
                bottom_strip = int(round(height * 0.14))
                candidate_y = int(round((slack_h - bottom_strip) / 2.0)) * 2
                max_even_y = (slack_h // 2) * 2
                effective_video_y = max(0, min(max_even_y, candidate_y))

        if effective_video_y is not None and not auto_bottom_bar:
            max_y = max(0, height - active_h)
            if effective_video_y < 0 or effective_video_y > max_y:
                raise ValueError(
                    f"video_y={effective_video_y} is out of bounds for active video height {active_h} "
                    f"inside canvas height {height} (valid range: 0..{max_y})."
                )
    elif effective_video_y is not None and effective_video_y < 0:
        raise ValueError(f"video_y={effective_video_y} must be >= 0.")

    return effective_video_y, {
        "framing_valid": True,
        "framing_mode": str(framing_mode or "auto").strip().lower(),
        "video_y": effective_video_y,
        "active_width": active_w,
        "active_height": active_h,
    }


def _resolve_subtitle_layout(
    width: int,
    height: int,
    font_size: int = 0,
    *,
    has_hardcoded_subtitles: bool = False,
    subtitle_mask_enabled: bool = False,
    auto_bottom_bar: bool = False,
) -> Tuple[int, int, int, int]:
    """Return (resolved_font_size, margin_v, margin_lr, max_chars) scaled for output resolution & aspect."""
    is_portrait = height > width
    base_h = min(width, height) if is_portrait else height
    margin_lr = max(24, int(round(width * 40 / 1024)))

    if auto_bottom_bar:
        bar_video_h = max(2, int(round(height * 0.92 / 2)) * 2)
        bar_h = max(24, height - bar_video_h)
        if int(font_size or 0) > 0:
            resolved_fs = int(font_size)
        else:
            resolved_fs = max(16, min(int(round(base_h * 22 / 576)), int(round(bar_h * 0.48))))
        margin_v = max(6, int(round(max(12.0, bar_h - resolved_fs) / 2.0)))
        max_chars = 16 if is_portrait else 22
        return resolved_fs, margin_v, margin_lr, max_chars

    if has_hardcoded_subtitles and not subtitle_mask_enabled:
        # Compact single-line bottom-anchored subtitles: stay strictly below hardcoded bilingual band (45..180px).
        if int(font_size or 0) > 0:
            resolved_fs = int(font_size)
        else:
            resolved_fs = max(16, int(round(base_h * 20 / 576)))
        margin_v = max(8, int(round(height * 8 / 576)))
        max_chars = 14 if is_portrait else 20
        return resolved_fs, margin_v, margin_lr, max_chars

    if int(font_size or 0) > 0:
        resolved_fs = int(font_size)
    else:
        # 24px at 576p (~4.2% of height) scales cleanly to ~30px at 720p and ~45px at 1080p
        resolved_fs = max(16, int(round(base_h * 24 / 576)))
    margin_v = max(10, int(round(height * 12 / 576)))
    max_chars = 16 if is_portrait else 24
    return resolved_fs, margin_v, margin_lr, max_chars


def _build_scale_pad_vf(
    width: int,
    height: int,
    *,
    no_upscale: bool = False,
    video_y: Optional[int] = None,
    auto_bottom_bar: bool = False,
) -> str:
    """Build FFmpeg scale+pad video filter string, supporting 92%-height top-anchored auto_bottom_bar."""
    if auto_bottom_bar:
        bar_video_h = max(2, int(round(height * 0.92 / 2)) * 2)
        if no_upscale:
            return (
                f"scale='min({width},iw)':'min({bar_video_h},ih)':force_original_aspect_ratio=decrease:flags=fast_bilinear,"
                f"pad={width}:{height}:(ow-iw)/2:0:black,setsar=1"
            )
        return (
            f"scale={width}:{bar_video_h}:force_original_aspect_ratio=decrease:flags=fast_bilinear,"
            f"pad={width}:{height}:(ow-iw)/2:0:black,setsar=1"
        )
    if video_y is not None and int(video_y) < 0:
        raise ValueError(f"video_y={video_y} must be >= 0.")
    y_expr = str(int(video_y)) if video_y is not None else "(oh-ih)/2"
    if no_upscale:
        return (
            f"scale='min({width},iw)':'min({height},ih)':force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:{y_expr}:black,setsar=1"
        )
    return (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:{y_expr}:black,setsar=1"
    )


def _probe_stream_durations(video_path: str | Path) -> Tuple[float, float, float]:
    """Return (format_duration, video_stream_duration, audio_stream_duration) in seconds."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,duration",
        "-of",
        "json",
        str(video_path),
    ]
    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=30)
    data = json.loads(res.stdout or "{}")
    fmt_dur = float((data.get("format") or {}).get("duration") or 0.0)
    streams = data.get("streams") or []
    v_dur = next((float(s.get("duration") or 0.0) for s in streams if s.get("codec_type") == "video"), 0.0)
    a_dur = next((float(s.get("duration") or 0.0) for s in streams if s.get("codec_type") == "audio"), 0.0)
    return fmt_dur, v_dur, a_dur


def _normalize_sheet_format(image_format: str, jpeg_quality: int) -> Tuple[str, int]:
    """Normalize contact-sheet format ('jpg'|'png') and clamp FFmpeg mjpeg quality (2..15)."""
    fmt = "png" if str(image_format).strip().lower() == "png" else "jpg"
    q = max(2, min(15, int(jpeg_quality)))
    return fmt, q


def _write_contact_sheet_image(
    batch_paths: Sequence[Path],
    blank_png: Path,
    *,
    per_sheet: int,
    cols: int,
    tile_w: int,
    tile_h: int,
    sheet_path: Path,
    image_format: str,
    jpeg_quality: int,
) -> None:
    """Assemble tile PNGs via xstack (if multi-tile) and write either compact JPEG or lossless PNG."""
    codec_args = ["-c:v", "mjpeg", "-q:v", str(jpeg_quality)] if image_format == "jpg" else ["-c:v", "png"]
    if per_sheet == 1:
        if image_format == "png":
            shutil.copy2(batch_paths[0], sheet_path)
            return
        subprocess.run(
            ["ffmpeg", "-y", "-i", str(batch_paths[0]), "-frames:v", "1", *codec_args, str(sheet_path)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        return

    padded_paths = list(batch_paths) + [blank_png] * (per_sheet - len(batch_paths))
    inputs: List[str] = []
    for p in padded_paths:
        inputs.extend(["-i", str(p)])
    layout_parts = []
    for cell_idx in range(per_sheet):
        r = cell_idx // cols
        c = cell_idx % cols
        layout_parts.append(f"{c * tile_w}_{r * tile_h}")
    filter_str = f"xstack=inputs={per_sheet}:layout=" + "|".join(layout_parts)
    subprocess.run(
        ["ffmpeg", "-y", *inputs, "-filter_complex", filter_str, *codec_args, str(sheet_path)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
        timeout=180,
    )


def _resolve_extract_workers(task_count: int, max_workers: int = 0) -> int:
    if task_count <= 1:
        return 1
    if max_workers and max_workers > 0:
        return min(task_count, max_workers)
    return min(task_count, min(8, max(2, os.cpu_count() or 4)))


_HWACCEL_LOCK = threading.Lock()
_HWACCEL_FAILED_KEYS: set[Tuple[str, str]] = set()


def _run_ffmpeg_with_hwaccel(
    cmd_builder: Callable[[bool], List[str]],
    *,
    try_hwaccel: bool,
    check: bool = True,
    timeout: int = 300,
    hwaccel_key: Optional[Tuple[str, str]] = None,
) -> Tuple[subprocess.CompletedProcess[str], bool]:
    """Run FFmpeg trying macOS videotoolbox hwaccel first when requested, with circuit-breaker & CPU fallback."""
    hw_allowed = bool(try_hwaccel and sys.platform == "darwin")
    if hw_allowed and hwaccel_key is not None:
        with _HWACCEL_LOCK:
            if hwaccel_key in _HWACCEL_FAILED_KEYS:
                hw_allowed = False
    if hw_allowed:
        try:
            proc = subprocess.run(
                cmd_builder(True),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout,
            )
            if proc.returncode == 0:
                return proc, True
        except subprocess.TimeoutExpired:
            pass
        if hwaccel_key is not None:
            with _HWACCEL_LOCK:
                _HWACCEL_FAILED_KEYS.add(hwaccel_key)
    proc = subprocess.run(
        cmd_builder(False),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=check,
        timeout=timeout,
    )
    return proc, False


def _lookup_timestamp_label(ts: float, timestamp_labels: Optional[Dict[float, str]]) -> str:
    if not timestamp_labels:
        return ""
    if ts in timestamp_labels:
        return str(timestamp_labels[ts] or "").strip()
    r2 = round(ts, 2)
    if r2 in timestamp_labels:
        return str(timestamp_labels[r2] or "").strip()
    best_label = ""
    best_diff = 0.05 + 1e-6
    for k, v in timestamp_labels.items():
        diff = abs(float(k) - ts)
        if diff <= 0.05 and diff < best_diff:
            best_diff = diff
            best_label = str(v or "").strip()
    return best_label


def extract_contact_sheets(
    video_path: str,
    output_dir: str,
    *,
    timestamps: Optional[Sequence[float]] = None,
    interval_seconds: Optional[float] = None,
    start_seconds: float = 0.0,
    end_seconds: Optional[float] = None,
    cols: int = 2,
    rows: int = 3,
    subtitles_path: str = "",
    tile_width: int = 640,
    image_format: str = "jpg",
    jpeg_quality: int = 4,
    max_workers: int = 0,
    timestamp_labels: Optional[Dict[float, str]] = None,
    meta: Optional[Dict[str, Any]] = None,
    subtitle_cues: Optional[Sequence[Any]] = None,
    video_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Extract tiled contact sheets (compact JPEG by default or lossless PNG) with timestamp & subtitle bars."""
    src = Path(video_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")
    out_dir = Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    meta_info = meta if meta is not None else probe_video(str(src))
    duration = float(meta_info.get("duration_seconds") or 0.0)
    src_width = int(meta_info.get("width") or 0)
    src_height = int(meta_info.get("height") or 0)
    hwaccel_key = (str(src), str(meta_info.get("video_codec") or ""))
    cols = max(1, int(cols))
    rows = max(1, int(rows))
    tile_w = max(160, int(round(int(tile_width) / 2)) * 2)
    fmt, q = _normalize_sheet_format(image_format, jpeg_quality)

    s_sec = max(0.0, float(start_seconds))
    e_sec = (
        min(duration, float(end_seconds))
        if (end_seconds is not None and duration > 0)
        else (float(end_seconds) if end_seconds is not None else duration)
    )
    if timestamps:
        ts_list = [max(0.0, min(duration, float(t))) if duration > 0 else max(0.0, float(t)) for t in timestamps]
    elif interval_seconds and interval_seconds > 0:
        ts_list = []
        cur = s_sec
        while cur <= e_sec + 1e-6:
            ts_list.append(round(cur, 2))
            cur += float(interval_seconds)
    else:
        span = max(0.1, e_sec - s_sec)
        n = cols * rows
        step = span / (n + 1)
        ts_list = [round(s_sec + step * (i + 1), 2) for i in range(n)]

    if subtitle_cues is not None:
        cues = list(subtitle_cues)
    elif subtitles_path and Path(subtitles_path).expanduser().exists():
        sub_text_raw = read_subtitle_text(Path(subtitles_path).expanduser().resolve())
        cues = build_subtitle_index(sub_text_raw, [str(src)])
    else:
        cues = []

    cjk_font = _find_cjk_font_file()
    font_opt = f"fontfile='{_escape_ffmpeg_filter_path(str(cjk_font))}':" if cjk_font else ""
    tile_ext = "jpg" if fmt == "jpg" else "png"
    tile_codec = ["-c:v", "mjpeg", "-q:v", "2"] if fmt == "jpg" else ["-c:v", "png"]

    per_sheet = cols * rows
    with tempfile.TemporaryDirectory() as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)

        def _build_header(ts: float) -> Tuple[str, str]:
            ts_ms = int(round(ts * 1000))
            matched = [
                c.text
                for c in cues
                if (video_id is None or getattr(c, "video_id", None) is None or c.video_id == video_id)
                and c.end_ms >= ts_ms - 1000
                and c.start_ms <= ts_ms + 1000
            ]
            sub_snippet = " / ".join(matched).strip()
            if len(sub_snippet) > 28:
                sub_snippet = sub_snippet[:27] + "…"
            label_prefix = _lookup_timestamp_label(ts, timestamp_labels)
            ts_label = f"{label_prefix} {_format_hms(ts)} ({ts:.1f}s)" if label_prefix else f"{_format_hms(ts)} ({ts:.1f}s)"
            header_text = ts_label + (f" | {sub_snippet}" if sub_snippet else "")
            return header_text, sub_snippet

        def _write_label_and_vf(idx: int, header_text: str, include_scale: bool) -> str:
            txt_file = tmp_dir / f"label_{idx:04d}.txt"
            txt_file.write_text(header_text, encoding="utf-8")
            escaped_txt = _escape_ffmpeg_filter_path(str(txt_file))
            scale_prefix = f"scale={tile_w}:-2," if include_scale else ""
            return (
                f"{scale_prefix}pad=iw:ih+32:0:32:color=black,"
                f"drawbox=x=0:y=0:w=iw:h=32:color=black@0.9:t=fill,"
                f"drawtext={font_opt}textfile='{escaped_txt}':expansion=none:fontcolor=white:fontsize=15:x=8:y=8"
            )

        def _render_tile(task: Tuple[int, float]) -> Tuple[Path, float, str]:
            idx, ts = task
            header_text, sub_snippet = _build_header(ts)
            tile_path = tmp_dir / f"tile_{idx:04d}.{tile_ext}"
            vf = _write_label_and_vf(idx, header_text, include_scale=True)

            def _build_seek_cmd(use_hwaccel: bool) -> List[str]:
                cmd = ["ffmpeg", "-y"]
                if use_hwaccel and sys.platform == "darwin":
                    cmd.extend(["-hwaccel", "videotoolbox"])
                cmd.extend([
                    "-ss",
                    f"{ts:.3f}",
                    "-i",
                    str(src),
                    "-frames:v",
                    "1",
                    "-vf",
                    vf,
                    *tile_codec,
                    str(tile_path),
                ])
                return cmd

            _run_ffmpeg_with_hwaccel(
                _build_seek_cmd,
                try_hwaccel=(src_width >= 2560),
                check=True,
                hwaccel_key=hwaccel_key,
            )
            return (tile_path, ts, sub_snippet)

        def _annotate_raw_tile(task: Tuple[int, float, Path]) -> Tuple[Path, float, str]:
            idx, ts, raw_path = task
            header_text, sub_snippet = _build_header(ts)
            tile_path = tmp_dir / f"tile_{idx:04d}.{tile_ext}"
            vf = _write_label_and_vf(idx, header_text, include_scale=False)
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(raw_path),
                    "-frames:v",
                    "1",
                    "-vf",
                    vf,
                    *tile_codec,
                    str(tile_path),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=True,
                timeout=120,
            )
            return (tile_path, ts, sub_snippet)

        tile_tasks = list(enumerate(ts_list))
        if not tile_tasks:
            return []

        workers = _resolve_extract_workers(len(tile_tasks), max_workers)
        raw_tiles: List[Path] = []
        span_sec = max(0.0, e_sec - s_sec)
        use_fast_contiguous = (
            not timestamps
            and interval_seconds is not None
            and 0 < float(interval_seconds) <= 2.0
            and span_sec >= 2.0
            and len(ts_list) >= 4
        )
        if use_fast_contiguous:
            raw_dir = tmp_dir / "raw"
            raw_dir.mkdir(parents=True, exist_ok=True)
            iv = float(interval_seconds)
            extract_span = span_sec + 0.05
            grid_expr = (
                f"gte(t,-0.0005)*(isnan(prev_selected_t)"
                f"+gt(floor((t+0.0005)/{iv:.6f}),floor((prev_selected_t+0.0005)/{iv:.6f})))"
            )

            def _build_contiguous_cmd(use_hwaccel: bool) -> List[str]:
                cmd = ["ffmpeg", "-y"]
                if use_hwaccel and sys.platform == "darwin":
                    cmd.extend(["-hwaccel", "videotoolbox"])
                cmd.extend([
                    "-ss",
                    f"{s_sec:.3f}",
                    "-t",
                    f"{extract_span:.3f}",
                    "-i",
                    str(src),
                    "-vf",
                    f"select='{grid_expr}',scale={tile_w}:-2",
                    "-fps_mode",
                    "passthrough",
                    "-start_number",
                    "0",
                    *tile_codec,
                    str(raw_dir / f"tile_%04d.{tile_ext}"),
                ])
                return cmd

            proc_raw, _ = _run_ffmpeg_with_hwaccel(
                _build_contiguous_cmd,
                try_hwaccel=(src_width >= 2560),
                check=False,
                hwaccel_key=hwaccel_key,
            )
            if proc_raw.returncode == 0:
                raw_tiles = sorted(raw_dir.glob(f"tile_*.{tile_ext}"))

        if raw_tiles and len(raw_tiles) >= len(ts_list):
            # Single-command xstack per sheet: annotate raw tiles + composite in one FFmpeg pass
            raw_tile_h = probe_video(str(raw_tiles[0]))["height"] or 360
            full_tile_h = raw_tile_h + 32
            codec_args = ["-c:v", "mjpeg", "-q:v", str(q)] if fmt == "jpg" else ["-c:v", "png"]

            raw_sheet_jobs: List[Tuple[int, List[Tuple[int, float, Path]], Path]] = []
            for sheet_idx in range(0, len(ts_list), per_sheet):
                batch_items = [
                    (idx, ts_list[idx], raw_tiles[idx])
                    for idx in range(sheet_idx, min(sheet_idx + per_sheet, len(ts_list)))
                ]
                sheet_num = sheet_idx // per_sheet + 1
                sheet_path = out_dir / f"sheet_{sheet_num:03d}.{fmt}"
                raw_sheet_jobs.append((sheet_num, batch_items, sheet_path))

            def _assemble_raw_sheet_xstack(
                job: Tuple[int, List[Tuple[int, float, Path]], Path],
            ) -> Dict[str, Any]:
                _sheet_num, batch_items, sheet_path = job
                cmd: List[str] = ["ffmpeg", "-y"]
                filter_parts: List[str] = []
                batch_ts: List[float] = []
                batch_subs: List[str] = []

                for local_i, (tile_idx, ts_val, raw_p) in enumerate(batch_items):
                    header_text, sub_snippet = _build_header(ts_val)
                    txt_file = tmp_dir / f"label_{tile_idx:04d}.txt"
                    txt_file.write_text(header_text, encoding="utf-8")
                    escaped_txt = _escape_ffmpeg_filter_path(str(txt_file))
                    cmd.extend(["-i", str(raw_p)])
                    filter_parts.append(
                        f"[{local_i}:v]pad=iw:ih+32:0:32:color=black,"
                        f"drawbox=x=0:y=0:w=iw:h=32:color=black@0.9:t=fill,"
                        f"drawtext={font_opt}textfile='{escaped_txt}':expansion=none:fontcolor=white:fontsize=15:x=8:y=8"
                        f"[t{local_i}]"
                    )
                    batch_ts.append(ts_val)
                    batch_subs.append(sub_snippet)

                n_real = len(batch_items)
                missing = max(0, per_sheet - n_real)
                if per_sheet == 1:
                    cmd.extend([
                        "-filter_complex",
                        ";".join(filter_parts),
                        "-map",
                        "[t0]",
                        "-frames:v",
                        "1",
                        *codec_args,
                        str(sheet_path),
                    ])
                else:
                    xstack_labels = [f"[t{k}]" for k in range(n_real)]
                    if missing > 0:
                        cmd.extend(["-f", "lavfi", "-i", f"color=c=black:s={tile_w}x{full_tile_h}:d=0.1"])
                        if missing == 1:
                            filter_parts.append(f"[{n_real}:v]trim=end_frame=1,setpts=PTS-STARTPTS[b0]")
                            xstack_labels.append("[b0]")
                        else:
                            blank_outs = "".join(f"[b{j}]" for j in range(missing))
                            filter_parts.append(
                                f"[{n_real}:v]trim=end_frame=1,setpts=PTS-STARTPTS,split={missing}{blank_outs}"
                            )
                            xstack_labels.extend(f"[b{j}]" for j in range(missing))
                    layout_parts = [
                        f"{(cell_idx % cols) * tile_w}_{(cell_idx // cols) * full_tile_h}"
                        for cell_idx in range(per_sheet)
                    ]
                    filter_parts.append(
                        f"{''.join(xstack_labels)}xstack=inputs={per_sheet}:layout={'|'.join(layout_parts)}[vsheet]"
                    )
                    cmd.extend([
                        "-filter_complex",
                        ";".join(filter_parts),
                        "-map",
                        "[vsheet]",
                        "-frames:v",
                        "1",
                        *codec_args,
                        str(sheet_path),
                    ])

                subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=180,
                )
                return {
                    "sheet_path": str(sheet_path),
                    "timestamps": batch_ts,
                    "subtitles": batch_subs,
                }

            sheet_workers = _resolve_extract_workers(len(raw_sheet_jobs), max_workers)
            if sheet_workers == 1:
                sheets = [_assemble_raw_sheet_xstack(j) for j in raw_sheet_jobs]
            else:
                with ThreadPoolExecutor(max_workers=sheet_workers) as pool:
                    sheets = list(pool.map(_assemble_raw_sheet_xstack, raw_sheet_jobs))
            return sheets

        if not raw_tiles and 1 <= per_sheet <= 18 and src_width > 0 and src_height > 0:
            # Bounded multi-input (-ss ... -i ... + xstack) sparse contact sheets (<=18 inputs per FFmpeg call)
            tile_h_video = max(2, int(round((src_height * tile_w / float(src_width)) / 2.0)) * 2)
            full_tile_h = tile_h_video + 32
            codec_args = ["-c:v", "mjpeg", "-q:v", str(q)] if fmt == "jpg" else ["-c:v", "png"]

            sparse_sheet_jobs: List[Tuple[int, List[Tuple[int, float]], Path]] = []
            for sheet_idx in range(0, len(ts_list), per_sheet):
                batch_items = [
                    (idx, ts_list[idx])
                    for idx in range(sheet_idx, min(sheet_idx + per_sheet, len(ts_list)))
                ]
                sheet_num = sheet_idx // per_sheet + 1
                sheet_path = out_dir / f"sheet_{sheet_num:03d}.{fmt}"
                sparse_sheet_jobs.append((sheet_num, batch_items, sheet_path))

            def _assemble_sparse_sheet_xstack(
                job: Tuple[int, List[Tuple[int, float]], Path],
            ) -> Dict[str, Any]:
                _sheet_num, batch_items, sheet_path = job
                label_paths: List[Path] = []
                batch_ts: List[float] = []
                batch_subs: List[str] = []
                for tile_idx, ts_val in batch_items:
                    header_text, sub_snippet = _build_header(ts_val)
                    txt_file = tmp_dir / f"label_{tile_idx:04d}.txt"
                    txt_file.write_text(header_text, encoding="utf-8")
                    label_paths.append(txt_file)
                    batch_ts.append(ts_val)
                    batch_subs.append(sub_snippet)

                n_real = len(batch_items)
                missing = max(0, per_sheet - n_real)

                def _build_sparse_xstack_cmd(use_hwaccel: bool) -> List[str]:
                    cmd: List[str] = ["ffmpeg", "-y"]
                    for _tile_idx, ts_val in batch_items:
                        if use_hwaccel and sys.platform == "darwin":
                            cmd.extend(["-hwaccel", "videotoolbox"])
                        cmd.extend(["-ss", f"{ts_val:.3f}", "-i", str(src)])
                    if missing > 0:
                        cmd.extend(["-f", "lavfi", "-i", f"color=c=black:s={tile_w}x{full_tile_h}:d=0.1"])

                    filter_parts: List[str] = []
                    for local_i, txt_file in enumerate(label_paths):
                        escaped_txt = _escape_ffmpeg_filter_path(str(txt_file))
                        filter_parts.append(
                            f"[{local_i}:v]trim=end_frame=1,setpts=PTS-STARTPTS,"
                            f"scale={tile_w}:{tile_h_video}:force_original_aspect_ratio=decrease,"
                            f"pad={tile_w}:{tile_h_video}:(ow-iw)/2:(oh-ih)/2:color=black,"
                            f"pad={tile_w}:{full_tile_h}:0:32:color=black,"
                            f"drawbox=x=0:y=0:w=iw:h=32:color=black@0.9:t=fill,"
                            f"drawtext={font_opt}textfile='{escaped_txt}':expansion=none:fontcolor=white:fontsize=15:x=8:y=8"
                            f"[t{local_i}]"
                        )

                    if per_sheet == 1:
                        cmd.extend([
                            "-filter_complex",
                            ";".join(filter_parts),
                            "-map",
                            "[t0]",
                            "-frames:v",
                            "1",
                            *codec_args,
                            str(sheet_path),
                        ])
                        return cmd

                    xstack_labels = [f"[t{k}]" for k in range(n_real)]
                    if missing == 1:
                        filter_parts.append(f"[{n_real}:v]trim=end_frame=1,setpts=PTS-STARTPTS[b0]")
                        xstack_labels.append("[b0]")
                    elif missing > 1:
                        blank_outs = "".join(f"[b{j}]" for j in range(missing))
                        filter_parts.append(
                            f"[{n_real}:v]trim=end_frame=1,setpts=PTS-STARTPTS,split={missing}{blank_outs}"
                        )
                        xstack_labels.extend(f"[b{j}]" for j in range(missing))

                    layout_parts = [
                        f"{(cell_idx % cols) * tile_w}_{(cell_idx // cols) * full_tile_h}"
                        for cell_idx in range(per_sheet)
                    ]
                    filter_parts.append(
                        f"{''.join(xstack_labels)}xstack=inputs={per_sheet}:layout={'|'.join(layout_parts)}[vsheet]"
                    )
                    cmd.extend([
                        "-filter_complex",
                        ";".join(filter_parts),
                        "-map",
                        "[vsheet]",
                        "-frames:v",
                        "1",
                        *codec_args,
                        str(sheet_path),
                    ])
                    return cmd

                proc_sheet, _ = _run_ffmpeg_with_hwaccel(
                    _build_sparse_xstack_cmd,
                    try_hwaccel=(src_width >= 2560),
                    check=False,
                    timeout=180,
                    hwaccel_key=hwaccel_key,
                )
                if proc_sheet.returncode == 0 and sheet_path.exists() and sheet_path.stat().st_size > 0:
                    return {
                        "sheet_path": str(sheet_path),
                        "timestamps": batch_ts,
                        "subtitles": batch_subs,
                    }

                # Fallback to per-tile render for this sheet if multi-input xstack failed on an edge case
                fb_records = [_render_tile(t) for t in batch_items]
                fb_tile_h = probe_video(str(fb_records[0][0]))["height"] or full_tile_h
                fb_blank = tmp_dir / f"blank_fb_{_sheet_num:03d}.{tile_ext}"
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-f",
                        "lavfi",
                        "-i",
                        f"color=c=black:s={tile_w}x{fb_tile_h}:d=0.1",
                        "-frames:v",
                        "1",
                        *tile_codec,
                        str(fb_blank),
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=60,
                )
                _write_contact_sheet_image(
                    [b[0] for b in fb_records],
                    fb_blank,
                    per_sheet=per_sheet,
                    cols=cols,
                    tile_w=tile_w,
                    tile_h=fb_tile_h,
                    sheet_path=sheet_path,
                    image_format=fmt,
                    jpeg_quality=q,
                )
                return {
                    "sheet_path": str(sheet_path),
                    "timestamps": [b[1] for b in fb_records],
                    "subtitles": [b[2] for b in fb_records],
                }

            sheet_workers = _resolve_extract_workers(len(sparse_sheet_jobs), max_workers)
            if sheet_workers == 1:
                sheets = [_assemble_sparse_sheet_xstack(j) for j in sparse_sheet_jobs]
            else:
                with ThreadPoolExecutor(max_workers=sheet_workers) as pool:
                    sheets = list(pool.map(_assemble_sparse_sheet_xstack, sparse_sheet_jobs))
            return sheets

        if raw_tiles:
            paired_count = min(len(raw_tiles), len(ts_list))
            annotate_tasks = [(idx, ts_list[idx], raw_tiles[idx]) for idx in range(paired_count)]
            fallback_tasks = [(idx, ts_list[idx]) for idx in range(paired_count, len(ts_list))]
            if workers == 1:
                tile_records = [_annotate_raw_tile(t) for t in annotate_tasks] + [
                    _render_tile(t) for t in fallback_tasks
                ]
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    ann_futs = [pool.submit(_annotate_raw_tile, t) for t in annotate_tasks]
                    fb_futs = [pool.submit(_render_tile, t) for t in fallback_tasks]
                    tile_records = [f.result() for f in ann_futs] + [f.result() for f in fb_futs]
        elif workers == 1:
            tile_records = [_render_tile(t) for t in tile_tasks]
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                tile_records = list(pool.map(_render_tile, tile_tasks))

        tile_h = probe_video(str(tile_records[0][0]))["height"]

        blank_tile = tmp_dir / f"blank.{tile_ext}"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"color=c=black:s={tile_w}x{tile_h or 392}:d=0.1",
                "-frames:v",
                "1",
                *tile_codec,
                str(blank_tile),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )

        sheet_jobs: List[Tuple[int, List[Tuple[Path, float, str]], Path]] = []
        for sheet_idx in range(0, len(tile_records), per_sheet):
            batch = tile_records[sheet_idx : sheet_idx + per_sheet]
            sheet_num = sheet_idx // per_sheet + 1
            sheet_path = out_dir / f"sheet_{sheet_num:03d}.{fmt}"
            sheet_jobs.append((sheet_num, batch, sheet_path))

        def _assemble_sheet(job: Tuple[int, List[Tuple[Path, float, str]], Path]) -> Dict[str, Any]:
            _sheet_num, batch, sheet_path = job
            _write_contact_sheet_image(
                [b[0] for b in batch],
                blank_tile,
                per_sheet=per_sheet,
                cols=cols,
                tile_w=tile_w,
                tile_h=tile_h or 392,
                sheet_path=sheet_path,
                image_format=fmt,
                jpeg_quality=q,
            )
            return {
                "sheet_path": str(sheet_path),
                "timestamps": [b[1] for b in batch],
                "subtitles": [b[2] for b in batch],
            }

        sheet_workers = _resolve_extract_workers(len(sheet_jobs), max_workers)
        if sheet_workers == 1:
            sheets = [_assemble_sheet(j) for j in sheet_jobs]
        else:
            with ThreadPoolExecutor(max_workers=sheet_workers) as pool:
                sheets = list(pool.map(_assemble_sheet, sheet_jobs))
    return sheets


def _build_verify_sheet_xstack_cmd(
    batch_specs: Sequence[Dict[str, Any]],
    label_files: Sequence[Path],
    sheet_path: Path,
    *,
    cols: int,
    rows: int,
    tile_w: int,
    tile_h_video: int,
    font_opt: str,
    image_format: str,
    jpeg_quality: int,
    use_hwaccel: bool = False,
) -> List[str]:
    """Build a single multi-input (-ss -i ... + xstack) FFmpeg command for one verification contact sheet."""
    per_sheet = max(1, int(cols) * int(rows))
    tile_w = max(160, int(round(int(tile_w) / 2)) * 2)
    tile_h_video = max(90, int(round(int(tile_h_video) / 2)) * 2)
    full_tile_h = tile_h_video + 32
    codec_args = ["-c:v", "mjpeg", "-q:v", str(jpeg_quality)] if image_format == "jpg" else ["-c:v", "png"]

    cmd: List[str] = ["ffmpeg", "-y"]
    n_real = len(batch_specs)
    for spec in batch_specs:
        if use_hwaccel and sys.platform == "darwin":
            cmd.extend(["-hwaccel", "videotoolbox"])
        cmd.extend(["-ss", f"{float(spec['sample_second']):.3f}", "-i", str(spec["src_video"])])

    missing = max(0, per_sheet - n_real)
    if missing > 0:
        cmd.extend(["-f", "lavfi", "-i", f"color=c=black:s={tile_w}x{full_tile_h}:d=0.1"])

    filter_parts: List[str] = []
    for idx, txt_file in enumerate(label_files):
        escaped_txt = _escape_ffmpeg_filter_path(str(txt_file))
        filter_parts.append(
            f"[{idx}:v]trim=end_frame=1,setpts=PTS-STARTPTS,"
            f"scale={tile_w}:{tile_h_video}:force_original_aspect_ratio=decrease,"
            f"pad={tile_w}:{tile_h_video}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"pad={tile_w}:{full_tile_h}:0:32:color=black,"
            f"drawbox=x=0:y=0:w=iw:h=32:color=black@0.9:t=fill,"
            f"drawtext={font_opt}textfile='{escaped_txt}':expansion=none:fontcolor=white:fontsize=14:x=8:y=9[t{idx}]"
        )

    if per_sheet == 1:
        cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "[t0]", "-frames:v", "1", *codec_args, str(sheet_path)])
        return cmd

    xstack_labels = [f"[t{idx}]" for idx in range(n_real)]
    if missing == 1:
        filter_parts.append(f"[{n_real}:v]trim=end_frame=1,setpts=PTS-STARTPTS[b0]")
        xstack_labels.append("[b0]")
    elif missing > 1:
        blank_outs = "".join(f"[b{j}]" for j in range(missing))
        filter_parts.append(f"[{n_real}:v]trim=end_frame=1,setpts=PTS-STARTPTS,split={missing}{blank_outs}")
        xstack_labels.extend(f"[b{j}]" for j in range(missing))

    layout_parts = [f"{(cell_idx % cols) * tile_w}_{(cell_idx // cols) * full_tile_h}" for cell_idx in range(per_sheet)]
    filter_parts.append(f"{''.join(xstack_labels)}xstack=inputs={per_sheet}:layout={'|'.join(layout_parts)}[vsheet]")
    cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "[vsheet]", "-frames:v", "1", *codec_args, str(sheet_path)])
    return cmd


def extract_script_verification_sheets(
    script_items: Sequence[Dict[str, Any]],
    video_paths: Sequence[str],
    output_dir: str,
    *,
    clip_ids: Optional[Sequence[int]] = None,
    frames_per_clip: int = 2,
    cols: int = 2,
    rows: int = 6,
    tile_width: int = 640,
    image_format: str = "jpg",
    jpeg_quality: int = 4,
    max_workers: int = 0,
) -> Dict[str, Any]:
    """Extract tiled contact sheets (compact JPEG by default or PNG) for every clip in a validated script JSON.

    Samples representative frames inside each clip (by default 20% and 75% into the clip)
    and burns `#<id> OST=<0|1> [k/n] HH:MM:SS.ss | <narration/picture>` into each tile header
    so multimodal frame-checkers can rapidly verify scene match without heavy PNG payloads.
    Uses single-command multi-input `xstack` per sheet with automatic per-tile fallback.
    """
    resolved_videos = [str(Path(v).expanduser().resolve()) for v in video_paths]
    for vp in resolved_videos:
        if not Path(vp).exists():
            raise FileNotFoundError(f"Video not found: {vp}")

    out_dir = Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    cols = max(1, int(cols))
    rows = max(1, int(rows))
    frames_per_clip = max(1, min(4, int(frames_per_clip)))
    tile_w = max(160, int(round(int(tile_width) / 2)) * 2)
    fmt, q = _normalize_sheet_format(image_format, jpeg_quality)
    allowed_ids = {int(cid) for cid in clip_ids} if clip_ids else None
    requested_clip_ids = sorted(allowed_ids) if allowed_ids else []

    video_metas: Dict[str, Dict[str, Any]] = {vp: probe_video(vp) for vp in resolved_videos}
    video_durations: Dict[str, float] = {vp: float(m["duration_seconds"]) for vp, m in video_metas.items()}
    video_widths: Dict[str, int] = {vp: int(m.get("width") or 0) for vp, m in video_metas.items()}
    video_heights: Dict[str, int] = {vp: int(m.get("height") or 0) for vp, m in video_metas.items()}

    sample_specs: List[Dict[str, Any]] = []
    verified_clip_ids: List[int] = []
    for idx, item in enumerate(script_items, start=1):
        clip_id = int(item.get("_id", idx) or idx)
        if allowed_ids is not None and clip_id not in allowed_ids:
            continue
        verified_clip_ids.append(clip_id)

        src_video = _resolve_video_for_item(item, resolved_videos)
        src_dur = video_durations.get(src_video, 0.0)
        start_ms, end_ms, canonical_ts = parse_script_timestamp_range(item["timestamp"])
        start_sec = max(0.0, start_ms / 1000.0)
        end_sec = max(start_sec + 0.1, end_ms / 1000.0)
        clip_dur = end_sec - start_sec

        if frames_per_clip == 1 or clip_dur < 0.8:
            fractions = [0.5]
        elif frames_per_clip == 2:
            fractions = [0.20, 0.75]
        else:
            step = 0.70 / (frames_per_clip - 1)
            fractions = [0.15 + step * i for i in range(frames_per_clip)]

        ost = int(item.get("OST", 0))
        vid = int(item.get("video_id", 1) or 1)
        snippet_src = str(item.get("picture") if ost == 1 else item.get("narration") or "").strip()
        snippet_src = re.sub(r"\s+", " ", snippet_src)
        if len(snippet_src) > 22:
            snippet_src = snippet_src[:21] + "…"

        total_f = len(fractions)
        for f_idx, frac in enumerate(fractions, start=1):
            ts = start_sec + clip_dur * frac
            if src_dur > 0:
                ts = max(0.0, min(max(0.0, src_dur - 0.05), ts))
            ts = round(ts, 2)
            label = f"#{clip_id:02d} OST={ost} [{f_idx}/{total_f}] {_format_hms(ts)}"
            if snippet_src:
                label += f" | {snippet_src}"
            sample_specs.append(
                {
                    "_id": clip_id,
                    "video_id": vid,
                    "src_video": src_video,
                    "ost": ost,
                    "timestamp": canonical_ts,
                    "sample_second": ts,
                    "frame_index": f_idx,
                    "frame_total": total_f,
                    "label": label,
                }
            )

    if not sample_specs:
        empty_res: Dict[str, Any] = {"clip_count": 0, "sheet_count": 0, "sheets": []}
        if requested_clip_ids:
            empty_res["partial"] = True
            empty_res["requested_clip_ids"] = requested_clip_ids
        return empty_res

    cjk_font = _find_cjk_font_file()
    font_opt = f"fontfile='{_escape_ffmpeg_filter_path(str(cjk_font))}':" if cjk_font else ""
    tile_ext = "jpg" if fmt == "jpg" else "png"
    tile_codec = ["-c:v", "mjpeg", "-q:v", "2"] if fmt == "jpg" else ["-c:v", "png"]

    first_src = sample_specs[0]["src_video"]
    first_w = video_widths.get(first_src, 0)
    first_h = video_heights.get(first_src, 0)
    if first_w > 0 and first_h > 0:
        default_tile_h_video = max(90, int(round(tile_w * first_h / float(first_w) / 2)) * 2)
    else:
        default_tile_h_video = max(90, int(round(tile_w * 9.0 / 16.0 / 2)) * 2)

    per_sheet = cols * rows
    with tempfile.TemporaryDirectory() as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)

        def _render_verify_tile(sheet_num: int, idx: int, spec: Dict[str, Any]) -> Tuple[Path, Dict[str, Any]]:
            txt_file = tmp_dir / f"fb_label_{sheet_num:03d}_{idx:04d}.txt"
            txt_file.write_text(spec["label"], encoding="utf-8")

            tile_path = tmp_dir / f"fb_tile_{sheet_num:03d}_{idx:04d}.{tile_ext}"
            escaped_txt = _escape_ffmpeg_filter_path(str(txt_file))
            full_tile_h = default_tile_h_video + 32
            vf = (
                f"scale={tile_w}:{default_tile_h_video}:force_original_aspect_ratio=decrease,"
                f"pad={tile_w}:{default_tile_h_video}:(ow-iw)/2:(oh-ih)/2:color=black,"
                f"pad={tile_w}:{full_tile_h}:0:32:color=black,"
                f"drawbox=x=0:y=0:w=iw:h=32:color=black@0.9:t=fill,"
                f"drawtext={font_opt}textfile='{escaped_txt}':expansion=none:fontcolor=white:fontsize=14:x=8:y=9"
            )

            def _build_verify_cmd(use_hwaccel: bool) -> List[str]:
                cmd = ["ffmpeg", "-y"]
                if use_hwaccel and sys.platform == "darwin":
                    cmd.extend(["-hwaccel", "videotoolbox"])
                cmd.extend([
                    "-ss",
                    f"{spec['sample_second']:.3f}",
                    "-i",
                    spec["src_video"],
                    "-frames:v",
                    "1",
                    "-vf",
                    vf,
                    *tile_codec,
                    str(tile_path),
                ])
                return cmd

            _run_ffmpeg_with_hwaccel(
                _build_verify_cmd,
                try_hwaccel=(video_widths.get(spec["src_video"], 0) >= 2560),
                check=True,
            )
            return (tile_path, spec)

        sheet_batches: List[Tuple[int, List[Dict[str, Any]], Path]] = []
        for sheet_idx in range(0, len(sample_specs), per_sheet):
            batch_specs = sample_specs[sheet_idx : sheet_idx + per_sheet]
            sheet_num = sheet_idx // per_sheet + 1
            sheet_path = out_dir / f"verify_sheet_{sheet_num:03d}.{fmt}"
            sheet_batches.append((sheet_num, batch_specs, sheet_path))

        def _render_verify_sheet_batch(job: Tuple[int, List[Dict[str, Any]], Path]) -> Dict[str, Any]:
            sheet_num, batch_specs, sheet_path = job
            label_files: List[Path] = []
            for local_idx, spec in enumerate(batch_specs):
                txt_file = tmp_dir / f"label_{sheet_num:03d}_{local_idx:04d}.txt"
                txt_file.write_text(spec["label"], encoding="utf-8")
                label_files.append(txt_file)

            any_4k = any(video_widths.get(s["src_video"], 0) >= 2560 for s in batch_specs)
            proc, _ = _run_ffmpeg_with_hwaccel(
                lambda use_hw: _build_verify_sheet_xstack_cmd(
                    batch_specs,
                    label_files,
                    sheet_path,
                    cols=cols,
                    rows=rows,
                    tile_w=tile_w,
                    tile_h_video=default_tile_h_video,
                    font_opt=font_opt,
                    image_format=fmt,
                    jpeg_quality=q,
                    use_hwaccel=use_hw,
                ),
                try_hwaccel=any_4k,
                check=False,
            )

            if proc.returncode != 0 or not sheet_path.exists() or sheet_path.stat().st_size <= 0:
                # Fallback to per-tile extraction + xstack assembly
                fb_records = [_render_verify_tile(sheet_num, i, s) for i, s in enumerate(batch_specs)]
                fb_tile_h = probe_video(str(fb_records[0][0]))["height"] or (default_tile_h_video + 32)
                fb_blank = tmp_dir / f"blank_{sheet_num:03d}.{tile_ext}"
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-f",
                        "lavfi",
                        "-i",
                        f"color=c=black:s={tile_w}x{fb_tile_h}:d=0.1",
                        "-frames:v",
                        "1",
                        *tile_codec,
                        str(fb_blank),
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=60,
                )
                _write_contact_sheet_image(
                    [b[0] for b in fb_records],
                    fb_blank,
                    per_sheet=per_sheet,
                    cols=cols,
                    tile_w=tile_w,
                    tile_h=fb_tile_h,
                    sheet_path=sheet_path,
                    image_format=fmt,
                    jpeg_quality=q,
                )

            return {
                "sheet_path": str(sheet_path),
                "clips": [
                    {
                        "_id": s["_id"],
                        "video_id": s["video_id"],
                        "ost": s["ost"],
                        "timestamp": s["timestamp"],
                        "sample_second": s["sample_second"],
                        "frame_index": s["frame_index"],
                        "label": s["label"],
                    }
                    for s in batch_specs
                ],
            }

        sheet_workers = _resolve_extract_workers(len(sheet_batches), max_workers)
        if sheet_workers == 1:
            sheets = [_render_verify_sheet_batch(j) for j in sheet_batches]
        else:
            with ThreadPoolExecutor(max_workers=sheet_workers) as pool:
                sheets = list(pool.map(_render_verify_sheet_batch, sheet_batches))

    result_payload: Dict[str, Any] = {
        "clip_count": len(verified_clip_ids),
        "sheet_count": len(sheets),
        "sheets": sheets,
    }
    if requested_clip_ids:
        result_payload["partial"] = True
        result_payload["requested_clip_ids"] = requested_clip_ids
    return result_payload


_SHOWINFO_PTS_RE = re.compile(r"pts_time:\s*([0-9]+(?:\.[0-9]+)?)")


def detect_scene_cuts(
    video_path: str,
    *,
    threshold: float = 0.35,
    min_gap_seconds: float = 0.5,
    start_seconds: float = 0.0,
    end_seconds: Optional[float] = None,
    downscale_width: int = 320,
    sample_fps: float = 3.0,
    max_workers: int = 0,
) -> Dict[str, Any]:
    """Detect visual shot/scene cut timestamps via downscaled (+ hardware-accelerated) FFmpeg scene-score filter."""
    src = Path(video_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")
    thr = max(0.05, min(0.95, float(threshold)))
    min_gap = max(0.0, float(min_gap_seconds))
    dw = max(0, int(downscale_width or 0))
    sfps = float(sample_fps) if sample_fps is not None else 0.0

    s0 = max(0.0, float(start_seconds or 0.0))
    e0: Optional[float]
    if end_seconds is None:
        try:
            probed_dur = float(probe_video(str(src)).get("duration_seconds") or 0.0)
            e0 = probed_dur if probed_dur > s0 else None
        except Exception:
            e0 = None
    else:
        e0 = float(end_seconds)
    span = (e0 - s0) if (e0 is not None and e0 > s0) else 0.0

    use_keyframe_fast = bool(span > 120.0 and sfps > 0)
    mode = "keyframe_fast" if use_keyframe_fast else "full_frame"
    eff_thr = round(max(0.15, min(0.85, thr * 0.60)), 3) if use_keyframe_fast else thr

    vf_parts: List[str] = []
    if not use_keyframe_fast and sfps > 0:
        vf_parts.append(f"fps={sfps:.2f}")
    if dw > 0:
        vf_parts.append(f"scale={dw}:-2")
    vf_parts.append(f"select='gt(scene,{eff_thr:.3f})'")
    vf_parts.append("showinfo")
    vf_chain = ",".join(vf_parts)

    if int(max_workers or 0) > 0:
        eff_workers = int(max_workers)
    elif span > 600.0:
        eff_workers = min(4, max(1, (os.cpu_count() or 4) // 2))
    else:
        eff_workers = 1

    def _run_scene_chunk(cs: float, ce: Optional[float]) -> Tuple[List[float], bool, int]:
        def _build_cmd(use_hwaccel: bool) -> List[str]:
            cmd = ["ffmpeg", "-hide_banner", "-v", "info"]
            if use_keyframe_fast:
                cmd.extend(["-skip_frame", "nokey"])
            elif use_hwaccel and sys.platform == "darwin":
                cmd.extend(["-hwaccel", "videotoolbox"])
            if cs > 0:
                cmd.extend(["-ss", f"{cs:.3f}"])
            if ce is not None and ce > cs:
                cmd.extend(["-t", f"{(ce - cs):.3f}"])
            cmd.extend([
                "-i",
                str(src),
                "-vf",
                vf_chain,
                "-an",
                "-f",
                "null",
                "-",
            ])
            return cmd

        proc, chunk_hw = _run_ffmpeg_with_hwaccel(
            _build_cmd,
            try_hwaccel=(not use_keyframe_fast),
            check=False,
            timeout=600,
        )
        offset = cs if cs > 0 else 0.0
        pts_list = [round(offset + float(match.group(1)), 2) for match in _SHOWINFO_PTS_RE.finditer(proc.stderr or "")]
        return pts_list, chunk_hw, int(proc.returncode)

    all_pts: List[float] = []
    used_hwaccel = False
    chunk_returncodes: List[int] = []
    chunk_overlap = 5.0 if use_keyframe_fast else 1.0
    if eff_workers > 1 and span > 600.0 and e0 is not None:
        chunk_count = eff_workers
        step = span / eff_workers
        chunk_bounds: List[Tuple[float, float]] = []
        for i in range(eff_workers):
            chunk_start = max(s0, s0 + i * step - (chunk_overlap if i > 0 else 0.0))
            chunk_end = min(e0, s0 + (i + 1) * step + (chunk_overlap if i < eff_workers - 1 else 0.0))
            chunk_bounds.append((chunk_start, chunk_end))
        with ThreadPoolExecutor(max_workers=eff_workers) as pool:
            chunk_results = list(pool.map(lambda b: _run_scene_chunk(b[0], b[1]), chunk_bounds))
        for pts_list, chunk_hw, rc in chunk_results:
            all_pts.extend(pts_list)
            chunk_returncodes.append(rc)
            if chunk_hw:
                used_hwaccel = True
    else:
        chunk_count = 1
        pts_list, used_hwaccel, rc = _run_scene_chunk(s0, e0 if (e0 is not None and e0 > s0) else None)
        all_pts.extend(pts_list)
        chunk_returncodes.append(rc)

    all_pts.sort()
    cuts: List[Dict[str, Any]] = []
    last_ts = -1e9
    for ts in all_pts:
        if ts - last_ts >= min_gap:
            cuts.append({"seconds": ts, "hms": _format_hms(ts)})
            last_ts = ts
    result: Dict[str, Any] = {
        "video": str(src),
        "threshold": thr,
        "effective_threshold": eff_thr,
        "min_gap_seconds": min_gap,
        "downscale_width": dw,
        "sample_fps": sfps,
        "chunk_count": chunk_count,
        "mode": mode,
        "hwaccel": "videotoolbox" if used_hwaccel else "cpu",
        "cut_count": len(cuts),
        "cuts": cuts,
    }
    if chunk_returncodes and all(rc != 0 for rc in chunk_returncodes):
        result["warning"] = (
            f"All {len(chunk_returncodes)} ffmpeg scene-detection chunk(s) failed "
            f"(exit codes: {chunk_returncodes}); detected cuts may be incomplete."
        )
    return result


_SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)")

_STANDARD_FPS_SCALES: Tuple[Tuple[float, str], ...] = (
    (1.0, "none"),
    (1001.0 / 1000.0, "24fps_to_23.976fps"),
    (1000.0 / 1001.0, "23.976fps_to_24fps"),
    (25.0 / (24000.0 / 1001.0), "25fps_to_23.976fps"),
    ((24000.0 / 1001.0) / 25.0, "23.976fps_to_25fps"),
    (25.0 / 24.0, "25fps_to_24fps"),
    (24.0 / 25.0, "24fps_to_25fps"),
)
_SUB_WATERMARK_RE = re.compile(
    r"(人人影视|YYSubs|字幕组|翻译|时间轴|校对|压制|后期|总监|前情提要)",
    re.IGNORECASE,
)


def _fft_radix2(values: List[complex], *, invert: bool = False) -> List[complex]:
    """Iterative in-place radix-2 Cooley-Tukey FFT in pure Python stdlib (zero numpy)."""
    n = len(values)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            values[i], values[j] = values[j], values[i]
    length = 2
    ang_sign = 2.0 * math.pi if invert else -2.0 * math.pi
    while length <= n:
        ang = ang_sign / length
        wlen = complex(math.cos(ang), math.sin(ang))
        half_l = length >> 1
        for i in range(0, n, length):
            w = 1.0 + 0.0j
            for k in range(half_l):
                u = values[i + k]
                v = values[i + k + half_l] * w
                values[i + k] = u + v
                values[i + k + half_l] = u - v
                w *= wlen
        length <<= 1
    if invert:
        inv_n = 1.0 / n
        for i in range(n):
            values[i] *= inv_n
    return values


def _extract_speech_envelope_ffmpeg(
    video_path: str,
    *,
    scan_seconds: float = 0.0,
    fs_out: int = 10,
) -> List[float]:
    """Extract locally detrended 300-3000 Hz speech-band log-envelope via pure FFmpeg C filtergraph."""
    cmd = ["ffmpeg", "-hide_banner", "-v", "error"]
    if scan_seconds and float(scan_seconds) > 0:
        cmd.extend(["-t", f"{float(scan_seconds):.2f}"])
    af = (
        f"aformat=channel_layouts=mono,aresample=8000,"
        f"highpass=f=300,lowpass=f=3000,"
        f"aeval=abs(val(0)),lowpass=f={max(2, fs_out // 2)},aresample={fs_out}"
    )
    cmd.extend(["-i", str(video_path), "-vn", "-af", af, "-f", "f32le", "-"])
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, check=False, timeout=300)
    if proc.returncode != 0 or not proc.stdout:
        return []
    raw = proc.stdout
    usable = (len(raw) // 4) * 4
    if usable < 40:
        return []
    env = array.array("f")
    env.frombytes(raw[:usable])
    if sys.byteorder != "little":
        env.byteswap()

    n = len(env)
    log_e = [math.log10(max(0.0, float(v)) + 1e-5) for v in env]
    win = max(20, min(20 * fs_out, n // 3))
    half = win // 2
    pref = [0.0] * (n + 1)
    acc = 0.0
    for i, val in enumerate(log_e):
        acc += val
        pref[i + 1] = acc

    vad: List[float] = [0.0] * n
    for i in range(n):
        lo = 0 if i < half else i - half
        hi = n if i + half > n else i + half
        diff = log_e[i] - (pref[hi] - pref[lo]) / max(1, hi - lo)
        if diff < -0.5:
            diff = -0.5
        elif diff > 0.8:
            diff = 0.8
        vad[i] = diff
    return vad


def _build_sub_activity_bins(
    cues: Sequence[Any],
    n_bins: int,
    *,
    fs_out: int = 10,
    scale: float = 1.0,
    offset_seconds: float = 0.0,
    max_cue_dur_sec: float = 18.0,
) -> List[float]:
    sig = [0.0] * n_bins
    sc = float(scale)
    off = float(offset_seconds)
    for c in cues:
        s_sec = c.start_ms / 1000.0
        e_sec = c.end_ms / 1000.0
        if e_sec <= s_sec or (e_sec - s_sec) > max_cue_dur_sec:
            continue
        if _SUB_WATERMARK_RE.search(getattr(c, "text", "") or ""):
            continue
        i0 = max(0, min(n_bins, int(round((s_sec * sc + off) * fs_out))))
        i1 = max(i0, min(n_bins, int(round((e_sec * sc + off) * fs_out))))
        for idx in range(i0, i1):
            sig[idx] = 1.0
    return sig


def _prepare_audio_fft(audio_seg: Sequence[float]) -> Optional[Tuple[List[complex], int, int]]:
    n = len(audio_seg)
    if n < 20:
        return None
    ma = sum(audio_seg) / float(n)
    aa = [v - ma for v in audio_seg]
    na = math.sqrt(sum(v * v for v in aa))
    if na < 1e-6:
        return None
    nfft = 1
    while nfft < 2 * n:
        nfft <<= 1
    inv_na = 1.0 / na
    fa = _fft_radix2([complex(v * inv_na, 0.0) for v in aa] + [0.0j] * (nfft - n))
    return fa, n, nfft


def _xcorr_peak_with_precomputed_audio(
    audio_fft: Tuple[List[complex], int, int],
    sub_seg: Sequence[float],
    max_lag_bins: int,
    *,
    fs_out: int = 10,
) -> Dict[str, float]:
    """Compute normalized cross-correlation peak between pre-FFT'd audio and subtitle activity."""
    fa, n, nfft = audio_fft
    if len(sub_seg) != n:
        return {"shift_sec": 0.0, "peak_score": 0.0, "zero_score": 0.0, "peak_z": 0.0, "median_score": 0.0}
    ms = sum(sub_seg) / float(n)
    ss = [v - ms for v in sub_seg]
    ns = math.sqrt(sum(v * v for v in ss))
    if ns < 1e-6:
        return {"shift_sec": 0.0, "peak_score": 0.0, "zero_score": 0.0, "peak_z": 0.0, "median_score": 0.0}

    inv_ns = 1.0 / ns
    fs = _fft_radix2([complex(v * inv_ns, 0.0) for v in ss] + [0.0j] * (nfft - n))
    prod = [fa[i] * fs[i].conjugate() for i in range(nfft)]
    cc = _fft_radix2(prod, invert=True)

    ml = max(1, min(int(max_lag_bins), n // 2))
    best_k = 0
    best_v = -1e9
    zero_v = float(cc[0].real)
    vals: List[Tuple[int, float]] = []
    for k in range(-ml, ml + 1):
        overlap = max(1, n - abs(k))
        # Mild overlap compensation capped at 1.25x to avoid edge-lag blowup
        edge_factor = min(1.25, n / float(overlap))
        v = float(cc[k % nfft].real) * edge_factor
        vals.append((k, v))
        if v > best_v:
            best_v = v
            best_k = k

    sorted_v = sorted(v for _, v in vals)
    median_v = sorted_v[len(sorted_v) // 2]
    excl = 2 * fs_out
    bg = [v for k, v in vals if abs(k - best_k) > excl]
    if len(bg) >= 10:
        m_bg = sum(bg) / float(len(bg))
        s_bg = math.sqrt(sum((v - m_bg) ** 2 for v in bg) / float(len(bg))) + 1e-6
        peak_z = (best_v - m_bg) / s_bg
    else:
        peak_z = 0.0
    return {
        "shift_sec": round(best_k / float(fs_out), 2),
        "peak_score": best_v,
        "zero_score": zero_v,
        "peak_z": peak_z,
        "median_score": median_v,
    }


def _extract_speech_envelope_mlx_whisper(
    video_path: str,
    *,
    duration_seconds: float,
    scan_seconds: float = 0.0,
    fs_out: int = 10,
) -> Tuple[Optional[List[float]], Optional[str]]:
    """Extract a binary/smoothed speech activity envelope using Apple Silicon `mlx_whisper` when installed."""
    if importlib.util.find_spec("mlx_whisper") is None:
        return None, "mlx_whisper is not installed"
    try:
        import mlx_whisper  # type: ignore
    except Exception as exc:
        return None, f"mlx_whisper import failed: {exc}"

    effective_dur = (
        min(duration_seconds, float(scan_seconds))
        if (scan_seconds and float(scan_seconds) > 0 and duration_seconds > 0)
        else (float(scan_seconds) if (scan_seconds and float(scan_seconds) > 0) else duration_seconds)
    )
    if effective_dur <= 0:
        return None, "invalid duration for mlx_whisper"

    with tempfile.TemporaryDirectory() as tmp_dir:
        wav_path = Path(tmp_dir) / "audio_16k.wav"
        cmd = ["ffmpeg", "-y", "-v", "error"]
        if scan_seconds and float(scan_seconds) > 0:
            cmd.extend(["-t", f"{float(scan_seconds):.3f}"])
        cmd.extend([
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(wav_path),
        ])
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False, timeout=300)
        if proc.returncode != 0 or not wav_path.exists():
            return None, "ffmpeg failed extracting 16kHz wav for mlx_whisper"
        try:
            mlx_repo = resolve_cached_mlx_whisper_repo()
            res = mlx_whisper.transcribe(
                str(wav_path),
                path_or_hf_repo=mlx_repo,
                condition_on_previous_text=False,
            )
        except Exception as exc:
            return None, f"mlx_whisper transcribe failed: {exc}"

    n_bins = max(1, int(round(effective_dur * fs_out)))
    env = [-0.2] * n_bins
    for seg in (res or {}).get("segments") or []:
        try:
            s_sec = float(seg.get("start", 0.0))
            e_sec = float(seg.get("end", 0.0))
        except (TypeError, ValueError):
            continue
        i0 = max(0, min(n_bins, int(round(s_sec * fs_out))))
        i1 = max(i0, min(n_bins, int(round(e_sec * fs_out))))
        for k in range(i0, i1):
            env[k] = 0.6
    return env, None


def detect_srt_audio_offset(
    video_path: str,
    subtitles_path: str,
    *,
    scan_seconds: float = 0.0,
    max_offset_seconds: float = 15.0,
    step_seconds: float = 0.1,
    check_scale: bool = True,
    check_mid_cuts: bool = True,
    window_seconds: float = 240.0,
    max_cut_search_seconds: float = 60.0,
    backend: str = "auto",
    noise_db: float = -30.0,  # kept for backward API compatibility
    min_silence_sec: float = 0.35,  # kept for backward API compatibility
) -> Dict[str, Any]:
    """Full-episode speech-band audio-vs-subtitle sync audit (constant offset + FPS drift + mid-episode cuts).

    Uses pure FFmpeg 300-3000Hz speech-envelope extraction and pure-Python radix-2 FFT cross-correlation
    (zero numpy dependency), with optional `backend="mlx"` (MLX Whisper) and graceful energy fallback.

    Sign convention:
      recommended_offset_seconds & recommended_scale map subtitle timestamps to video audio via:
        t_aligned = t_subtitle * recommended_scale + recommended_offset_seconds
      Example:
        - If SRT lags video audio by 5.3s -> recommended_offset_seconds = -5.3, recommended_scale = 1.0
        - If SRT is 24.000fps while video runs at 23.976fps speed -> recommended_scale = 1.001, drift ~+2.5s at 42m.
    """
    _ = (noise_db, min_silence_sec)
    norm_backend = str(backend or "auto").strip().lower()
    if norm_backend == "whisper":
        raise ValueError(
            "Unsupported backend 'whisper' (not implemented). "
            "Use 'auto', 'energy', or 'mlx' for subtitle-sync calibration "
            "(valid ASR backends: mlx, local, mimo, firered)."
        )
    if norm_backend not in {"auto", "energy", "mlx"}:
        raise ValueError(
            f"Unsupported calibration backend: {backend!r} "
            "(expected auto|energy|mlx; valid ASR backends: mlx, local, mimo, firered)"
        )

    src = Path(video_path).expanduser().resolve()
    sub = Path(subtitles_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")
    if not sub.exists():
        raise FileNotFoundError(f"Subtitles not found: {subtitles_path}")

    meta = probe_video(str(src))
    sub_encoding = detect_subtitle_encoding(sub)
    needs_utf8 = sub_encoding not in ("utf-8", "utf-8-sig")

    if not meta.get("has_audio", True):
        return {
            "status": "skipped",
            "reason": "video has no audio stream",
            "video": str(src),
            "subtitles": str(sub),
            "encoding": sub_encoding,
            "needs_utf8_conversion": needs_utf8,
            "backend_requested": norm_backend,
            "backend_used": "none",
            "recommended_offset_seconds": 0.0,
            "recommended_scale": 1.0,
            "drift_type": "none",
            "drift_seconds_at_end": 0.0,
            "has_mid_cut": False,
            "suspected_cuts": [],
            "confidence": 0.0,
            "needs_calibration": False,
            "auto_align_safe": True,
        }

    vid_dur = float(meta.get("duration_seconds") or 0.0)
    if scan_seconds and float(scan_seconds) > 0:
        effective_scan = min(vid_dur, float(scan_seconds)) if vid_dur > 0 else float(scan_seconds)
    else:
        effective_scan = vid_dur if vid_dur > 0 else 600.0
    effective_scan = max(10.0, effective_scan)

    cues = build_subtitle_index(read_subtitle_text(sub), [str(src)])
    raw_last_sub_sec = max((c.end_ms / 1000.0 for c in cues), default=0.0)
    subtitle_exceeds_video_raw = bool(vid_dur > 0.0 and raw_last_sub_sec > vid_dur + 30.0)

    # Keep cues beyond effective_scan before scale testing so 23.976fps->25fps (0.95904) cues
    # that project back inside the video duration are not prematurely truncated.
    has_partial_scan = bool(scan_seconds and float(scan_seconds) > 0)
    scale_cue_horizon = (effective_scan * 1.15) if has_partial_scan else float("inf")
    in_window_cues = [
        c for c in cues if (c.start_ms / 1000.0) < scale_cue_horizon and (c.end_ms / 1000.0) > 0.0
    ]
    if len(in_window_cues) < 5:
        skip_reasons = ["subtitle_exceeds_video_duration"] if subtitle_exceeds_video_raw else []
        return {
            "status": "skipped",
            "reason": f"too few subtitle cues in scan window ({len(in_window_cues)} < 5)",
            "video": str(src),
            "subtitles": str(sub),
            "encoding": sub_encoding,
            "needs_utf8_conversion": needs_utf8,
            "backend_requested": norm_backend,
            "backend_used": "energy",
            "raw_last_subtitle_seconds": round(raw_last_sub_sec, 2),
            "recommended_offset_seconds": 0.0,
            "recommended_scale": 1.0,
            "drift_type": "none",
            "drift_seconds_at_end": 0.0,
            "has_mid_cut": False,
            "suspected_cuts": [],
            "confidence": 0.0,
            "needs_calibration": False,
            "auto_align_safe": not subtitle_exceeds_video_raw,
            "auto_align_unsafe_reason": skip_reasons[0] if skip_reasons else "",
            "auto_align_unsafe_reasons": skip_reasons,
            "scanned_seconds": round(effective_scan, 1),
            "cues_analyzed": len(in_window_cues),
        }

    fs_out = max(5, min(20, int(round(1.0 / max(0.05, float(step_seconds))))))
    used_backend = "energy"
    backend_warning = ""
    vad: Optional[List[float]] = None

    if norm_backend == "mlx":
        mlx_vad, mlx_err = _extract_speech_envelope_mlx_whisper(
            str(src),
            duration_seconds=vid_dur,
            scan_seconds=float(scan_seconds) if (scan_seconds and float(scan_seconds) > 0) else 0.0,
            fs_out=fs_out,
        )
        if mlx_vad is not None:
            vad = mlx_vad
            used_backend = "mlx"
        else:
            backend_warning = f"{mlx_err}; fell back to speech-band energy envelope"
            used_backend = "energy"

    if vad is None:
        vad = _extract_speech_envelope_ffmpeg(
            str(src),
            scan_seconds=float(scan_seconds) if (scan_seconds and float(scan_seconds) > 0) else 0.0,
            fs_out=fs_out,
        )
    if not vad:
        return {
            "status": "skipped",
            "reason": "failed to extract speech-band audio envelope via FFmpeg",
            "video": str(src),
            "subtitles": str(sub),
            "encoding": sub_encoding,
            "needs_utf8_conversion": needs_utf8,
            "backend_requested": norm_backend,
            "backend_used": used_backend,
            "backend_warning": backend_warning,
            "raw_last_subtitle_seconds": round(raw_last_sub_sec, 2),
            "recommended_offset_seconds": 0.0,
            "recommended_scale": 1.0,
            "drift_type": "none",
            "drift_seconds_at_end": 0.0,
            "has_mid_cut": False,
            "suspected_cuts": [],
            "confidence": 0.0,
            "needs_calibration": False,
            "auto_align_safe": not subtitle_exceeds_video_raw,
            "auto_align_unsafe_reason": "subtitle_exceeds_video_duration" if subtitle_exceeds_video_raw else "",
            "auto_align_unsafe_reasons": ["subtitle_exceeds_video_duration"] if subtitle_exceeds_video_raw else [],
        }

    n_bins = len(vad)
    effective_scan = n_bins / float(fs_out)
    audio_fft = _prepare_audio_fft(vad)
    if audio_fft is None:
        return {
            "status": "skipped",
            "reason": "degenerate audio energy envelope (silent audio track)",
            "video": str(src),
            "subtitles": str(sub),
            "encoding": sub_encoding,
            "needs_utf8_conversion": needs_utf8,
            "backend_requested": norm_backend,
            "backend_used": used_backend,
            "raw_last_subtitle_seconds": round(raw_last_sub_sec, 2),
            "recommended_offset_seconds": 0.0,
            "recommended_scale": 1.0,
            "drift_type": "none",
            "drift_seconds_at_end": 0.0,
            "has_mid_cut": False,
            "suspected_cuts": [],
            "confidence": 0.0,
            "needs_calibration": False,
            "auto_align_safe": not subtitle_exceeds_video_raw,
            "auto_align_unsafe_reason": "subtitle_exceeds_video_duration" if subtitle_exceeds_video_raw else "",
            "auto_align_unsafe_reasons": ["subtitle_exceeds_video_duration"] if subtitle_exceeds_video_raw else [],
            "scanned_seconds": round(effective_scan, 1),
            "cues_analyzed": len(in_window_cues),
        }

    max_lag_bins = max(1, int(round(float(max_offset_seconds) * fs_out)))
    last_cue_sec = max((c.end_ms / 1000.0 for c in in_window_cues), default=0.0)

    # 1. Baseline evaluation at scale=1.0
    sub_1x = _build_sub_activity_bins(in_window_cues, n_bins, fs_out=fs_out, scale=1.0)
    if sum(sub_1x) <= 0.0:
        return {
            "status": "skipped",
            "reason": "degenerate subtitle activity mask",
            "video": str(src),
            "subtitles": str(sub),
            "encoding": sub_encoding,
            "needs_utf8_conversion": needs_utf8,
            "backend_requested": norm_backend,
            "backend_used": used_backend,
            "raw_last_subtitle_seconds": round(raw_last_sub_sec, 2),
            "recommended_offset_seconds": 0.0,
            "recommended_scale": 1.0,
            "drift_type": "none",
            "drift_seconds_at_end": 0.0,
            "has_mid_cut": False,
            "suspected_cuts": [],
            "confidence": 0.0,
            "needs_calibration": False,
            "auto_align_safe": not subtitle_exceeds_video_raw,
            "auto_align_unsafe_reason": "subtitle_exceeds_video_duration" if subtitle_exceeds_video_raw else "",
            "auto_align_unsafe_reasons": ["subtitle_exceeds_video_duration"] if subtitle_exceeds_video_raw else [],
            "scanned_seconds": round(effective_scan, 1),
            "cues_analyzed": len(in_window_cues),
        }

    base_res = _xcorr_peak_with_precomputed_audio(audio_fft, sub_1x, max_lag_bins, fs_out=fs_out)
    best_scale = 1.0
    best_drift_type = "none"
    best_res = dict(base_res)

    # 2. Evaluate standard cinema/broadcast FPS scale ratios when span >= 300s
    if check_scale and last_cue_sec >= 300.0:
        for cand_scale, cand_label in _STANDARD_FPS_SCALES[1:]:
            end_drift = abs(last_cue_sec * (cand_scale - 1.0))
            if end_drift < 0.8:
                continue
            sub_cand = _build_sub_activity_bins(in_window_cues, n_bins, fs_out=fs_out, scale=cand_scale)
            if sum(sub_cand) <= 0.0:
                continue
            cand_res = _xcorr_peak_with_precomputed_audio(audio_fft, sub_cand, max_lag_bins, fs_out=fs_out)
            if (
                cand_res["peak_score"] > best_res["peak_score"]
                and cand_res["peak_score"] >= base_res["peak_score"] + 0.035
                and cand_res["peak_score"] >= base_res["peak_score"] * 1.15
                and cand_res["peak_z"] >= 6.0
            ):
                best_scale = cand_scale
                best_drift_type = cand_label
                best_res = dict(cand_res)

    raw_shift = float(best_res["shift_sec"])
    # Avoid injecting noisy +-0.1..0.4s constant lead/lag when pure FPS scaling already aligns cleanly
    if best_scale != 1.0 and abs(raw_shift) < 0.6:
        rec_offset = 0.0
    else:
        rec_offset = round(raw_shift, 2)

    drift_at_end = round(last_cue_sec * (best_scale - 1.0), 2)
    confidence = round(max(0.0, best_res["peak_score"] - best_res["median_score"]), 4)
    improvement = round(best_res["peak_score"] - base_res["zero_score"], 4)

    # 3. Windowed mid-episode cut / platform-censorship jump detection
    window_reports: List[Dict[str, Any]] = []
    suspected_cuts: List[Dict[str, Any]] = []
    valid_shifts: List[float] = []

    if check_mid_cuts and last_cue_sec >= max(360.0, float(window_seconds) * 1.5):
        aligned_sub = _build_sub_activity_bins(
            in_window_cues,
            n_bins,
            fs_out=fs_out,
            scale=best_scale,
            offset_seconds=rec_offset,
        )
        win_bins = max(60 * fs_out, int(round(float(window_seconds) * fs_out)))
        cut_lag_bins = max(1, int(round(float(max_cut_search_seconds) * fs_out)))
        prev_valid: Optional[Dict[str, Any]] = None

        for start_bin in range(0, min(n_bins, int(round(last_cue_sec * best_scale * fs_out))), win_bins):
            end_bin = min(n_bins, start_bin + win_bins)
            if end_bin - start_bin < 60 * fs_out:
                continue
            s_slice = aligned_sub[start_bin:end_bin]
            sub_cov = sum(s_slice) / float(len(s_slice))
            if sub_cov < 0.04:
                continue
            w_fft = _prepare_audio_fft(vad[start_bin:end_bin])
            if w_fft is None:
                continue
            w_res = _xcorr_peak_with_precomputed_audio(w_fft, s_slice, cut_lag_bins, fs_out=fs_out)
            is_confident = w_res["peak_z"] >= 4.2 and w_res["peak_score"] >= 0.14
            w_entry = {
                "start_sec": round(start_bin / float(fs_out), 1),
                "end_sec": round(end_bin / float(fs_out), 1),
                "start_hms": ms_to_timestamp(int(round((start_bin / float(fs_out)) * 1000))).split(",")[0],
                "end_hms": ms_to_timestamp(int(round((end_bin / float(fs_out)) * 1000))).split(",")[0],
                "residual_shift_sec": round(w_res["shift_sec"], 2),
                "peak_score": round(w_res["peak_score"], 3),
                "peak_z": round(w_res["peak_z"], 1),
                "sub_coverage": round(sub_cov, 2),
                "confident": is_confident,
            }
            window_reports.append(w_entry)
            if is_confident:
                valid_shifts.append(w_entry["residual_shift_sec"])
                if prev_valid is not None:
                    delta = round(w_entry["residual_shift_sec"] - prev_valid["residual_shift_sec"], 2)
                    if abs(delta) >= 1.5:
                        suspected_cuts.append(
                            {
                                "between_hms": f"{prev_valid['start_hms']}..{w_entry['end_hms']}",
                                "prev_shift_sec": prev_valid["residual_shift_sec"],
                                "curr_shift_sec": w_entry["residual_shift_sec"],
                                "jump_seconds": delta,
                            }
                        )
                prev_valid = w_entry

    has_mid_cut = len(suspected_cuts) > 0
    max_win_dev = 0.0
    if valid_shifts:
        med_ws = sorted(valid_shifts)[len(valid_shifts) // 2]
        max_win_dev = round(max(abs(s - med_ws) for s in valid_shifts), 2)

    scale_needs_cal = bool(abs(best_scale - 1.0) > 0.0004 and abs(drift_at_end) >= 0.8)
    offset_needs_cal = bool(
        abs(rec_offset) >= 0.8
        and confidence >= 0.08
        and best_res["peak_score"] >= 0.14
        and (improvement >= 0.04 or best_res["peak_z"] >= 5.0)
    )
    needs_calibration = bool(scale_needs_cal or offset_needs_cal or has_mid_cut)

    windowed_ran = bool(check_mid_cuts and last_cue_sec >= max(360.0, float(window_seconds) * 1.5))
    # Evaluate subtitle_exceeds_video AFTER best-scale projection so 23.976fps->25fps (0.95904)
    # subtitles that fit inside video duration after scaling are not falsely rejected.
    projected_last_sub_sec = raw_last_sub_sec * best_scale + rec_offset
    subtitle_exceeds_video = bool(vid_dur > 0.0 and projected_last_sub_sec > vid_dur + 30.0)
    unsafe_reasons: List[str] = []
    if subtitle_exceeds_video:
        unsafe_reasons.append("subtitle_exceeds_video_duration")
    min_valid_windows = max(2, math.ceil(len(window_reports) * 0.5)) if window_reports else 2
    if windowed_ran and len(valid_shifts) < min_valid_windows:
        unsafe_reasons.append("insufficient_valid_windows")
    if windowed_ran:
        seen_confident = False
        consec_failed_dialogue = 0
        for w_item in window_reports:
            if w_item.get("confident"):
                seen_confident = True
                consec_failed_dialogue = 0
            elif seen_confident and float(w_item.get("sub_coverage") or 0.0) >= 0.08:
                consec_failed_dialogue += 1
                if consec_failed_dialogue >= 2:
                    unsafe_reasons.append("uncorrelated_tail_or_large_cut")
                    break
    if (
        not windowed_ran
        and needs_calibration
        and float(best_res["peak_z"]) < 4.0
        and float(best_res["peak_score"]) < 0.65
    ):
        unsafe_reasons.append("low_peak_z_short_clip")
    if has_mid_cut:
        unsafe_reasons.append("has_mid_cut")
    auto_align_safe = len(unsafe_reasons) == 0

    result_dict: Dict[str, Any] = {
        "status": "ok",
        "video": str(src),
        "subtitles": str(sub),
        "video_fps": meta.get("fps"),
        "video_duration_seconds": round(vid_dur, 1),
        "raw_last_subtitle_seconds": round(raw_last_sub_sec, 2),
        "projected_last_subtitle_seconds": round(projected_last_sub_sec, 2),
        "encoding": sub_encoding,
        "needs_utf8_conversion": needs_utf8,
        "backend_requested": norm_backend,
        "backend_used": used_backend,
        "scanned_seconds": round(effective_scan, 1),
        "cues_analyzed": len(in_window_cues),
        "recommended_scale": round(best_scale, 6),
        "drift_type": best_drift_type,
        "drift_seconds_at_end": drift_at_end,
        "recommended_offset_seconds": rec_offset,
        "raw_residual_offset_seconds": round(raw_shift, 2),
        "baseline_1x_offset_seconds": round(float(base_res["shift_sec"]), 2),
        "baseline_1x_score": round(float(base_res["peak_score"]), 4),
        "zero_lag_score": round(float(base_res["zero_score"]), 4),
        "peak_score": round(float(best_res["peak_score"]), 4),
        "peak_z": round(float(best_res["peak_z"]), 1),
        "confidence": confidence,
        "improvement_over_zero": improvement,
        "valid_windows": len(valid_shifts),
        "max_window_deviation_seconds": max_win_dev,
        "has_mid_cut": has_mid_cut,
        "suspected_cuts": suspected_cuts,
        "windows": window_reports,
        "needs_calibration": needs_calibration,
        "auto_align_safe": auto_align_safe,
        "auto_align_unsafe_reason": unsafe_reasons[0] if unsafe_reasons else "",
        "auto_align_unsafe_reasons": unsafe_reasons,
    }
    if backend_warning:
        result_dict["backend_warning"] = backend_warning
    return result_dict


def _srt_ts_to_ms_local(raw: str) -> int:
    cleaned = str(raw or "").strip().replace(".", ",")
    hms, ms_part = cleaned.split(",", 1)
    hh, mm, ss = (int(x) for x in hms.split(":"))
    return ((hh * 60 + mm) * 60 + ss) * 1000 + int(ms_part[:3].ljust(3, "0"))


def calibrate_subtitles_piecewise(
    srt_path: str | Path,
    video_path: str | Path,
    *,
    output_path: Optional[str | Path] = None,
    window_reports: Optional[Sequence[Dict[str, Any]]] = None,
    base_scale: Optional[float] = None,
    base_offset_seconds: Optional[float] = None,
    backend: str = "auto",
    window_seconds: float = 240.0,
    max_offset_seconds: float = 15.0,
    max_cut_search_seconds: float = 60.0,
    jump_threshold_seconds: float = 1.5,
    backup_dir: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """Apply piecewise/segmented subtitle timestamp calibration using windowed envelope reports.

    Activates the cross-language speech-envelope `window_reports` computed by `detect_srt_audio_offset`
    so cut/edited editions (with mid-episode jumps) receive accurate per-segment offsets.
    """
    sub = Path(srt_path).expanduser().resolve()
    vid = Path(video_path).expanduser().resolve()
    if not sub.exists():
        raise FileNotFoundError(f"Subtitles not found: {srt_path}")
    out_p = Path(output_path).expanduser().resolve() if output_path else sub

    norm_backend = str(backend or "auto").strip().lower()
    if norm_backend == "whisper":
        raise ValueError(
            "Unsupported backend 'whisper' (not implemented). "
            "Use 'auto', 'energy', or 'mlx' for subtitle-sync calibration "
            "(valid ASR backends: mlx, local, mimo, firered)."
        )
    if norm_backend not in {"auto", "energy", "mlx"}:
        raise ValueError(
            f"Unsupported calibration backend: {backend!r} "
            "(expected auto|energy|mlx; valid ASR backends: mlx, local, mimo, firered)"
        )

    audit_report: Optional[Dict[str, Any]] = None
    used_backend = "energy"
    backend_warning = ""
    if window_reports is None:
        if not vid.exists():
            raise FileNotFoundError(f"Video not found: {video_path}")
        audit_report = detect_srt_audio_offset(
            str(vid),
            str(sub),
            window_seconds=window_seconds,
            max_offset_seconds=max_offset_seconds,
            max_cut_search_seconds=max_cut_search_seconds,
            check_scale=True,
            check_mid_cuts=True,
            backend=norm_backend,
        )
        windows = list(audit_report.get("windows") or [])
        eff_scale = float(base_scale) if base_scale is not None else float(audit_report.get("recommended_scale", 1.0))
        eff_base_offset = (
            float(base_offset_seconds)
            if base_offset_seconds is not None
            else float(audit_report.get("recommended_offset_seconds", 0.0))
        )
        used_backend = str(audit_report.get("backend_used") or "energy")
        backend_warning = str(audit_report.get("backend_warning") or "")
    else:
        windows = list(window_reports)
        eff_scale = float(base_scale) if base_scale is not None else 1.0
        eff_base_offset = float(base_offset_seconds) if base_offset_seconds is not None else 0.0
        if norm_backend == "mlx" and importlib.util.find_spec("mlx_whisper") is None:
            backend_warning = "mlx_whisper is not installed; applied precomputed window_reports"

    # Build piecewise segments by clustering adjacent confident windows with similar residual shift
    confident_wins = [w for w in windows if w.get("confident", True) and ("residual_shift_sec" in w or "offset_sec" in w)]
    if not confident_wins:
        confident_wins = [w for w in windows if ("residual_shift_sec" in w or "offset_sec" in w)]
    confident_wins.sort(key=lambda w: float(w.get("start_sec", 0.0)))

    clusters: List[List[Dict[str, Any]]] = []
    for w in confident_wins:
        shift_val = float(w.get("residual_shift_sec", w.get("offset_sec", 0.0)))
        if not clusters:
            clusters.append([w])
            continue
        prev_shifts = [float(x.get("residual_shift_sec", x.get("offset_sec", 0.0))) for x in clusters[-1]]
        prev_med = sorted(prev_shifts)[len(prev_shifts) // 2]
        if abs(shift_val - prev_med) >= float(jump_threshold_seconds):
            clusters.append([w])
        else:
            clusters[-1].append(w)

    segments: List[Dict[str, Any]] = []
    if not clusters:
        segments.append(
            {
                "segment_index": 1,
                "start_sec": 0.0,
                "end_sec": None,
                "residual_shift_sec": 0.0,
                "total_offset_sec": round(eff_base_offset, 3),
                "window_count": 0,
            }
        )
    else:
        raw_bounds: List[Tuple[float, float, float, int]] = []
        for idx, cl in enumerate(clusters):
            shifts = sorted(float(x.get("residual_shift_sec", x.get("offset_sec", 0.0))) for x in cl)
            med_shift = shifts[len(shifts) // 2]
            cl_start = float(cl[0].get("start_sec", 0.0))
            cl_end = float(cl[-1].get("end_sec", cl_start))
            raw_bounds.append((cl_start, cl_end, med_shift, len(cl)))

        for idx, (cl_start, cl_end, med_shift, w_cnt) in enumerate(raw_bounds):
            if idx == 0:
                seg_start = 0.0
            else:
                prev_end = raw_bounds[idx - 1][1]
                seg_start = round((prev_end + cl_start) / 2.0, 2) if cl_start > prev_end else round(cl_start, 2)
            if idx == len(raw_bounds) - 1:
                seg_end: Optional[float] = None
            else:
                next_start = raw_bounds[idx + 1][0]
                seg_end = round((cl_end + next_start) / 2.0, 2) if next_start > cl_end else round(next_start, 2)
            segments.append(
                {
                    "segment_index": idx + 1,
                    "start_sec": seg_start,
                    "end_sec": seg_end,
                    "residual_shift_sec": round(med_shift, 3),
                    "total_offset_sec": round(eff_base_offset + med_shift, 3),
                    "window_count": w_cnt,
                }
            )

    def _lookup_segment_offset(t_sec: float) -> float:
        t_ref = t_sec * eff_scale + eff_base_offset
        for seg in segments:
            s0 = float(seg["start_sec"])
            s1 = seg["end_sec"]
            if t_ref >= s0 and (s1 is None or t_ref < float(s1)):
                return float(seg["total_offset_sec"])
        return float(segments[-1]["total_offset_sec"])

    if backup_dir and out_p == sub:
        bdir = Path(backup_dir).expanduser().resolve()
        bdir.mkdir(parents=True, exist_ok=True)
        bfile = bdir / sub.name
        if not bfile.exists():
            shutil.copy2(sub, bfile)

    def _time_map_fn(old_sec: float) -> float:
        seg_offset = _lookup_segment_offset(old_sec)
        return max(0.0, old_sec * eff_scale + seg_offset)

    raw_text = read_subtitle_text(sub)
    is_ass = (
        sub.suffix.lower() in {".ass", ".ssa"}
        or ("[events]" in raw_text.lower() and not SRT_RANGE_RE.search(raw_text))
    )
    if is_ass:
        out_text, cues_transformed = transform_ass_timestamps(raw_text, time_map_fn=_time_map_fn)
    else:
        srt_res = transform_srt_timestamps(raw_text, time_map_fn=_time_map_fn)
        if isinstance(srt_res, tuple):
            out_text, cues_transformed = srt_res[0], int(srt_res[1])
        else:
            out_text = srt_res
            cues_transformed = len(SRT_RANGE_RE.findall(out_text))

    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(out_text, encoding="utf-8")

    payload: Dict[str, Any] = {
        "status": "ok",
        "input_path": str(sub),
        "output_path": str(out_p),
        "video_path": str(vid),
        "backend_requested": norm_backend,
        "backend_used": used_backend,
        "base_scale": round(eff_scale, 6),
        "base_offset_seconds": round(eff_base_offset, 3),
        "segment_count": len(segments),
        "segments": segments,
        "cues_transformed": cues_transformed,
    }
    if backend_warning:
        payload["backend_warning"] = backend_warning
    if audit_report is not None:
        payload["audit_has_mid_cut"] = bool(audit_report.get("has_mid_cut"))
        payload["audit_valid_windows"] = int(audit_report.get("valid_windows") or 0)
    return payload


_VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".flv", ".m4v", ".mpeg", ".mpg", ".webm"}
_SUB_EXTS = (".ass", ".ssa", ".srt", ".vtt")


def _natural_sort_key(text: str) -> List[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", str(text))]


def discover_video_subtitle_pairs(directory: str | Path) -> List[Tuple[Path, Path]]:
    """Auto-discover (video, subtitle) pairs inside a directory (naturally sorted) using fuzzy pairing."""
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"Directory not found: {directory}")
    videos = sorted(
        (p for p in root.iterdir() if p.is_file() and p.suffix.lower() in _VIDEO_EXTS),
        key=lambda p: _natural_sort_key(p.name),
    )
    if not videos:
        return []
    subs = sorted(
        (p for p in root.iterdir() if p.is_file() and p.suffix.lower() in _SUB_EXTS),
        key=lambda p: (_SUB_EXTS.index(p.suffix.lower()), _natural_sort_key(p.name)),
    )
    if not subs:
        return []
    paired = pair_subtitles_to_videos(videos, subs, extensions=_SUB_EXTS)
    pairs: List[Tuple[Path, Path]] = []
    for vp in videos:
        matched = paired.get(str(vp))
        if matched is not None and Path(matched).is_file():
            pairs.append((vp, Path(matched).resolve()))
    return pairs


def audit_subtitle_sync_batch(
    pairs: Sequence[Tuple[str | Path, str | Path]],
    *,
    scan_seconds: float = 0.0,
    max_offset_seconds: float = 15.0,
    max_workers: int = 4,
    compact: bool = False,
    backend: str = "auto",
) -> Dict[str, Any]:
    """Run parallel full-episode speech-band sync audits across one or more (video, subtitle) pairs."""
    norm_pairs = [(Path(v).expanduser().resolve(), Path(s).expanduser().resolve()) for v, s in pairs]
    if not norm_pairs:
        return {"status": "ok", "count": 0, "needs_calibration_count": 0, "has_mid_cut_count": 0, "needs_utf8_count": 0, "items": []}

    results: List[Optional[Dict[str, Any]]] = [None] * len(norm_pairs)
    workers = max(1, min(int(max_workers or 4), len(norm_pairs)))

    def _run_one(idx: int, vp: Path, sp: Path) -> Tuple[int, Dict[str, Any]]:
        try:
            res = detect_srt_audio_offset(
                str(vp),
                str(sp),
                scan_seconds=scan_seconds,
                max_offset_seconds=max_offset_seconds,
                backend=backend,
            )
        except Exception as exc:
            res = {
                "status": "error",
                "video": str(vp),
                "subtitles": str(sp),
                "message": str(exc),
                "needs_calibration": False,
                "has_mid_cut": False,
                "needs_utf8_conversion": False,
            }
        if compact and "windows" in res:
            res = {k: v for k, v in res.items() if k != "windows"}
        return idx, res

    if workers == 1:
        for idx, (vp, sp) in enumerate(norm_pairs):
            _, r = _run_one(idx, vp, sp)
            results[idx] = r
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_run_one, idx, vp, sp) for idx, (vp, sp) in enumerate(norm_pairs)]
            for fut in as_completed(futs):
                idx, r = fut.result()
                results[idx] = r

    items = [r for r in results if r is not None]
    needs_cal = sum(1 for r in items if r.get("needs_calibration"))
    has_cut = sum(1 for r in items if r.get("has_mid_cut"))
    needs_utf8 = sum(1 for r in items if r.get("needs_utf8_conversion"))
    return {
        "status": "ok",
        "count": len(items),
        "needs_calibration_count": needs_cal,
        "has_mid_cut_count": has_cut,
        "needs_utf8_count": needs_utf8,
        "items": items,
    }


def batch_extract_recheck_sheets(
    video_path: str,
    windows: Sequence[Dict[str, Any]],
    output_dir: str,
    *,
    subtitles_path: str = "",
    cols: int = 2,
    rows: int = 6,
    tile_width: int = 640,
    image_format: str = "jpg",
    jpeg_quality: int = 4,
    max_workers: int = 0,
) -> Dict[str, Any]:
    """Extract micro-window contact sheets for multiple mismatched clip windows in one CLI call."""
    out_root = Path(output_dir).expanduser().resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    if not windows:
        return {
            "output_dir": str(out_root),
            "window_count": 0,
            "total_sheet_count": 0,
            "windows": [],
        }

    default_src = str(Path(video_path).expanduser().resolve())
    meta_cache: Dict[str, Dict[str, Any]] = {default_src: probe_video(default_src)}
    for win in windows:
        raw_vid = win.get("video")
        if raw_vid:
            win_src = str(Path(str(raw_vid)).expanduser().resolve())
            if win_src not in meta_cache:
                meta_cache[win_src] = probe_video(win_src)

    cues: Optional[List[Any]] = None
    cue_video_ids: set[int] = set()
    header_name_to_vid: Dict[str, int] = {}
    header_name_lower_to_vid: Dict[str, int] = {}
    header_stem_lower_to_vid: Dict[str, int] = {}
    if subtitles_path and Path(subtitles_path).expanduser().exists():
        sub_text_raw = read_subtitle_text(Path(subtitles_path).expanduser().resolve())
        cues = build_subtitle_index(sub_text_raw, list(meta_cache.keys()))
        for line in sub_text_raw.splitlines():
            hdr_match = VIDEO_HEADER_RE.match(line.strip())
            if hdr_match:
                hdr_vid = int(hdr_match.group("video_id"))
                cue_video_ids.add(hdr_vid)
                hdr_name = str(hdr_match.group("video_name") or "").strip()
                if hdr_name:
                    hdr_base = os.path.basename(hdr_name)
                    header_name_to_vid.setdefault(hdr_base, hdr_vid)
                    header_name_lower_to_vid.setdefault(hdr_base.lower(), hdr_vid)
                    header_stem_lower_to_vid.setdefault(Path(hdr_base).stem.lower(), hdr_vid)
        for c in cues:
            c_vid = getattr(c, "video_id", None)
            if c_vid is not None:
                c_vid_int = int(c_vid)
                cue_video_ids.add(c_vid_int)
                c_vname = str(getattr(c, "video_name", "") or "").strip()
                if c_vname:
                    c_base = os.path.basename(c_vname)
                    header_name_to_vid.setdefault(c_base, c_vid_int)
                    header_name_lower_to_vid.setdefault(c_base.lower(), c_vid_int)
                    header_stem_lower_to_vid.setdefault(Path(c_base).stem.lower(), c_vid_int)

    win_parallel = min(4, max(1, len(windows)))
    total_budget = int(max_workers) if (max_workers and int(max_workers) > 0) else min(8, max(2, os.cpu_count() or 4))
    sub_workers = max(1, total_budget // win_parallel)

    def _parse_window_seconds(val: Any, default: Optional[float] = None) -> Optional[float]:
        if val is None or val == "":
            return default
        if isinstance(val, (int, float)):
            fval = float(val)
            if not math.isfinite(fval) or fval < 0:
                raise ValueError(f"Invalid window time value: {val!r}")
            return fval
        sval = str(val).strip()
        if not sval:
            return default
        return _flexible_time_to_ms(sval) / 1000.0

    def _run_window(task: Tuple[int, Dict[str, Any]]) -> Dict[str, Any]:
        idx, win = task
        raw_name = str(win.get("name") or f"win_{idx:02d}").strip()
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name).strip("_") or f"win_{idx:02d}"
        win_video = str(Path(str(win.get("video") or default_src)).expanduser().resolve())
        raw_start = win.get("start") if win.get("start") is not None else win.get("start_sec")
        raw_end = win.get("end") if win.get("end") is not None else win.get("end_sec")
        start_sec_opt = _parse_window_seconds(raw_start, default=0.0)
        start_sec = float(start_sec_opt if start_sec_opt is not None else 0.0)
        end_sec = _parse_window_seconds(raw_end, default=None)
        interval_sec = float(win.get("interval", 1.5))
        win_dir = out_root / safe_name

        win_video_id: Optional[int] = None
        win_cues: Optional[Sequence[Any]] = cues
        if cues is not None and len(cue_video_ids) > 1:
            raw_win_vid = win.get("video_id")
            if raw_win_vid is not None:
                try:
                    parsed_vid = int(raw_win_vid)
                    if parsed_vid >= 1:
                        win_video_id = parsed_vid
                except (TypeError, ValueError):
                    win_video_id = None
            if win_video_id is None:
                win_base = os.path.basename(win_video)
                win_video_id = (
                    header_name_to_vid.get(win_base)
                    or header_name_lower_to_vid.get(win_base.lower())
                    or header_stem_lower_to_vid.get(Path(win_base).stem.lower())
                )
            if win_video_id is None:
                win_cues = []

        sheets = extract_contact_sheets(
            win_video,
            str(win_dir),
            interval_seconds=interval_sec,
            start_seconds=start_sec,
            end_seconds=end_sec,
            cols=int(win.get("cols", cols)),
            rows=int(win.get("rows", rows)),
            subtitles_path=subtitles_path,
            tile_width=tile_width,
            image_format=image_format,
            jpeg_quality=jpeg_quality,
            max_workers=sub_workers,
            meta=meta_cache[win_video],
            subtitle_cues=win_cues,
            video_id=win_video_id,
        )
        return {
            "name": safe_name,
            "clip_ids": win.get("clip_ids") or [],
            "start": start_sec,
            "end": end_sec,
            "interval": interval_sec,
            "output_dir": str(win_dir),
            "sheet_count": len(sheets),
            "sheets": [s["sheet_path"] for s in sheets],
        }

    indexed_windows = list(enumerate(windows, start=1))
    if win_parallel == 1:
        results = [_run_window(t) for t in indexed_windows]
    else:
        with ThreadPoolExecutor(max_workers=win_parallel) as pool:
            results = list(pool.map(_run_window, indexed_windows))

    total_sheets = sum(int(r["sheet_count"]) for r in results)
    return {
        "output_dir": str(out_root),
        "window_count": len(results),
        "total_sheet_count": total_sheets,
        "windows": results,
    }


_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def compress_images_dir(
    input_dir: str,
    output_dir: str,
    *,
    max_width: int = 1280,
    jpeg_quality: int = 4,
    max_workers: int = 0,
    skip_existing: bool = False,
) -> Dict[str, Any]:
    """Batch-compress PNG/JPG images to compact <=max_width JPEGs via pure FFmpeg (zero Pillow dependency)."""
    in_root = Path(input_dir).expanduser().resolve()
    if not in_root.exists():
        raise FileNotFoundError(f"Input image directory not found: {input_dir}")
    out_root = Path(output_dir).expanduser().resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    q = max(2, min(15, int(jpeg_quality)))
    max_w = max(160, int(round(int(max_width) / 2)) * 2)
    src_files = sorted(
        p for p in in_root.iterdir() if p.is_file() and p.suffix.lower() in _IMAGE_SUFFIXES
    )
    if not src_files:
        return {
            "input_dir": str(in_root),
            "output_dir": str(out_root),
            "count": 0,
            "reused_count": 0,
            "total_input_bytes": 0,
            "total_output_bytes": 0,
            "files": [],
        }

    def _convert_one(src_path: Path) -> Dict[str, Any]:
        out_path = out_root / f"{src_path.stem}.jpg"
        in_bytes = src_path.stat().st_size
        reused = False
        if skip_existing and out_path.exists() and out_path.stat().st_size > 0:
            reused = True
        else:
            vf = f"scale='min({max_w},iw)':-2"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(src_path),
                    "-frames:v",
                    "1",
                    "-vf",
                    vf,
                    "-c:v",
                    "mjpeg",
                    "-q:v",
                    str(q),
                    str(out_path),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=True,
                timeout=120,
            )
        out_bytes = out_path.stat().st_size if out_path.exists() else 0
        return {
            "source": str(src_path),
            "output": str(out_path),
            "input_bytes": in_bytes,
            "output_bytes": out_bytes,
            "reused": reused,
        }

    workers = _resolve_extract_workers(len(src_files), max_workers)
    if workers == 1:
        records = [_convert_one(p) for p in src_files]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            records = list(pool.map(_convert_one, src_files))

    return {
        "input_dir": str(in_root),
        "output_dir": str(out_root),
        "count": len(records),
        "reused_count": sum(1 for r in records if r["reused"]),
        "total_input_bytes": sum(r["input_bytes"] for r in records),
        "total_output_bytes": sum(r["output_bytes"] for r in records),
        "files": [r["output"] for r in records],
    }


def _dedupe_sorted_timestamps(timestamps: Sequence[float], min_gap: float = 0.45) -> List[float]:
    deduped: List[float] = []
    for ts in sorted(round(max(0.0, float(t)), 2) for t in timestamps):
        if not deduped or (ts - deduped[-1]) >= min_gap:
            deduped.append(ts)
    return deduped


_CREDITS_SUBTITLE_RE = re.compile(
    r"(?:选角|导演|制片|监制|编剧|出品|总策划|摄影|剪辑|配乐|字幕组|压制|"
    r"Casting|Credits|Directed\s+by|Written\s+by|Executive\s+Producer|Produced\s+by|Starring|Music\s+by)",
    re.IGNORECASE,
)


def extract_boundary_prep_sheets(
    video_path: str,
    output_dir: str,
    *,
    subtitles_path: str = "",
    scene_cuts_seconds: Optional[Sequence[float]] = None,
    step_seconds: float = 4.0,
    fine_pad_seconds: float = 3.0,
    cols: int = 2,
    rows: int = 6,
    tile_width: int = 640,
    image_format: str = "jpg",
    jpeg_quality: int = 4,
    max_workers: int = 0,
    video_id: Optional[int] = None,
) -> Dict[str, Any]:
    """One-pass smart intro/outro/mid-OP boundary contact-sheet sampler combining subtitle bounds + scene cuts."""
    meta = probe_video(video_path)
    duration = float(meta["duration_seconds"])
    out_root = Path(output_dir).expanduser().resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    cues: List[Any] = []
    cues_sorted: List[Any] = []
    first_sub_sec: Optional[float] = None
    last_sub_sec: Optional[float] = None
    outro_gap_detected = False
    effective_last_dialogue_sec: Optional[float] = None
    credits_filtered_count = 0
    if subtitles_path and Path(subtitles_path).expanduser().exists():
        cues = build_subtitle_index(read_subtitle_text(Path(subtitles_path).expanduser().resolve()), [video_path])
        if video_id is not None:
            filtered_cues = [c for c in cues if getattr(c, "video_id", None) == video_id]
            if filtered_cues or any(getattr(c, "video_id", None) is not None for c in cues):
                cues = filtered_cues
        if cues:
            cues_sorted = sorted(cues, key=lambda c: (c.start_ms, c.end_ms))
            first_sub_sec = cues_sorted[0].start_ms / 1000.0
            last_sub_sec = max(int(c.end_ms) for c in cues_sorted) / 1000.0

            # U-07: Filter out trailing credits/cast subtitle entries within final 180s before computing last_dialogue_seconds
            tail_cutoff_sec = max(0.0, last_sub_sec - 180.0)
            dialogue_cues: List[Any] = []
            for c in cues_sorted:
                if (c.start_ms / 1000.0) >= tail_cutoff_sec and _CREDITS_SUBTITLE_RE.search(str(c.text or "")):
                    credits_filtered_count += 1
                    continue
                dialogue_cues.append(c)
            if not dialogue_cues:
                dialogue_cues = list(cues_sorted)
                credits_filtered_count = 0

            prefix_max_end_ms: List[int] = []
            running_max = 0
            for c in dialogue_cues:
                running_max = max(running_max, int(c.end_ms))
                prefix_max_end_ms.append(running_max)
            dialogue_last_sec = prefix_max_end_ms[-1] / 1000.0
            effective_last_dialogue_sec = dialogue_last_sec
            for i in range(len(dialogue_cues) - 2, -1, -1):
                trailing_span = dialogue_last_sec - (dialogue_cues[i + 1].start_ms / 1000.0)
                if trailing_span > 180.0:
                    break
                gap_sec = (dialogue_cues[i + 1].start_ms - prefix_max_end_ms[i]) / 1000.0
                if gap_sec >= 45.0:
                    outro_gap_detected = True
                    effective_last_dialogue_sec = prefix_max_end_ms[i] / 1000.0
                    break

    subtitles_exceed_video = bool(last_sub_sec is not None and duration > 0.0 and last_sub_sec > duration)
    if duration <= 300.0:
        intro_end = min(duration, max(2.0, round(duration * 0.35, 2)))
        tail_floor = max(intro_end, duration - min(150.0, duration * 0.50)) if subtitles_exceed_video else round(duration * 0.65, 2)
        outro_start = max(intro_end, tail_floor)
        base_step = min(step_seconds, max(1.0, round(duration / 12.0, 2)))
    else:
        intro_candidate = (first_sub_sec + 60.0) if first_sub_sec is not None else 240.0
        intro_end = min(duration, max(120.0, min(300.0, intro_candidate)))
        ref_last = effective_last_dialogue_sec if effective_last_dialogue_sec is not None else last_sub_sec
        outro_candidate = (ref_last - 30.0) if ref_last is not None else (duration - 210.0)
        # U-07: Expand tail inspection window from 60s to 150s when subtitles exceed video duration
        tail_min_window = 150.0 if subtitles_exceed_video else 60.0
        outro_start = max(intro_end, min(duration - tail_min_window, max(duration - 240.0, outro_candidate)))
        base_step = max(2.0, float(step_seconds))

    if outro_gap_detected and effective_last_dialogue_sec is not None:
        outro_start = max(intro_end, max(duration - 420.0, effective_last_dialogue_sec - 15.0))
    elif credits_filtered_count > 0 and effective_last_dialogue_sec is not None and effective_last_dialogue_sec < duration:
        outro_start = min(outro_start, max(intro_end, effective_last_dialogue_sec - 15.0))

    cuts = [float(c) for c in (scene_cuts_seconds or []) if 0.0 <= float(c) <= duration]

    # U-07: Scan opening min(900s, dur * 0.30) for >= 25s dialogue-free cold-open mid-episode OP gaps
    mid_op_windows: List[Dict[str, Any]] = []
    if cues_sorted and duration > 60.0 and first_sub_sec is not None:
        mid_op_scan_limit = min(900.0, duration * 0.30)
        running_end_ms = int(cues_sorted[0].end_ms)
        candidate_mid_ops: List[Dict[str, Any]] = []
        for idx in range(len(cues_sorted) - 1):
            running_end_ms = max(running_end_ms, int(cues_sorted[idx].end_ms))
            gap_start = running_end_ms / 1000.0
            gap_end = cues_sorted[idx + 1].start_ms / 1000.0
            if gap_start >= mid_op_scan_limit:
                break
            if gap_start < max(10.0, first_sub_sec):
                continue
            gap_end_clamped = min(gap_end, min(duration, mid_op_scan_limit + 180.0))
            gap_dur = gap_end_clamped - gap_start
            if gap_dur < 25.0 or gap_dur > 240.0:
                continue
            gap_cuts = [c for c in cuts if gap_start <= c <= gap_end_clamped]
            dense_cuts = bool(len(gap_cuts) >= 3 or (len(gap_cuts) / max(1.0, gap_dur / 60.0)) >= 4.0)
            # Trigger on dense scene cuts OR any significant >= 25s dialogue-free gap after cold-open dialogue
            win_lo = max(0.0, round(gap_start - 5.0, 2))
            win_hi = min(duration, round(gap_end_clamped + 5.0, 2))
            candidate_mid_ops.append(
                {
                    "start": round(gap_start, 2),
                    "end": round(gap_end_clamped, 2),
                    "duration_seconds": round(gap_dur, 2),
                    "scene_cut_count": len(gap_cuts),
                    "dense_cuts": dense_cuts,
                    "extract_start": win_lo,
                    "extract_end": win_hi,
                }
            )
        if candidate_mid_ops:
            dense_only = [w for w in candidate_mid_ops if w["dense_cuts"]]
            chosen_ops = dense_only if dense_only else candidate_mid_ops
            chosen_ops.sort(key=lambda w: (-w["scene_cut_count"], -w["duration_seconds"]))
            mid_op_windows = sorted(chosen_ops[:3], key=lambda w: w["start"])

    def _build_region_ts(lo: float, hi: float, *, step_override: Optional[float] = None) -> List[float]:
        step = float(step_override) if (step_override is not None and step_override > 0) else base_step
        pts: List[float] = []
        cur = lo
        while cur <= hi + 1e-6:
            pts.append(round(cur, 2))
            cur += step
        if hi - lo > 0.5:
            pts.append(round(hi, 2))
        # Add 1s fine ticks around scene cuts inside the region (cap at 12 cuts to avoid sheet explosion)
        region_cuts = [c for c in cuts if lo <= c <= hi]
        if len(region_cuts) > 12:
            stride = max(1, len(region_cuts) // 12)
            region_cuts = region_cuts[::stride][:12]
        pad_n = max(1, int(round(fine_pad_seconds)))
        for cut_sec in region_cuts:
            for offset in range(-pad_n, pad_n + 1):
                t = cut_sec + offset
                if lo <= t <= hi:
                    pts.append(round(t, 2))
        return _dedupe_sorted_timestamps(pts, min_gap=0.45)

    outro_step = max(base_step, (duration - outro_start) / 48.0) if (duration - outro_start) > 180.0 else base_step
    intro_ts = _build_region_ts(0.0, intro_end)
    outro_ts = _build_region_ts(outro_start, max(outro_start, duration - 0.2), step_override=outro_step)

    mid_op_ts: List[float] = []
    if mid_op_windows:
        raw_mid_pts: List[float] = []
        for win in mid_op_windows:
            raw_mid_pts.extend(_build_region_ts(win["extract_start"], win["extract_end"]))
        mid_op_ts = _dedupe_sorted_timestamps(raw_mid_pts, min_gap=0.45)

    region_workers = 3 if mid_op_ts else 2
    sub_workers = max(1, (int(max_workers or 0) or min(8, os.cpu_count() or 4)) // region_workers)
    mid_op_sheets: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=region_workers) as region_pool:
        intro_fut = region_pool.submit(
            extract_contact_sheets,
            video_path,
            str(out_root / "intro"),
            timestamps=intro_ts,
            cols=cols,
            rows=rows,
            subtitles_path=subtitles_path,
            tile_width=tile_width,
            image_format=image_format,
            jpeg_quality=jpeg_quality,
            max_workers=sub_workers,
            meta=meta,
            subtitle_cues=cues,
            video_id=video_id,
        )
        outro_fut = region_pool.submit(
            extract_contact_sheets,
            video_path,
            str(out_root / "outro"),
            timestamps=outro_ts,
            cols=cols,
            rows=rows,
            subtitles_path=subtitles_path,
            tile_width=tile_width,
            image_format=image_format,
            jpeg_quality=jpeg_quality,
            max_workers=sub_workers,
            meta=meta,
            subtitle_cues=cues,
            video_id=video_id,
        )
        mid_op_fut = (
            region_pool.submit(
                extract_contact_sheets,
                video_path,
                str(out_root / "mid_op"),
                timestamps=mid_op_ts,
                cols=cols,
                rows=rows,
                subtitles_path=subtitles_path,
                tile_width=tile_width,
                image_format=image_format,
                jpeg_quality=jpeg_quality,
                max_workers=sub_workers,
                meta=meta,
                subtitle_cues=cues,
                video_id=video_id,
            )
            if mid_op_ts
            else None
        )
        intro_sheets = intro_fut.result()
        outro_sheets = outro_fut.result()
        if mid_op_fut is not None:
            mid_op_sheets = mid_op_fut.result()

    mid_op_sheet_paths = [s["sheet_path"] for s in mid_op_sheets]
    return {
        "output_dir": str(out_root),
        "duration_seconds": duration,
        "first_subtitle_seconds": round(first_sub_sec, 2) if first_sub_sec is not None else None,
        "last_subtitle_seconds": round(last_sub_sec, 2) if last_sub_sec is not None else None,
        "subtitles_exceed_video": subtitles_exceed_video,
        "credits_filtered_count": credits_filtered_count,
        "outro_gap_detected": outro_gap_detected,
        "last_dialogue_seconds": round(effective_last_dialogue_sec, 2) if effective_last_dialogue_sec is not None else None,
        "mid_op_windows": mid_op_windows,
        "mid_op_sheets": mid_op_sheet_paths,
        "intro": {
            "start": 0.0,
            "end": round(intro_end, 2),
            "frame_count": len(intro_ts),
            "sheet_count": len(intro_sheets),
            "sheets": [s["sheet_path"] for s in intro_sheets],
        },
        "outro": {
            "start": round(outro_start, 2),
            "end": round(duration, 2),
            "frame_count": len(outro_ts),
            "sheet_count": len(outro_sheets),
            "sheets": [s["sheet_path"] for s in outro_sheets],
        },
    }


def _extract_subtitle_interval_sec(entry: Any) -> Optional[Tuple[float, float]]:
    """Normalize a subtitle cue/dict/tuple into (start_sec, end_sec)."""
    if hasattr(entry, "start_ms") and hasattr(entry, "end_ms"):
        s_sec = float(entry.start_ms) / 1000.0
        e_sec = float(entry.end_ms) / 1000.0
        return (s_sec, e_sec) if e_sec > s_sec else None
    if isinstance(entry, dict):
        if "start_ms" in entry and "end_ms" in entry:
            s_sec = float(entry["start_ms"]) / 1000.0
            e_sec = float(entry["end_ms"]) / 1000.0
            return (s_sec, e_sec) if e_sec > s_sec else None
        if "start_sec" in entry and "end_sec" in entry:
            s_sec = float(entry["start_sec"])
            e_sec = float(entry["end_sec"])
            return (s_sec, e_sec) if e_sec > s_sec else None
        if "start" in entry and "end" in entry:
            s_sec = float(entry["start"])
            e_sec = float(entry["end"])
            return (s_sec, e_sec) if e_sec > s_sec else None
        return None
    if isinstance(entry, (tuple, list)) and len(entry) >= 2:
        s_sec = float(entry[0])
        e_sec = float(entry[1])
        return (s_sec, e_sec) if e_sec > s_sec else None
    return None


def build_broll_catalog(
    video_paths: Sequence[str | Path],
    subtitle_entries_by_vid: Dict[Any, Sequence[Any]],
    scene_cuts_by_vid: Optional[Dict[Any, Sequence[float]]] = None,
    *,
    min_duration_sec: float = 3.0,
    video_durations_by_vid: Optional[Dict[Any, float]] = None,
) -> Dict[str, Any]:
    """Build a catalog of dialogue-free (>= min_duration_sec) cut-bounded B-roll segments per video_id."""
    min_dur = max(0.5, float(min_duration_sec))
    sub_map = subtitle_entries_by_vid or {}
    cuts_map = scene_cuts_by_vid or {}
    dur_map = video_durations_by_vid or {}

    all_segments: List[Dict[str, Any]] = []
    by_video: Dict[str, List[Dict[str, Any]]] = {}
    video_summaries: List[Dict[str, Any]] = []

    for vid, vp in enumerate(video_paths, start=1):
        v_path = Path(vp)
        v_name = v_path.name

        raw_subs = sub_map.get(vid) if vid in sub_map else sub_map.get(str(vid), ())
        raw_cuts = cuts_map.get(vid) if vid in cuts_map else cuts_map.get(str(vid), ())

        sub_intervals: List[Tuple[float, float]] = []
        for entry in raw_subs or ():
            iv = _extract_subtitle_interval_sec(entry)
            if iv is not None and iv[1] > 0.0:
                sub_intervals.append((max(0.0, iv[0]), max(0.0, iv[1])))
        sub_intervals.sort(key=lambda x: (x[0], x[1]))

        merged_subs: List[Tuple[float, float]] = []
        for s_sec, e_sec in sub_intervals:
            if not merged_subs or s_sec > merged_subs[-1][1]:
                merged_subs.append((s_sec, e_sec))
            else:
                merged_subs[-1] = (merged_subs[-1][0], max(merged_subs[-1][1], e_sec))

        sorted_cuts = sorted({max(0.0, float(c)) for c in (raw_cuts or ())})

        vid_dur = 0.0
        if vid in dur_map:
            vid_dur = float(dur_map[vid])
        elif str(vid) in dur_map:
            vid_dur = float(dur_map[str(vid)])
        elif v_path.expanduser().exists():
            try:
                vid_dur = float(probe_video(str(v_path.expanduser().resolve())).get("duration_seconds") or 0.0)
            except Exception:
                vid_dur = 0.0
        if vid_dur <= 0.0:
            max_sub = max((e for _, e in merged_subs), default=0.0)
            max_cut = sorted_cuts[-1] if sorted_cuts else 0.0
            vid_dur = max(max_sub, max_cut)

        # Compute dialogue-free intervals as complement of merged_subs inside [0, vid_dur]
        free_intervals: List[Tuple[float, float]] = []
        cursor = 0.0
        for s_sec, e_sec in merged_subs:
            if vid_dur > 0.0 and s_sec > vid_dur:
                break
            if s_sec > cursor:
                free_intervals.append((cursor, min(s_sec, vid_dur) if vid_dur > 0.0 else s_sec))
            cursor = max(cursor, e_sec)
        if vid_dur > cursor:
            free_intervals.append((cursor, vid_dur))

        vid_segments: List[Dict[str, Any]] = []
        for gap_s, gap_e in free_intervals:
            if gap_e - gap_s < min_dur:
                continue
            inner_cuts = [c for c in sorted_cuts if (gap_s + 0.05) < c < (gap_e - 0.05)]
            bounds = [gap_s, *inner_cuts, gap_e]
            for seg_s, seg_e in zip(bounds, bounds[1:]):
                seg_dur = seg_e - seg_s
                if seg_dur < min_dur:
                    continue
                s_ms = int(round(seg_s * 1000))
                e_ms = int(round(seg_e * 1000))
                seg_obj = {
                    "video_id": vid,
                    "video_name": v_name,
                    "start_sec": round(seg_s, 3),
                    "end_sec": round(seg_e, 3),
                    "duration_sec": round(seg_dur, 3),
                    "timestamp": f"{ms_to_timestamp(s_ms)}-{ms_to_timestamp(e_ms)}",
                }
                vid_segments.append(seg_obj)
                all_segments.append(seg_obj)

        by_video[str(vid)] = vid_segments
        video_summaries.append(
            {
                "video_id": vid,
                "video_name": v_name,
                "video_path": str(vp),
                "duration_seconds": round(vid_dur, 3),
                "segment_count": len(vid_segments),
                "total_broll_sec": round(sum(s["duration_sec"] for s in vid_segments), 2),
            }
        )

    return {
        "min_duration_sec": min_dur,
        "total_segments": len(all_segments),
        "by_video": by_video,
        "segments": all_segments,
        "videos": video_summaries,
    }


def _escape_ffmpeg_filter_path(path: str) -> str:
    return path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "'\\''")


def _ms_to_ass_timestamp(ms: int) -> str:
    cs_total = max(0, int(round(ms / 10.0)))
    h = cs_total // 360000
    m = (cs_total // 6000) % 60
    s = (cs_total // 100) % 60
    cs = cs_total % 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


_SILENCE_RE = re.compile(r"silence_(start|end):\s*([0-9]+(?:\.[0-9]+)?)")
_FFMPEG_TIME_RE = re.compile(r"time=(\d{2}):(\d{2}):(\d{2}(?:\.\d+)?)")
_FFMPEG_DUR_RE = re.compile(r"Duration:\s*(\d{2}):(\d{2}):(\d{2}(?:\.\d+)?)")
_STRONG_PUNCT_RE = re.compile(r"[。！？；.!?;]")
_SOFT_PUNCT_RE = re.compile(r"[，、：,:]")


def _analyze_tts_audio_details(
    audio_path: str | Path,
    *,
    atempo_rate: float = 1.0,
    noise_db: str = "-35dB",
    min_duration: float = 0.12,
) -> Tuple[float, float, List[Tuple[int, int]]]:
    """Compute (effective_post_atempo_dur, raw_pre_atempo_dur, silence_intervals_ms) in a single FFmpeg pass."""
    atempo_chain = build_atempo_filter_chain(atempo_rate)
    af_parts = [p for p in (atempo_chain, f"silencedetect=noise={noise_db}:d={min_duration:.2f}") if p]
    af_expr = ",".join(af_parts)
    proc = subprocess.run(
        [
            "ffmpeg",
            "-i",
            str(audio_path),
            "-af",
            af_expr,
            "-f",
            "null",
            "-",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    stderr_text = proc.stderr or ""
    if proc.returncode != 0:
        raise RuntimeError(
            f"FFmpeg failed analyzing TTS audio ({audio_path}, exit={proc.returncode}): "
            f"{stderr_text[-400:].strip()}"
        )

    silences: List[Tuple[int, int]] = []
    cur_start: Optional[int] = None
    for kind, raw_val in _SILENCE_RE.findall(stderr_text):
        ms = max(0, int(round(float(raw_val) * 1000)))
        if kind == "start":
            cur_start = ms
        elif kind == "end" and cur_start is not None:
            if ms > cur_start:
                silences.append((cur_start, ms))
            cur_start = None

    raw_dur = 0.0
    dur_match = _FFMPEG_DUR_RE.search(stderr_text)
    if dur_match:
        hh, mm, ss = dur_match.groups()
        raw_dur = int(hh) * 3600 + int(mm) * 60 + float(ss)

    eff_dur = 0.0
    time_matches = _FFMPEG_TIME_RE.findall(stderr_text)
    if time_matches:
        hh, mm, ss = time_matches[-1]
        eff_dur = int(hh) * 3600 + int(mm) * 60 + float(ss)
    if eff_dur <= 0.0 and raw_dur > 0.0:
        eff_dur = raw_dur / max(0.1, float(atempo_rate))
    if eff_dur <= 0.0:
        probed_raw = probe_media_duration(audio_path)
        if raw_dur <= 0.0:
            raw_dur = probed_raw
        eff_dur = probed_raw / max(0.1, float(atempo_rate))
    if raw_dur <= 0.0:
        raw_dur = eff_dur * max(0.1, float(atempo_rate))
    return max(0.2, eff_dur), max(0.2, raw_dur), silences


def _analyze_tts_audio(
    audio_path: str | Path,
    *,
    atempo_rate: float = 1.0,
    noise_db: str = "-35dB",
    min_duration: float = 0.12,
) -> Tuple[float, List[Tuple[int, int]]]:
    """Compute effective post-atempo duration and silence intervals in a single FFmpeg pass."""
    eff_dur, _raw_dur, silences = _analyze_tts_audio_details(
        audio_path,
        atempo_rate=atempo_rate,
        noise_db=noise_db,
        min_duration=min_duration,
    )
    return eff_dur, silences


def _chunk_speech_weight(chunk: str, *, is_last: bool = False) -> float:
    """Estimate relative speaking time weight of a subtitle chunk including punctuation pauses."""
    plain = chunk.replace("\\N", "").strip()
    if not plain:
        return 1.0
    # Trailing punctuation on the last chunk does not add an internal pause before another chunk
    body = plain[:-1] if (is_last and len(plain) > 1 and (_STRONG_PUNCT_RE.match(plain[-1]) or _SOFT_PUNCT_RE.match(plain[-1]))) else plain
    strong_pauses = len(_STRONG_PUNCT_RE.findall(body))
    soft_pauses = len(_SOFT_PUNCT_RE.findall(body))
    spoken_chars = len(_STRONG_PUNCT_RE.sub("", _SOFT_PUNCT_RE.sub("", plain)))
    return max(1.0, float(spoken_chars) + strong_pauses * 2.0 + soft_pauses * 1.0)


def _split_subtitle_cues(
    start_ms: int,
    end_ms: int,
    text: str,
    *,
    max_chars: int = 24,
    silences_ms: Optional[Sequence[Tuple[int, int]]] = None,
    single_line: bool = False,
) -> List[Tuple[int, int, str]]:
    """Split a long narration cue into readable 1-2 line chunks synced across [start_ms, end_ms].

    When `single_line=True`, disables `\\N` two-line wrapping and instead emits shorter sequential
    single-line cues (used for hardcoded-subtitle anti-collision and bottom-bar mode).
    When `silences_ms` (relative to the clip's TTS audio start) is provided, internal chunk
    boundaries snap to the nearest natural acoustic pause within a bounded window so subtitle
    transitions align tightly with actual spoken clauses.
    """
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if not clean or end_ms <= start_ms:
        return []

    # Split on Chinese/English punctuation while keeping punctuation with preceding clause
    raw_clauses = [c.strip() for c in re.split(r"(?<=[。！？；，、：.!?;,:])", clean) if c.strip()]
    if not raw_clauses:
        raw_clauses = [clean]

    # Further break any overly long clause with no punctuation
    clause_limit = max_chars if single_line else (max_chars * 2)
    clauses: List[str] = []
    for clause in raw_clauses:
        if len(clause) <= clause_limit:
            clauses.append(clause)
        else:
            for i in range(0, len(clause), max_chars):
                clauses.append(clause[i : i + max_chars])

    chunks: List[str] = []
    buf = ""
    for clause in clauses:
        if not buf:
            buf = clause
        elif len(buf) + len(clause) <= max_chars:
            buf += clause
        else:
            chunks.append(buf)
            buf = clause
    if buf:
        chunks.append(buf)

    # Wrap any chunk > max_chars into 2 balanced lines with \N (unless single_line=True)
    formatted_chunks: List[str] = []
    for ch in chunks:
        if single_line:
            clean_ch = ch.replace("\\N", " ").strip()
            if len(clean_ch) <= max_chars:
                formatted_chunks.append(clean_ch)
            else:
                for i in range(0, len(clean_ch), max_chars):
                    part = clean_ch[i : i + max_chars].strip()
                    if part:
                        formatted_chunks.append(part)
        elif len(ch) > max_chars and "\\N" not in ch:
            mid = len(ch) // 2
            formatted_chunks.append(ch[:mid] + "\\N" + ch[mid:])
        else:
            formatted_chunks.append(ch)

    total_dur = end_ms - start_ms
    n_chunks = len(formatted_chunks)
    if n_chunks == 1:
        return [(start_ms, end_ms, formatted_chunks[0])]

    weights = [
        _chunk_speech_weight(c, is_last=(idx == n_chunks - 1))
        for idx, c in enumerate(formatted_chunks)
    ]
    total_weight = sum(weights)

    # Filter internal silences (exclude leading/trailing edge silences)
    internal_silences = [
        (s, e)
        for (s, e) in (silences_ms or [])
        if s > 150 and e < total_dur - 150 and e > s
    ]
    snap_window_ms = min(900, max(300, int(total_dur * 0.22)))

    result: List[Tuple[int, int, str]] = []
    curr_ms = start_ms
    cum_weight = 0.0
    for idx, (chunk, w) in enumerate(zip(formatted_chunks, weights)):
        cum_weight += w
        if idx == n_chunks - 1:
            nxt_ms = end_ms
        else:
            est_rel_ms = int(round(total_dur * (cum_weight / total_weight)))
            min_allowed = (curr_ms - start_ms) + 200
            max_allowed = total_dur - (n_chunks - 1 - idx) * 150
            chosen_rel_ms = max(min_allowed, min(est_rel_ms, max_allowed))

            if internal_silences:
                best_mid: Optional[int] = None
                best_dist = snap_window_ms + 1
                for sil_s, sil_e in internal_silences:
                    mid = (sil_s + sil_e) // 2
                    if min_allowed <= mid <= max_allowed:
                        dist = abs(mid - est_rel_ms)
                        if dist <= snap_window_ms and dist < best_dist:
                            best_dist = dist
                            best_mid = mid
                if best_mid is not None:
                    chosen_rel_ms = best_mid

            nxt_ms = start_ms + chosen_rel_ms
        if nxt_ms > curr_ms:
            result.append((curr_ms, nxt_ms, chunk))
        curr_ms = nxt_ms
    return result


def _unpack_cue(cue: Tuple[Any, ...]) -> Tuple[int, int, str, Optional[Sequence[Tuple[int, int]]]]:
    if len(cue) >= 4:
        return int(cue[0]), int(cue[1]), str(cue[2]), cue[3]
    return int(cue[0]), int(cue[1]), str(cue[2]), None


def _write_narration_srt(
    cues: Sequence[Tuple[Any, ...]],
    srt_path: Path,
    *,
    max_chars: int = 24,
    single_line: bool = False,
) -> Path:
    blocks: List[str] = []
    cue_idx = 1
    for raw_cue in cues:
        start_ms, end_ms, text, silences_ms = _unpack_cue(raw_cue)
        for s_ms, e_ms, chunk in _split_subtitle_cues(
            start_ms, end_ms, text, max_chars=max_chars, silences_ms=silences_ms, single_line=single_line
        ):
            plain = chunk.replace("\\N", "\n")
            blocks.append(f"{cue_idx}\n{ms_to_timestamp(s_ms)} --> {ms_to_timestamp(e_ms)}\n{plain}")
            cue_idx += 1
    srt_path.parent.mkdir(parents=True, exist_ok=True)
    srt_path.write_text("\n\n".join(blocks) + ("\n" if blocks else ""), encoding="utf-8")
    return srt_path


def _write_narration_ass(
    cues: Sequence[Tuple[Any, ...]],
    ass_path: Path,
    *,
    width: int,
    height: int,
    font_name: str = "Hiragino Sans GB",
    font_size: int = 0,
    margin_v: Optional[int] = None,
    margin_lr: Optional[int] = None,
    max_chars: Optional[int] = None,
    single_line: bool = False,
    has_hardcoded_subtitles: bool = False,
    subtitle_mask_enabled: bool = False,
    auto_bottom_bar: bool = False,
) -> Path:
    resolved_fs, auto_mv, auto_mlr, auto_max_chars = _resolve_subtitle_layout(
        width,
        height,
        font_size,
        has_hardcoded_subtitles=has_hardcoded_subtitles,
        subtitle_mask_enabled=subtitle_mask_enabled,
        auto_bottom_bar=auto_bottom_bar,
    )
    mv = auto_mv if margin_v is None else int(margin_v)
    mlr = auto_mlr if margin_lr is None else int(margin_lr)
    mc = auto_max_chars if max_chars is None else int(max_chars)
    eff_single_line = bool(single_line or (has_hardcoded_subtitles and not subtitle_mask_enabled) or auto_bottom_bar)
    if eff_single_line:
        mc = min(mc, max(8, (width - 2 * mlr) // max(16, resolved_fs)))
    wrap_style = 2 if eff_single_line else 0
    outline = round(max(1.2, resolved_fs * 1.4 / 24.0), 2)
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        f"WrapStyle: {wrap_style}\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Sub,{font_name},{resolved_fs},&H00E3EAED,&H00E3EAED,&H00120F0C,&H00000000,"
        f"0,0,0,0,100,100,1.0,0,1,{outline},0,2,{mlr},{mlr},{mv},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines: List[str] = []
    for raw_cue in cues:
        start_ms, end_ms, text, silences_ms = _unpack_cue(raw_cue)
        for s_ms, e_ms, chunk in _split_subtitle_cues(
            start_ms, end_ms, text, max_chars=mc, silences_ms=silences_ms, single_line=eff_single_line
        ):
            safe_chunk = chunk.replace("{", r"\{").replace("}", r"\}")
            lines.append(
                f"Dialogue: 0,{_ms_to_ass_timestamp(s_ms)},{_ms_to_ass_timestamp(e_ms)},Sub,,0,0,0,,{safe_chunk}"
            )
    ass_path.parent.mkdir(parents=True, exist_ok=True)
    ass_path.write_text(header + "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return ass_path


def _resolve_video_for_item(item: Dict[str, Any], video_paths: Sequence[str]) -> str:
    vid = int(item.get("video_id", 1) or 1)
    if 1 <= vid <= len(video_paths):
        return video_paths[vid - 1]
    vname = str(item.get("video_name") or "").strip()
    for vp in video_paths:
        if os.path.basename(vp) == vname:
            return vp
    return video_paths[0]


@lru_cache(maxsize=1)
def _has_videotoolbox_encoder() -> bool:
    """Return True when FFmpeg can actually encode via Apple Silicon h264_videotoolbox."""
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=64x64:d=0.1",
                "-frames:v",
                "1",
                "-c:v",
                "h264_videotoolbox",
                "-f",
                "null",
                "-",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _libx264_encoder_args() -> List[str]:
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]


def _video_encoder_args() -> List[str]:
    """Select macOS hardware encoder when available, otherwise fall back to libx264."""
    if _has_videotoolbox_encoder():
        return ["-c:v", "h264_videotoolbox", "-allow_sw", "1", "-q:v", "65", "-pix_fmt", "yuv420p"]
    return _libx264_encoder_args()


def _run_encode_with_vt_fallback(
    cmd_builder: Callable[[bool, Sequence[str]], List[str]],
    *,
    video_enc_args: Sequence[str],
    try_hwaccel: bool,
    timeout: int = 300,
    hwaccel_key: Optional[Tuple[str, str]] = None,
) -> subprocess.CompletedProcess[str]:
    """Run an FFmpeg video encode command, retrying with libx264 if h264_videotoolbox fails."""
    uses_vt = "h264_videotoolbox" in video_enc_args
    proc, _ = _run_ffmpeg_with_hwaccel(
        lambda use_hw: cmd_builder(use_hw, video_enc_args),
        try_hwaccel=try_hwaccel,
        check=not uses_vt,
        timeout=timeout,
        hwaccel_key=hwaccel_key,
    )
    if proc.returncode != 0 and uses_vt:
        proc = subprocess.run(
            cmd_builder(False, _libx264_encoder_args()),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
            timeout=timeout,
        )
    return proc


def _resolve_target_fps(video_meta_cache: Dict[str, Dict[str, Any]]) -> str:
    """Derive target FPS from source video metadata to avoid unnecessary frame interpolation."""
    for meta in video_meta_cache.values():
        raw = str(meta.get("fps") or "").strip()
        if not raw:
            continue
        try:
            if "/" in raw:
                num_s, den_s = raw.split("/", 1)
                num, den = float(num_s), float(den_s)
                if den <= 0:
                    continue
                val = num / den
            else:
                val = float(raw)
            if 1.0 <= val <= 120.0:
                if abs(val - round(val)) < 1e-3:
                    return str(int(round(val)))
                return raw if "/" in raw else f"{val:.3f}"
        except (TypeError, ValueError, ZeroDivisionError):
            continue
    return "30"


def _resolve_subtitle_mask_geometry(
    width: int,
    height: int,
    *,
    mask_y: Optional[float] = None,
    mask_height: Optional[float] = None,
    mask_blur: int = 0,
    src_width: int = 0,
    src_height: int = 0,
    video_y: Optional[int] = None,
    auto_bottom_bar: bool = False,
    no_upscale: bool = False,
) -> Tuple[int, int, int, int, int]:
    """Return clamped even-aligned (mx, my, mw, mh, blur) anchored to active video rectangle."""
    is_portrait = height > width
    default_y = 0.79 if is_portrait else 0.78
    default_h = 0.16 if is_portrait else 0.18

    box_w = max(8, int(width))
    box_h = max(8, int(round(height * 0.92 / 2)) * 2) if auto_bottom_bar else max(8, int(height))
    if src_width > 0 and src_height > 0:
        scale = min(box_w / float(src_width), box_h / float(src_height))
        if no_upscale:
            scale = min(1.0, scale)
        active_w = max(8, min(width, int(round(src_width * scale / 2)) * 2))
        active_h = max(8, min(box_h, int(round(src_height * scale / 2)) * 2))
        active_x = max(0, ((width - active_w) // 2) & ~1)
        if auto_bottom_bar:
            active_y = 0
        elif video_y is not None:
            active_y = max(0, min(height - active_h, int(video_y) & ~1))
        else:
            active_y = max(0, ((height - active_h) // 2) & ~1)
    else:
        active_x, active_y, active_w, active_h = 0, 0, box_w, box_h

    if mask_y is not None and float(mask_y) > 1.0:
        my_raw = int(round(float(mask_y)))
    else:
        y_ratio = max(0.0, min(0.95, float(mask_y) if mask_y is not None else default_y))
        my_raw = active_y + int(round(active_h * y_ratio))

    if mask_height is not None and float(mask_height) > 1.0:
        mh_raw = int(round(float(mask_height)))
    else:
        h_ratio = max(0.02, min(0.50, float(mask_height) if mask_height is not None else default_h))
        mh_raw = int(round(active_h * h_ratio))

    mx_raw = active_x + int(round(active_w * (0.08 if is_portrait else 0.10)))
    mw_raw = int(round(active_w * (0.84 if is_portrait else 0.80)))

    mx = max(0, (mx_raw // 2) * 2)
    my = max(0, (my_raw // 2) * 2)
    mw = max(8, (mw_raw // 2) * 2)
    mh = max(8, (mh_raw // 2) * 2)
    if mx + mw > width:
        mw = max(8, ((width - mx) // 2) * 2)
        if mx + mw > width:
            mx = max(0, ((width - mw) // 2) * 2)
    if my + mh > height:
        mh = max(8, ((height - my) // 2) * 2)
        if my + mh > height:
            my = max(0, ((height - mh) // 2) * 2)

    raw_blur = int(mask_blur or 0)
    blur = raw_blur if raw_blur > 0 else max(14, int(round((20 if is_portrait else 18) * height / 1080.0)))
    blur = max(1, min(blur, max(1, min(mw, mh) // 2 - 1)))
    return mx, my, mw, mh, blur


def _build_boxblur_filter(mw: int, mh: int, luma_r: int) -> str:
    """Build yuv420p-safe boxblur filter with separate clamped luma and chroma radii."""
    luma = max(1, min(int(luma_r), max(1, min(mw, mh) // 2 - 1)))
    chroma = max(1, min(luma, max(1, min(mw // 2, mh // 2) // 2 - 1)))
    return f"boxblur={luma}:1:{chroma}:1"


def _build_balanced_enable_expr(terms: Sequence[str]) -> str:
    """Fold FFmpeg enable expressions into a balanced binary tree to avoid eval.c stack overflow."""
    items = [t for t in terms if t]
    if not items:
        return "0"
    if len(items) == 1:
        return items[0]
    mid = len(items) // 2
    left = _build_balanced_enable_expr(items[:mid])
    right = _build_balanced_enable_expr(items[mid:])
    return f"({left}+{right})"


def _build_clip_video_filter_args(
    base_vf: str,
    *,
    single_pass_cfg: Optional[Dict[str, Any]] = None,
    clip_ass_path: Optional[Path] = None,
    is_ost1: Optional[bool] = None,
    src_width: int = 0,
    src_height: int = 0,
) -> Tuple[List[str], str]:
    """Return (ffmpeg_filter_args, v_map_label) supporting optional single-pass mask + ASS burn-in."""
    if not single_pass_cfg:
        return ["-vf", f"{base_vf},format=yuv420p"], "0:v:0"

    mask_enabled = bool(single_pass_cfg.get("subtitle_mask_enabled"))
    has_ass = clip_ass_path is not None and clip_ass_path.exists()
    fonts_dir = str(single_pass_cfg.get("fonts_dir") or "").strip()

    def _ass_filter_expr(path: Path) -> str:
        esc_ass = _escape_ffmpeg_filter_path(str(path))
        if fonts_dir:
            esc_dir = _escape_ffmpeg_filter_path(fonts_dir)
            return f"ass=filename='{esc_ass}':fontsdir='{esc_dir}'"
        return f"ass='{esc_ass}'"

    skip_for_ost1 = bool(is_ost1) if is_ost1 is not None else (clip_ass_path is None)
    if not mask_enabled or (skip_for_ost1 and not bool(single_pass_cfg.get("subtitle_mask_ost1", False))):
        vf_parts = [base_vf]
        if has_ass and clip_ass_path is not None:
            vf_parts.append(_ass_filter_expr(clip_ass_path))
        vf_parts.append("format=yuv420p")
        return ["-vf", ",".join(vf_parts)], "0:v:0"

    mx, my, mw, mh, blur = _resolve_subtitle_mask_geometry(
        int(single_pass_cfg["width"]),
        int(single_pass_cfg["height"]),
        mask_y=single_pass_cfg.get("subtitle_mask_y"),
        mask_height=single_pass_cfg.get("subtitle_mask_height"),
        mask_blur=int(single_pass_cfg.get("subtitle_mask_blur") or 0),
        src_width=src_width,
        src_height=src_height,
        video_y=single_pass_cfg.get("video_y"),
        auto_bottom_bar=bool(single_pass_cfg.get("auto_bottom_bar", False)),
        no_upscale=bool(single_pass_cfg.get("no_upscale", False)),
    )
    boxblur_expr = _build_boxblur_filter(mw, mh, blur)

    graph = [
        f"[0:v]{base_vf},split[base][toblur]",
        f"[toblur]crop={mw}:{mh}:{mx}:{my},{boxblur_expr}[blurred]",
        f"[base][blurred]overlay={mx}:{my}[vmasked]",
    ]
    tail_filters = []
    if has_ass and clip_ass_path is not None:
        tail_filters.append(_ass_filter_expr(clip_ass_path))
    tail_filters.append("format=yuv420p")
    graph.append(f"[vmasked]{','.join(tail_filters)}[vout]")
    return ["-filter_complex", ";".join(graph)], "[vout]"


def _render_single_clip(
    *,
    idx: int,
    item: Dict[str, Any],
    src_video: str,
    meta: Dict[str, Any],
    clips_dir: Path,
    audio_dir: Path,
    scale_pad_vf: str,
    target_fps: str,
    tts_volume: float,
    original_volume: float,
    threads: int,
    video_enc_args: Sequence[str],
    tts_atempo_rate: float = 1.0,
    single_pass_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Render one normalized OST=0 or OST=1 clip and probe its exact duration."""
    src_duration = float(meta["duration_seconds"])
    has_audio = bool(meta["has_audio"])

    start_ms, end_ms, _ = parse_script_timestamp_range(item["timestamp"])
    start_sec = max(0.0, start_ms / 1000.0)
    clip_dur = max(0.2, (end_ms - start_ms) / 1000.0)
    if src_duration > 0 and start_sec >= src_duration:
        raise ValueError(
            f"Clip _id={item.get('_id', idx)} start timestamp {start_sec:.3f}s ({item.get('timestamp')}) "
            f"is out of bounds for source video duration {src_duration:.3f}s ({src_video})"
        )
    ost = int(item.get("OST", 0))
    narration = str(item.get("narration") or "").strip()
    clip_out = clips_dir / f"clip_{idx:04d}.mp4"

    src_width = int(meta.get("width", 0) or 0)
    src_height = int(meta.get("height", 0) or 0)
    try_hwaccel = src_width >= 2560
    hwaccel_key = (str(src_video), str(meta.get("video_codec") or ""))

    if ost == 0:
        tts_file = audio_dir / f"tts_{idx:04d}.mp3"
        tts_dur, raw_tts_dur_sec, tts_silences_ms = _analyze_tts_audio_details(
            tts_file, atempo_rate=tts_atempo_rate
        )
        tts_dur_ms = int(round(tts_dur * 1000))
        raw_tts_dur_ms = int(round(raw_tts_dur_sec * 1000))
        clip_tts_raw_unscaled = bool(abs(float(tts_atempo_rate) - 1.0) > 0.01)
        # Never read source frames past the clip's end_ms.
        # - If TTS is longer than available_take: slow down (<=1.6x) and/or freeze-pad to match tts_dur.
        # - If available_take is longer than TTS: trim video to tts_dur so there is no dead silent tail.
        available_take = min(clip_dur, max(0.2, src_duration - start_sec)) if src_duration > 0 else clip_dur
        slowdown_factor = 1.0
        freeze_pad_sec = 0.0
        if tts_dur > available_take + 0.05:
            source_take = available_take
            ratio = min(tts_dur / source_take, 1.6)
            slowdown_factor = ratio
            slowed_dur = source_take * ratio
            pad_extra = max(0.0, tts_dur - slowed_dur)
            base_vf = f"{scale_pad_vf},setpts=(PTS-STARTPTS)*{ratio:.4f},fps={target_fps}"
            if pad_extra > 0.05:
                freeze_pad_sec = pad_extra
                base_vf = f"{base_vf},tpad=stop_mode=clone:stop_duration={pad_extra:.3f}"
        else:
            source_take = min(available_take, tts_dur)
            base_vf = f"{scale_pad_vf},fps={target_fps}"
            if tts_dur > source_take + 0.01:
                freeze_pad_sec = tts_dur - source_take
                base_vf = f"{base_vf},tpad=stop_mode=clone:stop_duration={tts_dur - source_take:.3f}"

        final_clip_dur = tts_dur
        clip_ass_path: Optional[Path] = None
        if single_pass_cfg and single_pass_cfg.get("subtitle_enabled") and narration:
            clip_ass_path = _write_narration_ass(
                [(0, tts_dur_ms, narration, tts_silences_ms)],
                clips_dir / f"clip_{idx:04d}.ass",
                width=int(single_pass_cfg["width"]),
                height=int(single_pass_cfg["height"]),
                font_name=str(single_pass_cfg["font_name"]),
                font_size=int(single_pass_cfg["font_size"]),
                margin_v=int(single_pass_cfg["margin_v"]),
                margin_lr=int(single_pass_cfg["margin_lr"]),
                max_chars=int(single_pass_cfg["max_chars"]),
                single_line=bool(single_pass_cfg.get("single_line", False)),
                subtitle_mask_enabled=bool(single_pass_cfg.get("subtitle_mask_enabled", False)),
                auto_bottom_bar=bool(single_pass_cfg.get("auto_bottom_bar", False)),
            )

        v_filter_args, v_map = _build_clip_video_filter_args(
            base_vf,
            single_pass_cfg=single_pass_cfg,
            clip_ass_path=clip_ass_path,
            is_ost1=False,
            src_width=src_width,
            src_height=src_height,
        )
        atempo_chain = build_atempo_filter_chain(tts_atempo_rate)
        af_parts = [p for p in (atempo_chain, f"volume={tts_volume:.2f}", f"apad=whole_dur={final_clip_dur:.3f}") if p]

        def _build_ost0_cmd(use_hwaccel: bool, enc_args: Sequence[str]) -> List[str]:
            cmd = ["ffmpeg", "-y"]
            if use_hwaccel and sys.platform == "darwin":
                cmd.extend(["-hwaccel", "videotoolbox"])
            cmd.extend([
                "-ss",
                f"{start_sec:.3f}",
                "-t",
                f"{source_take:.3f}",
                "-i",
                src_video,
                "-i",
                str(tts_file),
                *v_filter_args,
                "-af",
                ",".join(af_parts),
                "-map",
                v_map,
                "-map",
                "1:a:0",
                "-t",
                f"{final_clip_dur:.3f}",
                *enc_args,
                "-c:a",
                "aac",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-threads",
                str(threads),
                str(clip_out),
            ])
            return cmd

        try:
            _run_encode_with_vt_fallback(
                _build_ost0_cmd,
                video_enc_args=video_enc_args,
                try_hwaccel=try_hwaccel,
                timeout=300,
                hwaccel_key=hwaccel_key,
            )
        finally:
            if clip_ass_path is not None and clip_ass_path.exists():
                try:
                    clip_ass_path.unlink()
                except OSError:
                    pass
        actual_dur_ms = int(round(probe_media_duration(clip_out) * 1000))
        burned_subs = bool(clip_ass_path is not None)
        return {
            "idx": idx,
            "_id": item.get("_id", idx),
            "ost": 0,
            "clip_out": clip_out,
            "clean_clip_path": "" if burned_subs else str(clip_out),
            "tts_path": str(tts_file),
            "tts_dur_ms": tts_dur_ms,
            "raw_tts_dur_ms": raw_tts_dur_ms,
            "tts_raw_unscaled": clip_tts_raw_unscaled,
            "atempo_rate": float(tts_atempo_rate),
            "source_dur_ms": int(round(clip_dur * 1000)),
            "slowdown_factor": round(slowdown_factor, 3),
            "freeze_pad_ms": int(round(freeze_pad_sec * 1000)),
            "tts_silences_ms": tts_silences_ms,
            "actual_dur_ms": actual_dur_ms,
            "narration": narration,
        }

    target_dur = min(clip_dur, max(0.2, src_duration - start_sec)) if src_duration > 0 else clip_dur
    base_vf = f"{scale_pad_vf},fps={target_fps}"
    v_filter_args, v_map = _build_clip_video_filter_args(
        base_vf,
        single_pass_cfg=single_pass_cfg,
        clip_ass_path=None,
        is_ost1=True,
        src_width=src_width,
        src_height=src_height,
    )

    def _build_ost1_cmd(use_hwaccel: bool, enc_args: Sequence[str], *, force_anullsrc: bool = False) -> List[str]:
        cmd = ["ffmpeg", "-y"]
        if use_hwaccel and sys.platform == "darwin":
            cmd.extend(["-hwaccel", "videotoolbox"])
        if has_audio and not force_anullsrc:
            cmd.extend([
                "-ss",
                f"{start_sec:.3f}",
                "-t",
                f"{target_dur:.3f}",
                "-i",
                src_video,
                *v_filter_args,
                "-af",
                f"volume={original_volume:.2f},aresample=async=1:first_pts=0,apad=whole_dur={target_dur:.3f}",
                "-map",
                v_map,
                "-map",
                "0:a:0",
                "-t",
                f"{target_dur:.3f}",
                *enc_args,
                "-c:a",
                "aac",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-threads",
                str(threads),
                str(clip_out),
            ])
        else:
            cmd.extend([
                "-ss",
                f"{start_sec:.3f}",
                "-t",
                f"{target_dur:.3f}",
                "-i",
                src_video,
                "-f",
                "lavfi",
                "-t",
                f"{target_dur:.3f}",
                "-i",
                "anullsrc=channel_layout=stereo:sample_rate=48000",
                *v_filter_args,
                "-map",
                v_map,
                "-map",
                "1:a:0",
                "-t",
                f"{target_dur:.3f}",
                "-shortest",
                *enc_args,
                "-c:a",
                "aac",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-threads",
                str(threads),
                str(clip_out),
            ])
        return cmd

    _run_encode_with_vt_fallback(
        lambda use_hw, enc: _build_ost1_cmd(use_hw, enc, force_anullsrc=False),
        video_enc_args=video_enc_args,
        try_hwaccel=try_hwaccel,
        timeout=300,
        hwaccel_key=hwaccel_key,
    )
    probed_ost1_dur = 0.0
    if has_audio:
        try:
            _ost1_fmt_d, _ost1_v_d, _ost1_a_d = _probe_stream_durations(clip_out)
        except Exception:
            _ost1_fmt_d, _ost1_a_d = 0.0, 0.0
        if _ost1_a_d <= 0.05:
            _run_encode_with_vt_fallback(
                lambda use_hw, enc: _build_ost1_cmd(use_hw, enc, force_anullsrc=True),
                video_enc_args=video_enc_args,
                try_hwaccel=try_hwaccel,
                timeout=300,
                hwaccel_key=hwaccel_key,
            )
        else:
            probed_ost1_dur = float(_ost1_fmt_d or 0.0)
    actual_dur_ms = int(round((probed_ost1_dur if probed_ost1_dur > 0.0 else probe_media_duration(clip_out)) * 1000))
    return {
        "idx": idx,
        "_id": item.get("_id", idx),
        "ost": 1,
        "clip_out": clip_out,
        "clean_clip_path": str(clip_out),
        "tts_path": "",
        "tts_dur_ms": 0,
        "raw_tts_dur_ms": 0,
        "tts_raw_unscaled": False,
        "atempo_rate": 1.0,
        "tts_silences_ms": [],
        "actual_dur_ms": actual_dur_ms,
        "narration": "",
    }


def _compute_legacy_tts_cache_key(
    provider: str,
    voice: str,
    speed: float,
    pitch: Any,
    text: str,
    extra_options: Optional[Dict[str, Any]] = None,
) -> str:
    """1-release read-only legacy TTS cache key helper (pre-v2.14.0 raw extra_options hash)."""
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
        norm_extra = json.dumps(extra_options, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        payload = f"{payload}|{norm_extra}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _percentile(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = max(0.0, min(1.0, float(q))) * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = pos - lo
    return float(sorted_vals[lo]) * (1.0 - frac) + float(sorted_vals[hi]) * frac


def _compute_predicted_ost_ratio(script_items: Sequence[Dict[str, Any]]) -> float:
    """Compute raw source-duration OST=1 percentage across script items."""
    ost0_ms = 0
    ost1_ms = 0
    for item in script_items:
        ts = str(item.get("timestamp") or "").strip()
        if not ts:
            continue
        try:
            s_ms, e_ms, _ = parse_script_timestamp_range(ts)
        except Exception:
            continue
        dur_ms = max(0, int(e_ms) - int(s_ms))
        if int(item.get("OST", 0)) == 1:
            ost1_ms += dur_ms
        else:
            ost0_ms += dur_ms
    total_ms = ost0_ms + ost1_ms
    if total_ms <= 0:
        return 0.0
    return round((ost1_ms / float(total_ms)) * 100.0, 1)


def _compute_post_trim_predicted_ost_ratio(
    script_items: Sequence[Dict[str, Any]],
    *,
    expected_cps: float = 0.0,
    voice_rate: float = 0.0,
) -> float:
    """Compute post-trim effective OST=1 percentage (matching validate-script)."""
    eff_cps = (
        float(expected_cps)
        if (expected_cps and float(expected_cps) > 0)
        else (effective_narration_cps(float(voice_rate)) if (voice_rate and float(voice_rate) > 0) else effective_narration_cps())
    )
    eff_ost0_s = 0.0
    eff_ost1_s = 0.0
    for item in script_items:
        ts = str(item.get("timestamp") or "").strip()
        if not ts:
            continue
        try:
            s_ms, e_ms, _ = parse_script_timestamp_range(ts)
        except Exception:
            continue
        dur_s = max(0, int(e_ms) - int(s_ms)) / 1000.0
        if int(item.get("OST", 0)) == 1:
            eff_ost1_s += dur_s
        else:
            nar_chars = spoken_equivalent_chars(str(item.get("narration") or ""))
            est_tts_s = nar_chars / max(0.1, eff_cps)
            eff_ost0_s += min(dur_s, est_tts_s)
    eff_total_s = eff_ost0_s + eff_ost1_s
    if eff_total_s <= 0.0:
        return 0.0
    return round((eff_ost1_s / eff_total_s) * 100.0, 1)


def compute_render_telemetry(
    script_items: Sequence[Dict[str, Any]],
    clip_manifest: Sequence[Dict[str, Any]],
    *,
    tts_cache_dir: str = "",
    tts_cache_hits: int = 0,
    tts_cache_misses: int = 0,
    tts_reuse_hits: int = 0,
    voice_rate: float = 0.0,
) -> Dict[str, Any]:
    """Compute standardized Stage 5 render telemetry for render_manifest.json and speed calibration."""
    ost0_ms = sum(int(c.get("duration_ms") or 0) for c in clip_manifest if int(c.get("ost", 0)) == 0)
    ost1_ms = sum(int(c.get("duration_ms") or 0) for c in clip_manifest if int(c.get("ost", 0)) == 1)
    total_ms = max(1, ost0_ms + ost1_ms)
    ost_ratio_actual = round((ost1_ms / float(total_ms)) * 100.0, 1) if (ost0_ms + ost1_ms) > 0 else 0.0
    ost_ratio_predicted = _compute_predicted_ost_ratio(script_items)

    cps_vals: List[float] = []
    spoken_cps_vals: List[float] = []
    freeze_frame_ids: List[int] = []
    for c in clip_manifest:
        if int(c.get("ost", 0)) != 0:
            continue
        if int(c.get("freeze_pad_ms") or 0) > 50:
            freeze_frame_ids.append(int(c.get("_id", 0)))
        tts_ms = int(c.get("tts_dur_ms") or 0)
        nar_str = str(c.get("narration") or "")
        non_ws_chars = len(re.sub(r"\s+", "", nar_str))
        spoken_chars = spoken_equivalent_chars(nar_str)
        if tts_ms > 0:
            tts_sec = tts_ms / 1000.0
            if non_ws_chars > 0:
                cps_vals.append(non_ws_chars / tts_sec)
            if spoken_chars > 0:
                spoken_cps_vals.append(spoken_chars / tts_sec)

    cps_vals.sort()
    spoken_cps_vals.sort()
    actual_cps_mean = round(sum(cps_vals) / len(cps_vals), 2) if cps_vals else 0.0
    actual_cps_p10 = round(_percentile(cps_vals, 0.10), 2) if cps_vals else 0.0
    actual_spoken_cps_mean = round(sum(spoken_cps_vals) / len(spoken_cps_vals), 2) if spoken_cps_vals else 0.0
    actual_spoken_cps_p10 = round(_percentile(spoken_cps_vals, 0.10), 2) if spoken_cps_vals else 0.0

    return {
        "tts_cache_dir": str(tts_cache_dir) if tts_cache_dir else "",
        "tts_cache_hits": int(tts_cache_hits),
        "tts_cache_misses": int(tts_cache_misses),
        "tts_reuse_hits": int(tts_reuse_hits),
        "actual_cps_mean": actual_cps_mean,
        "actual_cps_p10": actual_cps_p10,
        "actual_spoken_cps_mean": actual_spoken_cps_mean,
        "actual_spoken_cps_p10": actual_spoken_cps_p10,
        "ost_ratio_predicted": ost_ratio_predicted,
        "ost_ratio_post_trim_predicted": _compute_post_trim_predicted_ost_ratio(script_items, voice_rate=voice_rate),
        "ost_ratio_actual": ost_ratio_actual,
        "freeze_frame_ids": freeze_frame_ids,
    }


def inspect_tts_cache_coverage(
    script_items: Sequence[Dict[str, Any]],
    *,
    tts_cache_dir: str | Path = "",
    tts_cache_identity: Optional[Dict[str, Any]] = None,
    reuse_tts_map: Optional[Dict[str, Path]] = None,
) -> Dict[str, Any]:
    """Dry-run inspection of content-addressed TTS cache & legacy reuse map coverage."""
    cache_root = Path(tts_cache_dir).expanduser().resolve() if tts_cache_dir else None
    ident = dict(tts_cache_identity or {})
    provider = str(ident.get("provider") or "")
    voice = str(ident.get("voice") or "")
    speed = float(ident.get("speed") if ident.get("speed") is not None else 1.0)
    pitch = ident.get("pitch") if ident.get("pitch") is not None else ""
    extra_options = ident.get("extra_options") or ident.get("options") or None

    ost0_total = 0
    hits = 0
    misses = 0
    reuse_hits = 0
    for item in script_items:
        if int(item.get("OST", 0)) != 0:
            continue
        ost0_total += 1
        nar_text = str(item.get("narration") or "").strip()
        matched = False
        if cache_root is not None and nar_text:
            ckey = compute_tts_cache_key(provider, voice, speed, pitch, nar_text, extra_options=extra_options)
            caudio = cache_root / f"{ckey}.mp3"
            if caudio.exists() and caudio.stat().st_size > 0:
                hits += 1
                matched = True
            elif extra_options:
                legacy_key = _compute_legacy_tts_cache_key(
                    provider, voice, speed, pitch, nar_text, extra_options=extra_options
                )
                if legacy_key != ckey:
                    legacy_audio = cache_root / f"{legacy_key}.mp3"
                    if legacy_audio.exists() and legacy_audio.stat().st_size > 0:
                        hits += 1
                        matched = True
        if not matched and reuse_tts_map:
            reused = reuse_tts_map.get(nar_text)
            if reused and Path(reused).exists() and Path(reused).stat().st_size > 0:
                hits += 1
                reuse_hits += 1
                matched = True
        if not matched:
            misses += 1

    return {
        "tts_cache_dir": str(cache_root) if cache_root else "",
        "ost0_clip_count": ost0_total,
        "tts_cache_hits": hits,
        "tts_cache_misses": misses,
        "tts_reuse_hits": reuse_hits,
        "hit_rate_percent": round((hits / float(ost0_total)) * 100.0, 1) if ost0_total > 0 else 0.0,
        "ost_ratio_predicted": _compute_predicted_ost_ratio(script_items),
        "ost_ratio_post_trim_predicted": _compute_post_trim_predicted_ost_ratio(script_items, voice_rate=speed),
    }


def _write_tts_cache_entry(
    cache_root: Path,
    cache_key: str,
    audio_src: Path,
    *,
    provider: str,
    voice: str,
    speed: float,
    pitch: Any,
    text: str,
    tts_raw_unscaled: bool,
) -> None:
    if not audio_src.exists() or audio_src.stat().st_size <= 0:
        return
    cache_root.mkdir(parents=True, exist_ok=True)
    cache_audio = cache_root / f"{cache_key}.mp3"
    cache_meta = cache_root / f"{cache_key}.json"
    tmp_audio = cache_root / f".{cache_key}.{os.getpid()}.{time.monotonic_ns()}.tmp.mp3"
    try:
        shutil.copy2(audio_src, tmp_audio)
        os.replace(tmp_audio, cache_audio)
    except Exception:
        if tmp_audio.exists():
            try:
                tmp_audio.unlink()
            except OSError:
                pass
        return
    try:
        dur_sec = round(float(probe_media_duration(cache_audio)), 3)
    except Exception:
        dur_sec = 0.0
    meta_payload = {
        "key": cache_key,
        "provider": str(provider or ""),
        "voice": str(voice or ""),
        "speed": float(speed),
        "pitch": str(pitch if pitch is not None else ""),
        "text": str(text or ""),
        "duration_seconds": dur_sec,
        "tts_raw_unscaled": bool(tts_raw_unscaled),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    tmp_meta = cache_root / f".{cache_key}.{os.getpid()}.{time.monotonic_ns()}.tmp.json"
    try:
        tmp_meta.write_text(json.dumps(meta_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_meta, cache_meta)
    except Exception:
        if tmp_meta.exists():
            try:
                tmp_meta.unlink()
            except OSError:
                pass


def render_narration_video(
    *,
    script_items: Sequence[Dict[str, Any]],
    video_paths: Sequence[str],
    output_video_path: str | Path,
    work_dir: str | Path,
    tts_synthesizer: Callable[[str, Path], Path],
    aspect: str = "16:9",
    quality: str = "1080p",
    tts_volume: float = 1.0,
    original_volume: float = 1.0,
    bgm_file: str = "",
    bgm_volume: float = 0.2,
    subtitle_enabled: bool = True,
    subtitle_mask_enabled: bool = False,
    subtitle_mask_y: Optional[float] = None,
    subtitle_mask_height: Optional[float] = None,
    subtitle_mask_blur: int = 0,
    subtitle_mask_all: bool = False,
    has_hardcoded_subtitles: bool = False,
    auto_bottom_bar: Optional[bool] = None,
    font_name: str = "Hiragino Sans GB",
    font_size: int = 0,
    threads: int = 0,
    no_upscale: bool = False,
    video_y: Optional[int] = None,
    reuse_tts_map: Optional[Dict[str, Path]] = None,
    tts_cache_dir: str | Path = "",
    tts_cache_identity: Optional[Dict[str, Any]] = None,
    qa_output_dir: str = "",
    qa_sample_count: int = 8,
    tts_workers: int = 8,
    clip_workers: int = 0,
    tts_atempo_rate: float = 1.0,
    reuse_tts_unscaled: bool = False,
    single_pass: bool = True,
    render_options: Optional[Dict[str, Any]] = None,
    preflight_network: Optional[bool] = None,
    allow_overwrite: bool = True,
    framing_mode: str = "auto",
) -> Dict[str, Any]:
    """Pure-FFmpeg end-to-end Film & TV Narration renderer with hardware encoding & overlapped TTS/clip stages."""
    t_render_start = time.monotonic()
    out_video = Path(output_video_path).expanduser().resolve()
    if not allow_overwrite and out_video.exists() and out_video.stat().st_size > 0:
        raise FileExistsError(
            f"Output video already exists and allow_overwrite=False: {out_video}. "
            "Use a new output filename (e.g. *_v2.mp4) or pass --overwrite / allow_overwrite=True."
        )
    out_video.parent.mkdir(parents=True, exist_ok=True)
    work = Path(work_dir).expanduser().resolve()
    clips_dir = work / "clips"
    audio_dir = work / "tts_audio"
    clips_dir.mkdir(parents=True, exist_ok=True)
    audio_dir.mkdir(parents=True, exist_ok=True)

    video_meta_cache: Dict[str, Dict[str, Any]] = {vp: probe_video(vp) for vp in video_paths}
    width, height = resolve_resolution(aspect, quality)
    target_fps = _resolve_target_fps(video_meta_cache)
    video_enc_args = _video_encoder_args()
    effective_auto_bottom_bar = (
        bool(auto_bottom_bar)
        if auto_bottom_bar is not None
        else bool(has_hardcoded_subtitles and subtitle_enabled and not subtitle_mask_enabled)
    )
    single_line_subs = bool(effective_auto_bottom_bar or (has_hardcoded_subtitles and not subtitle_mask_enabled))

    # Pre-render CJK font check & libass fontsdir resolution (fail-fast / fallback before launching pools)
    effective_font_name, cjk_fonts_dir, cjk_font_file = _resolve_cjk_font_config(font_name)
    if subtitle_enabled and cjk_font_file is None:
        print(
            "[WARN] No standard CJK font file found on host; libass will rely on system fontconfig.",
            file=sys.stderr,
        )

    # Layer 1 P0 framing invariants: auto ultrawide video_y, bounds validation, and 4-sided black-bar guard
    effective_video_y: Optional[int] = int(video_y) if video_y is not None else None
    framing_valid = True
    if video_meta_cache:
        first_meta = next(iter(video_meta_cache.values()))
        effective_video_y, _ = _resolve_and_validate_framing(
            width,
            height,
            src_width=int(first_meta.get("width") or 0),
            src_height=int(first_meta.get("height") or 0),
            video_y=effective_video_y,
            auto_bottom_bar=effective_auto_bottom_bar,
            no_upscale=bool(no_upscale),
            framing_mode=framing_mode,
        )
        for _vp, _vmeta in video_meta_cache.items():
            _resolve_and_validate_framing(
                width,
                height,
                src_width=int(_vmeta.get("width") or 0),
                src_height=int(_vmeta.get("height") or 0),
                video_y=effective_video_y,
                auto_bottom_bar=effective_auto_bottom_bar,
                no_upscale=bool(no_upscale),
                framing_mode="manual",
            )
    else:
        effective_video_y, _ = _resolve_and_validate_framing(
            width,
            height,
            src_width=0,
            src_height=0,
            video_y=effective_video_y,
            auto_bottom_bar=effective_auto_bottom_bar,
            no_upscale=bool(no_upscale),
            framing_mode=framing_mode,
        )

    resolved_fs, auto_mv, auto_mlr, auto_max_chars = _resolve_subtitle_layout(
        width,
        height,
        font_size,
        has_hardcoded_subtitles=has_hardcoded_subtitles,
        subtitle_mask_enabled=subtitle_mask_enabled,
        auto_bottom_bar=effective_auto_bottom_bar,
    )

    has_bgm = bool(bgm_file and Path(bgm_file).expanduser().exists())
    single_pass_active = bool(single_pass)
    single_pass_cfg: Optional[Dict[str, Any]] = (
        {
            "width": width,
            "height": height,
            "subtitle_enabled": subtitle_enabled,
            "subtitle_mask_enabled": subtitle_mask_enabled,
            "subtitle_mask_y": subtitle_mask_y,
            "subtitle_mask_height": subtitle_mask_height,
            "subtitle_mask_blur": int(subtitle_mask_blur or 0),
            "subtitle_mask_ost1": bool(subtitle_mask_all),
            "font_name": effective_font_name,
            "fonts_dir": cjk_fonts_dir,
            "font_size": resolved_fs,
            "margin_v": auto_mv,
            "margin_lr": auto_mlr,
            "max_chars": auto_max_chars,
            "single_line": single_line_subs,
            "video_y": effective_video_y,
            "auto_bottom_bar": effective_auto_bottom_bar,
            "no_upscale": bool(no_upscale),
        }
        if single_pass_active
        else None
    )

    scale_pad_vf = _build_scale_pad_vf(
        width,
        height,
        no_upscale=no_upscale,
        video_y=effective_video_y,
        auto_bottom_bar=effective_auto_bottom_bar,
    )

    resolved_tts_workers = max(1, int(tts_workers or 8))
    resolved_clip_workers = (
        max(1, int(clip_workers))
        if clip_workers and int(clip_workers) > 0
        else min(8, max(4, os.cpu_count() or 4))
    )
    eff_threads = (
        int(threads)
        if int(threads or 0) > 0
        else max(1, (os.cpu_count() or 8) // max(1, resolved_clip_workers))
    )

    # Stage A + B (Pipeline Overlap): OST=1 and cached-TTS clips render immediately while fresh TTS streams into clip_pool
    cache_root: Optional[Path] = Path(tts_cache_dir).expanduser().resolve() if tts_cache_dir else None
    if cache_root is not None:
        cache_root.mkdir(parents=True, exist_ok=True)
    _ropts = dict(render_options or {})
    _ident = dict(tts_cache_identity or {})
    cache_provider = str(_ident.get("provider") or _ropts.get("tts_engine") or "")
    cache_voice = str(_ident.get("voice") or _ropts.get("voice_name") or "")
    cache_speed = float(
        _ident.get("speed")
        if _ident.get("speed") is not None
        else (_ropts.get("voice_rate") if _ropts.get("voice_rate") is not None else 1.0)
    )
    cache_pitch = (
        _ident.get("pitch")
        if _ident.get("pitch") is not None
        else (_ropts.get("voice_pitch") if _ropts.get("voice_pitch") is not None else "")
    )
    cache_extra_options = _ident.get("extra_options") or _ident.get("options") or None
    raw_unscaled_flag = bool(abs(float(tts_atempo_rate) - 1.0) > 0.01)

    tts_cache_hits = 0
    tts_cache_misses = 0
    tts_reuse_hits = 0

    # Snapshot reuse_tts_map files to staging before launching tts_pool so in-place re-renders cannot overwrite them
    staged_reuse_map: Dict[str, Path] = {}
    reuse_staging_dir: Optional[Path] = None
    if reuse_tts_map:
        reuse_staging_dir = Path(tempfile.mkdtemp(prefix="tts_reuse_", dir=str(work)))
        copied_by_src: Dict[Path, Path] = {}
        stage_idx = 0
        for nar_key, src_p in reuse_tts_map.items():
            try:
                sp = Path(src_p).expanduser().resolve()
                if sp.exists() and sp.stat().st_size > 0:
                    if sp not in copied_by_src:
                        stage_idx += 1
                        dst_staged = reuse_staging_dir / f"reuse_{stage_idx:04d}{sp.suffix or '.mp3'}"
                        shutil.copy2(sp, dst_staged)
                        copied_by_src[sp] = dst_staged
                    staged_reuse_map[nar_key] = copied_by_src[sp]
            except OSError:
                continue

    def _lookup_cached_tts(nar_text_val: str) -> Tuple[str, Optional[Path], Optional[Path]]:
        """Return (canonical_key, matched_audio_path, matched_meta_path) with 1-release legacy read fallback."""
        if cache_root is None or not nar_text_val:
            return "", None, None
        ckey = compute_tts_cache_key(
            cache_provider,
            cache_voice,
            cache_speed,
            cache_pitch,
            nar_text_val,
            extra_options=cache_extra_options,
        )
        cand_audio = cache_root / f"{ckey}.mp3"
        if cand_audio.exists() and cand_audio.stat().st_size > 0:
            return ckey, cand_audio, cache_root / f"{ckey}.json"
        if cache_extra_options:
            legacy_key = _compute_legacy_tts_cache_key(
                cache_provider,
                cache_voice,
                cache_speed,
                cache_pitch,
                nar_text_val,
                extra_options=cache_extra_options,
            )
            if legacy_key != ckey:
                legacy_audio = cache_root / f"{legacy_key}.mp3"
                if legacy_audio.exists() and legacy_audio.stat().st_size > 0:
                    return ckey, legacy_audio, cache_root / f"{legacy_key}.json"
        return ckey, None, None

    t_pool_start = time.monotonic()
    clip_results: List[Dict[str, Any]] = []
    try:
        if script_items:
            # Pre-pool cloud-TTS DNS preflight: fail fast before spinning up tts_pool/clip_pool
            # whenever any OST=0 clip misses both .tts_cache and staged_reuse_map.
            has_uncached_ost0 = False
            for _item in script_items:
                if int(_item.get("OST", 0)) != 0:
                    continue
                _nar = str(_item.get("narration") or "").strip()
                if not _nar:
                    continue
                _ck, _cached_a, _ = _lookup_cached_tts(_nar)
                if _cached_a is not None:
                    continue
                _reused = staged_reuse_map.get(_nar)
                if _reused and _reused.exists() and _reused.stat().st_size > 0:
                    continue
                has_uncached_ost0 = True
                break
            should_preflight = (
                bool(preflight_network)
                if preflight_network is not None
                else (
                    tts_synthesizer is None
                    or getattr(tts_synthesizer, "__module__", "")
                    in {"film_narration_cli", "tts_engine", "media_engine"}
                )
            )
            if has_uncached_ost0 and cache_provider and should_preflight:
                preflight_tts_network(cache_provider, cache_extra_options)

            tts_pool = ThreadPoolExecutor(max_workers=resolved_tts_workers)
            clip_pool = ThreadPoolExecutor(max_workers=resolved_clip_workers)
            try:
                # Map each in-flight TTS future to (primary_target_tts, [(idx, item, src_video, target_tts), ...])
                pending_tts: Dict[Any, Tuple[Path, List[Tuple[int, Dict[str, Any], str, Path]]]] = {}
                inflight_tts_by_text: Dict[str, Any] = {}
                clip_futures: List[Any] = []

                def _submit_clip(idx_val: int, it_val: Dict[str, Any], src_v: str, atempo_r: float) -> None:
                    clip_futures.append(
                        clip_pool.submit(
                            _render_single_clip,
                            idx=idx_val,
                            item=it_val,
                            src_video=src_v,
                            meta=video_meta_cache[src_v],
                            clips_dir=clips_dir,
                            audio_dir=audio_dir,
                            scale_pad_vf=scale_pad_vf,
                            target_fps=target_fps,
                            tts_volume=tts_volume,
                            original_volume=original_volume,
                            threads=eff_threads,
                            video_enc_args=video_enc_args,
                            tts_atempo_rate=atempo_r,
                            single_pass_cfg=single_pass_cfg,
                        )
                    )

                def _synth_and_cache(nar_text_val: str, target_path: Path, ckey_val: str) -> Path:
                    tts_synthesizer(nar_text_val, target_path)
                    if cache_root is not None and ckey_val:
                        _write_tts_cache_entry(
                            cache_root,
                            ckey_val,
                            target_path,
                            provider=cache_provider,
                            voice=cache_voice,
                            speed=cache_speed,
                            pitch=cache_pitch,
                            text=nar_text_val,
                            tts_raw_unscaled=raw_unscaled_flag,
                        )
                    return target_path

                for idx, item in enumerate(script_items, start=1):
                    src_video = _resolve_video_for_item(item, video_paths)
                    if int(item.get("OST", 0)) == 0:
                        nar_text = str(item.get("narration") or "").strip()
                        target_tts = audio_dir / f"tts_{idx:04d}.mp3"
                        cache_key, cached_audio, cached_meta = _lookup_cached_tts(nar_text)
                        if cached_audio is not None:
                            if cached_audio.resolve() != target_tts.resolve():
                                shutil.copy2(cached_audio, target_tts)
                            cached_unscaled = raw_unscaled_flag
                            if cached_meta is not None and cached_meta.exists():
                                try:
                                    meta_obj = json.loads(cached_meta.read_text(encoding="utf-8"))
                                    if "tts_raw_unscaled" in meta_obj:
                                        cached_unscaled = bool(meta_obj["tts_raw_unscaled"])
                                except Exception:
                                    pass
                            tts_cache_hits += 1
                            _submit_clip(idx, item, src_video, tts_atempo_rate if cached_unscaled else 1.0)
                            continue

                        reused_src = staged_reuse_map.get(nar_text)
                        if reused_src and reused_src.exists() and reused_src.stat().st_size > 0:
                            if reused_src.resolve() != target_tts.resolve():
                                shutil.copy2(reused_src, target_tts)
                            if cache_root is not None and cache_key:
                                _write_tts_cache_entry(
                                    cache_root,
                                    cache_key,
                                    target_tts,
                                    provider=cache_provider,
                                    voice=cache_voice,
                                    speed=cache_speed,
                                    pitch=cache_pitch,
                                    text=nar_text,
                                    tts_raw_unscaled=reuse_tts_unscaled,
                                )
                            tts_cache_hits += 1
                            tts_reuse_hits += 1
                            _submit_clip(idx, item, src_video, tts_atempo_rate if reuse_tts_unscaled else 1.0)
                        elif nar_text and nar_text in inflight_tts_by_text:
                            # Deduplicate identical in-flight narration text to avoid duplicate cloud TTS calls
                            existing_fut = inflight_tts_by_text[nar_text]
                            pending_tts[existing_fut][1].append((idx, item, src_video, target_tts))
                            tts_cache_hits += 1
                        else:
                            tts_cache_misses += 1
                            fut = tts_pool.submit(_synth_and_cache, nar_text, target_tts, cache_key)
                            pending_tts[fut] = (target_tts, [(idx, item, src_video, target_tts)])
                            if nar_text:
                                inflight_tts_by_text[nar_text] = fut
                    else:
                        _submit_clip(idx, item, src_video, 1.0)

                for tts_fut in as_completed(pending_tts):
                    tts_fut.result()
                    primary_path, waiters = pending_tts[tts_fut]
                    for idx_val, it_val, src_v, t_path in waiters:
                        if t_path.resolve() != primary_path.resolve():
                            shutil.copy2(primary_path, t_path)
                        _submit_clip(idx_val, it_val, src_v, tts_atempo_rate)

                clip_results = [fut.result() for fut in clip_futures]
                clip_results.sort(key=lambda r: int(r["idx"]))
            except BaseException:
                tts_pool.shutdown(wait=False, cancel_futures=True)
                clip_pool.shutdown(wait=False, cancel_futures=True)
                raise
            else:
                tts_pool.shutdown(wait=True)
                clip_pool.shutdown(wait=True)
    finally:
        if reuse_staging_dir is not None and reuse_staging_dir.exists():
            shutil.rmtree(reuse_staging_dir, ignore_errors=True)
    t_pool_sec = round(time.monotonic() - t_pool_start, 2)

    # Stage C: Deterministic sequential timeline assembly
    rendered_clips: List[Path] = []
    subtitle_cues: List[Tuple[int, int, str, List[Tuple[int, int]]]] = []
    timeline_ms = 0
    clip_manifest: List[Dict[str, Any]] = []
    for res in clip_results:
        actual_dur_ms = int(res["actual_dur_ms"])
        tts_dur_ms = int(res.get("tts_dur_ms") or 0)
        raw_tts_dur_ms = int(res.get("raw_tts_dur_ms") or tts_dur_ms)
        clip_unscaled = bool(res.get("tts_raw_unscaled", False))
        clip_voice_rate = round(
            float(res.get("atempo_rate") if clip_unscaled else cache_speed),
            4,
        )
        if int(res["ost"]) == 0:
            cue_dur_ms = min(actual_dur_ms, tts_dur_ms) if tts_dur_ms > 0 else actual_dur_ms
            subtitle_cues.append(
                (
                    timeline_ms,
                    timeline_ms + cue_dur_ms,
                    str(res["narration"]),
                    list(res.get("tts_silences_ms") or []),
                )
            )
        clip_entry: Dict[str, Any] = {
            "_id": res["_id"],
            "ost": res["ost"],
            "clip_path": str(res["clip_out"]),
            "tts_path": str(res["tts_path"]),
            "start_ms": timeline_ms,
            "duration_ms": actual_dur_ms,
            "tts_dur_ms": tts_dur_ms,
            "raw_tts_dur_ms": raw_tts_dur_ms,
            "tts_raw_unscaled": clip_unscaled,
            "voice_rate": clip_voice_rate,
            "tts_volume": round(float(tts_volume), 3),
            "source_dur_ms": int(res.get("source_dur_ms") or actual_dur_ms),
            "slowdown_factor": float(res.get("slowdown_factor") or 1.0),
            "freeze_pad_ms": int(res.get("freeze_pad_ms") or 0),
            "narration": str(res["narration"]),
        }
        clean_path = str(res.get("clean_clip_path") or "").strip()
        if clean_path:
            clip_entry["clean_clip_path"] = clean_path
        clip_manifest.append(clip_entry)
        rendered_clips.append(res["clip_out"])
        timeline_ms += actual_dur_ms

    # Write global SRT/ASS for QA, audit, and optional re-burn
    srt_path = _write_narration_srt(
        subtitle_cues, work / "narration.srt", max_chars=auto_max_chars, single_line=single_line_subs
    )
    ass_path = _write_narration_ass(
        subtitle_cues,
        work / "narration.ass",
        width=width,
        height=height,
        font_name=effective_font_name,
        font_size=resolved_fs,
        margin_v=auto_mv,
        margin_lr=auto_mlr,
        max_chars=auto_max_chars,
        single_line=single_line_subs,
        has_hardcoded_subtitles=has_hardcoded_subtitles,
        subtitle_mask_enabled=subtitle_mask_enabled,
        auto_bottom_bar=effective_auto_bottom_bar,
    )

    # Concatenate normalized clip segments
    concat_list = work / "concat_list.txt"
    concat_list.write_text(
        "\n".join(f"file '{str(p).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'" for p in rendered_clips)
        + "\n",
        encoding="utf-8",
    )

    t_concat_start = time.monotonic()
    t_burn_sec = 0.0
    if single_pass_active:
        if not has_bgm:
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_list),
                    "-c",
                    "copy",
                    str(out_video),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=True,
                timeout=1800,
            )
            t_concat_sec = round(time.monotonic() - t_concat_start, 2)
        else:
            # Fused single-pass concat + BGM amix in one FFmpeg command (no merged_raw.mp4 write+read)
            bgm_cmd = [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-stream_loop",
                "-1",
                "-i",
                str(Path(bgm_file).expanduser().resolve()),
                "-filter_complex",
                (
                    f"[1:a]volume={bgm_volume:.2f}[bgm];"
                    f"[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=2,"
                    f"loudnorm=I=-16:TP=-1.5:LRA=11[aout]"
                ),
                "-map",
                "0:v:0",
                "-map",
                "[aout]",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-shortest",
                "-threads",
                str(threads),
                str(out_video),
            ]
            subprocess.run(
                bgm_cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=True,
                timeout=1800,
            )
            t_concat_sec = round(time.monotonic() - t_concat_start, 2)
            t_burn_sec = 0.0
    else:
        merged_video = work / "merged_raw.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c",
                "copy",
                str(merged_video),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
            timeout=1800,
        )
        t_concat_sec = round(time.monotonic() - t_concat_start, 2)

        # Build final post-processing filter graph (optional subtitle mask, subtitle burn-in, BGM mix)
        t_burn_start = time.monotonic()
        raw_ost0_spans: List[Tuple[float, float]] = [
            (int(c["start_ms"]) / 1000.0, (int(c["start_ms"]) + int(c["duration_ms"])) / 1000.0)
            for c in clip_manifest
            if int(c.get("ost", 0)) == 0 and int(c.get("duration_ms") or 0) > 0
        ]
        merged_ost0_spans: List[Tuple[float, float]] = []
        for s_t, e_t in sorted(raw_ost0_spans):
            if merged_ost0_spans and s_t <= merged_ost0_spans[-1][1] + 0.05:
                merged_ost0_spans[-1] = (merged_ost0_spans[-1][0], max(merged_ost0_spans[-1][1], e_t))
            else:
                merged_ost0_spans.append((s_t, e_t))
        ost0_mask_ranges = [f"between(t,{s_t:.3f},{e_t:.3f})" for s_t, e_t in merged_ost0_spans]
        apply_two_pass_mask = bool(subtitle_mask_enabled and (subtitle_mask_all or ost0_mask_ranges))
        need_video_filter = bool(apply_two_pass_mask or (subtitle_enabled and subtitle_cues))

        if not need_video_filter and not has_bgm:
            shutil.copy2(merged_video, out_video)
        else:
            inputs = ["-i", str(merged_video)]
            if has_bgm:
                inputs.extend(["-stream_loop", "-1", "-i", str(Path(bgm_file).expanduser().resolve())])

            filter_parts: List[str] = []
            v_map = "0:v:0"
            if need_video_filter:
                v_curr = "[0:v]"
                if apply_two_pass_mask:
                    first_meta = next(iter(video_meta_cache.values()), {})
                    mx, my, mw, mh, blur = _resolve_subtitle_mask_geometry(
                        width,
                        height,
                        mask_y=subtitle_mask_y,
                        mask_height=subtitle_mask_height,
                        mask_blur=subtitle_mask_blur,
                        src_width=int(first_meta.get("width") or 0),
                        src_height=int(first_meta.get("height") or 0),
                        video_y=effective_video_y,
                        auto_bottom_bar=effective_auto_bottom_bar,
                        no_upscale=no_upscale,
                    )
                    boxblur_expr = _build_boxblur_filter(mw, mh, blur)
                    if subtitle_mask_all:
                        overlay_filter = f"[base][blurred]overlay={mx}:{my}[vmasked]"
                    else:
                        enable_expr = _build_balanced_enable_expr(ost0_mask_ranges)
                        overlay_filter = f"[base][blurred]overlay={mx}:{my}:enable='{enable_expr}'[vmasked]"
                    filter_parts.append(
                        f"{v_curr}split[base][toblur];"
                        f"[toblur]crop={mw}:{mh}:{mx}:{my},{boxblur_expr}[blurred];"
                        f"{overlay_filter}"
                    )
                    v_curr = "[vmasked]"
                if subtitle_enabled and subtitle_cues:
                    escaped_ass = _escape_ffmpeg_filter_path(str(ass_path))
                    if cjk_fonts_dir:
                        escaped_fdir = _escape_ffmpeg_filter_path(cjk_fonts_dir)
                        ass_expr = f"ass=filename='{escaped_ass}':fontsdir='{escaped_fdir}'"
                    else:
                        ass_expr = f"ass='{escaped_ass}'"
                    filter_parts.append(f"{v_curr}{ass_expr},format=yuv420p[vout]")
                    v_map = "[vout]"
                else:
                    filter_parts.append(f"{v_curr}format=yuv420p[vout]")
                    v_map = "[vout]"

            a_map = "0:a:0"
            if has_bgm:
                filter_parts.append(
                    f"[1:a]volume={bgm_volume:.2f}[bgm];"
                    f"[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=2,loudnorm=I=-16:TP=-1.5:LRA=11[aout]"
                )
                a_map = "[aout]"

            def _build_two_pass_cmd(_use_hw: bool, enc_args: Sequence[str]) -> List[str]:
                cmd = ["ffmpeg", "-y", *inputs]
                if filter_parts:
                    cmd.extend(["-filter_complex", ";".join(filter_parts)])
                cmd.extend(["-map", v_map, "-map", a_map])
                if need_video_filter:
                    cmd.extend(enc_args)
                else:
                    cmd.extend(["-c:v", "copy"])
                cmd.extend(["-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest", "-threads", str(threads), str(out_video)])
                return cmd

            if need_video_filter:
                _run_encode_with_vt_fallback(
                    _build_two_pass_cmd,
                    video_enc_args=video_enc_args,
                    try_hwaccel=False,
                    timeout=1800,
                )
            else:
                subprocess.run(
                    _build_two_pass_cmd(False, video_enc_args),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=1800,
                )
        t_burn_sec = round(time.monotonic() - t_burn_start, 2)

    fmt_dur, v_dur, a_dur = _probe_stream_durations(out_video)
    streams_valid = bool(v_dur > 0 and a_dur > 0)
    av_delta = round(abs(v_dur - a_dur), 3) if streams_valid else round(max(v_dur, a_dur), 3)
    expected_dur = timeline_ms / 1000.0
    timeline_delta = round(abs(v_dur - expected_dur), 3) if v_dur > 0 else round(expected_dur, 3)
    timeline_tol = max(0.35, 0.005 * len(clip_manifest))
    timeline_ok = (len(clip_manifest) == 0) or (v_dur > 0 and timeline_delta <= timeline_tol)
    ost0_gaps = [
        int(c["duration_ms"]) - int(c["tts_dur_ms"])
        for c in clip_manifest
        if int(c.get("ost", 0)) == 0 and int(c.get("tts_dur_ms", 0)) > 0
    ]
    max_tail_gap_ms = max(ost0_gaps) if ost0_gaps else 0
    over_500_count = sum(1 for g in ost0_gaps if abs(g) > 500)
    sync_audit = {
        "passed": bool(streams_valid and av_delta <= 0.25 and over_500_count == 0 and timeline_ok),
        "video_duration_seconds": round(v_dur, 3),
        "audio_duration_seconds": round(a_dur, 3),
        "expected_duration_seconds": round(expected_dur, 3),
        "av_delta_seconds": av_delta,
        "timeline_delta_seconds": timeline_delta,
        "ost0_clip_count": len(ost0_gaps),
        "ost0_max_tail_gap_ms": max_tail_gap_ms,
        "ost0_tail_gap_over_500ms_count": over_500_count,
    }

    ost0_ms = sum(int(c["duration_ms"]) for c in clip_manifest if int(c.get("ost", 0)) == 0)
    ost1_ms = sum(int(c["duration_ms"]) for c in clip_manifest if int(c.get("ost", 0)) == 1)
    total_ms_manifest = max(1, ost0_ms + ost1_ms)
    copy_non_ws_chars = sum(
        len(re.sub(r"\s+", "", str(c.get("narration") or "")))
        for c in clip_manifest
        if int(c.get("ost", 0)) == 0
    )
    persisted_options: Dict[str, Any] = {
        "aspect": aspect,
        "quality": quality,
        "video_y": effective_video_y,
        "framing_mode": framing_mode,
        "font_name": effective_font_name,
        "fonts_dir": cjk_fonts_dir,
        "font_size": font_size,
        "font_size_effective": resolved_fs,
        "subtitle_enabled": subtitle_enabled,
        "subtitle_mask_enabled": subtitle_mask_enabled,
        "subtitle_mask_y": subtitle_mask_y,
        "subtitle_mask_height": subtitle_mask_height,
        "subtitle_mask_blur": int(subtitle_mask_blur or 0),
        "subtitle_mask_all": bool(subtitle_mask_all),
        "has_hardcoded_subtitles": bool(has_hardcoded_subtitles),
        "auto_bottom_bar": effective_auto_bottom_bar,
        "single_line_subtitles": bool(single_line_subs),
        "no_upscale": no_upscale,
        "single_pass": single_pass_active,
        "tts_workers": resolved_tts_workers,
        "clip_workers": resolved_clip_workers,
        "tts_volume": tts_volume,
        "original_volume": original_volume,
        "tts_raw_unscaled": bool(abs(float(tts_atempo_rate) - 1.0) > 0.01),
        **(render_options or {}),
    }
    summary_stats = {
        "clip_count": len(clip_manifest),
        "ost0_clip_count": sum(1 for c in clip_manifest if int(c.get("ost", 0)) == 0),
        "ost1_clip_count": sum(1 for c in clip_manifest if int(c.get("ost", 0)) == 1),
        "ost1_ratio_percent": round((ost1_ms / total_ms_manifest) * 100.0, 1),
        "copy_non_ws_chars": copy_non_ws_chars,
    }

    ost0_clips_m = [c for c in clip_manifest if int(c.get("ost", 0)) == 0]
    ost0_slowdown_count = sum(1 for c in ost0_clips_m if float(c.get("slowdown_factor", 1.0)) > 1.05)
    ost0_freeze_pad_count = sum(1 for c in ost0_clips_m if int(c.get("freeze_pad_ms", 0)) > 50)
    ost0_ratio_entries = [
        (
            round(int(c.get("tts_dur_ms", 0)) / max(1, int(c.get("source_dur_ms", 1))), 2),
            int(c.get("_id", 0)),
            round(int(c.get("source_dur_ms", 0)) / 1000.0, 2),
            round(int(c.get("tts_dur_ms", 0)) / 1000.0, 2),
            int(c.get("freeze_pad_ms", 0)),
        )
        for c in ost0_clips_m
        if int(c.get("tts_dur_ms", 0)) > 0
    ]
    ost0_ratios = [e[0] for e in ost0_ratio_entries]
    heavy_trim_count = sum(
        1
        for c in ost0_clips_m
        if int(c.get("tts_dur_ms", 0)) > 0
        and int(c.get("source_dur_ms", 0)) >= 4000
        and (int(c.get("source_dur_ms", 0)) - int(c.get("tts_dur_ms", 0))) >= 1500
        and (int(c.get("tts_dur_ms", 0)) / max(1, int(c.get("source_dur_ms", 1)))) < 0.70
    )
    worst_clips = [
        {
            "_id": e[1],
            "tts_src_ratio": e[0],
            "source_sec": e[2],
            "tts_sec": e[3],
            "freeze_pad_ms": e[4],
        }
        for e in sorted(ost0_ratio_entries, key=lambda x: x[0], reverse=True)[:5]
    ]
    pacing_audit = {
        "ost0_slowdown_count": ost0_slowdown_count,
        "ost0_freeze_pad_count": ost0_freeze_pad_count,
        "heavy_trim_count": heavy_trim_count,
        "max_tts_src_ratio": max(ost0_ratios) if ost0_ratios else 0.0,
        "worst_clips": worst_clips,
    }
    render_gates = {
        "sync_passed": bool(sync_audit["passed"]),
        "zero_freeze_passed": bool(ost0_freeze_pad_count == 0),
        "framing_valid": bool(framing_valid),
        "all_passed": bool(sync_audit["passed"] and ost0_freeze_pad_count == 0 and framing_valid),
    }
    timings_sec = {
        "tts_and_clip_pool": t_pool_sec,
        "concat": t_concat_sec,
        "subtitle_burn": t_burn_sec,
        "qa_extract": 0.0,
        "total": round(time.monotonic() - t_render_start, 2),
    }

    manifest_path = work / "render_manifest.json"
    render_qa_payload: Optional[Dict[str, Any]] = None
    if qa_output_dir:
        t_qa_start = time.monotonic()
        render_qa_payload = build_stage5_render_qa(
            str(out_video),
            qa_output_dir,
            subtitles_path=str(srt_path) if srt_path.exists() else "",
            clip_manifest=clip_manifest,
            sync_audit=sync_audit,
            sample_count=qa_sample_count,
        )
        timings_sec["qa_extract"] = round(time.monotonic() - t_qa_start, 2)
        timings_sec["total"] = round(time.monotonic() - t_render_start, 2)

    telemetry = compute_render_telemetry(
        script_items,
        clip_manifest,
        tts_cache_dir=str(cache_root) if cache_root is not None else "",
        tts_cache_hits=tts_cache_hits,
        tts_cache_misses=tts_cache_misses,
        tts_reuse_hits=tts_reuse_hits,
        voice_rate=cache_speed,
    )
    final_duration_sec = round(fmt_dur or probe_media_duration(out_video), 3)
    telemetry_summary = (
        f"[RENDER-SUMMARY] clips={len(clip_manifest)} dur={final_duration_sec:.1f}s "
        f"tts_cache={tts_cache_hits}/{tts_cache_hits + tts_cache_misses} "
        f"cps(mean={telemetry['actual_cps_mean']:.2f}, p10={telemetry['actual_cps_p10']:.2f}) "
        f"ost(pred={telemetry['ost_ratio_predicted']:.1f}%, actual={telemetry['ost_ratio_actual']:.1f}%) "
        f"freeze={len(telemetry['freeze_frame_ids'])} heavy_trim={heavy_trim_count} mask={subtitle_mask_enabled}"
    )
    print(telemetry_summary, file=sys.stderr)

    manifest_path.write_text(
        json.dumps(
            {
                "video_path": str(out_video),
                "subtitle_path": str(srt_path),
                "ass_path": str(ass_path),
                "duration_seconds": final_duration_sec,
                "resolution": f"{width}x{height}",
                "font_size_effective": resolved_fs,
                "render_options": persisted_options,
                "summary": summary_stats,
                "sync_audit": sync_audit,
                "pacing_audit": pacing_audit,
                "render_gates": render_gates,
                "telemetry": telemetry,
                "telemetry_summary": telemetry_summary,
                "timings_sec": timings_sec,
                "clips": clip_manifest,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    result_payload: Dict[str, Any] = {
        "video_path": str(out_video),
        "subtitle_path": str(srt_path),
        "ass_path": str(ass_path),
        "manifest_path": str(manifest_path),
        "duration_seconds": final_duration_sec,
        "resolution": f"{width}x{height}",
        "font_size_effective": resolved_fs,
        "single_pass": single_pass_active,
        "clip_count": len(clip_manifest),
        "render_options": persisted_options,
        "summary": summary_stats,
        "sync_audit": sync_audit,
        "pacing_audit": pacing_audit,
        "render_gates": render_gates,
        "telemetry": telemetry,
        "telemetry_summary": telemetry_summary,
        "timings_sec": timings_sec,
        "clips": clip_manifest,
    }
    if render_qa_payload is not None:
        result_payload["render_qa"] = render_qa_payload
    return result_payload


def _pick_evenly(candidates: Sequence[float], count: int) -> List[float]:
    if count <= 0 or not candidates:
        return []
    if len(candidates) <= count:
        return list(candidates)
    if count == 1:
        return [candidates[len(candidates) // 2]]
    step = (len(candidates) - 1) / float(count - 1)
    return [candidates[int(round(i * step))] for i in range(count)]


def build_stage5_render_qa(
    video_path: str,
    output_dir: str,
    *,
    subtitles_path: str = "",
    clip_manifest: Optional[Sequence[Dict[str, Any]]] = None,
    sync_audit: Optional[Dict[str, Any]] = None,
    sample_count: int = 8,
    cols: int = 2,
    rows: int = 4,
    tile_width: int = 640,
    image_format: str = "jpg",
    jpeg_quality: int = 4,
    max_workers: int = 0,
) -> Dict[str, Any]:
    """One-shot Stage 5 post-render audit: probe streams, select risk-weighted + evenly spaced frames, extract QA sheets."""
    src = Path(video_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"Rendered video not found: {video_path}")

    meta = probe_video(str(src))
    fmt_dur, v_dur, a_dur = _probe_stream_durations(src)
    duration = float(fmt_dur or meta.get("duration_seconds") or 0.0)
    streams_valid = bool(v_dur > 0 and a_dur > 0)
    av_delta = round(abs(v_dur - a_dur), 3) if streams_valid else round(max(v_dur, a_dur), 3)

    effective_audit: Dict[str, Any]
    if sync_audit:
        effective_audit = dict(sync_audit)
    else:
        effective_audit = {
            "passed": bool(streams_valid and av_delta <= 0.25),
            "video_duration_seconds": round(v_dur, 3),
            "audio_duration_seconds": round(a_dur, 3),
            "av_delta_seconds": av_delta,
        }

    n_samples = max(2, int(sample_count))
    ost0_mids: List[float] = []
    ost1_mids: List[float] = []
    ost0_risk_candidates: List[Tuple[int, float]] = []
    manifest_risk_candidates: List[Tuple[int, float]] = []
    ts_to_ost: Dict[float, int] = {}
    clip_ranges: List[Tuple[int, int, int]] = []
    has_subtitles = bool(subtitles_path and Path(subtitles_path).expanduser().exists())

    if clip_manifest:
        cursor_ms = 0
        for clip in clip_manifest:
            clip_start_ms = int(clip["start_ms"]) if clip.get("start_ms") is not None else cursor_ms
            dur_ms = max(100, int(clip.get("duration_ms", 0)))
            clip_end_ms = clip_start_ms + dur_ms
            ost_val = 1 if int(clip.get("ost", 0)) == 1 else 0
            clip_ranges.append((clip_start_ms, clip_end_ms, ost_val))
            mid_sec = round(min(max(0.2, (clip_start_ms + dur_ms * 0.5) / 1000.0), max(0.2, duration - 0.2)), 2)
            if ost_val == 1:
                ost1_mids.append(mid_sec)
            else:
                ost0_mids.append(mid_sec)
                nar_txt = str(clip.get("narration") or "")
                risk_score = len(re.sub(r"\s+", "", nar_txt)) + 20 * nar_txt.count("\n")
                manifest_risk_candidates.append((risk_score, mid_sec))
                if not has_subtitles:
                    ost0_risk_candidates.append((risk_score, mid_sec))
            ts_to_ost[mid_sec] = ost_val
            cursor_ms = clip_end_ms

    if has_subtitles:
        cues = build_subtitle_index(read_subtitle_text(Path(subtitles_path).expanduser().resolve()), [str(src)])
        for cue in cues:
            mid_sec = round(min(max(0.2, (cue.start_ms + cue.end_ms) / 2000.0), max(0.2, duration - 0.2)), 2)
            cue_txt = str(getattr(cue, "text", "") or "")
            risk_score = len(re.sub(r"\s+", "", cue_txt)) + 20 * cue_txt.count("\n")
            ost0_risk_candidates.append((risk_score, mid_sec))
            if not clip_manifest:
                clip_ranges.append((cue.start_ms, cue.end_ms, 0))
                ost0_mids.append(mid_sec)
                ts_to_ost[mid_sec] = 0
            elif mid_sec not in ts_to_ost:
                ts_to_ost[mid_sec] = 0
        if not ost0_risk_candidates and manifest_risk_candidates:
            ost0_risk_candidates.extend(manifest_risk_candidates)
        if not clip_manifest:
            # Detect gaps >= 3s between subtitle cues (typical OST=1 raw-dialogue windows)
            for idx in range(len(cues) - 1):
                gap_ms = cues[idx + 1].start_ms - cues[idx].end_ms
                if gap_ms >= 3000:
                    clip_ranges.append((cues[idx].end_ms, cues[idx + 1].start_ms, 1))
                    gap_mid = round((cues[idx].end_ms + cues[idx + 1].start_ms) / 2000.0, 2)
                    if 0.2 < gap_mid < max(0.3, duration - 0.2):
                        ost1_mids.append(gap_mid)
                        ts_to_ost[gap_mid] = 1

    # U-11 risk-weighted QA: sample 4 highest-risk OST=0 cues (longest/densest text) + 4 evenly spaced frames
    picked: List[float] = []
    risk_ts_set: set[float] = set()
    high_risk_target = min(4, max(1, n_samples // 2))
    if ost0_risk_candidates:
        for _score, cand_ts in sorted(ost0_risk_candidates, key=lambda x: (-x[0], x[1])):
            if len(picked) >= high_risk_target:
                break
            if all(abs(cand_ts - u) >= 0.4 for u in picked):
                picked.append(cand_ts)
                risk_ts_set.add(cand_ts)

    remaining_slots = max(0, n_samples - len(picked))
    if remaining_slots > 0 and (ost0_mids or ost1_mids):
        avail_ost1 = [t for t in ost1_mids if all(abs(t - u) >= 0.4 for u in picked)]
        avail_ost0 = [t for t in ost0_mids if all(abs(t - u) >= 0.4 for u in picked)]
        ost1_target = min(len(avail_ost1), max(1 if avail_ost1 else 0, remaining_slots // 2))
        for t in _pick_evenly(avail_ost1, ost1_target):
            if all(abs(t - u) >= 0.4 for u in picked):
                picked.append(t)
        rem2 = max(0, n_samples - len(picked))
        for t in _pick_evenly(avail_ost0, rem2):
            if all(abs(t - u) >= 0.4 for u in picked):
                picked.append(t)

    def _infer_ost_at(ts_sec: float) -> int:
        if ts_sec in ts_to_ost:
            return ts_to_ost[ts_sec]
        ts_ms = int(round(ts_sec * 1000))
        for s_ms, e_ms, ost_v in clip_ranges:
            if s_ms <= ts_ms < e_ms:
                return ost_v
        return 0

    # Deduplicate and top up evenly across video if fewer than requested
    unique_ts = sorted({round(t, 2) for t in picked if 0.0 <= t <= max(0.1, duration)})
    if len(unique_ts) < min(n_samples, max(2, int(duration))):
        fallback_n = max(2, n_samples)
        step = duration / (fallback_n + 1) if duration > 0 else 0.5
        for i in range(fallback_n):
            cand = round(step * (i + 1), 2)
            if all(abs(cand - u) >= 0.4 for u in unique_ts):
                unique_ts.append(cand)
                if cand not in ts_to_ost:
                    ts_to_ost[cand] = _infer_ost_at(cand)
            if len(unique_ts) >= n_samples:
                break
    unique_ts = sorted(unique_ts)[:n_samples]

    timestamp_labels = {
        ts: ("[OST=1 原声]" if ts_to_ost.get(ts, 0) == 1 else "[OST=0]")
        for ts in unique_ts
    }
    sheet_details = extract_contact_sheets(
        str(src),
        output_dir,
        timestamps=unique_ts,
        cols=cols,
        rows=rows,
        subtitles_path=subtitles_path,
        tile_width=tile_width,
        image_format=image_format,
        jpeg_quality=jpeg_quality,
        max_workers=max_workers,
        timestamp_labels=timestamp_labels,
        meta=meta,
    )

    return {
        "video_path": str(src),
        "resolution": f"{meta.get('width', 0)}x{meta.get('height', 0)}",
        "duration_seconds": round(duration, 3),
        "video_codec": meta.get("video_codec", ""),
        "audio_codec": meta.get("audio_codec", ""),
        "sync_audit": effective_audit,
        "sampled_timestamps": unique_ts,
        "sampled_frames": [
            {
                "timestamp": ts,
                "ost": ts_to_ost.get(ts, 0),
                "high_risk": ts in risk_ts_set,
                "note": "original_sound" if ts_to_ost.get(ts, 0) == 1 else "narration",
            }
            for ts in unique_ts
        ],
        "sheet_count": len(sheet_details),
        "sheets": [s["sheet_path"] for s in sheet_details],
        "sheet_details": sheet_details,
    }
