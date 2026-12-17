#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Stage 1 prep, media inspection, subtitle calibration/transcription, and worker runtime staging."""

from __future__ import annotations

import argparse
import inspect
import json
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .common import (
    CLI_VERSION,
    emit_json,
    extract_script_items,
    parse_time_arg_to_seconds,
    resolve_override,
    resolve_video_map,
    safe_parse_per_video_float_map,
    split_path_list_safe,
    stage_worker_runtime_for_dir,
    transform_combined_subtitles_per_video,
)


def _emit_worker_tools(out_dir: Path) -> str:
    """Stage `<out_dir>/.narratoai/wt.pyz` + `<out_dir>/_workers/*.md` and return wt.pyz path."""
    res = stage_worker_runtime_for_dir(out_dir)
    return str(res.get("wt_pyz_path") or "")


def _read_worker_tools_version(path: Path) -> str:
    if not path.exists():
        return ""
    if path.suffix == ".pyz":
        return CLI_VERSION
    try:
        head = path.read_text(encoding="utf-8", errors="ignore")[:2000]
        m = re.search(r'_WORKER_TOOLS_VERSION\s*=\s*["\']([^"\']+)["\']', head)
        return m.group(1).strip() if m else CLI_VERSION
    except Exception:
        return ""


def cmd_emit_worker_tools(args: argparse.Namespace) -> None:
    compact = bool(getattr(args, "compact", True))
    out_dir = Path(args.output_dir).expanduser().resolve()
    res = stage_worker_runtime_for_dir(out_dir)
    emit_json(
        {
            "status": "ok",
            "version": CLI_VERSION,
            "worker_tools_path": res["wt_pyz_path"],
            **res,
        },
        compact=compact,
    )


def cmd_probe(args: argparse.Namespace) -> None:
    from media_engine import probe_video

    compact = bool(getattr(args, "compact", True))
    videos = [probe_video(v) for v in args.videos]
    emit_json({"status": "ok", "count": len(videos), "videos": videos}, compact=compact)


def cmd_extract_frames(args: argparse.Namespace) -> None:
    from media_engine import extract_frames

    compact = bool(getattr(args, "compact", True))
    timestamps = (
        [parse_time_arg_to_seconds(t.strip()) for t in args.timestamps.split(",") if t.strip()]
        if args.timestamps
        else None
    )
    frames = extract_frames(args.video, args.output_dir, timestamps=timestamps, count=args.count)
    emit_json(
        {"status": "ok", "video": str(Path(args.video).expanduser().resolve()), "frames": frames},
        compact=compact,
    )


