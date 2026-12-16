#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Stage 4C recheck planning, batch sheet extraction, LPT packing, and structured patch application."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .common import (
    emit_json,
    extract_script_items,
    parse_time_arg_to_seconds,
    renumber_script_items,
    resolve_override,
    resolve_video_map,
)
from .sharding import (
    _parse_vf_markdown_rows,
    _resolve_validation_cps_pair,
    _resolve_validation_voice_rate,
    _validate_and_save_script,
)

_MISMATCH_UNUSABLE_RE = re.compile(
    r"(删减|不可用|无合适素材|无素材|无可用|黑屏|纯黑|片头|片尾|字幕遮挡|censored|unusable|no[ _]suitable|deleted[ _]scene|missing[ _]footage|out[ _]of[ _]bounds)",
    re.IGNORECASE,
)
_MISMATCH_LORE_RE = re.compile(
    r"(lore|b-?roll|旁白|背景介绍|世界观|设定|解说背景|抽象|空镜|历史背景|回忆杀|lore_broll)",
    re.IGNORECASE,
)
_MISMATCH_CHARACTER_RE = re.compile(
    r"(人物不对|人物错误|角色不对|角色错误|认错人|不是该角色|非该人物|换人|character[ _]wrong|wrong[ _]character|wrong[ _]person|character[ _]mismatch|wrong[ _]actor)",
    re.IGNORECASE,
)
_MISMATCH_WRONG_SCENE_RE = re.compile(
    r"(跨幕|错位|错误场景|完全不符|非该场景|场景不符|场景错误|另一集|不匹配|无关画面|wrong[ _]scene|wrong[ _]episode|completely[ _]wrong|different[ _]scene|unrelated[ _]scene|not[ _]this[ _]scene|hallucinat)",
    re.IGNORECASE,
)


def _min_validator_duration_sec(
    chars: float,
    voice_rate: float = 1.2,
    p10_safe_cps: Optional[float] = None,
) -> float:
    from subtitle_engine import PACING_P10_FREEZE_RATIO_LIMIT, p10_safe_narration_cps

    c_val = float(chars or 0.0)
    if c_val <= 2.0:
        return 0.8
    p10_cps = float(p10_safe_cps) if (p10_safe_cps and p10_safe_cps > 0) else p10_safe_narration_cps(voice_rate)
    safe_limit = max(1.0, PACING_P10_FREEZE_RATIO_LIMIT - 0.04)
    return round(max(0.8, c_val / (p10_cps * safe_limit) + 0.12), 2)


def _load_scene_cut_entries_by_vid(scene_cuts_path: Path) -> Dict[int, List[Tuple[float, str]]]:
    from narration_core.script_validator import load_scene_cut_entries

    raw_entries = load_scene_cut_entries(scene_cuts_path)
    out: Dict[int, List[Tuple[float, str]]] = {}
    for vid, sec, line in raw_entries:
        out.setdefault(int(vid or 1), []).append((float(sec), str(line)))
    return out


def _parse_subtitle_spans_from_text(raw: str) -> Dict[int, List[Tuple[int, int]]]:
    from narration_core.episode_splitter import parse_subtitle_blocks_with_video

    if not raw:
        return {}
    _, _, blocks = parse_subtitle_blocks_with_video(raw)
    ts_re = re.compile(r"(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,\.]\d{3})")
    out: Dict[int, List[Tuple[int, int]]] = {}
    for vid, s_ms, b_txt in blocks:
        m = ts_re.search(b_txt)
        if m:
            st = int(round(parse_time_arg_to_seconds(m.group(1)) * 1000))
            en = int(round(parse_time_arg_to_seconds(m.group(2)) * 1000))
            out.setdefault(vid, []).append((st, max(st + 100, en)))
        else:
            out.setdefault(vid, []).append((s_ms, s_ms + 1500))
    return out


def _parse_subtitle_spans_by_vid(subtitles_path: str) -> Dict[int, List[Tuple[int, int]]]:
    from narration_core.script_validator import read_text_auto_encoding

    if not subtitles_path:
        return {}
    sp = Path(subtitles_path).expanduser().resolve()
    if not sp.exists():
        return {}
    try:
        raw = read_text_auto_encoding(sp)
    except Exception as exc:
        print(f"[WARN] Failed to read subtitles for OST=1 silence inspection ({sp}): {exc}", file=sys.stderr)
        return {}
    return _parse_subtitle_spans_from_text(raw)


def _classify_recheck_shard_difficulty(
    clip_ids: Any,
    footage_deficit_sec: Any = 0.0,
    *,
    is_custom_window: bool = False,
    recheck_round: int = 1,
    prior_medium_failed: bool = False,
) -> Any:
    legacy_bundle = isinstance(footage_deficit_sec, list) or (
        isinstance(clip_ids, list) and bool(clip_ids) and isinstance(clip_ids[0], dict)
    )
    if legacy_bundle:
        grp = list(clip_ids or [])
        shard_contexts = list(footage_deficit_sec or []) if isinstance(footage_deficit_sec, list) else []
        flat_cids = [int(cid) for w in grp for cid in (w.get("clip_ids") or [])]
        total_deficit = sum(float(ctx.get("footage_deficit_sec") or 0.0) for ctx in shard_contexts)
        if total_deficit <= 0.0:
            total_deficit = sum(float(w.get("footage_deficit_sec") or 0.0) for w in grp)
        any_custom = any(bool(w.get("custom_window")) for w in grp)
        diff_label, model_name = _classify_recheck_shard_difficulty(
            flat_cids,
            total_deficit,
            is_custom_window=any_custom,
            recheck_round=recheck_round,
            prior_medium_failed=prior_medium_failed,
        )
        reasons: List[str] = []
        if prior_medium_failed:
            reasons.append("prior_medium_failed")
        if int(recheck_round) >= 2 and len(flat_cids) >= 2:
            reasons.append(f"recheck_round>={int(recheck_round)}_multi_clip")
        if len(flat_cids) >= 5 and total_deficit > 0.0:
            reasons.append("large_cluster_with_footage_deficit")
        is_hard = diff_label == "hard"
        thinking = "High" if is_hard else "Medium"
        return {
            "difficulty": diff_label,
            "recommended_thinking": thinking,
            "recommended_model": model_name,
            "difficulty_reasons": reasons or ["standard_micro_window_patch"],
        }

    cids_list = list(clip_ids or [])
    deficit_val = float(footage_deficit_sec or 0.0)
    rnd = int(recheck_round or 1)
    is_hard = (
        bool(prior_medium_failed)
        or (rnd >= 2 and len(cids_list) >= 2)
        or (len(cids_list) >= 5 and deficit_val > 0.0)
    )
    if is_hard:
        return ("hard", "Gemini 4 Neon (High)")
    return ("standard", "Gemini 4 Neon (Medium)")


