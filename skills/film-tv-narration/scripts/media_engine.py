#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Pure FFmpeg/FFprobe standalone video clipping, mixing, subtitle burn-in, and rendering engine."""

from __future__ import annotations

import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from subtitle_engine import ms_to_timestamp, parse_script_timestamp_range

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
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(result.stdout or "{}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return {
        "path": str(path),
        "filename": path.name,
        "duration_seconds": round(float(fmt.get("duration", 0.0) or 0.0), 3),
        "size_bytes": int(fmt.get("size", 0) or 0),
        "width": int(video_stream.get("width", 0) or 0),
        "height": int(video_stream.get("height", 0) or 0),
        "fps": video_stream.get("avg_frame_rate", ""),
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
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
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
            capture_output=True,
            text=True,
            check=True,
        )
        extracted.append({"timestamp_seconds": ts, "path": str(frame_path)})
    return extracted


def _escape_ffmpeg_filter_path(path: str) -> str:
    return path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _write_narration_srt(cues: Sequence[Tuple[int, int, str]], srt_path: Path) -> Path:
    blocks: List[str] = []
    for idx, (start_ms, end_ms, text) in enumerate(cues, start=1):
        clean_text = str(text or "").strip()
        if not clean_text or end_ms <= start_ms:
            continue
        blocks.append(f"{idx}\n{ms_to_timestamp(start_ms)} --> {ms_to_timestamp(end_ms)}\n{clean_text}")
    srt_path.parent.mkdir(parents=True, exist_ok=True)
    srt_path.write_text("\n\n".join(blocks) + ("\n" if blocks else ""), encoding="utf-8")
    return srt_path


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
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _video_encoder_args() -> List[str]:
    """Select macOS hardware encoder when available, otherwise fall back to libx264."""
    if _has_videotoolbox_encoder():
        return ["-c:v", "h264_videotoolbox", "-q:v", "65", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]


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


