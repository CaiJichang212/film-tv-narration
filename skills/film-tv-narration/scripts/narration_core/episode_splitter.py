#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Pure-stdlib episode splitter, SRT calibrator, and TF-IDF semantic shard aligner.

Python 3.9+ compatible, zero third-party dependencies, zero `__file__` lookups.
Eliminates duplicate TF-IDF index builds, removes dead `_estimate_paragraph_peak_vms`,
and closes multi-episode `SUBTITLE_OFFSET_UNAPPLIED` bypasses (C1/C1b/C1c).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from .script_validator import (
    _SRT_ARROW_RE,
    _SUB_FILE_HDR_RE,
    _SUB_VIDEO_HDR_RE,
    detect_cameo_soft_exclude_ranges,
    load_scene_cut_entries,
    ms_to_timestamp,
    parse_per_video_float_map,
    parse_time_to_sec,
    read_text_auto_encoding,
    strip_optional_vid_prefix,
)

_CALIBRATED_HEADER_RE = re.compile(
    r"^#\s*(?:Calibrated\s+(?:offset|scale)|Offset\s+applied)\s*:", re.IGNORECASE | re.MULTILINE
)
_PLOT_TS_RANGE_RE = re.compile(
    r"(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?)\s*[-–—~至到]\s*(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?)"
)
_HOOK_TS_RE = re.compile(r"\b(\d{1,2}:\d{2}:\d{2})\b")
_ANCHOR_STOPWORDS = frozenset(
    {
        "这个", "那个", "我们", "他们", "她们", "你们", "一个", "已经", "没有", "因为", "所以", "但是",
        "如果", "就是", "不是", "还是", "可以", "自己", "什么", "怎么", "时候", "突然", "立刻", "直接",
        "随后", "然后", "此时", "原来", "其实", "竟然", "居然", "开始", "终于", "继续", "发现", "知道",
        "看到", "听到", "告诉", "这里", "那里", "现在", "以前", "之后", "之前", "一直", "一样", "这样",
    }
)


def parse_subtitle_blocks_with_video(
    raw_sub: str,
) -> Tuple[List[str], Dict[int, str], List[Tuple[int, int, str]]]:
    """Parse subtitle file preserving '# 视频 N' and '字幕文件:' headers across the entire file."""
    lines = str(raw_sub or "").splitlines()
    header_lines: List[str] = []
    video_headers: Dict[int, str] = {}
    ts_re = re.compile(r"(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})")
    blocks: List[Tuple[int, int, str]] = []
    cur_vid = 1
    i, n = 0, len(lines)

    def _is_meta_line(line_s: str) -> bool:
        return bool(_SUB_VIDEO_HDR_RE.match(line_s) or _SUB_FILE_HDR_RE.match(line_s) or line_s.startswith("#"))

    while i < n:
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        mv = _SUB_VIDEO_HDR_RE.match(s)
        if mv:
            cur_vid = int(mv.group(1))
            video_headers[cur_vid] = s
            header_lines.append(s)
            i += 1
            continue
        if _SUB_FILE_HDR_RE.match(s) or s.startswith("#"):
            header_lines.append(s)
            i += 1
            continue
        if s.isdigit() and i + 1 < n and ts_re.search(lines[i + 1]):
            cue_lines = [s, lines[i + 1].strip()]
            m = ts_re.search(lines[i + 1])
            start_ms = int(round(parse_time_to_sec(m.group(1)) * 1000)) if m else 0
            i += 2
            while i < n:
                nxt = lines[i].strip()
                if not nxt:
                    i += 1
                    break
                if _is_meta_line(nxt) or (nxt.isdigit() and i + 1 < n and ts_re.search(lines[i + 1])) or ts_re.search(nxt):
                    break
                cue_lines.append(nxt)
                i += 1
            blocks.append((cur_vid, start_ms, "\n".join(cue_lines)))
            continue
        m = ts_re.search(s)
        if m:
            start_ms = int(round(parse_time_to_sec(m.group(1)) * 1000))
            cue_lines = [s]
            i += 1
            while i < n:
                nxt = lines[i].strip()
                if not nxt:
                    i += 1
                    break
                if _is_meta_line(nxt) or (nxt.isdigit() and i + 1 < n and ts_re.search(lines[i + 1])) or ts_re.search(nxt):
                    break
                cue_lines.append(nxt)
                i += 1
            blocks.append((cur_vid, start_ms, "\n".join(cue_lines)))
            continue
        if blocks and blocks[-1][0] == cur_vid:
            prev_vid, prev_ms, prev_txt = blocks[-1]
            blocks[-1] = (prev_vid, prev_ms, prev_txt + "\n" + s)
        else:
            blocks.append((cur_vid, 0, s))
        i += 1
    return header_lines, video_headers, blocks


def parse_subtitle_header_and_blocks(raw_sub: str) -> Tuple[List[str], List[Tuple[int, str]]]:
    header_lines, _, blocks_v = parse_subtitle_blocks_with_video(raw_sub)
    return header_lines, [(s_ms, txt) for _, s_ms, txt in blocks_v]


def partition_copy_text(
    raw_copy: str,
    shard_count: int,
    *,
    copy_split_line: int = 0,
    copy_split_lines: Optional[List[int]] = None,
) -> Tuple[List[str], List[int]]:
    lines = raw_copy.splitlines()
    if shard_count <= 1:
        return [raw_copy.strip()], []
    if copy_split_lines and len(copy_split_lines) == shard_count - 1:
        indices = sorted(max(1, min(len(lines), int(ln) - 1)) for ln in copy_split_lines)
        bounds = [0] + indices + [len(lines)]
        return (
            ["\n".join(lines[bounds[i] : bounds[i + 1]]).strip() for i in range(shard_count)],
            [x + 1 for x in indices],
        )
    if shard_count == 2 and copy_split_line and copy_split_line > 1:
        split_idx = min(len(lines), int(copy_split_line) - 1)
        return (
            ["\n".join(lines[:split_idx]).strip(), "\n".join(lines[split_idx:]).strip()],
            [split_idx + 1],
        )
    non_empty = [ln for ln in lines if ln.strip()]
    if len(non_empty) >= shard_count:
        weights = [len(re.sub(r"\s+", "", ln)) for ln in lines]
        total_chars = max(1, sum(weights))
        split_indices: List[int] = []
        acc, next_shard = 0, 1
        for i, w in enumerate(weights):
            acc += w
            while next_shard < shard_count and acc >= (total_chars * next_shard / shard_count):
                idx = min(i + 1, len(lines) - (shard_count - next_shard))
                split_indices.append(
                    idx
                    if (not split_indices or idx > split_indices[-1])
                    else min(len(lines) - 1, split_indices[-1] + 1)
                )
                next_shard += 1
        while len(split_indices) < shard_count - 1:
            split_indices.append(min(len(lines), (split_indices[-1] if split_indices else 0) + 1))
        bounds = [0] + split_indices[: shard_count - 1] + [len(lines)]
        return (
            ["\n".join(lines[bounds[i] : bounds[i + 1]]).strip() for i in range(shard_count)],
            [x + 1 for x in split_indices[: shard_count - 1]],
        )
    sents = [s for s in re.split(r"(?<=[。！？；.!?;])", raw_copy.strip()) if s] or [raw_copy.strip()]
    weights = [len(re.sub(r"\s+", "", s)) for s in sents]
    total_chars = max(1, sum(weights))
    parts_acc: List[List[str]] = [[] for _ in range(shard_count)]
    cur, acc = 0, 0
    for idx, (sent, w) in enumerate(zip(sents, weights)):
        parts_acc[cur].append(sent)
        acc += w
        if cur < shard_count - 1 and (
            acc >= total_chars * (cur + 1) / shard_count
            or (len(sents) - idx - 1) <= (shard_count - cur - 1)
        ):
            cur += 1
    return ["".join(p).strip() for p in parts_acc], []


