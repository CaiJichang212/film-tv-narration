#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Single-source video packaging linter, opening-hook scorer, and copy auditor.

Pure Python stdlib (Python 3.9+ compatible). Anti-Over-Compliance calibrated:
- Deterministic structural/safety checks (empty title/hook, platform max_chars,
  >=8-char bracket prefix, CHEAP_CLICKBAIT_WORDS, keep_secret/spoiler_forbid,
  thumb_hard_max, GREETING_OPENERS) are hard errors.
- Heuristic lexical scoring (STAKES_KEYWORDS, curiosity_contrast, raw 2-gram
  promise_alignment) is advisory (`warnings` + numeric `total_score`), never
  hard-failing `passed` when deterministic checks pass.
- `audit_packaging_markdown` passes whenever `selected_audit["passed"] == True`.
- `audit-copy` scans the full opening window (0..200+ chars) for `keep_secret`
  spoilers (C7 fix) and uses boundary-aware regexes for `_OST_META_CLICHES`.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

PLATFORM_RULES: Dict[str, Dict[str, int]] = {
    "bilibili": {
        "max_chars": 40,
        "ideal_min": 20,
        "ideal_max": 35,
        "front_window": 15,
        "mobile_cutoff": 30,
        "thumb_ideal_min": 4,
        "thumb_ideal_max": 10,
        "thumb_hard_max": 12,
    },
    "youtube": {
        "max_chars": 35,
        "max_ascii_chars": 70,
        "ideal_min": 18,
        "ideal_max": 32,
        "front_window": 18,
        "front_ascii_window": 45,
        "mobile_cutoff": 28,
        "mobile_ascii_cutoff": 55,
        "thumb_ideal_min": 3,
        "thumb_ideal_max": 8,
        "thumb_hard_max": 10,
        "thumb_ascii_ideal_max": 22,
        "thumb_ascii_hard_max": 30,
    },
    "douyin": {
        "max_chars": 30,
        "ideal_min": 14,
        "ideal_max": 24,
        "front_window": 10,
        "mobile_cutoff": 20,
        "thumb_ideal_min": 4,
        "thumb_ideal_max": 8,
        "thumb_hard_max": 10,
    },
    "xiaohongshu": {
        "max_chars": 20,
        "ideal_min": 12,
        "ideal_max": 20,
        "front_window": 10,
        "mobile_cutoff": 18,
        "thumb_ideal_min": 4,
        "thumb_ideal_max": 8,
        "thumb_hard_max": 10,
    },
}

CHEAP_CLICKBAIT_WORDS: Tuple[str, ...] = (
    "震惊",
    "惊呆了",
    "全网疯传",
    "不看后悔",
    "千万别错过",
    "必看神作",
    "居然发生这种事",
    "看到最后我哭了",
    "太震撼了",
    "转发收藏",
)

DILUTING_CONJUNCTIONS: Tuple[str, ...] = (
    "并且",
    "以及",
    "与此同时",
    "而且还",
)

GREETING_OPENERS: Tuple[str, ...] = (
    "大家好",
    "欢迎来到",
    "欢迎收看",
    "今天给大家带来",
    "今天我们来聊聊",
    "本期视频",
    "废话不多说",
    "hello everyone",
    "welcome back",
)

TENSION_KEYWORDS: Tuple[str, ...] = (
    "死", "杀", "疯", "崩", "失忆", "反转", "黑化", "真相", "秘密", "绝望",
    "骗", "救", "逃", "毁", "爆", "神剧", "回归", "惨", "炸", "赌",
    "命", "血", "暗", "冤", "仇", "泪", "刀", "险", "毒", "陷阱",
    "洗牌", "对立", "反目", "灭口", "重逢", "篡改", "造假", "失控", "深渊",
)

STAKES_KEYWORDS: Tuple[str, ...] = (
    "惨死", "重伤", "灭口", "追杀", "绝望", "失忆", "命案", "篡改", "造假",
    "崩溃", "生死", "坠落", "大火", "烈火", "血", "杀掉", "冤", "深渊",
    "洗牌", "危急", "危机", "背叛", "陷阱", "牺牲", "真相", "赌局", "失控",
    "死", "杀", "骗", "逃", "险", "仇", "罪",
)

CONTRAST_MARKERS: Tuple[str, ...] = (
    "却", "竟", "竟然", "偏偏", "可", "然而", "没想到", "结果", "居然",
    "反而", "根本不是", "而是", "谁料", "不料", "殊不知", "反倒",
)

QUESTION_MARKERS: Tuple[str, ...] = (
    "？", "?", "究竟", "到底", "怎么", "为何", "为什么", "谁",
)

