#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Zero-dependency workspace-local helper emitted into <work_dir>/_worker_tools.py.

Allows sandboxed swarm workers (copywriter, sm-part-*, vf-fix-*) and Coordinator to run
deterministic copy audits, shard self-checks, scene-cut queries, and clip ID slicing
directly inside the workspace with Python stdlib only (zero BypassSandbox approval waits).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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
_TS_RANGE_RE = re.compile(
    r"^(?P<sh>\d{2}):(?P<sm>\d{2}):(?P<ss>\d{2})[,.](?P<sms>\d{3})-"
    r"(?P<eh>\d{2}):(?P<em>\d{2}):(?P<es>\d{2})[,.](?P<ems>\d{3})$"
)
_SCENE_CUT_RE = re.compile(r"\((?P<sec>[0-9]+(?:\.[0-9]+)?)s\)")


def _emit(payload: Dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if exit_code != 0:
        sys.exit(exit_code)


def _parse_time_to_sec(raw: str) -> float:
    s = str(raw or "").strip()
    if not s:
        return 0.0
    if ":" not in s:
        return float(s)
    parts = s.replace(",", ".").split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return float(parts[0])


def _parse_script_range_ms(raw: str) -> Tuple[int, int]:
    m = _TS_RANGE_RE.match(str(raw or "").strip())
    if not m:
        raise ValueError(f"Invalid timestamp range: {raw}")
    s_ms = ((int(m.group("sh")) * 60 + int(m.group("sm"))) * 60 + int(m.group("ss"))) * 1000 + int(m.group("sms"))
    e_ms = ((int(m.group("eh")) * 60 + int(m.group("em"))) * 60 + int(m.group("es"))) * 1000 + int(m.group("ems"))
    return s_ms, e_ms


def _extract_items(raw_data: Any) -> List[Dict[str, Any]]:
    if isinstance(raw_data, list):
        return raw_data
    if isinstance(raw_data, dict):
        if isinstance(raw_data.get("items"), list):
            return raw_data["items"]
        if isinstance(raw_data.get("clips"), list):
            return raw_data["clips"]
    raise ValueError("Script JSON must be a list or an object with 'items'/'clips'")


def cmd_audit_copy(args: argparse.Namespace) -> None:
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
    forbid_hits = [w.strip() for w in (args.forbid or "").split(",") if w.strip() and w.strip() in text]
    missing_required = [w.strip() for w in (args.require or "").split(",") if w.strip() and w.strip() not in text]

    term_counts: Dict[str, Dict[str, int]] = {}
    sub_text = ""
    if args.subtitles and Path(args.subtitles).expanduser().exists():
        sub_text = Path(args.subtitles).expanduser().read_text(encoding="utf-8")
    for term in [t.strip() for t in (args.terms or "").split(",") if t.strip()]:
        term_counts[term] = {"in_copy": text.count(term), "in_subtitles": sub_text.count(term) if sub_text else -1}

    issues: List[str] = []
    target_check: Optional[Dict[str, Any]] = None
    if args.target_chars and args.target_chars > 0:
        tol = float(args.tolerance)
        lo = int(round(args.target_chars * (1.0 - tol)))
        hi = int(round(args.target_chars * (1.0 + tol)))
        in_range = lo <= non_ws_chars <= hi
        target_check = {"target": int(args.target_chars), "tolerance": tol, "min_allowed": lo, "max_allowed": hi, "in_range": in_range}
        if not in_range:
            issues.append(f"字数 {non_ws_chars} 超出目标区间 [{lo}, {hi}]")
    if md_hits:
        issues.append(f"存在 Markdown 残留: {md_hits}")
    if ost_hits:
        issues.append(f"存在 OST 元话术套话: {ost_hits}")
    if fw_hits:
        issues.append(f"存在第四面墙镜头词: {fw_hits}")
    if forbid_hits:
        issues.append(f"命中禁用词: {forbid_hits}")
    if missing_required:
        issues.append(f"缺少必含词: {missing_required}")

    _emit({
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
    })


def cmd_check_shard(args: argparse.Namespace) -> None:
    items = _extract_items(json.loads(Path(args.script).expanduser().read_text(encoding="utf-8")))
    cps = 4.6 * max(0.5, min(2.5, float(args.voice_rate)))
    errors: List[str] = []
    warnings: List[str] = []

    ex_ranges: List[Tuple[int, int]] = []
    for tok in (args.exclude_ranges or "").split(","):
        tok = tok.strip()
        if "-" in tok:
            a, b = tok.split("-", 1)
            ex_ranges.append((int(round(_parse_time_to_sec(a) * 1000)), int(round(_parse_time_to_sec(b) * 1000))))

    ranges_by_vid: Dict[int, List[Tuple[int, int, int]]] = {}
    ost0_ms = 0
    ost1_ms = 0
    consec_ost1 = 0

    for idx, it in enumerate(items, start=1):
        cid = int(it.get("_id", idx))
        vid = int(it.get("video_id", 1) or 1)
        ost = int(it.get("OST", 0))
        nar = str(it.get("narration") or "").strip()
        try:
            s_ms, e_ms = _parse_script_range_ms(it.get("timestamp", ""))
        except ValueError as exc:
            errors.append(f"_id={cid}: {exc}")
            continue
        if e_ms <= s_ms:
            errors.append(f"_id={cid}: end <= start")
            continue
        for ps, pe, pid in ranges_by_vid.get(vid, []):
            if s_ms < pe and e_ms > ps:
                errors.append(f"_id={cid} overlaps _id={pid}")
        ranges_by_vid.setdefault(vid, []).append((s_ms, e_ms, cid))
        for es, ee in ex_ranges:
            if s_ms < ee and e_ms > es:
                errors.append(f"_id={cid} hits exclude range")
        dur_ms = e_ms - s_ms
        if ost == 1:
            ost1_ms += dur_ms
            consec_ost1 += 1
            if consec_ost1 >= 3:
                errors.append(f"_id={cid}: 3+ consecutive OST=1")
            if not nar.startswith("播放原片"):
                errors.append(f"_id={cid}: OST=1 narration must start with 播放原片")
        else:
            ost0_ms += dur_ms
            consec_ost1 = 0
            chars = len(re.sub(r"\s+", "", nar))
            dur_s = dur_ms / 1000.0
            max_chars = max(6, int(dur_s * cps * 1.55))
            warn_chars = max(5, int(dur_s * cps * 1.30))
            if chars > max_chars:
                errors.append(f"_id={cid}: pacing freeze risk ({chars} chars > {max_chars} for {dur_s:.2f}s @ {args.voice_rate}x)")
            elif chars > warn_chars:
                warnings.append(f"_id={cid}: tight pacing ({chars} chars / {dur_s:.2f}s)")

    copy_audit: Optional[Dict[str, Any]] = None
    if args.copy and Path(args.copy).expanduser().exists():
        copy_text = Path(args.copy).expanduser().read_text(encoding="utf-8")
        script_text = "".join(str(it.get("narration") or "") for it in items if int(it.get("OST", 0)) == 0)
        c_norm = re.sub(r"[^\w\u4e00-\u9fff]", "", copy_text)
        s_norm = re.sub(r"[^\w\u4e00-\u9fff]", "", script_text)
        exact = c_norm == s_norm
        copy_audit = {"copy_norm_chars": len(c_norm), "script_norm_chars": len(s_norm), "exact_match": exact}
        if not exact:
            errors.append(f"Copy mismatch: script={len(s_norm)} vs copy={len(c_norm)} normalized chars")

    total_ms = max(1, ost0_ms + ost1_ms)
    _emit({
        "status": "ok",
        "valid": len(errors) == 0,
        "item_count": len(items),
        "ost0_seconds": round(ost0_ms / 1000.0, 2),
        "ost1_seconds": round(ost1_ms / 1000.0, 2),
        "ost1_ratio_percent": round(ost1_ms * 100.0 / total_ms, 1),
        "copy_audit": copy_audit,
        "errors": errors,
        "warnings": warnings,
    })


def cmd_query_cuts(args: argparse.Namespace) -> None:
    lo = _parse_time_to_sec(args.start)
    hi = _parse_time_to_sec(args.end) if args.end else float("inf")
    cuts: List[Dict[str, Any]] = []
    for raw_line in Path(args.scene_cuts).expanduser().read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        m = _SCENE_CUT_RE.search(line)
        sec = float(m.group("sec")) if m else _parse_time_to_sec(line.split()[0])
        if lo <= sec <= hi:
            cuts.append({"seconds": round(sec, 2), "line": line})
    _emit({"status": "ok", "start_sec": lo, "end_sec": hi if hi != float("inf") else None, "count": len(cuts), "cuts": cuts})


def cmd_slice_ids(args: argparse.Namespace) -> None:
    items = _extract_items(json.loads(Path(args.script).expanduser().read_text(encoding="utf-8")))
    wanted = set()
    for tok in args.ids.split(","):
        tok = tok.strip()
        if not tok:
            continue
        if "-" in tok:
            a, b = tok.split("-", 1)
            wanted.update(range(int(a), int(b) + 1))
        else:
            wanted.add(int(tok))
    subset = [it for it in items if int(it.get("_id", 0)) in wanted]
    payload = {"clip_ids": [int(it.get("_id", 0)) for it in subset], "items": subset}
    if args.output:
        out_p = Path(args.output).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _emit({"status": "ok", "count": len(subset), "clip_ids": payload["clip_ids"], "output": args.output or ""})


def main() -> None:
    parser = argparse.ArgumentParser(description="Workspace-local zero-dep NarratoAI worker helper")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ac = sub.add_parser("audit-copy")
    p_ac.add_argument("--copy", required=True)
    p_ac.add_argument("--subtitles", default="")
    p_ac.add_argument("--target-chars", type=int, default=0)
    p_ac.add_argument("--tolerance", type=float, default=0.07)
    p_ac.add_argument("--forbid", default="")
    p_ac.add_argument("--require", default="")
    p_ac.add_argument("--terms", default="")
    p_ac.set_defaults(func=cmd_audit_copy)

    p_cs = sub.add_parser("check-shard")
    p_cs.add_argument("--script", required=True)
    p_cs.add_argument("--copy", default="")
    p_cs.add_argument("--exclude-ranges", default="")
    p_cs.add_argument("--voice-rate", type=float, default=1.2)
    p_cs.set_defaults(func=cmd_check_shard)

    p_qc = sub.add_parser("query-cuts")
    p_qc.add_argument("--scene-cuts", required=True)
    p_qc.add_argument("--start", default="0")
    p_qc.add_argument("--end", default="")
    p_qc.set_defaults(func=cmd_query_cuts)

    p_si = sub.add_parser("slice-ids")
    p_si.add_argument("--script", required=True)
    p_si.add_argument("--ids", required=True, help="Comma-separated IDs or ranges (e.g. 18-23,36,62)")
    p_si.add_argument("--output", default="")
    p_si.set_defaults(func=cmd_slice_ids)

    args = parser.parse_args()
    try:
        args.func(args)
    except Exception as exc:
        _emit({"status": "error", "message": str(exc)}, exit_code=1)


if __name__ == "__main__":
    main()
