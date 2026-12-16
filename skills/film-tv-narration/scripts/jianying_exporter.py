#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Standalone plaintext Jianying (CapCut) draft exporter with zero NarratoAI repo dependency."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from media_engine import _split_subtitle_cues, resolve_resolution
from tts_engine import build_atempo_filter_chain


def _us(ms: int) -> int:
    return max(0, int(ms) * 1000)


def _probe_audio_duration_ms(audio_path: Path) -> int:
    """Return audio duration in milliseconds via ffprobe, or 0 if unavailable/unreadable."""
    if not shutil.which("ffprobe"):
        return 0
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(audio_path),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        val = float((proc.stdout or "").strip())
        return max(0, int(round(val * 1000.0)))
    except Exception:
        return 0


def _synthesize_atempo_audio(src_audio: Path, dst_audio: Path, tempo_rate: float) -> bool:
    """Synthesize an FFmpeg atempo-paced audio file into dst_audio. Returns True on success."""
    filter_chain = build_atempo_filter_chain(tempo_rate)
    if not filter_chain or not shutil.which("ffmpeg"):
        return False
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(src_audio),
                "-af",
                filter_chain,
                str(dst_audio),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        return dst_audio.exists() and dst_audio.stat().st_size > 0
    except Exception:
        if dst_audio.exists():
            try:
                dst_audio.unlink()
            except OSError:
                pass
        return False


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    """Write JSON atomically via temp file + fsync + os.replace."""
    data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    tmp_path = path.parent / f".{path.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with tmp_path.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _prepare_clip_media(
    idx: int,
    clip: Dict[str, Any],
    media_dir: Path,
    *,
    voice_rate: float,
    tts_raw_unscaled: bool,
) -> Dict[str, Any]:
    """Copy video clip and probe/pace/copy TTS audio for one clip (safe for ThreadPoolExecutor)."""
    start_ms = int(clip.get("start_ms", 0))
    dur_ms = int(clip.get("duration_ms", 0))
    start_us = _us(start_ms)
    dur_us = _us(dur_ms)
    is_ost1 = int(clip.get("ost", 0)) == 1

    # Decouple clean video track: prefer clean_clip_path when present and existing
    clean_path_raw = str(clip.get("clean_clip_path") or "").strip()
    used_clean_clip = bool(clean_path_raw and Path(clean_path_raw).expanduser().is_file())
    if used_clean_clip:
        src_clip = Path(clean_path_raw).expanduser().resolve()
    else:
        raw_clip_path = str(clip.get("clip_path") or "").strip()
        if not raw_clip_path:
            raise FileNotFoundError(f"Clip #{idx} is missing both clean_clip_path and clip_path")
        src_clip = Path(raw_clip_path).expanduser().resolve()
        if not src_clip.is_file():
            raise FileNotFoundError(f"Clip #{idx} source video not found: {src_clip}")

    dst_clip = media_dir / f"clip_{idx:04d}{src_clip.suffix or '.mp4'}"
    shutil.copy2(src_clip, dst_clip)

    paced_tts_ms = int(clip.get("tts_dur_ms") or 0)
    clip_unscaled = bool(clip.get("tts_raw_unscaled", tts_raw_unscaled))
    clip_rate = float(clip.get("voice_rate") or voice_rate or 1.0)
    clip_volume = float(clip.get("tts_volume") if clip.get("tts_volume") is not None else 1.0)
    tts_target_us = min(dur_us, _us(paced_tts_ms)) if paced_tts_ms > 0 else dur_us

    audio_info: Optional[Dict[str, Any]] = None
    atempo_synthesized = False
    speed_fallback = False

    tts_path = str(clip.get("tts_path") or "").strip()
    if tts_path and Path(tts_path).expanduser().is_file():
        src_audio = Path(tts_path).expanduser().resolve()
        dst_audio = media_dir / f"tts_{idx:04d}{src_audio.suffix or '.mp3'}"

        # Resolve true unpaced raw audio duration on disk to avoid truncation or double-scaling
        raw_tts_ms = int(clip.get("raw_tts_dur_ms") or 0)
        if raw_tts_ms <= 0:
            raw_tts_ms = _probe_audio_duration_ms(src_audio)
        if raw_tts_ms <= 0:
            if clip_unscaled and abs(clip_rate - 1.0) > 0.01 and paced_tts_ms > 0:
                raw_tts_ms = int(round(paced_tts_ms * clip_rate))
            else:
                raw_tts_ms = paced_tts_ms

        # Determine if raw TTS needs tempo pacing to prevent end-of-clip truncation
        effective_tempo = 1.0
        if clip_unscaled and abs(clip_rate - 1.0) > 0.01:
            effective_tempo = clip_rate
        if raw_tts_ms > dur_ms > 0:
            needed_ratio = raw_tts_ms / float(dur_ms)
            if needed_ratio > effective_tempo + 0.01:
                effective_tempo = needed_ratio

        audio_seg_speed = 1.0
        if abs(effective_tempo - 1.0) > 0.01:
            if _synthesize_atempo_audio(src_audio, dst_audio, effective_tempo):
                atempo_synthesized = True
                probed_ms = _probe_audio_duration_ms(dst_audio)
                if probed_ms > 0:
                    paced_ms = probed_ms
                elif raw_tts_ms > 0:
                    paced_ms = int(round(raw_tts_ms / effective_tempo))
                else:
                    paced_ms = dur_ms
                paced_us = min(dur_us, _us(paced_ms)) if paced_ms > 0 else dur_us
                audio_src_us = paced_us
                audio_tgt_us = paced_us
                tts_target_us = paced_us
            else:
                # Safe fallback when FFmpeg is unavailable or audio is synthetic:
                # preserve FULL raw source_timerange and attach metadata speed ratio
                shutil.copy2(src_audio, dst_audio)
                speed_fallback = True
                audio_seg_speed = round(effective_tempo, 4)
                full_src_us = _us(raw_tts_ms) if raw_tts_ms > 0 else _us(int(round(dur_ms * effective_tempo)))
                paced_tgt_ms = int(round(raw_tts_ms / effective_tempo)) if raw_tts_ms > 0 else dur_ms
                audio_src_us = full_src_us
                audio_tgt_us = min(dur_us, _us(paced_tgt_ms)) if paced_tgt_ms > 0 else dur_us
                tts_target_us = audio_tgt_us
        else:
            shutil.copy2(src_audio, dst_audio)
            eff_ms = raw_tts_ms if raw_tts_ms > 0 else (paced_tts_ms if paced_tts_ms > 0 else dur_ms)
            audio_src_us = min(dur_us, _us(eff_ms)) if eff_ms > 0 else dur_us
            audio_tgt_us = audio_src_us
            tts_target_us = audio_tgt_us

        audio_info = {
            "dst_audio": dst_audio,
            "audio_src_us": audio_src_us,
            "audio_tgt_us": audio_tgt_us,
            "clip_volume": clip_volume,
            "audio_seg_speed": audio_seg_speed,
            "speed_fallback": speed_fallback,
        }

    return {
        "idx": idx,
        "clip": clip,
        "start_ms": start_ms,
        "dur_ms": dur_ms,
        "start_us": start_us,
        "dur_us": dur_us,
        "is_ost1": is_ost1,
        "used_clean_clip": used_clean_clip,
        "dst_clip": dst_clip,
        "tts_target_us": tts_target_us,
        "audio_info": audio_info,
        "atempo_synthesized": atempo_synthesized,
        "speed_fallback": speed_fallback,
    }


