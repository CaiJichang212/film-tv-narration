#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""100% Standalone CLI for the NarratoAI Film & TV Narration Antigravity Plugin (zero external repo dependency)."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from jianying_exporter import export_plaintext_jianying_draft  # noqa: E402
from media_engine import (  # noqa: E402
    audit_subtitle_sync_batch,
    batch_extract_recheck_sheets,
    build_stage5_render_qa,
    compress_images_dir,
    compute_tts_cache_key,
    detect_scene_cuts,
    detect_srt_audio_offset,
    discover_video_subtitle_pairs,
    extract_boundary_prep_sheets,
    extract_contact_sheets,
    extract_frames,
    extract_script_verification_sheets,
    inspect_tts_cache_coverage,
    probe_video,
    render_narration_video,
)
from packaging_linter import (  # noqa: E402
    audit_packaging_markdown,
    lint_packaging,
    parse_packaging_markdown,
    score_opening_hook,
)
from subtitle_engine import (  # noqa: E402
    DEFAULT_VALIDATION_VOICE_RATE,
    NARRATION_CHARS_PER_SECOND,
    NARRATION_DURATION_TOLERANCE_SECONDS,
    PACING_FREEZE_RATIO_LIMIT,
    PACING_P10_FREEZE_RATIO_LIMIT,
    build_subtitle_index,
    calibrate_subtitle_file,
    combine_subtitles,
    effective_narration_cps,
    ms_to_timestamp,
    p10_safe_narration_cps,
    parse_exclude_ranges,
    parse_script_timestamp_range,
    read_subtitle_text,
    shift_srt_timestamps,
    transcribe_video,
    transform_srt_timestamps,
    validate_narration_script_items,
)
from tts_engine import engine_uses_post_atempo, synthesize_tts  # noqa: E402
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
    if isinstance(raw_data, dict):
        if isinstance(raw_data.get("items"), list):
            return raw_data["items"]
        if isinstance(raw_data.get("clips"), list):
            return raw_data["clips"]
    raise ValueError("Script JSON must be a list of clip objects or an object containing an 'items' or 'clips' list")


def cmd_probe(args: argparse.Namespace) -> None:
    videos = [probe_video(v) for v in args.videos]
    _emit({"status": "ok", "count": len(videos), "videos": videos})


def cmd_extract_frames(args: argparse.Namespace) -> None:
    timestamps = (
        [_parse_time_arg_to_seconds(t.strip()) for t in args.timestamps.split(",") if t.strip()]
        if args.timestamps
        else None
    )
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
    out_dir = Path(args.output_dir).expanduser().resolve()
    manifest_path = out_dir / "sheets_manifest.json"
    manifest_payload = {
        "video": str(Path(args.video).expanduser().resolve()),
        "sheet_count": len(sheets),
        "sheets": sheets,
    }
    manifest_path.write_text(json.dumps(manifest_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if getattr(args, "compact", False):
        _emit(
            {
                "status": "ok",
                "video": manifest_payload["video"],
                "output_dir": str(out_dir),
                "manifest_path": str(manifest_path),
                "sheet_count": len(sheets),
                "sheet_paths": [s["sheet_path"] for s in sheets],
            }
        )
        return
    _emit({"status": "ok", "manifest_path": str(manifest_path), **manifest_payload})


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
    out_dir = Path(args.output_dir).expanduser().resolve()
    manifest_path = out_dir / "verify_manifest.json"
    manifest_path.write_text(json.dumps({"script": str(script_path), **result}, ensure_ascii=False, indent=2), encoding="utf-8")
    if getattr(args, "compact", False):
        _emit(
            {
                "status": "ok",
                "script": str(script_path),
                "output_dir": str(out_dir),
                "manifest_path": str(manifest_path),
                "clip_count": result.get("clip_count", 0),
                "sheet_count": result.get("sheet_count", 0),
                "sheet_paths": [s["sheet_path"] for s in result.get("sheets", [])],
            }
        )
        return
    _emit({"status": "ok", "script": str(script_path), "manifest_path": str(manifest_path), **result})


def cmd_prepare_subtitles(args: argparse.Namespace) -> None:
    video_paths = [str(Path(v).expanduser().resolve()) for v in (args.videos or [])]
    subtitle_paths = [str(Path(s).expanduser().resolve()) for s in args.subtitles]
    offset_sec = float(getattr(args, "offset_seconds", 0.0) or 0.0)
    time_scale = float(getattr(args, "time_scale", 1.0) or 1.0)
    combined = combine_subtitles(
        subtitle_paths,
        video_paths,
        strip_tags=not bool(getattr(args, "keep_tags", False)),
        offset_seconds=offset_sec,
        time_scale=time_scale,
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
            "offset_seconds": round(offset_sec, 3),
            "time_scale": round(time_scale, 6),
        }
    )


def cmd_detect_srt_offset(args: argparse.Namespace) -> None:
    res = detect_srt_audio_offset(
        args.video,
        args.subtitles,
        scan_seconds=float(args.scan_seconds),
        max_offset_seconds=float(args.max_offset),
        check_scale=not bool(getattr(args, "no_scale_check", False)),
        check_mid_cuts=not bool(getattr(args, "no_cut_check", False)),
    )
    if bool(getattr(args, "compact", False)) and "windows" in res:
        res = {k: v for k, v in res.items() if k != "windows"}
    _emit(res)


def _resolve_video_sub_pairs(args: argparse.Namespace) -> List[Tuple[Path, Path]]:
    dir_arg = getattr(args, "dir", "") or ""
    vids = list(getattr(args, "videos", None) or [])
    subs = list(getattr(args, "subtitles", None) or [])
    if dir_arg:
        pairs = discover_video_subtitle_pairs(dir_arg)
        if not pairs:
            _emit({"status": "error", "message": f"No matched (video, subtitle) pairs found in: {dir_arg}"}, exit_code=1)
        return pairs
    if not vids or not subs or len(vids) != len(subs):
        _emit(
            {
                "status": "error",
                "message": "Provide either --dir <folder> or equal-length --videos and --subtitles lists.",
            },
            exit_code=1,
        )
    return [(Path(v).expanduser().resolve(), Path(s).expanduser().resolve()) for v, s in zip(vids, subs)]


def cmd_audit_subtitles(args: argparse.Namespace) -> None:
    pairs = _resolve_video_sub_pairs(args)
    res = audit_subtitle_sync_batch(
        pairs,
        scan_seconds=float(getattr(args, "scan_seconds", 0.0) or 0.0),
        max_offset_seconds=float(getattr(args, "max_offset", 15.0) or 15.0),
        max_workers=int(getattr(args, "max_workers", 4) or 4),
        compact=bool(getattr(args, "compact", False)),
    )
    out_arg = getattr(args, "output", "") or ""
    if out_arg:
        out_p = Path(out_arg).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        res["report_path"] = str(out_p)
    _emit(res)


def cmd_calibrate_subtitles(args: argparse.Namespace) -> None:
    dir_arg = getattr(args, "dir", "") or ""
    vids = list(getattr(args, "videos", None) or [])
    subs = list(getattr(args, "subtitles", None) or [])
    auto_mode = bool(getattr(args, "auto", False))
    verify_after = bool(getattr(args, "verify", False))
    force_mid_cut = bool(getattr(args, "force", False))
    no_backup = bool(getattr(args, "no_backup", False))
    from_backup = bool(getattr(args, "from_backup", False))
    explicit_scale = getattr(args, "scale", None)
    explicit_offset = getattr(args, "offset_seconds", None)
    max_workers = int(getattr(args, "max_workers", 4) or 4)
    backup_dir_arg = getattr(args, "backup_dir", "") or ""

    pairs: List[Tuple[Optional[Path], Path]] = []
    if dir_arg:
        paired = discover_video_subtitle_pairs(dir_arg)
        if paired:
            pairs = [(v, s) for v, s in paired]
        elif not auto_mode and not verify_after:
            root = Path(dir_arg).expanduser().resolve()
            found_subs = sorted(
                (p for p in root.iterdir() if p.is_file() and p.suffix.lower() in {".ass", ".ssa", ".srt"}),
                key=lambda p: p.name.lower(),
            )
            pairs = [(None, s) for s in found_subs]
    elif subs:
        if vids and len(vids) == len(subs):
            pairs = [(Path(v).expanduser().resolve(), Path(s).expanduser().resolve()) for v, s in zip(vids, subs)]
        else:
            pairs = [(None, Path(s).expanduser().resolve()) for s in subs]

    if not pairs:
        _emit({"status": "error", "message": "No subtitle files found to calibrate. Pass --dir or --subtitles."}, exit_code=1)

    if (auto_mode or verify_after) and any(v is None for v, _ in pairs):
        _emit(
            {"status": "error", "message": "--auto and --verify require matched video files (--dir or --videos + --subtitles)."},
            exit_code=1,
        )

    pre_audit_map: Dict[str, Dict[str, Any]] = {}
    if auto_mode:
        audit_res = audit_subtitle_sync_batch(
            [(v, s) for v, s in pairs if v is not None],
            scan_seconds=float(getattr(args, "scan_seconds", 0.0) or 0.0),
            max_offset_seconds=float(getattr(args, "max_offset", 15.0) or 15.0),
            max_workers=max_workers,
            compact=True,
        )
        for item in audit_res.get("items", []):
            pre_audit_map[str(Path(item["subtitles"]).resolve())] = item

    calibrated_items: List[Dict[str, Any]] = []
    skipped_items: List[Dict[str, Any]] = []

    for vp, sp in pairs:
        key = str(sp.resolve())
        pre = pre_audit_map.get(key)
        bdir: Optional[Path] = None
        if not no_backup:
            bdir = Path(backup_dir_arg).expanduser().resolve() if backup_dir_arg else (sp.parent / "_sub_backup")

        if auto_mode:
            if pre is None or pre.get("status") == "error":
                skipped_items.append({"subtitles": key, "reason": "pre_audit_failed", "detail": pre})
                continue
            if pre.get("has_mid_cut") and not force_mid_cut:
                skipped_items.append(
                    {
                        "subtitles": key,
                        "reason": "mid_episode_cut_detected",
                        "suspected_cuts": pre.get("suspected_cuts", []),
                        "hint": "Manual/segmented alignment required for cut episodes (or pass --force to apply global affine anyway).",
                    }
                )
                continue
            sc = float(explicit_scale) if explicit_scale is not None else float(pre.get("recommended_scale") or 1.0)
            off = float(explicit_offset) if explicit_offset is not None else float(pre.get("recommended_offset_seconds") or 0.0)
            needs_action = bool(
                pre.get("needs_calibration")
                or pre.get("needs_utf8_conversion")
                or abs(sc - 1.0) > 1e-7
                or abs(off) > 1e-6
            )
            if not needs_action:
                calibrated_items.append(
                    {
                        "status": "unchanged",
                        "path": key,
                        "encoding_before": pre.get("encoding"),
                        "encoding_after": pre.get("encoding"),
                        "scale": 1.0,
                        "offset_seconds": 0.0,
                    }
                )
                continue
        else:
            sc = float(explicit_scale) if explicit_scale is not None else 1.0
            off = float(explicit_offset) if explicit_offset is not None else 0.0

        cal_res = calibrate_subtitle_file(
            sp,
            scale=sc,
            offset_seconds=off,
            backup_dir=bdir,
            from_backup=from_backup,
        )
        if pre is not None:
            cal_res["drift_type"] = pre.get("drift_type", "none")
            cal_res["pre_drift_seconds_at_end"] = pre.get("drift_seconds_at_end", 0.0)
        calibrated_items.append(cal_res)

    post_verify: Optional[Dict[str, Any]] = None
    if verify_after:
        verify_pairs = [(v, s) for v, s in pairs if v is not None]
        post_verify = audit_subtitle_sync_batch(
            verify_pairs,
            scan_seconds=float(getattr(args, "scan_seconds", 0.0) or 0.0),
            max_offset_seconds=float(getattr(args, "max_offset", 15.0) or 15.0),
            max_workers=max_workers,
            compact=True,
        )

    payload: Dict[str, Any] = {
        "status": "ok",
        "mode": "auto" if auto_mode else "explicit",
        "calibrated_count": sum(1 for x in calibrated_items if x.get("status") == "ok"),
        "unchanged_count": sum(1 for x in calibrated_items if x.get("status") == "unchanged"),
        "skipped_count": len(skipped_items),
        "items": calibrated_items,
    }
    if skipped_items:
        payload["skipped"] = skipped_items
    if post_verify is not None:
        payload["post_verify"] = {
            "needs_calibration_count": post_verify.get("needs_calibration_count", 0),
            "has_mid_cut_count": post_verify.get("has_mid_cut_count", 0),
            "needs_utf8_count": post_verify.get("needs_utf8_count", 0),
            "verified_ok": (
                post_verify.get("needs_calibration_count", 0) == 0
                and post_verify.get("needs_utf8_count", 0) == 0
            ),
            "items": [
                {
                    "subtitles": it.get("subtitles"),
                    "encoding": it.get("encoding"),
                    "recommended_scale": it.get("recommended_scale"),
                    "recommended_offset_seconds": it.get("recommended_offset_seconds"),
                    "raw_residual_offset_seconds": it.get("raw_residual_offset_seconds"),
                    "max_window_deviation_seconds": it.get("max_window_deviation_seconds"),
                    "peak_z": it.get("peak_z"),
                    "needs_calibration": it.get("needs_calibration"),
                }
                for it in post_verify.get("items", [])
            ],
        }

    report_arg = getattr(args, "report", "") or ""
    if report_arg:
        rp = Path(report_arg).expanduser().resolve()
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        payload["report_path"] = str(rp)
    _emit(payload)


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


def _probe_existing_video_durations_ms(video_paths: List[str]) -> Dict[int, int]:
    durations_ms: Dict[int, int] = {}
    for idx, vp in enumerate(video_paths, start=1):
        p = Path(vp)
        if not p.exists():
            continue
        try:
            dur = float(probe_video(str(p)).get("duration_seconds") or 0.0)
            if dur > 0:
                durations_ms[idx] = int(round(dur * 1000))
        except Exception:
            continue
    return durations_ms


def _resolve_validation_voice_rate(explicit_rate: float = 0.0) -> float:
    if explicit_rate and float(explicit_rate) > 0:
        return float(explicit_rate)
    try:
        prof = load_voice_profile(DEFAULT_PROFILE_PATH)
        rate = float((prof.get("active") or {}).get("voice_rate") or DEFAULT_VALIDATION_VOICE_RATE)
        if 0.5 <= rate <= 2.5:
            return rate
    except Exception:
        pass
    return DEFAULT_VALIDATION_VOICE_RATE


CAMEO_CREDIT_RE = re.compile(r"(感谢.{0,12}客串|特别出演|友情出演|友情客串|下集预告|本剧纯属虚构)")


def _flatten_term_args(raw: Any) -> List[str]:
    """Flatten nargs='+' or comma/Chinese-comma/whitespace-delimited term arguments."""
    if not raw:
        return []
    items = [raw] if isinstance(raw, str) else list(raw)
    out: List[str] = []
    for entry in items:
        for tok in re.split(r"[,，\s]+", str(entry or "").strip()):
            tok = tok.strip()
            if tok and tok not in out:
                out.append(tok)
    return out


def _detect_cameo_soft_exclude_ranges(subtitle_text: str, pad_ms: int = 2000) -> List[Dict[str, Any]]:
    """Scan subtitles for cameo/credit/preview lines and return buffered soft-exclude intervals."""
    ts_re = re.compile(r"(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})")
    vid_re = re.compile(r"^#\s*视频\s*(\d+)\s*:")
    cur_vid = 1
    raw_hits: List[Tuple[int, int, int, str]] = []
    lines = str(subtitle_text or "").splitlines()
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        mv = vid_re.match(s)
        if mv:
            cur_vid = int(mv.group(1))
            i += 1
            continue
        mt = ts_re.search(s)
        if mt:
            s_ms = int(round(_parse_time_arg_to_seconds(mt.group(1)) * 1000))
            e_ms = int(round(_parse_time_arg_to_seconds(mt.group(2)) * 1000))
            text_lines: List[str] = []
            i += 1
            while i < len(lines):
                nxt = lines[i].strip()
                if not nxt or vid_re.match(nxt) or ts_re.search(nxt):
                    break
                if nxt.isdigit() and i + 1 < len(lines) and ts_re.search(lines[i + 1]):
                    break
                text_lines.append(nxt)
                i += 1
            cue_text = " ".join(text_lines).strip()
            if cue_text and CAMEO_CREDIT_RE.search(cue_text):
                raw_hits.append((cur_vid, max(0, s_ms - pad_ms), e_ms + pad_ms, cue_text))
            continue
        i += 1

    if not raw_hits:
        return []
    raw_hits.sort(key=lambda x: (x[0], x[1], x[2]))
    merged: List[Dict[str, Any]] = []
    for vid, s_ms, e_ms, txt in raw_hits:
        if merged and merged[-1]["video_id"] == vid and s_ms <= merged[-1]["end_ms"]:
            merged[-1]["end_ms"] = max(merged[-1]["end_ms"], e_ms)
            merged[-1]["end_sec"] = round(merged[-1]["end_ms"] / 1000.0, 2)
            merged[-1]["range"] = f"{ms_to_timestamp(merged[-1]['start_ms'])}-{ms_to_timestamp(merged[-1]['end_ms'])}"
            if txt not in merged[-1]["matched_text"]:
                merged[-1]["matched_text"] += f" / {txt}"
        else:
            merged.append(
                {
                    "video_id": vid,
                    "start_ms": s_ms,
                    "end_ms": e_ms,
                    "start_sec": round(s_ms / 1000.0, 2),
                    "end_sec": round(e_ms / 1000.0, 2),
                    "range": f"{ms_to_timestamp(s_ms)}-{ms_to_timestamp(e_ms)}",
                    "matched_text": txt[:80],
                }
            )
    return merged


def _resolve_validation_cps_pair(
    voice_rate: float,
    *,
    expected_cps: float = 0.0,
    p10_safe_cps: float = 0.0,
) -> Tuple[float, float]:
    """Resolve (expected_cps, p10_safe_cps) from explicit args -> voice_config.toml -> calibrated defaults."""
    exp = float(expected_cps or 0.0)
    p10 = float(p10_safe_cps or 0.0)
    if exp <= 0 or p10 <= 0:
        try:
            prof = load_voice_profile(DEFAULT_PROFILE_PATH)
            active = prof.get("active") or {}
            eng = str(active.get("engine") or "")
            eng_cfg = (prof.get("engines") or {}).get(eng) or {}
            if exp <= 0:
                raw_exp = active.get("expected_cps") or eng_cfg.get("expected_cps") or 0.0
                if float(raw_exp) > 0:
                    exp = float(raw_exp)
            if p10 <= 0:
                raw_p10 = active.get("p10_safe_cps") or eng_cfg.get("p10_safe_cps") or 0.0
                if float(raw_p10) > 0:
                    p10 = float(raw_p10)
        except Exception:
            pass
    if exp <= 0:
        exp = effective_narration_cps(voice_rate)
    if p10 <= 0:
        p10 = p10_safe_narration_cps(voice_rate, expected_cps=exp if (expected_cps and expected_cps > 0) else 0.0)
    return round(exp, 3), round(p10, 3)


def _validate_and_save_script(
    items: List[Dict[str, Any]],
    *,
    subtitles_path: str,
    videos: Optional[List[str]] = None,
    output_path: str = "",
    narration_copy_path: str = "",
    strict_copy: bool = False,
    exclude_ranges_raw: str = "",
    voice_rate: float = 0.0,
    expected_cps: float = 0.0,
    p10_safe_cps: float = 0.0,
) -> Dict[str, Any]:
    subtitle_text = Path(subtitles_path).expanduser().resolve().read_text(encoding="utf-8")
    video_paths = [str(Path(v).expanduser().resolve()) for v in (videos or [])]
    subtitle_index = build_subtitle_index(subtitle_text, video_paths)
    exclude_ranges = parse_exclude_ranges(exclude_ranges_raw) if exclude_ranges_raw else []
    video_durations_ms = _probe_existing_video_durations_ms(video_paths)
    eff_rate = _resolve_validation_voice_rate(voice_rate)
    eff_expected_cps, eff_p10_cps = _resolve_validation_cps_pair(
        eff_rate,
        expected_cps=expected_cps,
        p10_safe_cps=p10_safe_cps,
    )
    result = validate_narration_script_items(
        items,
        subtitle_index,
        video_paths,
        exclude_ranges=exclude_ranges,
        video_durations_ms=video_durations_ms or None,
        voice_rate=eff_rate,
        expected_cps=eff_expected_cps,
        p10_safe_cps=eff_p10_cps,
    )

    total_ms = 0
    ost1_ms = 0
    eff_ost0_sec = 0.0
    eff_ost1_sec = 0.0
    for item in result.items:
        try:
            start_ms, end_ms, _ = parse_script_timestamp_range(item.get("timestamp", ""))
            dur = max(0, end_ms - start_ms)
            dur_s = dur / 1000.0
            total_ms += dur
            if int(item.get("OST", 0)) == 1:
                ost1_ms += dur
                eff_ost1_sec += dur_s
            else:
                nar_chars = len(re.sub(r"\s+", "", str(item.get("narration") or "")))
                est_tts_s = nar_chars / max(0.1, eff_expected_cps)
                eff_ost0_sec += min(dur_s, est_tts_s)
        except Exception:
            pass

    eff_total_sec = eff_ost0_sec + eff_ost1_sec
    eff_ost_ratio_pct = round((eff_ost1_sec / eff_total_sec) * 100.0, 1) if eff_total_sec > 0 else 0.0
    raw_ost_ratio_pct = round((ost1_ms / total_ms) * 100.0, 1) if total_ms > 0 else 0.0

    is_valid = bool(result.valid)
    errors = list(result.errors)
    warnings = list(result.warnings)

    cameo_ranges = _detect_cameo_soft_exclude_ranges(subtitle_text)
    if cameo_ranges:
        for item in result.items:
            try:
                s_ms, e_ms, canon_ts = parse_script_timestamp_range(item.get("timestamp", ""))
                vid = int(item.get("video_id", 1) or 1)
                cid = int(item.get("_id", 0))
            except Exception:
                continue
            for cr in cameo_ranges:
                if cr["video_id"] == vid and s_ms < cr["end_ms"] and e_ms > cr["start_ms"]:
                    warnings.append(
                        f"CAMEO_CREDIT_OVERLAP: 片段 _id={cid} ({canon_ts}) 重叠客串/致谢/预告软排除区间 ({cr['range']}: {cr['matched_text']})"
                    )
    narration_copy_audit: Optional[Dict[str, Any]] = None
    if narration_copy_path:
        copy_path = Path(narration_copy_path).expanduser().resolve()
        if not copy_path.exists():
            raise FileNotFoundError(f"Narration copy file not found: {narration_copy_path}")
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
        if strict_copy and not (0.98 <= coverage_ratio <= 1.02):
            is_valid = False
            errors.append(
                f"解说正文覆盖率超出严格阈值 98%-102%: {coverage_ratio:.2%} ({len(script_norm)}/{len(copy_norm)} 字符)"
            )

    saved_output: Optional[str] = None
    if is_valid and output_path:
        out_path = Path(output_path).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result.items, ensure_ascii=False, indent=2), encoding="utf-8")
        saved_output = str(out_path)

    overlong_trim_count = sum(1 for w in warnings if str(w).startswith("OVERLONG_SOURCE_TRIM:"))
    payload: Dict[str, Any] = {
        "valid": is_valid,
        "errors": errors,
        "warnings": warnings,
        "item_count": len(result.items),
        "expected_cps": eff_expected_cps,
        "p10_safe_cps": eff_p10_cps,
        "estimated_total_seconds": round(total_ms / 1000.0, 2),
        "estimated_rendered_seconds": round(eff_total_sec, 2),
        "estimated_ost_ratio_percent": eff_ost_ratio_pct,
        "raw_ost_ratio_percent": raw_ost_ratio_pct,
        "overlong_source_trim_count": overlong_trim_count,
        "soft_exclude_ranges": cameo_ranges,
        "output": saved_output,
        "_normalized_items": result.items,
    }
    if narration_copy_audit is not None:
        payload["narration_copy_audit"] = narration_copy_audit
    return payload


def _renumber_script_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    renumbered: List[Dict[str, Any]] = []
    for new_id, raw_item in enumerate(items, start=1):
        item = dict(raw_item)
        item["_id"] = new_id
        if int(item.get("OST", 0)) == 1:
            item["narration"] = f"播放原片+{new_id}"
        renumbered.append(item)
    return renumbered


def _parse_time_arg_to_seconds(raw: str) -> float:
    text = str(raw or "").strip()
    if not text:
        raise ValueError("Empty timestamp value")
    if ":" not in text:
        return float(text)
    parts = text.replace(",", ".").split(":")
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    raise ValueError(f"Unsupported timestamp format: {raw}")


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

    payload = _validate_and_save_script(
        items,
        subtitles_path=args.subtitles,
        videos=args.videos or [],
        output_path=args.output or "",
        narration_copy_path=getattr(args, "narration_copy", "") or "",
        strict_copy=bool(getattr(args, "strict_copy", False)),
        exclude_ranges_raw=getattr(args, "exclude_ranges", "") or "",
        voice_rate=float(getattr(args, "voice_rate", 0.0) or 0.0),
        expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
        p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
    )
    payload.pop("_normalized_items", None)
    _emit({"status": "ok", **payload})


def cmd_detect_scenes(args: argparse.Namespace) -> None:
    raw_sfps = getattr(args, "sample_fps", None)
    eff_sample_fps = 3.0 if raw_sfps is None else max(0.0, float(raw_sfps))
    result = detect_scene_cuts(
        args.video,
        threshold=args.threshold,
        min_gap_seconds=args.min_gap,
        start_seconds=args.start,
        end_seconds=args.end,
        sample_fps=eff_sample_fps,
        max_workers=int(getattr(args, "scene_workers", 0) or 0),
    )
    saved_output: Optional[str] = None
    if args.output:
        out_path = Path(args.output).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.suffix.lower() == ".json":
            out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            lines = [
                f"# Scene cuts for {Path(result['video']).name} (threshold={result['threshold']}, min_gap={result['min_gap_seconds']}s, total={result['cut_count']})"
            ]
            for c in result["cuts"]:
                lines.append(f"{c['hms']} ({c['seconds']:.2f}s)")
            out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        saved_output = str(out_path)
    if getattr(args, "compact", False):
        compact_out: Dict[str, Any] = {
            "status": "ok",
            "video": result["video"],
            "output": saved_output,
            "threshold": result["threshold"],
            "min_gap_seconds": result["min_gap_seconds"],
            "cut_count": result["cut_count"],
        }
        if "sample_fps" in result:
            compact_out["sample_fps"] = result["sample_fps"]
        if "chunk_count" in result:
            compact_out["chunk_count"] = result["chunk_count"]
        _emit(compact_out)
        return
    _emit({"status": "ok", "output": saved_output, **result})