def extract_anchor_tokens(text: str) -> List[str]:
    tokens: List[str] = [m.lower() for m in re.findall(r"[A-Za-z0-9]{2,}", str(text or ""))]
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", str(text or "")):
        n = len(seg)
        for i in range(n - 1):
            bg = seg[i : i + 2]
            if bg not in _ANCHOR_STOPWORDS:
                tokens.append(bg)
        for i in range(n - 2):
            tokens.append(seg[i : i + 3])
    return tokens


def build_subtitle_tfidf_index(
    parsed_blocks: Sequence[Tuple[int, str]],
    shard_count: int,
    *,
    plot_analysis_text: str = "",
) -> Optional[Dict[str, Any]]:
    """Build subtitle TF-IDF bin index once for reuse across alignment & boundary migration."""
    if len(parsed_blocks) < max(2, shard_count * 2):
        return None
    min_sec = parsed_blocks[0][0] / 1000.0
    max_sec = max(min_sec + 1.0, parsed_blocks[-1][0] / 1000.0)
    span_sec = max_sec - min_sec
    n_bins = max(shard_count * 4, min(60, int(round(span_sec / 35.0)) or shard_count * 4))
    bin_dur = span_sec / float(n_bins)
    bin_tokens: List[Dict[str, float]] = [{} for _ in range(n_bins)]
    for start_ms, block_text in parsed_blocks:
        b = min(n_bins - 1, max(0, int((start_ms / 1000.0 - min_sec) / bin_dur)))
        text_lines = [
            ln for ln in block_text.splitlines() if "-->" not in ln and not ln.strip().isdigit()
        ]
        for tok in extract_anchor_tokens(" ".join(text_lines)):
            bin_tokens[b][tok] = bin_tokens[b].get(tok, 0.0) + 1.0
    if plot_analysis_text:
        for line in plot_analysis_text.splitlines():
            if "|" not in line:
                continue
            m = _PLOT_TS_RANGE_RE.search(line)
            if not m:
                continue
            try:
                s_sec, e_sec = parse_time_to_sec(m.group(1)), parse_time_to_sec(m.group(2))
            except Exception:
                continue
            if e_sec <= s_sec:
                continue
            toks = extract_anchor_tokens(line)
            b0 = min(n_bins - 1, max(0, int((s_sec - min_sec) / bin_dur)))
            b1 = min(n_bins - 1, max(b0, int((e_sec - min_sec) / bin_dur)))
            for b in range(b0, b1 + 1):
                for tok in toks:
                    bin_tokens[b][tok] = bin_tokens[b].get(tok, 0.0) + 2.0
    df: Dict[str, int] = {}
    for bt in bin_tokens:
        for tok in bt:
            df[tok] = df.get(tok, 0) + 1
    if not df:
        return None
    idf = {tok: math.log((n_bins + 1.0) / (cnt + 1.0)) + 1.0 for tok, cnt in df.items()}
    return {
        "min_sec": min_sec,
        "max_sec": max_sec,
        "n_bins": n_bins,
        "bin_dur": bin_dur,
        "bin_tokens": bin_tokens,
        "idf": idf,
    }


