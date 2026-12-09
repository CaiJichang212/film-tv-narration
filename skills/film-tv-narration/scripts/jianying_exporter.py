#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Standalone plaintext Jianying (CapCut) draft exporter with zero NarratoAI repo dependency."""

from __future__ import annotations

import json
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Sequence

from media_engine import resolve_resolution


def _us(ms: int) -> int:
    return max(0, int(ms) * 1000)


def export_plaintext_jianying_draft(
    *,
    draft_root_dir: str | Path,
    draft_name: str,
    clips: Sequence[Dict[str, Any]],
    aspect: str = "16:9",
    quality: str = "1080p",
) -> Dict[str, Any]:
    """Export rendered clip manifest (video clips, TTS audio, narration text) to a Jianying draft folder."""
    root = Path(draft_root_dir).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"Jianying draft directory does not exist: {root}")

    safe_name = str(draft_name or f"NarratoAI_{int(time.time())}").strip()
    draft_dir = root / safe_name
    media_dir = draft_dir / "media"
    media_dir.mkdir(parents=True, exist_ok=True)

    width, height = resolve_resolution(aspect, quality)
    now_us = int(time.time() * 1_000_000)
    draft_id = str(uuid.uuid4()).upper()

    video_materials: List[Dict[str, Any]] = []
    audio_materials: List[Dict[str, Any]] = []
    text_materials: List[Dict[str, Any]] = []

    video_segments: List[Dict[str, Any]] = []
    audio_segments: List[Dict[str, Any]] = []
    text_segments: List[Dict[str, Any]] = []

    total_duration_us = 0

    for idx, clip in enumerate(clips, start=1):
        start_us = _us(int(clip.get("start_ms", 0)))
        dur_us = _us(int(clip.get("duration_ms", 0)))
        if dur_us <= 0:
            continue
        total_duration_us = max(total_duration_us, start_us + dur_us)

        src_clip = Path(clip["clip_path"]).expanduser().resolve()
        dst_clip = media_dir / f"clip_{idx:04d}{src_clip.suffix or '.mp4'}"
        shutil.copy2(src_clip, dst_clip)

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
                "volume": 1.0 if int(clip.get("ost", 0)) == 1 else 0.0,
            }
        )

        raw_tts_ms = int(clip.get("tts_dur_ms") or 0)
        tts_dur_us = min(dur_us, _us(raw_tts_ms)) if raw_tts_ms > 0 else dur_us

        tts_path = str(clip.get("tts_path") or "").strip()
        if tts_path and Path(tts_path).exists():
            src_audio = Path(tts_path).expanduser().resolve()
            dst_audio = media_dir / f"tts_{idx:04d}{src_audio.suffix or '.mp3'}"
            shutil.copy2(src_audio, dst_audio)
            a_mat_id = str(uuid.uuid4()).upper()
            audio_materials.append(
                {
                    "id": a_mat_id,
                    "type": "extract_music",
                    "path": str(dst_audio),
                    "name": dst_audio.name,
                    "duration": tts_dur_us,
                }
            )
            audio_segments.append(
                {
                    "id": str(uuid.uuid4()).upper(),
                    "material_id": a_mat_id,
                    "source_timerange": {"start": 0, "duration": tts_dur_us},
                    "target_timerange": {"start": start_us, "duration": tts_dur_us},
                    "volume": 1.0,
                }
            )

        narration = str(clip.get("narration") or "").strip()
        if narration:
            t_mat_id = str(uuid.uuid4()).upper()
            text_materials.append(
                {
                    "id": t_mat_id,
                    "type": "subtitle",
                    "content": json.dumps({"text": narration}, ensure_ascii=False),
                }
            )
            text_segments.append(
                {
                    "id": str(uuid.uuid4()).upper(),
                    "material_id": t_mat_id,
                    "target_timerange": {"start": start_us, "duration": tts_dur_us},
                }
            )

    tracks = [
        {"id": str(uuid.uuid4()).upper(), "type": "video", "segments": video_segments},
        {"id": str(uuid.uuid4()).upper(), "type": "audio", "segments": audio_segments},
        {"id": str(uuid.uuid4()).upper(), "type": "text", "segments": text_segments},
    ]

    draft_content = {
        "id": draft_id,
        "name": safe_name,
        "duration": total_duration_us,
        "fps": 30.0,
        "canvas_config": {"width": width, "height": height, "ratio": aspect},
        "materials": {
            "videos": video_materials,
            "audios": audio_materials,
            "texts": text_materials,
        },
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

    (draft_dir / "draft_content.json").write_text(
        json.dumps(draft_content, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (draft_dir / "draft_meta_info.json").write_text(
        json.dumps(draft_meta_info, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return {
        "draft_name": safe_name,
        "draft_path": str(draft_dir),
        "duration_seconds": round(total_duration_us / 1_000_000.0, 3),
        "video_clip_count": len(video_segments),
        "audio_clip_count": len(audio_segments),
        "subtitle_count": len(text_segments),
    }
