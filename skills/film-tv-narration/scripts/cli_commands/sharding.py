#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Single-source Tier-1 CLI wrappers delegating to `narration_core` plus CLI-only media/fusion extensions."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .common import (
    emit_json,
    extract_script_items,
    make_emitter,
    renumber_script_items,
    split_path_list_safe,
    stage_worker_runtime_for_dir,
)


# ---------------------------------------------------------------------------
# Backward-compatible helpers forwarding to narration_core
# ---------------------------------------------------------------------------

def _flatten_term_args(raw_terms: Optional[Sequence[str]]) -> List[str]:
    from narration_core.packaging import flatten_term_args

    return flatten_term_args(raw_terms)


def _resolve_validation_voice_rate(
    cli_voice_rate: float = 0.0,
    *,
    work_dir: Optional[Path] = None,
    series_profile_path: str = "",
) -> float:
    from narration_core.voice_reader import resolve_validation_voice_rate

    search_dirs = [work_dir, work_dir.parent] if work_dir is not None else ()
    return resolve_validation_voice_rate(
        cli_voice_rate,
        series_profile=series_profile_path,
        search_dirs=search_dirs,
    )


def _resolve_validation_cps_pair(
    voice_rate: float,
    *,
    expected_cps: float = 0.0,
    p10_safe_cps: float = 0.0,
    series_profile: str = "",
) -> Tuple[float, float]:
    from narration_core.voice_reader import resolve_validation_cps_pair

    return resolve_validation_cps_pair(
        voice_rate,
        expected_cps=expected_cps,
        p10_safe_cps=p10_safe_cps,
        series_profile=series_profile,
    )


def _compute_elastic_shard_count(
    total_sheets: int,
    max_sheets: int = 6,
    max_workers: int = 6,
    soft_max_sheets: int = 8,
) -> int:
    from narration_core.vf_parser import compute_elastic_shard_count

    return compute_elastic_shard_count(
        total_sheets,
        max_sheets=max_sheets,
        max_workers=max_workers,
        soft_max_sheets=soft_max_sheets,
    )


def _parse_vf_markdown_rows(text: str, *, source: str = "") -> Tuple[Dict[int, Dict[str, Any]], Optional[str]]:
    from narration_core.vf_parser import parse_vf_markdown_rows

    return parse_vf_markdown_rows(text, source=source)


def _parse_subtitle_header_and_blocks(raw_sub: str) -> Tuple[List[str], List[Tuple[int, str]]]:
    from narration_core.episode_splitter import parse_subtitle_blocks_with_video

    headers, _, blocks_with_vid = parse_subtitle_blocks_with_video(raw_sub)
    return headers, [(start_ms, b_txt) for _, start_ms, b_txt in blocks_with_vid]


def _detect_unapplied_subtitle_calibration(
    sub_path: Path,
    raw_sub: str,
    out_dir: Path,
) -> Optional[Dict[str, Any]]:
    """Delegate to narration_core with H7 sibling-episode calibration_report.json collision guard."""
    from narration_core.episode_splitter import detect_unapplied_subtitle_calibration

    # H7: Only pass out_dir as parent-search if out_dir is a nested shards/ dir (not a sibling episode dir)
    effective_out = out_dir
    if out_dir.resolve() != sub_path.parent.resolve() and out_dir.name.lower() not in {"shards", "shard", "split", "stage4a"}:
        effective_out = sub_path.parent
    return detect_unapplied_subtitle_calibration(sub_path, raw_sub, effective_out)


def _detect_unapplied_subtitle_offset(
    sub_path: Path,
    raw_sub: str,
    out_dir: Path,
) -> Optional[Tuple[float, Path]]:
    info = _detect_unapplied_subtitle_calibration(sub_path, raw_sub, out_dir)
    if info is None:
        return None
    return float(info.get("offset_seconds", 0.0)), Path(info["source_path"])


def _slice_verify_sheets(
    script_path: Optional[Path] = None,
    sheets_dir: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    *,
    script_items: Optional[List[Dict[str, Any]]] = None,
    script_path_str: str = "",
    out_dir: Optional[Path] = None,
    max_sheets_per_shard: int = 6,
    clips_per_sheet: int = 6,
    allow_partial: bool = False,
    max_workers: int = 6,
    soft_max_sheets: int = 8,
) -> Dict[str, Any]:
    from narration_core.vf_parser import cmd_slice_verify as _core_slice_verify

    eff_script = str(script_path) if script_path is not None else str(script_path_str)
    eff_out = output_dir if output_dir is not None else out_dir
    if eff_out is None or sheets_dir is None:
        raise ValueError("sheets_dir and output_dir/out_dir are required")

    captured: Dict[str, Any] = {}

    def _cap(payload: Dict[str, Any], exit_code: int = 0) -> None:
        captured["payload"] = payload
        captured["exit_code"] = exit_code

    ns = argparse.Namespace(
        script=eff_script,
        sheets_dir=str(sheets_dir),
        output_dir=str(eff_out),
        max_sheets_per_shard=max_sheets_per_shard,
        clips_per_sheet=clips_per_sheet,
        allow_partial=allow_partial,
        max_workers=max_workers,
        soft_max_sheets=soft_max_sheets,
        compact=False,
    )
    _core_slice_verify(ns, _cap)
    if captured.get("exit_code", 0) != 0:
        raise ValueError(captured.get("payload", {}).get("message", "slice-verify failed"))
    res = dict(captured.get("payload") or {})
    res.pop("status", None)
    return res