def _render_single_clip(
    *,
    idx: int,
    item: Dict[str, Any],
    src_video: str,
    meta: Dict[str, Any],
    clips_dir: Path,
    audio_dir: Path,
    scale_vf: str,
    tts_volume: float,
    original_volume: float,
    threads: int,
    video_enc_args: Sequence[str],
) -> Dict[str, Any]:
    """Render one normalized OST=0 or OST=1 clip and probe its exact duration."""
    src_duration = float(meta["duration_seconds"])
    has_audio = bool(meta["has_audio"])

    start_ms, end_ms, _ = parse_script_timestamp_range(item["timestamp"])
    start_sec = max(0.0, start_ms / 1000.0)
    clip_dur = max(0.2, (end_ms - start_ms) / 1000.0)
    ost = int(item.get("OST", 0))
    narration = str(item.get("narration") or "").strip()
    clip_out = clips_dir / f"clip_{idx:04d}.mp4"

    if ost == 0:
        tts_file = audio_dir / f"tts_{idx:04d}.mp3"
        tts_dur = max(0.2, probe_media_duration(tts_file))
        target_dur = (
            min(max(clip_dur, tts_dur), max(0.2, src_duration - start_sec))
            if src_duration > start_sec
            else tts_dur
        )
        pad_extra = max(0.0, tts_dur - target_dur)
        vf_chain = scale_vf
        if pad_extra > 0.05:
            vf_chain = f"{scale_vf},tpad=stop_mode=clone:stop_duration={pad_extra:.3f}"

        final_clip_dur = max(target_dur, tts_dur)
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start_sec:.3f}",
            "-t",
            f"{target_dur:.3f}",
            "-i",
            src_video,
            "-i",
            str(tts_file),
            "-vf",
            vf_chain,
            "-af",
            f"volume={tts_volume:.2f},apad=whole_dur={final_clip_dur:.3f}",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-t",
            f"{final_clip_dur:.3f}",
            *video_enc_args,
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-threads",
            str(threads),
            str(clip_out),
        ]
        subprocess.run(cmd, capture_output=True, text=True, check=True)
        actual_dur_ms = int(round(probe_media_duration(clip_out) * 1000))
        return {
            "idx": idx,
            "_id": item.get("_id", idx),
            "ost": 0,
            "clip_out": clip_out,
            "tts_path": str(tts_file),
            "actual_dur_ms": actual_dur_ms,
            "narration": narration,
        }

    target_dur = min(clip_dur, max(0.2, src_duration - start_sec)) if src_duration > start_sec else clip_dur
    if has_audio:
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start_sec:.3f}",
            "-t",
            f"{target_dur:.3f}",
            "-i",
            src_video,
            "-vf",
            scale_vf,
            "-af",
            f"volume={original_volume:.2f}",
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            *video_enc_args,
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-threads",
            str(threads),
            str(clip_out),
        ]
    else:
        cmd = [
            "ffmpeg",
            "-y",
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
            "-vf",
            scale_vf,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-shortest",
            *video_enc_args,
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-threads",
            str(threads),
            str(clip_out),
        ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    actual_dur_ms = int(round(probe_media_duration(clip_out) * 1000))
    return {
        "idx": idx,
        "_id": item.get("_id", idx),
        "ost": 1,
        "clip_out": clip_out,
        "tts_path": "",
        "actual_dur_ms": actual_dur_ms,
        "narration": "",
    }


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
    font_name: str = "Hiragino Sans GB",
    font_size: int = 18,
    threads: int = 0,
    no_upscale: bool = False,
) -> Dict[str, Any]:
    """Pure-FFmpeg end-to-end Film & TV Narration renderer with hardware encoding & concurrent stages."""
    out_video = Path(output_video_path).expanduser().resolve()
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

    if no_upscale:
        scale_vf = (
            f"scale='min({width},iw)':'min({height},ih)':force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={target_fps},format=yuv420p"
        )
    else:
        scale_vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1,fps={target_fps},format=yuv420p"
        )

    # Stage A: Concurrent TTS synthesis for all OST=0 narration items
    tts_tasks: List[Tuple[str, Path]] = []
    for idx, item in enumerate(script_items, start=1):
        if int(item.get("OST", 0)) == 0:
            tts_tasks.append((str(item.get("narration") or "").strip(), audio_dir / f"tts_{idx:04d}.mp3"))

    if tts_tasks:
        with ThreadPoolExecutor(max_workers=4) as tts_pool:
            futures = [tts_pool.submit(tts_synthesizer, text, out_path) for text, out_path in tts_tasks]
            for fut in futures:
                fut.result()

    # Stage B: Concurrent FFmpeg clip rendering
    clip_results: List[Dict[str, Any]] = []
    if script_items:
        with ThreadPoolExecutor(max_workers=4) as clip_pool:
            clip_futures = []
            for idx, item in enumerate(script_items, start=1):
                src_video = _resolve_video_for_item(item, video_paths)
                clip_futures.append(
                    clip_pool.submit(
                        _render_single_clip,
                        idx=idx,
                        item=item,
                        src_video=src_video,
                        meta=video_meta_cache[src_video],
                        clips_dir=clips_dir,
                        audio_dir=audio_dir,
                        scale_vf=scale_vf,
                        tts_volume=tts_volume,
                        original_volume=original_volume,
                        threads=threads,
                        video_enc_args=video_enc_args,
                    )
                )
            clip_results = [fut.result() for fut in clip_futures]
            clip_results.sort(key=lambda r: int(r["idx"]))

    # Stage C: Deterministic sequential timeline assembly
    rendered_clips: List[Path] = []
    subtitle_cues: List[Tuple[int, int, str]] = []
    timeline_ms = 0
    clip_manifest: List[Dict[str, Any]] = []
    for res in clip_results:
        actual_dur_ms = int(res["actual_dur_ms"])
        if int(res["ost"]) == 0:
            subtitle_cues.append((timeline_ms, timeline_ms + actual_dur_ms, str(res["narration"])))
        clip_manifest.append(
            {
                "_id": res["_id"],
                "ost": res["ost"],
                "clip_path": str(res["clip_out"]),
                "tts_path": str(res["tts_path"]),
                "start_ms": timeline_ms,
                "duration_ms": actual_dur_ms,
                "narration": str(res["narration"]),
            }
        )
        rendered_clips.append(res["clip_out"])
        timeline_ms += actual_dur_ms

    # Concatenate normalized clip segments
    concat_list = work / "concat_list.txt"
    concat_list.write_text(
        "\n".join(f"file '{str(p).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'" for p in rendered_clips)
        + "\n",
        encoding="utf-8",
    )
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
        capture_output=True,
        text=True,
        check=True,
    )

    srt_path = _write_narration_srt(subtitle_cues, work / "narration.srt")

    # Build final post-processing filter graph (optional subtitle mask, subtitle burn-in, BGM mix)
    has_bgm = bool(bgm_file and Path(bgm_file).expanduser().exists())
    need_video_filter = bool(subtitle_mask_enabled or (subtitle_enabled and subtitle_cues))

    if not need_video_filter and not has_bgm:
        out_video.write_bytes(merged_video.read_bytes())
    else:
        inputs = ["-i", str(merged_video)]
        if has_bgm:
            inputs.extend(["-stream_loop", "-1", "-i", str(Path(bgm_file).expanduser().resolve())])

        filter_parts: List[str] = []
        v_map = "0:v:0"
        if need_video_filter:
            v_curr = "[0:v]"
            if subtitle_mask_enabled:
                is_portrait = height > width
                mx = int(width * (0.08 if is_portrait else 0.10))
                my = int(height * (0.79 if is_portrait else 0.78))
                mw = int(width * (0.84 if is_portrait else 0.80))
                mh = int(height * (0.16 if is_portrait else 0.14))
                blur = 20 if is_portrait else 14
                filter_parts.append(
                    f"{v_curr}split[base][toblur];"
                    f"[toblur]crop={mw}:{mh}:{mx}:{my},boxblur={blur}:1[blurred];"
                    f"[base][blurred]overlay={mx}:{my}[vmasked]"
                )
                v_curr = "[vmasked]"
            if subtitle_enabled and subtitle_cues:
                escaped_srt = _escape_ffmpeg_filter_path(str(srt_path))
                style = f"FontName={font_name},FontSize={font_size},PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,Outline=1.5,Alignment=2,MarginV=14"
                filter_parts.append(f"{v_curr}subtitles='{escaped_srt}':force_style='{style}'[vout]")
                v_map = "[vout]"
            else:
                v_map = v_curr

        a_map = "0:a:0"
        if has_bgm:
            filter_parts.append(
                f"[1:a]volume={bgm_volume:.2f}[bgm];"
                f"[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=2,loudnorm=I=-16:TP=-1.5:LRA=11[aout]"
            )
            a_map = "[aout]"

        cmd = ["ffmpeg", "-y", *inputs]
        if filter_parts:
            cmd.extend(["-filter_complex", ";".join(filter_parts)])
        cmd.extend(["-map", v_map, "-map", a_map])
        if need_video_filter:
            cmd.extend(video_enc_args)
        else:
            cmd.extend(["-c:v", "copy"])
        cmd.extend(["-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest", "-threads", str(threads), str(out_video)])
        subprocess.run(cmd, capture_output=True, text=True, check=True)

    return {
        "video_path": str(out_video),
        "subtitle_path": str(srt_path),
        "duration_seconds": round(probe_media_duration(out_video), 3),
        "resolution": f"{width}x{height}",
        "clip_count": len(clip_manifest),
        "clips": clip_manifest,
    }
