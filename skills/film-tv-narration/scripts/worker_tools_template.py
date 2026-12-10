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
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

_PLATFORM_RULES: Dict[str, Dict[str, int]] = {
    "bilibili": {"max_chars": 40, "ideal_min": 20, "ideal_max": 35, "front_window": 15, "mobile_cutoff": 30, "thumb_ideal_min": 4, "thumb_ideal_max": 10, "thumb_hard_max": 14},
    "youtube": {"max_chars": 38, "max_ascii_chars": 70, "ideal_min": 18, "ideal_max": 34, "front_window": 18, "front_ascii_window": 45, "mobile_cutoff": 28, "mobile_ascii_cutoff": 55, "thumb_ideal_min": 3, "thumb_ideal_max": 8, "thumb_hard_max": 12, "thumb_ascii_ideal_max": 22, "thumb_ascii_hard_max": 30},
    "douyin": {"max_chars": 30, "ideal_min": 14, "ideal_max": 24, "front_window": 10, "mobile_cutoff": 20, "thumb_ideal_min": 4, "thumb_ideal_max": 8, "thumb_hard_max": 12},
    "xiaohongshu": {"max_chars": 22, "ideal_min": 12, "ideal_max": 20, "front_window": 10, "mobile_cutoff": 18, "thumb_ideal_min": 4, "thumb_ideal_max": 8, "thumb_hard_max": 12},
}
_CLICKBAIT_WORDS = ("震惊", "惊呆了", "全网疯传", "不看后悔", "千万别错过", "必看神作", "居然发生这种事", "看到最后我哭了", "太震撼了", "转发收藏")
_DILUTING_CONJ = ("并且", "以及", "与此同时", "而且还")
_GREETING_OPENERS = ("大家好", "欢迎来到", "欢迎收看", "今天给大家带来", "今天我们来聊聊", "本期视频", "废话不多说")
_TENSION_KW = ("死", "杀", "疯", "崩", "失忆", "反转", "黑化", "真相", "秘密", "绝望", "骗", "救", "逃", "毁", "爆", "神剧", "回归", "惨", "炸", "赌", "命", "血", "暗", "冤", "仇", "泪", "刀", "险", "洗牌", "对立", "反目", "灭口", "重逢", "篡改", "造假", "失控", "深渊")
_CONTRAST_KW = ("却", "竟", "竟然", "偏偏", "可", "然而", "没想到", "结果", "居然", "反而", "根本不是", "而是", "谁料", "不料")
_QUESTION_KW = ("？", "?", "究竟", "到底", "怎么", "为何", "为什么", "谁")
_STOPGRAMS: Set[str] = {"这个", "那个", "我们", "他们", "她们", "你们", "一个", "已经", "没有", "因为", "所以", "但是", "如果", "就是", "不是", "还是", "可以", "自己", "什么", "怎么", "时候", "第一", "第1", "神剧", "解说", "剧情", "视频", "电影", "韩剧", "美剧", "国产", "高分", "一口", "看完", "深度", "解析", "系列", "回归", "开局", "竟然", "居然", "变成", "成了", "结果"}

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


def _extract_pkg_tokens(text: str, exclude_text: str = "") -> Set[str]:
    cleaned = str(text or "")
    if exclude_text:
        for part in re.split(r"[\s,/|]+", exclude_text.strip()):
            if len(part) >= 2:
                cleaned = cleaned.replace(part, " ")
    cleaned = re.sub(r"(?:第\s*\d+\s*集|EP\s*\d+|S\d+E\d+|\b0?\d\b$)", " ", cleaned, flags=re.IGNORECASE)
    toks: Set[str] = set()
    for m in re.findall(r"[A-Za-z0-9]{2,}", cleaned):
        if m.lower() not in {"ep", "s01", "s02"}:
            toks.add(m.lower())
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", cleaned):
        for i in range(len(seg) - 1):
            bg = seg[i : i + 2]
            if bg not in _STOPGRAMS:
                toks.add(bg)
    return toks