def cmd_extract_sheets(args: argparse.Namespace) -> None:
    from media_engine import extract_contact_sheets

    compact = bool(getattr(args, "compact", True))
    timestamps = (
        [parse_time_arg_to_seconds(t.strip()) for t in args.timestamps.split(",") if t.strip()]
        if args.timestamps
        else None
    )
    start_sec = parse_time_arg_to_seconds(args.start) if args.start is not None else 0.0
    end_sec = parse_time_arg_to_seconds(args.end) if args.end is not None else None
    sheets = extract_contact_sheets(
        args.video,
        args.output_dir,
        timestamps=timestamps,
        interval_seconds=args.interval,
        start_seconds=start_sec,
        end_seconds=end_sec,
        cols=args.cols,
        rows=args.rows,
        subtitles_path=args.subtitles,
        tile_width=args.tile_width,
        image_format=args.format,
        jpeg_quality=args.jpeg_quality,
        video_id=int(getattr(args, "video_id", 1) or 1),
    )
    out_dir = Path(args.output_dir).expanduser().resolve()
    manifest_path = out_dir / "sheets_manifest.json"
    manifest_payload = {
        "video": str(Path(args.video).expanduser().resolve()),
        "sheet_count": len(sheets),
        "sheets": sheets,
    }
    manifest_path.write_text(json.dumps(manifest_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if compact:
        emit_json(
            {
                "status": "ok",
                "video": manifest_payload["video"],
                "output_dir": str(out_dir),
                "manifest_path": str(manifest_path),
                "sheet_count": len(sheets),
                "sheet_paths": [s["sheet_path"] for s in sheets],
            },
            compact=True,
        )
        return
    emit_json({"status": "ok", "manifest_path": str(manifest_path), **manifest_payload}, compact=False)


def cmd_verify_frames(args: argparse.Namespace) -> None:
    from media_engine import extract_script_verification_sheets

    compact = bool(getattr(args, "compact", True))
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        emit_json({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1, compact=compact)
    script_items = extract_script_items(json.loads(script_path.read_text(encoding="utf-8")))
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
    if compact:
        emit_json(
            {
                "status": "ok",
                "script": str(script_path),
                "output_dir": str(out_dir),
                "manifest_path": str(manifest_path),
                "clip_count": result.get("clip_count", 0),
                "sheet_count": result.get("sheet_count", 0),
                "sheet_paths": [s["sheet_path"] for s in result.get("sheets", [])],
            },
            compact=True,
        )
        return
    emit_json({"status": "ok", "script": str(script_path), "manifest_path": str(manifest_path), **result}, compact=False)


def cmd_prepare_subtitles(args: argparse.Namespace) -> None:
    from subtitle_engine import combine_subtitles

    compact = bool(getattr(args, "compact", True))
    video_paths = [str(Path(v).expanduser().resolve()) for v in split_path_list_safe(args.videos or [])]
    subtitle_paths = [str(Path(s).expanduser().resolve()) for s in split_path_list_safe(args.subtitles or [])]
    off_scalar, off_map = safe_parse_per_video_float_map(getattr(args, "offset_seconds", None), default_scalar=0.0)
    sc_scalar, sc_map = safe_parse_per_video_float_map(getattr(args, "time_scale", None), default_scalar=1.0)
    combined = combine_subtitles(
        subtitle_paths,
        video_paths,
        strip_tags=not bool(getattr(args, "keep_tags", False)),
        offset_seconds=off_scalar if not off_map else 0.0,
        time_scale=sc_scalar if not sc_map else 1.0,
    )
    if off_map or sc_map:
        combined = transform_combined_subtitles_per_video(
            combined,
            default_offset=off_scalar,
            offset_map=off_map,
            default_scale=sc_scalar,
            scale_map=sc_map,
        )
    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(combined, encoding="utf-8")
    emit_json(
        {
            "status": "ok",
            "output": str(out_path),
            "subtitle_count": len(subtitle_paths),
            "char_count": len(combined),
            "offset_seconds": {str(k): round(v, 3) for k, v in off_map.items()} if off_map else round(off_scalar, 3),
            "time_scale": {str(k): round(v, 6) for k, v in sc_map.items()} if sc_map else round(sc_scalar, 6),
        },
        compact=compact,
    )


def cmd_detect_srt_offset(args: argparse.Namespace) -> None:
    from media_engine import detect_srt_audio_offset

    compact = bool(getattr(args, "compact", True))
    res = detect_srt_audio_offset(
        args.video,
        args.subtitles,
        scan_seconds=float(args.scan_seconds),
        max_offset_seconds=float(args.max_offset),
        check_scale=not bool(getattr(args, "no_scale_check", False)),
        check_mid_cuts=not bool(getattr(args, "no_cut_check", False)),
    )
    if compact and "windows" in res:
        res = {k: v for k, v in res.items() if k != "windows"}
    emit_json(res, compact=compact)


def _resolve_video_sub_pairs(args: argparse.Namespace) -> List[Tuple[Path, Path]]:
    from media_engine import discover_video_subtitle_pairs
    from subtitle_engine import pair_subtitles_to_videos

    compact = bool(getattr(args, "compact", True))
    dir_arg = getattr(args, "dir", "") or ""
    vids = split_path_list_safe(getattr(args, "videos", None) or [])
    subs = split_path_list_safe(getattr(args, "subtitles", None) or [])
    if dir_arg:
        pairs = discover_video_subtitle_pairs(dir_arg)
        if not pairs:
            emit_json({"status": "error", "message": f"No matched (video, subtitle) pairs found in: {dir_arg}"}, exit_code=1, compact=compact)
        return pairs
    if not vids or not subs or len(vids) != len(subs):
        emit_json(
            {"status": "error", "message": "Provide either --dir <folder> or equal-length --videos and --subtitles lists."},
            exit_code=1,
            compact=compact,
        )
    v_paths = [Path(v).expanduser().resolve() for v in vids]
    s_paths = [Path(s).expanduser().resolve() for s in subs]
    if len(v_paths) > 1:
        paired_map = pair_subtitles_to_videos(v_paths, s_paths)
        if all(paired_map.get(str(vp)) is not None for vp in v_paths):
            return [(vp, Path(paired_map[str(vp)])) for vp in v_paths]  # type: ignore[arg-type]
    return list(zip(v_paths, s_paths))


def cmd_audit_subtitles(args: argparse.Namespace) -> None:
    from media_engine import audit_subtitle_sync_batch

    compact = bool(getattr(args, "compact", True))
    pairs = _resolve_video_sub_pairs(args)
    res = audit_subtitle_sync_batch(
        pairs,
        scan_seconds=float(getattr(args, "scan_seconds", 0.0) or 0.0),
        max_offset_seconds=float(getattr(args, "max_offset", 15.0) or 15.0),
        max_workers=int(getattr(args, "max_workers", 4) or 4),
        compact=compact,
    )
    out_arg = getattr(args, "output", "") or ""
    if out_arg:
        out_p = Path(out_arg).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        res["report_path"] = str(out_p)
    emit_json(res, compact=compact)


def cmd_calibrate_subtitles(args: argparse.Namespace) -> None:
    audit_subtitle_sync_batch = resolve_override("media_engine", "audit_subtitle_sync_batch")
    calibrate_subtitles_piecewise = resolve_override("media_engine", "calibrate_subtitles_piecewise")
    discover_video_subtitle_pairs = resolve_override("media_engine", "discover_video_subtitle_pairs")
    from subtitle_engine import calibrate_subtitle_file, pair_subtitles_to_videos

    compact = bool(getattr(args, "compact", True))
    dir_arg = getattr(args, "dir", "") or ""
    # H3: safe path expansion + smart multi-episode video<->subtitle pairing
    vids = split_path_list_safe(getattr(args, "videos", None) or [])
    subs = split_path_list_safe(getattr(args, "subtitles", None) or [])
    auto_mode = bool(getattr(args, "auto", False))
    verify_after = bool(getattr(args, "verify", False))
    force_mid_cut = bool(getattr(args, "force", False))
    piecewise_mode = bool(getattr(args, "piecewise", False))
    piecewise_on_cut = bool(getattr(args, "piecewise_on_cut", False))
    backend = str(getattr(args, "backend", "auto") or "auto").lower()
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
        elif not auto_mode and not verify_after and not piecewise_mode:
            root = Path(dir_arg).expanduser().resolve()
            found_subs = sorted(
                (p for p in root.iterdir() if p.is_file() and p.suffix.lower() in {".ass", ".ssa", ".srt"}),
                key=lambda p: p.name.lower(),
            )
            pairs = [(None, s) for s in found_subs]
    elif subs:
        s_paths = [Path(s).expanduser().resolve() for s in subs]
        if vids and len(vids) == len(s_paths):
            v_paths = [Path(v).expanduser().resolve() for v in vids]
            if len(v_paths) > 1:
                paired_map = pair_subtitles_to_videos(v_paths, s_paths)
                if all(paired_map.get(str(vp)) is not None for vp in v_paths):
                    pairs = [(vp, Path(paired_map[str(vp)])) for vp in v_paths]  # type: ignore[arg-type]
                else:
                    pairs = list(zip(v_paths, s_paths))
            else:
                pairs = list(zip(v_paths, s_paths))
        else:
            pairs = [(None, s) for s in s_paths]

    if not pairs:
        emit_json({"status": "error", "message": "No subtitle files found to calibrate. Pass --dir or --subtitles."}, exit_code=1, compact=compact)

    if (auto_mode or verify_after or piecewise_mode or piecewise_on_cut) and any(v is None for v, _ in pairs):
        emit_json(
            {"status": "error", "message": "--auto, --piecewise, --piecewise-on-cut, and --verify require matched video files."},
            exit_code=1,
            compact=compact,
        )

    def _call_audit_batch(batch_pairs: List[Tuple[Path, Path]], *, compact_flag: bool = True) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {
            "scan_seconds": float(getattr(args, "scan_seconds", 0.0) or 0.0),
            "max_offset_seconds": float(getattr(args, "max_offset", 15.0) or 15.0),
            "max_workers": max_workers,
            "compact": compact_flag,
        }
        try:
            if "backend" in inspect.signature(audit_subtitle_sync_batch).parameters:
                kwargs["backend"] = backend
        except Exception:
            pass
        return audit_subtitle_sync_batch(batch_pairs, **kwargs)

    pre_audit_map: Dict[str, Dict[str, Any]] = {}
    if auto_mode or piecewise_mode or piecewise_on_cut:
        audit_pairs: List[Tuple[Path, Path]] = []
        audit_sp_to_orig_key: Dict[str, str] = {}
        for vp, sp in pairs:
            if vp is None:
                continue
            bdir_pre: Optional[Path] = None
            if not no_backup:
                bdir_pre = Path(backup_dir_arg).expanduser().resolve() if backup_dir_arg else (sp.parent / "_sub_backup")
            audit_sp = (
                (bdir_pre / sp.name).resolve()
                if (from_backup and bdir_pre is not None and (bdir_pre / sp.name).exists())
                else sp.resolve()
            )
            audit_pairs.append((vp, audit_sp))
            audit_sp_to_orig_key[str(audit_sp)] = str(sp.resolve())
        audit_res = _call_audit_batch(audit_pairs, compact_flag=not (piecewise_mode or piecewise_on_cut))
        for item in audit_res.get("items", []):
            item_sub = str(Path(item["subtitles"]).resolve())
            orig_key = audit_sp_to_orig_key.get(item_sub, item_sub)
            pre_audit_map[orig_key] = item

    def _run_piecewise_item(vp: Path, sp: Path, key: str, pre: Optional[Dict[str, Any]], bdir: Optional[Path]) -> None:
        if bdir is not None:
            bdir.mkdir(parents=True, exist_ok=True)
            bk_file = bdir / sp.name
            if not bk_file.exists():
                shutil.copy2(sp, bk_file)
        src_sp = (bdir / sp.name) if (from_backup and bdir is not None and (bdir / sp.name).exists()) else sp
        try:
            pw_kwargs: Dict[str, Any] = {
                "output_path": str(sp),
                "window_reports": ((pre or {}).get("windows") or None),
                "backend": backend,
            }
            if pre is not None:
                if pre.get("recommended_scale") is not None:
                    pw_kwargs["base_scale"] = float(pre["recommended_scale"])
                if pre.get("recommended_offset_seconds") is not None:
                    pw_kwargs["base_offset_seconds"] = float(pre["recommended_offset_seconds"])
            pw_res = calibrate_subtitles_piecewise(str(src_sp), str(vp), **pw_kwargs)
            pw_res.setdefault("status", "ok")
            pw_res.setdefault("path", key)
            pw_res["mode"] = "piecewise"
            pw_res["backend"] = backend
            calibrated_items.append(pw_res)
        except Exception as exc:
            skipped_items.append({"subtitles": key, "reason": "piecewise_calibration_failed", "detail": str(exc)})

    calibrated_items: List[Dict[str, Any]] = []
    skipped_items: List[Dict[str, Any]] = []

    for vp, sp in pairs:
        key = str(sp.resolve())
        pre = pre_audit_map.get(key)
        bdir: Optional[Path] = None
        if not no_backup:
            bdir = Path(backup_dir_arg).expanduser().resolve() if backup_dir_arg else (sp.parent / "_sub_backup")

        if piecewise_mode and vp is not None:
            _run_piecewise_item(vp, sp, key, pre, bdir)
            continue

        if auto_mode:
            if pre is None or pre.get("status") == "error":
                skipped_items.append({"subtitles": key, "reason": "pre_audit_failed", "detail": pre})
                continue
            has_cut = bool(pre.get("has_mid_cut"))
            unsafe = pre.get("auto_align_safe") is False
            if (has_cut or unsafe) and not force_mid_cut:
                if piecewise_on_cut and vp is not None:
                    _run_piecewise_item(vp, sp, key, pre, bdir)
                    continue
                skipped_items.append(
                    {
                        "subtitles": key,
                        "reason": pre.get("auto_align_unsafe_reason")
                        or pre.get("auto_align_blocked_reason")
                        or ("mid_episode_cut_detected" if has_cut else "auto_align_unsafe"),
                        "suspected_cuts": pre.get("suspected_cuts", []),
                        "hint": "Manual/piecewise alignment required (pass --piecewise, --piecewise-on-cut, or --force).",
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

        cal_res = calibrate_subtitle_file(sp, scale=sc, offset_seconds=off, backup_dir=bdir, from_backup=from_backup)
        if pre is not None:
            cal_res["drift_type"] = pre.get("drift_type", "none")
            cal_res["pre_drift_seconds_at_end"] = pre.get("drift_seconds_at_end", 0.0)
        calibrated_items.append(cal_res)

    post_verify: Optional[Dict[str, Any]] = None
    if verify_after:
        verify_pairs = [(v, s) for v, s in pairs if v is not None]
        post_verify = _call_audit_batch(verify_pairs, compact_flag=True)

    payload: Dict[str, Any] = {
        "status": "ok",
        "mode": "piecewise" if piecewise_mode else ("auto" if auto_mode else "explicit"),
        "backend": backend,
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
    emit_json(payload, compact=compact)


def _parse_srt_to_asr_segments(srt_path: Path) -> List[Dict[str, Any]]:
    from subtitle_engine import read_subtitle_text

    raw = read_subtitle_text(srt_path)
    ts_re = re.compile(r"(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,\.]\d{3})")
    segments: List[Dict[str, Any]] = []
    for block in re.split(r"\n\s*\n", raw.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        ts_idx = next((i for i, ln in enumerate(lines) if ts_re.search(ln)), -1)
        if ts_idx < 0:
            continue
        m = ts_re.search(lines[ts_idx])
        if not m:
            continue
        s_sec = parse_time_arg_to_seconds(m.group(1))
        e_sec = parse_time_arg_to_seconds(m.group(2))
        text = " ".join(lines[ts_idx + 1 :]).strip()
        if text:
            segments.append({"start": s_sec, "end": e_sec, "text": text})
    return segments


def cmd_transcribe(args: argparse.Namespace) -> None:
    from subtitle_engine import (
        align_bilingual_subtitles_with_asr,
        pair_subtitles_to_videos,
        parse_bilingual_ass_cues,
        transcribe_video,
    )
    from voice_profile import load_mimo_speech_from_env

    compact = bool(getattr(args, "compact", True))
    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    backend = args.backend.lower()

    mimo_asr = load_mimo_speech_from_env()["asr_options"] if backend == "mimo" else {}
    api_url = args.api_url or mimo_asr.get("api_url", "")
    api_key = args.api_key or mimo_asr.get("api_key", "")
    model = args.model or mimo_asr.get("model", "mimo-v2.5-asr")
    language = args.language or mimo_asr.get("language", "zh")

    video_paths: List[Path] = []
    generated: List[str] = []
    for video in args.videos:
        video_path = Path(video).expanduser().resolve()
        video_paths.append(video_path)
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

    payload: Dict[str, Any] = {"status": "ok", "backend": backend, "subtitles": generated}

    # User Decision #2: optional DP alignment against 1 or multiple bilingual ASS files
    raw_align = getattr(args, "align_ass", None)
    if isinstance(raw_align, str):
        align_entries = split_path_list_safe([raw_align]) if raw_align.strip() else []
    elif raw_align:
        align_entries = split_path_list_safe(raw_align)
    else:
        align_entries = []

    if align_entries:
        ass_paths = [Path(p).expanduser().resolve() for p in align_entries]
        missing_ass = [str(p) for p in ass_paths if not p.exists()]
        if missing_ass:
            emit_json(
                {"status": "error", "message": f"ASS file not found for --align-ass: {', '.join(missing_ass)}"},
                exit_code=1,
                compact=compact,
            )
            return
        if not generated:
            emit_json(
                {"status": "error", "message": "No ASR SRT generated to align against --align-ass"},
                exit_code=1,
                compact=compact,
            )
            return
        if len(generated) > 1 and len(ass_paths) == 1:
            emit_json(
                {
                    "status": "error",
                    "message": f"Provide one --align-ass per video; got 1 ASS for {len(generated)} videos",
                },
                exit_code=1,
                compact=compact,
            )
            return
        if len(ass_paths) != len(generated):
            emit_json(
                {
                    "status": "error",
                    "message": f"Count mismatch between --videos ({len(generated)}) and --align-ass ({len(ass_paths)}): provide one ASS file per video.",
                },
                exit_code=1,
                compact=compact,
            )
            return

        if len(ass_paths) == 1 and len(generated) == 1:
            align_pairs: List[Tuple[Path, Path]] = [(Path(generated[0]), ass_paths[0])]
        else:
            paired_map = pair_subtitles_to_videos(video_paths, ass_paths)
            matched_ass = [paired_map.get(str(vp)) for vp in video_paths]
            if all(m is not None for m in matched_ass) and len({str(Path(m).resolve()) for m in matched_ass if m is not None}) == len(video_paths):
                align_pairs = [
                    (Path(gen_srt), Path(m).resolve())
                    for gen_srt, m in zip(generated, matched_ass)
                    if m is not None
                ]
            else:
                align_pairs = [(Path(gen_srt), ap) for gen_srt, ap in zip(generated, ass_paths)]

        align_out_arg = str(getattr(args, "align_output", "") or "").strip()
        align_out_dir = out_dir
        if len(align_pairs) > 1:
            if align_out_arg and align_out_arg.lower().endswith(".srt"):
                emit_json(
                    {
                        "status": "error",
                        "message": "For multi-video --align-ass, pass a directory to --align-output",
                    },
                    exit_code=1,
                    compact=compact,
                )
                return
            if align_out_arg:
                align_out_dir = Path(align_out_arg).expanduser().resolve()

        align_lang = language or "en"
        alignment_summaries: List[Dict[str, Any]] = []
        for gen_srt, ass_path in align_pairs:
            ass_cues = parse_bilingual_ass_cues(ass_path)
            asr_segments = _parse_srt_to_asr_segments(gen_srt)
            align_res = align_bilingual_subtitles_with_asr(ass_cues, asr_segments, language=align_lang)
            if len(align_pairs) == 1:
                align_out = (
                    Path(align_out_arg).expanduser().resolve()
                    if align_out_arg
                    else (out_dir / f"{ass_path.stem}_aligned.srt")
                )
            else:
                align_out = align_out_dir / f"{ass_path.stem}_aligned.srt"
            if align_res.get("srt_text"):
                align_out.parent.mkdir(parents=True, exist_ok=True)
                align_out.write_text(str(align_res["srt_text"]), encoding="utf-8")
            align_summary = {k: v for k, v in align_res.items() if k not in {"aligned_cues", "srt_text"}}
            align_summary["ass_path"] = str(ass_path)
            align_summary["asr_srt_path"] = str(gen_srt)
            align_summary["aligned_srt_path"] = str(align_out) if align_res.get("srt_text") else ""
            alignment_summaries.append(align_summary)

        payload["alignments"] = alignment_summaries
        if len(alignment_summaries) == 1:
            payload["alignment"] = alignment_summaries[0]
        else:
            payload["alignment"] = {
                "passed": all(bool(a.get("passed", False)) for a in alignment_summaries),
                "count": len(alignment_summaries),
                "items": alignment_summaries,
            }
        if not all(bool(a.get("passed", False)) for a in alignment_summaries):
            emit_json(payload, exit_code=1, compact=compact)
            return

    emit_json(payload, compact=compact)


def cmd_detect_scenes(args: argparse.Namespace) -> None:
    from media_engine import detect_scene_cuts

    compact = bool(getattr(args, "compact", True))
    start_sec = parse_time_arg_to_seconds(args.start) if args.start is not None else 0.0
    end_sec = parse_time_arg_to_seconds(args.end) if args.end is not None else None
    raw_sfps = getattr(args, "sample_fps", None)
    eff_sample_fps = 3.0 if raw_sfps is None else max(0.0, float(raw_sfps))
    res = detect_scene_cuts(
        args.video,
        threshold=args.threshold,
        min_gap_seconds=args.min_gap,
        start_seconds=start_sec,
        end_seconds=end_sec,
        sample_fps=eff_sample_fps,
        max_workers=int(getattr(args, "scene_workers", 0) or 0),
    )
    out_path = ""
    if args.output:
        p = Path(args.output).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.suffix.lower() == ".json":
            p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            lines = [
                f"# Scene cuts for {Path(res['video']).name} (threshold={res['threshold']}, min_gap={res['min_gap_seconds']}s, total={res['cut_count']})"
            ]
            for c in res["cuts"]:
                lines.append(f"{c['hms']} ({c['seconds']:.2f}s)")
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        out_path = str(p)
    if compact:
        emit_json(
            {
                "status": "ok",
                "video": res.get("video", ""),
                "duration_seconds": res.get("duration_seconds", 0.0),
                "cut_count": res.get("cut_count", 0),
                "sample_fps": res.get("sample_fps", eff_sample_fps),
                "output": out_path,
            },
            compact=True,
        )
        return
    emit_json({"status": "ok", "output": out_path, **res}, compact=False)


def cmd_compress_images(args: argparse.Namespace) -> None:
    from media_engine import compress_images_dir

    compact = bool(getattr(args, "compact", True))
    res = compress_images_dir(
        args.input_dir,
        args.output_dir,
        max_width=args.max_width,
        jpeg_quality=args.quality,
        skip_existing=bool(getattr(args, "skip_existing", False)),
    )
    if compact:
        emit_json(
            {
                "status": "ok",
                "output_dir": res["output_dir"],
                "count": res["count"],
                "reused_count": res["reused_count"],
                "files": res["files"],
            },
            compact=True,
        )
        return
    emit_json({"status": "ok", **res}, compact=False)


def _compose_3x3_contact_sheets(
    image_paths: Sequence[str],
    out_dir: Path,
    *,
    prefix: str = "annotate_sheet",
    tile_width: int = 640,
    tile_height: int = 360,
    jpeg_quality: int = 4,
) -> List[str]:
    imgs = [str(Path(p).expanduser().resolve()) for p in image_paths if Path(p).expanduser().exists()]
    if len(imgs) <= 8:
        return imgs
    out_dir.mkdir(parents=True, exist_ok=True)
    sheet_paths: List[str] = []
    batch_size = 9
    for b_idx in range(0, len(imgs), batch_size):
        batch = imgs[b_idx : b_idx + batch_size]
        sheet_num = (b_idx // batch_size) + 1
        out_sheet = out_dir / f"{prefix}_{sheet_num:02d}.jpg"
        n = len(batch)
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
        for p in batch:
            cmd.extend(["-i", p])
        filter_parts: List[str] = []
        layout_parts: List[str] = []
        for idx in range(n):
            r, c = divmod(idx, 3)
            filter_parts.append(
                f"[{idx}:v]scale={tile_width}:{tile_height}:force_original_aspect_ratio=decrease,"
                f"pad={tile_width}:{tile_height}:(ow-iw)/2:(oh-ih)/2:black[t{idx}]"
            )
            layout_parts.append(f"{c * tile_width}_{r * tile_height}")
        inputs_concat = "".join(f"[t{i}]" for i in range(n))
        fc = (
            f"{filter_parts[0]};[t0]null[out]"
            if n == 1
            else ";".join(filter_parts)
            + f";{inputs_concat}xstack=inputs={n}:layout={'|'.join(layout_parts)}:fill=black[out]"
        )
        cmd.extend(["-filter_complex", fc, "-map", "[out]", "-frames:v", "1", "-q:v", str(jpeg_quality), str(out_sheet)])
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode == 0 and out_sheet.exists() and out_sheet.stat().st_size > 0:
            sheet_paths.append(str(out_sheet))
        else:
            sheet_paths.extend(batch)
    return sheet_paths


def _partition_overview_shards(sheet_paths: Sequence[str], max_per_shard: int = 6) -> List[Dict[str, Any]]:
    sheets = list(sheet_paths)
    if not sheets:
        return []
    cap = max(1, int(max_per_shard))
    num_shards = (len(sheets) + cap - 1) // cap
    base_sz = len(sheets) // num_shards
    rem = len(sheets) % num_shards
    shards: List[Dict[str, Any]] = []
    cursor = 0
    for idx in range(1, num_shards + 1):
        cnt = base_sz + (1 if idx <= rem else 0)
        chunk = sheets[cursor : cursor + cnt]
        cursor += cnt
        shards.append({"shard_id": idx, "sheet_count": len(chunk), "sheets": chunk})
    return shards


def cmd_stage1_prep(args: argparse.Namespace) -> None:
    """One-shot parallel Stage 1 prep with C1/C1b/C1c multi-ep calibration safety and zipapp runtime staging."""
    build_broll_catalog = resolve_override("media_engine", "build_broll_catalog")
    compress_images_dir = resolve_override("media_engine", "compress_images_dir")
    detect_scene_cuts = resolve_override("media_engine", "detect_scene_cuts")
    detect_srt_audio_offset = resolve_override("media_engine", "detect_srt_audio_offset")
    extract_boundary_prep_sheets = resolve_override("media_engine", "extract_boundary_prep_sheets")
    extract_contact_sheets = resolve_override("media_engine", "extract_contact_sheets")
    probe_video = resolve_override("media_engine", "probe_video")
    from narration_core.episode_splitter import parse_subtitle_blocks_with_video, transform_srt_timestamps
    from subtitle_engine import combine_subtitles, pair_subtitles_to_videos, read_subtitle_text
    from .recheck import _parse_subtitle_spans_by_vid

    compact = bool(getattr(args, "compact", True))
    t_total_start = time.monotonic()
    timings: Dict[str, float] = {}
    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    video_map = resolve_video_map(getattr(args, "video", "") or "", getattr(args, "videos", None))
    if not video_map:
        emit_json({"status": "error", "message": "Provide --video or --videos for stage1-prep"}, exit_code=1, compact=compact)
    video_paths = [video_map[k] for k in sorted(video_map.keys())]
    video_path = video_paths[0]

    subtitles_path = args.subtitles or ""
    raw_subs = split_path_list_safe(getattr(args, "raw_subtitles", None) or [])
    off_scalar, off_map = safe_parse_per_video_float_map(getattr(args, "offset_seconds", None), default_scalar=0.0)
    sc_scalar, sc_map = safe_parse_per_video_float_map(getattr(args, "time_scale", None), default_scalar=1.0)
    has_explicit_transform = (
        abs(off_scalar) > 1e-6
        or abs(sc_scalar - 1.0) > 1e-7
        or any(abs(v) > 1e-6 for v in off_map.values())
        or any(abs(v - 1.0) > 1e-7 for v in sc_map.values())
    )
    paired_raw_subs_by_vid: Dict[int, str] = {}
    if raw_subs and not subtitles_path:
        t0 = time.monotonic()
        sub_paths_raw = [str(Path(s).expanduser().resolve()) for s in raw_subs]
        if len(video_paths) > 1 and len(sub_paths_raw) == len(video_paths):
            paired_map = pair_subtitles_to_videos(video_paths, sub_paths_raw)
            ordered_subs: List[str] = []
            for idx_v, vp in enumerate(video_paths, start=1):
                matched = paired_map.get(str(Path(vp).expanduser().resolve())) or paired_map.get(vp)
                sub_chosen = str(matched) if matched is not None else sub_paths_raw[idx_v - 1]
                ordered_subs.append(sub_chosen)
                paired_raw_subs_by_vid[idx_v] = sub_chosen
            sub_paths = ordered_subs
        else:
            sub_paths = sub_paths_raw
            for idx_v, sp_i in enumerate(sub_paths, start=1):
                paired_raw_subs_by_vid[idx_v] = sp_i
        combined = combine_subtitles(
            sub_paths,
            video_paths,
            strip_tags=True,
            offset_seconds=off_scalar if not off_map else 0.0,
            time_scale=sc_scalar if not sc_map else 1.0,
        )
        if off_map or sc_map:
            combined = transform_combined_subtitles_per_video(
                combined,
                default_offset=off_scalar,
                offset_map=off_map,
                default_scale=sc_scalar,
                scale_map=sc_map,
            )
        comb_path = out_dir / "combined_subtitles.txt"
        comb_path.write_text(combined, encoding="utf-8")
        subtitles_path = str(comb_path)
        timings["prepare_subtitles"] = round(time.monotonic() - t0, 2)
    elif subtitles_path and has_explicit_transform:
        t0 = time.monotonic()
        sp = Path(subtitles_path).expanduser().resolve()
        if sp.exists():
            shifted = transform_combined_subtitles_per_video(
                read_subtitle_text(sp),
                default_offset=off_scalar,
                offset_map=off_map,
                default_scale=sc_scalar,
                scale_map=sc_map,
            )
            sp.write_text(shifted, encoding="utf-8")
        timings["shift_subtitles"] = round(time.monotonic() - t0, 2)

    # Default-on auto-align-srt (opt-out via --no-auto-align-srt)
    auto_align_enabled = bool(getattr(args, "auto_align_srt", True))
    srt_offset_estimate: Optional[Dict[str, Any]] = None
    auto_aligned_offset = 0.0
    auto_aligned_scale = 1.0
    all_episodes_cleanly_aligned = False
    any_mid_cut_detected = False

    if subtitles_path and Path(subtitles_path).expanduser().exists():
        t0 = time.monotonic()
        try:
            if len(video_paths) == 1:
                srt_offset_estimate = detect_srt_audio_offset(video_path, subtitles_path)
                any_mid_cut_detected = bool(srt_offset_estimate.get("has_mid_cut"))
                if auto_align_enabled and not has_explicit_transform and srt_offset_estimate.get("needs_calibration"):
                    if not srt_offset_estimate.get("auto_align_safe", True) or any_mid_cut_detected:
                        srt_offset_estimate["auto_applied"] = False
                        srt_offset_estimate["auto_align_blocked_reason"] = (
                            srt_offset_estimate.get("auto_align_unsafe_reason")
                            or srt_offset_estimate.get("auto_align_blocked_reason")
                            or "mid_episode_cut_detected"
                        )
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
                            all_episodes_cleanly_aligned = True
                        else:
                            srt_offset_estimate["auto_applied"] = False
            else:
                # Multi-episode: parallelize detect_srt_audio_offset via ThreadPoolExecutor
                raw_comb = read_subtitle_text(Path(subtitles_path).expanduser().resolve())
                _, _, comb_blocks = parse_subtitle_blocks_with_video(raw_comb)
                tmp_sub_dir = out_dir / "_tmp_ep_subs"
                ep_inputs: List[Tuple[int, str, str]] = []
                for vid_idx, vp in enumerate(video_paths, start=1):
                    ep_sub_path = paired_raw_subs_by_vid.get(vid_idx, "")
                    if not ep_sub_path or not Path(ep_sub_path).exists():
                        ep_blocks = [b_txt for b_vid, _, b_txt in comb_blocks if b_vid == vid_idx]
                        if not ep_blocks:
                            ep_inputs.append((vid_idx, vp, ""))
                            continue
                        tmp_sub_dir.mkdir(parents=True, exist_ok=True)
                        tmp_ep_file = tmp_sub_dir / f"ep{vid_idx:02d}.srt"
                        tmp_ep_file.write_text("\n\n".join(ep_blocks) + "\n", encoding="utf-8")
                        ep_sub_path = str(tmp_ep_file)
                    ep_inputs.append((vid_idx, vp, ep_sub_path))

                def _detect_one(item: Tuple[int, str, str]) -> Tuple[int, Dict[str, Any]]:
                    vid_idx, vp, ep_sub_path = item
                    if not ep_sub_path:
                        return vid_idx, {"status": "skipped", "needs_calibration": False, "video_id": vid_idx, "auto_applied": False}
                    est_v = detect_srt_audio_offset(vp, ep_sub_path)
                    est_v["video_id"] = vid_idx
                    return vid_idx, est_v

                per_vid_est: Dict[int, Dict[str, Any]] = {}
                with ThreadPoolExecutor(max_workers=min(4, len(ep_inputs))) as det_pool:
                    for vid_idx, est_v in det_pool.map(_detect_one, ep_inputs):
                        per_vid_est[vid_idx] = est_v

                if tmp_sub_dir.exists():
                    shutil.rmtree(tmp_sub_dir, ignore_errors=True)

                auto_off_map: Dict[int, float] = {}
                auto_sc_map: Dict[int, float] = {}
                for vid_idx in sorted(per_vid_est.keys()):
                    est_v = per_vid_est[vid_idx]
                    est_v["auto_applied"] = False
                    if auto_align_enabled and not has_explicit_transform and est_v.get("needs_calibration"):
                        if not est_v.get("auto_align_safe", True) or bool(est_v.get("has_mid_cut")):
                            est_v["auto_applied"] = False
                            est_v["auto_align_blocked_reason"] = (
                                est_v.get("auto_align_unsafe_reason")
                                or est_v.get("auto_align_blocked_reason")
                                or "mid_episode_cut_detected"
                            )
                        else:
                            rec_off = float(est_v.get("recommended_offset_seconds") or 0.0)
                            rec_scale = float(est_v.get("recommended_scale") or 1.0)
                            apply_sc = rec_scale if abs(rec_scale - 1.0) > 0.0004 else 1.0
                            apply_off = rec_off if abs(rec_off) >= 0.8 else 0.0
                            if abs(apply_sc - 1.0) > 0.0004 or abs(apply_off) >= 0.8:
                                auto_off_map[vid_idx] = apply_off
                                auto_sc_map[vid_idx] = apply_sc
                                est_v["auto_applied"] = True

                if auto_off_map or auto_sc_map:
                    sp = Path(subtitles_path).expanduser().resolve()
                    sp.write_text(
                        transform_combined_subtitles_per_video(
                            read_subtitle_text(sp),
                            default_offset=0.0,
                            offset_map=auto_off_map,
                            default_scale=1.0,
                            scale_map=auto_sc_map,
                        ),
                        encoding="utf-8",
                    )
                    auto_aligned_offset = auto_off_map.get(1, 0.0)
                    auto_aligned_scale = auto_sc_map.get(1, 1.0)

                # C1/C1b/C1c: top-level auto_applied is True ONLY when EVERY needs_calibration episode succeeded AND zero have has_mid_cut
                needed_eps = [v for v in per_vid_est.values() if v.get("needs_calibration")]
                any_mid_cut_detected = any(bool(v.get("has_mid_cut")) for v in per_vid_est.values())
                all_needed_succeeded = bool(needed_eps) and all(bool(v.get("auto_applied")) for v in needed_eps)
                all_episodes_cleanly_aligned = bool(
                    (auto_off_map or auto_sc_map) and all_needed_succeeded and not any_mid_cut_detected
                )

                first_est = dict(per_vid_est.get(1) or {})
                first_est["by_video"] = {str(k): v for k, v in sorted(per_vid_est.items())}
                first_est["needs_calibration"] = any(bool(v.get("needs_calibration")) for v in per_vid_est.values())
                first_est["has_mid_cut"] = any_mid_cut_detected
                first_est["auto_applied"] = all_episodes_cleanly_aligned
                srt_offset_estimate = first_est
        except Exception as exc:
            srt_offset_estimate = {"status": "error", "message": str(exc), "needs_calibration": False}
        timings["detect_srt_offset"] = round(time.monotonic() - t0, 2)

    runtime_info = stage_worker_runtime_for_dir(out_dir)
    worker_tools_path = str(runtime_info.get("wt_pyz_path") or "")

    t0 = time.monotonic()
    videos_meta = [probe_video(vp) for vp in video_paths]
    meta = videos_meta[0]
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

    def _run_scenes_and_boundaries() -> Tuple[Dict[str, Any], Dict[int, List[float]], Path, Dict[str, Any], float, float]:
        ts0 = time.monotonic()
        scene_cuts_by_vid: Dict[int, List[float]] = {}
        sc_primary: Optional[Dict[str, Any]] = None
        all_sc_lines: List[str] = []
        for vid_idx, vp in enumerate(video_paths, start=1):
            sc = detect_scene_cuts(
                vp,
                threshold=args.scene_threshold,
                min_gap_seconds=args.scene_min_gap,
                sample_fps=eff_sample_fps,
                max_workers=eff_scene_workers,
            )
            if sc_primary is None:
                sc_primary = sc
            scene_cuts_by_vid[vid_idx] = [float(c["seconds"]) for c in sc["cuts"]]
            all_sc_lines.append(
                f"# Scene cuts for video {vid_idx}: {Path(sc['video']).name} (threshold={sc['threshold']}, min_gap={sc['min_gap_seconds']}s, total={sc['cut_count']})"
            )
            for c in sc["cuts"]:
                all_sc_lines.append(f"{c['hms']} ({c['seconds']:.2f}s)")
        t_sc = round(time.monotonic() - ts0, 2)
        sc_txt = out_dir / "scene_cuts.txt"
        sc_txt.write_text("\n".join(all_sc_lines) + "\n", encoding="utf-8")

        tb0 = time.monotonic()
        if len(video_paths) == 1:
            b_res = extract_boundary_prep_sheets(
                video_path,
                str(out_dir / "boundary_sheets"),
                subtitles_path=subtitles_path,
                scene_cuts_seconds=scene_cuts_by_vid.get(1, []),
                step_seconds=args.boundary_step,
                fine_pad_seconds=args.boundary_fine_pad,
                cols=2,
                rows=6,
                image_format="jpg",
                jpeg_quality=4,
                max_workers=boundary_workers,
                video_id=1,
            )
        else:
            b_by_vid: Dict[str, Dict[str, Any]] = {}
            all_b_sheets: List[str] = []
            b_primary: Optional[Dict[str, Any]] = None
            for vid_idx, vp in enumerate(video_paths, start=1):
                ep_bdir = out_dir / "boundary_sheets" / f"ep{vid_idx:02d}"
                ep_b = extract_boundary_prep_sheets(
                    vp,
                    str(ep_bdir),
                    subtitles_path=subtitles_path,
                    scene_cuts_seconds=scene_cuts_by_vid.get(vid_idx, []),
                    step_seconds=args.boundary_step,
                    fine_pad_seconds=args.boundary_fine_pad,
                    cols=2,
                    rows=6,
                    image_format="jpg",
                    jpeg_quality=4,
                    max_workers=boundary_workers,
                    video_id=vid_idx,
                )
                b_by_vid[str(vid_idx)] = ep_b
                if b_primary is None:
                    b_primary = dict(ep_b)
                for key_s in ("intro_sheets", "outro_sheets", "mid_op_sheets", "sheets"):
                    for sp_i in ep_b.get(key_s) or []:
                        p_str = sp_i.get("sheet_path") if isinstance(sp_i, dict) else str(sp_i)
                        if p_str and p_str not in all_b_sheets:
                            all_b_sheets.append(p_str)
            b_res = b_primary or {"output_dir": str(out_dir / "boundary_sheets")}
            b_res["output_dir"] = str(out_dir / "boundary_sheets")
            b_res["by_video"] = b_by_vid
            b_res["all_sheets"] = all_b_sheets
        t_b = round(time.monotonic() - tb0, 2)
        assert sc_primary is not None
        return sc_primary, scene_cuts_by_vid, sc_txt, b_res, t_sc, t_b

    def _run_overview() -> Tuple[Optional[Dict[str, Any]], float]:
        if not has_overview:
            return None, 0.0
        to0 = time.monotonic()
        all_ov_paths: List[str] = []
        for vid_idx, vp in enumerate(video_paths, start=1):
            sub_dir = (out_dir / "overview_sheets") if len(video_paths) == 1 else (out_dir / "overview_sheets" / f"ep{vid_idx:02d}")
            ov_sheets = extract_contact_sheets(
                vp,
                str(sub_dir),
                interval_seconds=args.overview_interval,
                cols=2,
                rows=6,
                subtitles_path=subtitles_path,
                image_format="jpg",
                jpeg_quality=4,
                max_workers=overview_workers,
                video_id=vid_idx,
            )
            all_ov_paths.extend(s["sheet_path"] for s in ov_sheets)
        ov_shards = _partition_overview_shards(all_ov_paths, max_per_shard=6)
        return (
            {
                "output_dir": str(out_dir / "overview_sheets"),
                "sheet_count": len(all_ov_paths),
                "sheets": all_ov_paths,
                "overview_shards": ov_shards,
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
            raw_files = list(a_res.get("files") or [])
            if len(raw_files) > 8:
                sheets_3x3 = _compose_3x3_contact_sheets(raw_files, out_dir / "annotate_sheets", prefix="annotate_sheet")
                a_res["raw_count"] = len(raw_files)
                a_res["raw_files"] = raw_files
                a_res["sheets"] = sheets_3x3
                a_res["files"] = sheets_3x3
                a_res["count"] = len(sheets_3x3)
                a_res["composed_3x3"] = True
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
        scenes, scene_cuts_by_vid, scene_cuts_txt, boundary_res, t_scenes, t_bounds = fut_sb.result()
        overview_res, t_overview = fut_ov.result()
        annotate_res, actors_res, t_images = fut_im.result()

    broll_catalog_path = ""
    broll_segment_count = 0
    try:
        sub_spans_ms = _parse_subtitle_spans_by_vid(subtitles_path)
        sub_entries_by_vid: Dict[int, List[Tuple[float, float]]] = {
            vid: [(s / 1000.0, e / 1000.0) for s, e in spans]
            for vid, spans in sub_spans_ms.items()
        }
        vid_durs_map = {idx: float(m.get("duration_seconds") or 0.0) for idx, m in enumerate(videos_meta, start=1)}
        broll_data = build_broll_catalog(
            video_paths,
            sub_entries_by_vid,
            scene_cuts_by_vid,
            min_duration_sec=3.0,
            video_durations_by_vid=vid_durs_map,
        )
        broll_p = out_dir / "broll_catalog.json"
        broll_p.write_text(json.dumps(broll_data, ensure_ascii=False, indent=2), encoding="utf-8")
        broll_catalog_path = str(broll_p)
        broll_segment_count = len(broll_data.get("segments") or [])
    except Exception:
        broll_catalog_path = ""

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
        "videos": videos_meta,
        "scene_cuts_path": str(scene_cuts_txt),
        "scene_cut_count": scenes["cut_count"],
        "scene_detect_hwaccel": scenes.get("hwaccel", "cpu"),
        "scene_detect_sample_fps": scenes.get("sample_fps", eff_sample_fps),
        "scene_detect_chunk_count": scenes.get("chunk_count", 1),
        "boundaries": boundary_res,
        "worker_tools_path": worker_tools_path,
        "wt_pyz_path": runtime_info.get("wt_pyz_path", ""),
        "workers_dir": runtime_info.get("workers_dir", ""),
        "timings_sec": timings,
    }
    if broll_catalog_path:
        payload["broll_catalog_path"] = broll_catalog_path
        payload["broll_segment_count"] = broll_segment_count
    if subtitles_path:
        payload["subtitles_path"] = subtitles_path
    if srt_offset_estimate is not None:
        payload["srt_offset_estimate"] = {k: v for k, v in srt_offset_estimate.items() if k != "windows"}

    explicit_offset = off_scalar if abs(off_scalar) > 1e-6 else off_map.get(1, 0.0)
    explicit_scale = sc_scalar if abs(sc_scalar - 1.0) > 1e-7 else sc_map.get(1, 1.0)
    final_applied_off = explicit_offset if abs(explicit_offset) > 1e-6 else auto_aligned_offset
    final_applied_scale = explicit_scale if abs(explicit_scale - 1.0) > 1e-7 else auto_aligned_scale
    if has_explicit_transform or all_episodes_cleanly_aligned:
        payload["applied_srt_offset_seconds"] = round(final_applied_off, 3)
        payload["applied_srt_scale"] = round(final_applied_scale, 6)
        payload["srt_offset_applied"] = True
    if all_episodes_cleanly_aligned:
        payload["auto_aligned_srt"] = True
    if overview_res is not None:
        payload["overview"] = overview_res
        payload["overview_shards"] = overview_res.get("overview_shards", [])
    if annotate_res is not None:
        payload["annotate_images"] = {
            "output_dir": annotate_res["output_dir"],
            "count": annotate_res["count"],
            "files": annotate_res["files"],
            "composed_3x3": bool(annotate_res.get("composed_3x3", False)),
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
    emit_json(payload, compact=compact)
