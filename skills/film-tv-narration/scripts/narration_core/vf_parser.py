#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Pure-stdlib visual verification parser, sharder, report assembler, and visual-notes assembler.

Python 3.9+ compatible, zero third-party dependencies, zero `__file__` lookups.
Hardens `_parse_vf_markdown_rows` for escaped pipes (`\\|`) and non-VF tables,
auto-discovers `id_remap.json` / validates `old_item_count`, and supports
comma-separated `--id-map` (reconciling D8 & D9).
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .script_validator import (
    extract_items,
    parse_script_range_ms,
    read_text_auto_encoding,
)

_HARDCODED_SUBTITLES_RE = re.compile(
    r"(?:\*\*)?Hardcoded\s+Subtitles(?:\*\*)?\s*[:：]\s*([^\n]+)", re.IGNORECASE
)
_EXCLUSION_HINT_RE = re.compile(
    r"(?:\*\*)?(?:Hard\s+Exclusion\s+Ranges?|Exclusion\s+Hints?|Exclude\s+Ranges?|硬排除(?:区间)?|片头(?:排除)?|片尾(?:排除)?)(?:\*\*)?\s*[:：]\s*([^\n]+)",
    re.IGNORECASE,
)

_VF_ID_HEADERS = frozenset(
    {"_id", "id", "clip", "clip_id", "clip id", "片段", "序号", "片段id", "片段_id"}
)
_VF_STATUS_HEADERS = frozenset(
    {
        "status",
        "result",
        "verdict",
        "visual match",
        "match",
        "状态",
        "结论",
        "结果",
        "核验",
        "核验结果",
        "核验状态",
    }
)
_VF_STATUS_TOKEN_RE = re.compile(
    r"(?<![A-Z])(?:PASS(?:ED)?|OK|MISMATCH(?:ED)?|FAIL(?:ED)?|SKIP(?:PED)?)(?![A-Z])"
)
_VF_EXACT_STATUS_RE = re.compile(
    r"^(?:PASS(?:ED)?|OK|MISMATCH(?:ED)?|FAIL(?:ED)?|SKIP(?:PED)?)$"
)
_VF_MISMATCH_TOKEN_RE = re.compile(r"(?<![A-Z])(?:MISMATCH(?:ED)?|FAIL(?:ED)?)(?![A-Z])")
_VF_SKIP_TOKEN_RE = re.compile(r"(?<![A-Z])SKIP(?:PED)?(?![A-Z])")


class VfTableParseError(Exception):
    def __init__(self, message: str, *, line: str = "", source: str = "") -> None:
        super().__init__(message)
        self.line = line
        self.source = source


def normalize_hardcoded_subtitles(raw: Optional[str]) -> Optional[str]:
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


def extract_hardcoded_subtitles(text: str) -> Optional[str]:
    best: Optional[str] = None
    for m in _HARDCODED_SUBTITLES_RE.finditer(text or ""):
        norm = normalize_hardcoded_subtitles(m.group(1))
        if norm == "yes":
            return "yes"
        if norm == "no":
            best = "no"
        elif norm is not None and best is None:
            best = norm
    return best


def merge_hardcoded_subtitles(current: Optional[str], incoming: Optional[str]) -> Optional[str]:
    cur = normalize_hardcoded_subtitles(current) if current else None
    inc = normalize_hardcoded_subtitles(incoming) if incoming else None
    if inc in ("yes", "no"):
        return "yes" if cur == "yes" else inc
    if cur in ("yes", "no"):
        return cur
    return inc or cur


def compute_elastic_shard_count(
    total_sheets: int,
    max_sheets: int = 6,
    max_workers: int = 6,
    soft_max_sheets: int = 8,
) -> int:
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