def _score_hook_light(text: str, title: str = "", thumb: str = "", drama_name: str = "") -> Dict[str, Any]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", str(text or "").strip()) if p.strip()]
    ex = paras[0] if paras else str(text or "").strip()
    if len(re.sub(r"\s+", "", ex)) > 220:
        ex = ex[:200]
    warns: List[str] = []
    has_num = bool(re.search(r"\d+|[一二三四五六七八九十百千万两]+(?:年|天|小时|分钟|秒|名|个|条|次|起)", ex))
    spec = (9 if has_num else 0) + min(16, len({w for w in _TENSION_KW if w in ex}) * 4)
    cur = min(15, len({w for w in _CONTRAST_KW if w in ex}) * 5) + min(10, len({w for w in _QUESTION_KW if w in ex}) * 5)
    align = 20
    psrc = f"{title} {thumb}".strip()
    if psrc:
        pt = _extract_pkg_tokens(psrc, drama_name)
        et = _extract_pkg_tokens(ex, drama_name)
        if pt:
            m = sorted(pt & et)
            r = len(m) / len(pt)
            align = 25 if (r >= 0.35 or len(m) >= 4) else 20 if (r >= 0.22 or len(m) >= 3) else 15 if (r >= 0.12 or len(m) >= 2) else 10 if len(m) == 1 else 4
            if align < 15:
                warns.append(f"开篇与标题/封面呼应度偏低（命中 {len(m)}/{len(pt)}）")
    pacing = 25
    gh = [g for g in _GREETING_OPENERS if g in ex.lower()]
    if gh:
        pacing -= 15
        warns.append(f"开篇含寒暄套话: {gh}")
    sents = [s.strip() for s in re.split(r"[。！？!?]+", ex) if s.strip()]
    slens = [len(re.sub(r"\s+", "", s)) for s in sents]
    avg_l = round(sum(slens) / max(1, len(slens)), 1)
    if len(sents) < 2:
        pacing -= 6
    if avg_l > 36:
        pacing -= 6
    pacing = max(0, pacing)
    total = spec + cur + align + pacing
    return {"total_score": total, "passed": total >= 70 and not gh, "dimensions": {"specificity_stakes": spec, "curiosity_contrast": cur, "promise_alignment": align, "spoken_pacing": pacing}, "warnings": warns}