def align_copy_shards_to_subtitles(
    copy_parts: Sequence[str],
    parsed_blocks: Sequence[Tuple[int, str]],
    *,
    plot_analysis_text: str = "",
    tfidf_index: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[List[float]], bool]:
    shard_count = len(copy_parts)
    if shard_count < 2 or len(parsed_blocks) < shard_count * 4:
        return None, False
    idx_data = tfidf_index or build_subtitle_tfidf_index(
        parsed_blocks, shard_count, plot_analysis_text=plot_analysis_text
    )
    if not idx_data:
        return None, False
    min_sec = idx_data["min_sec"]
    n_bins = idx_data["n_bins"]
    bin_dur = idx_data["bin_dur"]
    bin_tokens = idx_data["bin_tokens"]
    idf = idx_data["idf"]

    shard_toks: List[Dict[str, float]] = []
    for idx, cp in enumerate(copy_parts):
        t_align = cp
        if idx == 0:
            paras = [p.strip() for p in re.split(r"\n\s*\n", cp.strip()) if p.strip()]
            if len(paras) >= 3:
                t_align = "\n\n".join(paras[1:])
        counts: Dict[str, float] = {}
        for tok in extract_anchor_tokens(t_align):
            if tok in idf:
                counts[tok] = counts.get(tok, 0.0) + 1.0
        shard_toks.append(counts)

    opening_hook_hint = False
    first_paras = [p.strip() for p in re.split(r"\n\s*\n", copy_parts[0].strip()) if p.strip()]
    if len(first_paras) >= 2:
        p1_toks = set(extract_anchor_tokens(first_paras[0])) & set(idf.keys())
        if p1_toks:
            early_hit = sum(
                idf[t]
                for t in p1_toks
                if any(t in bin_tokens[b] for b in range(0, max(1, n_bins // 4)))
            )
            late_hit = sum(
                idf[t]
                for t in p1_toks
                if any(t in bin_tokens[b] for b in range(max(1, n_bins // 2), n_bins))
            )
            if late_hit >= max(6.0, early_hit * 0.75):
                opening_hook_hint = True

    score: List[List[float]] = []
    total_signal = 0.0
    for k in range(shard_count):
        row: List[float] = []
        st = shard_toks[k]
        for b in range(n_bins):
            bt = bin_tokens[b]
            val = sum(min(cnt, bt[tok]) * idf[tok] for tok, cnt in st.items() if tok in bt)
            row.append(val)
            total_signal += val
        score.append(row)
    if total_signal < 5.0:
        return None, opening_hook_hint

    pref = [[0.0] * (n_bins + 1) for _ in range(shard_count)]
    for k in range(shard_count):
        acc = 0.0
        for b in range(n_bins):
            acc += score[k][b]
            pref[k][b + 1] = acc
    min_bins = max(2, n_bins // (shard_count * 3))
    ideal_bins = n_bins / float(shard_count)
    bal_w = (total_signal / max(1.0, float(n_bins * shard_count))) * 0.15
    neg_inf = -1e18
    dp = [[neg_inf] * (n_bins + 1) for _ in range(shard_count + 1)]
    parent = [[-1] * (n_bins + 1) for _ in range(shard_count + 1)]
    dp[0][0] = 0.0
    for k in range(1, shard_count + 1):
        for end_b in range(k * min_bins, n_bins - (shard_count - k) * min_bins + 1):
            best_v, best_p = neg_inf, -1
            for start_b in range((k - 1) * min_bins, end_b - min_bins + 1):
                if dp[k - 1][start_b] <= neg_inf / 2:
                    continue
                cand = (
                    dp[k - 1][start_b]
                    + (pref[k - 1][end_b] - pref[k - 1][start_b])
                    - bal_w * abs((end_b - start_b) - ideal_bins)
                )
                if cand > best_v:
                    best_v, best_p = cand, start_b
            dp[k][end_b], parent[k][end_b] = best_v, best_p
    if dp[shard_count][n_bins] <= neg_inf / 2:
        return None, opening_hook_hint
    cut_bins: List[int] = []
    cur = n_bins
    for k in range(shard_count, 1, -1):
        prev = parent[k][cur]
        cut_bins.append(prev)
        cur = prev
    cut_bins.reverse()
    cuts = [round(min_sec + cb * bin_dur, 2) for cb in cut_bins]
    if any(cuts[i] <= cuts[i - 1] for i in range(1, len(cuts))):
        return None, opening_hook_hint
    return cuts, opening_hook_hint


def transform_srt_timestamps(
    content: str,
    *,
    scale: float = 1.0,
    offset_seconds: float = 0.0,
    scale_by_video: Optional[Dict[int, float]] = None,
    offset_by_video: Optional[Dict[int, float]] = None,
) -> str:
    sc_default = float(scale if scale is not None else 1.0)
    if sc_default <= 0.0:
        raise ValueError(f"Subtitle time scale must be > 0, got {sc_default}")
    sc_map = {int(k): float(v) for k, v in (scale_by_video or {}).items()}
    for v_sc in sc_map.values():
        if v_sc <= 0.0:
            raise ValueError(f"Subtitle time scale must be > 0, got {v_sc}")
    off_default = float(offset_seconds or 0.0)
    off_map = {int(k): float(v) for k, v in (offset_by_video or {}).items()}

    if not sc_map and not off_map and abs(sc_default - 1.0) <= 1e-7 and abs(off_default) <= 1e-6:
        return str(content or "")

    cur_vid = 1
    out_lines: List[str] = []
    for raw_line in str(content or "").splitlines(keepends=True):
        mv = _SUB_VIDEO_HDR_RE.match(raw_line.strip())
        if mv:
            cur_vid = int(mv.group(1))
            out_lines.append(raw_line)
            continue
        sc = sc_map.get(cur_vid, sc_default)
        offset_ms = off_map.get(cur_vid, off_default) * 1000.0
        if (abs(sc - 1.0) <= 1e-7 and abs(offset_ms) <= 1e-3) or not _SRT_ARROW_RE.search(raw_line):
            out_lines.append(raw_line)
            continue

        def _rep(m: re.Match[str], _sc: float = sc, _off_ms: float = offset_ms) -> str:
            s_ms = int(round(parse_time_to_sec(m.group("start")) * 1000))
            e_ms = int(round(parse_time_to_sec(m.group("end")) * 1000))
            dur = max(100, int(round((e_ms - s_ms) * _sc)))
            ns = max(0, int(round(s_ms * _sc + _off_ms)))
            ne = max(ns + min(dur, 100), int(round(e_ms * _sc + _off_ms)))
            if ne <= ns:
                ne = ns + 100
            return f"{ms_to_timestamp(ns)} --> {ms_to_timestamp(ne)}"

        out_lines.append(_SRT_ARROW_RE.sub(_rep, raw_line))
    return "".join(out_lines)


def _is_ep_boundary_ms(val_ms: int, ep_boundaries_ms: Set[int], tol_ms: int = 15) -> bool:
    return any(abs(val_ms - b) <= tol_ms for b in ep_boundaries_ms)


def _check_single_cal_entry(entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if bool(entry.get("auto_applied", False)) or bool(entry.get("applied", False)):
        return None
    raw_off = (
        entry.get("offset_sec")
        if entry.get("offset_sec") is not None
        else entry.get("offset_seconds")
        if entry.get("offset_seconds") is not None
        else entry.get("recommended_offset_seconds")
        if entry.get("recommended_offset_seconds") is not None
        else entry.get("estimated_offset_seconds")
    )
    raw_scale = (
        entry.get("scale")
        if entry.get("scale") is not None
        else entry.get("recommended_scale")
        if entry.get("recommended_scale") is not None
        else entry.get("time_scale")
    )
    off_val = float(raw_off) if raw_off is not None else 0.0
    scale_val = float(raw_scale) if raw_scale is not None else 1.0
    has_cut = bool(entry.get("has_mid_cut", False))
    if abs(off_val) > 0.5 or abs(scale_val - 1.0) > 0.0004 or has_cut:
        return {
            "offset_seconds": off_val,
            "scale": scale_val,
            "has_mid_cut": has_cut,
            "suspected_cuts": entry.get("suspected_cuts", []),
        }
    return None


def detect_unapplied_subtitle_calibration(
    sub_path: Path, raw_sub: str, out_dir: Path
) -> Optional[Dict[str, Any]]:
    """Detect unapplied subtitle calibration across single- or multi-episode manifests (C1/C1b/C1c)."""
    if "_calibrated" in sub_path.stem.lower() or _CALIBRATED_HEADER_RE.search(raw_sub or ""):
        return None
    dirs: List[Path] = []
    for d in (sub_path.parent, out_dir, out_dir.parent):
        try:
            rd = d.resolve()
        except Exception:
            rd = d
        if rd not in dirs:
            dirs.append(rd)
    try:
        sub_resolved = sub_path.resolve()
    except Exception:
        sub_resolved = sub_path
    for d in dirs:
        cal_p = d / "calibration_report.json"
        if cal_p.exists():
            try:
                cdata = json.loads(cal_p.read_text(encoding="utf-8"))
                if not isinstance(cdata, dict):
                    continue
                by_vid = cdata.get("by_video")
                if isinstance(by_vid, dict) and by_vid:
                    for vid_key, entry in sorted(by_vid.items()):
                        if isinstance(entry, dict):
                            hit = _check_single_cal_entry(entry)
                            if hit is not None:
                                hit["video_id"] = vid_key
                                hit["source_path"] = cal_p
                                return hit
                    continue
                pv = cdata.get("post_verify")
                items_list = cdata.get("items")
                skipped_list = cdata.get("skipped")
                is_batch_report = (
                    isinstance(pv, dict)
                    or isinstance(items_list, list)
                    or isinstance(skipped_list, list)
                )
                if is_batch_report:
                    if isinstance(pv, dict):
                        for entry in pv.get("items") or []:
                            if not isinstance(entry, dict):
                                continue
                            hit = _check_single_cal_entry(entry)
                            if hit is not None:
                                hit["source_path"] = cal_p
                                hit["subtitles"] = entry.get("subtitles", "")
                                return hit
                            if bool(entry.get("needs_calibration")):
                                raw_off = (
                                    entry.get("recommended_offset_seconds")
                                    if entry.get("recommended_offset_seconds") is not None
                                    else entry.get("offset_seconds")
                                )
                                raw_sc = (
                                    entry.get("recommended_scale")
                                    if entry.get("recommended_scale") is not None
                                    else entry.get("scale")
                                )
                                return {
                                    "offset_seconds": float(raw_off) if raw_off is not None else 0.0,
                                    "scale": float(raw_sc) if raw_sc is not None else 1.0,
                                    "has_mid_cut": bool(entry.get("has_mid_cut", False)),
                                    "suspected_cuts": entry.get("suspected_cuts", []),
                                    "source_path": cal_p,
                                    "subtitles": entry.get("subtitles", ""),
                                }
                        if int(pv.get("has_mid_cut_count", 0) or 0) > 0:
                            return {
                                "offset_seconds": 0.0,
                                "scale": 1.0,
                                "has_mid_cut": True,
                                "suspected_cuts": [],
                                "source_path": cal_p,
                            }
                        if int(pv.get("needs_calibration_count", 0) or 0) > 0:
                            return {
                                "offset_seconds": 0.0,
                                "scale": 1.0,
                                "has_mid_cut": False,
                                "suspected_cuts": [],
                                "source_path": cal_p,
                            }
                    for entry in skipped_list or []:
                        if not isinstance(entry, dict):
                            continue
                        hit = _check_single_cal_entry(entry)
                        if hit is not None:
                            hit["source_path"] = cal_p
                            hit["subtitles"] = entry.get("subtitles", "")
                            return hit
                        reason_l = str(entry.get("reason") or "").lower()
                        if bool(entry.get("suspected_cuts")) or "mid_episode_cut" in reason_l:
                            return {
                                "offset_seconds": 0.0,
                                "scale": 1.0,
                                "has_mid_cut": True,
                                "suspected_cuts": entry.get("suspected_cuts", []),
                                "source_path": cal_p,
                                "subtitles": entry.get("subtitles", ""),
                            }
                    pv_verified_ok = isinstance(pv, dict) and bool(pv.get("verified_ok"))
                    for entry in items_list or []:
                        if not isinstance(entry, dict):
                            continue
                        is_calibrated_self = False
                        if pv_verified_ok:
                            for cand_key in ("subtitles", "output_path", "path"):
                                cand_val = entry.get(cand_key)
                                if cand_val:
                                    try:
                                        if Path(str(cand_val)).expanduser().resolve() == sub_resolved:
                                            is_calibrated_self = True
                                            break
                                    except Exception:
                                        pass
                        if is_calibrated_self:
                            continue
                        hit = _check_single_cal_entry(entry)
                        if hit is not None:
                            hit["source_path"] = cal_p
                            hit["subtitles"] = entry.get("subtitles") or entry.get("output_path") or entry.get("path") or ""
                            return hit
                    continue
                hit = _check_single_cal_entry(cdata)
                if hit is not None:
                    hit["source_path"] = cal_p
                    return hit
            except Exception as exc:
                print(f"[WARN] Failed to parse calibration report ({cal_p}): {exc}", file=sys.stderr)
    for d in dirs:
        prep_p = d / "stage1_prep_manifest.json"
        if prep_p.exists():
            try:
                pdata = json.loads(prep_p.read_text(encoding="utf-8"))
                est = pdata.get("srt_offset_estimate") or {}
                by_vid = est.get("by_video")
                if isinstance(by_vid, dict) and by_vid:
                    # C1/C1b/C1c: never short-circuit on top-level scalars when by_video exists
                    for vid_key, entry in sorted(by_vid.items()):
                        if isinstance(entry, dict):
                            hit = _check_single_cal_entry(entry)
                            if hit is not None:
                                hit["video_id"] = vid_key
                                hit["source_path"] = prep_p
                                return hit
                    continue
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
                hit = _check_single_cal_entry(est)
                if hit is not None:
                    hit["source_path"] = prep_p
                    return hit
            except Exception as exc:
                print(
                    f"[WARN] Failed to parse stage1 prep manifest ({prep_p}): {exc}",
                    file=sys.stderr,
                )
    return None


def extract_packaging_hook_brief(packaging_path: Path, out_dir: Path) -> Dict[str, Any]:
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
            m_title = re.match(r"^[-*]?\s*[*_` \t]*Selected Title[*_` \t]*[:：]\s*(.+)$", s, re.IGNORECASE)
            if m_title and not selected_title:
                selected_title = m_title.group(1).strip().strip("`*_ ")
                continue
            m_thumb = re.match(r"^[-*]?\s*[*_` \t]*Selected Thumbnail Text[*_` \t]*[:：]\s*(.+)$", s, re.IGNORECASE)
            if m_thumb and not selected_thumb:
                selected_thumb = m_thumb.group(1).strip().strip("`*_ ")
                continue
            m_cov = re.match(r"^[-*]?\s*[*_` \t]*Selected Cover Timestamps[*_` \t]*[:：]\s*(.+)$", s, re.IGNORECASE)
            if m_cov:
                _add_ts(m_cov.group(1))
                continue
            m_sec = re.match(r"^[-*]?\s*[*_` \t]*keep_secret[*_` \t]*[:：]\s*(.+)$", s, re.IGNORECASE)
            if m_sec:
                _add_secret(m_sec.group(1))
                continue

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
        lines.append(
            "- Suggested Hook / Cover Visual Timestamps: "
            + ", ".join(f"`{t}`" for t in hook_timestamps)
        )
    else:
        lines.append(
            "- Suggested Hook / Cover Visual Timestamps: (none explicitly listed; anchor from opening hook copy)"
        )
    if keep_secret:
        lines.append(
            "- Spoiler Redlines (`keep_secret` — do NOT spoil in opening Hook visuals): "
            + ", ".join(keep_secret[:12])
        )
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


def cmd_split_episode(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    sub_path = Path(args.subtitles).expanduser().resolve()
    if not sub_path.exists():
        emit_fn({"status": "error", "message": f"Subtitles file not found: {args.subtitles}"}, 1)
        return
    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_sub = read_text_auto_encoding(sub_path)
    apply_offset = getattr(args, "apply_offset", None)
    apply_scale = getattr(args, "apply_scale", None)
    ignore_offset_check = bool(getattr(args, "ignore_offset_check", False))
    calibrated_sub_path = ""
    applied_offset_sec: Optional[float] = None
    applied_offset_by_vid: Dict[int, float] = {}
    applied_scale_val: Optional[float] = None
    applied_scale_by_vid: Dict[int, float] = {}

    off_scalar, off_by_vid = parse_per_video_float_map(apply_offset, default_scalar=0.0)
    sc_scalar, sc_by_vid = parse_per_video_float_map(apply_scale, default_scalar=1.0)
    has_explicit_off = abs(off_scalar) > 1e-6 or any(abs(v) > 1e-6 for v in off_by_vid.values())
    has_explicit_scale = abs(sc_scalar - 1.0) > 1e-7 or any(
        abs(v - 1.0) > 1e-7 for v in sc_by_vid.values()
    )
    if has_explicit_off or has_explicit_scale:
        applied_offset_sec = round(off_scalar, 3)
        applied_offset_by_vid = {k: round(v, 3) for k, v in off_by_vid.items()}
        applied_scale_val = round(sc_scalar, 6)
        applied_scale_by_vid = {k: round(v, 6) for k, v in sc_by_vid.items()}
        off_desc = (
            ",".join(f"{k}:{v:+.2f}s" for k, v in sorted(applied_offset_by_vid.items()))
            if applied_offset_by_vid
            else f"{applied_offset_sec:+.2f}s"
        )
        sc_desc = (
            ",".join(f"{k}:{v:.6f}" for k, v in sorted(applied_scale_by_vid.items()))
            if applied_scale_by_vid
            else f"{applied_scale_val:.6f}"
        )
        cal_hdr = (
            f"# Calibrated offset: {off_desc} | scale: {sc_desc} (source: {sub_path.name})\n"
            if has_explicit_scale
            else f"# Calibrated offset: {off_desc} (source: {sub_path.name})\n"
        )
        raw_sub = cal_hdr + transform_srt_timestamps(
            raw_sub,
            scale=sc_scalar,
            offset_seconds=off_scalar,
            scale_by_video=sc_by_vid,
            offset_by_video=off_by_vid,
        )
        target_cal = sub_path.parent / "combined_subtitles_calibrated.txt"
        try:
            target_cal.write_text(raw_sub, encoding="utf-8")
        except OSError:
            target_cal = out_dir / "combined_subtitles_calibrated.txt"
            target_cal.write_text(raw_sub, encoding="utf-8")
        calibrated_sub_path = str(target_cal)
    elif not ignore_offset_check:
        cal_info = detect_unapplied_subtitle_calibration(sub_path, raw_sub, out_dir)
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
            emit_fn(
                {
                    "status": "error",
                    "code": "SUBTITLE_OFFSET_UNAPPLIED",
                    "detected_offset_seconds": round(det_off, 3),
                    "detected_scale": round(det_scale, 6),
                    "has_mid_cut": has_cut,
                    "suspected_cuts": cal_info.get("suspected_cuts", []),
                    "calibration_source": str(meta_p),
                    "message": (
                        f"Detected suspected mid-episode video cut(s) in {meta_p.name}; {sub_path.name} requires segmented alignment."
                        if has_cut
                        else f"Detected unapplied subtitle calibration in {meta_p.name} (offset={det_off:+.2f}s, scale={det_scale:.6f}), but {sub_path.name} is not calibrated."
                    ),
                    "hint": (
                        "Inspect suspected_cuts via `film-narration audit-subtitles`, fix subtitle segments first, or pass --ignore-offset-check if already aligned."
                        if has_cut
                        else f"Re-run split-episode with {hint_cmd} to generate combined_subtitles_calibrated.txt automatically (or pass --ignore-offset-check if already calibrated)."
                    ),
                },
                1,
            )
            return

    header_lines, video_headers, blocks_with_vid = parse_subtitle_blocks_with_video(raw_sub)
    soft_exclude_ranges = detect_cameo_soft_exclude_ranges(raw_sub)

    video_ids: List[int] = []
    for vid, _, _ in blocks_with_vid:
        if vid not in video_ids:
            video_ids.append(vid)
    if not video_ids:
        video_ids = [1]
    multi_ep = len(video_ids) > 1
    ep_max_ms: Dict[int, int] = {
        vid: max((s_ms for v, s_ms, _ in blocks_with_vid if v == vid), default=0)
        for vid in video_ids
    }
    ep_base_ms: Dict[int, int] = {}
    _cursor_vms = 0
    for vid in video_ids:
        ep_base_ms[vid] = _cursor_vms
        _cursor_vms += ep_max_ms[vid] + 1000

    virtual_blocks: List[Tuple[int, str]] = [
        (ep_base_ms[vid] + s_ms, txt) for vid, s_ms, txt in blocks_with_vid
    ]
    virtual_blocks_full: List[Tuple[int, int, int, str]] = [
        (ep_base_ms[vid] + s_ms, vid, s_ms, txt) for vid, s_ms, txt in blocks_with_vid
    ]

    def _vms_to_vid_local(vms: int) -> Tuple[int, int]:
        chosen_vid = video_ids[0]
        for vid in video_ids:
            if ep_base_ms[vid] <= vms:
                chosen_vid = vid
            else:
                break
        return chosen_vid, max(0, vms - ep_base_ms[chosen_vid])

    def _fmt_vms(vms: int) -> str:
        vid, local_ms = _vms_to_vid_local(vms)
        return f"{vid}:{ms_to_timestamp(local_ms)}" if multi_ep else ms_to_timestamp(local_ms)

    def _parse_cut_to_vms(tok: str) -> float:
        t = str(tok or "").strip()
        if multi_ep and (":" in t or "@" in t):
            allow_colon = t.count(":") >= 3
            c_vid, c_time = strip_optional_vid_prefix(t, allow_colon_vid=allow_colon)
            if c_vid is not None and c_vid in ep_base_ms:
                return (ep_base_ms[c_vid] + int(round(parse_time_to_sec(c_time) * 1000))) / 1000.0
        return parse_time_to_sec(t)

    hook_brief_info: Optional[Dict[str, Any]] = None
    packaging_arg = getattr(args, "packaging", "") or ""
    if packaging_arg:
        pkg_path = Path(packaging_arg).expanduser().resolve()
        if not pkg_path.exists():
            emit_fn({"status": "error", "message": f"Packaging file not found: {packaging_arg}"}, 1)
            return
        hook_brief_info = extract_packaging_hook_brief(pkg_path, out_dir)

    raw_copy, total_copy_chars = "", 0
    if getattr(args, "copy", ""):
        cp = Path(args.copy).expanduser().resolve()
        if not cp.exists():
            emit_fn({"status": "error", "message": f"Narration copy file not found: {args.copy}"}, 1)
            return
        raw_copy = cp.read_text(encoding="utf-8")
        total_copy_chars = len(re.sub(r"\s+", "", raw_copy))
    plot_arg = getattr(args, "plot_analysis", "") or ""
    plot_text = (
        Path(plot_arg).expanduser().resolve().read_text(encoding="utf-8")
        if (plot_arg and Path(plot_arg).expanduser().exists())
        else ""
    )
    read_buffer_sec = max(0.0, float(getattr(args, "read_buffer", 45.0) or 0.0))

    explicit_cuts: Optional[List[float]] = None
    if (getattr(args, "cut_points", "") or "").strip():
        explicit_cuts = sorted(_parse_cut_to_vms(t) for t in args.cut_points.split(",") if t.strip())
        shard_count = len(explicit_cuts) + 1
    elif (getattr(args, "midpoint", "") or "").strip() and int(getattr(args, "shards", 0) or 0) in (0, 2):
        explicit_cuts = [_parse_cut_to_vms(args.midpoint)]
        shard_count = 2
    else:
        req_shards = int(getattr(args, "shards", 0) or 0)
        shard_count = max(2, req_shards) if req_shards > 0 else (4 if total_copy_chars > 3000 else 2)

    copy_parts: List[str] = []
    copy_paths: List[Path] = []
    split_lines_out: List[int] = []
    manual_lines: Optional[List[int]] = None
    if getattr(args, "copy", ""):
        manual_lines = [
            int(x.strip()) for x in (getattr(args, "copy_split_lines", "") or "").split(",") if x.strip()
        ] or None
        copy_parts, split_lines_out = partition_copy_text(
            raw_copy,
            shard_count,
            copy_split_line=int(getattr(args, "copy_split_line", 0) or 0),
            copy_split_lines=manual_lines,
        )

    # Build subtitle TF-IDF index ONCE for both alignment and boundary migration
    tfidf_index: Optional[Dict[str, Any]] = None
    if copy_parts and virtual_blocks:
        tfidf_index = build_subtitle_tfidf_index(
            virtual_blocks,
            shard_count,
            plot_analysis_text=plot_text if len(video_ids) == 1 else "",
        )

    alignment_mode, opening_hook_hint = "explicit", False
    if explicit_cuts is not None:
        cut_points_sec = explicit_cuts
    else:
        aligned_cuts = None
        if copy_parts and virtual_blocks:
            aligned_cuts, opening_hook_hint = align_copy_shards_to_subtitles(
                copy_parts,
                virtual_blocks,
                plot_analysis_text=plot_text if len(video_ids) == 1 else "",
                tfidf_index=tfidf_index,
            )
        if aligned_cuts is not None:
            cut_points_sec, alignment_mode = aligned_cuts, "semantic_anchor"
        else:
            alignment_mode = "uniform"
            if virtual_blocks and len(virtual_blocks) >= shard_count:
                cut_points_sec = [
                    round(
                        virtual_blocks[
                            max(1, min(len(virtual_blocks) - 1, int(round(len(virtual_blocks) * k / shard_count))))
                        ][0]
                        / 1000.0,
                        2,
                    )
                    for k in range(1, shard_count)
                ]
            else:
                max_sec = (virtual_blocks[-1][0] / 1000.0) if virtual_blocks else float(shard_count * 60)
                cut_points_sec = [round(max_sec * k / shard_count, 2) for k in range(1, shard_count)]

    snapped_ep_boundary = False
    if len(video_ids) == 2 and shard_count == 4 and alignment_mode != "explicit":
        ep2_boundary_sec = round(ep_base_ms[video_ids[1]] / 1000.0, 2)
        cut_points_sec[1] = ep2_boundary_sec
        if cut_points_sec[0] >= ep2_boundary_sec:
            cut_points_sec[0] = round(ep2_boundary_sec * 0.5, 2)
        if cut_points_sec[2] <= ep2_boundary_sec:
            ep2_dur_sec = max(60.0, ep_max_ms[video_ids[1]] / 1000.0)
            cut_points_sec[2] = round(ep2_boundary_sec + ep2_dur_sec * 0.5, 2)
        snapped_ep_boundary = True

    ep_boundaries_ms = {ep_base_ms[vid] for vid in video_ids[1:]}
    migrated_paragraphs: List[Dict[str, Any]] = []
    shard_coverages_detail: List[Dict[str, Any]] = []
    shard_coverages: List[float] = [1.0] * shard_count
    drift_warning: Optional[Dict[str, Any]] = None
    _lore_para_re = re.compile(r"^\s*\[LORE(?:_BROLL)?\]", re.IGNORECASE)

    if copy_parts and tfidf_index is not None:
        v_min_s = tfidf_index["min_sec"]
        v_max_s = tfidf_index["max_sec"]
        n_b = tfidf_index["n_bins"]
        b_dur = tfidf_index["bin_dur"]
        b_toks = tfidf_index["bin_tokens"]
        sub_idf = tfidf_index["idf"]

        def _para_peak_sec(para_text: str) -> Optional[float]:
            ptoks = set(extract_anchor_tokens(para_text)) & set(sub_idf.keys())
            if not ptoks:
                return None
            best_b = -1
            best_score = 0.0
            for bi in range(n_b):
                sc = sum(sub_idf[t] for t in ptoks if t in b_toks[bi])
                if sc > best_score:
                    best_score = sc
                    best_b = bi
            if best_b < 0 or best_score < 2.0:
                return None
            return v_min_s + (best_b + 0.5) * b_dur

        has_explicit_split = (
            (explicit_cuts is not None)
            or bool(manual_lines)
            or bool(int(getattr(args, "copy_split_line", 0) or 0))
        )
        if not has_explicit_split:
            for k in range(shard_count - 1):
                paras = [p.strip() for p in re.split(r"\n\s*\n", copy_parts[k].strip()) if p.strip()]
                next_paras = [p.strip() for p in re.split(r"\n\s*\n", copy_parts[k + 1].strip()) if p.strip()]
                b_sec = cut_points_sec[k]
                moved_fwd: List[str] = []
                if len(paras) > 2:
                    for _step in range(2):
                        if len(paras) <= 1:
                            break
                        peak = _para_peak_sec(paras[-1])
                        if peak is not None and peak > b_sec + 30.0:
                            moved_fwd.insert(0, paras.pop())
                        else:
                            break
                if moved_fwd:
                    copy_parts[k] = "\n\n".join(paras)
                    next_paras = moved_fwd + next_paras
                    copy_parts[k + 1] = "\n\n".join(next_paras)
                    if not (snapped_ep_boundary and k == 1):
                        tail_peak = _para_peak_sec(paras[-1]) if paras else None
                        head_peak = _para_peak_sec(moved_fwd[0])
                        if tail_peak is not None and head_peak is not None and tail_peak < head_peak:
                            lo_lim = (cut_points_sec[k - 1] + 5.0) if k > 0 else (v_min_s + 5.0)
                            hi_lim = (
                                (cut_points_sec[k + 1] - 5.0)
                                if (k + 1 < len(cut_points_sec))
                                else (v_max_s - 5.0)
                            )
                            refreshed = round(max(lo_lim, min(hi_lim, (tail_peak + head_peak) / 2.0)), 2)
                            if lo_lim < refreshed < hi_lim:
                                cut_points_sec[k] = refreshed
                    migrated_paragraphs.append(
                        {
                            "from_shard": k + 1,
                            "to_shard": k + 2,
                            "migrated_count": len(moved_fwd),
                            "new_cut_sec": cut_points_sec[k],
                        }
                    )
                else:
                    moved_back: List[str] = []
                    if len(next_paras) > 2:
                        for _step in range(2):
                            if len(next_paras) <= 1:
                                break
                            peak = _para_peak_sec(next_paras[0])
                            if peak is not None and peak < b_sec - 30.0:
                                moved_back.append(next_paras.pop(0))
                            else:
                                break
                    if moved_back:
                        paras = paras + moved_back
                        copy_parts[k] = "\n\n".join(paras)
                        copy_parts[k + 1] = "\n\n".join(next_paras)
                        if not (snapped_ep_boundary and k == 1):
                            tail_peak = _para_peak_sec(paras[-1]) if paras else None
                            head_peak = _para_peak_sec(next_paras[0]) if next_paras else None
                            if tail_peak is not None and head_peak is not None and tail_peak < head_peak:
                                lo_lim = (cut_points_sec[k - 1] + 5.0) if k > 0 else (v_min_s + 5.0)
                                hi_lim = (
                                    (cut_points_sec[k + 1] - 5.0)
                                    if (k + 1 < len(cut_points_sec))
                                    else (v_max_s - 5.0)
                                )
                                refreshed = round(max(lo_lim, min(hi_lim, (tail_peak + head_peak) / 2.0)), 2)
                                if lo_lim < refreshed < hi_lim:
                                    cut_points_sec[k] = refreshed
                        migrated_paragraphs.append(
                            {
                                "from_shard": k + 2,
                                "to_shard": k + 1,
                                "migrated_count": len(moved_back),
                                "new_cut_sec": cut_points_sec[k],
                            }
                        )

        cut_points_ms_check = [int(round(sec * 1000)) for sec in cut_points_sec]
        buf_ms_check = int(round(read_buffer_sec * 1000))
        min_cov = float(getattr(args, "min_coverage", 0.50))
        drifted_shards: List[Dict[str, Any]] = []
        warn_shards: List[Dict[str, Any]] = []
        for k in range(shard_count):
            if k > 0:
                c_lo = cut_points_ms_check[k - 1]
                w_lo = c_lo if _is_ep_boundary_ms(c_lo, ep_boundaries_ms) else max(0, c_lo - buf_ms_check)
            else:
                w_lo = 0
            if k < len(cut_points_ms_check):
                c_hi = cut_points_ms_check[k]
                w_hi = c_hi if _is_ep_boundary_ms(c_hi, ep_boundaries_ms) else (c_hi + buf_ms_check)
            else:
                w_hi = 10**12
            shard_sub_toks: Set[str] = set()
            for v_ms, b_txt in virtual_blocks:
                if w_lo <= v_ms < w_hi:
                    t_lines = [
                        ln for ln in b_txt.splitlines() if "-->" not in ln and not ln.strip().isdigit()
                    ]
                    shard_sub_toks.update(extract_anchor_tokens(" ".join(t_lines)))
            p_list = [p.strip() for p in re.split(r"\n\s*\n", copy_parts[k].strip()) if p.strip()]
            if k == 0 and opening_hook_hint and len(p_list) >= 2:
                p_list = p_list[1:]
            p_list = [p for p in p_list if not _lore_para_re.match(p)]
            cp_text = "\n\n".join(p_list)
            cp_grounded = set(extract_anchor_tokens(cp_text)) & set(sub_idf.keys())
            if len(cp_grounded) >= 3:
                denom = sum(sub_idf[t] for t in cp_grounded)
                numer = sum(sub_idf[t] for t in cp_grounded if t in shard_sub_toks)
                cov = round(numer / max(1e-6, denom), 4)
            else:
                cov = 1.0
            shard_coverages[k] = cov
            cov_entry = {"shard_id": k + 1, "coverage": cov, "grounded_anchors": len(cp_grounded)}
            shard_coverages_detail.append(cov_entry)
            if len(cp_grounded) >= 3 and cov < min_cov:
                drifted_shards.append(cov_entry)
            elif len(cp_grounded) >= 3 and cov < 0.75:
                warn_shards.append(cov_entry)

        if drifted_shards and not has_explicit_split:
            emit_fn(
                {
                    "status": "error",
                    "code": "SHARD_BOUNDARY_DRIFT",
                    "min_coverage": min_cov,
                    "shard_coverages": shard_coverages_detail,
                    "drifted_shards": drifted_shards,
                    "cut_points_seconds": [round(s, 2) for s in cut_points_sec],
                    "message": (
                        f"SHARD_BOUNDARY_DRIFT: copy-to-subtitle anchor coverage fell below {min_cov:.2f} on shard(s) "
                        f"{[d['shard_id'] for d in drifted_shards]} ({drifted_shards}). "
                        "Inspect subtitle multi-episode boundaries or pass explicit --cut-points / --copy-split-lines."
                    ),
                },
                1,
            )
            return
        elif drifted_shards and has_explicit_split:
            drift_warning = {
                "code": "SHARD_BOUNDARY_DRIFT_WARN",
                "min_coverage": min_cov,
                "explicit_split_override": True,
                "drifted_shards": drifted_shards,
                "warn_shards": warn_shards,
                "message": (
                    f"Shard copy-to-subtitle coverage fell below {min_cov:.2f} on "
                    f"{[d['shard_id'] for d in drifted_shards]}, downgraded to warning due to explicit --cut-points / --copy-split-lines."
                ),
            }
        elif warn_shards:
            drift_warning = {
                "code": "SHARD_BOUNDARY_DRIFT_WARN",
                "min_coverage": min_cov,
                "warn_shards": warn_shards,
                "message": (
                    f"Shard copy-to-subtitle coverage in warning band [{min_cov:.2f}, 0.75) on shard(s) "
                    f"{[d['shard_id'] for d in warn_shards]}."
                ),
            }

    cut_points_ms = [int(round(sec * 1000)) for sec in cut_points_sec]
    buf_ms = int(round(read_buffer_sec * 1000))
    sub_buckets: List[List[Tuple[int, str]]] = [[] for _ in range(shard_count)]
    core_counts = [0] * shard_count
    core_vids: List[Set[int]] = [set() for _ in range(shard_count)]
    for vms, vid, _local_ms, _block_text in virtual_blocks_full:
        owner = 0
        while owner < len(cut_points_ms) and vms >= cut_points_ms[owner]:
            owner += 1
        core_counts[owner] += 1
        core_vids[owner].add(vid)
    for vms, vid, _local_ms, block_text in virtual_blocks_full:
        for k in range(shard_count):
            if k > 0:
                c_lo = cut_points_ms[k - 1]
                w_lo = c_lo if _is_ep_boundary_ms(c_lo, ep_boundaries_ms) else max(0, c_lo - buf_ms)
            else:
                w_lo = 0
            if k < len(cut_points_ms):
                c_hi = cut_points_ms[k]
                w_hi = c_hi if _is_ep_boundary_ms(c_hi, ep_boundaries_ms) else (c_hi + buf_ms)
            else:
                w_hi = 10**12
            if w_lo <= vms < w_hi and (not core_vids[k] or vid in core_vids[k]):
                sub_buckets[k].append((vid, block_text))

    if copy_parts:
        for k, c_text in enumerate(copy_parts):
            p = out_dir / f"copy_part{k + 1}.txt"
            p.write_text(c_text + ("\n" if c_text else ""), encoding="utf-8")
            copy_paths.append(p)

    global_headers = [h for h in header_lines if not _SUB_VIDEO_HDR_RE.match(h)]
    sub_paths: List[Path] = []
    for k in range(shard_count):
        sp = out_dir / f"subtitles_part{k + 1}.txt"
        w_start_str = (
            _fmt_vms(cut_points_ms[k - 1])
            if k > 0
            else (_fmt_vms(0) if multi_ep else "00:00:00,000")
        )
        w_end_str = _fmt_vms(cut_points_ms[k]) if k < len(cut_points_ms) else "END"
        note = (
            f"# Write range: {w_start_str}-{w_end_str} (includes +/-{read_buffer_sec:.0f}s read-only context buffer)\n"
            if buf_ms > 0
            else ""
        )
        w_lo_ms = cut_points_ms[k - 1] if k > 0 else 0
        w_hi_ms = cut_points_ms[k] if k < len(cut_points_ms) else 10**12
        shard_soft = [
            r
            for r in soft_exclude_ranges
            if (ep_base_ms.get(r["video_id"], 0) + r["start_ms"]) < w_hi_ms
            and (ep_base_ms.get(r["video_id"], 0) + r["end_ms"]) > w_lo_ms
        ]
        if shard_soft:
            note += "# Soft exclude (cameo/credits): " + ", ".join(r["range"] for r in shard_soft) + "\n"
        if k == 0 and hook_brief_info:
            note += f"# Hook brief (sm-part-1): {hook_brief_info['hook_brief_path']}\n"
            if hook_brief_info.get("hook_timestamps"):
                note += "# Suggested hook timestamps: " + ", ".join(hook_brief_info["hook_timestamps"]) + "\n"
        body_chunks: List[str] = []
        last_emitted_vid: Optional[int] = None
        for b_vid, b_txt in sub_buckets[k]:
            if b_vid != last_emitted_vid:
                vhdr = video_headers.get(b_vid)
                if vhdr:
                    body_chunks.append(vhdr)
                last_emitted_vid = b_vid
            body_chunks.append(b_txt)
        prefix = ("\n".join(global_headers) + "\n\n") if global_headers else ""
        body = "\n\n".join(body_chunks)
        sp.write_text(prefix + note + ("\n" if note and body else "") + body + ("\n" if body else ""), encoding="utf-8")
        sub_paths.append(sp)

    scene_cut_paths: List[str] = []
    sc_arg = getattr(args, "scene_cuts", "") or ""
    if sc_arg and Path(sc_arg).expanduser().exists():
        sc_p = Path(sc_arg).expanduser().resolve()
        cuts_by_vid = load_scene_cut_entries(sc_p)
        all_v_cuts: List[Tuple[float, int, str]] = []
        for vid in sorted(cuts_by_vid.keys()):
            base_s = ep_base_ms.get(vid, 0) / 1000.0
            for sec, line in cuts_by_vid[vid]:
                all_v_cuts.append((base_s + sec, vid, line))
        for k in range(shard_count):
            lo = (cut_points_sec[k - 1] - max(2.0, read_buffer_sec)) if k > 0 else 0.0
            hi = (
                (cut_points_sec[k] + max(2.0, read_buffer_sec))
                if k < len(cut_points_sec)
                else float("inf")
            )
            matched_cuts = [
                (vid, line)
                for vsec, vid, line in all_v_cuts
                if lo <= vsec <= hi and (not core_vids[k] or vid in core_vids[k])
            ]
            sc_lines: List[str] = []
            last_sc_vid: Optional[int] = None
            for vid, line in matched_cuts:
                if multi_ep and vid != last_sc_vid:
                    sc_lines.append(f"# Scene cuts for video {vid}")
                    last_sc_vid = vid
                sc_lines.append(line)
            out_sc = out_dir / f"scene_cuts_part{k + 1}.txt"
            hdr = (
                f"# Scene cuts part {k + 1}/{shard_count} ({lo:.1f}s - {hi:.1f}s, total={len(matched_cuts)})"
                if hi != float("inf")
                else f"# Scene cuts part {k + 1}/{shard_count} ({lo:.1f}s - end, total={len(matched_cuts)})"
            )
            out_sc.write_text("\n".join([hdr, *sc_lines]) + "\n", encoding="utf-8")
            scene_cut_paths.append(str(out_sc))

    shards_meta: List[Dict[str, Any]] = []
    for k in range(shard_count):
        w_start_s = round(cut_points_sec[k - 1], 2) if k > 0 else 0.0
        w_end_s = round(cut_points_sec[k], 2) if k < len(cut_points_sec) else None
        w_lo_ms = cut_points_ms[k - 1] if k > 0 else 0
        w_hi_ms = cut_points_ms[k] if k < len(cut_points_ms) else 10**12
        w_start_fmt = _fmt_vms(w_lo_ms) if (k > 0 or multi_ep) else "00:00:00,000"
        w_end_fmt = _fmt_vms(w_hi_ms) if k < len(cut_points_ms) else "END"
        shard_vids = sorted({b_vid for b_vid, _ in sub_buckets[k]})
        entry: Dict[str, Any] = {
            "shard_id": k + 1,
            "start_seconds": w_start_s,
            "end_seconds": w_end_s,
            "write_range": f"{w_start_fmt}-{w_end_fmt}",
            "video_ids": shard_vids,
            "read_buffer_seconds": read_buffer_sec,
            "subtitles_path": str(sub_paths[k]),
            "subtitle_blocks": core_counts[k],
            "buffered_subtitle_blocks": len(sub_buckets[k]),
            "keyword_coverage": shard_coverages[k],
            "soft_exclude_ranges": [
                r
                for r in soft_exclude_ranges
                if (ep_base_ms.get(r["video_id"], 0) + r["start_ms"]) < w_hi_ms
                and (ep_base_ms.get(r["video_id"], 0) + r["end_ms"]) > w_lo_ms
            ],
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
        "video_ids": video_ids,
        "multi_episode": multi_ep,
        "alignment_mode": alignment_mode,
        "snapped_episode_boundary": snapped_ep_boundary,
        "migrated_paragraphs": migrated_paragraphs,
        "opening_hook_hint": bool(
            opening_hook_hint or (hook_brief_info and hook_brief_info.get("hook_timestamps"))
        ),
        "read_buffer_seconds": read_buffer_sec,
        "cut_points_seconds": [round(s, 2) for s in cut_points_sec],
        "total_subtitle_blocks": len(virtual_blocks),
        "soft_exclude_ranges": soft_exclude_ranges,
        "shard_coverages": shard_coverages_detail,
        "shards": shards_meta,
    }
    if drift_warning is not None:
        payload["drift_warning"] = drift_warning
    if hook_brief_info:
        payload["hook_brief_path"] = hook_brief_info["hook_brief_path"]
        payload["hook_timestamps"] = hook_brief_info["hook_timestamps"]
    if calibrated_sub_path:
        payload["calibrated_subtitles_path"] = calibrated_sub_path
        payload["applied_offset_seconds"] = applied_offset_sec
        if applied_offset_by_vid:
            payload["applied_offset_by_video"] = applied_offset_by_vid
        if applied_scale_val is not None and abs(applied_scale_val - 1.0) > 1e-7:
            payload["applied_scale"] = applied_scale_val
        if applied_scale_by_vid:
            payload["applied_scale_by_video"] = applied_scale_by_vid
    if shard_count == 2:
        payload.update(
            {
                "midpoint_seconds": round(cut_points_sec[0], 2),
                "subtitles_part1": str(sub_paths[0]),
                "subtitles_part2": str(sub_paths[1]),
                "part1_subtitle_blocks": core_counts[0],
                "part2_subtitle_blocks": core_counts[1],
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
    emit_fn(payload, 0)