def _parse_subtitle_header_and_blocks(raw_sub: str) -> tuple[List[str], List[tuple[int, str]]]:
    """Extract '# 视频 ...' / '字幕文件:...' header lines separately from SRT blocks (never swallowing cue #1)."""
    ts_re = re.compile(r"(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,\.]\d{3})")
    header_lines: List[str] = []
    body_lines: List[str] = []
    in_header = True

    for line in str(raw_sub or "").splitlines():
        s = line.strip()
        if in_header:
            if not s:
                continue
            if s.startswith("# ") or s.startswith("#视频") or s.startswith("字幕文件:") or s.startswith("字幕文件："):
                header_lines.append(s)
                continue
            in_header = False
        body_lines.append(line)

    # Group body lines into individual SRT cue blocks by detecting timestamp lines
    blocks: List[tuple[int, str]] = []
    n = len(body_lines)
    i = 0
    while i < n:
        line = body_lines[i]
        s = line.strip()
        if not s:
            i += 1
            continue
        # Detect cue starting with numeric index followed by timestamp line
        if s.isdigit() and i + 1 < n and ts_re.search(body_lines[i + 1]):
            cue_lines = [s, body_lines[i + 1].strip()]
            m = ts_re.search(body_lines[i + 1])
            start_ms = int(round(_parse_time_arg_to_seconds(m.group(1)) * 1000)) if m else 0
            i += 2
            while i < n:
                nxt = body_lines[i].strip()
                if not nxt:
                    i += 1
                    break
                if nxt.isdigit() and i + 1 < n and ts_re.search(body_lines[i + 1]):
                    break
                if ts_re.search(nxt):
                    break
                cue_lines.append(nxt)
                i += 1
            blocks.append((start_ms, "\n".join(cue_lines)))
            continue
        # Detect cue starting directly with timestamp line (no numeric index)
        m = ts_re.search(s)
        if m:
            start_ms = int(round(_parse_time_arg_to_seconds(m.group(1)) * 1000))
            cue_lines = [s]
            i += 1
            while i < n:
                nxt = body_lines[i].strip()
                if not nxt:
                    i += 1
                    break
                if nxt.isdigit() and i + 1 < n and ts_re.search(body_lines[i + 1]):
                    break
                if ts_re.search(nxt):
                    break
                cue_lines.append(nxt)
                i += 1
            blocks.append((start_ms, "\n".join(cue_lines)))
            continue
        # Non-cue orphan line: attach to previous block or start fallback block
        if blocks:
            prev_ms, prev_txt = blocks[-1]
            blocks[-1] = (prev_ms, prev_txt + "\n" + s)
        else:
            blocks.append((0, s))
        i += 1

    return header_lines, blocks


def _load_scene_cut_entries(scene_cuts_path: Path) -> List[tuple[float, str]]:
    """Load scene cut entries as (seconds, display_line) from .json or .txt."""
    text = scene_cuts_path.read_text(encoding="utf-8")
    if scene_cuts_path.suffix.lower() == ".json":
        data = json.loads(text)
        cuts = data.get("cuts", data) if isinstance(data, dict) else data
        entries: List[tuple[float, str]] = []
        for c in cuts or []:
            sec = float(c.get("seconds", 0.0))
            hms = str(c.get("hms") or "")
            entries.append((sec, f"{hms} ({sec:.2f}s)" if hms else f"{sec:.2f}s"))
        return entries
    sec_re = re.compile(r"\((\d+(?:\.\d+)?)s\)")
    hms_re = re.compile(r"^(\d{2}:\d{2}:\d{2}(?:[.,]\d+)?)")
    entries = []
    for raw_line in text.splitlines():
        s = raw_line.strip()
        if not s or s.startswith("#"):
            continue
        m_sec = sec_re.search(s)
        if m_sec:
            entries.append((float(m_sec.group(1)), s))
            continue
        m_hms = hms_re.match(s)
        if m_hms:
            entries.append((_parse_time_arg_to_seconds(m_hms.group(1)), s))
    return entries


def _partition_copy_text(
    raw_copy: str,
    shard_count: int,
    *,
    copy_split_line: int = 0,
    copy_split_lines: Optional[List[int]] = None,
) -> tuple[List[str], List[int]]:
    """Partition narration copy into `shard_count` contiguous chunks without losing any characters."""
    lines = raw_copy.splitlines()
    if shard_count <= 1:
        return [raw_copy.strip()], []

    # Manual line splits
    if copy_split_lines and len(copy_split_lines) == shard_count - 1:
        indices = [max(1, min(len(lines), int(ln) - 1)) for ln in copy_split_lines]
        bounds = [0] + sorted(indices) + [len(lines)]
        parts = ["\n".join(lines[bounds[i] : bounds[i + 1]]).strip() for i in range(shard_count)]
        return parts, [idx + 1 for idx in sorted(indices)]

    if shard_count == 2 and copy_split_line and copy_split_line > 1:
        split_idx = min(len(lines), int(copy_split_line) - 1)
        return [
            "\n".join(lines[:split_idx]).strip(),
            "\n".join(lines[split_idx:]).strip(),
        ], [split_idx + 1]

    non_empty_lines = [ln for ln in lines if ln.strip()]
    # If enough lines exist, split along line boundaries by balanced non-whitespace character count
    if len(non_empty_lines) >= shard_count:
        line_weights = [len(re.sub(r"\s+", "", ln)) for ln in lines]
        total_chars = max(1, sum(line_weights))
        split_indices: List[int] = []
        acc = 0
        next_shard = 1
        for i, w in enumerate(line_weights):
            acc += w
            while next_shard < shard_count and acc >= (total_chars * next_shard / shard_count):
                # Ensure remaining shards still have lines
                idx = min(i + 1, len(lines) - (shard_count - next_shard))
                if not split_indices or idx > split_indices[-1]:
                    split_indices.append(idx)
                else:
                    split_indices.append(min(len(lines) - 1, split_indices[-1] + 1))
                next_shard += 1
        while len(split_indices) < shard_count - 1:
            last = split_indices[-1] if split_indices else 0
            split_indices.append(min(len(lines), last + 1))
        bounds = [0] + split_indices[: shard_count - 1] + [len(lines)]
        parts = ["\n".join(lines[bounds[i] : bounds[i + 1]]).strip() for i in range(shard_count)]
        return parts, [idx + 1 for idx in split_indices[: shard_count - 1]]

    # Otherwise split along sentence boundaries so single-paragraph copy still partitions cleanly
    sentences = [s for s in re.split(r"(?<=[。！？；.!?;])", raw_copy.strip()) if s]
    if len(sentences) < shard_count:
        sentences = [raw_copy.strip()]
    weights = [len(re.sub(r"\s+", "", s)) for s in sentences]
    total_chars = max(1, sum(weights))
    parts_acc: List[List[str]] = [[] for _ in range(shard_count)]
    cur_shard = 0
    acc = 0
    for idx, (sent, w) in enumerate(zip(sentences, weights)):
        parts_acc[cur_shard].append(sent)
        acc += w
        remaining_sents = len(sentences) - idx - 1
        remaining_shards = shard_count - cur_shard - 1
        if cur_shard < shard_count - 1 and (
            acc >= total_chars * (cur_shard + 1) / shard_count or remaining_sents <= remaining_shards
        ):
            cur_shard += 1
    return ["".join(p).strip() for p in parts_acc], []


_ANCHOR_STOPWORDS = frozenset({
    "这个", "那个", "我们", "他们", "她们", "你们", "一个", "已经", "没有", "因为", "所以", "但是",
    "如果", "就是", "不是", "还是", "可以", "自己", "什么", "怎么", "时候", "突然", "立刻", "直接",
    "随后", "然后", "此时", "原来", "其实", "竟然", "居然", "开始", "终于", "继续", "发现", "知道",
    "看到", "听到", "告诉", "这里", "那里", "现在", "以前", "之后", "之前", "一直", "一样", "这样",
})
_PLOT_TS_RANGE_RE = re.compile(
    r"(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?)\s*[-–—~至到]\s*(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?)"
)


def _extract_anchor_tokens(text: str) -> List[str]:
    """Extract distinctive CJK 2-3 char n-grams and alphanumeric/year anchors for semantic alignment."""
    tokens: List[str] = []
    cleaned = str(text or "")
    for m in re.findall(r"[A-Za-z0-9]{2,}", cleaned):
        tokens.append(m.lower())
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", cleaned):
        n = len(seg)
        for i in range(n - 1):
            bg = seg[i : i + 2]
            if bg not in _ANCHOR_STOPWORDS:
                tokens.append(bg)
        for i in range(n - 2):
            tg = seg[i : i + 3]
            tokens.append(tg)
    return tokens


def _parse_plot_analysis_anchors(plot_text: str) -> List[Tuple[float, float, List[str]]]:
    """Extract (start_sec, end_sec, tokens) rows from plot_analysis.md timeline tables."""
    entries: List[Tuple[float, float, List[str]]] = []
    for line in str(plot_text or "").splitlines():
        if "|" not in line:
            continue
        m = _PLOT_TS_RANGE_RE.search(line)
        if not m:
            continue
        try:
            s_sec = _parse_time_arg_to_seconds(m.group(1))
            e_sec = _parse_time_arg_to_seconds(m.group(2))
        except Exception:
            continue
        if e_sec <= s_sec:
            continue
        toks = _extract_anchor_tokens(line)
        if toks:
            entries.append((s_sec, e_sec, toks))
    return entries


