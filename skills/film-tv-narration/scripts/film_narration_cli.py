#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""100% Standalone CLI for the NarratoAI Film & TV Narration Antigravity Plugin (zero external repo dependency)."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from jianying_exporter import export_plaintext_jianying_draft  # noqa: E402
from media_engine import (  # noqa: E402
    extract_contact_sheets,
    extract_frames,
    extract_script_verification_sheets,
    probe_video,
    render_narration_video,
)
from subtitle_engine import (  # noqa: E402
    build_subtitle_index,
    combine_subtitles,
    parse_script_timestamp_range,
    transcribe_video,
    validate_narration_script_items,
)
from tts_engine import synthesize_tts  # noqa: E402
from voice_profile import (  # noqa: E402
    DEFAULT_PROFILE_PATH,
    SUPPORTED_TTS_ENGINES,
    import_from_mimo_env,
    load_mimo_speech_from_env,
    load_voice_profile,
    parse_typed_value,
    redact_profile,
    resolve_effective_voice,
    save_voice_profile,
    update_voice_profile,
)


def _emit(payload: Dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if exit_code != 0:
        sys.exit(exit_code)


def _parse_kv_options(pairs: Optional[List[str]]) -> Dict[str, Any]:
    parsed: Dict[str, Any] = {}
    for item in pairs or []:
        if "=" not in item:
            raise ValueError(f"Invalid --option '{item}': expected key=value format")
        key, raw_val = item.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError(f"Invalid --option '{item}': empty key")
        parsed[key] = parse_typed_value(raw_val)
    return parsed


def _extract_script_items(raw_data: Any) -> List[Dict[str, Any]]:
    if isinstance(raw_data, list):
        return raw_data
    if isinstance(raw_data, dict) and isinstance(raw_data.get("items"), list):
        return raw_data["items"]
    raise ValueError("Script JSON must be a list of clip objects or an object containing an 'items' list")


def cmd_probe(args: argparse.Namespace) -> None:
    videos = [probe_video(v) for v in args.videos]
    _emit({"status": "ok", "count": len(videos), "videos": videos})


def cmd_extract_frames(args: argparse.Namespace) -> None:
    timestamps = [float(t.strip()) for t in args.timestamps.split(",") if t.strip()] if args.timestamps else None
    frames = extract_frames(args.video, args.output_dir, timestamps=timestamps, count=args.count)
    _emit({"status": "ok", "video": str(Path(args.video).expanduser().resolve()), "frames": frames})


def cmd_extract_sheets(args: argparse.Namespace) -> None:
    timestamps = [float(t.strip()) for t in args.timestamps.split(",") if t.strip()] if args.timestamps else None
    sheets = extract_contact_sheets(
        args.video,
        args.output_dir,
        timestamps=timestamps,
        interval_seconds=args.interval,
        start_seconds=args.start,
        end_seconds=args.end,
        cols=args.cols,
        rows=args.rows,
        subtitles_path=args.subtitles,
        tile_width=args.tile_width,
        image_format=args.format,
        jpeg_quality=args.jpeg_quality,
    )
    _emit({"status": "ok", "video": str(Path(args.video).expanduser().resolve()), "sheets": sheets})


def cmd_verify_frames(args: argparse.Namespace) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        _emit({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1)
    script_items = _extract_script_items(json.loads(script_path.read_text(encoding="utf-8")))
    clip_ids = [int(c.strip()) for c in args.clip_ids.split(",") if c.strip()] if args.clip_ids else None
    result = extract_script_verification_sheets(
        script_items=script_items,
        video_paths=args.videos,
        output_dir=args.output_dir,
        clip_ids=clip_ids,
        frames_per_clip=args.frames_per_clip,
        cols=args.cols,
        rows=args.rows,
        tile_width=args.tile_width,
        image_format=args.format,
        jpeg_quality=args.jpeg_quality,
    )
    _emit({"status": "ok", "script": str(script_path), **result})


def cmd_prepare_subtitles(args: argparse.Namespace) -> None:
    video_paths = [str(Path(v).expanduser().resolve()) for v in (args.videos or [])]
    subtitle_paths = [str(Path(s).expanduser().resolve()) for s in args.subtitles]
    combined = combine_subtitles(
        subtitle_paths,
        video_paths,
        strip_tags=not bool(getattr(args, "keep_tags", False)),
    )
    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(combined, encoding="utf-8")
    _emit(
        {
            "status": "ok",
            "output": str(out_path),
            "subtitle_count": len(subtitle_paths),
            "char_count": len(combined),
        }
    )


def cmd_transcribe(args: argparse.Namespace) -> None:
    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    backend = args.backend.lower()

    mimo_asr = load_mimo_speech_from_env()["asr_options"] if backend == "mimo" else {}
    api_url = args.api_url or mimo_asr.get("api_url", "")
    api_key = args.api_key or mimo_asr.get("api_key", "")
    model = args.model or mimo_asr.get("model", "mimo-v2.5-asr")
    language = args.language or mimo_asr.get("language", "zh")

    generated: List[str] = []
    for video in args.videos:
        video_path = Path(video).expanduser().resolve()
        target_srt = out_dir / f"{video_path.stem}_{backend}_asr.srt"
        srt_path = transcribe_video(
            str(video_path),
            str(target_srt),
            backend=backend,
            api_url=api_url,
            api_key=api_key,
            model=model,
            language=language,
            hotword=args.hotword,
            enable_spk=bool(args.enable_spk),
        )
        generated.append(srt_path)

    _emit({"status": "ok", "backend": backend, "subtitles": generated})


def cmd_validate_script(args: argparse.Namespace) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        _emit({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1)

    try:
        raw_data = json.loads(script_path.read_text(encoding="utf-8"))
        items = _extract_script_items(raw_data)
    except Exception as exc:
        _emit({"status": "ok", "valid": False, "errors": [f"JSON parse error: {exc}"], "item_count": 0})
        return

    subtitle_text = Path(args.subtitles).expanduser().resolve().read_text(encoding="utf-8")
    video_paths = [str(Path(v).expanduser().resolve()) for v in (args.videos or [])]
    subtitle_index = build_subtitle_index(subtitle_text, video_paths)
    result = validate_narration_script_items(items, subtitle_index, video_paths)

    total_ms = 0
    ost1_ms = 0
    for item in result.items:
        try:
            start_ms, end_ms, _ = parse_script_timestamp_range(item.get("timestamp", ""))
            dur = max(0, end_ms - start_ms)
            total_ms += dur
            if int(item.get("OST", 0)) == 1:
                ost1_ms += dur
        except Exception:
            pass

    is_valid = bool(result.valid)
    errors = list(result.errors)
    narration_copy_audit: Optional[Dict[str, Any]] = None
    narration_copy_arg = getattr(args, "narration_copy", "")
    if narration_copy_arg:
        copy_path = Path(narration_copy_arg).expanduser().resolve()
        if not copy_path.exists():
            _emit({"status": "error", "message": f"Narration copy file not found: {narration_copy_arg}"}, exit_code=1)
        copy_text = copy_path.read_text(encoding="utf-8")
        script_text = "".join(str(item.get("narration") or "") for item in result.items if int(item.get("OST", 0)) == 0)
        copy_norm = re.sub(r"[^\w\u4e00-\u9fff]", "", copy_text)
        script_norm = re.sub(r"[^\w\u4e00-\u9fff]", "", script_text)
        coverage_ratio = round(len(script_norm) / max(1, len(copy_norm)), 4)
        exact_match = script_norm == copy_norm
        warning = ""
        if not exact_match:
            warning = (
                f"OST=0 narration coverage {coverage_ratio:.2%} "
                f"({len(script_norm)}/{len(copy_norm)} normalized chars vs. {copy_path.name})"
            )
        narration_copy_audit = {
            "copy_path": str(copy_path),
            "copy_norm_chars": len(copy_norm),
            "script_norm_chars": len(script_norm),
            "exact_match": exact_match,
            "coverage_ratio": coverage_ratio,
            "warning": warning,
        }
        if bool(getattr(args, "strict_copy", False)) and not (0.98 <= coverage_ratio <= 1.02):
            is_valid = False
            errors.append(
                f"解说正文覆盖率超出严格阈值 98%-102%: {coverage_ratio:.2%} ({len(script_norm)}/{len(copy_norm)} 字符)"
            )

    if is_valid and args.output:
        out_path = Path(args.output).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result.items, ensure_ascii=False, indent=2), encoding="utf-8")

    payload: Dict[str, Any] = {
        "status": "ok",
        "valid": is_valid,
        "errors": errors,
        "item_count": len(result.items),
        "estimated_total_seconds": round(total_ms / 1000.0, 2),
        "estimated_ost_ratio_percent": round((ost1_ms / total_ms) * 100.0, 1) if total_ms > 0 else 0.0,
        "output": str(Path(args.output).expanduser().resolve()) if (is_valid and args.output) else None,
    }
    if narration_copy_audit is not None:
        payload["narration_copy_audit"] = narration_copy_audit
    _emit(payload)


def cmd_voice_config(args: argparse.Namespace) -> None:
    profile_path = Path(args.profile).expanduser().resolve() if args.profile else DEFAULT_PROFILE_PATH

    if args.voice_action == "show":
        profile = load_voice_profile(profile_path)
        _emit(
            {
                "status": "ok",
                "profile_path": str(profile_path),
                "exists": profile_path.exists() if str(profile_path) else False,
                "profile": redact_profile(profile),
            }
        )
        return

    if args.voice_action == "list-engines":
        engines_summary = {
            eid: {
                "display_name": spec["display_name"],
                "deployment": spec["deployment"],
                "default_voice": spec["default_voice"],
                "option_keys": list(spec["options"].keys()),
            }
            for eid, spec in SUPPORTED_TTS_ENGINES.items()
        }
        _emit({"status": "ok", "engines": engines_summary})
        return

    if args.voice_action == "import-from-mimo-env":
        source_env = Path(args.source_env).expanduser().resolve() if args.source_env else None
        profile = import_from_mimo_env(source_env)
        saved_path = save_voice_profile(profile, profile_path)
        _emit(
            {
                "status": "ok",
                "profile_path": str(saved_path),
                "profile": redact_profile(profile),
            }
        )
        return

    if args.voice_action == "set":
        profile = load_voice_profile(profile_path)
        options = _parse_kv_options(args.option)
        updated = update_voice_profile(
            profile,
            engine=args.engine,
            voice_name=args.voice_name,
            voice_rate=args.rate,
            voice_pitch=args.pitch,
            tts_volume=args.volume,
            options=options,
        )
        saved_path = save_voice_profile(updated, profile_path)
        _emit(
            {
                "status": "ok",
                "profile_path": str(saved_path),
                "profile": redact_profile(updated),
            }
        )
        return

    _emit({"status": "error", "message": f"Unknown voice-config action: {args.voice_action}"}, exit_code=1)


def cmd_test_tts(args: argparse.Namespace) -> None:
    profile_path = Path(args.profile).expanduser().resolve() if args.profile else DEFAULT_PROFILE_PATH
    profile = load_voice_profile(profile_path)
    override_opts = _parse_kv_options(args.option)
    engine_id, voice_name, rate, pitch, _vol, merged_opts = resolve_effective_voice(
        profile,
        override_engine=args.tts_engine,
        override_voice_name=args.voice_name,
        override_rate=args.voice_rate,
        override_pitch=args.voice_pitch,
        override_options=override_opts,
    )
    out_path = synthesize_tts(
        text=args.text,
        engine_id=engine_id,
        voice_name=voice_name,
        output_file=args.output,
        options=merged_opts,
        rate=rate,
        pitch=pitch,
    )
    _emit(
        {
            "status": "ok",
            "tts_engine": engine_id,
            "voice_name": voice_name,
            "output": str(out_path),
            "size_bytes": out_path.stat().st_size,
        }
    )


def _run_render_pipeline(args: argparse.Namespace) -> Dict[str, Any]:
    profile_path = Path(args.profile).expanduser().resolve() if args.profile else DEFAULT_PROFILE_PATH
    profile = load_voice_profile(profile_path)
    override_opts = _parse_kv_options(args.voice_option)
    engine_id, voice_name, rate, pitch, tts_vol, merged_opts = resolve_effective_voice(
        profile,
        override_engine=args.tts_engine,
        override_voice_name=args.voice_name,
        override_rate=args.voice_rate,
        override_pitch=args.voice_pitch,
        override_volume=args.tts_volume,
        override_options=override_opts,
    )

    script_path = Path(args.script).expanduser().resolve()
    script_items = _extract_script_items(json.loads(script_path.read_text(encoding="utf-8")))
    video_paths = [str(Path(v).expanduser().resolve()) for v in args.videos]

    work_dir = (
        Path(args.work_dir).expanduser().resolve()
        if getattr(args, "work_dir", "")
        else (script_path.parent / f"render_{uuid.uuid4().hex[:8]}")
    )
    output_video = (
        Path(args.output).expanduser().resolve()
        if getattr(args, "output", "")
        else (work_dir / "final_narration.mp4")
    )

    def _tts_fn(text: str, out_file: Path) -> Path:
        return synthesize_tts(
            text=text,
            engine_id=engine_id,
            voice_name=voice_name,
            output_file=out_file,
            options=merged_opts,
            rate=rate,
            pitch=pitch,
        )

    reuse_tts_map: Dict[str, Path] = {}
    reuse_script_arg = getattr(args, "reuse_tts_script", "")
    reuse_dir_arg = getattr(args, "reuse_tts_dir", "")
    if reuse_script_arg and reuse_dir_arg:
        old_script_path = Path(reuse_script_arg).expanduser().resolve()
        old_tts_dir = Path(reuse_dir_arg).expanduser().resolve()
        if old_script_path.exists() and old_tts_dir.exists():
            old_items = _extract_script_items(json.loads(old_script_path.read_text(encoding="utf-8")))
            for old_idx, old_item in enumerate(old_items, start=1):
                if int(old_item.get("OST", 0)) == 0:
                    old_text = str(old_item.get("narration") or "").strip()
                    old_mp3 = old_tts_dir / f"tts_{old_idx:04d}.mp3"
                    if old_text and old_mp3.exists() and old_mp3.stat().st_size > 0:
                        reuse_tts_map[old_text] = old_mp3

    result = render_narration_video(
        script_items=script_items,
        video_paths=video_paths,
        output_video_path=output_video,
        work_dir=work_dir,
        tts_synthesizer=_tts_fn,
        aspect=getattr(args, "aspect", "16:9"),
        quality=getattr(args, "quality", "1080p"),
        tts_volume=tts_vol,
        original_volume=float(getattr(args, "original_volume", 1.0)),
        bgm_file=getattr(args, "bgm_file", ""),
        bgm_volume=float(getattr(args, "bgm_volume", 0.2)),
        subtitle_enabled=not bool(getattr(args, "no_subtitles", False)),
        subtitle_mask_enabled=bool(getattr(args, "subtitle_mask", False)),
        font_name=getattr(args, "font_name", "Hiragino Sans GB"),
        font_size=int(getattr(args, "font_size", 0)),
        threads=int(getattr(args, "threads", 0)),
        no_upscale=bool(getattr(args, "no_upscale", False)),
        video_y=getattr(args, "video_y", None),
        reuse_tts_map=reuse_tts_map or None,
    )
    result["tts_engine"] = engine_id
    result["voice_name"] = voice_name
    result["work_dir"] = str(work_dir)
    return result


def cmd_render(args: argparse.Namespace) -> None:
    result = _run_render_pipeline(args)
    _emit({"status": "ok", **result})


def cmd_export_jianying(args: argparse.Namespace) -> None:
    render_res = _run_render_pipeline(args)
    draft_res = export_plaintext_jianying_draft(
        draft_root_dir=args.draft_dir,
        draft_name=args.draft_name,
        clips=render_res["clips"],
        aspect=args.aspect,
        quality=args.quality,
    )
    _emit({"status": "ok", "render": render_res, "draft": draft_res})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Standalone NarratoAI Film & TV Narration Plugin CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe", help="Inspect video duration, resolution, and streams")
    p_probe.add_argument("--videos", nargs="+", required=True)
    p_probe.set_defaults(func=cmd_probe)

    p_frames = sub.add_parser("extract-frames", help="Extract keyframe JPGs for multimodal verification")
    p_frames.add_argument("--video", required=True)
    p_frames.add_argument("--output-dir", required=True)
    p_frames.add_argument("--timestamps", default="", help="Comma-separated seconds (e.g. 12.5,45,120)")
    p_frames.add_argument("--count", type=int, default=6)
    p_frames.set_defaults(func=cmd_extract_frames)

    p_sheets = sub.add_parser("extract-sheets", help="Extract tiled contact sheets with timestamps & subtitles")
    p_sheets.add_argument("--video", required=True)
    p_sheets.add_argument("--output-dir", required=True)
    p_sheets.add_argument("--timestamps", default="", help="Comma-separated seconds (e.g. 12.5,45,120)")
    p_sheets.add_argument("--interval", type=float, default=None, help="Fixed interval in seconds")
    p_sheets.add_argument("--start", type=float, default=0.0)
    p_sheets.add_argument("--end", type=float, default=None)
    p_sheets.add_argument("--cols", type=int, default=2)
    p_sheets.add_argument("--rows", type=int, default=3)
    p_sheets.add_argument("--subtitles", default="", help="Optional SRT or combined_subtitles.txt path")
    p_sheets.add_argument("--tile-width", type=int, default=640)
    p_sheets.add_argument("--format", choices=["jpg", "png"], default="jpg", help="Sheet output format (default jpg)")
    p_sheets.add_argument("--jpeg-quality", type=int, default=4, help="FFmpeg mjpeg quality 2..15 (default 4)")
    p_sheets.set_defaults(func=cmd_extract_sheets)

    p_verify = sub.add_parser(
        "verify-frames",
        help="Extract script-driven contact sheets to visually verify every clip before rendering",
    )
    p_verify.add_argument("--script", required=True)
    p_verify.add_argument("--videos", nargs="+", required=True)
    p_verify.add_argument("--output-dir", required=True)
    p_verify.add_argument("--clip-ids", default="", help="Optional comma-separated clip _ids to spot-check (e.g. 3,7,12)")
    p_verify.add_argument("--frames-per-clip", type=int, default=2)
    p_verify.add_argument("--cols", type=int, default=2)
    p_verify.add_argument("--rows", type=int, default=6)
    p_verify.add_argument("--tile-width", type=int, default=640)
    p_verify.add_argument("--format", choices=["jpg", "png"], default="jpg", help="Sheet output format (default jpg)")
    p_verify.add_argument("--jpeg-quality", type=int, default=4, help="FFmpeg mjpeg quality 2..15 (default 4)")
    p_verify.set_defaults(func=cmd_verify_frames)

    p_prep = sub.add_parser("prepare-subtitles", help="Merge one or more SRT files into multi-video format")
    p_prep.add_argument("--videos", nargs="*", default=[])
    p_prep.add_argument("--subtitles", nargs="+", required=True)
    p_prep.add_argument("--output", required=True)
    p_prep.add_argument("--keep-tags", action="store_true", help="Keep raw HTML/ASS tags instead of stripping them")
    p_prep.set_defaults(func=cmd_prepare_subtitles)

    p_asr = sub.add_parser("transcribe", help="Transcribe videos to SRT using MiMo ASR, local FunASR, or FireRedASR")
    p_asr.add_argument("--videos", nargs="+", required=True)
    p_asr.add_argument("--backend", choices=["mimo", "local", "firered"], default="mimo")
    p_asr.add_argument("--output-dir", required=True)
    p_asr.add_argument("--api-url", default="")
    p_asr.add_argument("--api-key", default="")
    p_asr.add_argument("--model", default="")
    p_asr.add_argument("--language", default="")
    p_asr.add_argument("--hotword", default="")
    p_asr.add_argument("--enable-spk", action="store_true")
    p_asr.set_defaults(func=cmd_transcribe)

    p_val = sub.add_parser("validate-script", help="Validate and normalize clip script JSON")
    p_val.add_argument("--script", required=True)
    p_val.add_argument("--subtitles", required=True)
    p_val.add_argument("--videos", nargs="*", default=[])
    p_val.add_argument("--output", default="")
    p_val.add_argument("--narration-copy", default="", help="Optional reviewed narration copy text file to audit 100% OST=0 text preservation")
    p_val.add_argument("--strict-copy", action="store_true", help="Fail validation if normalized OST=0 narration coverage falls outside 98%-102% of --narration-copy")
    p_val.set_defaults(func=cmd_validate_script)

    p_vc = sub.add_parser("voice-config", help="Manage custom user TTS voice configuration")
    p_vc.add_argument("voice_action", choices=["show", "list-engines", "set", "import-from-mimo-env"])
    p_vc.add_argument("--profile", default="")
    p_vc.add_argument("--engine", default=None)
    p_vc.add_argument("--voice-name", default=None)
    p_vc.add_argument("--rate", type=float, default=None)
    p_vc.add_argument("--pitch", type=float, default=None)
    p_vc.add_argument("--volume", type=float, default=None)
    p_vc.add_argument("--option", action="append", default=[])
    p_vc.add_argument("--source-env", default="")
    p_vc.set_defaults(func=cmd_voice_config)

    p_tts = sub.add_parser("test-tts", help="Synthesize a short preview audio clip")
    p_tts.add_argument("--text", required=True)
    p_tts.add_argument("--output", required=True)
    p_tts.add_argument("--profile", default="")
    p_tts.add_argument("--tts-engine", default=None)
    p_tts.add_argument("--voice-name", default=None)
    p_tts.add_argument("--voice-rate", type=float, default=None)
    p_tts.add_argument("--voice-pitch", type=float, default=None)
    p_tts.add_argument("--option", action="append", default=[])
    p_tts.set_defaults(func=cmd_test_tts)

    for cmd_name, help_text, handler, needs_draft in (
        ("render", "Render final Film & TV narration video using pure FFmpeg", cmd_render, False),
        ("export-jianying", "Render clips and export a Jianying draft folder", cmd_export_jianying, True),
    ):
        p = sub.add_parser(cmd_name, help=help_text)
        p.add_argument("--script", required=True)
        p.add_argument("--videos", nargs="+", required=True)
        p.add_argument("--output", default="")
        p.add_argument("--work-dir", default="")
        p.add_argument("--aspect", default="16:9")
        p.add_argument("--quality", default="1080p")
        p.add_argument("--profile", default="")
        p.add_argument("--tts-engine", default=None)
        p.add_argument("--voice-name", default=None)
        p.add_argument("--voice-rate", type=float, default=None)
        p.add_argument("--voice-pitch", type=float, default=None)
        p.add_argument("--tts-volume", type=float, default=None)
        p.add_argument("--voice-option", action="append", default=[])
        p.add_argument("--original-volume", type=float, default=1.0)
        p.add_argument("--bgm-file", default="")
        p.add_argument("--bgm-volume", type=float, default=0.2)
        p.add_argument("--no-subtitles", action="store_true")
        p.add_argument("--subtitle-mask", action="store_true")
        p.add_argument("--font-name", default="Hiragino Sans GB")
        p.add_argument(
            "--font-size",
            type=int,
            default=0,
            help="ASS font size in px (0 = auto-scale by resolution height: ~24px@576p, ~30px@720p, ~45px@1080p)",
        )
        p.add_argument("--threads", type=int, default=0)
        p.add_argument("--no-upscale", action="store_true")
        p.add_argument("--video-y", type=int, default=None)
        p.add_argument("--reuse-tts-script", default="")
        p.add_argument("--reuse-tts-dir", default="")
        if needs_draft:
            p.add_argument("--draft-dir", required=True)
            p.add_argument("--draft-name", default="")
        p.set_defaults(func=handler)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        args.func(args)
    except Exception as exc:
        _emit({"status": "error", "message": str(exc)}, exit_code=1)


if __name__ == "__main__":
    main()