def _build_window_context(
    *,
    win_name: str,
    start_sec: float,
    end_sec: float,
    target_clip_ids: List[int],
    script_items: List[Dict[str, Any]],
    scene_cuts: Optional[List[Tuple[float, str]]] = None,
    exclude_ranges: Optional[List[Tuple[Optional[int], int, int]]] = None,
    video_id: int = 1,
    voice_rate: float = 1.2,
    expected_cps: Optional[float] = None,
    p10_safe_cps: Optional[float] = None,
    subtitle_blocks_by_vid: Optional[Dict[int, List[Tuple[int, int]]]] = None,
    allow_cross_video_targets: bool = False,
) -> Dict[str, Any]:
    from narration_core.script_validator import ms_to_timestamp, parse_script_range_ms, spoken_equivalent_chars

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
    blocked_intervals: List[Tuple[int, int]] = []

    for item in script_items:
        cid = int(item.get("_id", 0))
        ivid = int(item.get("video_id", 1) or 1)
        is_target = cid in target_set
        if ivid != video_id and not (allow_cross_video_targets and is_target):
            continue
        try:
            s_ms, e_ms = parse_script_range_ms(item.get("timestamp", ""))
            canon = f"{ms_to_timestamp(s_ms)}-{ms_to_timestamp(e_ms)}"
        except Exception:
            continue
        if is_target:
            ost = int(item.get("OST", 0))
            nar = str(item.get("narration") or "").strip()
            chars = round(spoken_equivalent_chars(nar), 2) if ost == 0 else 0.0
            target_intervals.append((s_ms, e_ms))
            targets.append(
                {
                    "_id": cid,
                    "video_id": ivid,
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

    sub_spans_for_vid = (subtitle_blocks_by_vid or {}).get(video_id) or []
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
            chars = round(spoken_equivalent_chars(nar), 2)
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

        locked_entry: Dict[str, Any] = {
            "_id": cid,
            "OST": ost,
            "timestamp": canon,
            "start_sec": round(s_ms / 1000.0, 3),
            "end_sec": round(e_ms / 1000.0, 3),
        }
        if ost == 1 and sub_spans_for_vid:
            overlapping_starts = [sub_s for sub_s, sub_e in sub_spans_for_vid if sub_e > s_ms and sub_s < e_ms]
            if overlapping_starts:
                first_dlg_ms = max(s_ms, min(overlapping_starts))
                leading_sil_sec = round(max(0.0, (first_dlg_ms - s_ms) / 1000.0), 2)
                if leading_sil_sec > 2.0:
                    locked_entry["first_dialogue_sec"] = round(first_dlg_ms / 1000.0, 2)
                    locked_entry["leading_silence_sec"] = leading_sil_sec
        locked_neighbors.append(locked_entry)

    for ex_vid, ex_s, ex_e in (exclude_ranges or []):
        if (ex_vid is None or ex_vid == video_id) and ex_s < win_end_ms and ex_e > win_start_ms:
            blocked_intervals.append((max(win_start_ms, ex_s), min(win_end_ms, ex_e)))

    blocked_intervals.sort()
    merged_blocked: List[Tuple[int, int]] = []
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

    ext_blocked = list(blocked_intervals)
    for ts_ms, te_ms in target_intervals:
        if ts_ms < win_end_ms and te_ms > win_start_ms:
            ext_blocked.append((max(win_start_ms, ts_ms), min(win_end_ms, te_ms)))
    ext_blocked.sort()
    merged_ext_blocked: List[Tuple[int, int]] = []
    for bs, be in ext_blocked:
        if not merged_ext_blocked or bs > merged_ext_blocked[-1][1]:
            merged_ext_blocked.append((bs, be))
        else:
            merged_ext_blocked[-1] = (merged_ext_blocked[-1][0], max(merged_ext_blocked[-1][1], be))
    ext_free_ms = 0
    ext_cursor = win_start_ms
    for bs, be in merged_ext_blocked:
        if bs - ext_cursor >= 400:
            ext_free_ms += bs - ext_cursor
        ext_cursor = max(ext_cursor, be)
    if win_end_ms - ext_cursor >= 400:
        ext_free_ms += win_end_ms - ext_cursor
    external_free_sec = round(ext_free_ms / 1000.0, 2)

    required_sec = sum(float(t.get("min_duration_sec") or 0.0) for t in targets)
    available_sec = sum(float(g.get("duration_sec") or 0.0) for g in free_gaps)
    solvable_sec = (
        available_sec
        + sum(float(n.get("slack_sec") or 0.0) for n in adjustable_neighbors)
        + sum(max(0.0, float(n.get("leading_silence_sec") or 0.0) - 0.5) for n in locked_neighbors)
    )
    footage_deficit_sec = round(max(0.0, required_sec - solvable_sec), 2)

    locked_neighbors.sort(key=lambda x: x["start_sec"])
    adjustable_neighbors.sort(key=lambda x: x["start_sec"])
    win_cuts = [line for sec, line in (scene_cuts or []) if start_sec <= sec <= end_sec]
    return {
        "name": win_name,
        "video_id": video_id,
        "window_range": f"{ms_to_timestamp(win_start_ms)}-{ms_to_timestamp(win_end_ms)}",
        "start_sec": round(start_sec, 2),
        "end_sec": round(end_sec, 2),
        "required_sec": round(required_sec, 2),
        "external_free_sec": external_free_sec,
        "footage_deficit_sec": footage_deficit_sec,
        "target_clips": targets,
        "locked_neighbors": locked_neighbors,
        "adjustable_neighbors": adjustable_neighbors,
        "free_gaps": free_gaps,
        "scene_cuts": win_cuts,
    }


def cmd_batch_recheck_sheets(args: argparse.Namespace) -> None:
    from media_engine import batch_extract_recheck_sheets
    from narration_core.script_validator import parse_exclude_ranges

    compact = bool(getattr(args, "compact", True))
    win_path = Path(args.windows_json).expanduser().resolve()
    if not win_path.exists():
        emit_json({"status": "error", "message": f"Windows JSON not found: {args.windows_json}"}, exit_code=1, compact=compact)
    raw = json.loads(win_path.read_text(encoding="utf-8"))
    windows = raw.get("windows", raw) if isinstance(raw, dict) else raw
    if not isinstance(windows, list):
        emit_json({"status": "error", "message": "Windows JSON must be a list or an object with a 'windows' list"}, exit_code=1, compact=compact)

    video_map = resolve_video_map(getattr(args, "video", "") or "", getattr(args, "videos", None))
    if not video_map:
        emit_json({"status": "error", "message": "Provide --video or --videos for batch-recheck-sheets"}, exit_code=1, compact=compact)

    by_vid: Dict[int, List[Dict[str, Any]]] = {}
    for w in windows:
        norm_w = dict(w)
        vid = int(norm_w.get("video_id", 1) or 1)
        raw_start = norm_w.get("start") if norm_w.get("start") is not None else norm_w.get("start_sec", 0.0)
        raw_end = norm_w.get("end") if norm_w.get("end") is not None else norm_w.get("end_sec", None)
        norm_w["start"] = parse_time_arg_to_seconds(str(raw_start)) if isinstance(raw_start, str) else float(raw_start or 0.0)
        if raw_end is not None and str(raw_end).strip() != "":
            norm_w["end"] = parse_time_arg_to_seconds(str(raw_end)) if isinstance(raw_end, str) else float(raw_end)
        else:
            norm_w["end"] = None
        by_vid.setdefault(vid, []).append(norm_w)

    all_extracted: List[Dict[str, Any]] = []
    total_sheets = 0
    for vid, v_wins in sorted(by_vid.items()):
        if vid not in video_map:
            emit_json(
                {
                    "status": "error",
                    "code": "RECHECK_MISSING_VIDEO",
                    "message": f"RECHECK_MISSING_VIDEO: video_id={vid} not found in --video/--videos (available: {sorted(video_map.keys())})",
                },
                exit_code=1,
                compact=compact,
            )
        sub_res = batch_extract_recheck_sheets(
            video_map[vid],
            v_wins,
            args.output_dir,
            subtitles_path=args.subtitles,
            cols=args.cols,
            rows=args.rows,
            tile_width=args.tile_width,
            image_format=args.format,
            jpeg_quality=args.jpeg_quality,
        )
        for wr in sub_res.get("windows", []):
            wr["video_id"] = vid
            all_extracted.append(wr)
        total_sheets += int(sub_res.get("total_sheet_count", 0))

    out_dir_resolved = str(Path(args.output_dir).expanduser().resolve())
    result: Dict[str, Any] = {
        "output_dir": out_dir_resolved,
        "window_count": len(all_extracted),
        "total_sheet_count": total_sheets,
        "windows": all_extracted,
    }

    script_arg = getattr(args, "script", "") or ""
    if script_arg:
        script_items = extract_script_items(json.loads(Path(script_arg).expanduser().resolve().read_text(encoding="utf-8")))
        sc_arg = getattr(args, "scene_cuts", "") or ""
        scene_cuts_by_vid = (
            _load_scene_cut_entries_by_vid(Path(sc_arg).expanduser().resolve())
            if (sc_arg and Path(sc_arg).expanduser().exists())
            else {}
        )
        ex_raw = getattr(args, "exclude_ranges", "") or ""
        ex_ranges = parse_exclude_ranges(ex_raw) if ex_raw else []
        sub_spans = _parse_subtitle_spans_by_vid(args.subtitles or "")
        for win_res in result["windows"]:
            w_vid = int(win_res.get("video_id", 1) or 1)
            raw_ws = win_res.get("start") if win_res.get("start") is not None else win_res.get("start_sec", 0.0)
            raw_we = win_res.get("end") if win_res.get("end") is not None else win_res.get("end_sec", None)
            w_start_s = parse_time_arg_to_seconds(str(raw_ws)) if isinstance(raw_ws, str) else float(raw_ws or 0.0)
            w_end_s = (
                (parse_time_arg_to_seconds(str(raw_we)) if isinstance(raw_we, str) else float(raw_we))
                if (raw_we is not None and str(raw_we).strip() != "")
                else (w_start_s + 30.0)
            )
            ctx = _build_window_context(
                win_name=win_res["name"],
                start_sec=w_start_s,
                end_sec=w_end_s,
                target_clip_ids=[int(c) for c in (win_res.get("clip_ids") or [])],
                script_items=script_items,
                scene_cuts=scene_cuts_by_vid.get(w_vid, []),
                exclude_ranges=ex_ranges,
                video_id=w_vid,
                subtitle_blocks_by_vid=sub_spans,
            )
            ctx["sheets"] = win_res.get("sheets", [])
            ctx_path = Path(win_res["output_dir"]) / "window_context.json"
            ctx_path.write_text(json.dumps(ctx, ensure_ascii=False, indent=2), encoding="utf-8")
            win_res["window_context"] = str(ctx_path)

    manifest_path = Path(result["output_dir"]) / "recheck_manifest.json"
    manifest_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if compact:
        emit_json(
            {
                "status": "ok",
                "output_dir": result["output_dir"],
                "manifest_path": str(manifest_path),
                "window_count": result["window_count"],
                "total_sheet_count": result["total_sheet_count"],
                "windows": [
                    {
                        "name": w["name"],
                        "video_id": w.get("video_id", 1),
                        "clip_ids": w["clip_ids"],
                        "sheet_count": w["sheet_count"],
                        "window_context": w.get("window_context", ""),
                    }
                    for w in result["windows"]
                ],
            },
            compact=True,
        )
        return
    emit_json({"status": "ok", "manifest_path": str(manifest_path), **result}, compact=False)


def _classify_mismatch_category(observed_scene: str, action: str) -> str:
    combined = f"{observed_scene} {action}".strip()
    if not combined:
        return "MINOR_DRIFT"
    if _MISMATCH_UNUSABLE_RE.search(combined):
        return "UNUSABLE"
    if _MISMATCH_LORE_RE.search(combined):
        return "LORE"
    if _MISMATCH_CHARACTER_RE.search(combined):
        return "CHARACTER_WRONG"
    if _MISMATCH_WRONG_SCENE_RE.search(combined):
        return "WRONG_SCENE"
    return "MINOR_DRIFT"


def _extract_mismatch_details_from_report(report_text: Union[str, Path]) -> Dict[int, Dict[str, str]]:
    text = report_text.read_text(encoding="utf-8") if isinstance(report_text, Path) else str(report_text or "")
    details: Dict[int, Dict[str, str]] = {}
    try:
        rows, _ = _parse_vf_markdown_rows(text)
        for cid, row in rows.items():
            if str(row.get("status") or "").upper() in ("MISMATCH", "FAIL", "FAILED"):
                obs = str(row.get("observed") or "").strip()
                act = str(row.get("action") or "").strip()
                details[int(cid)] = {
                    "category": _classify_mismatch_category(obs, act),
                    "observed_scene": obs,
                    "action": act,
                }
        if details:
            return details
    except Exception:
        pass

    for line in text.splitlines():
        if "|" in line and "MISMATCH" in line.upper():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if not cells:
                continue
            m_id = re.search(r"\d+", cells[0])
            if not m_id:
                continue
            cid = int(m_id.group(0))
            status_idx = next((i for i, c in enumerate(cells) if "MISMATCH" in c.upper()), 2)
            obs = cells[status_idx + 1] if (status_idx + 1) < len(cells) else ""
            act = cells[status_idx + 2] if (status_idx + 2) < len(cells) else ""
            details[cid] = {
                "category": _classify_mismatch_category(obs, act),
                "observed_scene": obs,
                "action": act,
            }
    return details


def _extract_mismatched_ids_from_report(report_path: Union[Path, str]) -> List[int]:
    if isinstance(report_path, Path):
        text = report_path.read_text(encoding="utf-8")
    else:
        raw_s = str(report_path or "")
        if "\n" not in raw_s and raw_s.strip() and Path(raw_s).exists():
            text = Path(raw_s).read_text(encoding="utf-8")
        else:
            text = raw_s
    m = re.search(r"Mismatched\s+IDs\s*:\s*\[([^\]]*)\]", text, re.IGNORECASE)
    if m:
        return [int(x) for x in re.findall(r"\d+", m.group(1))]
    details = _extract_mismatch_details_from_report(text)
    if details:
        return sorted(details.keys())
    return []


def _parse_custom_windows_arg(raw_list: Sequence[str]) -> Dict[int, Tuple[float, float, Optional[int]]]:
    overrides: Dict[int, Tuple[float, float, Optional[int]]] = {}
    for entry in raw_list or []:
        s = str(entry or "").strip()
        if not s or ":" not in s:
            continue
        id_part, range_part = s.split(":", 1)
        if "-" not in range_part:
            raise ValueError(f"Invalid --custom-window range (expected <id>[@<vid>]:<start>-<end>): {entry}")
        a, b = range_part.split("-", 1)
        start_s = parse_time_arg_to_seconds(a)
        end_s = parse_time_arg_to_seconds(b)
        if end_s <= start_s:
            raise ValueError(f"Invalid --custom-window (end <= start): {entry}")
        for tok in id_part.split(","):
            tok = tok.strip()
            if not tok:
                continue
            vid_override: Optional[int] = None
            if "@" in tok:
                cid_str, vid_str = tok.split("@", 1)
                cid_val = int(cid_str.strip())
                vid_override = int(re.sub(r"^[vV]", "", vid_str.strip()))
            else:
                cid_val = int(tok)
            overrides[cid_val] = (round(max(0.0, start_s), 2), round(end_s, 2), vid_override)
    return overrides


def _bisect_oversized_window(
    w: Dict[str, Any],
    clip_centers: Optional[Dict[int, float]] = None,
) -> List[Dict[str, Any]]:
    sh = int(w.get("sheet_count", w.get("estimated_sheets", 1)))
    cids = list(w.get("clip_ids") or [])
    if len(cids) <= 1:
        return [w]
    if sh <= 6 and len(cids) <= 4:
        return [w]
    start_s = float(w.get("start", w.get("start_sec", 0.0)))
    end_s = float(w.get("end", w.get("end_sec", start_s + 2.0)))
    if clip_centers:
        cids_sorted = sorted(cids, key=lambda c: (float(clip_centers.get(int(c), (start_s + end_s) / 2.0)), int(c)))
    else:
        cids_sorted = list(cids)
    mid_c = (len(cids_sorted) + 1) // 2
    cids_a, cids_b = cids_sorted[:mid_c], cids_sorted[mid_c:]
    if clip_centers and int(cids_a[-1]) in clip_centers and int(cids_b[0]) in clip_centers:
        ca = float(clip_centers[int(cids_a[-1])])
        cb = float(clip_centers[int(cids_b[0])])
        raw_mid = (ca + cb) / 2.0
        mid_s = round(raw_mid, 2) if (start_s + 0.1 < raw_mid < end_s - 0.1) else round((start_s + end_s) / 2.0, 2)
    else:
        mid_s = round((start_s + end_s) / 2.0, 2)
    sheets_list = list(w.get("sheets") or [])
    ratio = max(0.0, min(1.0, (mid_s - start_s) / max(0.001, end_s - start_s)))
    if sheets_list and len(sheets_list) > 1:
        n_sh = len(sheets_list)
        split_idx = max(1, min(n_sh - 1, int(round(ratio * n_sh))))
        if n_sh >= 3:
            if split_idx < n_sh - 1:
                sh_a_list = sheets_list[: split_idx + 1]
                sh_b_list = sheets_list[split_idx:]
            else:
                sh_a_list = sheets_list[:split_idx]
                sh_b_list = sheets_list[split_idx - 1 :]
        else:
            sh_a_list = sheets_list[:1]
            sh_b_list = sheets_list[0:]
        sh_a, sh_b = len(sh_a_list), len(sh_b_list)
    else:
        sh_a = max(1, min(sh - 1, int(round(ratio * sh)))) if sh > 1 else 1
        sh_b = max(1, sh - sh_a)
        sh_a_list, sh_b_list = [], []
    parent_name = str(w.get("parent_window") or w.get("name") or "win")
    w_a = dict(w)
    w_a.update(
        {
            "name": f"{w.get('name', 'win')}_a",
            "parent_window": parent_name,
            "clip_ids": cids_a,
            "start": start_s,
            "end": mid_s,
            "estimated_sheets": sh_a,
        }
    )
    if "sheet_count" in w:
        w_a["sheet_count"] = sh_a
    if sh_a_list:
        w_a["sheets"] = sh_a_list
    w_b = dict(w)
    w_b.update(
        {
            "name": f"{w.get('name', 'win')}_b",
            "parent_window": parent_name,
            "clip_ids": cids_b,
            "start": mid_s,
            "end": end_s,
            "estimated_sheets": sh_b,
        }
    )
    if "sheet_count" in w:
        w_b["sheet_count"] = sh_b
    if sh_b_list:
        w_b["sheets"] = sh_b_list
    return [w_a, w_b]


def _pack_windows_lpt(
    windows_spec: Sequence[Dict[str, Any]],
    *,
    max_sheets: int = 8,
    max_workers: int = 6,
    max_clips: int = 0,
    allow_overflow_shards: bool = False,
    clip_centers: Optional[Dict[int, float]] = None,
) -> List[List[Dict[str, Any]]]:
    """H5: LPT bin-packing where bisected sub-windows pack independently (no parent re-grouping defeating bisection)."""
    if not windows_spec:
        return []
    expanded: List[Dict[str, Any]] = list(windows_spec)
    for _depth in range(4):
        next_list: List[Dict[str, Any]] = []
        changed = False
        for w in expanded:
            sh = int(w.get("sheet_count", w.get("estimated_sheets", 1)))
            cids = list(w.get("clip_ids") or [])
            if (sh > max(6, max_sheets) or sh > 6 or len(cids) > 4) and len(cids) > 1:
                next_list.extend(_bisect_oversized_window(w, clip_centers=clip_centers))
                changed = True
            else:
                next_list.append(w)
        expanded = next_list
        if not changed:
            break

    def _win_sheet_load(item_w: Dict[str, Any]) -> int:
        if item_w.get("sheets"):
            return len(item_w["sheets"])
        return int(item_w.get("sheet_count", item_w.get("estimated_sheets", 1)))

    def _win_clip_load(item_w: Dict[str, Any]) -> int:
        return len(item_w.get("clip_ids") or [])

    ordered_wins = sorted(
        expanded,
        key=lambda w: (-_win_sheet_load(w), -_win_clip_load(w), float(w.get("start", w.get("start_sec", 0.0)))),
    )
    total_sheets = sum(_win_sheet_load(w) for w in ordered_wins)
    total_clips = sum(_win_clip_load(w) for w in ordered_wins)
    cap_k = len(ordered_wins) if (max_workers <= 0 or allow_overflow_shards) else min(max_workers, len(ordered_wins))
    min_k_sheets = max(1, (total_sheets + max_sheets - 1) // max_sheets)
    min_k_clips = max(1, (total_clips + max_clips - 1) // max_clips) if max_clips > 0 else 1
    k = min(cap_k, max(min_k_sheets, min_k_clips))

    def _run_lpt(num_bins: int) -> Tuple[List[List[Dict[str, Any]]], List[int], List[int]]:
        bins: List[List[Dict[str, Any]]] = [[] for _ in range(num_bins)]
        loads = [0] * num_bins
        clip_loads = [0] * num_bins
        win_counts = [0] * num_bins
        for w in ordered_wins:
            w_sh = _win_sheet_load(w)
            w_cl = _win_clip_load(w)
            if allow_overflow_shards or max_clips > 0:
                feasible = [
                    i
                    for i in range(num_bins)
                    if (not bins[i])
                    or (loads[i] + w_sh <= max_sheets and (max_clips <= 0 or clip_loads[i] + w_cl <= max_clips))
                ]
                candidates = feasible if feasible else list(range(num_bins))
            else:
                candidates = list(range(num_bins))
            target = min(candidates, key=lambda i: (loads[i], clip_loads[i], win_counts[i], i))
            bins[target].append(w)
            loads[target] += w_sh
            clip_loads[target] += w_cl
            win_counts[target] += 1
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
        b.sort(key=lambda w: float(w.get("start", w.get("start_sec", 0.0))))
    non_empty.sort(key=lambda g: float(g[0].get("start", g[0].get("start_sec", 0.0))) if g else 0.0)
    return non_empty


def _load_broll_catalog_candidates(
    search_dirs: Sequence[Path],
    video_id: int,
    center_sec: float,
    limit: int = 8,
) -> List[Dict[str, Any]]:
    for d in search_dirs:
        p = d / "broll_catalog.json"
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        segs: List[Dict[str, Any]] = []
        if isinstance(data, dict):
            if isinstance(data.get("segments"), list):
                segs = data["segments"]
            elif isinstance(data.get("by_video"), dict):
                segs = data["by_video"].get(str(video_id)) or data["by_video"].get(video_id) or []
        elif isinstance(data, list):
            segs = data
        matched = [s for s in segs if int(s.get("video_id", 1) or 1) == video_id]
        if matched:
            matched.sort(
                key=lambda s: (
                    abs(((float(s.get("start_sec", 0.0)) + float(s.get("end_sec", 0.0))) / 2.0) - center_sec),
                    -float(s.get("duration_sec", 0.0)),
                )
            )
            return matched[:limit]
    return []


def plan_recheck_dict(args: argparse.Namespace) -> Dict[str, Any]:
    """Core plan-recheck implementation returning the payload dict (used by cmd_plan_recheck & assemble-vf-report)."""
    batch_extract_recheck_sheets = resolve_override("media_engine", "batch_extract_recheck_sheets")
    probe_video = resolve_override("media_engine", "probe_video")
    from narration_core.script_validator import ms_to_timestamp, parse_exclude_ranges, parse_script_range_ms

    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        raise FileNotFoundError(f"Script file not found: {args.script}")
    script_items = extract_script_items(json.loads(script_path.read_text(encoding="utf-8")))

    video_map = resolve_video_map(getattr(args, "video", "") or "", getattr(args, "videos", None))
    if not video_map:
        raise ValueError("Provide --video or --videos for plan-recheck")

    custom_windows = _parse_custom_windows_arg(getattr(args, "custom_window", None) or [])

    cli_ids: Optional[set[int]] = None
    if getattr(args, "clip_ids", ""):
        cli_ids = {int(tok.strip()) for tok in args.clip_ids.split(",") if tok.strip()}
    vf_ids: Optional[set[int]] = None
    mismatch_details: Dict[int, Dict[str, str]] = {}
    if getattr(args, "vf_report", ""):
        rp = Path(args.vf_report).expanduser().resolve()
        if not rp.exists():
            raise FileNotFoundError(f"Visual verification report not found: {args.vf_report}")
        vf_ids = set(_extract_mismatched_ids_from_report(rp))
        mismatch_details = _extract_mismatch_details_from_report(rp)

    if cli_ids is not None and vf_ids is not None:
        base_ids = cli_ids & vf_ids
    elif cli_ids is not None:
        base_ids = cli_ids
    elif vf_ids is not None:
        base_ids = vf_ids
    else:
        base_ids = set()
    clip_ids_set = base_ids | set(custom_windows.keys())

    if not clip_ids_set:
        return {"status": "ok", "window_count": 0, "shard_count": 0, "windows": [], "shards": []}

    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    vid_durations: Dict[int, float] = {}
    for vid, vpath in video_map.items():
        if Path(vpath).expanduser().exists():
            try:
                vid_durations[vid] = float(probe_video(vpath).get("duration_seconds") or 0.0)
            except Exception:
                vid_durations[vid] = 0.0
        else:
            vid_durations[vid] = 0.0

    scene_cuts_by_vid = (
        _load_scene_cut_entries_by_vid(Path(args.scene_cuts).expanduser().resolve())
        if (getattr(args, "scene_cuts", "") and Path(args.scene_cuts).expanduser().exists())
        else {}
    )
    ex_ranges = parse_exclude_ranges(args.exclude_ranges) if getattr(args, "exclude_ranges", "") else []
    subtitles_arg = str(getattr(args, "subtitles", "") or "").strip()
    if not subtitles_arg:
        for cand_dir in (script_path.parent, out_dir.parent, out_dir):
            direct = cand_dir / "combined_subtitles.txt"
            if direct.exists():
                subtitles_arg = str(direct)
                break
            globs = sorted(cand_dir.glob("combined_subtitles*.txt"))
            if globs:
                subtitles_arg = str(globs[0])
                break
    sub_spans = _parse_subtitle_spans_by_vid(subtitles_arg)
    broll_search_dirs = [script_path.parent, out_dir.parent, out_dir]

    video_id_filter_raw = getattr(args, "video_id", None)
    video_id_filter: Optional[int] = int(video_id_filter_raw) if video_id_filter_raw is not None else None

    by_id = {int(it.get("_id", 0)): it for it in script_items}
    clip_centers_by_id: Dict[int, float] = {}
    target_records_by_vid: Dict[int, List[Tuple[float, float, int, float, int]]] = {}
    custom_target_records: List[Tuple[float, float, int, float, int]] = []
    hook_window_warnings: List[Dict[str, Any]] = []
    for cid in sorted(clip_ids_set):
        it = by_id.get(cid)
        if not it:
            continue
        s_ms, e_ms = parse_script_range_ms(it.get("timestamp", ""))
        canon_ts = f"{ms_to_timestamp(s_ms)}-{ms_to_timestamp(e_ms)}"
        item_vid = int(it.get("video_id", 1) or 1)
        clip_centers_by_id[cid] = round((s_ms + e_ms) / 2000.0, 3)
        if cid in custom_windows:
            _, _, vid_override = custom_windows[cid]
            eff_vid = vid_override if vid_override is not None else item_vid
            if video_id_filter is not None and eff_vid != video_id_filter:
                continue
            custom_target_records.append((s_ms / 1000.0, e_ms / 1000.0, cid, (e_ms - s_ms) / 1000.0, eff_vid))
        else:
            if video_id_filter is not None and item_vid != video_id_filter:
                continue
            rec = (s_ms / 1000.0, e_ms / 1000.0, cid, (e_ms - s_ms) / 1000.0, item_vid)
            target_records_by_vid.setdefault(item_vid, []).append(rec)
            if cid <= 5 or bool(it.get("hook_clip", False)):
                hook_window_warnings.append(
                    {
                        "_id": cid,
                        "video_id": item_vid,
                        "original_timestamp": canon_ts,
                        "reason": "opening_hook_zone_without_custom_window",
                        "message": f"clip _id={cid} 位于冷开场 Hook 区且未指定 --custom-window；若为跨幕倒叙镜头，请传 --custom-window {cid}:<start>-<end>。",
                    }
                )

    needed_vids = sorted(set(target_records_by_vid.keys()) | {rec[4] for rec in custom_target_records})
    missing_vids = [v for v in needed_vids if v not in video_map]
    if missing_vids:
        raise ValueError(
            f"RECHECK_MISSING_VIDEO: target video_id(s) {missing_vids} not found in --video/--videos (available: {sorted(video_map.keys())})"
        )

    pad_sec = max(2.0, float(args.pad))
    merge_gap = max(1.0, float(args.merge_gap))

    clusters: List[Tuple[int, List[Tuple[float, float, int, float, int]]]] = []
    total_regular_targets = 0
    for vid in sorted(target_records_by_vid.keys()):
        recs = sorted(target_records_by_vid[vid], key=lambda x: (x[0], x[2]))
        total_regular_targets += len(recs)
        vid_clusters: List[List[Tuple[float, float, int, float, int]]] = []
        for rec in recs:
            if not vid_clusters or (rec[0] - vid_clusters[-1][-1][1]) > merge_gap:
                vid_clusters.append([rec])
            else:
                vid_clusters[-1].append(rec)
        for cl in vid_clusters:
            clusters.append((vid, cl))

    per_sheet = max(1, int(args.cols) * int(args.rows))
    windows_spec: List[Dict[str, Any]] = []
    window_contexts: Dict[str, Dict[str, Any]] = {}

    eff_voice_rate = _resolve_validation_voice_rate(float(getattr(args, "voice_rate", 0.0) or 0.0), work_dir=script_path.parent)
    eff_expected_cps, eff_p10_cps = _resolve_validation_cps_pair(
        eff_voice_rate,
        expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
        p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
    )

    win_idx = 0
    for rec in sorted(custom_target_records, key=lambda x: x[2]):
        win_idx += 1
        cid, vid = rec[2], rec[4]
        c_start, c_end, _ = custom_windows[cid]
        vid_duration = vid_durations.get(vid, 0.0)
        if vid_duration > 0:
            c_end = min(vid_duration, c_end)
        win_span = max(1.0, c_end - c_start)
        interval = 0.5 if rec[3] < 2.5 else (0.75 if rec[3] < 4.0 else 1.0)
        if win_span > 45.0:
            interval = max(interval, round(win_span / (6 * per_sheet), 2))
        win_name = f"win_{win_idx:02d}_custom_id_{cid}"
        est_frames = int(win_span / interval) + 1
        est_sheets = max(1, (est_frames + per_sheet - 1) // per_sheet)
        if est_sheets > 6:
            interval = max(interval, round(win_span / (6 * per_sheet), 2))
            est_frames = int(win_span / interval) + 1
            est_sheets = max(1, (est_frames + per_sheet - 1) // per_sheet)
        ctx = _build_window_context(
            win_name=win_name,
            start_sec=c_start,
            end_sec=c_end,
            target_clip_ids=[cid],
            script_items=script_items,
            scene_cuts=scene_cuts_by_vid.get(vid, []),
            exclude_ranges=ex_ranges,
            video_id=vid,
            voice_rate=eff_voice_rate,
            expected_cps=eff_expected_cps,
            p10_safe_cps=eff_p10_cps,
            subtitle_blocks_by_vid=sub_spans,
            allow_cross_video_targets=True,
        )
        if len(ctx["target_clips"]) != 1:
            raise ValueError(f"RECHECK_EMPTY_TARGETS: custom window {win_name} resolved {len(ctx['target_clips'])} targets")
        ctx["interval"] = interval
        ctx["custom_window"] = True
        if ctx["footage_deficit_sec"] > 0:
            broll = _load_broll_catalog_candidates(broll_search_dirs, vid, (c_start + c_end) / 2.0)
            if broll:
                ctx["broll_candidates"] = broll
        window_contexts[win_name] = ctx
        windows_spec.append(
            {
                "name": win_name,
                "video_id": vid,
                "clip_ids": [cid],
                "start": c_start,
                "end": c_end,
                "interval": interval,
                "estimated_sheets": est_sheets,
                "custom_window": True,
                "footage_deficit_sec": ctx["footage_deficit_sec"],
            }
        )

    for vid, cluster in clusters:
        win_idx += 1
        c_ids = [r[2] for r in cluster]
        vid_duration = vid_durations.get(vid, 0.0)
        cur_pad = pad_sec
        win_start = max(0.0, round(cluster[0][0] - cur_pad, 2))
        win_end = round(cluster[-1][1] + cur_pad, 2)
        if vid_duration > 0:
            win_end = min(vid_duration, win_end)
        win_span = max(1.0, win_end - win_start)
        min_clip_dur = min(r[3] for r in cluster)
        vid_scene_cuts = scene_cuts_by_vid.get(vid, [])
        win_cuts_count = sum(1 for sec, _ in vid_scene_cuts if win_start <= sec <= win_end)
        cuts_per_sec = win_cuts_count / win_span

        if min_clip_dur < 2.5 or cuts_per_sec >= (1.0 / 2.5):
            interval = 0.5
        elif min_clip_dur < 4.0 or cuts_per_sec >= (1.0 / 4.5):
            interval = 0.75
        else:
            interval = 1.5

        cluster_cats = {str((mismatch_details.get(cid) or {}).get("category") or "MINOR_DRIFT") for cid in c_ids}
        has_wide_cat = bool(cluster_cats & {"WRONG_SCENE", "LORE", "UNUSABLE"})
        has_lore_or_wrong_scene = bool(cluster_cats & {"WRONG_SCENE", "LORE"})

        if not has_wide_cat:
            if interval <= 0.5 and cur_pad > 8.0:
                cur_pad = 8.0
                win_start = max(0.0, round(cluster[0][0] - cur_pad, 2))
                win_end = round(cluster[-1][1] + cur_pad, 2)
                if vid_duration > 0:
                    win_end = min(vid_duration, win_end)
                win_span = max(1.0, win_end - win_start)
            elif interval <= 1.0 and cur_pad > 10.0:
                cur_pad = 10.0
                win_start = max(0.0, round(cluster[0][0] - cur_pad, 2))
                win_end = round(cluster[-1][1] + cur_pad, 2)
                if vid_duration > 0:
                    win_end = min(vid_duration, win_end)
                win_span = max(1.0, win_end - win_start)
        elif cur_pad > 30.0:
            cur_pad = 30.0
            win_start = max(0.0, round(cluster[0][0] - cur_pad, 2))
            win_end = round(cluster[-1][1] + cur_pad, 2)
            if vid_duration > 0:
                win_end = min(vid_duration, win_end)
            win_span = max(1.0, win_end - win_start)

        win_name = f"win_{win_idx:02d}_ids_{c_ids[0]}" if len(c_ids) == 1 else f"win_{win_idx:02d}_ids_{c_ids[0]}_{c_ids[-1]}"
        ctx = _build_window_context(
            win_name=win_name,
            start_sec=win_start,
            end_sec=win_end,
            target_clip_ids=c_ids,
            script_items=script_items,
            scene_cuts=vid_scene_cuts,
            exclude_ranges=ex_ranges,
            video_id=vid,
            voice_rate=eff_voice_rate,
            expected_cps=eff_expected_cps,
            p10_safe_cps=eff_p10_cps,
            subtitle_blocks_by_vid=sub_spans,
        )
        if len(ctx["target_clips"]) != len(c_ids):
            raise ValueError(f"RECHECK_EMPTY_TARGETS: window {win_name} expected {len(c_ids)} targets, got {len(ctx['target_clips'])}")
        if mismatch_details:
            win_mm = {str(cid): mismatch_details[cid] for cid in c_ids if cid in mismatch_details}
            if win_mm:
                ctx["mismatch_details"] = win_mm

        expanded_pad: Optional[float] = None
        needed_sec = float(ctx.get("required_sec") or 0.0)
        ext_free_sec = float(ctx.get("external_free_sec") or 0.0)
        if ctx["footage_deficit_sec"] > 0 or ext_free_sec < needed_sec or has_lore_or_wrong_scene:
            best_ctx = ctx
            best_start, best_end = win_start, win_end
            for exp_pad in (15.0, 30.0, 45.0, 90.0):
                if exp_pad <= cur_pad:
                    continue
                exp_start = max(0.0, round(cluster[0][0] - exp_pad, 2))
                exp_end = round(cluster[-1][1] + exp_pad, 2)
                if vid_duration > 0:
                    exp_end = min(vid_duration, exp_end)
                exp_ctx = _build_window_context(
                    win_name=win_name,
                    start_sec=exp_start,
                    end_sec=exp_end,
                    target_clip_ids=c_ids,
                    script_items=script_items,
                    scene_cuts=vid_scene_cuts,
                    exclude_ranges=ex_ranges,
                    video_id=vid,
                    voice_rate=eff_voice_rate,
                    expected_cps=eff_expected_cps,
                    p10_safe_cps=eff_p10_cps,
                    subtitle_blocks_by_vid=sub_spans,
                )
                deficit_improved = exp_ctx["footage_deficit_sec"] < best_ctx["footage_deficit_sec"] - 0.2
                ext_improved = (
                    (ext_free_sec < needed_sec or has_lore_or_wrong_scene)
                    and float(exp_ctx.get("external_free_sec") or 0.0) > float(best_ctx.get("external_free_sec") or 0.0) + 1.0
                )
                if deficit_improved or ext_improved:
                    best_ctx = exp_ctx
                    best_start, best_end = exp_start, exp_end
                    expanded_pad = exp_pad
                    target_ext_goal = max(needed_sec, 15.0 if has_lore_or_wrong_scene else needed_sec)
                    if best_ctx["footage_deficit_sec"] <= 0 and float(best_ctx.get("external_free_sec") or 0.0) >= target_ext_goal:
                        break
            ctx = best_ctx
            if mismatch_details:
                win_mm = {str(cid): mismatch_details[cid] for cid in c_ids if cid in mismatch_details}
                if win_mm:
                    ctx["mismatch_details"] = win_mm
            win_start, win_end = best_start, best_end
            win_span = max(1.0, win_end - win_start)
            broll = _load_broll_catalog_candidates(broll_search_dirs, vid, (win_start + win_end) / 2.0)
            if broll:
                ctx["broll_candidates"] = broll
        if expanded_pad is not None:
            ctx["expanded_pad_sec"] = expanded_pad

        if win_span > 45.0:
            interval = max(interval, round(win_span / (6 * per_sheet), 2))
        est_frames = int(win_span / interval) + 1
        est_sheets = max(1, (est_frames + per_sheet - 1) // per_sheet)
        if len(c_ids) <= 1 and est_sheets > 6:
            interval = max(interval, round(win_span / (6 * per_sheet), 2))
            est_frames = int(win_span / interval) + 1
            est_sheets = max(1, (est_frames + per_sheet - 1) // per_sheet)
        ctx["interval"] = interval
        window_contexts[win_name] = ctx
        windows_spec.append(
            {
                "name": win_name,
                "video_id": vid,
                "clip_ids": c_ids,
                "start": win_start,
                "end": win_end,
                "interval": interval,
                "estimated_sheets": est_sheets,
                "footage_deficit_sec": ctx["footage_deficit_sec"],
            }
        )

    windows_json_path = out_dir / "recheck_windows.json"
    windows_json_path.write_text(json.dumps({"windows": windows_spec}, ensure_ascii=False, indent=2), encoding="utf-8")

    extracted_by_name: Dict[str, Dict[str, Any]] = {}
    if getattr(args, "extract", False):
        wins_by_vid: Dict[int, List[Dict[str, Any]]] = {}
        for wspec in windows_spec:
            wins_by_vid.setdefault(int(wspec.get("video_id", 1) or 1), []).append(wspec)
        for vid, v_wins in sorted(wins_by_vid.items()):
            ex_res = batch_extract_recheck_sheets(
                video_map[vid],
                v_wins,
                str(out_dir),
                subtitles_path=subtitles_arg or None,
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

    max_sheets = max(1, int(args.max_sheets_per_shard))
    max_workers_cap = max(0, int(getattr(args, "max_workers", 6) or 0))
    shard_groups = _pack_windows_lpt(
        windows_spec,
        max_sheets=max_sheets,
        max_workers=max_workers_cap,
        max_clips=5,
        allow_overflow_shards=True,
        clip_centers=clip_centers_by_id,
    )

    recheck_round = max(1, int(getattr(args, "round", 1) or 1))
    shards_out: List[Dict[str, Any]] = []
    for s_idx, grp in enumerate(shard_groups, start=1):
        shard_path = out_dir / f"recheck_shard_{s_idx}.json"
        shard_sheets: List[str] = []
        shard_cids: List[int] = []
        shard_contexts: List[Dict[str, Any]] = []
        for w in grp:
            shard_cids.extend(w["clip_ids"])
            for sp in w.get("sheets", []):
                if sp not in shard_sheets:
                    shard_sheets.append(sp)
            base_ctx = window_contexts.get(w["name"]) or window_contexts.get(str(w.get("parent_window") or ""))
            if base_ctx is not None:
                if w.get("parent_window"):
                    w_vid = int(w.get("video_id", base_ctx.get("video_id", 1)) or 1)
                    sub_ctx = _build_window_context(
                        win_name=w["name"],
                        start_sec=float(w["start"]),
                        end_sec=float(w["end"]),
                        target_clip_ids=[int(c) for c in w["clip_ids"]],
                        script_items=script_items,
                        scene_cuts=scene_cuts_by_vid.get(w_vid, []),
                        exclude_ranges=ex_ranges,
                        video_id=w_vid,
                        voice_rate=eff_voice_rate,
                        expected_cps=eff_expected_cps,
                        p10_safe_cps=eff_p10_cps,
                        subtitle_blocks_by_vid=sub_spans,
                        allow_cross_video_targets=bool(base_ctx.get("custom_window", False)),
                    )
                    if "interval" in base_ctx:
                        sub_ctx["interval"] = base_ctx["interval"]
                    sub_ctx["sheets"] = w.get("sheets") or base_ctx.get("sheets") or []
                    if sub_ctx["footage_deficit_sec"] > 0:
                        broll = _load_broll_catalog_candidates(
                            broll_search_dirs, w_vid, (float(w["start"]) + float(w["end"])) / 2.0
                        )
                        if broll:
                            sub_ctx["broll_candidates"] = broll
                    shard_contexts.append(sub_ctx)
                else:
                    shard_contexts.append(base_ctx)
        diff_meta = _classify_recheck_shard_difficulty(grp, shard_contexts, recheck_round=recheck_round)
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
        recommended_waves = [shard_ids_list[i : i + max_workers_cap] for i in range(0, len(shard_ids_list), max_workers_cap)]

    plan_payload: Dict[str, Any] = {
        "status": "ok",
        "output_dir": str(out_dir),
        "windows_json": str(windows_json_path),
        "extracted": bool(getattr(args, "extract", False)),
        "target_clip_count": total_regular_targets + len(custom_target_records),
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
    plan_payload["manifest_path"] = str(manifest_path)
    return plan_payload


def cmd_plan_recheck(args: argparse.Namespace) -> None:
    compact = bool(getattr(args, "compact", True))
    plan_payload = plan_recheck_dict(args)
    if compact and plan_payload.get("shards") is not None:
        compact_out: Dict[str, Any] = {
            "status": "ok",
            "output_dir": plan_payload.get("output_dir", ""),
            "windows_json": plan_payload.get("windows_json", ""),
            "manifest_path": plan_payload.get("manifest_path", ""),
            "extracted": plan_payload.get("extracted", False),
            "target_clip_count": plan_payload.get("target_clip_count", 0),
            "window_count": plan_payload.get("window_count", 0),
            "shard_count": plan_payload.get("shard_count", 0),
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
                for s in plan_payload.get("shards", [])
            ],
        }
        if plan_payload.get("recommended_waves") is not None:
            compact_out["recommended_waves"] = plan_payload["recommended_waves"]
        if plan_payload.get("hook_window_warnings"):
            compact_out["hook_window_warnings"] = plan_payload["hook_window_warnings"]
        emit_json(compact_out, compact=True)
        return
    emit_json(plan_payload, compact=compact)


def _normalize_patch_entry(entry: Dict[str, Any]) -> Tuple[str, Optional[List[Dict[str, Any]]]]:
    action = str(entry.get("action") or "").strip().lower()
    if entry.get("delete") or action in {"delete", "remove"}:
        return "delete", None
    rep = entry.get("replace_with")
    if isinstance(rep, list) and rep:
        return "replace", rep
    if action in {"split", "replace"}:
        for alt_key in ("clips", "items"):
            alt = entry.get(alt_key)
            if isinstance(alt, list) and alt:
                return "replace", alt
    return "update", None


def _parse_id_list_spec(raw: Union[str, Sequence[str]]) -> List[int]:
    from narration_core.script_validator import parse_id_list_spec

    return parse_id_list_spec([raw] if isinstance(raw, str) else list(raw or []))


def cmd_apply_patches(args: argparse.Namespace) -> None:
    """Apply Stage 4C patches; H5 errors cleanly on unknown or duplicate _ids instead of silently dropping/overwriting."""
    extract_script_verification_sheets = resolve_override("media_engine", "extract_script_verification_sheets")
    from narration_core.script_validator import ms_to_timestamp, parse_script_range_ms, spoken_equivalent_chars

    compact = bool(getattr(args, "compact", True))
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        emit_json({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1, compact=compact)
    items = extract_script_items(json.loads(script_path.read_text(encoding="utf-8")))
    valid_script_ids = {int(it.get("_id", 0)) for it in items}

    video_name_map: Dict[int, str] = {}
    for it in items:
        ivid = int(it.get("video_id", 1) or 1)
        vname = str(it.get("video_name") or "").strip()
        if vname and ivid not in video_name_map:
            video_name_map[ivid] = vname
    for idx, vp in enumerate(getattr(args, "videos", None) or [], start=1):
        if str(vp or "").strip():
            video_name_map[idx] = Path(vp).name

    skip_missing = bool(getattr(args, "skip_missing", False))
    skipped_missing_patches: List[str] = []
    patch_map: Dict[int, Dict[str, Any]] = {}
    patch_source_by_id: Dict[int, str] = {}
    duplicate_patch_ids: List[int] = []
    unknown_patch_ids: List[int] = []

    for p_arg in args.patches:
        p_path = Path(p_arg).expanduser().resolve()
        if not p_path.exists():
            if skip_missing:
                skipped_missing_patches.append(str(p_arg))
                continue
            emit_json({"status": "error", "message": f"Patch file not found: {p_arg}"}, exit_code=1, compact=compact)
        raw_p = json.loads(p_path.read_text(encoding="utf-8"))
        entries = raw_p.get("patches", raw_p) if isinstance(raw_p, dict) else raw_p
        if not isinstance(entries, list):
            emit_json({"status": "error", "message": f"Patch file {p_arg} must be a list or object with 'patches'"}, exit_code=1, compact=compact)
        for entry in entries:
            raw_cid = entry.get("_id")
            if raw_cid is None:
                raw_cid = entry.get("target_id")
            if raw_cid is None:
                raw_cid = entry.get("clip_id")
            if raw_cid is None:
                emit_json({"status": "error", "message": f"Patch entry in {p_arg} missing _id / target_id / clip_id"}, exit_code=1, compact=compact)
            cid = int(raw_cid)
            if cid not in valid_script_ids:
                if cid not in unknown_patch_ids:
                    unknown_patch_ids.append(cid)
            if cid in patch_map:
                if cid not in duplicate_patch_ids:
                    duplicate_patch_ids.append(cid)
            patch_map[cid] = entry
            patch_source_by_id[cid] = p_path.name

    # H5: Hard-fail on duplicate or unknown _ids instead of silent overwrite/drop
    if duplicate_patch_ids:
        emit_json(
            {
                "status": "error",
                "code": "DUPLICATE_PATCH_ID",
                "duplicate_patch_ids": sorted(duplicate_patch_ids),
                "message": f"DUPLICATE_PATCH_ID: duplicate patch entries found for clip _id(s) {sorted(duplicate_patch_ids)}. Deduplicate patches before apply-patches.",
            },
            exit_code=1,
            compact=compact,
        )
    if unknown_patch_ids:
        emit_json(
            {
                "status": "error",
                "code": "UNKNOWN_PATCH_ID",
                "unknown_patch_ids": sorted(unknown_patch_ids),
                "message": f"UNKNOWN_PATCH_ID: patch references clip _id(s) {sorted(unknown_patch_ids)} not present in {script_path.name}.",
            },
            exit_code=1,
            compact=compact,
        )

    patched_items: List[Dict[str, Any]] = []
    idx_to_orig_cid: List[int] = []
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
            idx_to_orig_cid.append(cid)
            continue
        applied_count += 1
        patch = patch_map[cid]
        kind, rep_clips = _normalize_patch_entry(patch)
        if kind == "delete":
            old_to_new[str(cid)] = []
            deleted_old_ids.append(cid)
            modified_old_ids.append(cid)
            continue
        modified_old_ids.append(cid)
        if kind == "replace" and rep_clips:
            new_ids_for_split: List[int] = []
            orig_vid = int(orig.get("video_id", 1) or 1)
            for sub_clip in rep_clips:
                merged_sub = {
                    "video_id": orig_vid,
                    "video_name": orig.get("video_name", ""),
                    "picture": orig.get("picture", ""),
                    "OST": orig.get("OST", 0),
                    **sub_clip,
                }
                new_vid = int(merged_sub.get("video_id", orig_vid) or orig_vid)
                if new_vid != orig_vid and "video_name" not in sub_clip and new_vid in video_name_map:
                    merged_sub["video_name"] = video_name_map[new_vid]
                elif new_vid in video_name_map and not str(merged_sub.get("video_name") or "").strip():
                    merged_sub["video_name"] = video_name_map[new_vid]
                modified_indices.append(len(patched_items))
                new_ids_for_split.append(len(patched_items) + 1)
                patched_items.append(merged_sub)
                idx_to_orig_cid.append(cid)
            old_to_new[str(cid)] = new_ids_for_split
        else:
            updated = dict(orig)
            orig_vid = int(orig.get("video_id", 1) or 1)
            for key in ("timestamp", "picture", "narration", "OST", "video_id", "video_name"):
                if key in patch and patch[key] is not None:
                    updated[key] = patch[key]
            new_vid = int(updated.get("video_id", orig_vid) or orig_vid)
            if new_vid != orig_vid and (not patch.get("video_name")) and new_vid in video_name_map:
                updated["video_name"] = video_name_map[new_vid]
            modified_indices.append(len(patched_items))
            old_to_new[str(cid)] = [len(patched_items) + 1]
            patched_items.append(updated)
            idx_to_orig_cid.append(cid)

    nudge_tol = float(getattr(args, "auto_nudge_overlaps", 0.0) or 0.0)
    nudged_overlaps: List[Dict[str, Any]] = []
    if nudge_tol > 0:
        tol_ms = int(round(nudge_tol * 1000))
        eff_rate_nudge = _resolve_validation_voice_rate(float(getattr(args, "voice_rate", 0.0) or 0.0), work_dir=script_path.parent)
        _, eff_p10_nudge = _resolve_validation_cps_pair(
            eff_rate_nudge,
            expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
            p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
        )

        def _clip_min_dur_ms(clip_obj: Dict[str, Any]) -> int:
            if int(clip_obj.get("OST", 0)) == 1:
                return 500
            nar = str(clip_obj.get("narration") or "").strip()
            min_s = _min_validator_duration_sec(spoken_equivalent_chars(nar), eff_rate_nudge, p10_safe_cps=eff_p10_nudge)
            return int(round(min_s * 1000))

        def _record_nudged(p_idx: int) -> None:
            if p_idx not in modified_indices:
                modified_indices.append(p_idx)
            orig_c = idx_to_orig_cid[p_idx]
            if orig_c not in modified_old_ids:
                modified_old_ids.append(orig_c)

        by_vid_entries: Dict[int, List[Tuple[int, int, int]]] = {}
        for p_idx, item in enumerate(patched_items):
            vid = int(item.get("video_id", 1) or 1)
            try:
                s_ms, e_ms = parse_script_range_ms(item.get("timestamp", ""))
            except Exception:
                continue
            by_vid_entries.setdefault(vid, []).append((s_ms, e_ms, p_idx))

        for vid, entries_list in by_vid_entries.items():
            entries_list.sort(key=lambda x: (x[0], x[1], x[2]))
            for k in range(len(entries_list) - 1):
                _, _, idx_a = entries_list[k]
                _, _, idx_b = entries_list[k + 1]
                a_item, b_item = patched_items[idx_a], patched_items[idx_b]
                try:
                    as_ms, ae_ms = parse_script_range_ms(a_item.get("timestamp", ""))
                    bs_ms, be_ms = parse_script_range_ms(b_item.get("timestamp", ""))
                except Exception:
                    continue
                overlap_ms = ae_ms - bs_ms
                if 0 < overlap_ms <= tol_ms:
                    a_ost, b_ost = int(a_item.get("OST", 0)), int(b_item.get("OST", 0))
                    can_shrink_a = (a_ost == 0) and ((bs_ms - as_ms) >= _clip_min_dur_ms(a_item))
                    can_shrink_b = (b_ost == 0) and ((be_ms - ae_ms) >= _clip_min_dur_ms(b_item))
                    if a_ost == 0 and b_ost == 1 and can_shrink_a:
                        a_item["timestamp"] = f"{ms_to_timestamp(as_ms)}-{ms_to_timestamp(bs_ms)}"
                        _record_nudged(idx_a)
                        nudged_overlaps.append({"clip_index": idx_a + 1, "adjusted": "end", "overlap_ms": overlap_ms})
                    elif a_ost == 1 and b_ost == 0 and can_shrink_b:
                        b_item["timestamp"] = f"{ms_to_timestamp(ae_ms)}-{ms_to_timestamp(be_ms)}"
                        _record_nudged(idx_b)
                        nudged_overlaps.append({"clip_index": idx_b + 1, "adjusted": "start", "overlap_ms": overlap_ms})
                    elif can_shrink_a:
                        a_item["timestamp"] = f"{ms_to_timestamp(as_ms)}-{ms_to_timestamp(bs_ms)}"
                        _record_nudged(idx_a)
                        nudged_overlaps.append({"clip_index": idx_a + 1, "adjusted": "end", "overlap_ms": overlap_ms})
                    elif can_shrink_b:
                        b_item["timestamp"] = f"{ms_to_timestamp(ae_ms)}-{ms_to_timestamp(be_ms)}"
                        _record_nudged(idx_b)
                        nudged_overlaps.append({"clip_index": idx_b + 1, "adjusted": "start", "overlap_ms": overlap_ms})

    modified_indices.sort()
    renumbered = renumber_script_items(patched_items)
    modified_new_ids = [idx + 1 for idx in modified_indices]

    out_path = Path(args.output).expanduser().resolve()
    remap_dir = Path(args.verify_output_dir).expanduser().resolve() if args.verify_output_dir else out_path.parent
    id_remap_path = remap_dir / "id_remap.json"
    id_remap_payload = {
        "old_item_count": len(items),
        "new_item_count": len(renumbered),
        "old_to_new": old_to_new,
        "modified_old_ids": modified_old_ids,
        "deleted_old_ids": deleted_old_ids,
        "modified_new_ids": modified_new_ids,
    }

    payload: Dict[str, Any] = {
        "status": "ok",
        "output": str(out_path),
        "applied_patch_count": applied_count,
        "item_count": len(renumbered),
        "modified_clip_ids": modified_new_ids,
        "id_remap_path": str(id_remap_path),
    }
    if skipped_missing_patches:
        payload["skipped_missing_patches"] = skipped_missing_patches
    if nudged_overlaps:
        payload["nudged_overlaps"] = nudged_overlaps

    verify_source_items = renumbered
    validation_failed = False
    if args.subtitles:
        val = _validate_and_save_script(
            renumbered,
            subtitles_path=args.subtitles,
            videos=args.videos or [],
            output_path=args.validated_output or "",
            narration_copy_path=args.narration_copy or "",
            strict_copy=bool(getattr(args, "strict_copy", True)) and not bool(getattr(args, "no_strict_copy", False)),
            exclude_ranges_raw=getattr(args, "exclude_ranges", "") or "",
            voice_rate=float(getattr(args, "voice_rate", 0.0) or 0.0),
            expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
            p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
            work_dir=script_path.parent,
        )
        normalized = val.pop("_normalized_items", renumbered)
        payload["validation"] = val
        if val.get("valid"):
            verify_source_items = normalized
        else:
            validation_failed = True

    if validation_failed and out_path == script_path:
        payload["output_written"] = False
        payload["in_place_overwrite_blocked"] = True
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(renumbered, ensure_ascii=False, indent=2), encoding="utf-8")
        remap_dir.mkdir(parents=True, exist_ok=True)
        existing_rounds = [
            int(m.group(1))
            for f in remap_dir.glob("id_remap_r*.json")
            if (m := re.match(r"^id_remap_r(\d+)\.json$", f.name))
        ]
        if not existing_rounds:
            if id_remap_path.exists():
                shutil.copy2(id_remap_path, remap_dir / "id_remap_r1.json")
                next_round = 2
            else:
                next_round = 1
        else:
            next_round = max(existing_rounds) + 1
        round_remap_path = remap_dir / f"id_remap_r{next_round}.json"
        remap_text = json.dumps(id_remap_payload, ensure_ascii=False, indent=2)
        round_remap_path.write_text(remap_text, encoding="utf-8")
        id_remap_path.write_text(remap_text, encoding="utf-8")
        payload["id_remap_round_path"] = str(round_remap_path)
        payload["output_written"] = True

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
            sheets_objs = list(verify_res.get("sheets") or [])
            sheet_paths_list = [s["sheet_path"] for s in sheets_objs]
            recheck_slice_path.write_text(
                json.dumps({"modified_clip_ids": modified_new_ids, "sheet_paths": sheet_paths_list, "clips": mod_clips}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            payload["recheck_slice"] = str(recheck_slice_path)
            payload["recheck_slice_json"] = str(recheck_slice_path)

            recheck_slices_out: List[Dict[str, Any]] = []
            if len(sheets_objs) > 6:
                num_slices = (len(sheets_objs) + 5) // 6
                base_sz = len(sheets_objs) // num_slices
                rem = len(sheets_objs) % num_slices
                by_id_ver = {int(c.get("_id", 0)): c for c in verify_source_items}
                cursor = 0
                for sl_idx in range(1, num_slices + 1):
                    cnt = base_sz + (1 if sl_idx <= rem else 0)
                    chunk = sheets_objs[cursor : cursor + cnt]
                    cursor += cnt
                    sl_sheets = [s["sheet_path"] for s in chunk]
                    sl_cids: List[int] = []
                    seen_c: set[int] = set()
                    for s in chunk:
                        for c in s.get("clips") or []:
                            cid_v = int(c.get("_id", 0))
                            if cid_v and cid_v not in seen_c:
                                seen_c.add(cid_v)
                                sl_cids.append(cid_v)
                    sl_clips = [by_id_ver[cid_v] for cid_v in sl_cids if cid_v in by_id_ver]
                    sl_path = vf_out / f"recheck_slice_{sl_idx}.json"
                    sl_path.write_text(
                        json.dumps({"slice_id": sl_idx, "modified_clip_ids": sl_cids, "sheet_paths": sl_sheets, "clips": sl_clips}, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    recheck_slices_out.append({"slice_id": sl_idx, "slice_json": str(sl_path), "sheet_count": len(sl_sheets), "sheet_paths": sl_sheets, "clip_ids": sl_cids})
            else:
                recheck_slices_out.append({"slice_id": 1, "slice_json": str(recheck_slice_path), "sheet_count": len(sheet_paths_list), "sheet_paths": sheet_paths_list, "clip_ids": modified_new_ids})
            payload["recheck_slices"] = recheck_slices_out
            payload["verify_frames"] = (
                {"clip_count": verify_res.get("clip_count", 0), "sheet_count": verify_res.get("sheet_count", 0), "sheet_paths": sheet_paths_list}
                if compact
                else verify_res
            )

    emit_json(payload, exit_code=1 if validation_failed else 0, compact=compact)