_GENERIC_STOPGRAMS: Set[str] = {
    "这个", "那个", "我们", "他们", "她们", "你们", "一个", "已经", "没有",
    "因为", "所以", "但是", "如果", "就是", "不是", "还是", "可以", "自己",
    "什么", "怎么", "时候", "第一", "第1", "神剧", "解说", "剧情", "视频",
    "电影", "韩剧", "美剧", "国产", "高分", "一口", "看完", "深度", "解析",
    "系列", "回归", "开局", "竟然", "居然", "变成", "成了", "结果",
}

_OST_META_CLICHES: Tuple[str, ...] = (
    "直接听",
    "听听这段",
    "这段原声",
    "完整听",
    "安静地听完",
    "听一下原声",
    "原声张力很足",
)

_OST_META_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "直接听",
        re.compile(r"直接听(?!(?:傻|愣|懵|呆|哭|笑|吐|烦|腻|懂|明|清|出|进|不|信|从|命|话|劝|完))"),
    ),
    ("听听这段", re.compile(r"听听这段")),
    ("这段原声", re.compile(r"这段原声")),
    ("完整听", re.compile(r"完整听(?!(?:完|懂|清|过))")),
    ("安静地听完", re.compile(r"安静地听完")),
    ("听一下原声", re.compile(r"听一下原声")),
    ("原声张力很足", re.compile(r"原声张力很足")),
)

_FOURTH_WALL_WORDS: Tuple[str, ...] = (
    "镜头正对着",
    "镜头给到",
    "镜头一转",
    "特写给到",
    "画面切到",
    "摄像机拍到",
)


def flatten_term_args(raw: Any) -> List[str]:
    """Flatten nargs='+' or comma/semicolon-delimited term arguments without splitting spaces."""
    if not raw:
        return []
    items = [raw] if isinstance(raw, str) else list(raw)
    out: List[str] = []
    for entry in items:
        for tok in re.split(r"[,，;；]+", str(entry or "").strip()):
            tok = tok.strip()
            if tok and tok not in out:
                out.append(tok)
    return out


def _is_cjk_heavy(text: str) -> bool:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return cjk >= max(3, int(len(text) * 0.25))


def _normalize_match_text(text: str) -> str:
    cleaned = re.sub(r"[《》【】\[\]()（）「」『』<>\"'“”‘’`]", "", str(text or ""))
    return re.sub(r"\s+", " ", cleaned).strip().lower()


def _match_keywords_non_overlapping(text: str, keywords: Sequence[str]) -> Tuple[List[str], str]:
    """Match keywords longest-first without overlapping spans; returns (hits, masked_text)."""
    remaining = str(text or "")
    hits: List[str] = []
    for kw in sorted(set(keywords), key=len, reverse=True):
        if kw and kw in remaining:
            hits.append(kw)
            remaining = remaining.replace(kw, "\x00" * len(kw))
    return hits, remaining