def _lint_one_pkg(title: str, thumb: str = "", platform: str = "bilibili", drama_name: str = "", forbid: Sequence[str] = (), hook_text: str = "") -> Dict[str, Any]:
    plat = (platform or "bilibili").strip().lower()
    if plat not in _PLATFORM_RULES:
        plat = "bilibili"
    r = _PLATFORM_RULES[plat]
    ct, cth = str(title or "").strip(), str(thumb or "").strip()
    errs, warns = [], []
    if not ct:
        return {"passed": False, "packaging_score": 0, "platform": plat, "title": ct, "thumb_text": cth, "errors": ["标题不能为空"], "warnings": []}
    cjk_heavy = len(re.findall(r"[\u4e00-\u9fff]", ct)) >= max(3, int(len(ct) * 0.25))
    max_c = r["max_chars"] if cjk_heavy else r.get("max_ascii_chars", r["max_chars"])
    fw = r["front_window"] if cjk_heavy else r.get("front_ascii_window", r["front_window"])
    mc = r["mobile_cutoff"] if cjk_heavy else r.get("mobile_ascii_cutoff", r["mobile_cutoff"])
    line1, prev = ct[:fw], ct[:mc] + ("..." if len(ct) > mc else "")
    if len(ct) > max_c:
        errs.append(f"标题总长 {len(ct)} 字超出 {plat} 上限（≤{max_c}）")
    elif cjk_heavy and (len(ct) > r["ideal_max"] or len(ct) < r["ideal_min"]):
        warns.append(f"标题长度 {len(ct)} 字不在推荐区间 {r['ideal_min']}–{r['ideal_max']}")
    mp = re.match(r"^(【[^】]+】|\[[^\]]+\])", ct)
    if mp:
        if len(mp.group(1)) >= 8:
            errs.append(f"开头冗余括号前缀占用 {len(mp.group(1))} 字")
        elif len(mp.group(1)) >= 5:
            warns.append(f"开头括号前缀占用 {len(mp.group(1))} 字")
    if not (re.search(r"\d+|[一二三四五六七八九十百千万]+|[！!?？]", line1) or any(k in line1 for k in _TENSION_KW)):
        warns.append(f"前 {fw} 字缺少强冲突或情绪钩子")
    cb = [w for w in _CLICKBAIT_WORDS if w in ct or w in cth]
    if cb:
        errs.append(f"命中廉价营销号词: {cb}")
    cj = [w for w in _DILUTING_CONJ if w in ct]
    if cj:
        warns.append(f"含稀释并列连词: {cj}")
    sp = [w.strip() for w in forbid if w.strip() and (w.strip() in ct or w.strip() in cth)]
    if sp:
        errs.append(f"命中剧透红线词: {sp}")
    if drama_name and drama_name.strip() and drama_name.strip() not in ct:
        warns.append(f"标题未含精确剧名「{drama_name.strip()}」")
    th_len = len(re.sub(r"\s+", "", cth))
    th_cjk = len(re.findall(r"[\u4e00-\u9fff]", cth)) >= max(3, int(len(cth) * 0.25)) if cth else True
    th_hard = r["thumb_hard_max"] if th_cjk else r.get("thumb_ascii_hard_max", 28)
    th_ideal = r["thumb_ideal_max"] if th_cjk else r.get("thumb_ascii_ideal_max", 20)
    ov = 0.0
    if cth:
        if th_len > th_hard:
            errs.append(f"封面文案 {th_len} 字过长（上限 ≤{th_hard}）")
        elif th_len > th_ideal or th_len < r["thumb_ideal_min"]:
            warns.append(f"封面文案 {th_len} 字不在黄金区间 {r['thumb_ideal_min']}–{th_ideal}")
        tt, tht = _extract_pkg_tokens(ct, drama_name), _extract_pkg_tokens(cth, drama_name)
        if tht:
            ov = round(len(tt & tht) / len(tht), 3)
            if ov > 0.65:
                errs.append(f"封面与标题高度重复（重合率 {ov:.0%}）")
            elif ov > 0.45:
                warns.append(f"封面与标题重复度偏高（重合率 {ov:.0%}）")
    score = max(0, min(100, 100 - len(errs) * 22 - len(warns) * 8))
    out: Dict[str, Any] = {"passed": len(errs) == 0, "packaging_score": score, "platform": plat, "title": ct, "title_chars": len(ct), "mobile_line1": line1, "mobile_preview": prev, "thumb_text": cth, "thumb_chars": th_len, "title_thumb_overlap_ratio": ov, "errors": errs, "warnings": warns}
    if hook_text:
        out["hook_audit"] = _score_hook_light(hook_text, ct, cth, drama_name)
    return out


def _parse_pkg_md(md_text: str) -> Dict[str, Any]:
    def _ef(pats: Sequence[str]) -> str:
        for pat in pats:
            m = re.search(pat, md_text, flags=re.IGNORECASE | re.MULTILINE)
            if m:
                v = m.group(1).strip().strip("`*_ ")
                if v and not v.startswith("<") and v not in {"待选", "TBD", "None", "无"}:
                    return v
        return ""
    sel = {
        "title": _ef([r"(?:Selected\s*Title|选定标题|最终标题)\s*[:：]\s*(.+)$"]),
        "thumb_text": _ef([r"(?:Selected\s*Thumb(?:nail)?\s*Text|选定封面文案|封面短文案)\s*[:：]\s*(.+)$"]),
        "platform": _ef([r"(?:Target\s*Platform|目标平台)\s*[:：]\s*([A-Za-z0-9_-]+)"]).lower(),
        "drama_name": _ef([r"(?:Drama\s*Name|作品名称|剧名)\s*[:：]\s*《?([^》\n]+)》?$"]),
        "spoiler_forbid": [w.strip().strip("`\"'“”") for w in re.split(r"[,，、;；/|]+", _ef([r"(?:keep_secret|Spoiler\s*Forbid|剧透红线(?:禁用词)?)\s*[:：]\s*(.+)$"])) if w.strip() and w.strip() not in {"无", "None", "N/A"}],
    }
    cands: List[Dict[str, str]] = []
    lines = md_text.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        if ln.startswith("|") and ln.endswith("|") and i + 1 < len(lines) and lines[i + 1].strip().startswith("|") and "---" in lines[i + 1]:
            hdrs = [c.strip().lower() for c in ln.strip("|").split("|")]
            tc = next((k for k, h in enumerate(hdrs) if "标题" in h or "title" in h), -1)
            thc = next((k for k, h in enumerate(hdrs) if "封面" in h or "thumb" in h or "cover" in h), -1)
            if tc >= 0:
                j = i + 2
                while j < len(lines) and lines[j].strip().startswith("|"):
                    cells = [c.strip().strip("`*") for c in lines[j].strip().strip("|").split("|")]
                    if len(cells) > tc and cells[tc] and not cells[tc].startswith("<"):
                        cands.append({"title": cells[tc], "thumb_text": cells[thc] if 0 <= thc < len(cells) else ""})
                    j += 1
                i = j
                continue
        i += 1
    return {"selected": sel, "candidates": cands}