def classify_vf_shard_difficulty(shard_clips: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Classify Stage 4B visual verification shard difficulty for adaptive Gemini 4 Neon routing."""
    reasons: List[str] = []
    ost0_total = 0
    short_ost0 = 0
    non_monotonic_jumps = 0
    prev_by_vid: Dict[int, int] = {}
    for clip in shard_clips:
        vid = int(clip.get("video_id", 1) or 1)
        try:
            s_ms, e_ms = parse_script_range_ms(clip.get("timestamp", ""))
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
    thinking = "High" if is_high else "Medium"
    return {
        "difficulty": "high" if is_high else "medium",
        "recommended_thinking": thinking,
        "recommended_model": f"Gemini 4 Neon ({thinking})",
        "difficulty_reasons": reasons or ["standard_scene_verification"],
    }


def cmd_slice_verify(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        emit_fn({"status": "error", "message": f"Script file not found: {args.script}"}, 1)
        return
    sheets_dir = Path(args.sheets_dir).expanduser().resolve()
    if not sheets_dir.exists():
        emit_fn({"status": "error", "message": f"Sheets directory not found: {args.sheets_dir}"}, 1)
        return
    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    script_items = extract_items(json.loads(script_path.read_text(encoding="utf-8")))
    by_id = {int(c.get("_id", i)): c for i, c in enumerate(script_items, start=1)}
    max_sheets = max(1, int(args.max_sheets_per_shard))
    max_workers = max(0, int(args.max_workers))
    soft_max = max(max_sheets, int(args.soft_max_sheets))
    clips_per_sheet = max(1, int(args.clips_per_sheet))

    manifest_path = sheets_dir / "verify_manifest.json"
    mdata: Dict[str, Any] = {}
    sheet_entries: List[Tuple[str, List[int]]] = []
    manifest_partial = False
    if manifest_path.exists():
        try:
            loaded_mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded_mdata, dict):
                mdata = loaded_mdata
            manifest_partial = bool(mdata.get("partial", False))
            for sh in mdata.get("sheets") or []:
                sp = str(sh.get("sheet_path") or "").strip()
                if not sp:
                    continue
                seen: Set[int] = set()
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

    allow_partial = bool(getattr(args, "allow_partial", False)) or manifest_partial
    shards: List[Dict[str, Any]] = []
    if sheet_entries:
        total_sheets = len(sheet_entries)
        shard_count = compute_elastic_shard_count(total_sheets, max_sheets, max_workers, soft_max)
        base_size, extra = divmod(total_sheets, shard_count)
        cursor = 0
        covered_ids: Set[int] = set()
        for shard_idx in range(1, shard_count + 1):
            count = base_size + (1 if shard_idx <= extra else 0)
            chunk = sheet_entries[cursor : cursor + count]
            sheet_paths_str = [sp for sp, _ in chunk]
            shard_cids: List[int] = []
            seen_in_shard: Set[int] = set()
            for _, cids in chunk:
                for cid in cids:
                    if cid not in seen_in_shard and cid in by_id:
                        seen_in_shard.add(cid)
                        shard_cids.append(cid)
                        covered_ids.add(cid)
            shard_clips = [by_id[cid] for cid in shard_cids]
            diff_meta = classify_vf_shard_difficulty(shard_clips)
            slice_path = out_dir / f"vf_slice_{shard_idx}.json"
            slice_path.write_text(
                json.dumps(
                    {
                        "shard_id": shard_idx,
                        "sheet_paths": sheet_paths_str,
                        "clip_ids": shard_cids,
                        **diff_meta,
                        "clips": shard_clips,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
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
        if allow_partial:
            if not covered_ids:
                emit_fn(
                    {
                        "status": "error",
                        "message": "verify_manifest.json covered 0 script clips; re-run verify-frames",
                    },
                    1,
                )
                return
            req_ids_raw = mdata.get("requested_clip_ids")
            if isinstance(req_ids_raw, list) and req_ids_raw:
                expected_ids = {int(x) for x in req_ids_raw if int(x) in by_id}
            else:
                expected_ids = set(covered_ids)
        else:
            expected_ids = set(by_id.keys())
        missing_ids = sorted(expected_ids - covered_ids)
        if missing_ids:
            emit_fn(
                {
                    "status": "error",
                    "message": f"verify_manifest.json missed {len(missing_ids)} script clips (IDs: {missing_ids[:10]}); re-run verify-frames",
                },
                1,
            )
            return
        out_payload: Dict[str, Any] = {
            "status": "ok",
            "script": str(script_path),
            "total_clips": len(script_items),
            "total_sheets": total_sheets,
            "shard_count": len(shards),
            "manifest_driven": True,
            "shards": shards,
        }
        if allow_partial:
            out_payload["partial"] = True
            out_payload["covered_clips"] = len(covered_ids)
        emit_fn(out_payload, 0)
        return

    sheet_files = sorted(
        list(sheets_dir.glob("verify_sheet_*.jpg")) + list(sheets_dir.glob("verify_sheet_*.png"))
    )
    if not sheet_files:
        emit_fn(
            {"status": "error", "message": f"No verify_sheet_* images found in {sheets_dir}"}, 1
        )
        return
    total_sheets = len(sheet_files)
    shard_count = compute_elastic_shard_count(total_sheets, max_sheets, max_workers, soft_max)
    base_size, extra = divmod(total_sheets, shard_count)
    cursor = 0
    for shard_idx in range(1, shard_count + 1):
        count = base_size + (1 if shard_idx <= extra else 0)
        shard_sheets = sheet_files[cursor : cursor + count]
        clip_start = cursor * clips_per_sheet
        clip_end = (
            len(script_items)
            if shard_idx == shard_count
            else min(len(script_items), (cursor + count) * clips_per_sheet)
        )
        shard_clips = script_items[clip_start:clip_end]
        diff_meta = classify_vf_shard_difficulty(shard_clips)
        slice_path = out_dir / f"vf_slice_{shard_idx}.json"
        sheet_paths_str = [str(s) for s in shard_sheets]
        slice_path.write_text(
            json.dumps(
                {
                    "shard_id": shard_idx,
                    "sheet_paths": sheet_paths_str,
                    "clip_ids": [int(c.get("_id", 0)) for c in shard_clips],
                    **diff_meta,
                    "clips": shard_clips,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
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
    fallback_payload: Dict[str, Any] = {
        "status": "ok",
        "script": str(script_path),
        "total_clips": len(script_items),
        "total_sheets": total_sheets,
        "shard_count": len(shards),
        "manifest_driven": False,
        "shards": shards,
    }
    if allow_partial:
        fallback_payload["partial"] = True
    emit_fn(fallback_payload, 0)


def _split_vf_table_row(raw_row: str) -> List[str]:
    stripped = raw_row.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith(r"\|"):
        stripped = stripped[:-1]
    return [c.replace(r"\|", "|").strip() for c in re.split(r"(?<!\\)\|", stripped)]


def _is_separator_row(cells: List[str]) -> bool:
    return bool(cells) and all(not c or set(c) <= {"-", ":", " "} for c in cells)


def parse_vf_markdown_rows(
    text: str, *, source: str = ""
) -> Tuple[Dict[int, Dict[str, str]], Optional[str]]:
    """Parse VF markdown tables safely: handles escaped `\\|` pipes and skips non-VF tables."""
    rows: Dict[int, Dict[str, str]] = {}
    hardcoded = extract_hardcoded_subtitles(text)
    col_map: Optional[Dict[str, Optional[int]]] = None
    skip_table = False

    lines = str(text or "").splitlines()
    for line_idx, line in enumerate(lines):
        s = line.strip()
        if not s.startswith("|"):
            col_map = None
            skip_table = False
            continue
        cells = _split_vf_table_row(s)
        if len(cells) < 3:
            continue
        if _is_separator_row(cells):
            continue

        # Detect whether the next line is a Markdown table separator (meaning this row is a header)
        next_is_sep = False
        if line_idx + 1 < len(lines):
            nxt = lines[line_idx + 1].strip()
            if nxt.startswith("|") and _is_separator_row(_split_vf_table_row(nxt)):
                next_is_sep = True

        hdr_norm = [
            re.sub(r"\s+", " ", re.sub(r"[*`_]", "", c)).strip().lower() for c in cells
        ]
        id_idx = next(
            (
                i
                for i, h in enumerate(hdr_norm)
                if (h in _VF_ID_HEADERS or (len(h) <= 16 and "_id" in h and " " not in h))
                and not re.search(r"\d", cells[i])
            ),
            None,
        )
        st_idx = next((i for i, h in enumerate(hdr_norm) if h in _VF_STATUS_HEADERS), None)
        if st_idx is None:
            st_idx = next(
                (
                    i
                    for i, h in enumerate(hdr_norm)
                    if i != id_idx
                    and len(h) <= 32
                    and any(
                        k in h
                        for k in (
                            "status",
                            "result",
                            "verdict",
                            "visual match",
                            "match",
                            "状态",
                            "结论",
                            "结果",
                            "核验",
                        )
                    )
                ),
                None,
            )

        if id_idx is not None and st_idx is not None:
            skip_table = False
            ost_idx = next((i for i, h in enumerate(hdr_norm) if "ost" in h or "原声" in h), None)
            obs_idx = next(
                (
                    i
                    for i, h in enumerate(hdr_norm)
                    if any(k in h for k in ("observed", "scene", "visual", "画面", "观察", "描述"))
                    and i != st_idx
                ),
                None,
            )
            act_idx = next(
                (
                    i
                    for i, h in enumerate(hdr_norm)
                    if any(
                        k in h for k in ("action", "issue", "suggest", "note", "处理", "建议", "问题", "备注")
                    )
                ),
                None,
            )
            col_map = {
                "id": id_idx,
                "ost": ost_idx,
                "status": st_idx,
                "observed": obs_idx,
                "action": act_idx,
            }
            continue

        # Any explicit Markdown table header that is NOT a VF table (missing id or status col) -> skip whole table!
        if next_is_sep or (id_idx is not None and st_idx is None):
            skip_table = True
            col_map = None
            continue
        if skip_table:
            continue

        eff = col_map
        if eff is None:
            if len(cells) == 3:
                eff = {"id": 0, "ost": None, "status": 1, "observed": 2, "action": None}
            else:
                eff = {
                    "id": 0,
                    "ost": 1,
                    "status": 2,
                    "observed": 3,
                    "action": 4 if len(cells) > 4 else None,
                }

        c_id_i = eff["id"]
        c_st_i = eff["status"]
        ost_i = eff["ost"]
        obs_i = eff["observed"]
        act_i = eff["action"]
        if c_id_i is None or c_id_i >= len(cells):
            continue
        m_id = re.search(r"\d+", cells[c_id_i])
        if not m_id:
            continue
        cid = int(m_id.group(0))

        status_clean = (
            re.sub(r"[*`_]", "", cells[c_st_i]).strip().upper()
            if (c_st_i is not None and c_st_i < len(cells))
            else ""
        )
        if not status_clean or not _VF_STATUS_TOKEN_RE.search(status_clean):
            # D8: scan cols 1..4 (range(1, min(5, len(cells)))) for 6-col tables
            fallback_idx: Optional[int] = None
            for cand_i in range(1, min(5, len(cells))):
                if cand_i == c_id_i:
                    continue
                cand_clean = re.sub(r"[*`_]", "", cells[cand_i]).strip().upper()
                if _VF_EXACT_STATUS_RE.match(cand_clean):
                    fallback_idx = cand_i
                    status_clean = cand_clean
                    break
            if fallback_idx is not None:
                c_st_i = fallback_idx
                if fallback_idx >= 2 and cells[1].strip() in {"0", "1"}:
                    ost_i = 1
                elif ost_i is not None and (ost_i == fallback_idx or ost_i >= len(cells)):
                    ost_i = None
                obs_i = fallback_idx + 1 if (fallback_idx + 1) < len(cells) else None
                act_i = fallback_idx + 2 if (fallback_idx + 2) < len(cells) else None
            elif c_st_i is None or c_st_i >= len(cells):
                raise VfTableParseError(
                    f"VF table row for _id={cid} missing status column (expected col {c_st_i}, got {len(cells)} cols)",
                    line=s,
                    source=source,
                )
            else:
                raise VfTableParseError(
                    f"Unrecognized VF status cell {cells[c_st_i]!r} for _id={cid} (expected PASS/OK/MISMATCH/FAIL/SKIP)",
                    line=s,
                    source=source,
                )

        if _VF_MISMATCH_TOKEN_RE.search(status_clean):
            status = "MISMATCH"
        elif _VF_SKIP_TOKEN_RE.search(status_clean):
            status = "SKIP"
        else:
            status = "PASS"

        rows[cid] = {
            "_id": str(cid),
            "ost": cells[ost_i] if (ost_i is not None and ost_i < len(cells)) else "",
            "status": status,
            "observed": cells[obs_i] if (obs_i is not None and obs_i < len(cells)) else "",
            "action": cells[act_i] if (act_i is not None and act_i < len(cells)) else "",
        }
    return rows, hardcoded


def _auto_discover_id_remaps(
    *,
    recheck_paths: List[Path],
    out_path: Path,
    script_path: Optional[Path],
    base_row_count: int,
) -> List[Path]:
    """Auto-discover id_remap.json when --prev-report + --recheck are given without --id-map."""
    search_dirs: List[Path] = []
    for cand_dir in (
        [rp.parent for rp in recheck_paths]
        + [out_path.parent]
        + ([script_path.parent] if script_path else [])
    ):
        try:
            rd = cand_dir.resolve()
        except Exception:
            rd = cand_dir
        if rd not in search_dirs and rd.is_dir():
            search_dirs.append(rd)

    for d in search_dirs:
        round_files = sorted(d.glob("id_remap_r*.json"))
        if round_files:
            # Verify first round file matches base_row_count if available
            try:
                first_data = json.loads(round_files[0].read_text(encoding="utf-8"))
                old_cnt = int(first_data.get("old_item_count") or 0)
                if old_cnt <= 0 or old_cnt == base_row_count:
                    return round_files
            except Exception:
                pass
        plain = d / "id_remap.json"
        if plain.is_file():
            try:
                pdata = json.loads(plain.read_text(encoding="utf-8"))
                old_cnt = int(pdata.get("old_item_count") or 0)
                if old_cnt <= 0 or old_cnt == base_row_count:
                    return [plain]
            except Exception:
                pass
    return []


def cmd_assemble_vf_report(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    base_rows: Dict[int, Dict[str, str]] = {}
    hardcoded_obs: Optional[str] = None
    out_path = Path(args.output).expanduser().resolve()
    script_path = Path(args.script).expanduser().resolve() if getattr(args, "script", "") else None
    recheck_paths = [Path(r_str).expanduser().resolve() for r_str in (getattr(args, "recheck", None) or [])]

    try:
        if getattr(args, "prev_report", ""):
            pr = Path(args.prev_report).expanduser().resolve()
            if not pr.exists():
                emit_fn({"status": "error", "message": f"Previous report not found: {args.prev_report}"}, 1)
                return
            prev_rows, hc = parse_vf_markdown_rows(read_text_auto_encoding(pr), source=str(pr))
            base_rows.update(prev_rows)
            hardcoded_obs = merge_hardcoded_subtitles(hardcoded_obs, hc)

        for p_str in getattr(args, "parts", None) or []:
            p = Path(p_str).expanduser().resolve()
            if not p.exists():
                emit_fn({"status": "error", "message": f"Part report not found: {p_str}"}, 1)
                return
            part_rows, hc = parse_vf_markdown_rows(read_text_auto_encoding(p), source=str(p))
            base_rows.update(part_rows)
            hardcoded_obs = merge_hardcoded_subtitles(hardcoded_obs, hc)

        id_map_paths: List[Path] = []
        raw_id_maps = getattr(args, "id_map", None) or []
        if isinstance(raw_id_maps, str):
            raw_id_maps = [raw_id_maps] if raw_id_maps.strip() else []
        for raw_m in raw_id_maps:
            ms = str(raw_m or "").strip()
            if not ms:
                continue
            if "," in ms and not Path(ms).expanduser().exists():
                for sub_m in ms.split(","):
                    if sub_m.strip():
                        id_map_paths.append(Path(sub_m.strip()).expanduser().resolve())
            else:
                id_map_paths.append(Path(ms).expanduser().resolve())

        id_map_auto_discovered = False
        if not id_map_paths and recheck_paths and base_rows and getattr(args, "prev_report", ""):
            discovered = _auto_discover_id_remaps(
                recheck_paths=recheck_paths,
                out_path=out_path,
                script_path=script_path,
                base_row_count=len(base_rows),
            )
            if discovered:
                id_map_paths = discovered
                id_map_auto_discovered = True

        id_map_used = False
        if id_map_paths:
            current_rows: Dict[int, Dict[str, str]] = dict(base_rows)
            for mp in id_map_paths:
                if not mp.exists():
                    emit_fn({"status": "error", "message": f"ID remap file not found: {mp}"}, 1)
                    return
                id_map_data = json.loads(mp.read_text(encoding="utf-8"))
                old_item_count = int(id_map_data.get("old_item_count") or 0)
                if old_item_count > 0 and current_rows and len(current_rows) != old_item_count:
                    emit_fn(
                        {
                            "status": "error",
                            "error_code": "ID_REMAP_COUNT_MISMATCH",
                            "message": (
                                f"ID remap {mp.name} expects old_item_count={old_item_count}, "
                                f"but current base report has {len(current_rows)} rows. "
                                "Pass the full ordered chain via --id-map r1.json,r2.json."
                            ),
                            "remap_path": str(mp),
                            "expected_old_count": old_item_count,
                            "actual_row_count": len(current_rows),
                        },
                        1,
                    )
                    return
                old_to_new = id_map_data.get("old_to_new") or {}
                mod_old = {int(x) for x in (id_map_data.get("modified_old_ids") or [])}
                next_rows: Dict[int, Dict[str, str]] = {}
                for old_id_int, row in current_rows.items():
                    if old_id_int in mod_old:
                        continue
                    mapped = old_to_new.get(str(old_id_int))
                    if isinstance(mapped, list) and len(mapped) == 1:
                        new_cid = int(mapped[0])
                        remapped = dict(row)
                        remapped["_id"] = str(new_cid)
                        next_rows[new_cid] = remapped
                current_rows = next_rows
            merged_rows = current_rows
            id_map_used = True
        else:
            merged_rows = dict(base_rows)

        for rp in recheck_paths:
            if not rp.exists():
                emit_fn({"status": "error", "message": f"Recheck report not found: {rp}"}, 1)
                return
            rec_rows, hc = parse_vf_markdown_rows(read_text_auto_encoding(rp), source=str(rp))
            merged_rows.update(rec_rows)
            hardcoded_obs = merge_hardcoded_subtitles(hardcoded_obs, hc)
    except VfTableParseError as exc:
        emit_fn(
            {
                "status": "error",
                "error_code": "VF_TABLE_PARSE_ERROR",
                "message": str(exc),
                "source": exc.source,
                "line": exc.line,
            },
            1,
        )
        return

    count_shift_warning = ""
    if script_path is not None:
        if not script_path.exists():
            emit_fn({"status": "error", "message": f"Script file not found: {args.script}"}, 1)
            return
        script_items = extract_items(json.loads(script_path.read_text(encoding="utf-8")))
        if recheck_paths and not id_map_used and base_rows and len(script_items) != len(base_rows):
            count_shift_warning = (
                f"Detected clip count shift ({len(base_rows)} -> {len(script_items)}) without --id-map."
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
    mismatched_ids = [
        cid for cid in sorted_ids if merged_rows[cid]["status"] not in ("PASS", "SKIP")
    ]
    passed_count = len(sorted_ids) - len(mismatched_ids)
    lines = [
        "# Visual Scene Verification Report",
        "",
        f"- **Passed**: {passed_count} / {len(sorted_ids)}",
        f"- **Mismatched IDs**: {mismatched_ids}",
        f"- **Hardcoded Subtitles**: {hardcoded_obs or 'unknown'}",
    ]
    if getattr(args, "exclude_ranges", ""):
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
        lines.append(
            f"| {cid} | {r['ost']} | {r['status']} | {r['observed'].replace('|', '/')} | {r['action'].replace('|', '/')} |"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out_payload: Dict[str, Any] = {
        "status": "ok",
        "output": str(out_path),
        "passed_count": passed_count,
        "total_count": len(sorted_ids),
        "mismatched_count": len(mismatched_ids),
        "mismatched_ids": mismatched_ids,
        "hardcoded_subtitles": hardcoded_obs or "unknown",
        "id_map_used": id_map_used,
    }
    if id_map_auto_discovered:
        out_payload["id_map_auto_discovered"] = [str(p) for p in id_map_paths]
    if count_shift_warning:
        out_payload["warning"] = count_shift_warning
    emit_fn(out_payload, 0)


def cmd_assemble_visual_notes(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    part_paths = [Path(p).expanduser().resolve() for p in args.parts]
    hardcoded_obs: Optional[str] = None
    exclusion_hints: List[str] = []
    sections: List[str] = []
    compact = bool(getattr(args, "compact", False))

    for p in part_paths:
        if not p.exists():
            emit_fn({"status": "error", "message": f"Visual notes part not found: {p}"}, 1)
            return
        txt = read_text_auto_encoding(p)
        hc = extract_hardcoded_subtitles(txt)
        hardcoded_obs = merge_hardcoded_subtitles(hardcoded_obs, hc)
        for m in _EXCLUSION_HINT_RE.finditer(txt):
            hint = m.group(1).strip().strip("*`_ ")
            if (
                hint
                and hint.lower() not in {"none", "n/a", "na", "tbd", "unknown", "无", "待定"}
                and hint not in exclusion_hints
            ):
                exclusion_hints.append(hint)
        body = re.sub(
            r"^\s*#\s+Visual\s+(?:Baseline\s+)?Notes\s*\n+", "", txt.strip(), flags=re.IGNORECASE
        ).strip()
        if compact:
            body = re.sub(r"\n{3,}", "\n\n", body)
        sections.append(f"## {p.stem}\n\n{body}" if body else f"## {p.stem}")

    hc_val = hardcoded_obs or "unknown"
    header_lines = [
        "# Visual Baseline Notes",
        "",
        f"- **Hardcoded Subtitles**: {hc_val}",
    ]
    if getattr(args, "exclude_ranges", ""):
        header_lines.append(f"- **Hard Exclusion Ranges**: {args.exclude_ranges}")
    if exclusion_hints:
        header_lines.append(f"- **Exclusion Hints**: {'; '.join(exclusion_hints)}")
    md_out = "\n".join(header_lines) + "\n\n---\n\n" + "\n\n".join(sections).strip() + "\n"
    if compact:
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
    if exclusion_hints and not compact:
        payload["exclusion_hints"] = exclusion_hints
    emit_fn(payload, 0)