def _align_copy_shards_to_subtitles(
    copy_parts: Sequence[str],
    parsed_blocks: Sequence[Tuple[int, str]],
    *,
    plot_analysis_text: str = "",
) -> Tuple[Optional[List[float]], bool]:
    """Align narration copy shards to subtitle timeline via IDF-weighted anchor overlap + monotonic DP.

    Returns (cut_points_sec_or_None, opening_hook_hint).
    """
    import math

    shard_count = len(copy_parts)
    if shard_count < 2 or len(parsed_blocks) < shard_count * 4:
        return None, False

    min_sec = parsed_blocks[0][0] / 1000.0
    max_sec = max(min_sec + 1.0, parsed_blocks[-1][0] / 1000.0)
    span_sec = max_sec - min_sec

    # Build ~24-60 evenly spaced timeline bins (approx 30-60s each)
    n_bins = max(shard_count * 4, min(60, int(round(span_sec / 35.0)) or shard_count * 4))
    bin_dur = span_sec / float(n_bins)
    bin_tokens: List[Dict[str, float]] = [{} for _ in range(n_bins)]

    for start_ms, block_text in parsed_blocks:
        b = min(n_bins - 1, max(0, int((start_ms / 1000.0 - min_sec) / bin_dur)))
        # Strip numeric index and timestamp line from block_text before tokenizing
        text_lines = [ln for ln in block_text.splitlines() if "-->" not in ln and not ln.strip().isdigit()]
        for tok in _extract_anchor_tokens(" ".join(text_lines)):
            bin_tokens[b][tok] = bin_tokens[b].get(tok, 0.0) + 1.0

    # Boost bin tokens with plot_analysis.md timeline rows (weight 2.0)
    if plot_analysis_text:
        for s_sec, e_sec, toks in _parse_plot_analysis_anchors(plot_analysis_text):
            b0 = min(n_bins - 1, max(0, int((s_sec - min_sec) / bin_dur)))
            b1 = min(n_bins - 1, max(b0, int((e_sec - min_sec) / bin_dur)))
            for b in range(b0, b1 + 1):
                for tok in toks:
                    bin_tokens[b][tok] = bin_tokens[b].get(tok, 0.0) + 2.0

    # Compute IDF weights across bins
    df: Dict[str, int] = {}
    for bt in bin_tokens:
        for tok in bt:
            df[tok] = df.get(tok, 0) + 1
    if not df:
        return None, False

    idf = {tok: math.log((n_bins + 1.0) / (cnt + 1.0)) + 1.0 for tok, cnt in df.items()}

    # Build per-shard token sets & detect opening flash-forward hook in copy_parts[0]
    shard_toks: List[Dict[str, float]] = []
    for idx, cp in enumerate(copy_parts):
        # For shard 0, exclude first paragraph if it looks like a cross-episode hook
        text_for_align = cp
        if idx == 0:
            paras = [p.strip() for p in re.split(r"\n\s*\n", cp.strip()) if p.strip()]
            if len(paras) >= 3:
                text_for_align = "\n\n".join(paras[1:])
        counts: Dict[str, float] = {}
        for tok in _extract_anchor_tokens(text_for_align):
            if tok in idf:
                counts[tok] = counts.get(tok, 0.0) + 1.0
        shard_toks.append(counts)

    # Opening hook heuristic: does paragraph 1 of copy_part1 strongly match the second half of the episode?
    opening_hook_hint = False
    first_paras = [p.strip() for p in re.split(r"\n\s*\n", copy_parts[0].strip()) if p.strip()]
    if len(first_paras) >= 2:
        p1_toks = set(_extract_anchor_tokens(first_paras[0])) & set(idf.keys())
        if p1_toks:
            early_bins = range(0, max(1, n_bins // 4))
            late_bins = range(max(1, n_bins // 2), n_bins)
            early_hit = sum(idf[t] for t in p1_toks if any(t in bin_tokens[b] for b in early_bins))
            late_hit = sum(idf[t] for t in p1_toks if any(t in bin_tokens[b] for b in late_bins))
            if late_hit >= max(6.0, early_hit * 0.75):
                opening_hook_hint = True

    # Score matrix: score[k][b] = IDF-weighted overlap between shard k and bin b
    score: List[List[float]] = []
    total_signal = 0.0
    for k in range(shard_count):
        row = []
        st = shard_toks[k]
        for b in range(n_bins):
            bt = bin_tokens[b]
            val = 0.0
            for tok, cnt in st.items():
                if tok in bt:
                    val += min(cnt, bt[tok]) * idf[tok]
            row.append(val)
            total_signal += val
        score.append(row)

    if total_signal < 5.0:
        return None, opening_hook_hint

    # Prefix sums for O(1) segment score lookup
    pref = [[0.0] * (n_bins + 1) for _ in range(shard_count)]
    for k in range(shard_count):
        acc = 0.0
        for b in range(n_bins):
            acc += score[k][b]
            pref[k][b + 1] = acc

    # Monotonic DP: assign contiguous non-empty bin ranges [b_start, b_end) to shards 0..shard_count-1
    min_bins_per_shard = max(2, n_bins // (shard_count * 3))
    ideal_bins = n_bins / float(shard_count)
    # Mild balance penalty scaled to average signal per bin
    avg_bin_sig = total_signal / max(1.0, float(n_bins * shard_count))
    bal_weight = avg_bin_sig * 0.15

    neg_inf = -1e18
    dp = [[neg_inf] * (n_bins + 1) for _ in range(shard_count + 1)]
    parent = [[-1] * (n_bins + 1) for _ in range(shard_count + 1)]
    dp[0][0] = 0.0

    for k in range(1, shard_count + 1):
        lo_end = k * min_bins_per_shard
        hi_end = n_bins - (shard_count - k) * min_bins_per_shard
        for end_b in range(lo_end, hi_end + 1):
            start_lo = (k - 1) * min_bins_per_shard
            start_hi = end_b - min_bins_per_shard
            best_v = neg_inf
            best_p = -1
            for start_b in range(start_lo, start_hi + 1):
                if dp[k - 1][start_b] <= neg_inf / 2:
                    continue
                seg_sig = pref[k - 1][end_b] - pref[k - 1][start_b]
                seg_len = end_b - start_b
                penalty = bal_weight * abs(seg_len - ideal_bins)
                cand = dp[k - 1][start_b] + seg_sig - penalty
                if cand > best_v:
                    best_v = cand
                    best_p = start_b
            dp[k][end_b] = best_v
            parent[k][end_b] = best_p

    if dp[shard_count][n_bins] <= neg_inf / 2:
        return None, opening_hook_hint

    # Backtrack cut bin indices
    cut_bins: List[int] = []
    cur = n_bins
    for k in range(shard_count, 1, -1):
        prev = parent[k][cur]
        cut_bins.append(prev)
        cur = prev
    cut_bins.reverse()

    cut_points_sec = [round(min_sec + cb * bin_dur, 2) for cb in cut_bins]
    # Ensure strictly increasing
    for i in range(1, len(cut_points_sec)):
        if cut_points_sec[i] <= cut_points_sec[i - 1]:
            return None, opening_hook_hint
    return cut_points_sec, opening_hook_hint


_CALIBRATED_HEADER_RE = re.compile(r"^#\s*(?:Calibrated\s+(?:offset|scale)|Offset\s+applied)\s*:", re.IGNORECASE | re.MULTILINE)


def _detect_unapplied_subtitle_calibration(
    sub_path: Path,
    raw_sub: str,
    out_dir: Path,
) -> Optional[Dict[str, Any]]:
    """Return unapplied calibration dict ({offset_seconds, scale, has_mid_cut, suspected_cuts, source_path}) if metadata reports drift/offset/cut."""
    if "_calibrated" in sub_path.stem.lower() or _CALIBRATED_HEADER_RE.search(raw_sub or ""):
        return None
    search_dirs: List[Path] = []
    for d in (sub_path.parent, out_dir, out_dir.parent):
        try:
            rd = d.resolve()
        except Exception:
            rd = d
        if rd not in search_dirs:
            search_dirs.append(rd)

    for d in search_dirs:
        cal_p = d / "calibration_report.json"
        if cal_p.exists():
            try:
                cdata = json.loads(cal_p.read_text(encoding="utf-8"))
                if bool(cdata.get("applied", False)):
                    return None
                raw_off = (
                    cdata.get("offset_sec")
                    if cdata.get("offset_sec") is not None
                    else cdata.get("offset_seconds")
                    if cdata.get("offset_seconds") is not None
                    else cdata.get("recommended_offset_seconds")
                    if cdata.get("recommended_offset_seconds") is not None
                    else cdata.get("estimated_offset_seconds")
                )
                raw_scale = (
                    cdata.get("scale")
                    if cdata.get("scale") is not None
                    else cdata.get("recommended_scale")
                    if cdata.get("recommended_scale") is not None
                    else cdata.get("time_scale")
                )
                off_val = float(raw_off) if raw_off is not None else 0.0
                scale_val = float(raw_scale) if raw_scale is not None else 1.0
                has_cut = bool(cdata.get("has_mid_cut", False))
                if abs(off_val) > 0.5 or abs(scale_val - 1.0) > 0.0004 or has_cut:
                    return {
                        "offset_seconds": off_val,
                        "scale": scale_val,
                        "has_mid_cut": has_cut,
                        "suspected_cuts": cdata.get("suspected_cuts", []),
                        "source_path": cal_p,
                    }
            except Exception:
                pass

    for d in search_dirs:
        prep_p = d / "stage1_prep_manifest.json"
        if prep_p.exists():
            try:
                pdata = json.loads(prep_p.read_text(encoding="utf-8"))
                est = pdata.get("srt_offset_estimate") or {}
                if (
                    bool(pdata.get("srt_offset_applied", False))
                    or bool(pdata.get("auto_aligned_srt", False))
                    or bool(est.get("auto_applied", False))
                ):
                    return None
                if (
                    abs(float(pdata.get("applied_offset_seconds") or 0.0)) > 0.01
                    or abs(float(pdata.get("applied_srt_offset_seconds") or 0.0)) > 0.01
                    or abs(float(pdata.get("applied_srt_scale") or 1.0) - 1.0) > 0.0004
                ):
                    return None
                raw_off = (
                    est.get("recommended_offset_seconds")
                    if est.get("recommended_offset_seconds") is not None
                    else est.get("offset_seconds")
                )
                raw_scale = est.get("recommended_scale")
                off_val = float(raw_off) if raw_off is not None else 0.0
                scale_val = float(raw_scale) if raw_scale is not None else 1.0
                has_cut = bool(est.get("has_mid_cut", False))
                needs_cal = est.get("needs_calibration")
                if needs_cal is False and not has_cut and abs(off_val) <= 0.5 and abs(scale_val - 1.0) <= 0.0004:
                    continue
                if abs(off_val) > 0.5 or abs(scale_val - 1.0) > 0.0004 or has_cut:
                    return {
                        "offset_seconds": off_val,
                        "scale": scale_val,
                        "has_mid_cut": has_cut,
                        "suspected_cuts": est.get("suspected_cuts", []),
                        "source_path": prep_p,
                    }
            except Exception:
                pass
    return None


def _detect_unapplied_subtitle_offset(
    sub_path: Path,
    raw_sub: str,
    out_dir: Path,
) -> Optional[Tuple[float, Path]]:
    """Backward-compatible helper returning (offset_seconds, source_meta_path) when unapplied calibration is detected."""
    info = _detect_unapplied_subtitle_calibration(sub_path, raw_sub, out_dir)
    if info is None:
        return None
    return float(info["offset_seconds"]), info["source_path"]


_HOOK_TS_RE = re.compile(r"\b(\d{1,2}:\d{2}:\d{2})\b")


def _extract_packaging_hook_brief(packaging_path: Path, out_dir: Path) -> Dict[str, Any]:
    """Parse packaging.md or packaging_plan.json and write <out_dir>/shards/hook_brief.md for sm-part-1."""
    raw = packaging_path.read_text(encoding="utf-8")
    selected_title = ""
    selected_thumb = ""
    hook_timestamps: List[str] = []
    hook_directives: List[str] = []
    keep_secret: List[str] = []

    def _add_ts(val: Any) -> None:
        if isinstance(val, (list, tuple)):
            for x in val:
                _add_ts(x)
            return
        for m in _HOOK_TS_RE.findall(str(val or "")):
            parts = m.split(":")
            norm = f"{int(parts[0]):02d}:{int(parts[1]):02d}:{int(parts[2]):02d}"
            if norm not in hook_timestamps:
                hook_timestamps.append(norm)

    def _add_secret(val: Any) -> None:
        if isinstance(val, (list, tuple)):
            for x in val:
                _add_secret(x)
            return
        for tok in re.split(r"[,，、\n]+", str(val or "")):
            t = tok.strip().strip("`")
            if t and t not in keep_secret:
                keep_secret.append(t)

    parsed_json: Any = None
    if packaging_path.suffix.lower() == ".json":
        parsed_json = json.loads(raw)
    else:
        stripped = raw.lstrip()
        if stripped.startswith("{") or stripped.startswith("["):
            try:
                parsed_json = json.loads(raw)
            except Exception:
                parsed_json = None

    if isinstance(parsed_json, dict):
        sel = (
            parsed_json.get("selected_option")
            or parsed_json.get("selected")
            or parsed_json.get("recommended")
            or (
                parsed_json.get("top_options")[0]
                if isinstance(parsed_json.get("top_options"), list) and parsed_json.get("top_options")
                else {}
            )
            or {}
        )
        if not isinstance(sel, dict):
            sel = {}
        selected_title = str(
            sel.get("title")
            or sel.get("selected_title")
            or parsed_json.get("selected_title")
            or parsed_json.get("title")
            or ""
        ).strip()
        selected_thumb = str(
            sel.get("thumbnail_text")
            or sel.get("cover_text")
            or parsed_json.get("selected_thumbnail_text")
            or parsed_json.get("thumbnail_text")
            or ""
        ).strip()
        for key in ("hook_timestamps", "suggested_timestamps", "cover_timestamps", "selected_cover_timestamps"):
            if key in sel:
                _add_ts(sel.get(key))
            if key in parsed_json:
                _add_ts(parsed_json.get(key))
        for key in ("hook_anchor", "opening_hook", "hook_directive", "hook_directives", "hook_instruction", "hook_formula"):
            for container in (sel, parsed_json):
                val = container.get(key)
                if isinstance(val, str) and val.strip():
                    if val.strip() not in hook_directives:
                        hook_directives.append(val.strip())
                    _add_ts(val)
                elif isinstance(val, list):
                    for item in val:
                        s = str(item or "").strip()
                        if s and s not in hook_directives:
                            hook_directives.append(s)
                        _add_ts(s)
                elif isinstance(val, dict):
                    for dk, dv in val.items():
                        s = f"{dk}: {dv}"
                        if s not in hook_directives:
                            hook_directives.append(s)
                        _add_ts(dv)
        for key in ("keep_secret", "spoiler_redlines"):
            if key in sel:
                _add_secret(sel.get(key))
            if key in parsed_json:
                _add_secret(parsed_json.get(key))
    else:
        for line in raw.splitlines():
            s = line.strip()
            m_title = re.match(r"^[-*]?\s*Selected Title\s*[:：]\s*(.+)$", s, re.IGNORECASE)
            if m_title and not selected_title:
                selected_title = m_title.group(1).strip().strip("`")
                continue
            m_thumb = re.match(r"^[-*]?\s*Selected Thumbnail Text\s*[:：]\s*(.+)$", s, re.IGNORECASE)
            if m_thumb and not selected_thumb:
                selected_thumb = m_thumb.group(1).strip().strip("`")
                continue
            m_cov = re.match(r"^[-*]?\s*Selected Cover Timestamps\s*[:：]\s*(.+)$", s, re.IGNORECASE)
            if m_cov:
                _add_ts(m_cov.group(1))
                continue
            m_sec = re.match(r"^[-*]?\s*keep_secret\s*[:：]\s*(.+)$", s, re.IGNORECASE)
            if m_sec:
                _add_secret(m_sec.group(1))
                continue

        # Extract opening-15s Hook section from Markdown
        in_hook_section = False
        for line in raw.splitlines():
            stripped = line.strip()
            if re.match(r"^#{1,3}\s+", stripped):
                if re.search(r"(前\s*15\s*秒|Hook|开场钩子|开篇钩子)", stripped, re.IGNORECASE):
                    in_hook_section = True
                    continue
                elif in_hook_section:
                    break
            if in_hook_section and stripped and not stripped.startswith("---"):
                hook_directives.append(stripped)
                if not re.search(r"(严禁|禁止|禁区|下集预告|切勿|forbid|exclude|avoid)", stripped, re.IGNORECASE):
                    _add_ts(stripped)
                if len(hook_directives) >= 12:
                    break

    shards_dir = out_dir / "shards"
    shards_dir.mkdir(parents=True, exist_ok=True)
    brief_path = shards_dir / "hook_brief.md"
    lines: List[str] = [
        "# Stage 4A Opening-15s Cold Hook Brief (Auto-Injected for sm-part-1)",
        "",
        f"- Source Packaging: `{packaging_path}`",
    ]
    if selected_title:
        lines.append(f"- Selected Title: `{selected_title}`")
    if selected_thumb:
        lines.append(f"- Selected Thumbnail Text: `{selected_thumb}`")
    if hook_timestamps:
        lines.append("- Suggested Hook / Cover Visual Timestamps: " + ", ".join(f"`{t}`" for t in hook_timestamps))
    else:
        lines.append("- Suggested Hook / Cover Visual Timestamps: (none explicitly listed; anchor from opening hook copy)")
    if keep_secret:
        lines.append("- Spoiler Redlines (`keep_secret` — do NOT spoil in opening Hook visuals): " + ", ".join(keep_secret[:12]))
    lines.extend(
        [
            "",
            "## Allocation Rule for `sm-part-1`",
            "- Claim small dedicated `2.5s–4.5s` sub-windows around the suggested Hook timestamps for opening cold-hook clips (`_id=1..N`).",
            "- Avoid overlapping with later chronological scenes in `sm-part-2..4`; keep Hook clips strictly non-overlapping.",
        ]
    )
    if hook_directives:
        lines.extend(["", "## Opening-15s Hook Anchor & Directives"])
        for d in hook_directives[:12]:
            lines.append(d if d.startswith(("-", "*", "1.", "2.", "3.")) else f"- {d}")
    brief_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "hook_brief_path": str(brief_path),
        "selected_title": selected_title,
        "selected_thumbnail_text": selected_thumb,
        "hook_timestamps": hook_timestamps,
        "keep_secret": keep_secret,
    }


def cmd_split_episode(args: argparse.Namespace) -> None:
    sub_path = Path(args.subtitles).expanduser().resolve()
    if not sub_path.exists():
        _emit({"status": "error", "message": f"Subtitles file not found: {args.subtitles}"}, exit_code=1)
    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    raw_sub = read_subtitle_text(sub_path)
    apply_offset = getattr(args, "apply_offset", None)
    apply_scale = getattr(args, "apply_scale", None)
    ignore_offset_check = bool(getattr(args, "ignore_offset_check", False))
    calibrated_sub_path = ""
    applied_offset_sec: Optional[float] = None
    applied_scale_val: Optional[float] = None

    has_explicit_off = apply_offset is not None and abs(float(apply_offset)) > 1e-6
    has_explicit_scale = apply_scale is not None and abs(float(apply_scale) - 1.0) > 1e-7
    if has_explicit_off or has_explicit_scale:
        applied_offset_sec = round(float(apply_offset or 0.0), 3)
        applied_scale_val = round(float(apply_scale if apply_scale is not None else 1.0), 6)
        shifted_sub = transform_srt_timestamps(raw_sub, scale=applied_scale_val, offset_seconds=applied_offset_sec)
        if has_explicit_scale:
            cal_header = (
                f"# Calibrated offset: {applied_offset_sec:+.2f}s | scale: {applied_scale_val:.6f} "
                f"(source: {sub_path.name})\n"
            )
        else:
            cal_header = f"# Calibrated offset: {applied_offset_sec:+.2f}s (source: {sub_path.name})\n"
        raw_sub = cal_header + shifted_sub
        target_cal = sub_path.parent / "combined_subtitles_calibrated.txt"
        try:
            target_cal.write_text(raw_sub, encoding="utf-8")
        except OSError:
            target_cal = out_dir / "combined_subtitles_calibrated.txt"
            target_cal.write_text(raw_sub, encoding="utf-8")
        calibrated_sub_path = str(target_cal)
    elif not ignore_offset_check:
        cal_info = _detect_unapplied_subtitle_calibration(sub_path, raw_sub, out_dir)
        if cal_info is not None:
            det_off = float(cal_info["offset_seconds"])
            det_scale = float(cal_info["scale"])
            has_cut = bool(cal_info.get("has_mid_cut", False))
            meta_p = cal_info["source_path"]
            hint_flags: List[str] = []
            if abs(det_scale - 1.0) > 0.0004:
                hint_flags.append(f"--apply-scale {det_scale:.6f}")
            if abs(det_off) > 0.5:
                hint_flags.append(f"--apply-offset {det_off:+.2f}")
            hint_cmd = " ".join(hint_flags) if hint_flags else "--apply-offset 0.00"
            if has_cut:
                msg = (
                    f"Detected suspected mid-episode video cut(s) in {meta_p.name} "
                    f"(offset={det_off:+.2f}s, scale={det_scale:.6f}); {sub_path.name} requires segmented/manual alignment."
                )
                hint = (
                    "Inspect suspected_cuts via `film-narration audit-subtitles`, fix subtitle segments first, "
                    "or pass --ignore-offset-check if already aligned."
                )
            else:
                msg = (
                    f"Detected unapplied subtitle calibration in {meta_p.name} "
                    f"(offset={det_off:+.2f}s, scale={det_scale:.6f}), but {sub_path.name} is not calibrated."
                )
                hint = (
                    f"Re-run split-episode with {hint_cmd} to generate "
                    "combined_subtitles_calibrated.txt automatically (or pass --ignore-offset-check if already calibrated)."
                )
            _emit(
                {
                    "status": "error",
                    "code": "SUBTITLE_OFFSET_UNAPPLIED",
                    "detected_offset_seconds": round(det_off, 3),
                    "detected_scale": round(det_scale, 6),
                    "has_mid_cut": has_cut,
                    "suspected_cuts": cal_info.get("suspected_cuts", []),
                    "calibration_source": str(meta_p),
                    "message": msg,
                    "hint": hint,
                },
                exit_code=1,
            )

    header_lines, parsed_blocks = _parse_subtitle_header_and_blocks(raw_sub)
    soft_exclude_ranges = _detect_cameo_soft_exclude_ranges(raw_sub)
    _emit_worker_tools(out_dir)
    if (out_dir.parent / "_worker_tools.py").exists():
        _emit_worker_tools(out_dir.parent)

    hook_brief_info: Optional[Dict[str, Any]] = None
    packaging_arg = getattr(args, "packaging", "") or ""
    if packaging_arg:
        pkg_path = Path(packaging_arg).expanduser().resolve()
        if not pkg_path.exists():
            _emit({"status": "error", "message": f"Packaging file not found: {packaging_arg}"}, exit_code=1)
        hook_brief_info = _extract_packaging_hook_brief(pkg_path, out_dir)

    raw_copy = ""
    total_copy_chars = 0
    if args.copy:
        copy_path = Path(args.copy).expanduser().resolve()
        if not copy_path.exists():
            _emit({"status": "error", "message": f"Narration copy file not found: {args.copy}"}, exit_code=1)
        raw_copy = copy_path.read_text(encoding="utf-8")
        total_copy_chars = len(re.sub(r"\s+", "", raw_copy))

    plot_analysis_text = ""
    plot_arg = getattr(args, "plot_analysis", "") or ""
    if plot_arg:
        pp = Path(plot_arg).expanduser().resolve()
        if pp.exists():
            plot_analysis_text = pp.read_text(encoding="utf-8")

    # Resolve shard count first so copy_parts can drive semantic alignment when cut points are not explicit
    cut_points_arg = getattr(args, "cut_points", "") or ""
    midpoint_arg = getattr(args, "midpoint", "") or ""
    req_shards = int(getattr(args, "shards", 0) or 0)
    raw_read_buf = getattr(args, "read_buffer", None)
    read_buffer_sec = max(0.0, float(45.0 if raw_read_buf is None else raw_read_buf))

    explicit_cuts: Optional[List[float]] = None
    if cut_points_arg.strip():
        explicit_cuts = sorted(_parse_time_arg_to_seconds(t) for t in cut_points_arg.split(",") if t.strip())
        shard_count = len(explicit_cuts) + 1
    elif midpoint_arg.strip() and req_shards in (0, 2):
        explicit_cuts = [_parse_time_arg_to_seconds(midpoint_arg)]
        shard_count = 2
    else:
        if req_shards > 0:
            shard_count = max(2, req_shards)
        else:
            shard_count = 4 if total_copy_chars > 3000 else 2

    copy_parts: List[str] = []
    copy_paths: List[Path] = []
    split_lines_out: List[int] = []
    if args.copy:
        manual_lines_arg = getattr(args, "copy_split_lines", "") or ""
        manual_lines = [int(x.strip()) for x in manual_lines_arg.split(",") if x.strip()] if manual_lines_arg else None
        copy_parts, split_lines_out = _partition_copy_text(
            raw_copy,
            shard_count,
            copy_split_line=int(getattr(args, "copy_split_line", 0) or 0),
            copy_split_lines=manual_lines,
        )
        for k, c_text in enumerate(copy_parts):
            cp = out_dir / f"copy_part{k + 1}.txt"
            cp.write_text(c_text + ("\n" if c_text else ""), encoding="utf-8")
            copy_paths.append(cp)

    alignment_mode = "explicit"
    opening_hook_hint = False
    cut_points_sec: List[float] = []
    if explicit_cuts is not None:
        cut_points_sec = explicit_cuts
    else:
        aligned_cuts: Optional[List[float]] = None
        if copy_parts and parsed_blocks:
            aligned_cuts, opening_hook_hint = _align_copy_shards_to_subtitles(
                copy_parts,
                parsed_blocks,
                plot_analysis_text=plot_analysis_text,
            )
        if aligned_cuts is not None:
            cut_points_sec = aligned_cuts
            alignment_mode = "semantic_anchor"
        else:
            alignment_mode = "uniform"
            if parsed_blocks and len(parsed_blocks) >= shard_count:
                for k in range(1, shard_count):
                    b_idx = int(round(len(parsed_blocks) * k / shard_count))
                    b_idx = max(1, min(len(parsed_blocks) - 1, b_idx))
                    cut_points_sec.append(round(parsed_blocks[b_idx][0] / 1000.0, 2))
            else:
                max_sec = (parsed_blocks[-1][0] / 1000.0) if parsed_blocks else float(shard_count * 60)
                cut_points_sec = [round(max_sec * k / shard_count, 2) for k in range(1, shard_count)]

    cut_points_ms = [int(round(sec * 1000)) for sec in cut_points_sec]
    buf_ms = int(round(read_buffer_sec * 1000))
    sub_buckets: List[List[str]] = [[] for _ in range(shard_count)]
    core_block_counts: List[int] = [0] * shard_count
    for start_ms, block_text in parsed_blocks:
        # Count strict ownership bucket
        owner = 0
        while owner < len(cut_points_ms) and start_ms >= cut_points_ms[owner]:
            owner += 1
        core_block_counts[owner] += 1
        # Include block in any shard whose [write_start - buf, write_end + buf] covers start_ms
        for k in range(shard_count):
            w_lo = (cut_points_ms[k - 1] - buf_ms) if k > 0 else 0
            w_hi = (cut_points_ms[k] + buf_ms) if k < len(cut_points_ms) else 10**12
            if w_lo <= start_ms < w_hi:
                sub_buckets[k].append(block_text)

    prefix = ("\n".join(header_lines) + "\n\n") if header_lines else ""
    sub_paths: List[Path] = []
    for k in range(shard_count):
        sp = out_dir / f"subtitles_part{k + 1}.txt"
        w_start_str = ms_to_timestamp(cut_points_ms[k - 1]) if k > 0 else "00:00:00,000"
        w_end_str = ms_to_timestamp(cut_points_ms[k]) if k < len(cut_points_ms) else "END"
        note = f"# Write range: {w_start_str}-{w_end_str} (includes +/-{read_buffer_sec:.0f}s read-only context buffer)\n" if buf_ms > 0 else ""
        w_lo_ms = cut_points_ms[k - 1] if k > 0 else 0
        w_hi_ms = cut_points_ms[k] if k < len(cut_points_ms) else 10**12
        shard_soft = [r for r in soft_exclude_ranges if r["start_ms"] < w_hi_ms and r["end_ms"] > w_lo_ms]
        if shard_soft:
            note += "# Soft exclude (cameo/credits): " + ", ".join(r["range"] for r in shard_soft) + "\n"
        if k == 0 and hook_brief_info:
            note += f"# Hook brief (sm-part-1): {hook_brief_info['hook_brief_path']}\n"
            if hook_brief_info.get("hook_timestamps"):
                note += "# Suggested hook timestamps: " + ", ".join(hook_brief_info["hook_timestamps"]) + "\n"
        body = "\n\n".join(sub_buckets[k])
        sp.write_text(prefix + note + ("\n" if note and body else "") + body + ("\n" if body else ""), encoding="utf-8")
        sub_paths.append(sp)

    scene_cut_paths: List[str] = []
    scene_cuts_arg = getattr(args, "scene_cuts", "") or ""
    if scene_cuts_arg:
        sc_path = Path(scene_cuts_arg).expanduser().resolve()
        if not sc_path.exists():
            _emit({"status": "error", "message": f"Scene cuts file not found: {scene_cuts_arg}"}, exit_code=1)
        all_cuts = _load_scene_cut_entries(sc_path)
        for k in range(shard_count):
            lo = (cut_points_sec[k - 1] - max(2.0, read_buffer_sec)) if k > 0 else 0.0
            hi = (cut_points_sec[k] + max(2.0, read_buffer_sec)) if k < len(cut_points_sec) else float("inf")
            shard_cuts = [line for sec, line in all_cuts if lo <= sec <= hi]
            out_sc = out_dir / f"scene_cuts_part{k + 1}.txt"
            header_sc = f"# Scene cuts part {k + 1}/{shard_count} ({lo:.1f}s - {hi:.1f}s, total={len(shard_cuts)})" if hi != float("inf") else f"# Scene cuts part {k + 1}/{shard_count} ({lo:.1f}s - end, total={len(shard_cuts)})"
            out_sc.write_text("\n".join([header_sc, *shard_cuts]) + "\n", encoding="utf-8")
            scene_cut_paths.append(str(out_sc))

    shards_meta: List[Dict[str, Any]] = []
    for k in range(shard_count):
        w_start_s = round(cut_points_sec[k - 1], 2) if k > 0 else 0.0
        w_end_s = round(cut_points_sec[k], 2) if k < len(cut_points_sec) else None
        w_start_ts = ms_to_timestamp(cut_points_ms[k - 1]) if k > 0 else "00:00:00,000"
        w_end_ts = ms_to_timestamp(cut_points_ms[k]) if k < len(cut_points_ms) else "END"
        w_lo_ms = cut_points_ms[k - 1] if k > 0 else 0
        w_hi_ms = cut_points_ms[k] if k < len(cut_points_ms) else 10**12
        entry: Dict[str, Any] = {
            "shard_id": k + 1,
            "start_seconds": w_start_s,
            "end_seconds": w_end_s,
            "write_range": f"{w_start_ts}-{w_end_ts}",
            "read_buffer_seconds": read_buffer_sec,
            "subtitles_path": str(sub_paths[k]),
            "subtitle_blocks": core_block_counts[k],
            "buffered_subtitle_blocks": len(sub_buckets[k]),
            "soft_exclude_ranges": [r for r in soft_exclude_ranges if r["start_ms"] < w_hi_ms and r["end_ms"] > w_lo_ms],
        }
        if copy_paths:
            entry["copy_path"] = str(copy_paths[k])
            entry["copy_chars"] = len(re.sub(r"\s+", "", copy_parts[k]))
        if scene_cut_paths:
            entry["scene_cuts_path"] = scene_cut_paths[k]
        if k == 0 and hook_brief_info:
            entry["hook_brief_path"] = hook_brief_info["hook_brief_path"]
            entry["hook_timestamps"] = hook_brief_info["hook_timestamps"]
        shards_meta.append(entry)

    payload: Dict[str, Any] = {
        "status": "ok",
        "shard_count": shard_count,
        "alignment_mode": alignment_mode,
        "opening_hook_hint": bool(opening_hook_hint or (hook_brief_info and hook_brief_info.get("hook_timestamps"))),
        "read_buffer_seconds": read_buffer_sec,
        "cut_points_seconds": [round(s, 2) for s in cut_points_sec],
        "total_subtitle_blocks": len(parsed_blocks),
        "soft_exclude_ranges": soft_exclude_ranges,
        "shards": shards_meta,
    }
    if hook_brief_info:
        payload["hook_brief_path"] = hook_brief_info["hook_brief_path"]
        payload["hook_timestamps"] = hook_brief_info["hook_timestamps"]
    if calibrated_sub_path:
        payload["calibrated_subtitles_path"] = calibrated_sub_path
        payload["applied_offset_seconds"] = applied_offset_sec
        if applied_scale_val is not None and abs(applied_scale_val - 1.0) > 1e-7:
            payload["applied_scale"] = applied_scale_val
    if shard_count == 2:
        payload.update(
            {
                "midpoint_seconds": round(cut_points_sec[0], 2),
                "subtitles_part1": str(sub_paths[0]),
                "subtitles_part2": str(sub_paths[1]),
                "part1_subtitle_blocks": core_block_counts[0],
                "part2_subtitle_blocks": core_block_counts[1],
            }
        )
        if copy_paths:
            payload.update(
                {
                    "copy_part1": str(copy_paths[0]),
                    "copy_part2": str(copy_paths[1]),
                    "copy_split_line": split_lines_out[0] if split_lines_out else 1,
                    "part1_copy_chars": len(re.sub(r"\s+", "", copy_parts[0])),
                    "part2_copy_chars": len(re.sub(r"\s+", "", copy_parts[1])),
                }
            )
    _emit(payload)


def cmd_merge_scripts(args: argparse.Namespace) -> None:
    merged: List[Dict[str, Any]] = []
    input_counts: List[Dict[str, Any]] = []
    for inp in args.inputs:
        p = Path(inp).expanduser().resolve()
        if not p.exists():
            _emit({"status": "error", "message": f"Input script not found: {inp}"}, exit_code=1)
        part_items = _extract_script_items(json.loads(p.read_text(encoding="utf-8")))
        merged.extend(part_items)
        input_counts.append({"path": str(p), "count": len(part_items)})

    renumbered = _renumber_script_items(merged)
    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(renumbered, ensure_ascii=False, indent=2), encoding="utf-8")

    payload: Dict[str, Any] = {
        "status": "ok",
        "output": str(out_path),
        "item_count": len(renumbered),
        "inputs": input_counts,
    }

    verified_items = renumbered
    if args.subtitles:
        val = _validate_and_save_script(
            renumbered,
            subtitles_path=args.subtitles,
            videos=args.videos or [],
            output_path=args.validated_output or "",
            narration_copy_path=args.narration_copy or "",
            strict_copy=bool(args.strict_copy),
            exclude_ranges_raw=getattr(args, "exclude_ranges", "") or "",
            voice_rate=float(getattr(args, "voice_rate", 0.0) or 0.0),
            expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
            p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
        )
        normalized = val.pop("_normalized_items", renumbered)
        payload["validation"] = val
        if val.get("valid"):
            verified_items = normalized

    verify_out = getattr(args, "verify_output_dir", "") or ""
    if verify_out and (args.videos or []) and ((not args.subtitles) or payload.get("validation", {}).get("valid", False)):
        vf_res = extract_script_verification_sheets(
            script_items=verified_items,
            video_paths=args.videos,
            output_dir=verify_out,
            frames_per_clip=2,
            cols=2,
            rows=6,
            image_format="jpg",
            jpeg_quality=4,
        )
        vf_dir = Path(verify_out).expanduser().resolve()
        script_for_manifest = str(Path(args.validated_output).expanduser().resolve()) if args.validated_output else str(out_path)
        vf_manifest_path = vf_dir / "verify_manifest.json"
        vf_manifest_path.write_text(
            json.dumps({"script": script_for_manifest, **vf_res}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        payload["verify_frames"] = {
            "output_dir": str(vf_dir),
            "manifest_path": str(vf_manifest_path),
            "clip_count": vf_res.get("clip_count", 0),
            "sheet_count": vf_res.get("sheet_count", 0),
            "sheet_paths": [s["sheet_path"] for s in vf_res.get("sheets", [])],
        }
        slice_out = getattr(args, "slice_output_dir", "") or ""
        if slice_out:
            payload["slice_verify"] = _slice_verify_sheets(
                script_items=verified_items,
                script_path_str=script_for_manifest,
                sheets_dir=vf_dir,
                out_dir=Path(slice_out).expanduser().resolve(),
                max_sheets_per_shard=int(getattr(args, "max_sheets_per_shard", 6) or 6),
                max_workers=int(getattr(args, "max_workers", 6) or 0),
                soft_max_sheets=int(getattr(args, "soft_max_sheets", 8) or 8),
                clips_per_sheet=6,
            )

    _emit(payload)


def _compute_elastic_shard_count(
    total_sheets: int,
    max_sheets: int = 6,
    max_workers: int = 6,
    soft_max_sheets: int = 8,
) -> int:
    """Elastic concurrency shard count: pack <= max_workers * soft_max_sheets into 1 batch of <= max_workers."""
    total = max(1, int(total_sheets))
    hard_cap = max(1, int(max_sheets))
    workers = max(0, int(max_workers))
    soft_cap = max(hard_cap, int(soft_max_sheets))
    base_shards = (total + hard_cap - 1) // hard_cap
    if workers <= 0:
        return base_shards
    if total <= workers * soft_cap:
        return min(workers, base_shards)
    batches = (total + workers * soft_cap - 1) // (workers * soft_cap)
    min_shards = (total + soft_cap - 1) // soft_cap
    rem = min_shards % batches
    balanced = min_shards if rem == 0 else min_shards + (batches - rem)
    return min(batches * workers, balanced)


def _classify_vf_shard_difficulty(shard_clips: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Classify Stage 4B visual verification shard difficulty for adaptive Claude Sonnet 5.5 (Low/Medium) routing."""
    reasons: List[str] = []
    ost0_total = 0
    short_ost0 = 0
    non_monotonic_jumps = 0
    prev_by_vid: Dict[int, int] = {}
    for clip in shard_clips:
        vid = int(clip.get("video_id", 1) or 1)
        try:
            s_ms, e_ms, _ = parse_script_timestamp_range(clip.get("timestamp", ""))
        except Exception:
            continue
        if vid in prev_by_vid and s_ms + 500 < prev_by_vid[vid]:
            non_monotonic_jumps += 1
        prev_by_vid[vid] = max(prev_by_vid.get(vid, 0), e_ms)
        if int(clip.get("OST", 0)) == 0:
            ost0_total += 1
            if (e_ms - s_ms) < 2500:
                short_ost0 += 1
    short_ratio = (short_ost0 / ost0_total) if ost0_total > 0 else 0.0
    if non_monotonic_jumps >= 3:
        reasons.append(f"non_monotonic_jumps={non_monotonic_jumps}")
    if ost0_total >= 5 and short_ratio >= 0.35:
        reasons.append(f"short_ost0_ratio={short_ratio:.2f}")
    is_high = bool(reasons)
    thinking = "Medium" if is_high else "Low"
    return {
        "difficulty": "high" if is_high else "medium",
        "recommended_thinking": thinking,
        "recommended_model": f"Claude Sonnet 5.5 ({thinking})",
        "difficulty_reasons": reasons or ["standard_scene_verification"],
    }


def _classify_recheck_shard_difficulty(
    grp: List[Dict[str, Any]],
    shard_contexts: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Classify Stage 4C recheck/patching shard difficulty for adaptive Claude Sonnet 5.5 (Low/Medium) routing."""
    reasons: List[str] = []
    if any(float(w.get("interval", 1.5)) <= 0.5 for w in grp):
        reasons.append("dense_0.5s_window")
    if any(bool(w.get("custom_window")) for w in grp) or any(int(cid) <= 5 for w in grp for cid in (w.get("clip_ids") or [])):
        reasons.append("hook_or_custom_window")
    if any(len(w.get("clip_ids") or []) >= 3 for w in grp):
        reasons.append("multi_clip_cluster>=3")
    if any(len(ctx.get("adjustable_neighbors") or []) >= 2 for ctx in shard_contexts):
        reasons.append("coordinated_neighbor_shift")
    is_high = bool(reasons)
    thinking = "Medium" if is_high else "Low"
    return {
        "difficulty": "high" if is_high else "medium",
        "recommended_thinking": thinking,
        "recommended_model": f"Claude Sonnet 5.5 ({thinking})",
        "difficulty_reasons": reasons or ["standard_micro_window_patch"],
    }


def _slice_verify_sheets(
    *,
    script_items: List[Dict[str, Any]],
    script_path_str: str,
    sheets_dir: Path,
    out_dir: Path,
    max_sheets_per_shard: int = 6,
    max_workers: int = 6,
    soft_max_sheets: int = 8,
    clips_per_sheet: int = 6,
    allow_partial: bool = False,
) -> Dict[str, Any]:
    """Partition verify-frames sheets into balanced worker shards using verify_manifest.json as source of truth."""
    out_dir.mkdir(parents=True, exist_ok=True)
    max_sheets = max(1, int(max_sheets_per_shard))
    max_workers_eff = max(0, int(max_workers))
    soft_max_eff = max(max_sheets, int(soft_max_sheets))
    clips_per_sheet = max(1, int(clips_per_sheet))
    by_id = {int(c.get("_id", i)): c for i, c in enumerate(script_items, start=1)}

    manifest_path = sheets_dir / "verify_manifest.json"
    mdata: Dict[str, Any] = {}
    sheet_entries: List[Tuple[str, List[int]]] = []
    if manifest_path.exists():
        try:
            mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
            for sh in mdata.get("sheets") or []:
                sp = str(sh.get("sheet_path") or "").strip()
                if not sp:
                    continue
                seen: set[int] = set()
                cids: List[int] = []
                for c in sh.get("clips") or []:
                    cid = int(c.get("_id", 0))
                    if cid and cid not in seen:
                        seen.add(cid)
                        cids.append(cid)
                sheet_entries.append((sp, cids))
        except Exception:
            mdata = {}
            sheet_entries = []

    partial_mode = bool(allow_partial) or bool(mdata.get("partial", False))

    shards: List[Dict[str, Any]] = []
    if sheet_entries:
        total_sheets = len(sheet_entries)
        shard_count = _compute_elastic_shard_count(total_sheets, max_sheets, max_workers_eff, soft_max_eff)
        base_size = total_sheets // shard_count
        extra = total_sheets % shard_count
        cursor = 0
        covered_ids: set[int] = set()
        for shard_idx in range(1, shard_count + 1):
            count = base_size + (1 if shard_idx <= extra else 0)
            chunk = sheet_entries[cursor : cursor + count]
            sheet_paths_str = [sp for sp, _ in chunk]
            shard_cids: List[int] = []
            seen_in_shard: set[int] = set()
            for _, cids in chunk:
                for cid in cids:
                    if cid not in seen_in_shard and cid in by_id:
                        seen_in_shard.add(cid)
                        shard_cids.append(cid)
                        covered_ids.add(cid)
            shard_clips = [by_id[cid] for cid in shard_cids]
            diff_meta = _classify_vf_shard_difficulty(shard_clips)
            slice_path = out_dir / f"vf_slice_{shard_idx}.json"
            slice_payload = {
                "shard_id": shard_idx,
                "sheet_paths": sheet_paths_str,
                "clip_ids": shard_cids,
                **diff_meta,
                "clips": shard_clips,
            }
            slice_path.write_text(json.dumps(slice_payload, ensure_ascii=False, indent=2), encoding="utf-8")
            shards.append(
                {
                    "shard_id": shard_idx,
                    "slice_json": str(slice_path),
                    "clip_count": len(shard_clips),
                    "clip_ids": shard_cids,
                    "sheet_count": len(sheet_paths_str),
                    "sheets": sheet_paths_str,
                    **diff_meta,
                }
            )
            cursor += count

        if partial_mode:
            req_ids_raw = mdata.get("requested_clip_ids")
            if isinstance(req_ids_raw, list) and req_ids_raw:
                expected_ids = {int(x) for x in req_ids_raw if int(x) in by_id}
            else:
                expected_ids = set(covered_ids)
            if not covered_ids:
                raise ValueError("verify_manifest.json covered 0 script clips; re-run verify-frames")
        else:
            expected_ids = set(by_id.keys())
        missing_ids = sorted(expected_ids - covered_ids)
        if missing_ids:
            raise ValueError(
                f"verify_manifest.json missed {len(missing_ids)} script clips (IDs: {missing_ids[:10]}); re-run verify-frames"
            )
        return {
            "script": script_path_str,
            "total_clips": len(script_items),
            "covered_clips": len(covered_ids),
            "partial": partial_mode,
            "total_sheets": total_sheets,
            "shard_count": len(shards),
            "manifest_driven": True,
            "shards": shards,
        }

    # Legacy fallback when verify_manifest.json is absent
    sheet_files = sorted(
        list(sheets_dir.glob("verify_sheet_*.jpg")) + list(sheets_dir.glob("verify_sheet_*.png"))
    )
    if not sheet_files:
        raise FileNotFoundError(f"No verify_sheet_* images found in {sheets_dir}")

    total_sheets = len(sheet_files)
    shard_count = _compute_elastic_shard_count(total_sheets, max_sheets, max_workers_eff, soft_max_eff)
    base_size = total_sheets // shard_count
    extra = total_sheets % shard_count
    cursor = 0
    for shard_idx in range(1, shard_count + 1):
        count = base_size + (1 if shard_idx <= extra else 0)
        shard_sheets = sheet_files[cursor : cursor + count]
        clip_start = cursor * clips_per_sheet
        clip_end = len(script_items) if shard_idx == shard_count else min(len(script_items), (cursor + count) * clips_per_sheet)
        shard_clips = script_items[clip_start:clip_end]
        diff_meta = _classify_vf_shard_difficulty(shard_clips)
        slice_path = out_dir / f"vf_slice_{shard_idx}.json"
        sheet_paths_str = [str(s) for s in shard_sheets]
        slice_payload = {
            "shard_id": shard_idx,
            "sheet_paths": sheet_paths_str,
            "clip_ids": [int(c.get("_id", 0)) for c in shard_clips],
            **diff_meta,
            "clips": shard_clips,
        }
        slice_path.write_text(json.dumps(slice_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        shards.append(
            {
                "shard_id": shard_idx,
                "slice_json": str(slice_path),
                "clip_count": len(shard_clips),
                "clip_ids": [int(c.get("_id", 0)) for c in shard_clips],
                "sheet_count": len(shard_sheets),
                "sheets": sheet_paths_str,
                **diff_meta,
            }
        )
        cursor += count

    return {
        "script": script_path_str,
        "total_clips": len(script_items),
        "total_sheets": total_sheets,
        "shard_count": len(shards),
        "manifest_driven": False,
        "shards": shards,
    }


def cmd_slice_verify(args: argparse.Namespace) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        _emit({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1)
    sheets_dir = Path(args.sheets_dir).expanduser().resolve()
    if not sheets_dir.exists():
        _emit({"status": "error", "message": f"Sheets directory not found: {args.sheets_dir}"}, exit_code=1)

    items = _extract_script_items(json.loads(script_path.read_text(encoding="utf-8")))
    result = _slice_verify_sheets(
        script_items=items,
        script_path_str=str(script_path),
        sheets_dir=sheets_dir,
        out_dir=Path(args.output_dir).expanduser().resolve(),
        max_sheets_per_shard=int(args.max_sheets_per_shard),
        max_workers=int(getattr(args, "max_workers", 6) or 0),
        soft_max_sheets=int(getattr(args, "soft_max_sheets", 8) or 8),
        clips_per_sheet=int(args.clips_per_sheet),
        allow_partial=bool(getattr(args, "allow_partial", False)),
    )
    _emit({"status": "ok", **result})


def _min_validator_duration_sec(
    chars: int,
    voice_rate: float = DEFAULT_VALIDATION_VOICE_RATE,
    p10_safe_cps: Optional[float] = None,
) -> float:
    if chars <= 6:
        return 0.8
    p10_cps = float(p10_safe_cps) if (p10_safe_cps and p10_safe_cps > 0) else p10_safe_narration_cps(voice_rate)
    safe_limit = max(1.0, PACING_P10_FREEZE_RATIO_LIMIT - 0.04)
    return round(max(0.8, chars / (p10_cps * safe_limit) + 0.12), 2)


def _build_window_context(
    *,
    win_name: str,
    start_sec: float,
    end_sec: float,
    target_clip_ids: List[int],
    script_items: List[Dict[str, Any]],
    scene_cuts: Optional[List[tuple[float, str]]] = None,
    exclude_ranges: Optional[List[tuple[Optional[int], int, int]]] = None,
    video_id: int = 1,
    voice_rate: float = DEFAULT_VALIDATION_VOICE_RATE,
    expected_cps: Optional[float] = None,
    p10_safe_cps: Optional[float] = None,
) -> Dict[str, Any]:
    win_start_ms = max(0, int(round(start_sec * 1000)))
    win_end_ms = max(win_start_ms + 100, int(round(end_sec * 1000)))
    target_set = set(int(c) for c in target_clip_ids)
    cps, eff_p10_cps = _resolve_validation_cps_pair(
        voice_rate,
        expected_cps=float(expected_cps or 0.0),
        p10_safe_cps=float(p10_safe_cps or 0.0),
    )

    targets: List[Dict[str, Any]] = []
    target_intervals: List[Tuple[int, int]] = []
    raw_neighbors: List[Tuple[int, int, int, str, Dict[str, Any]]] = []
    blocked_intervals: List[tuple[int, int]] = []

    for item in script_items:
        cid = int(item.get("_id", 0))
        ivid = int(item.get("video_id", 1) or 1)
        if ivid != video_id:
            continue
        try:
            s_ms, e_ms, canon = parse_script_timestamp_range(item.get("timestamp", ""))
        except Exception:
            continue
        if cid in target_set:
            ost = int(item.get("OST", 0))
            nar = str(item.get("narration") or "").strip()
            chars = len(re.sub(r"\s+", "", nar)) if ost == 0 else 0
            target_intervals.append((s_ms, e_ms))
            targets.append(
                {
                    "_id": cid,
                    "OST": ost,
                    "timestamp": canon,
                    "duration_sec": round((e_ms - s_ms) / 1000.0, 2),
                    "narration": nar,
                    "picture": str(item.get("picture") or "").strip(),
                    "chars": chars,
                    "min_duration_sec": _min_validator_duration_sec(chars, voice_rate, p10_safe_cps=eff_p10_cps) if ost == 0 else 0.5,
                    "recommended_duration_sec": round(max(1.5, chars / cps), 2) if ost == 0 else round((e_ms - s_ms) / 1000.0, 2),
                }
            )
        elif s_ms < win_end_ms and e_ms > win_start_ms:
            raw_neighbors.append((cid, s_ms, e_ms, canon, item))
            blocked_intervals.append((max(win_start_ms, s_ms), min(win_end_ms, e_ms)))

    locked_neighbors: List[Dict[str, Any]] = []
    adjustable_neighbors: List[Dict[str, Any]] = []
    for cid, s_ms, e_ms, canon, item in raw_neighbors:
        ost = int(item.get("OST", 0))
        dur_sec = round((e_ms - s_ms) / 1000.0, 2)
        min_dist_sec = 999.0
        for ts_ms, te_ms in target_intervals:
            if e_ms <= ts_ms:
                d = (ts_ms - e_ms) / 1000.0
            elif s_ms >= te_ms:
                d = (s_ms - te_ms) / 1000.0
            else:
                d = 0.0
            if d < min_dist_sec:
                min_dist_sec = d

        if ost == 0:
            nar = str(item.get("narration") or "").strip()
            chars = len(re.sub(r"\s+", "", nar))
            est_tts = round(chars / max(0.1, cps), 2)
            min_dur = _min_validator_duration_sec(chars, voice_rate, p10_safe_cps=eff_p10_cps)
            slack_sec = round(max(0.0, dur_sec - est_tts), 2)
            has_surplus = (slack_sec >= 0.8) or (dur_sec > est_tts * 1.2)
            is_immediate = min_dist_sec <= 1.5
            if has_surplus or is_immediate:
                reason = "surplus_window_slack" if has_surplus else "adjacent_to_mismatched_target"
                adjustable_neighbors.append(
                    {
                        "_id": cid,
                        "OST": 0,
                        "timestamp": canon,
                        "start_sec": round(s_ms / 1000.0, 3),
                        "end_sec": round(e_ms / 1000.0, 3),
                        "duration_sec": dur_sec,
                        "narration": nar,
                        "min_duration_sec": min_dur,
                        "est_tts_sec": est_tts,
                        "slack_sec": slack_sec,
                        "reason": reason,
                    }
                )

        locked_neighbors.append(
            {
                "_id": cid,
                "OST": ost,
                "timestamp": canon,
                "start_sec": round(s_ms / 1000.0, 3),
                "end_sec": round(e_ms / 1000.0, 3),
            }
        )

    for ex_vid, ex_s, ex_e in (exclude_ranges or []):
        if (ex_vid is None or ex_vid == video_id) and ex_s < win_end_ms and ex_e > win_start_ms:
            blocked_intervals.append((max(win_start_ms, ex_s), min(win_end_ms, ex_e)))

    # Merge blocked intervals and compute free gaps inside [win_start_ms, win_end_ms]
    blocked_intervals.sort()
    merged_blocked: List[tuple[int, int]] = []
    for bs, be in blocked_intervals:
        if not merged_blocked or bs > merged_blocked[-1][1]:
            merged_blocked.append((bs, be))
        else:
            merged_blocked[-1] = (merged_blocked[-1][0], max(merged_blocked[-1][1], be))

    free_gaps: List[Dict[str, Any]] = []
    cursor_ms = win_start_ms
    for bs, be in merged_blocked:
        if bs - cursor_ms >= 400:
            free_gaps.append(
                {
                    "timestamp": f"{ms_to_timestamp(cursor_ms)}-{ms_to_timestamp(bs)}",
                    "start_sec": round(cursor_ms / 1000.0, 2),
                    "end_sec": round(bs / 1000.0, 2),
                    "duration_sec": round((bs - cursor_ms) / 1000.0, 2),
                }
            )
        cursor_ms = max(cursor_ms, be)
    if win_end_ms - cursor_ms >= 400:
        free_gaps.append(
            {
                "timestamp": f"{ms_to_timestamp(cursor_ms)}-{ms_to_timestamp(win_end_ms)}",
                "start_sec": round(cursor_ms / 1000.0, 2),
                "end_sec": round(win_end_ms / 1000.0, 2),
                "duration_sec": round((win_end_ms - cursor_ms) / 1000.0, 2),
            }
        )

    locked_neighbors.sort(key=lambda x: x["start_sec"])
    adjustable_neighbors.sort(key=lambda x: x["start_sec"])
    win_cuts = [line for sec, line in (scene_cuts or []) if start_sec <= sec <= end_sec]
    return {
        "name": win_name,
        "window_range": f"{ms_to_timestamp(win_start_ms)}-{ms_to_timestamp(win_end_ms)}",
        "start_sec": round(start_sec, 2),
        "end_sec": round(end_sec, 2),
        "target_clips": targets,
        "locked_neighbors": locked_neighbors,
        "adjustable_neighbors": adjustable_neighbors,
        "free_gaps": free_gaps,
        "scene_cuts": win_cuts,
    }


def cmd_batch_recheck_sheets(args: argparse.Namespace) -> None:
    win_path = Path(args.windows_json).expanduser().resolve()
    if not win_path.exists():
        _emit({"status": "error", "message": f"Windows JSON not found: {args.windows_json}"}, exit_code=1)
    raw = json.loads(win_path.read_text(encoding="utf-8"))
    windows = raw.get("windows", raw) if isinstance(raw, dict) else raw
    if not isinstance(windows, list):
        _emit({"status": "error", "message": "Windows JSON must be a list or an object with a 'windows' list"}, exit_code=1)

    result = batch_extract_recheck_sheets(
        args.video,
        windows,
        args.output_dir,
        subtitles_path=args.subtitles,
        cols=args.cols,
        rows=args.rows,
        tile_width=args.tile_width,
        image_format=args.format,
        jpeg_quality=args.jpeg_quality,
    )

    script_arg = getattr(args, "script", "") or ""
    if script_arg:
        script_items = _extract_script_items(json.loads(Path(script_arg).expanduser().resolve().read_text(encoding="utf-8")))
        sc_arg = getattr(args, "scene_cuts", "") or ""
        scene_cuts = _load_scene_cut_entries(Path(sc_arg).expanduser().resolve()) if (sc_arg and Path(sc_arg).expanduser().exists()) else []
        ex_raw = getattr(args, "exclude_ranges", "") or ""
        ex_ranges = parse_exclude_ranges(ex_raw) if ex_raw else []
        for win_res in result["windows"]:
            ctx = _build_window_context(
                win_name=win_res["name"],
                start_sec=float(win_res["start"]),
                end_sec=float(win_res["end"]) if win_res.get("end") is not None else float(win_res["start"]) + 30.0,
                target_clip_ids=[int(c) for c in (win_res.get("clip_ids") or [])],
                script_items=script_items,
                scene_cuts=scene_cuts,
                exclude_ranges=ex_ranges,
            )
            ctx["sheets"] = win_res.get("sheets", [])
            ctx_path = Path(win_res["output_dir"]) / "window_context.json"
            ctx_path.write_text(json.dumps(ctx, ensure_ascii=False, indent=2), encoding="utf-8")
            win_res["window_context"] = str(ctx_path)

    manifest_path = Path(result["output_dir"]) / "recheck_manifest.json"
    manifest_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if getattr(args, "compact", False):
        _emit(
            {
                "status": "ok",
                "output_dir": result["output_dir"],
                "manifest_path": str(manifest_path),
                "window_count": result["window_count"],
                "total_sheet_count": result["total_sheet_count"],
                "windows": [
                    {
                        "name": w["name"],
                        "clip_ids": w["clip_ids"],
                        "sheet_count": w["sheet_count"],
                        "window_context": w.get("window_context", ""),
                    }
                    for w in result["windows"]
                ],
            }
        )
        return
    _emit({"status": "ok", "manifest_path": str(manifest_path), **result})


def _extract_mismatched_ids_from_report(report_path: Path) -> List[int]:
    text = report_path.read_text(encoding="utf-8")
    m = re.search(r"Mismatched\s+IDs\s*:\s*\[([^\]]*)\]", text, re.IGNORECASE)
    if m:
        return [int(x) for x in re.findall(r"\d+", m.group(1))]
    ids: List[int] = []
    for line in text.splitlines():
        if "|" in line and "MISMATCH" in line.upper():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if cells:
                m_id = re.search(r"\d+", cells[0])
                if m_id:
                    ids.append(int(m_id.group(0)))
    return sorted(set(ids))


def _parse_custom_windows_arg(raw_list: Sequence[str]) -> Dict[int, Tuple[float, float]]:
    """Parse repeatable --custom-window <id>:<start>-<end> (supports comma-separated IDs and HH:MM:SS or seconds)."""
    overrides: Dict[int, Tuple[float, float]] = {}
    for entry in raw_list or []:
        s = str(entry or "").strip()
        if not s or ":" not in s:
            continue
        id_part, range_part = s.split(":", 1)
        if "-" not in range_part:
            raise ValueError(f"Invalid --custom-window range (expected <id>:<start>-<end>): {entry}")
        a, b = range_part.split("-", 1)
        start_s = _parse_time_arg_to_seconds(a)
        end_s = _parse_time_arg_to_seconds(b)
        if end_s <= start_s:
            raise ValueError(f"Invalid --custom-window (end <= start): {entry}")
        for tok in id_part.split(","):
            tok = tok.strip()
            if tok:
                overrides[int(tok)] = (round(max(0.0, start_s), 2), round(end_s, 2))
    return overrides


def _pack_windows_lpt(
    windows_spec: Sequence[Dict[str, Any]],
    *,
    max_sheets: int = 8,
    max_workers: int = 6,
    max_clips: int = 0,
    allow_overflow_shards: bool = False,
) -> List[List[Dict[str, Any]]]:
    """Longest Processing Time (LPT) balanced bin-packing with optional sheet/clip ceilings and overflow shards."""
    if not windows_spec:
        return []
    ordered = sorted(
        windows_spec,
        key=lambda w: (
            -int(w.get("sheet_count", w.get("estimated_sheets", 1))),
            -len(w.get("clip_ids") or []),
            float(w.get("start", 0.0)),
        ),
    )
    total_sheets = sum(int(w.get("sheet_count", w.get("estimated_sheets", 1))) for w in ordered)
    total_clips = sum(len(w.get("clip_ids") or []) for w in ordered)
    cap_k = len(ordered) if (max_workers <= 0 or allow_overflow_shards) else min(max_workers, len(ordered))
    min_k_sheets = max(1, (total_sheets + max_sheets - 1) // max_sheets)
    min_k_clips = max(1, (total_clips + max_clips - 1) // max_clips) if max_clips > 0 else 1
    k = min(cap_k, max(min_k_sheets, min_k_clips))

    def _run_lpt(num_bins: int) -> Tuple[List[List[Dict[str, Any]]], List[int], List[int]]:
        bins: List[List[Dict[str, Any]]] = [[] for _ in range(num_bins)]
        loads = [0] * num_bins
        clip_loads = [0] * num_bins
        for w in ordered:
            w_sh = int(w.get("sheet_count", w.get("estimated_sheets", 1)))
            w_cl = len(w.get("clip_ids") or [])
            if allow_overflow_shards or max_clips > 0:
                feasible = [
                    i
                    for i in range(num_bins)
                    if (not bins[i])
                    or (
                        loads[i] + w_sh <= max_sheets
                        and (max_clips <= 0 or clip_loads[i] + w_cl <= max_clips)
                    )
                ]
                candidates = feasible if feasible else list(range(num_bins))
            else:
                candidates = list(range(num_bins))
            target = min(candidates, key=lambda i: (loads[i], clip_loads[i], len(bins[i]), i))
            bins[target].append(w)
            loads[target] += w_sh
            clip_loads[target] += w_cl
        return bins, loads, clip_loads

    def _overloaded(bins_list: List[List[Dict[str, Any]]], loads_list: List[int], clips_list: List[int]) -> bool:
        if not (allow_overflow_shards or max_clips > 0):
            return max(loads_list) > max_sheets
        for idx, grp in enumerate(bins_list):
            if len(grp) <= 1:
                continue
            if loads_list[idx] > max_sheets:
                return True
            if max_clips > 0 and clips_list[idx] > max_clips:
                return True
        return False

    bins, loads, clip_loads = _run_lpt(k)
    while k < cap_k and _overloaded(bins, loads, clip_loads):
        k += 1
        bins, loads, clip_loads = _run_lpt(k)

    non_empty = [b for b in bins if b]
    for b in non_empty:
        b.sort(key=lambda w: float(w.get("start", 0.0)))
    non_empty.sort(key=lambda g: float(g[0].get("start", 0.0)) if g else 0.0)
    return non_empty


def cmd_plan_recheck(args: argparse.Namespace) -> None:
    """Cluster mismatched clips, choose adaptive sampling intervals (0.5/0.75/1.5s), compute locked neighbors & free gaps, and LPT-pack shards for parallel vf-fix workers."""
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        _emit({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1)
    script_items = _extract_script_items(json.loads(script_path.read_text(encoding="utf-8")))

    custom_windows = _parse_custom_windows_arg(getattr(args, "custom_window", None) or [])

    clip_ids_set = set(custom_windows.keys())
    if args.clip_ids:
        for tok in args.clip_ids.split(","):
            tok = tok.strip()
            if tok:
                clip_ids_set.add(int(tok))
    if args.vf_report:
        rp = Path(args.vf_report).expanduser().resolve()
        if not rp.exists():
            _emit({"status": "error", "message": f"Visual verification report not found: {args.vf_report}"}, exit_code=1)
        clip_ids_set.update(_extract_mismatched_ids_from_report(rp))

    if not clip_ids_set:
        _emit({"status": "ok", "window_count": 0, "shard_count": 0, "windows": [], "shards": []})
        return

    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    vid_duration = float(probe_video(args.video).get("duration_seconds") or 0.0) if Path(args.video).expanduser().exists() else 0.0
    scene_cuts = (
        _load_scene_cut_entries(Path(args.scene_cuts).expanduser().resolve())
        if (args.scene_cuts and Path(args.scene_cuts).expanduser().exists())
        else []
    )
    ex_ranges = parse_exclude_ranges(args.exclude_ranges) if args.exclude_ranges else []

    by_id = {int(it.get("_id", 0)): it for it in script_items}
    target_records: List[tuple[float, float, int, float]] = []
    custom_target_records: List[tuple[float, float, int, float]] = []
    hook_window_warnings: List[Dict[str, Any]] = []
    for cid in sorted(clip_ids_set):
        it = by_id.get(cid)
        if not it:
            continue
        s_ms, e_ms, canon_ts = parse_script_timestamp_range(it.get("timestamp", ""))
        rec = (s_ms / 1000.0, e_ms / 1000.0, cid, (e_ms - s_ms) / 1000.0)
        if cid in custom_windows:
            custom_target_records.append(rec)
        else:
            target_records.append(rec)
            if cid <= 5 or bool(it.get("hook_clip", False)):
                hook_window_warnings.append(
                    {
                        "_id": cid,
                        "original_timestamp": canon_ts,
                        "reason": "opening_hook_zone_without_custom_window",
                        "message": (
                            f"clip _id={cid} 位于冷开场 Hook 区（<=5 或 hook_clip）且未指定 --custom-window；"
                            f"若为跨幕倒叙镜头，请先依据 plot_analysis.md 锚定真实剧情时间戳并传入 "
                            f"--custom-window {cid}:<start>-<end>，避免在错位点 {canon_ts} 盲目扩窗。"
                        ),
                    }
                )
    target_records.sort(key=lambda x: (x[0], x[2]))

    pad_sec = max(2.0, float(args.pad))
    merge_gap = max(1.0, float(args.merge_gap))

    clusters: List[List[tuple[float, float, int, float]]] = []
    for rec in target_records:
        if not clusters or (rec[0] - clusters[-1][-1][1]) > merge_gap:
            clusters.append([rec])
        else:
            clusters[-1].append(rec)

    per_sheet = max(1, int(args.cols) * int(args.rows))
    windows_spec: List[Dict[str, Any]] = []
    window_contexts: Dict[str, Dict[str, Any]] = {}

    eff_voice_rate = _resolve_validation_voice_rate(float(getattr(args, "voice_rate", 0.0) or 0.0))
    eff_expected_cps, eff_p10_cps = _resolve_validation_cps_pair(
        eff_voice_rate,
        expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
        p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
    )

    win_idx = 0
    for rec in sorted(custom_target_records, key=lambda x: x[2]):
        win_idx += 1
        cid = rec[2]
        c_start, c_end = custom_windows[cid]
        if vid_duration > 0:
            c_end = min(vid_duration, c_end)
        win_span = max(1.0, c_end - c_start)
        interval = 0.5 if rec[3] < 2.5 else (0.75 if rec[3] < 4.0 else 1.0)
        win_name = f"win_{win_idx:02d}_custom_id_{cid}"
        est_frames = int(win_span / interval) + 1
        est_sheets = max(1, (est_frames + per_sheet - 1) // per_sheet)
        windows_spec.append(
            {
                "name": win_name,
                "clip_ids": [cid],
                "start": c_start,
                "end": c_end,
                "interval": interval,
                "estimated_sheets": est_sheets,
                "custom_window": True,
            }
        )
        ctx = _build_window_context(
            win_name=win_name,
            start_sec=c_start,
            end_sec=c_end,
            target_clip_ids=[cid],
            script_items=script_items,
            scene_cuts=scene_cuts,
            exclude_ranges=ex_ranges,
            voice_rate=eff_voice_rate,
            expected_cps=eff_expected_cps,
            p10_safe_cps=eff_p10_cps,
        )
        ctx["interval"] = interval
        ctx["custom_window"] = True
        window_contexts[win_name] = ctx

    for cluster in clusters:
        win_idx += 1
        c_ids = [r[2] for r in cluster]
        win_start = max(0.0, round(cluster[0][0] - pad_sec, 2))
        win_end = round(cluster[-1][1] + pad_sec, 2)
        if vid_duration > 0:
            win_end = min(vid_duration, win_end)
        win_span = max(1.0, win_end - win_start)
        min_clip_dur = min(r[3] for r in cluster)
        win_cuts_count = sum(1 for sec, _ in scene_cuts if win_start <= sec <= win_end)
        cuts_per_sec = win_cuts_count / win_span

        # Adaptive interval: 0.5s for fast-cut/short shots, 0.75s for medium density, 1.5s default
        if min_clip_dur < 2.5 or cuts_per_sec >= (1.0 / 2.5):
            interval = 0.5
        elif min_clip_dur < 4.0 or cuts_per_sec >= (1.0 / 4.5):
            interval = 0.75
        else:
            interval = 1.5

        # Dynamically tighten pad on high/medium-density windows (<=8s for 0.5s, <=10s for <=1.0s)
        if interval <= 0.5 and pad_sec > 8.0:
            tight_pad = 8.0
            win_start = max(0.0, round(cluster[0][0] - tight_pad, 2))
            win_end = round(cluster[-1][1] + tight_pad, 2)
            if vid_duration > 0:
                win_end = min(vid_duration, win_end)
            win_span = max(1.0, win_end - win_start)
        elif interval <= 1.0 and pad_sec > 10.0:
            tight_pad = 10.0
            win_start = max(0.0, round(cluster[0][0] - tight_pad, 2))
            win_end = round(cluster[-1][1] + tight_pad, 2)
            if vid_duration > 0:
                win_end = min(vid_duration, win_end)
            win_span = max(1.0, win_end - win_start)

        win_name = f"win_{win_idx:02d}_ids_{c_ids[0]}" if len(c_ids) == 1 else f"win_{win_idx:02d}_ids_{c_ids[0]}_{c_ids[-1]}"
        est_frames = int(win_span / interval) + 1
        est_sheets = max(1, (est_frames + per_sheet - 1) // per_sheet)
        windows_spec.append(
            {
                "name": win_name,
                "clip_ids": c_ids,
                "start": win_start,
                "end": win_end,
                "interval": interval,
                "estimated_sheets": est_sheets,
            }
        )
        ctx = _build_window_context(
            win_name=win_name,
            start_sec=win_start,
            end_sec=win_end,
            target_clip_ids=c_ids,
            script_items=script_items,
            scene_cuts=scene_cuts,
            exclude_ranges=ex_ranges,
            voice_rate=eff_voice_rate,
            expected_cps=eff_expected_cps,
            p10_safe_cps=eff_p10_cps,
        )
        ctx["interval"] = interval
        window_contexts[win_name] = ctx

    windows_json_path = out_dir / "recheck_windows.json"
    windows_json_path.write_text(json.dumps({"windows": windows_spec}, ensure_ascii=False, indent=2), encoding="utf-8")

    extracted_by_name: Dict[str, Dict[str, Any]] = {}
    if getattr(args, "extract", False):
        ex_res = batch_extract_recheck_sheets(
            args.video,
            windows_spec,
            str(out_dir),
            subtitles_path=args.subtitles,
            cols=args.cols,
            rows=args.rows,
            tile_width=args.tile_width,
            image_format=args.format,
            jpeg_quality=args.jpeg_quality,
        )
        for w in ex_res["windows"]:
            extracted_by_name[w["name"]] = w

    for wspec in windows_spec:
        wname = wspec["name"]
        wdir = out_dir / wname
        wdir.mkdir(parents=True, exist_ok=True)
        ctx = window_contexts[wname]
        if wname in extracted_by_name:
            ctx["sheets"] = extracted_by_name[wname]["sheets"]
            wspec["sheet_count"] = extracted_by_name[wname]["sheet_count"]
            wspec["sheets"] = extracted_by_name[wname]["sheets"]
        ctx_path = wdir / "window_context.json"
        ctx_path.write_text(json.dumps(ctx, ensure_ascii=False, indent=2), encoding="utf-8")
        wspec["window_context"] = str(ctx_path)

    # Shard windows into balanced worker bundles using Longest Processing Time (LPT) bin-packing
    max_sheets = max(1, int(args.max_sheets_per_shard))
    max_clips_per_shard = 5
    max_workers_cap = max(0, int(getattr(args, "max_workers", 6) or 0))
    shard_groups = _pack_windows_lpt(
        windows_spec,
        max_sheets=max_sheets,
        max_workers=max_workers_cap,
        max_clips=max_clips_per_shard,
        allow_overflow_shards=True,
    )

    shards_out: List[Dict[str, Any]] = []
    for s_idx, grp in enumerate(shard_groups, start=1):
        shard_path = out_dir / f"recheck_shard_{s_idx}.json"
        shard_sheets: List[str] = []
        shard_cids: List[int] = []
        shard_contexts: List[Dict[str, Any]] = []
        for w in grp:
            shard_cids.extend(w["clip_ids"])
            shard_sheets.extend(w.get("sheets", []))
            shard_contexts.append(window_contexts[w["name"]])
        diff_meta = _classify_recheck_shard_difficulty(grp, shard_contexts)
        shard_payload = {
            "shard_id": s_idx,
            "clip_ids": shard_cids,
            "sheet_paths": shard_sheets,
            "pacing_rule_hint": "All OST=0 clips MUST satisfy duration_sec >= min_duration_sec (p10_safe_cps <= 1.50x).",
            **diff_meta,
            "windows": shard_contexts,
        }
        shard_path.write_text(json.dumps(shard_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        shards_out.append(
            {
                "shard_id": s_idx,
                "shard_json": str(shard_path),
                "clip_ids": shard_cids,
                "window_names": [w["name"] for w in grp],
                "sheet_count": len(shard_sheets) if shard_sheets else sum(w.get("estimated_sheets", 1) for w in grp),
                "sheet_paths": shard_sheets,
                **diff_meta,
            }
        )

    recommended_waves: Optional[List[List[int]]] = None
    if max_workers_cap > 0 and len(shards_out) > max_workers_cap:
        shard_ids_list = [int(s["shard_id"]) for s in shards_out]
        recommended_waves = [
            shard_ids_list[i : i + max_workers_cap]
            for i in range(0, len(shard_ids_list), max_workers_cap)
        ]

    plan_payload: Dict[str, Any] = {
        "status": "ok",
        "output_dir": str(out_dir),
        "windows_json": str(windows_json_path),
        "extracted": bool(getattr(args, "extract", False)),
        "target_clip_count": len(target_records) + len(custom_target_records),
        "window_count": len(windows_spec),
        "shard_count": len(shards_out),
        "hook_window_warnings": hook_window_warnings,
        "windows": windows_spec,
        "shards": shards_out,
    }
    if recommended_waves is not None:
        plan_payload["recommended_waves"] = recommended_waves
    manifest_path = out_dir / "recheck_plan_manifest.json"
    manifest_path.write_text(json.dumps(plan_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if getattr(args, "compact", False):
        compact_out: Dict[str, Any] = {
            "status": "ok",
            "output_dir": str(out_dir),
            "windows_json": str(windows_json_path),
            "manifest_path": str(manifest_path),
            "extracted": plan_payload["extracted"],
            "target_clip_count": plan_payload["target_clip_count"],
            "window_count": plan_payload["window_count"],
            "shard_count": plan_payload["shard_count"],
            "shards": [
                {
                    "shard_id": s["shard_id"],
                    "shard_json": s["shard_json"],
                    "clip_ids": s["clip_ids"],
                    "sheet_count": s["sheet_count"],
                    "difficulty": s["difficulty"],
                    "recommended_thinking": s["recommended_thinking"],
                    "recommended_model": s["recommended_model"],
                    "difficulty_reasons": s["difficulty_reasons"],
                }
                for s in shards_out
            ],
        }
        if recommended_waves is not None:
            compact_out["recommended_waves"] = recommended_waves
        if hook_window_warnings:
            compact_out["hook_window_warnings"] = hook_window_warnings
        _emit(compact_out)
        return
    _emit({"manifest_path": str(manifest_path), **plan_payload})


def cmd_apply_patches(args: argparse.Namespace) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        _emit({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1)
    items = _extract_script_items(json.loads(script_path.read_text(encoding="utf-8")))

    patch_map: Dict[int, Dict[str, Any]] = {}
    for p_arg in args.patches:
        p_path = Path(p_arg).expanduser().resolve()
        if not p_path.exists():
            _emit({"status": "error", "message": f"Patch file not found: {p_arg}"}, exit_code=1)
        raw_p = json.loads(p_path.read_text(encoding="utf-8"))
        entries = raw_p.get("patches", raw_p) if isinstance(raw_p, dict) else raw_p
        if not isinstance(entries, list):
            _emit({"status": "error", "message": f"Patch file {p_arg} must be a list or object with 'patches'"}, exit_code=1)
        for entry in entries:
            cid = int(entry["_id"])
            patch_map[cid] = entry

    patched_items: List[Dict[str, Any]] = []
    modified_indices: List[int] = []
    old_to_new: Dict[str, List[int]] = {}
    modified_old_ids: List[int] = []
    deleted_old_ids: List[int] = []
    applied_count = 0

    for orig in items:
        cid = int(orig.get("_id", 0))
        if cid not in patch_map:
            new_id = len(patched_items) + 1
            old_to_new[str(cid)] = [new_id]
            patched_items.append(dict(orig))
            continue
        applied_count += 1
        patch = patch_map[cid]
        if patch.get("delete"):
            old_to_new[str(cid)] = []
            deleted_old_ids.append(cid)
            modified_old_ids.append(cid)
            continue
        modified_old_ids.append(cid)
        if isinstance(patch.get("replace_with"), list) and patch["replace_with"]:
            new_ids_for_split: List[int] = []
            for sub_clip in patch["replace_with"]:
                merged_sub = {
                    "video_id": orig.get("video_id", 1),
                    "video_name": orig.get("video_name", ""),
                    "OST": orig.get("OST", 0),
                    **sub_clip,
                }
                modified_indices.append(len(patched_items))
                new_ids_for_split.append(len(patched_items) + 1)
                patched_items.append(merged_sub)
            old_to_new[str(cid)] = new_ids_for_split
        else:
            updated = dict(orig)
            for key in ("timestamp", "picture", "narration", "OST", "video_id", "video_name"):
                if key in patch and patch[key] is not None:
                    updated[key] = patch[key]
            modified_indices.append(len(patched_items))
            old_to_new[str(cid)] = [len(patched_items) + 1]
            patched_items.append(updated)

    renumbered = _renumber_script_items(patched_items)
    modified_new_ids = [idx + 1 for idx in modified_indices]

    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(renumbered, ensure_ascii=False, indent=2), encoding="utf-8")

    remap_dir = Path(args.verify_output_dir).expanduser().resolve() if args.verify_output_dir else out_path.parent
    remap_dir.mkdir(parents=True, exist_ok=True)
    id_remap_path = remap_dir / "id_remap.json"
    id_remap_payload = {
        "old_item_count": len(items),
        "new_item_count": len(renumbered),
        "old_to_new": old_to_new,
        "modified_old_ids": modified_old_ids,
        "deleted_old_ids": deleted_old_ids,
        "modified_new_ids": modified_new_ids,
    }
    id_remap_path.write_text(json.dumps(id_remap_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    payload: Dict[str, Any] = {
        "status": "ok",
        "output": str(out_path),
        "applied_patch_count": applied_count,
        "item_count": len(renumbered),
        "modified_clip_ids": modified_new_ids,
        "id_remap_path": str(id_remap_path),
    }

    verify_source_items = renumbered
    if args.subtitles:
        val = _validate_and_save_script(
            renumbered,
            subtitles_path=args.subtitles,
            videos=args.videos or [],
            output_path=args.validated_output or "",
            narration_copy_path=args.narration_copy or "",
            strict_copy=bool(args.strict_copy),
            exclude_ranges_raw=getattr(args, "exclude_ranges", "") or "",
            voice_rate=float(getattr(args, "voice_rate", 0.0) or 0.0),
            expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
            p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
        )
        normalized = val.pop("_normalized_items", renumbered)
        payload["validation"] = val
        if val.get("valid"):
            verify_source_items = normalized

    if args.verify_output_dir and args.videos and modified_new_ids:
        if (not args.subtitles) or payload.get("validation", {}).get("valid", False):
            verify_res = extract_script_verification_sheets(
                script_items=verify_source_items,
                video_paths=args.videos,
                output_dir=args.verify_output_dir,
                clip_ids=modified_new_ids,
                frames_per_clip=2,
                cols=2,
                rows=6,
                image_format="jpg",
                jpeg_quality=4,
            )
            vf_out = Path(args.verify_output_dir).expanduser().resolve()
            mod_set = set(modified_new_ids)
            mod_clips = [it for it in verify_source_items if int(it.get("_id", 0)) in mod_set]
            recheck_slice_path = vf_out / "recheck_slice.json"
            sheet_paths_list = [s["sheet_path"] for s in verify_res.get("sheets", [])]
            recheck_slice_path.write_text(
                json.dumps(
                    {
                        "modified_clip_ids": modified_new_ids,
                        "sheet_paths": sheet_paths_list,
                        "clips": mod_clips,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            payload["recheck_slice"] = str(recheck_slice_path)
            if getattr(args, "compact", False):
                payload["verify_frames"] = {
                    "clip_count": verify_res.get("clip_count", 0),
                    "sheet_count": verify_res.get("sheet_count", 0),
                    "sheet_paths": sheet_paths_list,
                }
            else:
                payload["verify_frames"] = verify_res

    _emit(payload)


_VF_ID_HEADERS = frozenset({"_id", "id", "clip", "clip_id", "clip id", "片段", "序号", "片段id", "片段_id"})
_VF_OST_HEADERS = frozenset({"ost", "原声"})
_VF_STATUS_HEADERS = frozenset({"status", "verdict", "visual match", "match", "result", "状态", "结论", "结果", "核验"})
_VF_OBSERVED_HEADERS = frozenset({"observed", "observed scene", "scene", "visual", "画面", "观察", "描述"})
_VF_ACTION_HEADERS = frozenset({"issue & suggested action", "action", "issue", "note", "notes", "处理", "备注", "建议", "问题"})
_VF_STATUS_TOKEN_RE = re.compile(r"(?<![A-Z])(?:PASS(?:ED)?|OK|MISMATCH(?:ED)?|FAIL(?:ED)?|SKIP(?:PED)?)(?![A-Z])")
_VF_MISMATCH_TOKEN_RE = re.compile(r"(?<![A-Z])(?:MISMATCH(?:ED)?|FAIL(?:ED)?)(?![A-Z])")
_VF_SKIP_TOKEN_RE = re.compile(r"(?<![A-Z])SKIP(?:PED)?(?![A-Z])")
_VF_HARDCODED_RE = re.compile(r"(?:\*\*)?Hardcoded\s+Subtitles(?:\*\*)?\s*[:：]\s*([^\n]+)", re.IGNORECASE)
_EXCLUSION_HINT_RE = re.compile(
    r"(?:\*\*)?(?:Hard\s+Exclusion\s+Ranges?|Exclusion\s+Hints?|Exclude\s+Ranges?|硬排除(?:区间)?|片头(?:排除)?|片尾(?:排除)?)(?:\*\*)?\s*[:：]\s*([^\n]+)",
    re.IGNORECASE,
)


def _read_text_auto_encoding(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    for enc in ("utf-8", "gb18030", "gbk", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _normalize_hardcoded_subtitles(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    cleaned = str(raw).strip().strip("*`_ \t\r").lower()
    if not cleaned:
        return None
    if re.match(r"^(?:(?:yes|true|1)(?:\b|$|[\s(（,:：])|(?:有|是)(?!否))", cleaned):
        return "yes"
    if re.match(r"^(?:(?:no|false|0)(?:\b|$|[\s(（,:：])|(?:无|否|没有))", cleaned):
        return "no"
    return "unknown"


def _extract_hardcoded_subtitles(text: str) -> Optional[str]:
    has_no = False
    first_unknown: Optional[str] = None
    for m in _VF_HARDCODED_RE.finditer(text or ""):
        norm = _normalize_hardcoded_subtitles(m.group(1))
        if norm == "yes":
            return "yes"
        if norm == "no":
            has_no = True
        elif norm is not None and first_unknown is None:
            first_unknown = norm
    if has_no:
        return "no"
    return first_unknown


def _parse_vf_markdown_rows(text: str) -> tuple[Dict[int, Dict[str, str]], Optional[str]]:
    rows: Dict[int, Dict[str, str]] = {}
    hardcoded = _extract_hardcoded_subtitles(text)

    col_map: Optional[Dict[str, Optional[int]]] = None
    skip_table = False

    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            skip_table = False
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if not cells or all((not c or set(c) <= {"-", ":", " "}) for c in cells):
            continue

        norm_hdrs = [re.sub(r"\s+", " ", re.sub(r"[*`_]", "", c)).strip().lower() for c in cells]
        id_idx = next(
            (
                i
                for i, h in enumerate(norm_hdrs)
                if h in _VF_ID_HEADERS or (len(h) <= 16 and "_id" in h and not re.search(r"\d", h))
            ),
            None,
        )
        ost_idx = next(
            (i for i, h in enumerate(norm_hdrs) if h in _VF_OST_HEADERS or (len(h) <= 16 and ("ost" in h or "原声" in h))),
            None,
        )
        status_idx = next(
            (
                i
                for i, h in enumerate(norm_hdrs)
                if i != id_idx
                and (
                    h in _VF_STATUS_HEADERS
                    or (
                        len(h) <= 24
                        and not _VF_STATUS_TOKEN_RE.search(h.upper())
                        and any(k in h for k in ("status", "result", "verdict", "visual match", "match", "状态", "结论", "结果", "核验"))
                    )
                )
            ),
            None,
        )
        obs_idx = next(
            (
                i
                for i, h in enumerate(norm_hdrs)
                if i != status_idx
                and (
                    h in _VF_OBSERVED_HEADERS
                    or (len(h) <= 24 and any(k in h for k in ("observed", "scene", "visual", "画面", "观察", "描述")))
                )
            ),
            None,
        )
        act_idx = next(
            (
                i
                for i, h in enumerate(norm_hdrs)
                if h in _VF_ACTION_HEADERS
                or (len(h) <= 32 and any(k in h for k in ("action", "issue", "suggest", "note", "notes", "处理", "建议", "问题", "备注")))
            ),
            None,
        )

        if id_idx is not None and status_idx is not None:
            col_map = {
                "id": id_idx,
                "ost": ost_idx,
                "status": status_idx,
                "observed": obs_idx,
                "action": act_idx,
            }
            skip_table = False
            continue
        if id_idx is not None and status_idx is None:
            skip_table = True
            continue
        if skip_table:
            continue

        if len(cells) < 3:
            continue

        if col_map is not None:
            cmap = col_map
        elif len(cells) == 3:
            cmap = {"id": 0, "ost": None, "status": 1, "observed": 2, "action": None}
        else:
            cmap = {"id": 0, "ost": 1, "status": 2, "observed": 3, "action": 4 if len(cells) > 4 else None}

        c_id_idx = cmap["id"]
        if c_id_idx is None or c_id_idx >= len(cells):
            continue
        if cells[c_id_idx].lower() in _VF_ID_HEADERS or set(cells[c_id_idx]) <= {"-", ":"}:
            continue
        m_id = re.search(r"\d+", cells[c_id_idx])
        if not m_id:
            continue
        cid = int(m_id.group(0))

        c_status_idx = cmap["status"]
        if c_status_idx is None or c_status_idx >= len(cells):
            raise ValueError(f"Missing status column for clip _id={cid} in row: {s}")
        status_cell = cells[c_status_idx].strip()
        status_clean = re.sub(r"[*`_]", "", status_cell).strip().upper()
        if not _VF_STATUS_TOKEN_RE.search(status_clean):
            raise ValueError(f"Invalid status '{status_cell}' for clip _id={cid} in row: {s}")

        if _VF_MISMATCH_TOKEN_RE.search(status_clean):
            status = "MISMATCH"
        elif _VF_SKIP_TOKEN_RE.search(status_clean):
            status = "SKIP"
        else:
            status = "PASS"
        c_ost_idx = cmap["ost"]
        c_obs_idx = cmap["observed"]
        c_act_idx = cmap["action"]
        ost_raw = cells[c_ost_idx].strip() if (c_ost_idx is not None and c_ost_idx < len(cells)) else ""
        observed = cells[c_obs_idx].strip() if (c_obs_idx is not None and c_obs_idx < len(cells)) else ""
        action = cells[c_act_idx].strip() if (c_act_idx is not None and c_act_idx < len(cells)) else ""
        rows[cid] = {
            "_id": str(cid),
            "ost": ost_raw,
            "status": status,
            "observed": observed,
            "action": action,
        }
    return rows, hardcoded


def _merge_hardcoded_obs(cur: Optional[str], incoming: Optional[str]) -> Optional[str]:
    c = _normalize_hardcoded_subtitles(cur)
    inc = _normalize_hardcoded_subtitles(incoming)
    if c == "yes" or inc == "yes":
        return "yes"
    if c == "no" or inc == "no":
        return "no"
    return c or inc


def cmd_assemble_vf_report(args: argparse.Namespace) -> None:
    """Deterministically merge vf_part_*.md + vf_recheck_*.md into visual_verification.md with optional --id-map remapping."""
    base_rows: Dict[int, Dict[str, str]] = {}
    hardcoded_obs: Optional[str] = None

    try:
        prev_report = getattr(args, "prev_report", "") or ""
        if prev_report:
            pr = Path(prev_report).expanduser().resolve()
            if not pr.exists():
                _emit({"status": "error", "message": f"Previous report not found: {prev_report}"}, exit_code=1)
            prev_rows, hc = _parse_vf_markdown_rows(pr.read_text(encoding="utf-8"))
            base_rows.update(prev_rows)
            hardcoded_obs = _merge_hardcoded_obs(hardcoded_obs, hc)

        for p_str in (args.parts or []):
            p = Path(p_str).expanduser().resolve()
            if not p.exists():
                _emit({"status": "error", "message": f"Part report not found: {p_str}"}, exit_code=1)
            part_rows, hc = _parse_vf_markdown_rows(p.read_text(encoding="utf-8"))
            base_rows.update(part_rows)
            hardcoded_obs = _merge_hardcoded_obs(hardcoded_obs, hc)
    except ValueError as exc:
        _emit({"status": "error", "error_code": "VF_TABLE_PARSE_ERROR", "message": str(exc)}, exit_code=1)

    id_map_arg = getattr(args, "id_map", "") or ""
    id_map_used = False
    merged_rows: Dict[int, Dict[str, str]] = {}
    if id_map_arg:
        mp = Path(id_map_arg).expanduser().resolve()
        if not mp.exists():
            _emit({"status": "error", "message": f"ID remap file not found: {id_map_arg}"}, exit_code=1)
        id_map_data = json.loads(mp.read_text(encoding="utf-8"))
        old_to_new = id_map_data.get("old_to_new") or {}
        mod_old = {int(x) for x in (id_map_data.get("modified_old_ids") or [])}
        for old_id_int, row in base_rows.items():
            if old_id_int in mod_old:
                continue  # Modified/split/deleted clips must come from --recheck
            mapped = old_to_new.get(str(old_id_int))
            if isinstance(mapped, list) and len(mapped) == 1:
                new_cid = int(mapped[0])
                remapped_row = dict(row)
                remapped_row["_id"] = str(new_cid)
                merged_rows[new_cid] = remapped_row
        id_map_used = True
    else:
        merged_rows = dict(base_rows)

    try:
        for r_str in (args.recheck or []):
            rp = Path(r_str).expanduser().resolve()
            if not rp.exists():
                _emit({"status": "error", "message": f"Recheck report not found: {r_str}"}, exit_code=1)
            rec_rows, hc = _parse_vf_markdown_rows(rp.read_text(encoding="utf-8"))
            merged_rows.update(rec_rows)
            hardcoded_obs = _merge_hardcoded_obs(hardcoded_obs, hc)
    except ValueError as exc:
        _emit({"status": "error", "error_code": "VF_TABLE_PARSE_ERROR", "message": str(exc)}, exit_code=1)

    count_shift_warning = ""
    script_items: List[Dict[str, Any]] = []
    if args.script:
        sp = Path(args.script).expanduser().resolve()
        if not sp.exists():
            _emit({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1)
        script_items = _extract_script_items(json.loads(sp.read_text(encoding="utf-8")))
        if (args.recheck or []) and not id_map_used and base_rows and len(script_items) != len(base_rows):
            count_shift_warning = (
                f"Detected clip count shift ({len(base_rows)} base rows -> {len(script_items)} script clips) without --id-map; "
                f"pass --id-map <id_remap.json> from apply-patches to prevent ghost ID mismatches."
            )
        for item in script_items:
            cid = int(item.get("_id", 0))
            if cid not in merged_rows:
                merged_rows[cid] = {
                    "_id": str(cid),
                    "ost": str(item.get("OST", 0)),
                    "status": "MISMATCH",
                    "observed": "(未覆盖)",
                    "action": "缺少视觉核查记录",
                }
            else:
                merged_rows[cid]["ost"] = str(item.get("OST", merged_rows[cid]["ost"]))
        valid_ids = {int(it.get("_id", 0)) for it in script_items}
        merged_rows = {k: v for k, v in merged_rows.items() if k in valid_ids}

    sorted_ids = sorted(merged_rows.keys())
    mismatched_ids = [cid for cid in sorted_ids if merged_rows[cid]["status"] not in ("PASS", "SKIP")]
    passed_count = len(sorted_ids) - len(mismatched_ids)
    total_count = len(sorted_ids)

    lines = [
        "# Visual Scene Verification Report",
        "",
        f"- **Passed**: {passed_count} / {total_count}",
        f"- **Mismatched IDs**: {mismatched_ids}",
        f"- **Hardcoded Subtitles**: {hardcoded_obs or 'unknown'}",
    ]
    if args.exclude_ranges:
        lines.append(f"- **Hard Exclusion Ranges**: {args.exclude_ranges}")
    lines.extend(
        [
            "",
            "| _id | OST | Status | Observed Scene | Issue & Suggested Action |",
            "| ---: | ---: | :---: | :--- | :--- |",
        ]
    )
    for cid in sorted_ids:
        r = merged_rows[cid]
        obs = r["observed"].replace("|", "/")
        act = r["action"].replace("|", "/")
        lines.append(f"| {cid} | {r['ost']} | {r['status']} | {obs} | {act} |")

    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_payload: Dict[str, Any] = {
        "status": "ok",
        "output": str(out_path),
        "passed_count": passed_count,
        "total_count": total_count,
        "mismatched_count": len(mismatched_ids),
        "mismatched_ids": mismatched_ids,
        "hardcoded_subtitles": hardcoded_obs or "unknown",
        "id_map_used": id_map_used,
    }
    if count_shift_warning:
        out_payload["warning"] = count_shift_warning

    _emit(out_payload)


def cmd_assemble_visual_notes(args: argparse.Namespace) -> None:
    """Deterministically merge visual_notes_part_*.md into visual_notes.md with unified hardcoded-subtitle merging."""
    part_paths = [Path(p).expanduser().resolve() for p in args.parts]
    hardcoded_obs: Optional[str] = None
    exclusion_hints: List[str] = []
    sections: List[str] = []

    for p in part_paths:
        if not p.exists():
            _emit({"status": "error", "message": f"Visual notes part not found: {p}"}, exit_code=1)
        txt = _read_text_auto_encoding(p)
        hc = _extract_hardcoded_subtitles(txt)
        hardcoded_obs = _merge_hardcoded_obs(hardcoded_obs, hc)
        for m in _EXCLUSION_HINT_RE.finditer(txt):
            hint = m.group(1).strip().strip("*`_ ")
            if hint and hint.lower() not in {"none", "n/a", "na", "tbd", "unknown", "无", "待定"} and hint not in exclusion_hints:
                exclusion_hints.append(hint)
        body = re.sub(r"^\s*#\s+Visual\s+(?:Baseline\s+)?Notes\s*\n+", "", txt.strip(), flags=re.IGNORECASE).strip()
        if args.compact:
            body = re.sub(r"\n{3,}", "\n\n", body)
        sections.append(f"## {p.stem}\n\n{body}" if body else f"## {p.stem}")

    hc_val = hardcoded_obs or "unknown"
    header_lines = [
        "# Visual Baseline Notes",
        "",
        f"- **Hardcoded Subtitles**: {hc_val}",
    ]
    if args.exclude_ranges:
        header_lines.append(f"- **Hard Exclusion Ranges**: {args.exclude_ranges}")
    if exclusion_hints:
        header_lines.append(f"- **Exclusion Hints**: {'; '.join(exclusion_hints)}")
    md_out = "\n".join(header_lines) + "\n\n---\n\n" + "\n\n".join(sections).strip() + "\n"
    if args.compact:
        md_out = re.sub(r"\n{3,}", "\n\n", md_out)

    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(md_out, encoding="utf-8")

    payload: Dict[str, Any] = {
        "status": "ok",
        "output": str(out_path),
        "part_count": len(part_paths),
        "hardcoded_subtitles": hc_val,
    }
    if exclusion_hints and not args.compact:
        payload["exclusion_hints"] = exclusion_hints
    _emit(payload)


_OST_META_CLICHES = (
    "直接听",
    "听听这段",
    "这段原声",
    "完整听",
    "安静地听完",
    "听一下原声",
    "原声张力很足",
)
_FOURTH_WALL_WORDS = (
    "镜头正对着",
    "镜头给到",
    "镜头一转",
    "特写给到",
    "画面切到",
    "摄像机拍到",
)


def cmd_audit_copy(args: argparse.Namespace) -> None:
    """Deterministic Stage 3 Pre-Checkpoint 2 copy audit."""
    copy_path = Path(args.copy).expanduser().resolve()
    if not copy_path.exists():
        _emit({"status": "error", "message": f"Narration copy not found: {args.copy}"}, exit_code=1)
    text = copy_path.read_text(encoding="utf-8")
    non_ws_chars = len(re.sub(r"\s+", "", text))
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    sentences = [s.strip() for s in re.split(r"[。！？!?]+", text) if s.strip()]
    sent_lens = [len(re.sub(r"\s+", "", s)) for s in sentences]

    md_hits: List[str] = []
    if re.search(r"(?m)^\s*#{1,6}\s+", text):
        md_hits.append("markdown_heading")
    if "**" in text or "__" in text:
        md_hits.append("markdown_bold")
    if "`" in text:
        md_hits.append("markdown_backtick")
    if re.search(r"(?m)^\s*[-*]\s+", text):
        md_hits.append("markdown_bullet")

    ost_hits = [w for w in _OST_META_CLICHES if w in text]
    fw_hits = [w for w in _FOURTH_WALL_WORDS if w in text]

    forbid_list = _flatten_term_args(args.forbid)
    forbid_hits = [w for w in forbid_list if w in text]

    require_list = _flatten_term_args(args.require)
    missing_required = [w for w in require_list if w not in text]

    term_counts: Dict[str, Dict[str, int]] = {}
    terms_list = _flatten_term_args(args.terms)
    sub_text = ""
    if args.subtitles:
        sp = Path(args.subtitles).expanduser().resolve()
        if sp.exists():
            sub_text = sp.read_text(encoding="utf-8")
    for term in terms_list:
        term_counts[term] = {
            "in_copy": text.count(term),
            "in_subtitles": sub_text.count(term) if sub_text else -1,
        }

    issues: List[str] = []
    target_check: Optional[Dict[str, Any]] = None
    if args.target_chars and args.target_chars > 0:
        tol = float(args.tolerance)
        lo = int(round(args.target_chars * (1.0 - tol)))
        hi = int(round(args.target_chars * (1.0 + tol)))
        in_range = lo <= non_ws_chars <= hi
        target_check = {
            "target": int(args.target_chars),
            "tolerance": tol,
            "min_allowed": lo,
            "max_allowed": hi,
            "in_range": in_range,
        }
        if not in_range:
            issues.append(f"字数 {non_ws_chars} 超出目标区间 [{lo}, {hi}]")

    if md_hits:
        issues.append(f"存在 Markdown 残留: {md_hits}")
    if ost_hits:
        issues.append(f"存在 OST 元话术套话: {ost_hits}")
    if fw_hits:
        issues.append(f"存在第四面墙镜头词: {fw_hits}")
    if forbid_hits:
        issues.append(f"命中禁用/剧透/错误口径词: {forbid_hits}")
    if missing_required:
        issues.append(f"缺少必含关键词: {missing_required}")

    hook_audit: Optional[Dict[str, Any]] = None
    pkg_title = getattr(args, "title", "") or ""
    pkg_thumb = getattr(args, "thumb", "") or ""
    pkg_drama = getattr(args, "drama_name", "") or ""
    pkg_path_arg = getattr(args, "packaging", "") or ""
    if pkg_path_arg:
        pp = Path(pkg_path_arg).expanduser().resolve()
        if not pp.exists():
            _emit({"status": "error", "message": f"Packaging file not found: {pkg_path_arg}"}, exit_code=1)
        parsed_pkg = parse_packaging_markdown(pp.read_text(encoding="utf-8"))
        sel_pkg = parsed_pkg.get("selected") or {}
        if not pkg_title:
            pkg_title = sel_pkg.get("title") or (sel_pkg.get("fallback_top_candidate") or {}).get("title", "")
        if not pkg_thumb:
            pkg_thumb = sel_pkg.get("thumb_text") or (sel_pkg.get("fallback_top_candidate") or {}).get("thumb_text", "")
        if not pkg_drama:
            pkg_drama = sel_pkg.get("drama_name") or ""
    if pkg_title or pkg_thumb or pkg_path_arg:
        hook_audit = score_opening_hook(
            text,
            title=pkg_title,
            thumb_text=pkg_thumb,
            drama_name=pkg_drama,
        )

    out_payload: Dict[str, Any] = {
        "status": "ok",
        "copy_path": str(copy_path),
        "passed": len(issues) == 0,
        "non_ws_chars": non_ws_chars,
        "cjk_chars": cjk_chars,
        "paragraph_count": len(paragraphs),
        "sentence_count": len(sentences),
        "avg_sentence_chars": round(sum(sent_lens) / max(1, len(sent_lens)), 1),
        "max_sentence_chars": max(sent_lens) if sent_lens else 0,
        "target_check": target_check,
        "markdown_hits": md_hits,
        "ost_meta_hits": ost_hits,
        "fourth_wall_hits": fw_hits,
        "forbid_hits": forbid_hits,
        "missing_required": missing_required,
        "term_counts": term_counts,
        "issues": issues,
    }
    if hook_audit is not None:
        out_payload["hook_audit"] = hook_audit
    _emit(out_payload)


def cmd_lint_packaging(args: argparse.Namespace) -> None:
    """Deterministic Stage 2.5 Title + Thumbnail + Opening Hook linter."""
    forbid_list = _flatten_term_args(args.spoiler_forbid)
    hook_text = args.hook or ""
    if args.copy and Path(args.copy).expanduser().exists():
        hook_text = Path(args.copy).expanduser().read_text(encoding="utf-8")

    if args.packaging_file:
        res = audit_packaging_markdown(
            args.packaging_file,
            platform=args.platform or "",
            drama_name=args.drama_name or "",
            spoiler_forbid=forbid_list,
            hook_text=hook_text,
        )
        if getattr(args, "compact", False):
            compact_res = {k: v for k, v in res.items() if k != "candidates"}
            _emit({"status": "ok", **compact_res})
            return
        _emit({"status": "ok", **res})
        return

    if not args.title:
        _emit({"status": "error", "message": "Provide either --packaging-file or --title"}, exit_code=1)

    res = lint_packaging(
        args.title,
        args.thumb or "",
        platform=args.platform or "bilibili",
        drama_name=args.drama_name or "",
        spoiler_forbid=forbid_list,
        hook_text=hook_text,
    )
    _emit({"status": "ok", **res})


def cmd_compress_images(args: argparse.Namespace) -> None:
    res = compress_images_dir(
        args.input_dir,
        args.output_dir,
        max_width=args.max_width,
        jpeg_quality=args.quality,
        skip_existing=bool(args.skip_existing),
    )
    if getattr(args, "compact", False):
        _emit(
            {
                "status": "ok",
                "output_dir": res["output_dir"],
                "count": res["count"],
                "reused_count": res["reused_count"],
                "total_input_bytes": res["total_input_bytes"],
                "total_output_bytes": res["total_output_bytes"],
            }
        )
        return
    _emit({"status": "ok", **res})


_WORKER_TOOLS_VER_RE = re.compile(r'WORKER_TOOLS_VERSION\s*=\s*["\']([^"\']+)["\']')


def _read_worker_tools_version(path: Path) -> str:
    if not path.exists():
        return ""
    try:
        head = path.read_text(encoding="utf-8", errors="ignore")[:2000]
        m = _WORKER_TOOLS_VER_RE.search(head)
        return m.group(1).strip() if m else ""
    except Exception:
        return ""


def _emit_worker_tools(out_dir: Path) -> str:
    """Copy or version-sync zero-dependency _worker_tools.py into <work_dir> for zero-approval sandboxed worker checks."""
    src = SCRIPT_DIR / "worker_tools_template.py"
    if not src.exists():
        return ""
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / "_worker_tools.py"
    src_ver = _read_worker_tools_version(src)
    dst_ver = _read_worker_tools_version(dst)
    if (not dst.exists()) or (not dst_ver) or (src_ver and dst_ver != src_ver) or (dst.stat().st_size != src.stat().st_size):
        shutil.copy2(src, dst)
    return str(dst)


def cmd_emit_worker_tools(args: argparse.Namespace) -> None:
    out_dir = Path(args.output_dir).expanduser().resolve()
    dst = _emit_worker_tools(out_dir)
    if not dst:
        _emit({"status": "error", "message": "worker_tools_template.py not found in plugin scripts"}, exit_code=1)
    _emit({"status": "ok", "worker_tools_path": dst, "version": _read_worker_tools_version(Path(dst))})


def cmd_stage1_prep(args: argparse.Namespace) -> None:
    """One-shot parallel Stage 1 prep: optional raw-subtitle prep, probe, fast scene cuts, boundary/overview sheets, image compression & _worker_tools.py."""
    t_total_start = time.monotonic()
    timings: Dict[str, float] = {}
    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    video_path = str(Path(args.video).expanduser().resolve())

    # Optional: prepare raw subtitles in the same CLI call to save a BypassSandbox round-trip
    subtitles_path = args.subtitles or ""
    raw_subs = getattr(args, "raw_subtitles", None) or []
    explicit_offset = float(getattr(args, "offset_seconds", 0.0) or 0.0)
    explicit_scale = float(getattr(args, "time_scale", 1.0) or 1.0)
    if raw_subs and not subtitles_path:
        t0 = time.monotonic()
        sub_paths = [str(Path(s).expanduser().resolve()) for s in raw_subs]
        combined = combine_subtitles(
            sub_paths,
            [video_path],
            strip_tags=True,
            offset_seconds=explicit_offset,
            time_scale=explicit_scale,
        )
        comb_path = out_dir / "combined_subtitles.txt"
        comb_path.write_text(combined, encoding="utf-8")
        subtitles_path = str(comb_path)
        timings["prepare_subtitles"] = round(time.monotonic() - t0, 2)
    elif subtitles_path and (abs(explicit_offset) > 1e-6 or abs(explicit_scale - 1.0) > 1e-7):
        t0 = time.monotonic()
        sp = Path(subtitles_path).expanduser().resolve()
        if sp.exists():
            shifted = transform_srt_timestamps(read_subtitle_text(sp), scale=explicit_scale, offset_seconds=explicit_offset)
            sp.write_text(shifted, encoding="utf-8")
        timings["shift_subtitles"] = round(time.monotonic() - t0, 2)

    srt_offset_estimate: Optional[Dict[str, Any]] = None
    auto_aligned_offset = 0.0
    auto_aligned_scale = 1.0
    if subtitles_path and Path(subtitles_path).expanduser().exists():
        t0 = time.monotonic()
        try:
            srt_offset_estimate = detect_srt_audio_offset(video_path, subtitles_path)
            no_explicit_transform = abs(explicit_offset) <= 1e-6 and abs(explicit_scale - 1.0) <= 1e-7
            if (
                bool(getattr(args, "auto_align_srt", False))
                and no_explicit_transform
                and srt_offset_estimate.get("needs_calibration")
            ):
                if not srt_offset_estimate.get("auto_align_safe", True):
                    srt_offset_estimate["auto_applied"] = False
                    srt_offset_estimate["auto_align_blocked_reason"] = "mid_episode_cut_detected"
                else:
                    rec_off = float(srt_offset_estimate.get("recommended_offset_seconds") or 0.0)
                    rec_scale = float(srt_offset_estimate.get("recommended_scale") or 1.0)
                    apply_sc = rec_scale if abs(rec_scale - 1.0) > 0.0004 else 1.0
                    apply_off = rec_off if abs(rec_off) >= 0.8 else 0.0
                    if abs(apply_sc - 1.0) > 0.0004 or abs(apply_off) >= 0.8:
                        sp = Path(subtitles_path).expanduser().resolve()
                        sp.write_text(
                            transform_srt_timestamps(read_subtitle_text(sp), scale=apply_sc, offset_seconds=apply_off),
                            encoding="utf-8",
                        )
                        auto_aligned_offset = apply_off
                        auto_aligned_scale = apply_sc
                        srt_offset_estimate["auto_applied"] = True
        except Exception as exc:
            srt_offset_estimate = {"status": "error", "message": str(exc), "needs_calibration": False}
        timings["detect_srt_offset"] = round(time.monotonic() - t0, 2)

    worker_tools_path = _emit_worker_tools(out_dir)

    t0 = time.monotonic()
    meta = probe_video(video_path)
    timings["probe"] = round(time.monotonic() - t0, 2)

    cpu_n = max(2, os.cpu_count() or 4)
    req_scene_workers = int(getattr(args, "scene_workers", 0) or 0)
    raw_sfps = getattr(args, "sample_fps", None)
    eff_sample_fps = 3.0 if raw_sfps is None else max(0.0, float(raw_sfps))
    has_overview = bool(args.overview_interval and args.overview_interval > 0)
    has_images = bool(args.annotate_dir or args.actors_dir)
    if req_scene_workers > 0:
        eff_scene_workers = req_scene_workers
        overview_workers = max(1, min(3, cpu_n - min(cpu_n - 1, req_scene_workers))) if has_overview else 0
        boundary_workers = max(1, min(4, cpu_n - overview_workers))
    elif has_overview:
        overview_workers = max(1, min(3, cpu_n // 3))
        eff_scene_workers = min(6, max(2, cpu_n - overview_workers - (1 if has_images else 0)))
        boundary_workers = min(6, max(2, cpu_n - overview_workers - (1 if has_images else 0)))
    else:
        overview_workers = 0
        eff_scene_workers = min(4, max(2, cpu_n // 2))
        boundary_workers = min(6, max(2, cpu_n - (1 if has_images else 0)))

    def _run_scenes_and_boundaries() -> Tuple[Dict[str, Any], Path, Dict[str, Any], float, float]:
        ts0 = time.monotonic()
        sc = detect_scene_cuts(
            video_path,
            threshold=args.scene_threshold,
            min_gap_seconds=args.scene_min_gap,
            sample_fps=eff_sample_fps,
            max_workers=eff_scene_workers,
        )
        t_sc = round(time.monotonic() - ts0, 2)
        sc_txt = out_dir / "scene_cuts.txt"
        sc_lines = [
            f"# Scene cuts for {Path(sc['video']).name} (threshold={sc['threshold']}, min_gap={sc['min_gap_seconds']}s, total={sc['cut_count']})"
        ]
        for c in sc["cuts"]:
            sc_lines.append(f"{c['hms']} ({c['seconds']:.2f}s)")
        sc_txt.write_text("\n".join(sc_lines) + "\n", encoding="utf-8")

        tb0 = time.monotonic()
        b_res = extract_boundary_prep_sheets(
            video_path,
            str(out_dir / "boundary_sheets"),
            subtitles_path=subtitles_path,
            scene_cuts_seconds=[c["seconds"] for c in sc["cuts"]],
            step_seconds=args.boundary_step,
            fine_pad_seconds=args.boundary_fine_pad,
            cols=2,
            rows=6,
            image_format="jpg",
            jpeg_quality=4,
            max_workers=boundary_workers,
        )
        t_b = round(time.monotonic() - tb0, 2)
        return sc, sc_txt, b_res, t_sc, t_b

    def _run_overview() -> Tuple[Optional[Dict[str, Any]], float]:
        if not has_overview:
            return None, 0.0
        to0 = time.monotonic()
        ov_sheets = extract_contact_sheets(
            video_path,
            str(out_dir / "overview_sheets"),
            interval_seconds=args.overview_interval,
            cols=2,
            rows=6,
            subtitles_path=subtitles_path,
            image_format="jpg",
            jpeg_quality=4,
            max_workers=overview_workers,
        )
        return (
            {
                "output_dir": str(out_dir / "overview_sheets"),
                "sheet_count": len(ov_sheets),
                "sheets": [s["sheet_path"] for s in ov_sheets],
            },
            round(time.monotonic() - to0, 2),
        )

    def _run_images() -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], float]:
        ti0 = time.monotonic()
        a_res: Optional[Dict[str, Any]] = None
        ac_res: Optional[Dict[str, Any]] = None
        if args.annotate_dir:
            a_res = compress_images_dir(
                args.annotate_dir,
                str(out_dir / "annotate_jpgs"),
                max_width=1280,
                jpeg_quality=4,
            )
        if args.actors_dir:
            actors_out = args.shared_actors_cache or str(out_dir / "actor_jpgs")
            ac_res = compress_images_dir(
                args.actors_dir,
                actors_out,
                max_width=1280,
                jpeg_quality=4,
                skip_existing=bool(args.shared_actors_cache),
            )
        return a_res, ac_res, round(time.monotonic() - ti0, 2)

    with ThreadPoolExecutor(max_workers=3) as pool:
        fut_sb = pool.submit(_run_scenes_and_boundaries)
        fut_ov = pool.submit(_run_overview)
        fut_im = pool.submit(_run_images)
        scenes, scene_cuts_txt, boundary_res, t_scenes, t_bounds = fut_sb.result()
        overview_res, t_overview = fut_ov.result()
        annotate_res, actors_res, t_images = fut_im.result()

    timings["detect_scenes"] = t_scenes
    timings["boundary_sheets"] = t_bounds
    if overview_res is not None:
        timings["overview_sheets"] = t_overview
    if annotate_res is not None or actors_res is not None:
        timings["compress_images"] = t_images
    timings["total"] = round(time.monotonic() - t_total_start, 2)

    payload: Dict[str, Any] = {
        "status": "ok",
        "output_dir": str(out_dir),
        "video": meta,
        "scene_cuts_path": str(scene_cuts_txt),
        "scene_cut_count": scenes["cut_count"],
        "scene_detect_hwaccel": scenes.get("hwaccel", "cpu"),
        "scene_detect_sample_fps": scenes.get("sample_fps", eff_sample_fps),
        "scene_detect_chunk_count": scenes.get("chunk_count", 1),
        "boundaries": boundary_res,
        "worker_tools_path": worker_tools_path,
        "timings_sec": timings,
    }
    if subtitles_path:
        payload["subtitles_path"] = subtitles_path
    if srt_offset_estimate is not None:
        # Keep manifest compact by omitting per-window array when large unless needed
        payload["srt_offset_estimate"] = {k: v for k, v in srt_offset_estimate.items() if k != "windows"}
    final_applied_off = explicit_offset if abs(explicit_offset) > 1e-6 else auto_aligned_offset
    final_applied_scale = explicit_scale if abs(explicit_scale - 1.0) > 1e-7 else auto_aligned_scale
    if abs(final_applied_off) > 1e-6 or abs(final_applied_scale - 1.0) > 1e-7:
        payload["applied_srt_offset_seconds"] = round(final_applied_off, 3)
        payload["applied_srt_scale"] = round(final_applied_scale, 6)
        payload["srt_offset_applied"] = True
    if bool(srt_offset_estimate and srt_offset_estimate.get("auto_applied")):
        payload["auto_aligned_srt"] = True
    if overview_res is not None:
        payload["overview"] = overview_res
    if annotate_res is not None:
        payload["annotate_images"] = {
            "output_dir": annotate_res["output_dir"],
            "count": annotate_res["count"],
            "files": annotate_res["files"],
        }
    if actors_res is not None:
        payload["actor_images"] = {
            "output_dir": actors_res["output_dir"],
            "count": actors_res["count"],
            "reused_count": actors_res["reused_count"],
            "files": actors_res["files"],
        }

    manifest_path = out_dir / "stage1_prep_manifest.json"
    manifest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    payload["manifest_path"] = str(manifest_path)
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


_PROTECTED_PROFILE_BOOL_KEYS = frozenset(
    {"subtitle_mask_enabled", "subtitle_mask_all", "no_upscale", "subtitle_enabled"}
)


def _parse_hardcoded_subtitles_from_vf(vf_path: Optional[Path]) -> Optional[bool]:
    if not vf_path or not vf_path.exists():
        return None
    try:
        text = _read_text_auto_encoding(vf_path)
    except OSError:
        return None
    norm = _extract_hardcoded_subtitles(text)
    if norm == "yes":
        return True
    if norm == "no":
        return False
    return None


def _resolve_effective_subtitle_mask(
    args: argparse.Namespace,
    script_path: Path,
    work_dir: Path,
) -> Dict[str, Any]:
    """Resolve tri-state subtitle_mask with strict opt-in default-off policy (never auto-masks original subtitles)."""
    cli_mask = getattr(args, "subtitle_mask", None)

    vf_path: Optional[Path] = None
    explicit_vf = getattr(args, "visual_verification", "") or ""
    if explicit_vf:
        cand = Path(explicit_vf).expanduser().resolve()
        if cand.exists():
            vf_path = cand
    else:
        for cand in (
            script_path.parent / "visual_verification.md",
            work_dir / "visual_verification.md",
            work_dir.parent / "visual_verification.md",
        ):
            if cand.exists():
                vf_path = cand
                break

    hardcoded_detected = _parse_hardcoded_subtitles_from_vf(vf_path)

    profile_ropts: Dict[str, Any] = {}
    sp_arg = getattr(args, "series_profile", "") or getattr(args, "save_series_profile", "") or ""
    if sp_arg:
        sp_p = Path(sp_arg).expanduser().resolve()
        if sp_p.exists():
            try:
                pdata = json.loads(sp_p.read_text(encoding="utf-8"))
                profile_ropts = dict(pdata.get("render_options") or {})
            except Exception:
                profile_ropts = {}

    auto_enabled = False
    inherited = False
    explicit = cli_mask is not None
    if cli_mask is True:
        effective = True
        reason = "explicit_cli"
    elif cli_mask is False:
        effective = False
        reason = "explicit_no_mask"
    else:
        effective = False
        reason = "default_off"
        if hardcoded_detected is True:
            print(
                "[INFO] Detected hardcoded subtitles in visual_verification.md; subtitle mask remains OFF by default unless user explicitly passes --subtitle-mask.",
                file=sys.stderr,
            )

    cli_mask_y = getattr(args, "subtitle_mask_y", None)
    cli_mask_h = getattr(args, "subtitle_mask_height", None)
    cli_mask_blur = getattr(args, "subtitle_mask_blur", None)
    cli_mask_all = getattr(args, "subtitle_mask_all", None)

    eff_mask_y = (
        float(cli_mask_y)
        if cli_mask_y is not None
        else (float(profile_ropts["subtitle_mask_y"]) if profile_ropts.get("subtitle_mask_y") is not None else None)
    )
    eff_mask_h = (
        float(cli_mask_h)
        if cli_mask_h is not None
        else (
            float(profile_ropts["subtitle_mask_height"])
            if profile_ropts.get("subtitle_mask_height") is not None
            else None
        )
    )
    eff_mask_blur = (
        int(cli_mask_blur)
        if cli_mask_blur is not None
        else (
            int(profile_ropts["subtitle_mask_blur"])
            if profile_ropts.get("subtitle_mask_blur") is not None
            else None
        )
    )
    eff_mask_all = bool(cli_mask_all) if cli_mask_all is not None else False

    return {
        "enabled": effective,
        "explicit": explicit,
        "auto_enabled": auto_enabled,
        "inherited_from_profile": inherited,
        "hardcoded_detected": hardcoded_detected,
        "vf_path": str(vf_path) if vf_path else "",
        "reason": reason,
        "subtitle_mask_y": eff_mask_y,
        "subtitle_mask_height": eff_mask_h,
        "subtitle_mask_blur": eff_mask_blur,
        "subtitle_mask_all": eff_mask_all,
    }


def _safe_merge_series_profile(
    existing: Dict[str, Any],
    incoming_render_options: Optional[Dict[str, Any]] = None,
    *,
    explicit_bool_keys: Optional[Sequence[str]] = None,
    episode_label: str = "",
) -> Dict[str, Any]:
    """Incrementally merge render_options into series_profile without clobbering confirmed booleans."""
    merged = dict(existing or {})
    cur_ropts = dict(merged.get("render_options") or {})
    explicit_set = set(explicit_bool_keys or ())
    incoming = dict(incoming_render_options or {})

    for k, v in incoming.items():
        if v is None:
            continue
        if k in _PROTECTED_PROFILE_BOOL_KEYS and k in cur_ropts and k not in explicit_set:
            if k == "subtitle_mask_enabled" and v is True and incoming.get("subtitle_mask_auto_enabled") is True:
                cur_ropts[k] = True
            continue
        cur_ropts[k] = v

    if cur_ropts:
        merged["render_options"] = cur_ropts
    if episode_label:
        merged["updated_by_episode"] = str(episode_label)
    return merged


def _resolve_tts_cache_dir(args: argparse.Namespace, script_path: Path) -> str:
    raw = str(getattr(args, "tts_cache_dir", "") or "").strip()
    if raw.lower() in {"none", "off", "false", "0"}:
        return ""
    if raw.lower() == "auto":
        sp = str(getattr(args, "series_profile", "") or getattr(args, "save_series_profile", "") or "").strip()
        if sp:
            return str((Path(sp).expanduser().resolve().parent / ".tts_cache").resolve())
        return str((script_path.parent.parent / ".tts_cache").resolve())
    if raw:
        return str(Path(raw).expanduser().resolve())
    sp = str(getattr(args, "series_profile", "") or "").strip()
    if sp:
        sp_path = Path(sp).expanduser().resolve()
        if sp_path.exists():
            try:
                pdata = json.loads(sp_path.read_text(encoding="utf-8"))
                prof_cache = str(pdata.get("tts_cache_dir") or (pdata.get("render_options") or {}).get("tts_cache_dir") or "").strip()
                if prof_cache:
                    return str(Path(prof_cache).expanduser().resolve())
            except Exception:
                pass
    return ""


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

    inline_atempo_rate = rate if (engine_uses_post_atempo(engine_id) and abs(rate - 1.0) > 0.01) else 1.0

    def _tts_fn(text: str, out_file: Path) -> Path:
        return synthesize_tts(
            text=text,
            engine_id=engine_id,
            voice_name=voice_name,
            output_file=out_file,
            options=merged_opts,
            rate=rate,
            pitch=pitch,
            apply_atempo=(inline_atempo_rate == 1.0),
        )

    reuse_tts_map: Dict[str, Path] = {}
    reuse_tts_unscaled = False
    reuse_script_arg = getattr(args, "reuse_tts_script", "")
    reuse_dir_arg = getattr(args, "reuse_tts_dir", "")
    if reuse_script_arg and reuse_dir_arg:
        old_script_path = Path(reuse_script_arg).expanduser().resolve()
        old_tts_dir = Path(reuse_dir_arg).expanduser().resolve()
        old_manifest = old_tts_dir.parent / "render_manifest.json"
        if old_manifest.exists():
            try:
                old_mdata = json.loads(old_manifest.read_text(encoding="utf-8"))
                reuse_tts_unscaled = bool((old_mdata.get("render_options") or {}).get("tts_raw_unscaled", False))
            except Exception:
                reuse_tts_unscaled = False
        if old_script_path.exists() and old_tts_dir.exists():
            old_items = _extract_script_items(json.loads(old_script_path.read_text(encoding="utf-8")))
            for old_idx, old_item in enumerate(old_items, start=1):
                if int(old_item.get("OST", 0)) == 0:
                    old_text = str(old_item.get("narration") or "").strip()
                    old_mp3 = old_tts_dir / f"tts_{old_idx:04d}.mp3"
                    if old_text and old_mp3.exists() and old_mp3.stat().st_size > 0:
                        reuse_tts_map[old_text] = old_mp3

    mask_info = _resolve_effective_subtitle_mask(args, script_path, work_dir)
    use_single_pass = not bool(getattr(args, "two_pass", False))
    tts_cache_dir = _resolve_tts_cache_dir(args, script_path)
    tts_cache_identity = {
        "provider": engine_id,
        "voice": voice_name,
        "speed": rate,
        "pitch": pitch,
    }

    if bool(getattr(args, "dry_run", False)):
        cache_cov = inspect_tts_cache_coverage(
            script_items,
            tts_cache_dir=tts_cache_dir,
            tts_cache_identity=tts_cache_identity,
            reuse_tts_map=reuse_tts_map or None,
        )
        return {
            "dry_run": True,
            "script_path": str(script_path),
            "video_paths": video_paths,
            "output_video_path": str(output_video),
            "work_dir": str(work_dir),
            "tts_engine": engine_id,
            "voice_name": voice_name,
            "voice_rate": rate,
            "voice_pitch": pitch,
            "single_pass": use_single_pass,
            "clip_count": len(script_items),
            "ost0_clip_count": cache_cov["ost0_clip_count"],
            "ost1_clip_count": len(script_items) - cache_cov["ost0_clip_count"],
            "ost_ratio_predicted": cache_cov["ost_ratio_predicted"],
            "subtitle_mask_gate": mask_info,
            "tts_cache_dir": tts_cache_dir,
            "tts_cache_coverage": cache_cov,
        }

    render_opts_payload: Dict[str, Any] = {
        "tts_engine": engine_id,
        "voice_name": voice_name,
        "voice_rate": rate,
        "voice_pitch": pitch,
        "tts_cache_dir": tts_cache_dir,
        "subtitle_mask_explicit": bool(mask_info["explicit"]),
        "subtitle_mask_auto_enabled": bool(mask_info["auto_enabled"]),
        "subtitle_mask_all": bool(mask_info.get("subtitle_mask_all", False)),
    }
    if mask_info.get("subtitle_mask_y") is not None:
        render_opts_payload["subtitle_mask_y"] = mask_info["subtitle_mask_y"]
    if mask_info.get("subtitle_mask_height") is not None:
        render_opts_payload["subtitle_mask_height"] = mask_info["subtitle_mask_height"]
    if mask_info.get("subtitle_mask_blur") is not None:
        render_opts_payload["subtitle_mask_blur"] = mask_info["subtitle_mask_blur"]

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
        subtitle_mask_enabled=bool(mask_info["enabled"]),
        subtitle_mask_y=mask_info.get("subtitle_mask_y"),
        subtitle_mask_height=mask_info.get("subtitle_mask_height"),
        subtitle_mask_blur=mask_info.get("subtitle_mask_blur"),
        subtitle_mask_all=bool(mask_info.get("subtitle_mask_all", False)),
        font_name=getattr(args, "font_name", "Hiragino Sans GB"),
        font_size=int(getattr(args, "font_size", 0)),
        threads=int(getattr(args, "threads", 0)),
        no_upscale=bool(getattr(args, "no_upscale", False)),
        video_y=getattr(args, "video_y", None),
        reuse_tts_map=reuse_tts_map or None,
        tts_cache_dir=tts_cache_dir,
        tts_cache_identity=tts_cache_identity,
        qa_output_dir=getattr(args, "qa_output_dir", "") or "",
        qa_sample_count=int(getattr(args, "qa_sample_count", 12) or 12),
        tts_workers=int(getattr(args, "tts_workers", 8) or 8),
        clip_workers=int(getattr(args, "clip_workers", 0) or 0),
        tts_atempo_rate=inline_atempo_rate,
        reuse_tts_unscaled=reuse_tts_unscaled,
        single_pass=use_single_pass,
        render_options=render_opts_payload,
    )
    result["tts_engine"] = engine_id
    result["voice_name"] = voice_name
    result["work_dir"] = str(work_dir)
    result["subtitle_mask_gate"] = mask_info

    save_prof_path = getattr(args, "save_series_profile", "") or ""
    if save_prof_path and result.get("manifest_path"):
        prof_path = Path(save_prof_path).expanduser().resolve()
        existing_prof: Dict[str, Any] = {}
        if prof_path.exists():
            try:
                existing_prof = json.loads(prof_path.read_text(encoding="utf-8"))
            except Exception:
                existing_prof = {}
        explicit_bools: List[str] = []
        if mask_info["explicit"]:
            explicit_bools.append("subtitle_mask_enabled")
        if getattr(args, "subtitle_mask_all", None) is not None:
            explicit_bools.append("subtitle_mask_all")
        if bool(getattr(args, "no_subtitles", False)):
            explicit_bools.append("subtitle_enabled")
        if bool(getattr(args, "no_upscale", False)):
            explicit_bools.append("no_upscale")
        ep_label = getattr(args, "episode_label", "") or script_path.parent.name
        existing_prof = _safe_merge_series_profile(
            existing_prof,
            result.get("render_options") or {},
            explicit_bool_keys=explicit_bools,
            episode_label=ep_label,
        )
        if result.get("summary"):
            existing_prof["last_episode_summary"] = result["summary"]
        prof_path.parent.mkdir(parents=True, exist_ok=True)
        prof_path.write_text(json.dumps(existing_prof, ensure_ascii=False, indent=2), encoding="utf-8")
        result["series_profile_path"] = str(prof_path)

    return result


def cmd_render(args: argparse.Namespace) -> None:
    result = _run_render_pipeline(args)
    if getattr(args, "compact", False):
        compact_res = {k: v for k, v in result.items() if k != "clips"}
        _emit({"status": "ok", **compact_res})
        return
    _emit({"status": "ok", **result})


def _discover_render_manifest(video_path: str) -> Optional[Path]:
    vid = Path(video_path).expanduser().resolve()
    vid_parent = vid.parent
    # 1. Explicit render_build or sibling manifest inside same dir
    for direct in (vid_parent / "render_build" / "render_manifest.json", vid_parent / "render_manifest.json"):
        if direct.exists():
            try:
                mdata = json.loads(direct.read_text(encoding="utf-8"))
                if Path(str(mdata.get("video_path") or "")).expanduser().resolve() == vid:
                    return direct
            except Exception:
                pass
    # 2. Scan render_*/render_manifest.json (newest first), preferring exact video_path match
    globbed = sorted(
        vid_parent.glob("render_*/render_manifest.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for cand in globbed:
        try:
            mdata = json.loads(cand.read_text(encoding="utf-8"))
            if Path(str(mdata.get("video_path") or "")).expanduser().resolve() == vid:
                return cand
        except Exception:
            continue
    # 3. Fallback to render_build/render_manifest.json or newest render_*/render_manifest.json
    default_manifest = vid_parent / "render_build" / "render_manifest.json"
    if default_manifest.exists():
        return default_manifest
    if (vid_parent / "render_manifest.json").exists():
        return vid_parent / "render_manifest.json"
    return globbed[0] if globbed else None


def cmd_stage5_qa(args: argparse.Namespace) -> None:
    clip_manifest = None
    sync_audit = None
    subtitles_path = args.subtitles or ""
    manifest_used = ""

    manifest_arg = getattr(args, "manifest", "") or ""
    mpath = Path(manifest_arg).expanduser().resolve() if manifest_arg else _discover_render_manifest(args.video)
    if mpath and mpath.exists():
        mdata = json.loads(mpath.read_text(encoding="utf-8"))
        clip_manifest = mdata.get("clips")
        sync_audit = mdata.get("sync_audit")
        manifest_used = str(mpath)
        if not subtitles_path and mdata.get("subtitle_path"):
            subtitles_path = str(mdata["subtitle_path"])

    qa = build_stage5_render_qa(
        args.video,
        args.output_dir,
        subtitles_path=subtitles_path,
        clip_manifest=clip_manifest,
        sync_audit=sync_audit,
        sample_count=args.sample_count,
        cols=args.cols,
        rows=args.rows,
        tile_width=args.tile_width,
        image_format=args.format,
        jpeg_quality=args.jpeg_quality,
    )
    _emit({"status": "ok", "manifest_path": manifest_used, **qa})


def cmd_series_profile(args: argparse.Namespace) -> None:
    """Read or persist series-level defaults (series_profile.json) for zero-reprobe multi-episode runs."""
    prof_path = Path(args.path).expanduser().resolve()
    if args.action == "show":
        if not prof_path.exists():
            _emit({"status": "ok", "path": str(prof_path), "exists": False, "profile": {}})
            return
        data = json.loads(prof_path.read_text(encoding="utf-8"))
        _emit({"status": "ok", "path": str(prof_path), "exists": True, "profile": data})
        return

    existing: Dict[str, Any] = {}
    if prof_path.exists():
        try:
            existing = json.loads(prof_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    if args.from_manifest:
        mp = Path(args.from_manifest).expanduser().resolve()
        if not mp.exists():
            _emit({"status": "error", "message": f"Manifest not found: {args.from_manifest}"}, exit_code=1)
        mdata = json.loads(mp.read_text(encoding="utf-8"))
        ropts = mdata.get("render_options") or {}
        if ropts:
            manifest_explicit: List[str] = []
            if bool(ropts.get("subtitle_mask_explicit", False)):
                manifest_explicit.append("subtitle_mask_enabled")
            existing = _safe_merge_series_profile(
                existing,
                ropts,
                explicit_bool_keys=manifest_explicit,
                episode_label=getattr(args, "episode", "") or mp.parent.name,
            )
        summary = mdata.get("summary") or {}
        if summary:
            existing["last_episode_summary"] = summary

    cli_mask = getattr(args, "subtitle_mask", None)
    mask_ropts: Dict[str, Any] = {}
    mask_explicit_keys: List[str] = []
    if cli_mask is not None:
        mask_ropts["subtitle_mask_enabled"] = bool(cli_mask)
        mask_explicit_keys.append("subtitle_mask_enabled")
    if getattr(args, "subtitle_mask_y", None) is not None:
        mask_ropts["subtitle_mask_y"] = float(args.subtitle_mask_y)
    if getattr(args, "subtitle_mask_height", None) is not None:
        mask_ropts["subtitle_mask_height"] = float(args.subtitle_mask_height)
    if getattr(args, "subtitle_mask_blur", None) is not None:
        mask_ropts["subtitle_mask_blur"] = int(args.subtitle_mask_blur)
    if getattr(args, "subtitle_mask_all", None) is not None:
        mask_ropts["subtitle_mask_all"] = bool(args.subtitle_mask_all)
        mask_explicit_keys.append("subtitle_mask_all")
    if mask_ropts:
        existing = _safe_merge_series_profile(
            existing,
            mask_ropts,
            explicit_bool_keys=mask_explicit_keys,
            episode_label=getattr(args, "episode", "") or "",
        )

    kv = _parse_kv_options(args.set_kv)
    for k, v in kv.items():
        if k.startswith("render_options."):
            existing.setdefault("render_options", {})[k.split(".", 1)[1]] = v
        else:
            existing[k] = v

    if getattr(args, "episode", ""):
        existing["updated_by_episode"] = args.episode

    prof_path.parent.mkdir(parents=True, exist_ok=True)
    prof_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    _emit({"status": "ok", "path": str(prof_path), "profile": existing})


def _render_phase_b_handoff_markdown(state: Dict[str, Any], state_path: Path) -> str:
    work_dir = state.get("work_dir") or str(state_path.parent)
    videos = state.get("videos") or []
    videos_str = ", ".join(str(v) for v in videos) if videos else "<video_path>"

    vn_path_str = str(state.get("visual_notes") or "").strip()
    vn_cand = Path(vn_path_str).expanduser() if vn_path_str else (Path(work_dir) / "visual_notes.md")
    vn_hardcoded = _parse_hardcoded_subtitles_from_vf(vn_cand)

    profile_info = ""
    hardcoded_note = ""
    sp_path = state.get("series_profile") or ""
    ropts: Dict[str, Any] = {}
    if sp_path and Path(sp_path).exists():
        try:
            pdata = json.loads(Path(sp_path).read_text(encoding="utf-8"))
            ropts = pdata.get("render_options") or {}
        except Exception:
            ropts = {}

    sp_mask_val = ropts.get("subtitle_mask_enabled", "unset")
    if vn_hardcoded is True:
        hardcoded_note = (
            "- **Hardcoded Subtitles Note**: `visual_notes.md` reports `Hardcoded Subtitles: yes` "
            "(默认不遮罩原字幕，仅在用户明确要求时传 `--subtitle-mask`)."
        )
    if ropts:
        profile_info = (
            f"- **Series Profile Defaults**: engine=`{ropts.get('tts_engine', 'auto')}`, "
            f"voice=`{ropts.get('voice_name', 'auto')}`, rate=`{ropts.get('voice_rate', 'auto')}`, "
            f"subtitle_mask=`{sp_mask_val}`, "
            f"quality=`{ropts.get('quality', '1080p')}`\n"
        )

    prompt_lines = [
        "请继续执行影视解说工作流 Phase B（Stage 4 剪辑匹配/视觉核验 + Stage 5 渲染与 QA）。",
        f"请直接读取状态文件：{state_path}",
        f"工作目录：{work_dir}",
        f"原片视频：{videos_str}",
        f"已确认文案：{state.get('narration_copy', '<narration_copy.txt>')}",
        f"合并字幕：{state.get('combined_subtitles', '<combined_subtitles.txt>')}",
        f"硬排除区间：{state.get('exclude_ranges', '无')}",
    ]
    if state.get("ost_ratio"):
        prompt_lines.append(f"原声比例目标：{state['ost_ratio']}")
    if state.get("quality"):
        prompt_lines.append(f"输出画质：{state['quality']}")
    if state.get("voice_summary"):
        prompt_lines.append(f"配音方案：{state['voice_summary']}")
    if state.get("render_notes"):
        prompt_lines.append(f"渲染备注：{state['render_notes']}")
    prompt_lines.append(
        f"优先使用沙箱内零审批工具 python3 {work_dir}/_worker_tools.py 执行纯文本/JSON 子命令，重型媒体命令统一使用裸前缀 film-narration <subcmd>。"
    )

    lines = [
        "# Phase B (Stage 4–5) Fresh-Session Handoff",
        "",
        "## Copy-Ready Startup Prompt",
        "```text",
        *prompt_lines,
        "```",
        "",
        "## Key Artifacts",
        f"- **Phase**: `{state.get('phase', 'phase_a_complete')}`",
        f"- **Run State**: `{state_path}`",
        f"- **Work Dir**: `{work_dir}`",
        f"- **Videos**: `{videos_str}`",
        f"- **Combined Subtitles**: `{state.get('combined_subtitles', '')}`",
        f"- **Plot Analysis**: `{state.get('plot_analysis', '')}`",
        f"- **Packaging**: `{state.get('packaging', '')}`",
        f"- **Narration Copy**: `{state.get('narration_copy', '')}`",
        f"- **Visual Notes**: `{state.get('visual_notes', '')}`",
        f"- **Scene Cuts**: `{state.get('scene_cuts', '')}`",
        f"- **Exclude Ranges**: `{state.get('exclude_ranges', '')}`",
        f"- **Series Profile**: `{sp_path}`",
    ]
    if state.get("ost_ratio"):
        lines.append(f"- **OST Ratio**: `{state['ost_ratio']}`")
    if state.get("quality"):
        lines.append(f"- **Quality**: `{state['quality']}`")
    if state.get("voice_summary"):
        lines.append(f"- **Voice Summary**: `{state['voice_summary']}`")
    if state.get("render_notes"):
        lines.append(f"- **Render Notes**: `{state['render_notes']}`")
    if profile_info:
        lines.append(profile_info.rstrip("\n"))
    if hardcoded_note:
        lines.append(hardcoded_note)
    return "\n".join(lines) + "\n"


def cmd_run_state(args: argparse.Namespace) -> None:
    """Persist or read Phase A (Stage 0-3) -> Phase B (Stage 4-5) dual-session handoff state (run_state.json)."""
    state_path = Path(args.path).expanduser().resolve()
    if args.action == "show":
        if not state_path.exists():
            _emit({"status": "ok", "path": str(state_path), "exists": False, "state": {}})
            return
        data = json.loads(state_path.read_text(encoding="utf-8"))
        handoff_p = Path(data.get("work_dir") or state_path.parent) / "phase_b_handoff.md"
        out: Dict[str, Any] = {"status": "ok", "path": str(state_path), "exists": True, "state": data}
        if handoff_p.exists():
            out["handoff_path"] = str(handoff_p)
        _emit(out)
        return

    state: Dict[str, Any] = {}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    if args.phase:
        state["phase"] = args.phase
    if args.work_dir:
        state["work_dir"] = str(Path(args.work_dir).expanduser().resolve())
    if args.video:
        state["videos"] = [str(Path(v).expanduser().resolve()) for v in args.video]
    if args.subtitles:
        state["combined_subtitles"] = str(Path(args.subtitles).expanduser().resolve())
    if args.plot_analysis:
        state["plot_analysis"] = str(Path(args.plot_analysis).expanduser().resolve())
    if getattr(args, "packaging", ""):
        state["packaging"] = str(Path(args.packaging).expanduser().resolve())
    if args.narration_copy:
        state["narration_copy"] = str(Path(args.narration_copy).expanduser().resolve())
    if args.visual_notes:
        state["visual_notes"] = str(Path(args.visual_notes).expanduser().resolve())
    if args.scene_cuts:
        state["scene_cuts"] = str(Path(args.scene_cuts).expanduser().resolve())
    if args.exclude_ranges:
        state["exclude_ranges"] = args.exclude_ranges
    if args.series_profile:
        state["series_profile"] = str(Path(args.series_profile).expanduser().resolve())
    if getattr(args, "ost_ratio", ""):
        state["ost_ratio"] = args.ost_ratio
    if getattr(args, "quality", ""):
        state["quality"] = args.quality
    if getattr(args, "render_notes", ""):
        state["render_notes"] = args.render_notes
    if getattr(args, "voice_summary", ""):
        state["voice_summary"] = args.voice_summary
    kv = _parse_kv_options(args.set_kv)
    state.update(kv)

    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    handoff_dir = Path(state.get("work_dir") or state_path.parent).expanduser().resolve()
    handoff_dir.mkdir(parents=True, exist_ok=True)
    handoff_path = handoff_dir / "phase_b_handoff.md"
    handoff_path.write_text(_render_phase_b_handoff_markdown(state, state_path), encoding="utf-8")
    worker_tools_path = _emit_worker_tools(handoff_dir)

    _emit(
        {
            "status": "ok",
            "path": str(state_path),
            "handoff_path": str(handoff_path),
            "worker_tools_path": worker_tools_path,
            "state": state,
        }
    )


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

    p_frames = sub.add_parser("extract-frames", help="Extract keyframe JPGs for multimodal verification or cover base frames")
    p_frames.add_argument("--video", required=True)
    p_frames.add_argument("--output-dir", required=True)
    p_frames.add_argument("--timestamps", default="", help="Comma-separated seconds or HH:MM:SS timestamps (e.g. 12.5,00:05:30,00:12:45)")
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
    p_sheets.add_argument("--compact", action="store_true", help="Emit concise stdout summary (full details saved to sheets_manifest.json)")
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
    p_verify.add_argument("--compact", action="store_true", help="Emit concise stdout summary (full details saved to verify_manifest.json)")
    p_verify.set_defaults(func=cmd_verify_frames)

    p_prep = sub.add_parser("prepare-subtitles", help="Merge one or more SRT/ASS/SSA files into multi-video format")
    p_prep.add_argument("--videos", nargs="*", default=[])
    p_prep.add_argument("--subtitles", nargs="+", required=True)
    p_prep.add_argument("--output", required=True)
    p_prep.add_argument("--keep-tags", action="store_true", help="Keep raw HTML/ASS tags instead of stripping them")
    p_prep.add_argument("--offset-seconds", type=float, default=0.0, help="Shift all SRT timestamps by offset seconds (e.g. -5.3)")
    p_prep.add_argument("--time-scale", type=float, default=1.0, help="Linearly scale all timestamps (e.g. 1.001 for 24fps->23.976fps drift)")
    p_prep.set_defaults(func=cmd_prepare_subtitles)

    p_srt_off = sub.add_parser("detect-srt-offset", help="Full-episode speech-band audio-vs-subtitle sync audit (constant offset, FPS drift scale, and mid-episode cut detection)")
    p_srt_off.add_argument("--video", required=True)
    p_srt_off.add_argument("--subtitles", required=True)
    p_srt_off.add_argument("--scan-seconds", type=float, default=0.0, help="Max seconds to scan (0 = full episode, default 0.0)")
    p_srt_off.add_argument("--max-offset", type=float, default=15.0, help="Max +/- offset search window in seconds (default 15.0)")
    p_srt_off.add_argument("--no-scale-check", action="store_true", help="Skip standard cinema/broadcast FPS linear drift checks")
    p_srt_off.add_argument("--no-cut-check", action="store_true", help="Skip 4-minute windowed mid-episode cut detection")
    p_srt_off.add_argument("--compact", action="store_true", help="Omit per-window breakdown from JSON output")
    p_srt_off.set_defaults(func=cmd_detect_srt_offset)

    p_asub = sub.add_parser("audit-subtitles", help="Batch-verify subtitle encoding, global offset, FPS linear drift (e.g. 1.001x), and mid-episode platform cuts across a folder or episode list")
    p_asub.add_argument("--dir", default="", help="Directory containing matching video + subtitle (.ass/.ssa/.srt) pairs")
    p_asub.add_argument("--videos", nargs="*", default=[])
    p_asub.add_argument("--subtitles", nargs="*", default=[])
    p_asub.add_argument("--scan-seconds", type=float, default=0.0, help="Max seconds per episode (0 = full episode, default 0.0)")
    p_asub.add_argument("--max-offset", type=float, default=15.0, help="Max +/- offset search window in seconds (default 15.0)")
    p_asub.add_argument("--max-workers", type=int, default=4, help="Parallel episodes to audit concurrently (default 4)")
    p_asub.add_argument("--compact", action="store_true", help="Omit per-window arrays from stdout JSON")
    p_asub.add_argument("--output", default="", help="Optional JSON report path")
    p_asub.set_defaults(func=cmd_audit_subtitles)

    p_csub = sub.add_parser("calibrate-subtitles", help="Batch-calibrate .ass/.ssa/.srt files (affine scale + offset + UTF-8 normalization + non-destructive backup + optional post-verify)")
    p_csub.add_argument("--dir", default="", help="Directory containing video + subtitle files")
    p_csub.add_argument("--videos", nargs="*", default=[])
    p_csub.add_argument("--subtitles", nargs="*", default=[])
    p_csub.add_argument("--auto", action="store_true", help="Auto-detect per-episode FPS drift/offset via audit-subtitles and calibrate safe episodes (skips mid-cut episodes unless --force)")
    p_csub.add_argument("--scale", type=float, default=None, help="Explicit time scale factor (e.g. 1.001 for 24fps->23.976fps)")
    p_csub.add_argument("--offset-seconds", type=float, default=None, help="Explicit constant offset in seconds")
    p_csub.add_argument("--backup-dir", default="", help="Backup directory for original subtitles (default: <subtitle_dir>/_sub_backup)")
    p_csub.add_argument("--no-backup", action="store_true", help="Do not create original subtitle backups")
    p_csub.add_argument("--from-backup", action="store_true", help="Read source subtitles from existing backup dir for idempotent re-calibration")
    p_csub.add_argument("--verify", action="store_true", help="Re-run speech-band sync audit after calibration to prove alignment")
    p_csub.add_argument("--force", action="store_true", help="Allow --auto calibration even when mid-episode cuts are suspected")
    p_csub.add_argument("--scan-seconds", type=float, default=0.0)
    p_csub.add_argument("--max-offset", type=float, default=15.0)
    p_csub.add_argument("--max-workers", type=int, default=4)
    p_csub.add_argument("--report", default="", help="Optional calibration JSON report output path")
    p_csub.set_defaults(func=cmd_calibrate_subtitles)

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
    p_val.add_argument("--narration-copy", default="", help="Optional reviewed narration copy text file to audit 100%% OST=0 text preservation")
    p_val.add_argument("--strict-copy", action="store_true", help="Fail validation if normalized OST=0 narration coverage falls outside 98%%-102%% of --narration-copy")
    p_val.add_argument("--exclude-ranges", default="", help="Optional comma-separated hard exclusion ranges (e.g. 00:00:00-00:00:08,00:49:19-00:51:51)")
    p_val.add_argument("--voice-rate", type=float, default=0.0, help="TTS voice rate for freeze-frame pacing validation (0 = auto from active voice profile or 1.2)")
    p_val.add_argument("--expected-cps", type=float, default=0.0, help="Override expected mean chars/sec for duration & trimmed OST estimation (0 = auto ~5.65@1.2x)")
    p_val.add_argument("--p10-safe-cps", type=float, default=0.0, help="Override slow-tail p10 safety floor chars/sec for freeze-frame error gating (0 = auto ~4.85@1.2x)")
    p_val.set_defaults(func=cmd_validate_script)

    p_scenes = sub.add_parser("detect-scenes", help="Detect visual scene-cut timestamps via FFmpeg for Stage 4A alignment")
    p_scenes.add_argument("--video", required=True)
    p_scenes.add_argument("--threshold", type=float, default=0.35, help="FFmpeg scene score threshold 0.05..0.95 (default 0.35)")
    p_scenes.add_argument("--min-gap", type=float, default=0.5, help="Minimum gap in seconds between reported cuts (default 0.5)")
    p_scenes.add_argument("--start", type=float, default=0.0)
    p_scenes.add_argument("--end", type=float, default=None)
    p_scenes.add_argument("--sample-fps", type=float, default=3.0, help="Frame sampling FPS for fast scene detection (0 = native FPS, default 3.0)")
    p_scenes.add_argument("--scene-workers", type=int, default=0, help="Parallel chunk workers for scene detection (0 = auto)")
    p_scenes.add_argument("--output", default="", help="Optional output path (.txt or .json)")
    p_scenes.add_argument("--compact", action="store_true", help="Emit concise stdout summary without full cuts list")
    p_scenes.set_defaults(func=cmd_detect_scenes)

    p_split = sub.add_parser("split-episode", help="Partition subtitles, copy, and optional scene cuts into 2 or 4 shards for Stage 4A")
    p_split.add_argument("--subtitles", required=True)
    p_split.add_argument("--midpoint", default="", help="Optional midpoint timestamp (seconds or HH:MM:SS) for 2-way split")
    p_split.add_argument("--cut-points", default="", help="Optional comma-separated cut timestamps for N-way split")
    p_split.add_argument("--shards", type=int, default=0, help="Number of shards (0 = auto: 4 when copy > 3000 chars, else 2)")
    p_split.add_argument("--output-dir", required=True)
    p_split.add_argument("--copy", default="", help="Optional narration_copy.txt path to partition cleanly")
    p_split.add_argument("--copy-split-line", type=int, default=0, help="Optional 1-based line number where copy_part2 starts (2-shard)")
    p_split.add_argument("--copy-split-lines", default="", help="Optional comma-separated 1-based line numbers for N-shard copy splits")
    p_split.add_argument("--scene-cuts", default="", help="Optional scene_cuts.txt/.json path to slice per shard")
    p_split.add_argument("--plot-analysis", default="", help="Optional plot_analysis.md path to boost semantic anchor-aligned cut points")
    p_split.add_argument("--packaging", default="", help="Optional packaging.md or packaging_plan.json path to auto-generate shards/hook_brief.md for sm-part-1")
    p_split.add_argument("--read-buffer", type=float, default=45.0, help="Read-only subtitle context buffer in seconds on each side of shard write_range (default 45.0)")
    p_split.add_argument("--apply-offset", type=float, default=None, help="Shift all subtitle timestamps by offset seconds and write combined_subtitles_calibrated.txt before splitting")
    p_split.add_argument("--apply-scale", type=float, default=None, help="Scale all subtitle timestamps (e.g. 1.001 for 24fps->23.976fps drift) and write combined_subtitles_calibrated.txt before splitting")
    p_split.add_argument("--ignore-offset-check", action="store_true", help="Bypass unapplied calibration_report.json / stage1_prep_manifest.json offset/scale gate")
    p_split.set_defaults(func=cmd_split_episode)

    p_merge = sub.add_parser("merge-scripts", help="Merge sharded script JSONs, renumber _id/OST=1, validate, and optionally extract+slice verify sheets")
    p_merge.add_argument("--inputs", nargs="+", required=True)
    p_merge.add_argument("--output", required=True)
    p_merge.add_argument("--subtitles", default="")
    p_merge.add_argument("--videos", nargs="*", default=[])
    p_merge.add_argument("--narration-copy", default="")
    p_merge.add_argument("--strict-copy", action="store_true")
    p_merge.add_argument("--exclude-ranges", default="")
    p_merge.add_argument("--voice-rate", type=float, default=0.0)
    p_merge.add_argument("--expected-cps", type=float, default=0.0, help="Override expected mean chars/sec for validation (0 = auto)")
    p_merge.add_argument("--p10-safe-cps", type=float, default=0.0, help="Override slow-tail p10 safety floor chars/sec for freeze-frame validation (0 = auto)")
    p_merge.add_argument("--validated-output", default="")
    p_merge.add_argument("--verify-output-dir", default="", help="Optional dir to run verify-frames immediately when validation passes")
    p_merge.add_argument("--slice-output-dir", default="", help="Optional dir to run slice-verify immediately after --verify-output-dir")
    p_merge.add_argument("--max-sheets-per-shard", type=int, default=6)
    p_merge.add_argument("--max-workers", type=int, default=6, help="Elastic max concurrent visual verification workers (default 6)")
    p_merge.add_argument("--soft-max-sheets", type=int, default=8, help="Elastic soft sheet ceiling per worker to fit in 1 batch (default 8)")
    p_merge.set_defaults(func=cmd_merge_scripts)

    p_slice = sub.add_parser("slice-verify", help="Partition verify-frames sheets and clip JSON into balanced worker shards")
    p_slice.add_argument("--script", required=True)
    p_slice.add_argument("--sheets-dir", required=True)
    p_slice.add_argument("--output-dir", required=True)
    p_slice.add_argument("--max-sheets-per-shard", type=int, default=6)
    p_slice.add_argument("--max-workers", type=int, default=6, help="Elastic max concurrent visual verification workers (default 6)")
    p_slice.add_argument("--soft-max-sheets", type=int, default=8, help="Elastic soft sheet ceiling per worker to fit in 1 batch (default 8)")
    p_slice.add_argument("--clips-per-sheet", type=int, default=6)
    p_slice.add_argument("--allow-partial", action="store_true", help="Allow verify_manifest.json to cover a subset of script clips")
    p_slice.set_defaults(func=cmd_slice_verify)

    p_brecheck = sub.add_parser("batch-recheck-sheets", help="Extract multiple mismatch micro-window contact sheets in one CLI call")
    p_brecheck.add_argument("--video", required=True)
    p_brecheck.add_argument("--windows-json", required=True)
    p_brecheck.add_argument("--output-dir", required=True)
    p_brecheck.add_argument("--subtitles", default="")
    p_brecheck.add_argument("--script", default="", help="Optional script_validated.json to also emit window_context.json (locked neighbors + free gaps)")
    p_brecheck.add_argument("--scene-cuts", default="", help="Optional scene_cuts.txt/.json for window_context.json")
    p_brecheck.add_argument("--exclude-ranges", default="", help="Optional hard exclusion ranges for free_gaps calculation")
    p_brecheck.add_argument("--cols", type=int, default=2)
    p_brecheck.add_argument("--rows", type=int, default=6)
    p_brecheck.add_argument("--tile-width", type=int, default=640)
    p_brecheck.add_argument("--format", choices=["jpg", "png"], default="jpg")
    p_brecheck.add_argument("--jpeg-quality", type=int, default=4)
    p_brecheck.add_argument("--compact", action="store_true")
    p_brecheck.set_defaults(func=cmd_batch_recheck_sheets)

    p_plan_rc = sub.add_parser("plan-recheck", help="Auto-cluster Stage 4C mismatches with adaptive 0.5/0.75/1.5s intervals, locked neighbors, free gaps, and worker shards")
    p_plan_rc.add_argument("--script", required=True)
    p_plan_rc.add_argument("--video", required=True)
    p_plan_rc.add_argument("--output-dir", required=True)
    p_plan_rc.add_argument("--clip-ids", default="", help="Comma-separated mismatched clip _ids")
    p_plan_rc.add_argument("--vf-report", default="", help="Optional visual_verification.md to auto-extract Mismatched IDs")
    p_plan_rc.add_argument("--scene-cuts", default="", help="Optional scene_cuts.txt/.json for adaptive interval & cut anchors")
    p_plan_rc.add_argument("--subtitles", default="")
    p_plan_rc.add_argument("--exclude-ranges", default="")
    p_plan_rc.add_argument("--pad", type=float, default=15.0, help="Seconds of padding before/after each mismatched cluster (default 15.0)")
    p_plan_rc.add_argument("--merge-gap", type=float, default=20.0, help="Cluster mismatched clips within this gap in seconds (default 20.0)")
    p_plan_rc.add_argument("--max-sheets-per-shard", type=int, default=7, help="Max contact sheets per vf-fix shard (capped at <=7, default 7)")
    p_plan_rc.add_argument("--max-workers", type=int, default=6, help="Max vf-fix worker shards per wave via LPT bin-packing (0 = unlimited, default 6)")
    p_plan_rc.add_argument("--custom-window", action="append", default=[], help="Override search window for a clip ID: <id>:<start>-<end> (repeatable, supports HH:MM:SS or seconds)")
    p_plan_rc.add_argument("--voice-rate", type=float, default=0.0, help="TTS voice rate for adjustable_neighbors slack calculation")
    p_plan_rc.add_argument("--expected-cps", type=float, default=0.0, help="Override expected mean chars/sec for recommended_duration_sec (0 = auto)")
    p_plan_rc.add_argument("--p10-safe-cps", type=float, default=0.0, help="Override slow-tail p10 safety floor chars/sec for min_duration_sec (0 = auto)")
    p_plan_rc.add_argument("--extract", action="store_true", help="Immediately extract contact sheets for all planned windows")
    p_plan_rc.add_argument("--cols", type=int, default=2)
    p_plan_rc.add_argument("--rows", type=int, default=6)
    p_plan_rc.add_argument("--tile-width", type=int, default=640)
    p_plan_rc.add_argument("--format", choices=["jpg", "png"], default="jpg")
    p_plan_rc.add_argument("--jpeg-quality", type=int, default=4)
    p_plan_rc.add_argument("--compact", action="store_true")
    p_plan_rc.set_defaults(func=cmd_plan_recheck)

    p_patch = sub.add_parser("apply-patches", help="Apply structured Stage 4C visual-fix JSON patches, emit id_remap.json, re-validate, and re-extract modified clips")
    p_patch.add_argument("--script", required=True)
    p_patch.add_argument("--patches", nargs="+", required=True)
    p_patch.add_argument("--output", required=True)
    p_patch.add_argument("--subtitles", default="")
    p_patch.add_argument("--videos", nargs="*", default=[])
    p_patch.add_argument("--narration-copy", default="")
    p_patch.add_argument("--strict-copy", action="store_true")
    p_patch.add_argument("--exclude-ranges", default="")
    p_patch.add_argument("--voice-rate", type=float, default=0.0)
    p_patch.add_argument("--expected-cps", type=float, default=0.0, help="Override expected mean chars/sec for validation (0 = auto)")
    p_patch.add_argument("--p10-safe-cps", type=float, default=0.0, help="Override slow-tail p10 safety floor chars/sec for freeze-frame validation (0 = auto)")
    p_patch.add_argument("--validated-output", default="")
    p_patch.add_argument("--verify-output-dir", default="")
    p_patch.add_argument("--compact", action="store_true")
    p_patch.set_defaults(func=cmd_apply_patches)

    p_asm_vf = sub.add_parser("assemble-vf-report", help="Merge vf_part_*.md and vf_recheck_*.md into visual_verification.md (supports --id-map for replace_with splits)")
    p_asm_vf.add_argument("--parts", nargs="*", default=[])
    p_asm_vf.add_argument("--prev-report", default="", help="Optional prior visual_verification.md baseline report")
    p_asm_vf.add_argument("--id-map", default="", help="Optional id_remap.json emitted by apply-patches to remap unchanged base rows across replace_with splits")
    p_asm_vf.add_argument("--recheck", nargs="*", default=[])
    p_asm_vf.add_argument("--script", default="", help="Optional script_validated.json to verify full clip coverage")
    p_asm_vf.add_argument("--exclude-ranges", default="")
    p_asm_vf.add_argument("--output", required=True)
    p_asm_vf.set_defaults(func=cmd_assemble_vf_report)

    p_asm_vn = sub.add_parser("assemble-visual-notes", help="Merge visual_notes_part_*.md into visual_notes.md with unified hardcoded-subtitle merging")
    p_asm_vn.add_argument("--parts", nargs="+", required=True)
    p_asm_vn.add_argument("--output", required=True)
    p_asm_vn.add_argument("--exclude-ranges", default="")
    p_asm_vn.add_argument("--compact", action="store_true")
    p_asm_vn.set_defaults(func=cmd_assemble_visual_notes)

    p_audit = sub.add_parser("audit-copy", help="Deterministic Stage 3 Pre-Checkpoint 2 audit for narration copy")
    p_audit.add_argument("--copy", required=True)
    p_audit.add_argument("--subtitles", default="", help="Optional combined_subtitles.txt to cross-check proper noun frequency")
    p_audit.add_argument("--target-chars", type=int, default=0, help="Optional target non-whitespace char count")
    p_audit.add_argument("--tolerance", type=float, default=0.07, help="Target char count tolerance fraction (default 0.07)")
    p_audit.add_argument("--forbid", nargs="+", default=[], help="Forbidden spoiler/timeline-error phrases (comma or space separated)")
    p_audit.add_argument("--require", nargs="+", default=[], help="Required keywords from user notes/annotations (comma or space separated)")
    p_audit.add_argument("--terms", nargs="+", default=[], help="Proper nouns to count in copy and subtitles (comma or space separated)")
    p_audit.add_argument("--packaging", default="", help="Optional Stage 2.5 packaging.md to score opening-hook alignment")
    p_audit.add_argument("--title", default="", help="Optional selected video title to score opening-hook alignment")
    p_audit.add_argument("--thumb", default="", help="Optional selected thumbnail short text to score opening-hook alignment")
    p_audit.add_argument("--drama-name", default="", help="Optional drama name excluded from title-vs-hook token alignment")
    p_audit.set_defaults(func=cmd_audit_copy)

    p_lpkg = sub.add_parser("lint-packaging", help="Deterministic Stage 2.5 Title + Thumbnail + Opening Hook linter")
    p_lpkg.add_argument("--packaging-file", default="", help="Optional packaging.md path to batch-lint all candidates and selected row")
    p_lpkg.add_argument("--title", default="", help="Single candidate title to lint")
    p_lpkg.add_argument("--thumb", default="", help="Optional paired thumbnail short text (4-10 chars recommended)")
    p_lpkg.add_argument("--platform", default="", help="Target platform: bilibili (default), youtube, douyin, xiaohongshu")
    p_lpkg.add_argument("--drama-name", default="", help="Official drama/movie title for SEO presence check")
    p_lpkg.add_argument("--spoiler-forbid", nargs="+", default=[], help="keep_secret spoiler phrases forbidden in title/thumb (comma or space separated)")
    p_lpkg.add_argument("--hook", default="", help="Optional inline opening hook text to score (0-100)")
    p_lpkg.add_argument("--copy", default="", help="Optional narration_copy.txt path to score opening hook alignment")
    p_lpkg.add_argument("--compact", action="store_true", help="Emit concise summary without full candidate breakdown")
    p_lpkg.set_defaults(func=cmd_lint_packaging)

    p_cimg = sub.add_parser("compress-images", help="Batch-compress PNG/JPG reference/annotation images to compact <=1280px JPEGs via pure FFmpeg")
    p_cimg.add_argument("--input-dir", required=True)
    p_cimg.add_argument("--output-dir", required=True)
    p_cimg.add_argument("--max-width", type=int, default=1280)
    p_cimg.add_argument("--quality", type=int, default=4)
    p_cimg.add_argument("--skip-existing", action="store_true")
    p_cimg.add_argument("--compact", action="store_true")
    p_cimg.set_defaults(func=cmd_compress_images)

    p_s1 = sub.add_parser("stage1-prep", help="One-shot parallel Stage 1 prep: optional raw-subtitles combine, probe, fast scene cuts, boundary/overview sheets, image compression & _worker_tools.py")
    p_s1.add_argument("--video", required=True)
    p_s1.add_argument("--output-dir", required=True)
    p_s1.add_argument("--subtitles", default="")
    p_s1.add_argument("--raw-subtitles", nargs="*", default=[], help="Optional raw .srt/.ass/.ssa files to combine into <output-dir>/combined_subtitles.txt in the same CLI call")
    p_s1.add_argument("--offset-seconds", type=float, default=0.0, help="Explicit SRT timestamp shift in seconds (e.g. -5.3)")
    p_s1.add_argument("--time-scale", type=float, default=1.0, help="Explicit subtitle timestamp scale factor (e.g. 1.001 for 24fps->23.976fps drift)")
    p_s1.add_argument("--auto-align-srt", action="store_true", help="Automatically apply detected FPS scale / offset to combined_subtitles.txt when safe (skips if mid-episode cut detected)")
    p_s1.add_argument("--scene-threshold", type=float, default=0.35)
    p_s1.add_argument("--scene-min-gap", type=float, default=0.5)
    p_s1.add_argument("--sample-fps", type=float, default=3.0, help="Frame sampling FPS for fast scene detection (0 = native FPS, default 3.0)")
    p_s1.add_argument("--scene-workers", type=int, default=0, help="Parallel chunk workers for scene detection (0 = auto balanced)")
    p_s1.add_argument("--boundary-step", type=float, default=4.0)
    p_s1.add_argument("--boundary-fine-pad", type=float, default=3.0)
    p_s1.add_argument("--overview-interval", type=float, default=0.0, help="Optional overview contact-sheet interval in seconds (e.g. 25)")
    p_s1.add_argument("--annotate-dir", default="", help="Optional raw annotation screenshots dir to compress")
    p_s1.add_argument("--actors-dir", default="", help="Optional actor collage images dir to compress")
    p_s1.add_argument("--shared-actors-cache", default="", help="Optional series-level shared actor JPEG cache dir (reused across episodes)")
    p_s1.set_defaults(func=cmd_stage1_prep)

    p_wt = sub.add_parser("emit-worker-tools", help="Emit zero-dependency _worker_tools.py into <work_dir> for sandboxed worker checks")
    p_wt.add_argument("--output-dir", required=True)
    p_wt.set_defaults(func=cmd_emit_worker_tools)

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
        p.add_argument("--subtitle-mask", dest="subtitle_mask", action="store_true", default=None, help="Explicitly enable bottom subtitle mask (default: OFF unless explicitly requested)")
        p.add_argument("--no-subtitle-mask", dest="subtitle_mask", action="store_false", help="Explicitly disable bottom subtitle mask (default: OFF)")
        p.add_argument("--allow-no-subtitle-mask", action="store_true", help="Legacy compatibility flag (subtitle mask is OFF by default unless --subtitle-mask is explicitly passed)")
        p.add_argument("--subtitle-mask-y", type=float, default=None, help="Normalized Y ratio (0..1) or pixel Y for bottom subtitle mask")
        p.add_argument("--subtitle-mask-height", type=float, default=None, help="Normalized height ratio (0..1) or pixel height for bottom subtitle mask")
        p.add_argument("--subtitle-mask-blur", type=int, default=None, help="Gaussian/box blur strength for bottom subtitle mask (when supported by renderer)")
        p.add_argument("--subtitle-mask-all", dest="subtitle_mask_all", action="store_true", default=None, help="Explicitly apply subtitle mask across all clips including OST=1 (default: OFF)")
        p.add_argument("--no-subtitle-mask-all", dest="subtitle_mask_all", action="store_false", help="Explicitly disable subtitle mask on OST=1 clips (default: OFF)")
        p.add_argument("--visual-verification", default="", help="Optional path to visual_verification.md (informational hardcoded-subtitle notice only; never auto-enables mask)")
        p.add_argument("--series-profile", default="", help="Optional existing series_profile.json to inherit confirmed defaults (never auto-enables subtitle_mask)")
        p.add_argument("--episode-label", default="", help="Optional episode identifier recorded as updated_by_episode in series_profile.json")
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
        p.add_argument(
            "--tts-cache-dir",
            default="",
            help="Persistent content-addressed sha256 TTS cache dir (pass 'auto' for shared <series_dir>/.tts_cache)",
        )
        p.add_argument(
            "--dry-run",
            action="store_true",
            help="Resolve voice, mask gate, predicted OST ratio, and TTS cache coverage without running FFmpeg or TTS synthesis",
        )
        p.add_argument(
            "--qa-output-dir",
            default="",
            help="Optional directory to auto-extract Stage 5 post-render QA contact sheets right after render",
        )
        p.add_argument("--qa-sample-count", type=int, default=12, help="Number of representative QA frames to sample (default 12)")
        p.add_argument("--tts-workers", type=int, default=8, help="Concurrent TTS synthesis workers (default 8)")
        p.add_argument("--clip-workers", type=int, default=0, help="Concurrent FFmpeg clip render workers (0 = auto up to 8)")
        p.add_argument(
            "--single-pass",
            action="store_true",
            help="Explicitly request single-pass per-clip subtitle burn-in (now default when no BGM is used)",
        )
        p.add_argument(
            "--two-pass",
            action="store_true",
            help="Force two-pass render (preserves merged_raw.mp4 before burning global ASS subtitles)",
        )
        p.add_argument(
            "--save-series-profile",
            default="",
            help="Optional <drama>_series_profile.json path to save/update immediately after render",
        )
        p.add_argument("--compact", action="store_true", help="Emit concise stdout summary without full clips array")
        if needs_draft:
            p.add_argument("--draft-dir", required=True)
            p.add_argument("--draft-name", default="")
        p.set_defaults(func=handler)

    p_s5qa = sub.add_parser(
        "stage5-qa",
        help="One-shot Stage 5 post-render audit: probe streams, verify sync, and extract representative QA contact sheets",
    )
    p_s5qa.add_argument("--video", required=True)
    p_s5qa.add_argument("--output-dir", required=True)
    p_s5qa.add_argument("--subtitles", default="", help="Optional rendered narration.srt path")
    p_s5qa.add_argument("--manifest", default="", help="Optional render_manifest.json path (auto-discovers render_build/ or render_*/)")
    p_s5qa.add_argument("--sample-count", type=int, default=12)
    p_s5qa.add_argument("--cols", type=int, default=2)
    p_s5qa.add_argument("--rows", type=int, default=3)
    p_s5qa.add_argument("--tile-width", type=int, default=640)
    p_s5qa.add_argument("--format", choices=["jpg", "png"], default="jpg")
    p_s5qa.add_argument("--jpeg-quality", type=int, default=4)
    p_s5qa.set_defaults(func=cmd_stage5_qa)

    p_sprof = sub.add_parser("series-profile", help="Show or save series-level defaults (series_profile.json) for multi-episode reuse")
    p_sprof.add_argument("action", choices=["show", "save"])
    p_sprof.add_argument("--path", required=True, help="Path to <drama>_series_profile.json")
    p_sprof.add_argument("--from-manifest", default="", help="Import render_options & summary from a prior render_manifest.json")
    p_sprof.add_argument("--subtitle-mask", dest="subtitle_mask", action="store_true", default=None, help="Explicitly set render_options.subtitle_mask_enabled=true (opt-in only)")
    p_sprof.add_argument("--no-subtitle-mask", dest="subtitle_mask", action="store_false", help="Explicitly set render_options.subtitle_mask_enabled=false")
    p_sprof.add_argument("--subtitle-mask-y", type=float, default=None, help="Set render_options.subtitle_mask_y")
    p_sprof.add_argument("--subtitle-mask-height", type=float, default=None, help="Set render_options.subtitle_mask_height")
    p_sprof.add_argument("--subtitle-mask-blur", type=int, default=None, help="Set render_options.subtitle_mask_blur")
    p_sprof.add_argument("--subtitle-mask-all", dest="subtitle_mask_all", action="store_true", default=None, help="Explicitly set render_options.subtitle_mask_all=true")
    p_sprof.add_argument("--no-subtitle-mask-all", dest="subtitle_mask_all", action="store_false", help="Explicitly set render_options.subtitle_mask_all=false")
    p_sprof.add_argument("--episode", default="", help="Episode identifier recorded as updated_by_episode")
    p_sprof.add_argument("--set", dest="set_kv", action="append", default=[], help="Set key=value (supports render_options.key=val)")
    p_sprof.set_defaults(func=cmd_series_profile)

    p_rstate = sub.add_parser("run-state", help="Save or show run_state.json for Phase A (Stage 0-3) -> Phase B (Stage 4-5) dual-session handoff")
    p_rstate.add_argument("action", choices=["show", "save"])
    p_rstate.add_argument("--path", required=True, help="Path to <work_dir>/run_state.json")
    p_rstate.add_argument("--phase", default="", help="Current phase label (e.g. phase_a_complete, phase_b_complete)")
    p_rstate.add_argument("--work-dir", default="")
    p_rstate.add_argument("--video", action="append", default=[])
    p_rstate.add_argument("--subtitles", default="")
    p_rstate.add_argument("--plot-analysis", default="")
    p_rstate.add_argument("--packaging", default="")
    p_rstate.add_argument("--narration-copy", default="")
    p_rstate.add_argument("--visual-notes", default="")
    p_rstate.add_argument("--scene-cuts", default="")
    p_rstate.add_argument("--exclude-ranges", default="")
    p_rstate.add_argument("--series-profile", default="")
    p_rstate.add_argument("--ost-ratio", default="", help="Target OST ratio note (e.g. 25-35%%)")
    p_rstate.add_argument("--quality", default="", help="Target output quality (e.g. 1080p, 720p)")
    p_rstate.add_argument("--render-notes", default="", help="Custom render instructions/notes for Phase B")
    p_rstate.add_argument("--voice-summary", default="", help="Confirmed TTS voice/rate summary for Phase B")
    p_rstate.add_argument("--set", dest="set_kv", action="append", default=[], help="Extra key=value metadata")
    p_rstate.set_defaults(func=cmd_run_state)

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