def _probe_existing_video_durations_ms(video_paths: Sequence[str]) -> Dict[int, int]:
    from media_engine import probe_video

    durations_ms: Dict[int, int] = {}
    for idx, vp in enumerate(split_path_list_safe(video_paths), start=1):
        p = Path(vp).expanduser()
        if p.exists():
            try:
                meta = probe_video(str(p.resolve()))
                dur_s = float(meta.get("duration_seconds") or 0.0)
                if dur_s > 0:
                    durations_ms[idx] = int(round(dur_s * 1000))
            except Exception as exc:
                print(f"[WARN] Failed to probe video {idx} ({vp}): {exc}", file=sys.stderr)
    return durations_ms


def _validate_and_save_script(
    items: List[Dict[str, Any]],
    *,
    subtitles_path: str = "",
    videos: Optional[Sequence[str]] = None,
    no_probe: bool = False,
    output_path: str = "",
    narration_copy_path: str = "",
    strict_copy: bool = True,
    exclude_ranges_raw: str = "",
    voice_rate: float = 0.0,
    expected_cps: float = 0.0,
    p10_safe_cps: float = 0.0,
    series_profile: str = "",
    work_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Validate script via single-source `narration_core.script_validator` plus optional video-duration probe."""
    from narration_core.script_validator import parse_script_range_ms, validate_script_stdlib

    search_dirs: List[Path] = []
    if work_dir is not None:
        search_dirs.extend([work_dir, work_dir.parent])

    durs_ms: Dict[int, int] = {}
    if videos and not no_probe:
        durs_ms = _probe_existing_video_durations_ms(videos)

    res = validate_script_stdlib(
        items,
        subtitles_path=subtitles_path,
        copy_path=narration_copy_path,
        strict_copy=strict_copy,
        exclude_ranges_raw=exclude_ranges_raw,
        voice_rate=voice_rate,
        expected_cps=expected_cps,
        p10_safe_cps=p10_safe_cps,
        output_path="",
        series_profile=series_profile,
        search_dirs=search_dirs,
        video_durations_ms=durs_ms or None,
    )

    if output_path and res.get("valid"):
        out_p = Path(output_path).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        res["output"] = str(out_p)
    res["_normalized_items"] = items
    return res


# ---------------------------------------------------------------------------
# 16 Single-Source Tier-1 Subcommand Handlers
# ---------------------------------------------------------------------------

def cmd_lint_packaging(args: argparse.Namespace) -> None:
    from narration_core.packaging import cmd_lint_packaging as _core

    _core(args, make_emitter(args))


def cmd_audit_copy(args: argparse.Namespace) -> None:
    from narration_core.packaging import cmd_audit_copy as _core

    _core(args, make_emitter(args))


def cmd_check_shard(args: argparse.Namespace) -> None:
    from narration_core.script_validator import cmd_check_shard as _core

    _core(args, make_emitter(args))


def cmd_query_cuts(args: argparse.Namespace) -> None:
    from narration_core.script_validator import cmd_query_cuts as _core

    _core(args, make_emitter(args))


def cmd_check_patch(args: argparse.Namespace) -> None:
    from narration_core.script_validator import cmd_check_patch as _core

    _core(args, make_emitter(args))


def cmd_inspect_clips(args: argparse.Namespace) -> None:
    from narration_core.script_validator import cmd_inspect_clips as _core

    _core(args, make_emitter(args))


def cmd_slice_ids(args: argparse.Namespace) -> None:
    from narration_core.script_validator import cmd_slice_ids as _core

    _core(args, make_emitter(args))


def cmd_slice_verify(args: argparse.Namespace) -> None:
    from narration_core.vf_parser import cmd_slice_verify as _core

    _core(args, make_emitter(args))


def cmd_assemble_visual_notes(args: argparse.Namespace) -> None:
    from narration_core.vf_parser import cmd_assemble_visual_notes as _core

    _core(args, make_emitter(args))


def cmd_validate_script(args: argparse.Namespace) -> None:
    from narration_core.script_validator import cmd_validate_script as _core

    videos = split_path_list_safe(getattr(args, "videos", None) or [])
    no_probe = bool(getattr(args, "no_probe", False))
    json_only = bool(getattr(args, "json_only", False))
    if json_only or no_probe or not videos:
        _core(args, make_emitter(args))
        return

    compact = bool(getattr(args, "compact", True))
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        emit_json({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1, compact=compact)
    items = extract_script_items(json.loads(script_path.read_text(encoding="utf-8")))
    eff_strict = bool(getattr(args, "strict_copy", True)) and not bool(getattr(args, "no_strict_copy", False))
    res = _validate_and_save_script(
        items,
        subtitles_path=getattr(args, "subtitles", "") or "",
        videos=videos,
        no_probe=False,
        output_path=getattr(args, "output", "") or "",
        narration_copy_path=getattr(args, "narration_copy", "") or "",
        strict_copy=eff_strict,
        exclude_ranges_raw=getattr(args, "exclude_ranges", "") or "",
        voice_rate=float(getattr(args, "voice_rate", 0.0) or 0.0),
        expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
        p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
        series_profile=getattr(args, "series_profile", "") or "",
        work_dir=script_path.parent,
    )
    res.pop("_normalized_items", None)
    emit_json({"status": "ok", "no_probe": False, **res}, exit_code=0 if res.get("valid", False) else 1, compact=compact)


def cmd_split_episode(args: argparse.Namespace) -> None:
    """Delegate to `narration_core.episode_splitter` and stage `<work_dir>/.narratoai/wt.pyz` + `_workers/*.md`."""
    from narration_core.episode_splitter import cmd_split_episode as _core

    compact = bool(getattr(args, "compact", True))
    captured: Dict[str, Any] = {}

    def _cap(payload: Dict[str, Any], exit_code: int = 0) -> None:
        captured["payload"] = payload
        captured["exit_code"] = exit_code

    _core(args, _cap)
    payload = dict(captured.get("payload") or {})
    exit_code = int(captured.get("exit_code", 0))
    if exit_code == 0 and payload.get("status") == "ok":
        out_dir = Path(args.output_dir).expanduser().resolve()
        work_dir = out_dir.parent if out_dir.name.lower() in {"shards", "shard", "split"} else out_dir
        try:
            rt = stage_worker_runtime_for_dir(work_dir)
            payload["wt_pyz_path"] = rt.get("wt_pyz_path", "")
            payload["workers_dir"] = rt.get("workers_dir", "")
            payload["worker_tools_path"] = rt.get("wt_pyz_path", "")
        except Exception as exc:
            print(f"[WARN] Failed to stage worker runtime: {exc}", file=sys.stderr)
    emit_json(payload, exit_code=exit_code, compact=compact)


def cmd_merge_scripts(args: argparse.Namespace) -> None:
    """Merge shards via single-source validator (exit 1 on valid:false) + optional verify-frames & slice-verify."""
    from media_engine import extract_script_verification_sheets
    from narration_core.script_validator import cmd_merge_scripts as _core

    compact = bool(getattr(args, "compact", True))
    verify_dir = getattr(args, "verify_output_dir", "") or ""
    slice_dir = getattr(args, "slice_output_dir", "") or ""
    videos = split_path_list_safe(getattr(args, "videos", None) or [])
    no_probe = bool(getattr(args, "no_probe", False))
    json_only = bool(getattr(args, "json_only", False))

    if json_only or (not verify_dir and (no_probe or not videos)):
        _core(args, make_emitter(args))
        return

    merged: List[Dict[str, Any]] = []
    input_counts: List[Dict[str, Any]] = []
    for inp in args.inputs:
        p = Path(inp).expanduser().resolve()
        if not p.exists():
            emit_json({"status": "error", "message": f"Input script not found: {inp}"}, exit_code=1, compact=compact)
        part_items = extract_script_items(json.loads(p.read_text(encoding="utf-8")))
        merged.extend(part_items)
        input_counts.append({"path": str(p), "count": len(part_items)})

    renumbered = renumber_script_items(merged)
    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(renumbered, ensure_ascii=False, indent=2), encoding="utf-8")

    payload: Dict[str, Any] = {
        "status": "ok",
        "json_only": False,
        "output": str(out_path),
        "item_count": len(renumbered),
        "inputs": input_counts,
    }
    exit_code = 0
    validated_script_path = out_path
    if getattr(args, "subtitles", "") or getattr(args, "narration_copy", "") or getattr(args, "validated_output", ""):
        eff_strict = bool(getattr(args, "strict_copy", True)) and not bool(getattr(args, "no_strict_copy", False))
        val_res = _validate_and_save_script(
            renumbered,
            subtitles_path=getattr(args, "subtitles", "") or "",
            videos=videos,
            no_probe=no_probe,
            output_path=getattr(args, "validated_output", "") or "",
            narration_copy_path=getattr(args, "narration_copy", "") or "",
            strict_copy=eff_strict,
            exclude_ranges_raw=getattr(args, "exclude_ranges", "") or "",
            voice_rate=float(getattr(args, "voice_rate", 0.0) or 0.0),
            expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
            p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
            series_profile=getattr(args, "series_profile", "") or "",
            work_dir=out_path.parent,
        )
        val_res.pop("_normalized_items", None)
        payload["validation"] = val_res
        if val_res.get("output"):
            validated_script_path = Path(val_res["output"])
        if not val_res.get("valid", False):
            exit_code = 1

    if exit_code == 0 and verify_dir and videos:
        verify_res = extract_script_verification_sheets(
            script_items=renumbered,
            video_paths=videos,
            output_dir=verify_dir,
            frames_per_clip=2,
            cols=2,
            rows=6,
            image_format="jpg",
            jpeg_quality=4,
        )
        vdir = Path(verify_dir).expanduser().resolve()
        vmanifest = vdir / "verify_manifest.json"
        vmanifest.write_text(
            json.dumps({"script": str(validated_script_path), **verify_res}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        payload["verify_frames"] = {
            "output_dir": str(vdir),
            "manifest_path": str(vmanifest),
            "clip_count": verify_res.get("clip_count", 0),
            "sheet_count": verify_res.get("sheet_count", 0),
        }
        if slice_dir:
            sres = _slice_verify_sheets(
                validated_script_path,
                vdir,
                Path(slice_dir).expanduser().resolve(),
                max_sheets_per_shard=int(getattr(args, "max_sheets_per_shard", 6) or 6),
                max_workers=int(getattr(args, "max_workers", 6) or 6),
                soft_max_sheets=int(getattr(args, "soft_max_sheets", 8) or 8),
            )
            payload["slice_verify"] = sres

    emit_json(payload, exit_code=exit_code, compact=compact)


def cmd_assemble_vf_report(args: argparse.Namespace) -> None:
    """Delegate to `narration_core.vf_parser` + Stage 4C macro-CLI fusion `--auto-plan-recheck-dir`."""
    from narration_core.vf_parser import cmd_assemble_vf_report as _core

    auto_recheck_dir = str(getattr(args, "auto_plan_recheck_dir", "") or "").strip()
    if not auto_recheck_dir:
        _core(args, make_emitter(args))
        return

    compact = bool(getattr(args, "compact", True))
    captured: Dict[str, Any] = {}

    def _cap(payload: Dict[str, Any], exit_code: int = 0) -> None:
        captured["payload"] = payload
        captured["exit_code"] = exit_code

    _core(args, _cap)
    payload = dict(captured.get("payload") or {})
    exit_code = int(captured.get("exit_code", 0))
    if exit_code != 0:
        emit_json(payload, exit_code=exit_code, compact=compact)
        return

    mismatched_count = int(payload.get("mismatched_count", 0) or 0)
    if mismatched_count > 0:
        script_arg = str(getattr(args, "script", "") or "").strip()
        video_arg = str(getattr(args, "video", "") or "").strip()
        videos_arg = list(getattr(args, "videos", None) or [])
        if not script_arg or (not video_arg and not videos_arg):
            payload["auto_plan_recheck"] = {
                "status": "skipped",
                "reason": "Provide --script and --video/--videos alongside --auto-plan-recheck-dir",
            }
        else:
            from .recheck import plan_recheck_dict

            rc_ns = argparse.Namespace(
                script=script_arg,
                video=video_arg,
                videos=videos_arg,
                output_dir=auto_recheck_dir,
                clip_ids="",
                video_id=None,
                vf_report=str(Path(args.output).expanduser().resolve()),
                scene_cuts=str(getattr(args, "scene_cuts", "") or ""),
                subtitles=str(getattr(args, "subtitles", "") or ""),
                exclude_ranges=str(getattr(args, "exclude_ranges", "") or ""),
                pad=float(getattr(args, "pad", 15.0) or 15.0),
                merge_gap=float(getattr(args, "merge_gap", 45.0) or 45.0),
                round=int(getattr(args, "round", 1) or 1),
                max_sheets_per_shard=int(getattr(args, "max_sheets_per_shard", 7) or 7),
                max_workers=int(getattr(args, "max_workers", 6) or 6),
                custom_window=[],
                voice_rate=0.0,
                expected_cps=0.0,
                p10_safe_cps=0.0,
                extract=bool(getattr(args, "extract", False)),
                cols=2,
                rows=6,
                tile_width=640,
                format="jpg",
                jpeg_quality=4,
                compact=compact,
            )
            payload["auto_plan_recheck"] = plan_recheck_dict(rc_ns)
    else:
        payload["auto_plan_recheck"] = {"status": "skipped", "reason": "mismatched_count == 0"}

    emit_json(payload, exit_code=0, compact=compact)
