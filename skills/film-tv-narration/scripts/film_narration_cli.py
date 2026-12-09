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
    batch_extract_recheck_sheets,
    build_stage5_render_qa,
    detect_scene_cuts,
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


def _validate_and_save_script(
    items: List[Dict[str, Any]],
    *,
    subtitles_path: str,
    videos: Optional[List[str]] = None,
    output_path: str = "",
    narration_copy_path: str = "",
    strict_copy: bool = False,
) -> Dict[str, Any]:
    subtitle_text = Path(subtitles_path).expanduser().resolve().read_text(encoding="utf-8")
    video_paths = [str(Path(v).expanduser().resolve()) for v in (videos or [])]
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

    payload: Dict[str, Any] = {
        "valid": is_valid,
        "errors": errors,
        "item_count": len(result.items),
        "estimated_total_seconds": round(total_ms / 1000.0, 2),
        "estimated_ost_ratio_percent": round((ost1_ms / total_ms) * 100.0, 1) if total_ms > 0 else 0.0,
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
    )
    payload.pop("_normalized_items", None)
    _emit({"status": "ok", **payload})


def cmd_detect_scenes(args: argparse.Namespace) -> None:
    result = detect_scene_cuts(
        args.video,
        threshold=args.threshold,
        min_gap_seconds=args.min_gap,
        start_seconds=args.start,
        end_seconds=args.end,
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
    _emit({"status": "ok", "output": saved_output, **result})


def cmd_split_episode(args: argparse.Namespace) -> None:
    sub_path = Path(args.subtitles).expanduser().resolve()
    if not sub_path.exists():
        _emit({"status": "error", "message": f"Subtitles file not found: {args.subtitles}"}, exit_code=1)
    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    midpoint_sec = _parse_time_arg_to_seconds(args.midpoint)
    midpoint_ms = int(round(midpoint_sec * 1000))

    raw_sub = sub_path.read_text(encoding="utf-8")
    blocks = re.split(r"\n\s*\n", raw_sub.strip())
    header_lines: List[str] = []
    part1_blocks: List[str] = []
    part2_blocks: List[str] = []
    ts_re = re.compile(r"(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,\.]\d{3})")

    for blk in blocks:
        stripped = blk.strip()
        if not stripped:
            continue
        if stripped.startswith("# "):
            header_lines.append(stripped)
            continue
        m = ts_re.search(stripped)
        if not m:
            if not part2_blocks:
                part1_blocks.append(stripped)
            else:
                part2_blocks.append(stripped)
            continue
        start_ms = int(round(_parse_time_arg_to_seconds(m.group(1)) * 1000))
        if start_ms < midpoint_ms:
            part1_blocks.append(stripped)
        else:
            part2_blocks.append(stripped)

    prefix = ("\n".join(header_lines) + "\n\n") if header_lines else ""
    sub1_path = out_dir / "subtitles_part1.txt"
    sub2_path = out_dir / "subtitles_part2.txt"
    sub1_path.write_text(prefix + "\n\n".join(part1_blocks) + ("\n" if part1_blocks else ""), encoding="utf-8")
    sub2_path.write_text(prefix + "\n\n".join(part2_blocks) + ("\n" if part2_blocks else ""), encoding="utf-8")

    payload: Dict[str, Any] = {
        "status": "ok",
        "midpoint_seconds": round(midpoint_sec, 2),
        "subtitles_part1": str(sub1_path),
        "subtitles_part2": str(sub2_path),
        "part1_subtitle_blocks": len(part1_blocks),
        "part2_subtitle_blocks": len(part2_blocks),
    }

    if args.copy:
        copy_path = Path(args.copy).expanduser().resolve()
        if not copy_path.exists():
            _emit({"status": "error", "message": f"Narration copy file not found: {args.copy}"}, exit_code=1)
        lines = copy_path.read_text(encoding="utf-8").splitlines()
        if args.copy_split_line and args.copy_split_line > 1:
            split_idx = min(len(lines), int(args.copy_split_line) - 1)
        else:
            total_chars = sum(len(re.sub(r"\s+", "", ln)) for ln in lines)
            target = total_chars / 2.0
            acc = 0
            split_idx = max(1, len(lines) // 2)
            for i, ln in enumerate(lines):
                acc += len(re.sub(r"\s+", "", ln))
                if acc >= target:
                    split_idx = i + 1
                    break
        c1_text = "\n".join(lines[:split_idx]).strip()
        c2_text = "\n".join(lines[split_idx:]).strip()
        c1_path = out_dir / "copy_part1.txt"
        c2_path = out_dir / "copy_part2.txt"
        c1_path.write_text(c1_text + ("\n" if c1_text else ""), encoding="utf-8")
        c2_path.write_text(c2_text + ("\n" if c2_text else ""), encoding="utf-8")
        payload.update(
            {
                "copy_part1": str(c1_path),
                "copy_part2": str(c2_path),
                "copy_split_line": split_idx + 1,
                "part1_copy_chars": len(re.sub(r"\s+", "", c1_text)),
                "part2_copy_chars": len(re.sub(r"\s+", "", c2_text)),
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

    if args.subtitles:
        val = _validate_and_save_script(
            renumbered,
            subtitles_path=args.subtitles,
            videos=args.videos or [],
            output_path=args.validated_output or "",
            narration_copy_path=args.narration_copy or "",
            strict_copy=bool(args.strict_copy),
        )
        val.pop("_normalized_items", None)
        payload["validation"] = val

    _emit(payload)


def cmd_slice_verify(args: argparse.Namespace) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        _emit({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1)
    sheets_dir = Path(args.sheets_dir).expanduser().resolve()
    if not sheets_dir.exists():
        _emit({"status": "error", "message": f"Sheets directory not found: {args.sheets_dir}"}, exit_code=1)

    items = _extract_script_items(json.loads(script_path.read_text(encoding="utf-8")))
    sheet_files = sorted(
        list(sheets_dir.glob("verify_sheet_*.jpg")) + list(sheets_dir.glob("verify_sheet_*.png"))
    )
    if not sheet_files:
        _emit({"status": "error", "message": f"No verify_sheet_* images found in {sheets_dir}"}, exit_code=1)

    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    max_sheets = max(1, int(args.max_sheets_per_shard))
    clips_per_sheet = max(1, int(args.clips_per_sheet))

    shards: List[Dict[str, Any]] = []
    total_sheets = len(sheet_files)
    shard_count = (total_sheets + max_sheets - 1) // max_sheets
    base_size = total_sheets // shard_count
    extra = total_sheets % shard_count

    cursor = 0
    for shard_idx in range(1, shard_count + 1):
        count = base_size + (1 if shard_idx <= extra else 0)
        shard_sheets = sheet_files[cursor : cursor + count]
        clip_start = cursor * clips_per_sheet
        clip_end = min(len(items), (cursor + count) * clips_per_sheet)
        shard_clips = items[clip_start:clip_end]
        slice_path = out_dir / f"vf_slice_{shard_idx}.json"
        slice_path.write_text(json.dumps(shard_clips, ensure_ascii=False, indent=2), encoding="utf-8")
        shards.append(
            {
                "shard_id": shard_idx,
                "slice_json": str(slice_path),
                "clip_count": len(shard_clips),
                "clip_ids": [int(c.get("_id", 0)) for c in shard_clips],
                "sheet_count": len(shard_sheets),
                "sheets": [str(s) for s in shard_sheets],
            }
        )
        cursor += count

    _emit(
        {
            "status": "ok",
            "script": str(script_path),
            "total_clips": len(items),
            "total_sheets": total_sheets,
            "shard_count": len(shards),
            "shards": shards,
        }
    )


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
    _emit({"status": "ok", **result})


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
    applied_count = 0

    for orig in items:
        cid = int(orig.get("_id", 0))
        if cid not in patch_map:
            patched_items.append(dict(orig))
            continue
        applied_count += 1
        patch = patch_map[cid]
        if patch.get("delete"):
            continue
        if isinstance(patch.get("replace_with"), list) and patch["replace_with"]:
            for sub_clip in patch["replace_with"]:
                merged_sub = {
                    "video_id": orig.get("video_id", 1),
                    "video_name": orig.get("video_name", ""),
                    "OST": orig.get("OST", 0),
                    **sub_clip,
                }
                modified_indices.append(len(patched_items))
                patched_items.append(merged_sub)
        else:
            updated = dict(orig)
            for key in ("timestamp", "picture", "narration", "OST", "video_id", "video_name"):
                if key in patch and patch[key] is not None:
                    updated[key] = patch[key]
            modified_indices.append(len(patched_items))
            patched_items.append(updated)

    renumbered = _renumber_script_items(patched_items)
    modified_new_ids = [idx + 1 for idx in modified_indices]

    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(renumbered, ensure_ascii=False, indent=2), encoding="utf-8")

    payload: Dict[str, Any] = {
        "status": "ok",
        "output": str(out_path),
        "applied_patch_count": applied_count,
        "item_count": len(renumbered),
        "modified_clip_ids": modified_new_ids,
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
            payload["verify_frames"] = verify_res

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
        qa_output_dir=getattr(args, "qa_output_dir", "") or "",
        qa_sample_count=int(getattr(args, "qa_sample_count", 12) or 12),
    )
    result["tts_engine"] = engine_id
    result["voice_name"] = voice_name
    result["work_dir"] = str(work_dir)
    return result


def cmd_render(args: argparse.Namespace) -> None:
    result = _run_render_pipeline(args)
    _emit({"status": "ok", **result})


def cmd_stage5_qa(args: argparse.Namespace) -> None:
    clip_manifest = None
    sync_audit = None
    subtitles_path = args.subtitles or ""

    manifest_arg = getattr(args, "manifest", "") or ""
    manifest_candidates = [Path(manifest_arg).expanduser().resolve()] if manifest_arg else []
    if not manifest_candidates:
        vid_parent = Path(args.video).expanduser().resolve().parent
        default_manifest = vid_parent / "render_build" / "render_manifest.json"
        if default_manifest.exists():
            manifest_candidates.append(default_manifest)

    for mpath in manifest_candidates:
        if mpath.exists():
            mdata = json.loads(mpath.read_text(encoding="utf-8"))
            clip_manifest = mdata.get("clips")
            sync_audit = mdata.get("sync_audit")
            if not subtitles_path and mdata.get("subtitle_path"):
                subtitles_path = str(mdata["subtitle_path"])
            break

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
    _emit({"status": "ok", **qa})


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

    p_scenes = sub.add_parser("detect-scenes", help="Detect visual scene-cut timestamps via FFmpeg for Stage 4A alignment")
    p_scenes.add_argument("--video", required=True)
    p_scenes.add_argument("--threshold", type=float, default=0.35, help="FFmpeg scene score threshold 0.05..0.95 (default 0.35)")
    p_scenes.add_argument("--min-gap", type=float, default=0.5, help="Minimum gap in seconds between reported cuts (default 0.5)")
    p_scenes.add_argument("--start", type=float, default=0.0)
    p_scenes.add_argument("--end", type=float, default=None)
    p_scenes.add_argument("--output", default="", help="Optional output path (.txt or .json)")
    p_scenes.set_defaults(func=cmd_detect_scenes)

    p_split = sub.add_parser("split-episode", help="Partition subtitles and narration copy at midpoint for Stage 4A sharding")
    p_split.add_argument("--subtitles", required=True)
    p_split.add_argument("--midpoint", required=True, help="Midpoint timestamp in seconds or HH:MM:SS")
    p_split.add_argument("--output-dir", required=True)
    p_split.add_argument("--copy", default="", help="Optional narration_copy.txt path to partition cleanly")
    p_split.add_argument("--copy-split-line", type=int, default=0, help="Optional 1-based line number where copy_part2 starts")
    p_split.set_defaults(func=cmd_split_episode)

    p_merge = sub.add_parser("merge-scripts", help="Merge sharded script JSONs, renumber _id/OST=1, and optionally validate")
    p_merge.add_argument("--inputs", nargs="+", required=True)
    p_merge.add_argument("--output", required=True)
    p_merge.add_argument("--subtitles", default="")
    p_merge.add_argument("--videos", nargs="*", default=[])
    p_merge.add_argument("--narration-copy", default="")
    p_merge.add_argument("--strict-copy", action="store_true")
    p_merge.add_argument("--validated-output", default="")
    p_merge.set_defaults(func=cmd_merge_scripts)

    p_slice = sub.add_parser("slice-verify", help="Partition verify-frames sheets and clip JSON into balanced worker shards")
    p_slice.add_argument("--script", required=True)
    p_slice.add_argument("--sheets-dir", required=True)
    p_slice.add_argument("--output-dir", required=True)
    p_slice.add_argument("--max-sheets-per-shard", type=int, default=6)
    p_slice.add_argument("--clips-per-sheet", type=int, default=6)
    p_slice.set_defaults(func=cmd_slice_verify)

    p_brecheck = sub.add_parser("batch-recheck-sheets", help="Extract multiple mismatch micro-window contact sheets in one CLI call")
    p_brecheck.add_argument("--video", required=True)
    p_brecheck.add_argument("--windows-json", required=True)
    p_brecheck.add_argument("--output-dir", required=True)
    p_brecheck.add_argument("--subtitles", default="")
    p_brecheck.add_argument("--cols", type=int, default=2)
    p_brecheck.add_argument("--rows", type=int, default=6)
    p_brecheck.add_argument("--tile-width", type=int, default=640)
    p_brecheck.add_argument("--format", choices=["jpg", "png"], default="jpg")
    p_brecheck.add_argument("--jpeg-quality", type=int, default=4)
    p_brecheck.set_defaults(func=cmd_batch_recheck_sheets)

    p_patch = sub.add_parser("apply-patches", help="Apply structured Stage 4C visual-fix JSON patches, re-validate, and re-extract modified clips")
    p_patch.add_argument("--script", required=True)
    p_patch.add_argument("--patches", nargs="+", required=True)
    p_patch.add_argument("--output", required=True)
    p_patch.add_argument("--subtitles", default="")
    p_patch.add_argument("--videos", nargs="*", default=[])
    p_patch.add_argument("--narration-copy", default="")
    p_patch.add_argument("--strict-copy", action="store_true")
    p_patch.add_argument("--validated-output", default="")
    p_patch.add_argument("--verify-output-dir", default="")
    p_patch.set_defaults(func=cmd_apply_patches)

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
        p.add_argument(
            "--qa-output-dir",
            default="",
            help="Optional directory to auto-extract Stage 5 post-render QA contact sheets right after render",
        )
        p.add_argument("--qa-sample-count", type=int, default=12, help="Number of representative QA frames to sample (default 12)")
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
    p_s5qa.add_argument("--manifest", default="", help="Optional render_build/render_manifest.json path")
    p_s5qa.add_argument("--sample-count", type=int, default=12)
    p_s5qa.add_argument("--cols", type=int, default=2)
    p_s5qa.add_argument("--rows", type=int, default=3)
    p_s5qa.add_argument("--tile-width", type=int, default=640)
    p_s5qa.add_argument("--format", choices=["jpg", "png"], default="jpg")
    p_s5qa.add_argument("--jpeg-quality", type=int, default=4)
    p_s5qa.set_defaults(func=cmd_stage5_qa)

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