def export_plaintext_jianying_draft(
    *,
    draft_root_dir: str | Path,
    draft_name: str,
    clips: Sequence[Dict[str, Any]],
    aspect: str = "16:9",
    quality: str = "1080p",
    voice_rate: float = 1.0,
    tts_raw_unscaled: bool = False,
    skip_text_if_burned: Optional[bool] = None,
) -> Dict[str, Any]:
    """Export rendered clip manifest (clean video clips, paced TTS audio, OST=0 narration text) to a Jianying draft folder."""
    root = Path(draft_root_dir).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"Jianying draft directory does not exist: {root}")

    raw_name = str(draft_name or f"NarratoAI_{int(time.time())}").strip()
    safe_name = re.sub(r"[\\/]+", "_", raw_name).replace("..", "_").strip("._ ")
    if not safe_name:
        safe_name = f"NarratoAI_{int(time.time())}"
    draft_dir = root / safe_name
    resolved_draft_dir = draft_dir.resolve()
    if not resolved_draft_dir.is_relative_to(root) or resolved_draft_dir == root:
        raise ValueError(
            f"Unsafe Jianying draft path '{draft_dir}' escapes draft root '{root}'"
        )
    draft_dir = resolved_draft_dir
    media_dir = draft_dir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)

    # Auto-detect burned-in clips when skip_text_if_burned is None: default True so single-pass
    # renders (missing clean_clip_path) never produce double subtitles in Jianying.
    effective_skip_text_if_burned = True if skip_text_if_burned is None else bool(skip_text_if_burned)

    width, height = resolve_resolution(aspect, quality)
    now_us = int(time.time() * 1_000_000)
    draft_id = str(uuid.uuid4()).upper()

    video_materials: List[Dict[str, Any]] = []
    audio_materials: List[Dict[str, Any]] = []
    text_materials: List[Dict[str, Any]] = []
    speed_materials: List[Dict[str, Any]] = []

    video_segments: List[Dict[str, Any]] = []
    audio_segments: List[Dict[str, Any]] = []
    text_segments: List[Dict[str, Any]] = []

    total_duration_us = 0
    atempo_synthesized_count = 0
    speed_fallback_count = 0
    burned_fallback_count = 0
    warnings: List[str] = []

    active_clips = [
        (idx, clip)
        for idx, clip in enumerate(clips, start=1)
        if _us(int(clip.get("duration_ms", 0))) > 0
    ]

    prepared_items: List[Dict[str, Any]]
    if len(active_clips) > 1:
        max_workers = min(8, len(active_clips))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [
                pool.submit(
                    _prepare_clip_media,
                    idx,
                    clip,
                    media_dir,
                    voice_rate=voice_rate,
                    tts_raw_unscaled=tts_raw_unscaled,
                )
                for idx, clip in active_clips
            ]
            prepared_items = [fut.result() for fut in futures]
    else:
        prepared_items = [
            _prepare_clip_media(
                idx,
                clip,
                media_dir,
                voice_rate=voice_rate,
                tts_raw_unscaled=tts_raw_unscaled,
            )
            for idx, clip in active_clips
        ]

    for item in prepared_items:
        clip = item["clip"]
        start_ms = item["start_ms"]
        start_us = item["start_us"]
        dur_us = item["dur_us"]
        is_ost1 = item["is_ost1"]
        used_clean_clip = item["used_clean_clip"]
        dst_clip = item["dst_clip"]
        tts_target_us = item["tts_target_us"]

        total_duration_us = max(total_duration_us, start_us + dur_us)
        if not used_clean_clip and not is_ost1:
            burned_fallback_count += 1
        if item["atempo_synthesized"]:
            atempo_synthesized_count += 1
        if item["speed_fallback"]:
            speed_fallback_count += 1

        v_mat_id = str(uuid.uuid4()).upper()
        video_materials.append(
            {
                "id": v_mat_id,
                "type": "video",
                "path": str(dst_clip),
                "material_name": dst_clip.name,
                "duration": dur_us,
                "width": width,
                "height": height,
            }
        )
        video_segments.append(
            {
                "id": str(uuid.uuid4()).upper(),
                "material_id": v_mat_id,
                "source_timerange": {"start": 0, "duration": dur_us},
                "target_timerange": {"start": start_us, "duration": dur_us},
                "volume": 1.0 if is_ost1 else 0.0,
            }
        )

        audio_info = item["audio_info"]
        if audio_info is not None:
            dst_audio = audio_info["dst_audio"]
            audio_src_us = audio_info["audio_src_us"]
            audio_tgt_us = audio_info["audio_tgt_us"]
            clip_volume = audio_info["clip_volume"]
            audio_seg_speed = audio_info["audio_seg_speed"]
            a_mat_id = str(uuid.uuid4()).upper()
            extra_refs: List[str] = []
            if audio_info["speed_fallback"]:
                sp_id = str(uuid.uuid4()).upper()
                speed_materials.append({"id": sp_id, "type": "speed", "speed": audio_seg_speed})
                extra_refs.append(sp_id)

            audio_materials.append(
                {
                    "id": a_mat_id,
                    "type": "extract_music",
                    "path": str(dst_audio),
                    "name": dst_audio.name,
                    "duration": audio_src_us,
                }
            )
            seg_obj: Dict[str, Any] = {
                "id": str(uuid.uuid4()).upper(),
                "material_id": a_mat_id,
                "source_timerange": {"start": 0, "duration": audio_src_us},
                "target_timerange": {"start": start_us, "duration": audio_tgt_us},
                "volume": clip_volume,
                "speed": audio_seg_speed,
            }
            if extra_refs:
                seg_obj["extra_material_refs"] = extra_refs
            audio_segments.append(seg_obj)

        # Editable text subtitle track: OST=0 narration only (skip '播放原片+N' for OST=1)
        narration = str(clip.get("narration") or "").strip()
        skip_burned_text = bool(effective_skip_text_if_burned and not used_clean_clip)
        if not is_ost1 and not skip_burned_text and narration and not narration.startswith("播放原片"):
            cue_dur_ms = max(100, tts_target_us // 1000)
            max_chars = 16 if height > width else 24
            sub_cues = _split_subtitle_cues(
                start_ms,
                start_ms + cue_dur_ms,
                narration,
                max_chars=max_chars,
            )
            if not sub_cues:
                sub_cues = [(start_ms, start_ms + cue_dur_ms, narration)]
            for c_start_ms, c_end_ms, chunk in sub_cues:
                c_text = chunk.replace("\\N", "\n")
                c_start_us = _us(c_start_ms)
                c_dur_us = max(1, _us(c_end_ms - c_start_ms))
                t_mat_id = str(uuid.uuid4()).upper()
                text_materials.append(
                    {
                        "id": t_mat_id,
                        "type": "subtitle",
                        "content": json.dumps({"text": c_text}, ensure_ascii=False),
                    }
                )
                text_segments.append(
                    {
                        "id": str(uuid.uuid4()).upper(),
                        "material_id": t_mat_id,
                        "target_timerange": {"start": c_start_us, "duration": c_dur_us},
                        "clip": {"transform": {"x": 0.0, "y": -0.8}},
                    }
                )

    tracks = [
        {"id": str(uuid.uuid4()).upper(), "type": "video", "segments": video_segments},
        {"id": str(uuid.uuid4()).upper(), "type": "audio", "segments": audio_segments},
        {"id": str(uuid.uuid4()).upper(), "type": "text", "segments": text_segments},
    ]

    materials_obj: Dict[str, Any] = {
        "videos": video_materials,
        "audios": audio_materials,
        "texts": text_materials,
    }
    if speed_materials:
        materials_obj["speeds"] = speed_materials

    draft_content = {
        "id": draft_id,
        "name": safe_name,
        "duration": total_duration_us,
        "fps": 30.0,
        "canvas_config": {"width": width, "height": height, "ratio": aspect},
        "materials": materials_obj,
        "tracks": tracks,
        "platform": {"os": "mac", "app_source": "narratoai-film-narration-plugin"},
    }
    draft_meta_info = {
        "draft_id": draft_id,
        "draft_name": safe_name,
        "draft_fold_path": str(draft_dir),
        "draft_root_path": str(root),
        "tm_draft_create": now_us,
        "tm_draft_modified": now_us,
        "tm_duration": total_duration_us,
    }

    _atomic_write_json(draft_dir / "draft_content.json", draft_content)
    _atomic_write_json(draft_dir / "draft_meta_info.json", draft_meta_info)

    if burned_fallback_count > 0:
        if effective_skip_text_if_burned:
            warnings.append(
                f"{burned_fallback_count} OST=0 clip(s) have empty/missing clean_clip_path and fell back to "
                f"burned-in clip_path; skipped editable text track on those clips (skip_text_if_burned=True). "
                f"Re-render with --two-pass to export clean video + editable subtitles."
            )
        else:
            warnings.append(
                f"{burned_fallback_count} OST=0 clip(s) have empty/missing clean_clip_path and fell back to "
                f"burned-in clip_path while still exporting an editable text track (risk of double subtitles). "
                f"Re-render with --two-pass or pass skip_text_if_burned=True."
            )

    return {
        "draft_name": safe_name,
        "draft_path": str(draft_dir),
        "duration_seconds": round(total_duration_us / 1_000_000.0, 3),
        "video_clip_count": len(video_segments),
        "audio_clip_count": len(audio_segments),
        "subtitle_count": len(text_segments),
        "atempo_synthesized_count": atempo_synthesized_count,
        "speed_fallback_count": speed_fallback_count,
        "burned_fallback_count": burned_fallback_count,
        "skip_text_if_burned_effective": effective_skip_text_if_burned,
        "warnings": warnings,
    }


def export_jianying_from_manifest(
    manifest_path: str | Path,
    draft_root_dir: str | Path,
    draft_name: str = "",
    aspect: str = "",
    quality: str = "",
    skip_text_if_burned: Optional[bool] = None,
) -> Dict[str, Any]:
    """Export a Jianying draft directly from an existing render_manifest.json without re-rendering."""
    mp = Path(manifest_path).expanduser().resolve()
    if not mp.exists():
        raise FileNotFoundError(f"Render manifest not found: {manifest_path}")
    data = json.loads(mp.read_text(encoding="utf-8"))
    clips = data.get("clips")
    if not isinstance(clips, list) or not clips:
        raise ValueError(f"Render manifest contains no clips: {mp}")

    render_opts = data.get("render_options") or {}
    voice_rate = float(render_opts.get("voice_rate") or 1.0)
    tts_raw_unscaled = bool(render_opts.get("tts_raw_unscaled", False))
    eff_aspect = str(aspect or render_opts.get("aspect") or "16:9")
    eff_quality = str(quality or render_opts.get("quality") or "1080p")
    eff_name = str(draft_name or "").strip()
    if not eff_name:
        video_stem = Path(str(data.get("video_path") or "")).stem
        eff_name = f"{video_stem}_draft" if video_stem else f"NarratoAI_{int(time.time())}"

    res = export_plaintext_jianying_draft(
        draft_root_dir=draft_root_dir,
        draft_name=eff_name,
        clips=clips,
        aspect=eff_aspect,
        quality=eff_quality,
        voice_rate=voice_rate,
        tts_raw_unscaled=tts_raw_unscaled,
        skip_text_if_burned=skip_text_if_burned,
    )
    res["manifest_path"] = str(mp)
    return res