def cmd_lint_packaging(args: argparse.Namespace) -> None:
    forbid = [w.strip() for w in (args.spoiler_forbid or "").split(",") if w.strip()]
    hook = args.hook or ""
    if args.copy and Path(args.copy).expanduser().exists():
        hook = Path(args.copy).expanduser().read_text(encoding="utf-8")
    if args.packaging_file:
        p = Path(args.packaging_file).expanduser().resolve()
        parsed = _parse_pkg_md(p.read_text(encoding="utf-8"))
        sel = parsed["selected"]
        plat = args.platform or sel.get("platform") or "bilibili"
        dn = args.drama_name or sel.get("drama_name") or ""
        fb = forbid or sel.get("spoiler_forbid") or []
        sel_res = _lint_one_pkg(sel["title"], sel.get("thumb_text", ""), plat, dn, fb, hook) if sel.get("title") else None
        cand_res = []
        for idx, c in enumerate(parsed["candidates"], start=1):
            r = _lint_one_pkg(c["title"], c.get("thumb_text", ""), plat, dn, fb, hook if (idx == 1 and not sel_res and hook) else "")
            r["index"] = idx
            cand_res.append(r)
        passed_c = sum(1 for c in cand_res if c["passed"])
        _emit({"status": "ok", "packaging_path": str(p), "platform": plat, "passed": (sel_res["passed"] if sel_res else True) and (passed_c > 0 if cand_res else bool(sel_res)), "selected": sel_res, "candidate_count": len(cand_res), "passed_candidate_count": passed_c, "candidates": cand_res})
        return
    if not args.title:
        _emit({"status": "error", "message": "Provide --packaging-file or --title"}, exit_code=1)
    _emit({"status": "ok", **_lint_one_pkg(args.title, args.thumb or "", args.platform or "bilibili", args.drama_name or "", forbid, hook)})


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

    hook_audit: Optional[Dict[str, Any]] = None
    pt, pth, pdn = getattr(args, "title", "") or "", getattr(args, "thumb", "") or "", getattr(args, "drama_name", "") or ""
    if getattr(args, "packaging", "") and Path(args.packaging).expanduser().exists():
        parsed_pkg = _parse_pkg_md(Path(args.packaging).expanduser().read_text(encoding="utf-8"))
        sel = parsed_pkg["selected"]
        pt = pt or sel.get("title") or (parsed_pkg["candidates"][0]["title"] if parsed_pkg["candidates"] else "")
        pth = pth or sel.get("thumb_text") or (parsed_pkg["candidates"][0]["thumb_text"] if parsed_pkg["candidates"] else "")
        pdn = pdn or sel.get("drama_name") or ""
    if pt or pth or getattr(args, "packaging", ""):
        hook_audit = _score_hook_light(text, pt, pth, pdn)

    payload: Dict[str, Any] = {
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
        payload["hook_audit"] = hook_audit
    _emit(payload)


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
    p_ac.add_argument("--packaging", default="")
    p_ac.add_argument("--title", default="")
    p_ac.add_argument("--thumb", default="")
    p_ac.add_argument("--drama-name", default="")
    p_ac.set_defaults(func=cmd_audit_copy)

    p_lp = sub.add_parser("lint-packaging")
    p_lp.add_argument("--packaging-file", default="")
    p_lp.add_argument("--title", default="")
    p_lp.add_argument("--thumb", default="")
    p_lp.add_argument("--platform", default="")
    p_lp.add_argument("--drama-name", default="")
    p_lp.add_argument("--spoiler-forbid", default="")
    p_lp.add_argument("--hook", default="")
    p_lp.add_argument("--copy", default="")
    p_lp.set_defaults(func=cmd_lint_packaging)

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