def normalize_core_drama_name(drama_name: str) -> str:
    """Extract core drama title by stripping episode tags (第N集, S02E02, EP01) and parenthesized subtitles."""
    raw = str(drama_name or "").strip().strip("《》")
    if not raw:
        return ""
    cleaned = re.sub(r"[（(][^）)]*[）)]", " ", raw)
    cleaned = re.sub(
        r"(?:第\s*\d+\s*[季集部期话回]|S\d+E\d+|EP?\s*\d+|Season\s*\d+)",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"[\s\-—–:：/|]+$", "", cleaned)
    cleaned = re.sub(r"^[\s\-—–:：/|]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or raw


def _extract_tokens(text: str, *, exclude_text: str = "") -> Set[str]:
    """Extract distinctive CJK 2-grams and >=2-char alphanumeric tokens for overlap/alignment checks."""
    cleaned = str(text or "")
    if exclude_text:
        for part in re.split(r"[\s,/|]+", exclude_text.strip()):
            if len(part) >= 2:
                cleaned = cleaned.replace(part, " ")
    cleaned = re.sub(
        r"(?:第\s*\d+\s*集|EP\s*\d+|S\d+E\d+|\b0?\d\b$)",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    tokens: Set[str] = set()
    for m in re.findall(r"[A-Za-z0-9]{2,}", cleaned):
        tok = m.lower()
        if tok not in {"ep", "s01", "s02"}:
            tokens.add(tok)
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", cleaned):
        for i in range(len(seg) - 1):
            bg = seg[i : i + 2]
            if bg not in _GENERIC_STOPGRAMS:
                tokens.add(bg)
    return tokens


def extract_opening_excerpt(text: str, *, max_chars: int = 220) -> str:
    """Extract the full opening 15-25s narration window (up to ~200-220 non-ws chars)."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
    first_para = paragraphs[0] if paragraphs else raw
    if len(re.sub(r"\s+", "", first_para)) <= max_chars:
        return first_para
    sents = [s for s in re.split(r"(?<=[。！？!?…])", first_para) if s.strip()]
    acc = ""
    soft_cap = max(120, max_chars - 20)
    for s in sents:
        if len(re.sub(r"\s+", "", acc + s)) <= soft_cap or not acc:
            acc += s
        else:
            break
    return acc.strip()


def score_opening_hook(
    hook_text: str,
    *,
    title: str = "",
    thumb_text: str = "",
    drama_name: str = "",
) -> Dict[str, Any]:
    """Score the opening 15s narration hook (0-100 across 4 dimensions).

    Anti-Over-Compliance: lexical/heuristic dimensions emit advisory `warnings`
    and numeric scores, while `passed` enforces only deterministic checks
    (non-empty hook and zero GREETING_OPENERS).
    """
    raw = str(hook_text or "").strip()
    if not raw:
        return {
            "total_score": 0,
            "passed": False,
            "dimensions": {
                "specificity_stakes": 0,
                "curiosity_contrast": 0,
                "promise_alignment": 0,
                "spoken_pacing": 0,
            },
            "opening_excerpt": "",
            "warnings": ["开篇文案为空"],
        }

    excerpt = extract_opening_excerpt(raw, max_chars=220)
    warnings: List[str] = []

    # 1. Specificity & Stakes (0-25, advisory)
    has_num = bool(
        re.search(r"\d+|[一二三四五六七八九十百千万两]+(?:年|天|小时|分钟|秒|名|个|条|次|起)", excerpt)
    )
    stakes_hits, _ = _match_keywords_non_overlapping(excerpt, STAKES_KEYWORDS)
    spec_score = (9 if has_num else 0) + min(16, len(stakes_hits) * 4)
    if spec_score < 12:
        warnings.append("开篇具体数字/利害赌注偏弱，建议强化时间跨度、具体危机或生死代价")

    # 2. Curiosity Gap & Contrast (0-25, advisory)
    curiosity_src = re.sub(r"可[以能见爱怜惜怕疑靠行笑]|[认许]可", "\x00\x00", excerpt)
    contrast_hits, curiosity_rem = _match_keywords_non_overlapping(curiosity_src, CONTRAST_MARKERS)
    question_hits, _ = _match_keywords_non_overlapping(curiosity_rem, QUESTION_MARKERS)
    curiosity_score = min(15, len(contrast_hits) * 5) + min(10, len(question_hits) * 5)
    if curiosity_score < 12:
        warnings.append("开篇转折反差或悬念提问不足，建议增加反常识转折与结尾悬念问句")

    # 3. Promise Alignment with Title + Thumbnail (0-25, advisory)
    promise_src = f"{title} {thumb_text}".strip()
    alignment_hits: List[str] = []
    alignment_ratio = 1.0
    if promise_src:
        core_drama_name = normalize_core_drama_name(drama_name) if drama_name else ""
        excl_drama = f"{drama_name} {core_drama_name}".strip()
        p_tokens = _extract_tokens(promise_src, exclude_text=excl_drama)
        e_tokens = _extract_tokens(excerpt, exclude_text=excl_drama)
        if p_tokens:
            matched = sorted(p_tokens & e_tokens)
            alignment_hits = matched[:12]
            alignment_ratio = round(len(matched) / len(p_tokens), 3)
            if alignment_ratio >= 0.35 or len(matched) >= 4:
                align_score = 25
            elif alignment_ratio >= 0.22 or len(matched) >= 3:
                align_score = 20
            elif alignment_ratio >= 0.12 or len(matched) >= 2:
                align_score = 15
            elif len(matched) == 1:
                align_score = 10
            else:
                align_score = 4
            if align_score < 15:
                warnings.append(
                    f"开篇前15秒与标题/封面承诺呼应度偏低（命中词元 {len(matched)}/{len(p_tokens)}），存在标题党流失风险"
                )
        else:
            align_score = 20
    else:
        align_score = 20

    # 4. Spoken Pacing & Cleanliness (0-25; GREETING_OPENERS is deterministic hard gate)
    pacing_score = 25
    lower_ex = excerpt.lower()
    greeting_hits = [g for g in GREETING_OPENERS if g in lower_ex]
    if greeting_hits:
        pacing_score -= 15
        warnings.append(f"开篇包含低效寒暄/套话: {greeting_hits}")

    sents = [s.strip() for s in re.split(r"[。！？!?]+", excerpt) if s.strip()]
    sent_lens = [len(re.sub(r"\s+", "", s)) for s in sents]
    avg_len = round(sum(sent_lens) / max(1, len(sent_lens)), 1)
    max_len = max(sent_lens) if sent_lens else 0
    if len(sents) < 2:
        pacing_score -= 6
        warnings.append("开篇句子切分偏少，建议拆成多句短平快口播句")
    if avg_len > 36:
        pacing_score -= 6
        warnings.append(f"开篇平均句长偏长（{avg_len}字），建议控制在 15–32 字以提升口播节奏")
    if max_len > 55:
        pacing_score -= 4
        warnings.append(f"开篇存在超长句（{max_len}字），不利于字幕切分与配音气口")
    pacing_score = max(0, pacing_score)

    total = spec_score + curiosity_score + align_score + pacing_score
    return {
        "total_score": total,
        "passed": not greeting_hits,
        "dimensions": {
            "specificity_stakes": spec_score,
            "curiosity_contrast": curiosity_score,
            "promise_alignment": align_score,
            "spoken_pacing": pacing_score,
        },
        "alignment_ratio": alignment_ratio,
        "alignment_hits": alignment_hits,
        "avg_sentence_chars": avg_len,
        "opening_chars": len(re.sub(r"\s+", "", excerpt)),
        "opening_excerpt": excerpt[:120] + ("..." if len(excerpt) > 120 else ""),
        "warnings": warnings,
    }


def lint_packaging(
    title: str,
    thumb_text: str = "",
    *,
    platform: str = "bilibili",
    drama_name: str = "",
    spoiler_forbid: Sequence[str] = (),
    hook_text: str = "",
) -> Dict[str, Any]:
    """Lint a video Title + Thumbnail pairing against platform rules and packaging best practices."""
    plat = (platform or "bilibili").strip().lower()
    if plat not in PLATFORM_RULES:
        plat = "bilibili"
    rules = PLATFORM_RULES[plat]

    clean_title = str(title or "").strip()
    clean_thumb = str(thumb_text or "").strip()
    errors: List[str] = []
    warnings: List[str] = []

    if not clean_title:
        return {
            "passed": False,
            "packaging_score": 0,
            "platform": plat,
            "title": clean_title,
            "thumb_text": clean_thumb,
            "errors": ["标题不能为空"],
            "warnings": [],
        }

    cjk_heavy = _is_cjk_heavy(clean_title)
    title_len = len(clean_title)
    max_chars = rules["max_chars"] if cjk_heavy else rules.get("max_ascii_chars", rules["max_chars"])
    front_win = rules["front_window"] if cjk_heavy else rules.get("front_ascii_window", rules["front_window"])
    mob_cut = rules["mobile_cutoff"] if cjk_heavy else rules.get("mobile_ascii_cutoff", rules["mobile_cutoff"])

    mobile_line1 = clean_title[:front_win]
    mobile_preview = clean_title[:mob_cut] + ("..." if title_len > mob_cut else "")

    # 1. Title length checks
    if title_len > max_chars:
        errors.append(f"标题总长 {title_len} 字超出 {plat} 平台上限（≤{max_chars} 字）")
    elif cjk_heavy and title_len > rules["ideal_max"]:
        warnings.append(
            f"标题长度 {title_len} 字略长（建议 {rules['ideal_min']}–{rules['ideal_max']} 字，防移动端截断）"
        )
    elif cjk_heavy and title_len < rules["ideal_min"]:
        warnings.append(
            f"标题长度 {title_len} 字偏短，信息钩子可能不充分（建议 {rules['ideal_min']}–{rules['ideal_max']} 字）"
        )

    # 2. Golden front-window prefix waste & tension check
    m_prefix = re.match(r"^(【[^】]+】|\[[^\]]+\])", clean_title)
    if m_prefix:
        plen = len(m_prefix.group(1))
        if plen >= 8:
            errors.append(
                f"开头冗余括号前缀「{m_prefix.group(1)}」占用 {plen} 字，挤占前 {front_win} 字黄金生死线"
            )
        elif plen >= 5:
            warnings.append(f"开头括号前缀「{m_prefix.group(1)}」占用 {plen} 字，建议后置或精简")

    has_front_tension = (
        bool(
            re.search(
                r"\d+|(?<!第)[一二三四五六七八九十百千万两]+(?:年|月|天|日|夜|小时|分钟|秒|名|条|次|起|人|命|万|亿|倍|桩|局|场)|(?<!第)[二三四五六七八九十百千万两]+个|[！!?？]",
                mobile_line1,
            )
        )
        or any(k in mobile_line1 for k in TENSION_KEYWORDS)
    )
    if not has_front_tension:
        warnings.append(
            f"前 {front_win} 字「{mobile_line1}」缺少强冲突、数字或情绪钩子，移动端首行抓眼力偏弱"
        )

    # 3. Cheap clickbait & diluting conjunctions
    clickbait_hits = [w for w in CHEAP_CLICKBAIT_WORDS if w in clean_title or w in clean_thumb]
    if clickbait_hits:
        errors.append(f"命中廉价营销号词（易被判定标题党降权）: {clickbait_hits}")

    conj_hits = [w for w in DILUTING_CONJUNCTIONS if w in clean_title]
    if conj_hits:
        warnings.append(f"标题包含稀释好奇心缺口的并列连词: {conj_hits}")

    # 4. Spoiler redline check (case-folded + bracket-normalized)
    norm_title = _normalize_match_text(clean_title)
    norm_thumb = _normalize_match_text(clean_thumb)
    forbid_clean = [str(w).strip() for w in spoiler_forbid if str(w).strip()]
    spoiler_hits: List[str] = []
    for w in forbid_clean:
        nw = _normalize_match_text(w)
        if nw and (nw in norm_title or nw in norm_thumb):
            spoiler_hits.append(w)
    if spoiler_hits:
        errors.append(f"标题/封面命中剧透红线词（keep_secret）: {spoiler_hits}")

    # 5. SEO drama name check (with smart core-name normalization)
    seo_drama_present: Optional[bool] = None
    core_drama_name = normalize_core_drama_name(drama_name) if drama_name else ""
    if drama_name and drama_name.strip():
        dn = drama_name.strip()
        seo_drama_present = (dn in clean_title) or (
            bool(core_drama_name) and core_drama_name in clean_title
        )
        if not seo_drama_present:
            disp_dn = core_drama_name or dn
            warnings.append(f"标题未包含精确作品名「{disp_dn}」，可能损失平台搜索与长尾推荐流量")

    # 6. Title x Thumbnail complementarity & length check
    thumb_len = len(re.sub(r"\s+", "", clean_thumb))
    thumb_cjk_heavy = _is_cjk_heavy(clean_thumb) if clean_thumb else True
    thumb_hard_max = (
        rules["thumb_hard_max"] if thumb_cjk_heavy else rules.get("thumb_ascii_hard_max", 28)
    )
    thumb_ideal_max = (
        rules["thumb_ideal_max"] if thumb_cjk_heavy else rules.get("thumb_ascii_ideal_max", 20)
    )
    overlap_ratio = 0.0
    overlap_tokens: List[str] = []
    excl_drama = f"{drama_name} {core_drama_name}".strip()
    if clean_thumb:
        if thumb_len > thumb_hard_max:
            errors.append(
                f"封面文案 {thumb_len} 字过长（上限 ≤{thumb_hard_max} 字，手机小图无法 0.5 秒看清）"
            )
        elif thumb_len > thumb_ideal_max or thumb_len < rules["thumb_ideal_min"]:
            warnings.append(
                f"封面文案 {thumb_len} 字不在黄金区间（推荐 {rules['thumb_ideal_min']}–{thumb_ideal_max} 字）"
            )
        t_toks = _extract_tokens(clean_title, exclude_text=excl_drama)
        th_toks = _extract_tokens(clean_thumb, exclude_text=excl_drama)
        if th_toks:
            shared = sorted(t_toks & th_toks)
            overlap_tokens = shared
            overlap_ratio = round(len(shared) / len(th_toks), 3)
            if len(th_toks) <= 4:
                is_hard_overlap = len(shared) >= 3 or overlap_ratio > 0.80
            else:
                is_hard_overlap = overlap_ratio > 0.65
            if is_hard_overlap:
                errors.append(
                    f"封面与标题高度重复（重合率 {overlap_ratio:.0%}，重复词元 {shared}），浪费双通道信息位"
                )
            elif overlap_ratio > 0.45:
                warnings.append(
                    f"封面与标题重复度偏高（重合率 {overlap_ratio:.0%}，建议 ≤45% 形成互补）"
                )

    score = max(0, min(100, 100 - len(errors) * 22 - len(warnings) * 8))
    result: Dict[str, Any] = {
        "passed": len(errors) == 0,
        "packaging_score": score,
        "platform": plat,
        "title": clean_title,
        "title_chars": title_len,
        "mobile_line1": mobile_line1,
        "mobile_preview": mobile_preview,
        "thumb_text": clean_thumb,
        "thumb_chars": thumb_len,
        "title_thumb_overlap_ratio": overlap_ratio,
        "overlap_tokens": overlap_tokens,
        "seo_drama_present": seo_drama_present,
        "core_drama_name": core_drama_name,
        "errors": errors,
        "warnings": warnings,
    }

    if hook_text and hook_text.strip():
        hook_audit = score_opening_hook(
            hook_text,
            title=clean_title,
            thumb_text=clean_thumb,
            drama_name=drama_name,
        )
        result["hook_audit"] = hook_audit
        if not hook_audit.get("passed", False):
            result["passed"] = False
            result["errors"].append("开篇前15秒钩子未通过确定性校验（为空或包含寒暄开场）")
    return result


def _split_md_table_row(raw_row: str) -> List[str]:
    stripped = raw_row.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith(r"\|"):
        stripped = stripped[:-1]
    return [cell.replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", stripped)]


def parse_packaging_markdown(md_text: str) -> Dict[str, Any]:
    """Parse Stage 2.5 packaging.md to extract selected packaging, spoiler redlines, and candidate rows."""
    text = str(md_text or "")
    selected: Dict[str, Any] = {
        "title": "",
        "thumb_text": "",
        "platform": "",
        "drama_name": "",
        "cover_timestamps": [],
        "spoiler_forbid": [],
    }

    def _extract_field(patterns: Sequence[str]) -> str:
        for pat in patterns:
            m = re.search(pat, text, flags=re.IGNORECASE | re.MULTILINE)
            if m:
                val = m.group(1).strip().strip("`*_ ")
                if val and not val.startswith("<") and val not in {"待选", "TBD", "None", "无"}:
                    return val
        return ""

    selected["title"] = _extract_field(
        [r"(?:Selected\s*Title|选定标题|最终标题)[*_` \t]*[:：]\s*(.+)$"]
    )
    selected["thumb_text"] = _extract_field(
        [r"(?:Selected\s*Thumb(?:nail)?\s*Text|选定封面文案|封面短文案)[*_` \t]*[:：]\s*(.+)$"]
    )
    selected["platform"] = _extract_field(
        [r"(?:Target\s*Platform|目标平台)[*_` \t]*[:：]\s*[*_` \t]*([A-Za-z0-9_-]+)"]
    ).lower()
    selected["drama_name"] = _extract_field(
        [r"(?:Drama\s*Name|作品名称|剧名)[*_` \t]*[:：]\s*[*_` \t]*《?([^》\n]+)》?$"]
    )

    ts_raw = _extract_field(
        [r"(?:Selected\s*Cover\s*Timestamps?|候选封面时间戳|封面时间戳)[*_` \t]*[:：]\s*(.+)$"]
    )
    if ts_raw:
        selected["cover_timestamps"] = [
            t.strip()
            for t in re.split(r"[,，、\s]+", ts_raw)
            if re.match(r"^\d+(?::\d{2}){1,2}(?:[.,]\d+)?$|^\d+(?:\.\d+)?$", t.strip())
        ]

    forbid_raw = _extract_field(
        [r"(?:keep_secret|Spoiler\s*Forbid|剧透红线(?:禁用词)?)[*_` \t]*[:：]\s*(.+)$"]
    )
    if forbid_raw:
        selected["spoiler_forbid"] = [
            w.strip().strip("`\"'“”")
            for w in re.split(r"[,，、;；/|]+", forbid_raw)
            if w.strip() and w.strip() not in {"无", "None", "N/A"}
        ]

    candidates: List[Dict[str, str]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("|") and line.endswith("|") and i + 1 < len(lines):
            sep = lines[i + 1].strip()
            if sep.startswith("|") and "---" in sep:
                headers = [c.strip().lower() for c in _split_md_table_row(line)]
                title_col = next((idx for idx, h in enumerate(headers) if "标题" in h or "title" in h), -1)
                thumb_col = next(
                    (idx for idx, h in enumerate(headers) if "封面" in h or "thumb" in h or "cover" in h),
                    -1,
                )
                arch_col = next(
                    (
                        idx
                        for idx, h in enumerate(headers)
                        if "流派" in h or "方向" in h or "策略" in h or "archetype" in h
                    ),
                    -1,
                )
                if title_col >= 0:
                    j = i + 2
                    while j < len(lines) and lines[j].strip().startswith("|"):
                        cells = [c.strip().strip("`*") for c in _split_md_table_row(lines[j])]
                        if len(cells) > title_col and cells[title_col]:
                            cand_title = cells[title_col]
                            cand_thumb = cells[thumb_col] if (0 <= thumb_col < len(cells)) else ""
                            cand_arch = cells[arch_col] if (0 <= arch_col < len(cells)) else ""
                            if not cand_title.startswith("<"):
                                candidates.append(
                                    {
                                        "archetype": cand_arch,
                                        "title": cand_title,
                                        "thumb_text": cand_thumb,
                                    }
                                )
                        j += 1
                    i = j
                    continue
        i += 1

    if not selected["title"] and candidates:
        selected["fallback_top_candidate"] = candidates[0]

    return {
        "selected": selected,
        "candidates": candidates,
    }


def audit_packaging_markdown(
    md_path: str | Path,
    *,
    platform: str = "",
    drama_name: str = "",
    spoiler_forbid: Sequence[str] = (),
    hook_text: str = "",
) -> Dict[str, Any]:
    """Batch-lint candidate titles/thumbnails and the selected packaging in a packaging.md file."""
    p = Path(md_path).expanduser().resolve()
    if not p.exists():
        raise FileNotFoundError(f"Packaging file not found: {md_path}")
    parsed = parse_packaging_markdown(p.read_text(encoding="utf-8"))
    sel = parsed["selected"]
    eff_platform = (platform or sel.get("platform") or "bilibili").strip().lower()
    eff_drama = drama_name or sel.get("drama_name") or ""
    eff_forbid = list(spoiler_forbid) if spoiler_forbid else list(sel.get("spoiler_forbid") or [])

    selected_audit: Optional[Dict[str, Any]] = None
    if sel.get("title"):
        selected_audit = lint_packaging(
            sel["title"],
            sel.get("thumb_text", ""),
            platform=eff_platform,
            drama_name=eff_drama,
            spoiler_forbid=eff_forbid,
            hook_text=hook_text,
        )

    candidate_audits: List[Dict[str, Any]] = []
    for idx, cand in enumerate(parsed["candidates"], start=1):
        res = lint_packaging(
            cand["title"],
            cand.get("thumb_text", ""),
            platform=eff_platform,
            drama_name=eff_drama,
            spoiler_forbid=eff_forbid,
            hook_text=hook_text if (idx == 1 and not selected_audit and hook_text) else "",
        )
        res["index"] = idx
        if cand.get("archetype"):
            res["archetype"] = cand["archetype"]
        candidate_audits.append(res)

    passed_candidates = sum(1 for c in candidate_audits if c["passed"])
    ranked = sorted(
        candidate_audits, key=lambda x: (x["passed"], x["packaging_score"]), reverse=True
    )
    top3 = ranked[:3]
    top3_passed = len(top3) == 3 and all(c["passed"] for c in top3)
    gate_errors: List[str] = []

    if selected_audit is not None:
        if not selected_audit["passed"]:
            gate_errors.append("选定标题/封面未通过规则校验")
    elif candidate_audits:
        if passed_candidates == 0:
            gate_errors.append("候选标题/封面矩阵无一通过规则校验")
        elif not top3_passed:
            failed_top = [c["index"] for c in top3 if not c["passed"]]
            gate_errors.append(
                f"Top-3 候选标题/封面集合存在未通过项 (index={failed_top})，需补齐至少 3 条全绿候选方案"
            )
    else:
        gate_errors.append("未找到选定标题或候选标题矩阵")

    all_passed = len(gate_errors) == 0

    return {
        "packaging_path": str(p),
        "platform": eff_platform,
        "drama_name": eff_drama,
        "spoiler_forbid": eff_forbid,
        "passed": all_passed,
        "top3_passed": top3_passed,
        "errors": gate_errors,
        "selected": selected_audit,
        "candidate_count": len(candidate_audits),
        "passed_candidate_count": passed_candidates,
        "top_ranked": [
            {
                "index": c["index"],
                "archetype": c.get("archetype", ""),
                "title": c["title"],
                "thumb_text": c["thumb_text"],
                "packaging_score": c["packaging_score"],
                "passed": c["passed"],
            }
            for c in top3
        ],
        "candidates": candidate_audits,
    }


def cmd_lint_packaging(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    forbid = flatten_term_args(getattr(args, "spoiler_forbid", []))
    hook = getattr(args, "hook", "") or ""
    copy_arg = getattr(args, "copy", "") or ""
    if copy_arg and Path(copy_arg).expanduser().exists():
        hook = Path(copy_arg).expanduser().read_text(encoding="utf-8")

    pkg_file = getattr(args, "packaging_file", "") or ""
    if pkg_file:
        audited = audit_packaging_markdown(
            pkg_file,
            platform=getattr(args, "platform", "") or "",
            drama_name=getattr(args, "drama_name", "") or "",
            spoiler_forbid=forbid,
            hook_text=hook,
        )
        payload: Dict[str, Any] = {"status": "ok", **audited}
        if bool(getattr(args, "compact", False)):
            payload.pop("candidates", None)
        emit_fn(payload, 0)
        return

    title = getattr(args, "title", "") or ""
    if not title:
        emit_fn({"status": "error", "message": "Provide --packaging-file or --title"}, 1)
        return
    res = lint_packaging(
        title,
        getattr(args, "thumb", "") or "",
        platform=getattr(args, "platform", "") or "bilibili",
        drama_name=getattr(args, "drama_name", "") or "",
        spoiler_forbid=forbid,
        hook_text=hook,
    )
    emit_fn({"status": "ok", **res}, 0)


def cmd_audit_copy(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    copy_path = Path(args.copy).expanduser().resolve()
    if not copy_path.exists():
        emit_fn({"status": "error", "message": f"Narration copy not found: {args.copy}"}, 1)
        return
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

    ost_hits = [label for label, pat in _OST_META_PATTERNS if pat.search(text)]
    fw_hits = [w for w in _FOURTH_WALL_WORDS if w in text]
    forbid_hits = [w for w in flatten_term_args(getattr(args, "forbid", [])) if w in text]
    missing_required = [w for w in flatten_term_args(getattr(args, "require", [])) if w not in text]

    term_counts: Dict[str, Dict[str, int]] = {}
    sub_text = ""
    sub_arg = getattr(args, "subtitles", "") or ""
    if sub_arg and Path(sub_arg).expanduser().exists():
        sub_text = Path(sub_arg).expanduser().read_text(encoding="utf-8")
    for term in flatten_term_args(getattr(args, "terms", [])):
        term_counts[term] = {
            "in_copy": text.count(term),
            "in_subtitles": sub_text.count(term) if sub_text else -1,
        }

    issues: List[str] = []
    target_check: Optional[Dict[str, Any]] = None
    target_chars = int(getattr(args, "target_chars", 0) or 0)
    if target_chars > 0:
        tol = float(getattr(args, "tolerance", 0.07))
        lo = int(round(target_chars * (1.0 - tol)))
        hi = int(round(target_chars * (1.0 + tol)))
        in_range = lo <= non_ws_chars <= hi
        target_check = {
            "target": target_chars,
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
        issues.append(f"命中禁用词: {forbid_hits}")
    if missing_required:
        issues.append(f"缺少必含词: {missing_required}")

    hook_audit: Optional[Dict[str, Any]] = None
    opening_keep_secret_hits: List[str] = []
    pt = getattr(args, "title", "") or ""
    pth = getattr(args, "thumb", "") or ""
    pdn = getattr(args, "drama_name", "") or ""
    pkg_arg = getattr(args, "packaging", "") or ""
    if pkg_arg:
        pkg_path = Path(pkg_arg).expanduser().resolve()
        if not pkg_path.exists():
            emit_fn({"status": "error", "message": f"Packaging file not found: {pkg_arg}"}, 1)
            return
        parsed_pkg = parse_packaging_markdown(pkg_path.read_text(encoding="utf-8"))
        sel = parsed_pkg["selected"]
        pt = pt or sel.get("title") or (
            parsed_pkg["candidates"][0]["title"] if parsed_pkg["candidates"] else ""
        )
        pth = pth or sel.get("thumb_text") or (
            parsed_pkg["candidates"][0]["thumb_text"] if parsed_pkg["candidates"] else ""
        )
        pdn = pdn or sel.get("drama_name") or ""
        pkg_keep_secret = sel.get("spoiler_forbid") or []
        if pkg_keep_secret:
            # C7: scan full opening window (0..220 chars), NOT 120-char display excerpt
            open_ex = extract_opening_excerpt(text, max_chars=220)
            norm_open = _normalize_match_text(open_ex)
            for term in pkg_keep_secret:
                nt = _normalize_match_text(term)
                if nt and nt in norm_open and term not in opening_keep_secret_hits:
                    opening_keep_secret_hits.append(term)
            if opening_keep_secret_hits:
                issues.append(f"开篇前15秒命中剧透红线词 (keep_secret): {opening_keep_secret_hits}")

    if pt or pth or pkg_arg:
        hook_audit = score_opening_hook(text, title=pt, thumb_text=pth, drama_name=pdn)
        if not hook_audit.get("passed", True):
            issues.append(
                f"开篇钩子审核未通过（得分 {hook_audit.get('total_score', 0)}/100，存在寒暄开场或为空）"
            )

    para_stats = [
        {"index": idx, "chars": len(re.sub(r"\s+", "", p)), "preview": p[:80]}
        for idx, p in enumerate(paragraphs, start=1)
    ]
    top_longest_paragraphs = sorted(para_stats, key=lambda x: (-x["chars"], x["index"]))[:3]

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
        "top_longest_paragraphs": top_longest_paragraphs,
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
    if pkg_arg:
        payload["opening_keep_secret_hits"] = opening_keep_secret_hits
        payload["opening_spoiler_hits"] = opening_keep_secret_hits
    emit_fn(payload, 0)
