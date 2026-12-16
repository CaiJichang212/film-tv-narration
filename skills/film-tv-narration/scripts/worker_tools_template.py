#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Zero-dependency workspace-local helper emitted into <work_dir>/_worker_tools.py.

Allows sandboxed swarm workers (packager, copywriter, sm-part-*, vf-fix-*) and Coordinator to run
deterministic pure-stdlib workflows (audit-copy, lint-packaging, check-shard, query-cuts, slice-ids,
run-state, series-profile, split-episode, slice-verify, assemble-vf-report, assemble-visual-notes,
voice-config-show, validate-script --no-probe, merge-scripts --json-only) directly inside the
workspace with Python stdlib only (zero BypassSandbox waits).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

try:
    import tomllib
except ImportError:
    tomllib = None  # type: ignore[assignment]

WORKER_TOOLS_VERSION = "2.14.0"
_COMPACT_MODE = False
_EXPECTED_CPS_AT_1_2X = 5.95
_P10_SAFE_CPS_AT_1_2X = 4.85
_P10_FREEZE_RATIO_LIMIT = 1.50
_WARN_RATIO_LIMIT = 1.30
_OVERLONG_TRIM_RATIO = 1.35
OVERLONG_SOURCE_TRIM_MIN_SEC = 4.0
_OVERLONG_TRIM_MIN_SEC = OVERLONG_SOURCE_TRIM_MIN_SEC
_PROTECTED_PROFILE_BOOL_KEYS = frozenset({"subtitle_mask_enabled", "subtitle_mask_all", "no_upscale", "subtitle_enabled", "auto_bottom_bar"})
_CALIBRATED_HEADER_RE = re.compile(r"^#\s*(?:Calibrated\s+(?:offset|scale)|Offset\s+applied)\s*:", re.IGNORECASE | re.MULTILINE)
_SRT_ARROW_RE = re.compile(r"(?P<start>\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(?P<end>\d{2}:\d{2}:\d{2}[,.]\d{3})")

_PLATFORM_RULES: Dict[str, Dict[str, int]] = {
    "bilibili": {"max_chars": 40, "ideal_min": 20, "ideal_max": 35, "front_window": 15, "mobile_cutoff": 30, "thumb_ideal_min": 4, "thumb_ideal_max": 10, "thumb_hard_max": 12},
    "youtube": {"max_chars": 35, "max_ascii_chars": 70, "ideal_min": 18, "ideal_max": 32, "front_window": 18, "front_ascii_window": 45, "mobile_cutoff": 28, "mobile_ascii_cutoff": 55, "thumb_ideal_min": 3, "thumb_ideal_max": 8, "thumb_hard_max": 10, "thumb_ascii_ideal_max": 22, "thumb_ascii_hard_max": 30},
    "douyin": {"max_chars": 30, "ideal_min": 14, "ideal_max": 24, "front_window": 10, "mobile_cutoff": 20, "thumb_ideal_min": 4, "thumb_ideal_max": 8, "thumb_hard_max": 10},
    "xiaohongshu": {"max_chars": 20, "ideal_min": 12, "ideal_max": 20, "front_window": 10, "mobile_cutoff": 18, "thumb_ideal_min": 4, "thumb_ideal_max": 8, "thumb_hard_max": 10},
}
_CLICKBAIT_WORDS = ("震惊", "惊呆了", "全网疯传", "不看后悔", "千万别错过", "必看神作", "居然发生这种事", "看到最后我哭了", "太震撼了", "转发收藏")
_DILUTING_CONJ = ("并且", "以及", "与此同时", "而且还")
_GREETING_OPENERS = ("大家好", "欢迎来到", "欢迎收看", "今天给大家带来", "今天我们来聊聊", "本期视频", "废话不多说", "hello everyone", "welcome back")
_TENSION_KW = ("死", "杀", "疯", "崩", "失忆", "反转", "黑化", "真相", "秘密", "绝望", "骗", "救", "逃", "毁", "爆", "神剧", "回归", "惨", "炸", "赌", "命", "血", "暗", "冤", "仇", "泪", "刀", "险", "毒", "陷阱", "洗牌", "对立", "反目", "灭口", "重逢", "篡改", "造假", "失控", "深渊")
_STAKES_KW = (
    "惨死", "重伤", "灭口", "追杀", "绝望", "失忆", "命案", "篡改", "造假",
    "崩溃", "生死", "坠落", "大火", "烈火", "血", "杀掉", "冤", "深渊",
    "洗牌", "危急", "危机", "背叛", "陷阱", "牺牲", "真相", "赌局", "失控",
    "死", "杀", "骗", "逃", "险", "仇", "罪",
)
_CONTRAST_KW = ("却", "竟", "竟然", "偏偏", "可", "然而", "没想到", "结果", "居然", "反而", "根本不是", "而是", "谁料", "不料", "殊不知", "反倒")
_QUESTION_KW = ("？", "?", "究竟", "到底", "怎么", "为何", "为什么", "谁")
_STOPGRAMS: Set[str] = {"这个", "那个", "我们", "他们", "她们", "你们", "一个", "已经", "没有", "因为", "所以", "但是", "如果", "就是", "不是", "还是", "可以", "自己", "什么", "怎么", "时候", "第一", "第1", "神剧", "解说", "剧情", "视频", "电影", "韩剧", "美剧", "国产", "高分", "一口", "看完", "深度", "解析", "系列", "回归", "开局", "竟然", "居然", "变成", "成了", "结果"}
_ANCHOR_STOPWORDS = frozenset({
    "这个", "那个", "我们", "他们", "她们", "你们", "一个", "已经", "没有", "因为", "所以", "但是",
    "如果", "就是", "不是", "还是", "可以", "自己", "什么", "怎么", "时候", "突然", "立刻", "直接",
    "随后", "然后", "此时", "原来", "其实", "竟然", "居然", "开始", "终于", "继续", "发现", "知道",
    "看到", "听到", "告诉", "这里", "那里", "现在", "以前", "之后", "之前", "一直", "一样", "这样",
})
_OST_META_CLICHES = ("直接听", "听听这段", "这段原声", "完整听", "安静地听完", "听一下原声", "原声张力很足")
_FOURTH_WALL_WORDS = ("镜头正对着", "镜头给到", "镜头一转", "特写给到", "画面切到", "摄像机拍到")
_TS_RANGE_RE = re.compile(
    r"^(?P<sh>\d{2}):(?P<sm>\d{2}):(?P<ss>\d{2})[,.](?P<sms>\d{3})-"
    r"(?P<eh>\d{2}):(?P<em>\d{2}):(?P<es>\d{2})[,.](?P<ems>\d{3})$"
)
_SCENE_CUT_RE = re.compile(r"\((?P<sec>[0-9]+(?:\.[0-9]+)?)s\)")
_PLOT_TS_RANGE_RE = re.compile(
    r"(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?)\s*[-–—~至到]\s*(\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?)"
)
CAMEO_CREDIT_RE = re.compile(r"(感谢.{0,12}客串|特别出演|友情出演|友情客串|下集预告|本剧纯属虚构)")
_HARDCODED_SUBTITLES_RE = re.compile(r"(?:\*\*)?Hardcoded\s+Subtitles(?:\*\*)?\s*[:：]\s*([^\n]+)", re.IGNORECASE)
_EXCLUSION_HINT_RE = re.compile(
    r"(?:\*\*)?(?:Hard\s+Exclusion\s+Ranges?|Exclusion\s+Hints?|Exclude\s+Ranges?|硬排除(?:区间)?|片头(?:排除)?|片尾(?:排除)?)(?:\*\*)?\s*[:：]\s*([^\n]+)",
    re.IGNORECASE,
)
_SECRET_KEY_SUBSTR_RE = re.compile(r"(?:key|secret|token|password|passwd|auth|credential|apikey)", re.IGNORECASE)
_SECRET_KEY_WORD_RE = re.compile(r"(?:^|[_\-\s])(?:sk|ak)(?:$|[_\-\s])", re.IGNORECASE)
_SECRET_EXACT_KEYS = frozenset({"sk", "ak", "api_key", "apikey", "token", "access_token", "auth_token", "authorization", "password", "secret", "client_secret"})
_SUB_VIDEO_HDR_RE = re.compile(r"^#\s*视频\s*(\d+)(?:\s*[:：]\s*(.+?))?\s*$")
_SUB_FILE_HDR_RE = re.compile(r"^#?\s*字幕文件\s*[:：]")
_EXPORT_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")
_VAR_REF_RE = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?")
DEFAULT_VOICE_PROFILE_PATH = Path.home() / ".gemini" / "config" / "narratoai-film-narration" / "voice_config.toml"


def _emit(payload: Dict[str, Any], exit_code: int = 0) -> None:
    if _COMPACT_MODE:
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    if exit_code != 0:
        sys.exit(exit_code)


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
    best: Optional[str] = None
    for m in _HARDCODED_SUBTITLES_RE.finditer(text or ""):
        norm = _normalize_hardcoded_subtitles(m.group(1))
        if norm == "yes":
            return "yes"
        if norm == "no":
            best = "no"
        elif norm is not None and best is None:
            best = norm
    return best


def _merge_hardcoded_subtitles(current: Optional[str], incoming: Optional[str]) -> Optional[str]:
    cur = _normalize_hardcoded_subtitles(current) if current else None
    inc = _normalize_hardcoded_subtitles(incoming) if incoming else None
    if inc in ("yes", "no"):
        return "yes" if cur == "yes" else inc
    if cur in ("yes", "no"):
        return cur
    return inc or cur


def _is_secret_key(key: str) -> bool:
    k = str(key or "").strip().lower()
    if not k:
        return False
    if k in _SECRET_EXACT_KEYS:
        return True
    if _SECRET_KEY_SUBSTR_RE.search(k):
        return True
    if _SECRET_KEY_WORD_RE.search(k):
        return True
    return False


def _mask_secret_str(val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, str):
        if not val:
            return val
        text = val
    else:
        text = str(val)
        if not text:
            return text
    if len(text) <= 12:
        return "***"
    return f"{text[:3]}***{text[-3:]}"


def _redact_url_secrets(text: str) -> str:
    if "://" not in text:
        return text
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return text
    netloc = parsed.netloc
    changed = False
    if "@" in netloc:
        userinfo, hostport = netloc.rsplit("@", 1)
        if ":" in userinfo:
            netloc = f"***:***@{hostport}"
        else:
            netloc = f"***@{hostport}"
        changed = True
    query = parsed.query
    if query:
        pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
        new_pairs: List[Tuple[str, str]] = []
        for qk, qv in pairs:
            if _is_secret_key(qk) and qv:
                new_pairs.append((qk, "***"))
                changed = True
            else:
                new_pairs.append((qk, qv))
        if changed:
            query = urllib.parse.urlencode(new_pairs, safe="*")
    if not changed:
        return text
    return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path, query, parsed.fragment))


def _redact_recursive(obj: Any, *, force_mask: bool = False) -> Any:
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            is_sec = force_mask or _is_secret_key(str(k))
            out[k] = _redact_recursive(v, force_mask=is_sec)
        return out
    if isinstance(obj, list):
        return [_redact_recursive(item, force_mask=force_mask) for item in obj]
    if force_mask:
        if obj is None or obj == "":
            return obj
        return _mask_secret_str(obj)
    if isinstance(obj, str):
        return _redact_url_secrets(obj)
    return obj


def _flatten_term_args(raw: Any) -> List[str]:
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


def _ms_to_timestamp(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{milli:03d}"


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


_STRICT_HMS_RE = re.compile(r"^(?P<h>\d{1,2}):(?P<m>\d{2}):(?P<s>\d{2}(?:[.,]\d{1,3})?)$")
_STRICT_MS_RE = re.compile(r"^(?P<m>\d{1,3}):(?P<s>\d{2}(?:[.,]\d{1,3})?)$")
_STRICT_SEC_RE = re.compile(r"^\d+(?:\.\d+)?$")


def _strict_time_to_ms(raw: str) -> int:
    text = str(raw or "").strip()
    if not text:
        raise ValueError("Empty timestamp value")
    m_hms = _STRICT_HMS_RE.match(text)
    if m_hms:
        h = int(m_hms.group("h"))
        m = int(m_hms.group("m"))
        s = float(m_hms.group("s").replace(",", "."))
        if m >= 60 or s >= 60.0:
            raise ValueError(f"Invalid HH:MM:SS timestamp: {raw}")
        return int(round((h * 3600 + m * 60 + s) * 1000))
    m_ms = _STRICT_MS_RE.match(text)
    if m_ms:
        m = int(m_ms.group("m"))
        s = float(m_ms.group("s").replace(",", "."))
        if s >= 60.0:
            raise ValueError(f"Invalid MM:SS timestamp: {raw}")
        return int(round((m * 60 + s) * 1000))
    if _STRICT_SEC_RE.match(text):
        return int(round(float(text) * 1000))
    raise ValueError(f"Unsupported or malformed timestamp format: {raw}")


def _strip_optional_vid_prefix(part: str, *, allow_colon_vid: bool = False) -> Tuple[Optional[int], str]:
    text = str(part or "").strip()
    if "@" in text:
        v_raw, rest = text.split("@", 1)
        v_clean = re.sub(r"^[vV]", "", v_raw.strip())
        if not v_clean.isdigit() or int(v_clean) < 1:
            raise ValueError(f"Invalid video_id prefix in '{part}'")
        return int(v_clean), rest.strip()
    m_v = re.match(r"^[vV](\d+):(.+)$", text)
    if m_v:
        v_num = int(m_v.group(1))
        if v_num < 1:
            raise ValueError(f"Invalid video_id prefix in '{part}'")
        return v_num, m_v.group(2).strip()
    if allow_colon_vid and ":" in text:
        v_raw, rest = text.split(":", 1)
        v_clean = v_raw.strip()
        if not v_clean.isdigit() or int(v_clean) < 1:
            raise ValueError(f"Invalid video_id prefix in '{part}'")
        return int(v_clean), rest.strip()
    return None, text


_EXCLUDE_VID_AT_RE = re.compile(r"^(?:v|ep)?([1-9]\d*)$", re.IGNORECASE)
_EXCLUDE_VID_PREFIX_RE = re.compile(r"^(?:v|ep)([1-9]\d*):(.*)$", re.IGNORECASE)


def _parse_exclude_ranges(raw: str) -> List[Tuple[Optional[int], int, int]]:
    """Canonical hard-exclusion range parser matching subtitle_engine.parse_exclude_ranges.

    Accepts:
      - '1:HH:MM:SS-HH:MM:SS', '1@HH:MM:SS-HH:MM:SS', 'v1:HH:MM:SS-HH:MM:SS', 'ep1:...'
      - '1:00:39:00,500-00:42:00,000' (millisecond commas protected before splitting)
      - 'HH:MM:SS-HH:MM:SS', 'MM:SS-MM:SS', '0-8.5'
    Raises ValueError on any malformed token, prefix, or timestamp.
    """
    text = str(raw or "").strip()
    if not text:
        return []
    protected = re.sub(r"(:\d{1,2}),(\d{3})(?=\D|$)", r"\1.\2", text)
    tokens = [t.strip() for t in re.split(r"[;,]", protected) if t.strip()]
    out: List[Tuple[Optional[int], int, int]] = []
    for tok in tokens:
        vid: Optional[int] = None
        range_part = tok
        if "@" in tok:
            vid_raw, rest = tok.split("@", 1)
            if "@" in rest:
                raise ValueError(f"排除区间包含多余 '@' 符号: {tok}")
            m_at = _EXCLUDE_VID_AT_RE.match(vid_raw.strip())
            if not m_at:
                raise ValueError(f"排除区间视频前缀无效 (应为正整数或 vN@): {tok}")
            vid = int(m_at.group(1))
            range_part = rest.strip()
        else:
            m_vp = _EXCLUDE_VID_PREFIX_RE.match(tok)
            if m_vp:
                vid = int(m_vp.group(1))
                range_part = m_vp.group(2).strip()

        parts = range_part.split("-")
        if len(parts) != 2:
            raise ValueError(f"排除区间格式应为 'start-end'，收到: {tok}")
        s_raw, e_raw = parts[0].strip(), parts[1].strip()
        if not s_raw or not e_raw:
            raise ValueError(f"排除区间缺少开始或结束时间: {tok}")

        if vid is None and s_raw.count(":") > e_raw.count(":") and ":" in s_raw:
            cand_vid, cand_s = s_raw.split(":", 1)
            cand_vid_s = cand_vid.strip()
            if not re.match(r"^[1-9]\d*$", cand_vid_s):
                raise ValueError(f"排除区间视频编号必须为正整数: {tok}")
            vid = int(cand_vid_s)
            s_raw = cand_s.strip()

        s_ms = _strict_time_to_ms(s_raw)
        e_ms = _strict_time_to_ms(e_raw)
        if e_ms <= s_ms:
            raise ValueError(f"排除区间结束时间必须大于开始时间: {tok}")
        out.append((vid, s_ms, e_ms))
    return out


parse_exclude_ranges = _parse_exclude_ranges


def _parse_per_video_float_map(raw: Optional[Any], *, default_scalar: float = 0.0) -> Tuple[float, Dict[int, float]]:
    """Parse scalar float ('-5.3') or per-episode map ('1:0.0,2:-5.3') into (scalar, {vid: val})."""
    if raw is None:
        return float(default_scalar), {}
    if isinstance(raw, (int, float)):
        return float(raw), {}
    text = str(raw).strip()
    if not text:
        return float(default_scalar), {}
    if ":" not in text and "=" not in text and "," not in text and ";" not in text:
        return float(text), {}
    scalar = float(default_scalar)
    by_vid: Dict[int, float] = {}
    for tok in re.split(r"[,;]+", text):
        tok = tok.strip()
        if not tok:
            continue
        sep = ":" if ":" in tok else ("=" if "=" in tok else "")
        if sep:
            k_raw, v_raw = tok.split(sep, 1)
            k_clean = re.sub(r"^[vV]", "", k_raw.strip())
            if not k_clean.isdigit() or int(k_clean) < 1:
                raise ValueError(f"Invalid video_id key in per-video float map: {tok}")
            by_vid[int(k_clean)] = float(v_raw.strip())
        else:
            scalar = float(tok)
    return scalar, by_vid


parse_per_video_float_map = _parse_per_video_float_map


def _int_to_zh_syllables(n: int) -> int:
    """Estimate spoken Chinese syllable count for a non-negative integer."""
    if n < 0:
        return 1 + _int_to_zh_syllables(-n)
    if n <= 10:
        return 1
    if n < 20:
        return 2
    if n < 100:
        return 2 if n % 10 == 0 else 3
    if n < 1000:
        rem = n % 100
        if rem == 0:
            return 2
        if rem < 10:
            return 4
        return 2 + _int_to_zh_syllables(rem)
    if n < 10_000:
        rem = n % 1000
        if rem == 0:
            return 2
        if rem < 100:
            return 3 + _int_to_zh_syllables(rem)
        return 2 + _int_to_zh_syllables(rem)
    if n < 100_000_000:
        wan = n // 10_000
        rem = n % 10_000
        base = _int_to_zh_syllables(wan) + 1
        if rem == 0:
            return base
        if rem < 1000:
            return base + 1 + _int_to_zh_syllables(rem)
        return base + _int_to_zh_syllables(rem)
    yi = n // 100_000_000
    rem = n % 100_000_000
    base = _int_to_zh_syllables(yi) + 1
    if rem == 0:
        return base
    return base + _int_to_zh_syllables(rem)


def _number_str_to_zh_syllables(num_str: str) -> int:
    if "." in num_str:
        int_part, frac_part = num_str.split(".", 1)
        return _int_to_zh_syllables(int(int_part or "0")) + 1 + len(frac_part)
    n = int(num_str)
    # 4-digit years like 1989 / 2012 are read digit-by-digit ("一九八九" = 4)
    if len(num_str) == 4 and 1800 <= n <= 2099:
        return 4
    # Leading-zero codes (e.g. 007) are read digit-by-digit
    if len(num_str) > 1 and num_str.startswith("0"):
        return len(num_str)
    return _int_to_zh_syllables(n)


_INTERNAL_STRONG_PAUSE_RE = re.compile(r"(?:…+|—+|[。！？!?])")
_INTERNAL_MEDIUM_PAUSE_RE = re.compile(r"[：；、:;]")
_INTERNAL_SOFT_PAUSE_RE = re.compile(r"[，,]")
_INTERNAL_PAUSE_PUNCT_RE = re.compile(r"(?:…+|—+|[，。！？；：、,!?;:])")
_TRAILING_PUNCT_STRIP = "，。！？；：、—…,.!?;: \t\r\n"
_QUOTE_BRACKET_CHARS = "“”\"'‘’()（）[]【】《》<>~-"
_SPOKEN_TOKEN_RE = re.compile(
    r"(?P<pct>\d+(?:\.\d+)?%)"
    r"|(?P<year>(?:1[89]|20)\d{2})(?=\s*年)"
    r"|(?P<num>\d+(?:\.\d+)?)"
    r"|(?P<word>[A-Za-z]+)"
    r"|(?P<cjk>[\u4e00-\u9fff])"
    r"|(?P<other>[^\s，。！？；：、—…,.!?;:])"
)


def _spoken_equivalent_chars(text: str) -> float:
    """Compute spoken-equivalent Chinese character count for TTS duration & pacing estimation.

    - Expands multi-digit numbers/years (1800-2099)/leading-zero codes/percentages/>=10^8 亿 to spoken Chinese syllables.
    - Weights foreign-name separator '·' at 0.8 and other non-quote/non-bracket symbols at 0.5 equivalent chars.
    - Tiered internal pause punctuation weights (after stripping trailing punctuation):
      * Strong pauses (…+, —+, 。！？!?): 3.2 eq chars each
      * Medium/enumeration pauses (：；、:;): 2.6 eq chars each + enumeration cadence bonus 0.8*(n_dun+1)
        when n_dun >= 2 or (n_dun >= 1 and ('：' or ':' in internal))
      * Soft commas (，,): 1.8 eq chars each
      * Trailing punctuation: 1.0 eq char
    """
    raw = str(text or "").strip()
    if not raw:
        return 0.0

    spoken_units = 0.0
    for m in _SPOKEN_TOKEN_RE.finditer(raw):
        if m.group("pct"):
            num_part = m.group("pct")[:-1]
            spoken_units += 3 + _number_str_to_zh_syllables(num_part)
        elif m.group("year"):
            # Spoken digit-by-digit ("一九八九" = 4 syllables) plus natural year cadence
            spoken_units += 4.0
        elif m.group("num"):
            spoken_units += float(_number_str_to_zh_syllables(m.group("num")))
        elif m.group("word"):
            w = m.group("word")
            if w.isupper() and len(w) <= 5:
                spoken_units += float(len(w))
            else:
                spoken_units += max(1.0, len(w) * 0.5)
        elif m.group("cjk"):
            spoken_units += 1.0
        elif m.group("other"):
            ch = m.group("other")
            if ch == "·":
                spoken_units += 0.8
            elif ch not in _QUOTE_BRACKET_CHARS:
                spoken_units += 0.5

    body_for_pauses = raw.rstrip(_TRAILING_PUNCT_STRIP)
    strong_pauses = len(_INTERNAL_STRONG_PAUSE_RE.findall(body_for_pauses))
    medium_pauses = len(_INTERNAL_MEDIUM_PAUSE_RE.findall(body_for_pauses))
    soft_pauses = len(_INTERNAL_SOFT_PAUSE_RE.findall(body_for_pauses))
    n_dun = body_for_pauses.count("、")
    enum_bonus = (
        0.8 * (n_dun + 1)
        if (n_dun >= 2 or (n_dun >= 1 and ("：" in body_for_pauses or ":" in body_for_pauses)))
        else 0.0
    )
    trailing_punct = 1.0 if len(body_for_pauses) < len(raw) else 0.0
    total = (
        spoken_units
        + strong_pauses * 3.2
        + medium_pauses * 2.6
        + soft_pauses * 1.8
        + enum_bonus
        + trailing_punct
    )
    return round(max(total, float(spoken_units)), 3)


spoken_equivalent_chars = _spoken_equivalent_chars


def _parse_kv_options(pairs: Sequence[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for raw in pairs or []:
        if "=" not in str(raw):
            continue
        k, v = str(raw).split("=", 1)
        k, v = k.strip(), v.strip()
        if not k:
            continue
        lv = v.lower()
        if lv == "true":
            out[k] = True
        elif lv == "false":
            out[k] = False
        else:
            try:
                out[k] = int(v) if re.fullmatch(r"-?\d+", v) else float(v) if re.fullmatch(r"-?\d+\.\d+", v) else v
            except Exception:
                out[k] = v
    return out


def _extract_items(raw_data: Any) -> List[Dict[str, Any]]:
    if isinstance(raw_data, list):
        return raw_data
    if isinstance(raw_data, dict):
        if isinstance(raw_data.get("items"), list):
            return raw_data["items"]
        if isinstance(raw_data.get("clips"), list):
            return raw_data["clips"]
    raise ValueError("Script JSON must be a list or an object with 'items'/'clips'")


def _renumber_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for new_id, raw_it in enumerate(items, start=1):
        it = dict(raw_it)
        it["_id"] = new_id
        if int(it.get("OST", 0)) == 1:
            it["narration"] = f"播放原片+{new_id}"
        out.append(it)
    return out


def normalize_core_drama_name(drama_name: str) -> str:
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


def _detect_cameo_soft_exclude_ranges(subtitle_text: str, pad_ms: int = 2000) -> List[Dict[str, Any]]:
    """Scan subtitles for cameo/credit/preview lines and return buffered soft-exclude intervals."""
    ts_re = re.compile(r"(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})")
    vid_re = re.compile(r"^#\s*视频\s*(\d+)(?:\s*[:：]\s*(.*))?$")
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
            s_ms = int(round(_parse_time_to_sec(mt.group(1)) * 1000))
            e_ms = int(round(_parse_time_to_sec(mt.group(2)) * 1000))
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
            merged[-1]["range"] = f"{_ms_to_timestamp(merged[-1]['start_ms'])}-{_ms_to_timestamp(merged[-1]['end_ms'])}"
            if txt not in merged[-1]["matched_text"]:
                merged[-1]["matched_text"] += f" / {txt}"
        else:
            merged.append({
                "video_id": vid,
                "start_ms": s_ms,
                "end_ms": e_ms,
                "start_sec": round(s_ms / 1000.0, 2),
                "end_sec": round(e_ms / 1000.0, 2),
                "range": f"{_ms_to_timestamp(s_ms)}-{_ms_to_timestamp(e_ms)}",
                "matched_text": txt[:80],
            })
    return merged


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


def _extract_opening_excerpt(text: str) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
    excerpt = paragraphs[0] if paragraphs else raw
    if len(re.sub(r"\s+", "", excerpt)) > 220:
        sents = [s for s in re.split(r"(?<=[。！？!?…])", excerpt) if s.strip()]
        acc = ""
        for s in sents:
            if len(re.sub(r"\s+", "", acc + s)) <= 200 or not acc:
                acc += s
            else:
                break
        excerpt = acc.strip()
    return excerpt


def _score_hook_light(text: str, title: str = "", thumb: str = "", drama_name: str = "") -> Dict[str, Any]:
    raw = str(text or "").strip()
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

    ex = _extract_opening_excerpt(raw)
    warns: List[str] = []

    # 1. Specificity & Stakes (0-25)
    has_num = bool(re.search(r"\d+|[一二三四五六七八九十百千万两]+(?:年|天|小时|分钟|秒|名|个|条|次|起)", ex))
    stakes_hits, _ = _match_keywords_non_overlapping(ex, _STAKES_KW)
    spec = (9 if has_num else 0) + min(16, len(stakes_hits) * 4)
    if spec < 12:
        warns.append("开篇具体数字/利害赌注偏弱，建议强化时间跨度、具体危机或生死代价")

    # 2. Curiosity Gap & Contrast (0-25)
    curiosity_src = re.sub(r"可[以能见爱怜惜怕疑靠行]", "\x00\x00", ex)
    contrast_hits, curiosity_rem = _match_keywords_non_overlapping(curiosity_src, _CONTRAST_KW)
    question_hits, _ = _match_keywords_non_overlapping(curiosity_rem, _QUESTION_KW)
    cur = min(15, len(contrast_hits) * 5) + min(10, len(question_hits) * 5)
    if cur < 12:
        warns.append("开篇转折反差或悬念提问不足，建议增加反常识转折与结尾悬念问句")

    # 3. Promise Alignment with Title + Thumbnail (0-25)
    align = 20
    alignment_hits: List[str] = []
    alignment_ratio = 1.0
    psrc = f"{title} {thumb}".strip()
    core_dn = normalize_core_drama_name(drama_name) if drama_name else ""
    excl_dn = f"{drama_name} {core_dn}".strip()
    if psrc:
        pt = _extract_pkg_tokens(psrc, excl_dn)
        et = _extract_pkg_tokens(ex, excl_dn)
        if pt:
            m = sorted(pt & et)
            alignment_hits = m[:12]
            alignment_ratio = round(len(m) / len(pt), 3)
            align = (
                25 if (alignment_ratio >= 0.35 or len(m) >= 4)
                else 20 if (alignment_ratio >= 0.22 or len(m) >= 3)
                else 15 if (alignment_ratio >= 0.12 or len(m) >= 2)
                else 10 if len(m) == 1
                else 4
            )
            if align < 15:
                warns.append(f"开篇前15秒与标题/封面承诺呼应度偏低（命中词元 {len(m)}/{len(pt)}），存在标题党流失风险")

    # 4. Spoken Pacing & Cleanliness (0-25)
    pacing = 25
    gh = [g for g in _GREETING_OPENERS if g in ex.lower()]
    if gh:
        pacing -= 15
        warns.append(f"开篇包含低效寒暄/套话: {gh}")
    sents = [s.strip() for s in re.split(r"[。！？!?]+", ex) if s.strip()]
    slens = [len(re.sub(r"\s+", "", s)) for s in sents]
    avg_l = round(sum(slens) / max(1, len(slens)), 1)
    max_l = max(slens) if slens else 0
    if len(sents) < 2:
        pacing -= 6
        warns.append("开篇句子切分偏少，建议拆成多句短平快口播句")
    if avg_l > 36:
        pacing -= 6
        warns.append(f"开篇平均句长偏长（{avg_l}字），建议控制在 15–32 字以提升口播节奏")
    if max_l > 55:
        pacing -= 4
        warns.append(f"开篇存在超长句（{max_l}字），不利于字幕切分与配音气口")
    pacing = max(0, pacing)
    total = spec + cur + align + pacing
    return {
        "total_score": total,
        "passed": total >= 70 and not gh,
        "dimensions": {
            "specificity_stakes": spec,
            "curiosity_contrast": cur,
            "promise_alignment": align,
            "spoken_pacing": pacing,
        },
        "alignment_ratio": alignment_ratio,
        "alignment_hits": alignment_hits,
        "avg_sentence_chars": avg_l,
        "opening_chars": len(re.sub(r"\s+", "", ex)),
        "opening_excerpt": ex[:120] + ("..." if len(ex) > 120 else ""),
        "warnings": warns,
    }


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
    if not (
        re.search(
            r"\d+|(?<!第)[一二三四五六七八九十百千万两]+(?:年|月|天|日|夜|小时|分钟|秒|名|条|次|起|人|命|万|亿|倍|桩|局|场)|(?<!第)[二三四五六七八九十百千万两]+个|[！!?？]",
            line1,
        )
        or any(k in line1 for k in _TENSION_KW)
    ):
        warns.append(f"前 {fw} 字缺少强冲突或情绪钩子")
    cb = [w for w in _CLICKBAIT_WORDS if w in ct or w in cth]
    if cb:
        errs.append(f"命中廉价营销号词: {cb}")
    cj = [w for w in _DILUTING_CONJ if w in ct]
    if cj:
        warns.append(f"含稀释并列连词: {cj}")
    norm_ct = _normalize_match_text(ct)
    norm_cth = _normalize_match_text(cth)
    sp = [
        w.strip()
        for w in forbid
        if w.strip() and (nw := _normalize_match_text(w)) and (nw in norm_ct or nw in norm_cth)
    ]
    if sp:
        errs.append(f"命中剧透红线词: {sp}")
    core_dn = normalize_core_drama_name(drama_name) if drama_name else ""
    seo_drama_present: Optional[bool] = None
    if drama_name and drama_name.strip():
        dn = drama_name.strip()
        seo_drama_present = (dn in ct) or (bool(core_dn) and core_dn in ct)
        if not seo_drama_present:
            warns.append(f"标题未含精确剧名「{core_dn or dn}」")
    th_len = len(re.sub(r"\s+", "", cth))
    th_cjk = len(re.findall(r"[\u4e00-\u9fff]", cth)) >= max(3, int(len(cth) * 0.25)) if cth else True
    th_hard = r["thumb_hard_max"] if th_cjk else r.get("thumb_ascii_hard_max", 28)
    th_ideal = r["thumb_ideal_max"] if th_cjk else r.get("thumb_ascii_ideal_max", 20)
    ov = 0.0
    excl_dn = f"{drama_name} {core_dn}".strip()
    if cth:
        if th_len > th_hard:
            errs.append(f"封面文案 {th_len} 字过长（上限 ≤{th_hard}）")
        elif th_len > th_ideal or th_len < r["thumb_ideal_min"]:
            warns.append(f"封面文案 {th_len} 字不在黄金区间 {r['thumb_ideal_min']}–{th_ideal}")
        tt, tht = _extract_pkg_tokens(ct, excl_dn), _extract_pkg_tokens(cth, excl_dn)
        if tht:
            ov = round(len(tt & tht) / len(tht), 3)
            if ov > 0.65:
                errs.append(f"封面与标题高度重复（重合率 {ov:.0%}）")
            elif ov > 0.45:
                warns.append(f"封面与标题重复度偏高（重合率 {ov:.0%}）")
    score = max(0, min(100, 100 - len(errs) * 22 - len(warns) * 8))
    out: Dict[str, Any] = {
        "passed": len(errs) == 0,
        "packaging_score": score,
        "platform": plat,
        "title": ct,
        "title_chars": len(ct),
        "mobile_line1": line1,
        "mobile_preview": prev,
        "thumb_text": cth,
        "thumb_chars": th_len,
        "title_thumb_overlap_ratio": ov,
        "seo_drama_present": seo_drama_present,
        "core_drama_name": core_dn,
        "errors": errs,
        "warnings": warns,
    }
    if hook_text and hook_text.strip():
        ha = _score_hook_light(hook_text, ct, cth, drama_name)
        out["hook_audit"] = ha
        if not ha.get("passed", False):
            out["passed"] = False
            out["errors"].append(
                f"开篇前15秒钩子未达标（score={ha.get('total_score', 0)} < 70 或包含寒暄开场）"
            )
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
        "title": _ef([r"(?:Selected\s*Title|选定标题|最终标题)[*_` \t]*[:：]\s*(.+)$"]),
        "thumb_text": _ef([r"(?:Selected\s*Thumb(?:nail)?\s*Text|选定封面文案|封面短文案)[*_` \t]*[:：]\s*(.+)$"]),
        "platform": _ef([r"(?:Target\s*Platform|目标平台)[*_` \t]*[:：]\s*[*_` \t]*([A-Za-z0-9_-]+)"]).lower(),
        "drama_name": _ef([r"(?:Drama\s*Name|作品名称|剧名)[*_` \t]*[:：]\s*[*_` \t]*《?([^》\n]+)》?$"]),
        "spoiler_forbid": [
            w.strip().strip("`\"'“”*_ ")
            for w in re.split(
                r"[,，、;；/|]+",
                _ef([r"(?:keep_secret|Spoiler\s*Forbid|剧透红线(?:禁用词)?)[*_` \t]*[:：]\s*(.+)$"]),
            )
            if w.strip() and w.strip().strip("`\"'“”*_ ") not in {"", "无", "None", "N/A"}
        ],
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
    forbid = _flatten_term_args(args.spoiler_forbid)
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
        ranked = sorted(cand_res, key=lambda x: (x["passed"], x["packaging_score"]), reverse=True)
        top3 = ranked[:3]
        top3_passed = len(top3) == 3 and all(c["passed"] for c in top3)
        gate_errors: List[str] = []
        if sel_res is not None and not sel_res["passed"]:
            gate_errors.append("选定标题/封面未通过规则校验")
        if cand_res:
            if passed_c == 0:
                gate_errors.append("候选标题/封面矩阵无一通过规则校验")
            elif (sel_res is None or len(cand_res) > 3) and not top3_passed:
                failed_top = [c["index"] for c in top3 if not c["passed"]]
                gate_errors.append(
                    f"Top-3 候选标题/封面集合存在未通过项 (index={failed_top})，需补齐至少 3 条全绿候选方案"
                )
        elif sel_res is None:
            gate_errors.append("未找到选定标题或候选标题矩阵")
        top_ranked = [
            {
                "index": c["index"],
                "title": c["title"],
                "thumb_text": c["thumb_text"],
                "packaging_score": c["packaging_score"],
                "passed": c["passed"],
            }
            for c in top3
        ]
        _emit({
            "status": "ok",
            "packaging_path": str(p),
            "platform": plat,
            "passed": len(gate_errors) == 0,
            "top3_passed": top3_passed,
            "errors": gate_errors,
            "selected": sel_res,
            "candidate_count": len(cand_res),
            "passed_candidate_count": passed_c,
            "top_ranked": top_ranked,
            "candidates": cand_res,
        })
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
    forbid_hits = [w for w in _flatten_term_args(args.forbid) if w in text]
    missing_required = [w for w in _flatten_term_args(args.require) if w not in text]

    term_counts: Dict[str, Dict[str, int]] = {}
    sub_text = ""
    if args.subtitles and Path(args.subtitles).expanduser().exists():
        sub_text = Path(args.subtitles).expanduser().read_text(encoding="utf-8")
    for term in _flatten_term_args(args.terms):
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
    opening_keep_secret_hits: List[str] = []
    pt, pth, pdn = getattr(args, "title", "") or "", getattr(args, "thumb", "") or "", getattr(args, "drama_name", "") or ""
    pkg_arg = getattr(args, "packaging", "") or ""
    if pkg_arg:
        pkg_path = Path(pkg_arg).expanduser().resolve()
        if not pkg_path.exists():
            _emit({"status": "error", "message": f"Packaging file not found: {pkg_arg}"}, exit_code=1)
        parsed_pkg = _parse_pkg_md(pkg_path.read_text(encoding="utf-8"))
        sel = parsed_pkg["selected"]
        pt = pt or sel.get("title") or (parsed_pkg["candidates"][0]["title"] if parsed_pkg["candidates"] else "")
        pth = pth or sel.get("thumb_text") or (parsed_pkg["candidates"][0]["thumb_text"] if parsed_pkg["candidates"] else "")
        pdn = pdn or sel.get("drama_name") or ""
        pkg_keep_secret = sel.get("spoiler_forbid") or []
        if pkg_keep_secret:
            open_ex = _extract_opening_excerpt(text)
            norm_open = _normalize_match_text(open_ex)
            for term in pkg_keep_secret:
                nt = _normalize_match_text(term)
                if nt and nt in norm_open and term not in opening_keep_secret_hits:
                    opening_keep_secret_hits.append(term)
            if opening_keep_secret_hits:
                issues.append(f"开篇前15秒命中剧透红线词 (keep_secret): {opening_keep_secret_hits}")
    if pt or pth or pkg_arg:
        hook_audit = _score_hook_light(text, pt, pth, pdn)
        if not hook_audit.get("passed", True):
            issues.append(f"开篇钩子审核未通过（得分 {hook_audit.get('total_score', 0)}/100）")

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
    _emit(payload)


def _discover_series_profile_voice_rate(
    series_profile: str = "",
    search_dirs: Sequence[Path] = (),
) -> Optional[float]:
    """Read voice_rate from an explicit series_profile.json or auto-discovered *_series_profile.json."""
    candidates: List[Path] = []
    if series_profile:
        candidates.append(Path(series_profile).expanduser().resolve())
    else:
        seen_dirs: Set[Path] = set()
        for raw_d in search_dirs:
            try:
                d = Path(raw_d).expanduser().resolve()
            except Exception:
                continue
            if d in seen_dirs or not d.is_dir():
                continue
            seen_dirs.add(d)
            for p in sorted(d.glob("*_series_profile.json")):
                if p.is_file():
                    candidates.append(p)
            sp_plain = d / "series_profile.json"
            if sp_plain.is_file():
                candidates.append(sp_plain)
    for cand in candidates:
        try:
            if not cand.exists() or not cand.is_file():
                continue
            data = json.loads(cand.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                continue
            ropts = data.get("render_options") or {}
            raw_rate = ropts.get("voice_rate") if isinstance(ropts, dict) else None
            if raw_rate is None:
                raw_rate = data.get("voice_rate")
            if raw_rate is not None:
                r = float(raw_rate)
                if 0.25 <= r <= 4.0:
                    return max(0.5, min(2.5, r))
        except Exception:
            continue
    return None


def _resolve_validation_voice_rate(
    voice_rate: float = 0.0,
    *,
    profile_path: Optional[Path] = None,
    series_profile: str = "",
    search_dirs: Sequence[Path] = (),
) -> float:
    """Resolve effective voice_rate: explicit (>0) -> series_profile -> voice_config.toml -> 1.0 default."""
    try:
        explicit = float(voice_rate or 0.0)
    except (TypeError, ValueError):
        explicit = 0.0
    if explicit > 0:
        return max(0.5, min(2.5, explicit))
    sp_rate = _discover_series_profile_voice_rate(series_profile=series_profile, search_dirs=search_dirs)
    if sp_rate is not None:
        return sp_rate
    pp = profile_path or DEFAULT_VOICE_PROFILE_PATH
    try:
        if tomllib is not None and pp.exists():
            with pp.open("rb") as fh:
                prof = tomllib.load(fh)
            active = prof.get("active") or {}
            raw_rate = active.get("voice_rate")
            if raw_rate is not None and float(raw_rate) > 0:
                return max(0.5, min(2.5, float(raw_rate)))
    except OSError:
        pass
    except Exception as exc:
        print(f"[WARN] Failed to parse voice_config.toml ({pp}): {exc}", file=sys.stderr)
    return 1.0


def _resolve_validation_cps_pair(
    voice_rate: float = 0.0,
    *,
    expected_cps: float = 0.0,
    p10_safe_cps: float = 0.0,
    profile_path: Optional[Path] = None,
    series_profile: str = "",
    search_dirs: Sequence[Path] = (),
) -> Tuple[float, float]:
    """Resolve (expected_cps, p10_safe_cps) from explicit args -> series_profile -> voice_config.toml -> calibrated defaults."""
    rate = _resolve_validation_voice_rate(
        voice_rate,
        profile_path=profile_path,
        series_profile=series_profile,
        search_dirs=search_dirs,
    )
    exp = float(expected_cps or 0.0)
    p10 = float(p10_safe_cps or 0.0)
    if exp <= 0 or p10 <= 0:
        pp = profile_path or DEFAULT_VOICE_PROFILE_PATH
        try:
            if tomllib is not None and pp.exists():
                with pp.open("rb") as fh:
                    prof = tomllib.load(fh)
                active = prof.get("active") or {}
                eng = str(active.get("tts_engine") or active.get("engine") or "")
                eng_cfg = (prof.get("engines") or {}).get(eng) or {}
                if exp <= 0:
                    raw_exp = active.get("expected_cps") or eng_cfg.get("expected_cps") or 0.0
                    if float(raw_exp) > 0:
                        exp = float(raw_exp)
                if p10 <= 0:
                    raw_p10 = active.get("p10_safe_cps") or eng_cfg.get("p10_safe_cps") or 0.0
                    if float(raw_p10) > 0:
                        p10 = float(raw_p10)
        except OSError:
            pass
        except Exception as exc:
            print(f"[WARN] Failed to read CPS overrides from {pp}: {exc}", file=sys.stderr)
    exp_custom = exp > 0
    if exp <= 0:
        exp = round(_EXPECTED_CPS_AT_1_2X * (rate / 1.2), 3)
    if p10 <= 0:
        p10 = round(exp * 0.85, 3) if exp_custom else round(_P10_SAFE_CPS_AT_1_2X * (rate / 1.2), 3)
    return round(exp, 3), round(p10, 3)


_resolve_cps_pair = _resolve_validation_cps_pair


def _validate_script_stdlib(
    items: List[Dict[str, Any]],
    *,
    subtitles_path: str = "",
    copy_path: str = "",
    strict_copy: bool = True,
    exclude_ranges_raw: str = "",
    voice_rate: float = 0.0,
    expected_cps: float = 0.0,
    p10_safe_cps: float = 0.0,
    output_path: str = "",
    require_opening_ost0: bool = True,
    series_profile: str = "",
    search_dirs: Sequence[Path] = (),
) -> Dict[str, Any]:
    eff_expected_cps, eff_p10_cps = _resolve_cps_pair(
        voice_rate,
        expected_cps=expected_cps,
        p10_safe_cps=p10_safe_cps,
        series_profile=series_profile,
        search_dirs=search_dirs,
    )
    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(items, list) or not items:
        errors.append("Script items must be a non-empty list")
        items = []
    ex_ranges = _parse_exclude_ranges(exclude_ranges_raw)

    cameo_ranges: List[Dict[str, Any]] = []
    sub_video_ids: Set[int] = set()
    sub_bounds_by_vid: Dict[int, Tuple[int, int]] = {}
    if subtitles_path and Path(subtitles_path).expanduser().exists():
        sub_txt = _read_text_auto_encoding(Path(subtitles_path).expanduser())
        cameo_ranges = _detect_cameo_soft_exclude_ranges(sub_txt)
        cur_sub_vid = 1
        for ln in sub_txt.splitlines():
            s_ln = ln.strip()
            mv = _SUB_VIDEO_HDR_RE.match(s_ln)
            if mv:
                cur_sub_vid = int(mv.group(1))
                sub_video_ids.add(cur_sub_vid)
                continue
            mt = _SRT_ARROW_RE.search(s_ln)
            if mt:
                cs_ms = int(round(_parse_time_to_sec(mt.group("start")) * 1000))
                ce_ms = int(round(_parse_time_to_sec(mt.group("end")) * 1000))
                if ce_ms > cs_ms:
                    if cur_sub_vid not in sub_bounds_by_vid:
                        sub_bounds_by_vid[cur_sub_vid] = (cs_ms, ce_ms)
                    else:
                        prev_min, prev_max = sub_bounds_by_vid[cur_sub_vid]
                        sub_bounds_by_vid[cur_sub_vid] = (min(prev_min, cs_ms), max(prev_max, ce_ms))

    ranges_by_vid: Dict[int, List[Tuple[int, int, int]]] = {}
    ost0_ms = 0
    ost1_ms = 0
    eff_ost0_s = 0.0
    eff_ost1_s = 0.0
    consec_ost1 = 0
    prev_ost: Optional[int] = None
    prev_vid: Optional[int] = None
    prev_cid: Optional[int] = None
    seen_ids: Set[int] = set()

    for idx, it in enumerate(items, start=1):
        if not isinstance(it, dict):
            errors.append(f"item #{idx}: must be an object")
            continue
        try:
            cid = int(it.get("_id", idx))
            if cid <= 0:
                raise ValueError()
        except (TypeError, ValueError):
            errors.append(f"item #{idx}: invalid _id")
            cid = idx
        if cid in seen_ids:
            errors.append(f"_id={cid}: duplicate _id")
        seen_ids.add(cid)

        try:
            vid = int(it.get("video_id", 1))
            if vid <= 0:
                raise ValueError()
        except (TypeError, ValueError):
            errors.append(f"_id={cid}: invalid video_id")
            vid = 1
        if sub_video_ids and vid not in sub_video_ids:
            errors.append(f"_id={cid}: video_id={vid} not in subtitle videos {sorted(sub_video_ids)}")

        if not str(it.get("video_name") or "").strip():
            errors.append(f"_id={cid}: missing required field 'video_name'")
        if not str(it.get("picture") or "").strip():
            errors.append(f"_id={cid}: missing required field 'picture'")

        ost_raw = it.get("OST")
        try:
            if ost_raw is None:
                raise ValueError()
            ost = int(ost_raw)
            if ost not in (0, 1):
                raise ValueError()
        except (TypeError, ValueError):
            errors.append(f"_id={cid}: OST must be 0 or 1")
            ost = 0
        if require_opening_ost0 and idx == 1 and ost == 1:
            errors.append("_id=1: first clip must be OST=0 opening hook")

        nar = str(it.get("narration") or "").strip()
        if not nar:
            errors.append(f"_id={cid}: missing required field 'narration'")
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
        for ex_vid, es, ee in ex_ranges:
            if (ex_vid is None or ex_vid == vid) and s_ms < ee and e_ms > es:
                errors.append(f"_id={cid} hits exclude range")
        for cr in cameo_ranges:
            if cr["video_id"] == vid and s_ms < cr["end_ms"] and e_ms > cr["start_ms"]:
                warnings.append(f"CAMEO_CREDIT_OVERLAP: _id={cid} ({it.get('timestamp', '')}) overlaps {cr['range']} ({cr['matched_text']})")
        if vid in sub_bounds_by_vid:
            sub_min_s, sub_max_e = sub_bounds_by_vid[vid]
            if s_ms > sub_max_e + 5000 or e_ms < max(0, sub_min_s - 5000):
                errors.append(
                    f"_id={cid}: timestamp {it.get('timestamp', '')} outside video_id={vid} subtitle bounds "
                    f"({_ms_to_timestamp(sub_min_s)}-{_ms_to_timestamp(sub_max_e)})"
                )
        dur_ms = e_ms - s_ms
        dur_s = dur_ms / 1000.0
        if ost == 1:
            ost1_ms += dur_ms
            eff_ost1_s += dur_s
            consec_ost1 += 1
            if consec_ost1 >= 3:
                errors.append(f"_id={cid}: 3+ consecutive OST=1")
            if prev_ost == 1 and prev_vid is not None and vid != prev_vid:
                errors.append(
                    f"_id={cid}: cross-video consecutive OST=1 (video_id={prev_vid} _id={prev_cid} -> video_id={vid} _id={cid})"
                )
            if not nar.startswith("播放原片"):
                errors.append(f"_id={cid}: OST=1 narration must start with 播放原片")
        else:
            ost0_ms += dur_ms
            consec_ost1 = 0
            chars = len(re.sub(r"\s+", "", nar))
            spoken_chars = _spoken_equivalent_chars(nar)
            est_tts_s = spoken_chars / max(0.1, eff_expected_cps)
            p10_tts_s = spoken_chars / max(0.1, eff_p10_cps)
            eff_ost0_s += min(dur_s, est_tts_s)
            est_ratio = est_tts_s / max(0.01, dur_s)
            p10_ratio = p10_tts_s / max(0.01, dur_s)
            max_chars = max(2, int(dur_s * eff_p10_cps * _P10_FREEZE_RATIO_LIMIT))
            warn_chars = max(2, int(dur_s * eff_expected_cps * _WARN_RATIO_LIMIT))
            if p10_ratio > _P10_FREEZE_RATIO_LIMIT and spoken_chars > max_chars:
                errors.append(
                    f"_id={cid}: slow-tail freeze risk ({spoken_chars:.1f} spoken chars / {chars} raw > p10 limit {max_chars} for {dur_s:.2f}s; "
                    f"mean={est_ratio:.2f}x@{eff_expected_cps}, p10={p10_ratio:.2f}x@{eff_p10_cps} > {_P10_FREEZE_RATIO_LIMIT:.2f}x)"
                )
            elif spoken_chars > warn_chars:
                warnings.append(f"_id={cid}: tight pacing ({spoken_chars:.1f} spoken chars / {dur_s:.2f}s, mean={est_ratio:.2f}x, p10={p10_ratio:.2f}x)")
            if est_tts_s > 0.01 and dur_s > _OVERLONG_TRIM_MIN_SEC and (dur_s / est_tts_s) > _OVERLONG_TRIM_RATIO:
                warnings.append(
                    f"OVERLONG_SOURCE_TRIM: _id={cid} window too long ({dur_s:.1f}s vs est TTS {est_tts_s:.1f}s, "
                    f"src/tts={dur_s / est_tts_s:.2f}x > {_OVERLONG_TRIM_RATIO:.2f}x); tighten window to avoid heavy_trim"
                )
        prev_ost = ost
        prev_vid = vid
        prev_cid = cid

    copy_audit: Optional[Dict[str, Any]] = None
    if copy_path and Path(copy_path).expanduser().exists():
        cp = Path(copy_path).expanduser().resolve()
        copy_text = cp.read_text(encoding="utf-8")

        def _safe_ost(obj: Any) -> int:
            if not isinstance(obj, dict):
                return -1
            try:
                return int(obj.get("OST", 0))
            except (TypeError, ValueError):
                return -1

        script_text = "".join(str(it.get("narration") or "") for it in items if _safe_ost(it) == 0)
        c_norm = re.sub(r"[^\w\u4e00-\u9fff]", "", copy_text)
        s_norm = re.sub(r"[^\w\u4e00-\u9fff]", "", script_text)
        cov = round(len(s_norm) / max(1, len(c_norm)), 4)
        exact = c_norm == s_norm
        copy_audit = {"copy_path": str(cp), "copy_norm_chars": len(c_norm), "script_norm_chars": len(s_norm), "exact_match": exact, "coverage_ratio": cov}
        if strict_copy and not exact:
            errors.append(
                f"Copy exact_match failed: script={len(s_norm)} vs copy={len(c_norm)} normalized chars (coverage={cov:.2%})"
            )
        elif not strict_copy and not exact:
            warnings.append(f"Copy mismatch: script={len(s_norm)} vs copy={len(c_norm)} normalized chars")

    is_valid = len(errors) == 0
    saved_output: Optional[str] = None
    if is_valid and output_path:
        out_p = Path(output_path).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        saved_output = str(out_p)

    total_ms = max(1, ost0_ms + ost1_ms)
    eff_total_s = eff_ost0_s + eff_ost1_s
    eff_ost_pct = round(eff_ost1_s * 100.0 / eff_total_s, 1) if eff_total_s > 0 else 0.0
    raw_ost_pct = round(ost1_ms * 100.0 / total_ms, 1)
    overlong_count = sum(1 for w in warnings if str(w).startswith("OVERLONG_SOURCE_TRIM:"))
    return {
        "valid": is_valid,
        "item_count": len(items),
        "expected_cps": eff_expected_cps,
        "p10_safe_cps": eff_p10_cps,
        "estimated_total_seconds": round((ost0_ms + ost1_ms) / 1000.0, 2),
        "estimated_rendered_seconds": round(eff_total_s, 2),
        "ost0_seconds": round(ost0_ms / 1000.0, 2),
        "ost1_seconds": round(ost1_ms / 1000.0, 2),
        "estimated_ost_ratio_percent": eff_ost_pct,
        "raw_ost_ratio_percent": raw_ost_pct,
        "ost1_ratio_percent": eff_ost_pct,
        "overlong_source_trim_count": overlong_count,
        "narration_copy_audit": copy_audit,
        "copy_audit": copy_audit,
        "soft_exclude_ranges": cameo_ranges,
        "output": saved_output,
        "errors": errors,
        "warnings": warnings,
    }


def _parse_write_range_spec(raw: str) -> Tuple[Optional[int], int, Optional[int], Optional[int]]:
    """Parse single-episode or cross-episode write_range into (start_vid, start_ms, end_vid, end_ms).

    Supports:
      - '00:00:00,000-00:22:00,000' -> (None, 0, None, 1320000)
      - '00:22:00,000-END' -> (None, 1320000, None, None)
      - '2:00:00:00,000-2:00:22:00,000' -> (2, 0, 2, 1320000)
      - '1:00:20:00,000-2:00:10:00,000' -> (1, 1200000, 2, 600000)
      - '2:00:20:00,000-END' / '2:00:20:00,000-2:END' -> (2, 1200000, None/2, None)
    """
    text = str(raw or "").strip()
    if "-" not in text:
        raise ValueError(f"Invalid write-range (expected start-end): {raw}")
    start_raw, end_raw = (p.strip() for p in text.split("-", 1))
    if not start_raw:
        raise ValueError(f"Invalid write-range (empty start): {raw}")
    s_allow_colon = start_raw.count(":") >= 3
    start_vid, start_time = _strip_optional_vid_prefix(start_raw, allow_colon_vid=s_allow_colon)
    s_ms = _strict_time_to_ms(start_time)

    end_tok = end_raw.strip()
    if not end_tok or end_tok.upper() in {"END", "INF"}:
        return start_vid, s_ms, None, None
    # Handle '2:END' / 'v2:END' / '2@END'
    m_vend = re.match(r"^[vV]?(\d+)[:@](?:END|INF)$", end_tok, re.IGNORECASE)
    if m_vend:
        e_vid = int(m_vend.group(1))
        if e_vid < 1 or (start_vid is not None and e_vid < start_vid):
            raise ValueError(f"Invalid write-range end video_id: {raw}")
        return start_vid, s_ms, e_vid, None

    e_allow_colon = end_tok.count(":") >= 3
    end_vid, end_time = _strip_optional_vid_prefix(end_tok, allow_colon_vid=e_allow_colon)
    e_ms = _strict_time_to_ms(end_time)
    if start_vid is not None and end_vid is None:
        end_vid = start_vid
    if start_vid is not None and end_vid is not None:
        if end_vid < start_vid:
            raise ValueError(f"Invalid write-range (end video_id < start video_id): {raw}")
        if end_vid == start_vid and e_ms <= s_ms:
            raise ValueError(f"Invalid write-range (end <= start): {raw}")
    elif e_ms <= s_ms:
        raise ValueError(f"Invalid write-range (end <= start): {raw}")
    return start_vid, s_ms, end_vid, e_ms


def _parse_ost_ratio_target(raw_str: Optional[str], fallback: float = 30.0) -> float:
    """Parse flexible OST ratio string ('25-35%', '30%', '0.30', '30') into target percentage."""
    if raw_str is None:
        return fallback
    s = str(raw_str).strip()
    if not s:
        return fallback
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", s)]
    if not nums:
        return fallback
    val = (nums[0] + nums[1]) / 2.0 if len(nums) >= 2 else nums[0]
    if 0.0 < val <= 1.0 and "%" not in s:
        return val * 100.0
    return val


def cmd_check_shard(args: argparse.Namespace) -> None:
    script_path = Path(args.script).expanduser().resolve()
    items = _extract_items(json.loads(script_path.read_text(encoding="utf-8")))
    sub_arg = getattr(args, "subtitles", "") or ""
    sub_path_str = ""
    sub_blocks_count: Optional[int] = None
    if sub_arg:
        sub_p = Path(sub_arg).expanduser().resolve()
        if not sub_p.exists():
            _emit({"status": "error", "message": f"Subtitles file not found: {sub_arg}"}, exit_code=1)
        sub_txt = _read_text_auto_encoding(sub_p)
        _, parsed_blocks = _parse_subtitle_header_and_blocks(sub_txt)
        sub_path_str = str(sub_p)
        sub_blocks_count = len(parsed_blocks)

    write_range_arg = (getattr(args, "write_range", "") or "").strip()
    wr_start_vid: Optional[int] = None
    wr_start_ms = 0
    wr_end_vid: Optional[int] = None
    wr_end_ms: Optional[int] = None
    if write_range_arg:
        wr_start_vid, wr_start_ms, wr_end_vid, wr_end_ms = _parse_write_range_spec(write_range_arg)

    raw_shard_idx = int(getattr(args, "shard_index", 0) or 0)
    if raw_shard_idx <= 0 and getattr(args, "shard", None) is not None:
        raw_shard_idx = int(args.shard)
    shard_index = raw_shard_idx
    if shard_index > 1:
        is_first_shard = False
    elif shard_index == 1:
        is_first_shard = True
    elif write_range_arg:
        is_first_shard = (wr_start_vid in (None, 1)) and wr_start_ms <= 60_000
    else:
        is_first_shard = True

    work_dir = script_path.parent
    search_dirs: List[Path] = [work_dir, work_dir.parent]
    if work_dir.name == "shards" and work_dir.parent.parent != work_dir.parent:
        search_dirs.append(work_dir.parent.parent)

    res = _validate_script_stdlib(
        items,
        subtitles_path=sub_path_str,
        copy_path=args.copy or "",
        strict_copy=False,
        exclude_ranges_raw=args.exclude_ranges or "",
        voice_rate=float(getattr(args, "voice_rate", 0.0) or 0.0),
        expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
        p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
        require_opening_ost0=is_first_shard,
        search_dirs=search_dirs,
    )
    # Preserve check-shard strict copy error behavior when --copy is passed
    if args.copy and res.get("copy_audit") and not res["copy_audit"]["exact_match"]:
        res["valid"] = False
        res["errors"].append(
            f"Copy mismatch: script={res['copy_audit']['script_norm_chars']} vs copy={res['copy_audit']['copy_norm_chars']} normalized chars"
        )

    if write_range_arg:
        allow_hook = is_first_shard or bool(getattr(args, "allow_hook_clips", False))
        tol_ms = 5000
        far_ms = 60_000
        wr_violations: List[Dict[str, Any]] = []
        has_vid_bounds = (wr_start_vid is not None) or (wr_end_vid is not None)
        eff_start_vid = wr_start_vid if wr_start_vid is not None else 1
        for idx, it in enumerate(items, start=1):
            if not isinstance(it, dict):
                continue
            try:
                cid = int(it.get("_id", idx))
            except (TypeError, ValueError):
                cid = idx
            if cid <= 5 and allow_hook:
                continue  # Allow Hook clips (_id <= 5) on first shard or when explicitly allowed
            try:
                s_ms, e_ms = _parse_script_range_ms(it.get("timestamp", ""))
            except ValueError:
                continue
            try:
                clip_vid = int(it.get("video_id", 1) or 1)
            except (TypeError, ValueError):
                clip_vid = 1

            if has_vid_bounds:
                if clip_vid < eff_start_vid:
                    outside_ms = far_ms + 1
                elif wr_end_vid is not None and clip_vid > wr_end_vid:
                    outside_ms = far_ms + 1
                else:
                    under_ms = max(0, (wr_start_ms - tol_ms) - s_ms) if clip_vid == eff_start_vid else 0
                    over_ms = (
                        max(0, e_ms - (wr_end_ms + tol_ms))
                        if (wr_end_vid is not None and clip_vid == wr_end_vid and wr_end_ms is not None)
                        else 0
                    )
                    outside_ms = max(under_ms, over_ms)
            else:
                under_ms = max(0, (wr_start_ms - tol_ms) - s_ms)
                over_ms = max(0, e_ms - (wr_end_ms + tol_ms)) if wr_end_ms is not None else 0
                outside_ms = max(under_ms, over_ms)

            if outside_ms > 0:
                msg = (
                    f"_id={cid} (v{clip_vid}:{it.get('timestamp', '')}) outside write_range {write_range_arg} "
                    f"(+/-5s tolerance exceeded by {outside_ms / 1000.0:.1f}s)"
                )
                sev = "error"
                wr_violations.append({"_id": cid, "video_id": clip_vid, "severity": sev, "outside_sec": round(outside_ms / 1000.0, 2), "timestamp": it.get("timestamp", "")})
                res["valid"] = False
                res["errors"].append(f"WRITE_RANGE_OUT_OF_BOUNDS: {msg}")
        res["write_range"] = write_range_arg
        res["write_range_violations"] = wr_violations

    if sub_path_str:
        res["subtitle_path"] = sub_path_str
        res["subtitle_blocks"] = sub_blocks_count

    raw_target = float(getattr(args, "target_ost_ratio", 30.0) or 30.0)
    target_pct = raw_target * 100.0 if (0.0 < raw_target <= 1.0) else raw_target
    if getattr(args, "ost_ratio", None):
        target_pct = _parse_ost_ratio_target(args.ost_ratio, fallback=target_pct)
    tol = 6.0
    lo_pct = max(0.0, round(target_pct - tol, 1))
    hi_pct = min(100.0, round(target_pct + tol, 1))
    eff_ost = float(res.get("estimated_ost_ratio_percent", 0.0))
    if lo_pct <= eff_ost <= hi_pct:
        ost_status = "OK"
        delta = round(eff_ost - target_pct, 1)
        ost_note = (
            f"Within single-shard tolerance [{lo_pct}%, {hi_pct}%] (delta {delta:+.1f}% vs target {target_pct:.1f}%); "
            "do NOT rewrite the full JSON file."
        )
    elif eff_ost < lo_pct:
        ost_status = "LOW"
        ost_note = f"Below single-shard tolerance [{lo_pct}%, {hi_pct}%]; use localized edit_file on 1-2 clips only (never full write_file)."
    else:
        ost_status = "HIGH"
        ost_note = f"Above single-shard tolerance [{lo_pct}%, {hi_pct}%]; use localized edit_file on 1-2 clips only (never full write_file)."
    res["ost_status"] = ost_status
    res["ost_tolerance_band"] = [lo_pct, hi_pct]
    res["ost_note"] = ost_note
    _emit({"status": "ok", **res})


def cmd_validate_script(args: argparse.Namespace) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        _emit({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1)
    items = _extract_items(json.loads(script_path.read_text(encoding="utf-8")))
    if getattr(args, "json_only", False):
        _emit({
            "status": "ok",
            "json_only": True,
            "no_probe": True,
            "valid": isinstance(items, list) and len(items) > 0,
            "item_count": len(items),
            "errors": [] if (isinstance(items, list) and len(items) > 0) else ["Script items must be a non-empty list"],
            "warnings": [],
        })
        return
    eff_strict_copy = False if getattr(args, "no_strict_copy", False) else True
    search_dirs = [script_path.parent, script_path.parent.parent]
    res = _validate_script_stdlib(
        items,
        subtitles_path=args.subtitles or "",
        copy_path=args.narration_copy or "",
        strict_copy=eff_strict_copy,
        exclude_ranges_raw=args.exclude_ranges or "",
        voice_rate=float(getattr(args, "voice_rate", 0.0) or 0.0),
        expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
        p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
        output_path=args.output or "",
        series_profile=getattr(args, "series_profile", "") or "",
        search_dirs=search_dirs,
    )
    _emit({"status": "ok", "no_probe": True, **res})


def cmd_merge_scripts(args: argparse.Namespace) -> None:
    merged: List[Dict[str, Any]] = []
    input_counts: List[Dict[str, Any]] = []
    for inp in args.inputs:
        p = Path(inp).expanduser().resolve()
        if not p.exists():
            _emit({"status": "error", "message": f"Input script not found: {inp}"}, exit_code=1)
        part_items = _extract_items(json.loads(p.read_text(encoding="utf-8")))
        merged.extend(part_items)
        input_counts.append({"path": str(p), "count": len(part_items)})

    renumbered = _renumber_items(merged)
    out_path = Path(args.output).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(renumbered, ensure_ascii=False, indent=2), encoding="utf-8")

    json_only = bool(getattr(args, "json_only", False))
    payload: Dict[str, Any] = {
        "status": "ok",
        "json_only": json_only,
        "output": str(out_path),
        "item_count": len(renumbered),
        "inputs": input_counts,
    }
    if not json_only and (args.subtitles or args.narration_copy or args.validated_output):
        eff_strict_copy = False if getattr(args, "no_strict_copy", False) else True
        search_dirs = [out_path.parent, out_path.parent.parent]
        payload["validation"] = _validate_script_stdlib(
            renumbered,
            subtitles_path=args.subtitles or "",
            copy_path=args.narration_copy or "",
            strict_copy=eff_strict_copy,
            exclude_ranges_raw=args.exclude_ranges or "",
            voice_rate=float(getattr(args, "voice_rate", 0.0) or 0.0),
            expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
            p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
            output_path=args.validated_output or "",
            series_profile=getattr(args, "series_profile", "") or "",
            search_dirs=search_dirs,
        )
    _emit(payload)


_SCENE_CUT_VIDEO_HDR_RE = re.compile(r"^#\s*Scene\s+cuts\s+for\s+video\s+(\d+)\b", re.IGNORECASE)


def _load_scene_cut_entries(sc_path: Path) -> Dict[int, List[Tuple[float, str]]]:
    """Load scene cuts from .txt or .json grouped by video_id (default 1)."""
    by_vid: Dict[int, List[Tuple[float, str]]] = {}
    if sc_path.suffix.lower() == ".json":
        sdata = json.loads(sc_path.read_text(encoding="utf-8"))
        entries = (sdata.get("cuts", sdata) if isinstance(sdata, dict) else sdata) or []
        for c in entries:
            if not isinstance(c, dict):
                continue
            vid = int(c.get("video_id", 1) or 1)
            sec = float(c.get("seconds", 0.0))
            hms = str(c.get("hms") or "")
            line = f"{hms} ({sec:.2f}s)" if hms else f"{sec:.2f}s"
            by_vid.setdefault(vid, []).append((sec, line))
        return by_vid

    cur_vid = 1
    for raw_line in _read_text_auto_encoding(sc_path).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        mv = _SCENE_CUT_VIDEO_HDR_RE.match(line)
        if mv:
            cur_vid = int(mv.group(1))
            by_vid.setdefault(cur_vid, [])
            continue
        if line.startswith("#"):
            continue
        m = _SCENE_CUT_RE.search(line)
        sec = float(m.group("sec")) if m else _parse_time_to_sec(line.split()[0])
        by_vid.setdefault(cur_vid, []).append((sec, line))
    return by_vid


def cmd_query_cuts(args: argparse.Namespace) -> None:
    lo = _parse_time_to_sec(args.start)
    hi = _parse_time_to_sec(args.end) if args.end else float("inf")
    raw_vid = getattr(args, "video_id", None)
    req_vid = int(raw_vid) if raw_vid is not None else 0
    sc_path = Path(args.scene_cuts).expanduser().resolve()
    if not sc_path.exists():
        _emit({"status": "error", "message": f"Scene cuts file not found: {args.scene_cuts}"}, exit_code=1)
    by_vid = _load_scene_cut_entries(sc_path)
    cuts: List[Dict[str, Any]] = []
    for vid in sorted(by_vid.keys()):
        if req_vid > 0 and vid != req_vid:
            continue
        for sec, line in by_vid[vid]:
            if lo <= sec <= hi:
                cuts.append({"video_id": vid, "seconds": round(sec, 2), "line": line})
    payload: Dict[str, Any] = {
        "status": "ok",
        "start_sec": lo,
        "end_sec": hi if hi != float("inf") else None,
        "count": len(cuts),
        "cuts": cuts,
    }
    if req_vid > 0:
        payload["video_id"] = req_vid
    _emit(payload)


def _extract_patch_entries(raw_patch: Any) -> List[Dict[str, Any]]:
    if isinstance(raw_patch, list):
        return [p for p in raw_patch if isinstance(p, dict)]
    if isinstance(raw_patch, dict):
        for key in ("patches", "updates", "items", "clips"):
            if isinstance(raw_patch.get(key), list):
                return [p for p in raw_patch[key] if isinstance(p, dict)]
        if "_id" in raw_patch or "target_id" in raw_patch or "clip_id" in raw_patch:
            return [raw_patch]
    raise ValueError("Patch JSON must be a list of patch objects or an object with 'patches'/'updates'/'items'")


def cmd_check_patch(args: argparse.Namespace) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        _emit({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1)
    patch_path = Path(args.patch).expanduser().resolve()
    if not patch_path.exists():
        _emit({"status": "error", "message": f"Patch file not found: {args.patch}"}, exit_code=1)

    orig_items = _extract_items(json.loads(script_path.read_text(encoding="utf-8")))
    patch_entries = _extract_patch_entries(json.loads(patch_path.read_text(encoding="utf-8")))
    ex_ranges = _parse_exclude_ranges(args.exclude_ranges or "")
    eff_expected_cps, eff_p10_cps = _resolve_validation_cps_pair(
        float(getattr(args, "voice_rate", 0.0) or 0.0),
        expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
        p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
    )

    working: List[Dict[str, Any]] = [dict(it) for it in orig_items]
    id_to_pos: Dict[int, int] = {int(it.get("_id", idx)): idx - 1 for idx, it in enumerate(working, start=1)}
    errors: List[str] = []
    warnings: List[str] = []
    checked_ids: List[int] = []
    deleted_ids: Set[int] = set()
    replacements: Dict[int, List[Dict[str, Any]]] = {}

    seen_patch_ids: Set[int] = set()
    duplicate_patch_ids: List[int] = []
    for p_idx, patch in enumerate(patch_entries, start=1):
        raw_cid = patch.get("_id") if patch.get("_id") is not None else (patch.get("target_id") if patch.get("target_id") is not None else patch.get("clip_id"))
        try:
            cid = int(raw_cid)
        except (TypeError, ValueError):
            errors.append(f"patch #{p_idx}: missing or invalid _id")
            continue
        if cid in seen_patch_ids:
            if cid not in duplicate_patch_ids:
                duplicate_patch_ids.append(cid)
            warnings.append(f"DUPLICATE_PATCH_ID: _id={cid} appears multiple times in patch file (later entry overrides earlier)")
        seen_patch_ids.add(cid)
        if cid not in checked_ids:
            checked_ids.append(cid)
        if cid not in id_to_pos:
            errors.append(f"patch #{p_idx}: target _id={cid} not found in script")
            continue
        action = str(patch.get("action") or patch.get("op") or "update").strip().lower()
        if bool(patch.get("delete")) or action in {"delete", "remove"}:
            deleted_ids.add(cid)
            continue
        raw_repl = None
        if "replace_with" in patch and patch.get("replace_with") is not None:
            raw_repl = patch.get("replace_with")
        elif action in {"split", "replace"} and isinstance(patch.get("clips") or patch.get("items"), list):
            raw_repl = patch.get("clips") or patch.get("items")
        if raw_repl is not None:
            if not isinstance(raw_repl, list):
                errors.append(f"patch #{p_idx}: replace_with for _id={cid} must be a list")
                continue
            new_clips = [dict(c) for c in raw_repl if isinstance(c, dict)]
            if not new_clips:
                errors.append(f"patch #{p_idx}: replace_with/clips for _id={cid} is empty")
                continue
            base = working[id_to_pos[cid]]
            filled: List[Dict[str, Any]] = []
            for nc in new_clips:
                merged_c: Dict[str, Any] = {}
                for inherit_k in ("video_id", "video_name", "picture", "OST"):
                    if inherit_k in base and base[inherit_k] is not None:
                        merged_c[inherit_k] = base[inherit_k]
                merged_c.update(nc)
                merged_c["_id"] = cid
                filled.append(merged_c)
            try:
                orig_ost = int(base.get("OST", 0) or 0)
            except (TypeError, ValueError):
                orig_ost = 0
            if orig_ost == 0:
                orig_nar = re.sub(r"\s+", "", str(base.get("narration") or ""))
                repl_nar_parts: List[str] = []
                for fc in filled:
                    try:
                        fc_ost = int(fc.get("OST", 0) or 0)
                    except (TypeError, ValueError):
                        fc_ost = 0
                    if fc_ost == 0:
                        repl_nar_parts.append(str(fc.get("narration") or ""))
                repl_nar = re.sub(r"\s+", "", "".join(repl_nar_parts))
                if orig_nar != repl_nar:
                    errors.append(
                        f"_id={cid}: replace_with narration mismatch (orig={len(orig_nar)} chars vs replacement={len(repl_nar)} chars); must preserve 100% narration text"
                    )
            replacements[cid] = filled
            continue
        target_item = working[id_to_pos[cid]]
        for field in ("timestamp", "video_id", "video_name", "narration", "picture", "OST"):
            if field in patch and patch[field] is not None:
                target_item[field] = patch[field]

    final_items: List[Dict[str, Any]] = []
    for it in working:
        cid = int(it.get("_id", 0))
        if cid in deleted_ids:
            continue
        if cid in replacements:
            final_items.extend(replacements[cid])
        else:
            final_items.append(it)

    checked_set = set(checked_ids)
    ranges_by_vid: Dict[int, List[Tuple[int, int, int]]] = {}
    consec_ost1 = 0
    prev_ost: Optional[int] = None
    prev_vid: Optional[int] = None
    prev_cid: Optional[int] = None
    for idx, it in enumerate(final_items, start=1):
        cid = int(it.get("_id", idx))
        try:
            vid = int(it.get("video_id", 1) or 1)
        except (TypeError, ValueError):
            if cid in checked_set:
                errors.append(f"_id={cid}: invalid video_id")
            vid = 1
        try:
            ost = int(it.get("OST", 0))
            if ost not in (0, 1):
                raise ValueError()
        except (TypeError, ValueError):
            if cid in checked_set:
                errors.append(f"_id={cid}: OST must be 0 or 1")
            ost = 0

        if ost == 1:
            consec_ost1 += 1
            if consec_ost1 >= 3:
                errors.append(f"_id={cid}: 3+ consecutive OST=1")
            if prev_ost == 1 and prev_vid is not None and vid != prev_vid:
                errors.append(
                    f"_id={cid}: cross-video consecutive OST=1 (video_id={prev_vid} _id={prev_cid} -> video_id={vid} _id={cid})"
                )
        else:
            consec_ost1 = 0
        prev_ost = ost
        prev_vid = vid
        prev_cid = cid

        try:
            s_ms, e_ms = _parse_script_range_ms(it.get("timestamp", ""))
        except ValueError as exc:
            if cid in checked_set:
                errors.append(f"_id={cid}: {exc}")
            continue
        if e_ms <= s_ms:
            if cid in checked_set:
                errors.append(f"_id={cid}: end <= start")
            continue
        for ps, pe, pid in ranges_by_vid.get(vid, []):
            if s_ms < pe and e_ms > ps and (cid in checked_set or pid in checked_set):
                ov_ms = min(e_ms, pe) - max(s_ms, ps)
                if ov_ms > 0:
                    errors.append(f"_id={cid} overlaps _id={pid} by {ov_ms}ms (video_id={vid})")
        ranges_by_vid.setdefault(vid, []).append((s_ms, e_ms, cid))

        if cid not in checked_set:
            continue
        for ex_vid, es, ee in ex_ranges:
            if (ex_vid is None or ex_vid == vid) and s_ms < ee and e_ms > es:
                errors.append(f"_id={cid} hits exclude range")
        dur_s = (e_ms - s_ms) / 1000.0
        nar = str(it.get("narration") or "").strip()
        if ost == 1:
            if not nar.startswith("播放原片"):
                errors.append(f"_id={cid}: OST=1 narration must start with 播放原片")
        else:
            spoken_chars = _spoken_equivalent_chars(nar)
            est_tts_s = spoken_chars / max(0.1, eff_expected_cps)
            p10_tts_s = spoken_chars / max(0.1, eff_p10_cps)
            est_ratio = est_tts_s / max(0.01, dur_s)
            p10_ratio = p10_tts_s / max(0.01, dur_s)
            max_chars = max(2, int(dur_s * eff_p10_cps * _P10_FREEZE_RATIO_LIMIT))
            warn_chars = max(2, int(dur_s * eff_expected_cps * _WARN_RATIO_LIMIT))
            if p10_ratio > _P10_FREEZE_RATIO_LIMIT and spoken_chars > max_chars:
                errors.append(
                    f"_id={cid}: slow-tail freeze risk ({spoken_chars:.1f} spoken chars > p10 limit {max_chars} for {dur_s:.2f}s; "
                    f"mean={est_ratio:.2f}x@{eff_expected_cps}, p10={p10_ratio:.2f}x@{eff_p10_cps})"
                )
            elif spoken_chars > warn_chars:
                warnings.append(f"_id={cid}: tight pacing ({spoken_chars:.1f} spoken chars / {dur_s:.2f}s)")
            if est_tts_s > 0.01 and dur_s > _OVERLONG_TRIM_MIN_SEC and (dur_s / est_tts_s) > _OVERLONG_TRIM_RATIO:
                warnings.append(f"OVERLONG_SOURCE_TRIM: _id={cid} window too long ({dur_s:.1f}s vs est TTS {est_tts_s:.1f}s)")

    out_payload: Dict[str, Any] = {
        "status": "ok",
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "patch_count": len(patch_entries),
        "checked_ids": checked_ids,
        "expected_cps": eff_expected_cps,
        "p10_safe_cps": eff_p10_cps,
    }
    if duplicate_patch_ids:
        out_payload["duplicate_patch_ids"] = duplicate_patch_ids
    _emit(out_payload)


def _parse_id_list_spec(raw: Any) -> List[int]:
    """Parse space-, comma-, or semicolon-separated clip IDs and a-b ranges into ordered unique ints."""
    if not raw:
        return []
    parts = [raw] if isinstance(raw, str) else list(raw)
    out: List[int] = []
    for part in parts:
        for tok in re.split(r"[,;\s]+", str(part or "").strip()):
            tok = tok.strip()
            if not tok:
                continue
            if "-" in tok:
                a_s, b_s = tok.split("-", 1)
                a, b = int(a_s.strip()), int(b_s.strip())
                if b < a:
                    a, b = b, a
                for cid in range(a, b + 1):
                    if cid not in out:
                        out.append(cid)
            else:
                cid = int(tok)
                if cid not in out:
                    out.append(cid)
    return out


def cmd_inspect_clips(args: argparse.Namespace) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        _emit({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1)
    items = _extract_items(json.loads(script_path.read_text(encoding="utf-8")))
    req_ids = _parse_id_list_spec(args.ids)

    id_to_pos = {int(it.get("_id", idx)): idx for idx, it in enumerate(items)}
    missing_ids = [cid for cid in req_ids if cid not in id_to_pos]
    ctx = max(0, int(getattr(args, "context", 0) or 0))
    keep_positions: Set[int] = set()
    for cid in req_ids:
        pos = id_to_pos.get(cid)
        if pos is None:
            continue
        lo = max(0, pos - ctx)
        hi = min(len(items) - 1, pos + ctx)
        for p in range(lo, hi + 1):
            keep_positions.add(p)
    clips = [items[p] for p in sorted(keep_positions)]
    _emit({
        "status": "ok",
        "count": len(clips),
        "clips": clips,
        "missing_ids": missing_ids,
    })


def cmd_slice_ids(args: argparse.Namespace) -> None:
    items = _extract_items(json.loads(Path(args.script).expanduser().read_text(encoding="utf-8")))
    wanted = set(_parse_id_list_spec(args.ids))
    subset = [it for it in items if int(it.get("_id", 0)) in wanted]
    payload = {"clip_ids": [int(it.get("_id", 0)) for it in subset], "items": subset}
    if args.output:
        out_p = Path(args.output).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    _emit({"status": "ok", "count": len(subset), "clip_ids": payload["clip_ids"], "output": args.output or ""})


def _render_phase_b_handoff_md(state: Dict[str, Any], state_path: Path) -> str:
    work_dir = state.get("work_dir") or str(state_path.parent)
    raw_videos = state.get("videos") or []
    videos = [raw_videos] if isinstance(raw_videos, str) else list(raw_videos)
    videos_str = ", ".join(str(v) for v in videos) if videos else "<video_path>"
    profile_info = ""
    sp_path = state.get("series_profile") or ""
    if sp_path and Path(sp_path).exists():
        try:
            pdata = json.loads(Path(sp_path).read_text(encoding="utf-8"))
            ropts = pdata.get("render_options") or {}
            if ropts:
                profile_info = (
                    f"- **Series Profile Defaults**: engine=`{ropts.get('tts_engine', 'auto')}`, "
                    f"voice=`{ropts.get('voice_name', 'auto')}`, rate=`{ropts.get('voice_rate', 'auto')}`, "
                    f"subtitle_mask=`{ropts.get('subtitle_mask_enabled', 'unset')}`, "
                    f"quality=`{ropts.get('quality', '1080p')}`\n"
                )
        except Exception:
            pass

    vn_raw = str(state.get("visual_notes") or "").strip()
    vn_cand = Path(vn_raw).expanduser() if vn_raw else (Path(work_dir) / "visual_notes.md")
    vn_hardcoded: Optional[str] = None
    if vn_cand.exists():
        try:
            vn_hardcoded = _extract_hardcoded_subtitles(vn_cand.read_text(encoding="utf-8"))
        except Exception:
            vn_hardcoded = None

    startup_lines = [
        "请继续执行影视解说工作流 Phase B（Stage 4 剪辑匹配/视觉核验 + Stage 5 渲染与 QA）。",
        f"请直接读取状态文件：{state_path}",
        f"工作目录：{work_dir}",
        f"原片视频：{videos_str}",
        f"已确认文案：{state.get('narration_copy', '<narration_copy.txt>')}",
        f"合并字幕：{state.get('combined_subtitles', '<combined_subtitles.txt>')}",
        f"硬排除区间：{state.get('exclude_ranges', '无')}",
    ]
    if state.get("ost_ratio"):
        startup_lines.append(f"原声占比目标：{state['ost_ratio']}")
    if state.get("quality"):
        startup_lines.append(f"输出画质：{state['quality']}")
    if state.get("voice_summary"):
        startup_lines.append(f"配音音色方案：{state['voice_summary']}")
    if state.get("render_notes"):
        startup_lines.append(f"渲染备注：{state['render_notes']}")
    if vn_hardcoded == "yes":
        startup_lines.append("原片硬字幕提示：visual_notes.md 检测到原片含硬字幕（默认不遮罩原字幕，仅在用户明确要求时传 --subtitle-mask）")
    startup_lines.append(
        f"优先使用沙箱内零审批工具 python3 {work_dir}/_worker_tools.py 执行纯文本/JSON 子命令，重型媒体命令统一使用裸前缀 film-narration <subcmd>。"
    )

    lines = [
        "# Phase B (Stage 4–5) Fresh-Session Handoff",
        "",
        "## Copy-Ready Startup Prompt",
        "```text",
        *startup_lines,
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
    if vn_hardcoded == "yes":
        lines.append("- **Hardcoded Subtitles Note**: `visual_notes.md` reports `Hardcoded Subtitles: yes` (默认不遮罩原字幕，仅在用户明确要求时传 `--subtitle-mask`).")
    if profile_info:
        lines.append(profile_info.rstrip("\n"))
    return "\n".join(lines) + "\n"


_render_phase_b_handoff_markdown = _render_phase_b_handoff_md


def _render_stage5_handoff_md(state: Dict[str, Any], state_path: Path) -> str:
    work_dir = state.get("work_dir") or str(state_path.parent)
    raw_videos = state.get("videos") or []
    videos = [raw_videos] if isinstance(raw_videos, str) else list(raw_videos)
    videos_str = ", ".join(str(v) for v in videos) if videos else "<video_path>"
    script_validated = state.get("script_validated") or str(Path(work_dir) / "script_validated.json")
    visual_verification = state.get("visual_verification") or str(Path(work_dir) / "visual_verification.md")
    sp_path = state.get("series_profile") or ""

    startup_lines = [
        "请继续执行影视解说工作流 Stage 5（最终渲染与 Render QA）。",
        f"请直接读取状态文件：{state_path}",
        f"工作目录：{work_dir}",
        f"原片视频：{videos_str}",
        f"已核验脚本：{script_validated}",
        f"视觉核验报告：{visual_verification}",
    ]
    if sp_path:
        startup_lines.append(f"剧集配置：{sp_path}")
    if state.get("quality"):
        startup_lines.append(f"输出画质：{state['quality']}")
    if state.get("voice_summary"):
        startup_lines.append(f"配音音色方案：{state['voice_summary']}")
    if state.get("render_notes"):
        startup_lines.append(f"渲染备注：{state['render_notes']}")

    lines = [
        "# Stage 5 (Render & QA) Fresh-Session Handoff",
        "",
        "## Copy-Ready Startup Prompt",
        "```text",
        *startup_lines,
        "```",
        "",
        "## Key Artifacts",
        f"- **Phase**: `{state.get('phase', 'phase_b_stage4_complete')}`",
        f"- **Run State**: `{state_path}`",
        f"- **Work Dir**: `{work_dir}`",
        f"- **Videos**: `{videos_str}`",
        f"- **Script Validated**: `{script_validated}`",
        f"- **Visual Verification**: `{visual_verification}`",
        f"- **Series Profile**: `{sp_path}`",
    ]
    if state.get("quality"):
        lines.append(f"- **Quality**: `{state['quality']}`")
    if state.get("voice_summary"):
        lines.append(f"- **Voice Summary**: `{state['voice_summary']}`")
    if state.get("render_notes"):
        lines.append(f"- **Render Notes**: `{state['render_notes']}`")
    return "\n".join(lines) + "\n"


def _count_expected_videos_from_workspace(state: Dict[str, Any], handoff_dir: Path) -> Tuple[int, str]:
    sub_raw = str(state.get("combined_subtitles") or "").strip()
    sub_cand = Path(sub_raw).expanduser() if sub_raw else (handoff_dir / "combined_subtitles.txt")
    if sub_cand.exists() and sub_cand.is_file():
        try:
            sub_txt = _read_text_auto_encoding(sub_cand)
            vids: Set[int] = set()
            for ln in sub_txt.splitlines():
                mv = _SUB_VIDEO_HDR_RE.match(ln.strip())
                if mv:
                    vids.add(int(mv.group(1)))
            if vids:
                return len(vids), sub_cand.name
        except Exception:
            pass
    prep_cand = handoff_dir / "stage1_prep_manifest.json"
    if prep_cand.exists() and prep_cand.is_file():
        try:
            mdata = json.loads(prep_cand.read_text(encoding="utf-8"))
            if isinstance(mdata, dict):
                vlist = mdata.get("videos")
                if isinstance(vlist, list) and vlist:
                    return len(vlist), prep_cand.name
                vcnt = int(mdata.get("video_count") or 0)
                if vcnt > 0:
                    return vcnt, prep_cand.name
        except Exception:
            pass
    return 0, ""


def cmd_run_state(args: argparse.Namespace) -> None:
    state_path = Path(args.path).expanduser().resolve()
    if args.action == "show":
        if not state_path.exists():
            _emit({"status": "ok", "path": str(state_path), "exists": False, "state": {}})
            return
        data = json.loads(state_path.read_text(encoding="utf-8"))
        base_dir = Path(data.get("work_dir") or state_path.parent)
        handoff_p = base_dir / "phase_b_handoff.md"
        stage5_p = base_dir / "stage5_handoff.md"
        out: Dict[str, Any] = {"status": "ok", "path": str(state_path), "exists": True, "state": data}
        if handoff_p.exists():
            out["handoff_path"] = str(handoff_p)
        if stage5_p.exists():
            out["stage5_handoff_path"] = str(stage5_p)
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
    raw_video_args: List[str] = []
    for v in (args.video or []):
        if v:
            raw_video_args.append(str(v))
    for v in (getattr(args, "videos", None) or []):
        if not v:
            continue
        vs = str(v).strip()
        if "," in vs and not Path(vs).expanduser().exists():
            raw_video_args.extend(p.strip() for p in vs.split(",") if p.strip())
        elif vs:
            raw_video_args.append(vs)
    if raw_video_args:
        state["videos"] = [str(Path(v).expanduser().resolve()) for v in raw_video_args]
    if args.subtitles:
        state["combined_subtitles"] = str(Path(args.subtitles).expanduser().resolve())
    if args.plot_analysis:
        state["plot_analysis"] = str(Path(args.plot_analysis).expanduser().resolve())
    if args.packaging:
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
    if getattr(args, "script_validated", ""):
        state["script_validated"] = str(Path(args.script_validated).expanduser().resolve())
    if getattr(args, "visual_verification", ""):
        state["visual_verification"] = str(Path(args.visual_verification).expanduser().resolve())
    if getattr(args, "ost_ratio", ""):
        state["ost_ratio"] = args.ost_ratio
    if getattr(args, "quality", ""):
        state["quality"] = args.quality
    if getattr(args, "render_notes", ""):
        state["render_notes"] = args.render_notes
    if getattr(args, "voice_summary", ""):
        state["voice_summary"] = args.voice_summary
    kv_opts = _parse_kv_options(args.set_kv)
    if "videos" in kv_opts and isinstance(kv_opts["videos"], str):
        v_raw = kv_opts["videos"].strip()
        parsed_vlist: Optional[List[str]] = None
        if v_raw.startswith("["):
            try:
                loaded_v = json.loads(v_raw)
                if isinstance(loaded_v, list):
                    parsed_vlist = [str(x).strip() for x in loaded_v if str(x).strip()]
            except Exception:
                parsed_vlist = None
        if parsed_vlist is None:
            if "," in v_raw and not Path(v_raw).expanduser().exists():
                parsed_vlist = [p.strip() for p in v_raw.split(",") if p.strip()]
            elif v_raw:
                parsed_vlist = [v_raw]
            else:
                parsed_vlist = []
        kv_opts["videos"] = parsed_vlist
    state.update(kv_opts)

    handoff_dir = Path(state.get("work_dir") or state_path.parent).expanduser().resolve()
    expected_vids, expected_src = _count_expected_videos_from_workspace(state, handoff_dir)
    actual_vids = len(state.get("videos") or [])
    video_count_warning = ""
    if expected_vids > 1 and actual_vids > 0 and actual_vids < expected_vids:
        msg = (
            f"RUN_STATE_VIDEO_COUNT_MISMATCH: {expected_src} declares {expected_vids} videos, "
            f"but run_state has only {actual_vids} video(s). Pass all videos via --videos v1 v2 ... "
            "or pass --allow-partial-videos to override."
        )
        if not bool(getattr(args, "allow_partial_videos", False)):
            _emit(
                {
                    "status": "error",
                    "code": "RUN_STATE_VIDEO_COUNT_MISMATCH",
                    "expected_videos": expected_vids,
                    "actual_videos": actual_vids,
                    "source": expected_src,
                    "message": msg,
                },
                exit_code=1,
            )
        video_count_warning = msg

    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    handoff_dir.mkdir(parents=True, exist_ok=True)
    handoff_path = handoff_dir / "phase_b_handoff.md"
    handoff_path.write_text(_render_phase_b_handoff_md(state, state_path), encoding="utf-8")

    out_payload: Dict[str, Any] = {
        "status": "ok",
        "path": str(state_path),
        "handoff_path": str(handoff_path),
        "state": state,
    }
    if state.get("phase") == "phase_b_stage4_complete" or bool(state.get("script_validated")):
        stage5_path = handoff_dir / "stage5_handoff.md"
        stage5_path.write_text(_render_stage5_handoff_md(state, state_path), encoding="utf-8")
        out_payload["stage5_handoff_path"] = str(stage5_path)
    if video_count_warning:
        out_payload["warning"] = video_count_warning
    _emit(out_payload)


def _safe_merge_series_profile(
    existing: Dict[str, Any],
    incoming_ropts: Optional[Dict[str, Any]] = None,
    *,
    explicit_bool_keys: Sequence[str] = (),
    episode_label: str = "",
) -> Dict[str, Any]:
    merged = dict(existing or {})
    cur_ropts = dict(merged.get("render_options") or {})
    explicit_set = set(explicit_bool_keys or ())
    incoming = dict(incoming_ropts or {})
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


def cmd_series_profile(args: argparse.Namespace) -> None:
    prof_path = Path(args.path).expanduser().resolve()
    if args.action == "show":
        if not prof_path.exists():
            _emit({"status": "ok", "path": str(prof_path), "exists": False, "profile": {}})
            return
        _emit({"status": "ok", "path": str(prof_path), "exists": True, "profile": json.loads(prof_path.read_text(encoding="utf-8"))})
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
            manifest_explicit = ["subtitle_mask_enabled"] if bool(ropts.get("subtitle_mask_explicit", False)) else []
            existing = _safe_merge_series_profile(
                existing,
                ropts,
                explicit_bool_keys=manifest_explicit,
                episode_label=getattr(args, "episode", "") or mp.parent.name,
            )
        if mdata.get("summary"):
            existing["last_episode_summary"] = mdata["summary"]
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
    for k, v in _parse_kv_options(args.set_kv).items():
        if k.startswith("render_options."):
            existing.setdefault("render_options", {})[k.split(".", 1)[1]] = v
        else:
            existing[k] = v
    if getattr(args, "episode", ""):
        existing["updated_by_episode"] = args.episode
    prof_path.parent.mkdir(parents=True, exist_ok=True)
    prof_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    _emit({"status": "ok", "path": str(prof_path), "profile": existing})


def _compute_elastic_shard_count(total_sheets: int, max_sheets: int = 6, max_workers: int = 6, soft_max_sheets: int = 8) -> int:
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
    """Classify Stage 4B visual verification shard difficulty for adaptive Gemini 4 Neon (Medium/High) routing."""
    reasons: List[str] = []
    ost0_total = 0
    short_ost0 = 0
    non_monotonic_jumps = 0
    prev_by_vid: Dict[int, int] = {}
    for clip in shard_clips:
        vid = int(clip.get("video_id", 1) or 1)
        try:
            s_ms, e_ms = _parse_script_range_ms(clip.get("timestamp", ""))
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


def cmd_slice_verify(args: argparse.Namespace) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        _emit({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1)
    sheets_dir = Path(args.sheets_dir).expanduser().resolve()
    if not sheets_dir.exists():
        _emit({"status": "error", "message": f"Sheets directory not found: {args.sheets_dir}"}, exit_code=1)
    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    script_items = _extract_items(json.loads(script_path.read_text(encoding="utf-8")))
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
        shard_count = _compute_elastic_shard_count(total_sheets, max_sheets, max_workers, soft_max)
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
            diff_meta = _classify_vf_shard_difficulty(shard_clips)
            slice_path = out_dir / f"vf_slice_{shard_idx}.json"
            slice_path.write_text(json.dumps({"shard_id": shard_idx, "sheet_paths": sheet_paths_str, "clip_ids": shard_cids, **diff_meta, "clips": shard_clips}, ensure_ascii=False, indent=2), encoding="utf-8")
            shards.append({"shard_id": shard_idx, "slice_json": str(slice_path), "clip_count": len(shard_clips), "clip_ids": shard_cids, "sheet_count": len(sheet_paths_str), "sheets": sheet_paths_str, **diff_meta})
            cursor += count
        if allow_partial:
            if not covered_ids:
                _emit({"status": "error", "message": "verify_manifest.json covered 0 script clips; re-run verify-frames"}, exit_code=1)
            req_ids_raw = mdata.get("requested_clip_ids")
            if isinstance(req_ids_raw, list) and req_ids_raw:
                expected_ids = {int(x) for x in req_ids_raw if int(x) in by_id}
            else:
                expected_ids = set(covered_ids)
        else:
            expected_ids = set(by_id.keys())
        missing_ids = sorted(expected_ids - covered_ids)
        if missing_ids:
            _emit({"status": "error", "message": f"verify_manifest.json missed {len(missing_ids)} script clips (IDs: {missing_ids[:10]}); re-run verify-frames"}, exit_code=1)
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
        _emit(out_payload)
        return

    sheet_files = sorted(list(sheets_dir.glob("verify_sheet_*.jpg")) + list(sheets_dir.glob("verify_sheet_*.png")))
    if not sheet_files:
        _emit({"status": "error", "message": f"No verify_sheet_* images found in {sheets_dir}"}, exit_code=1)
    total_sheets = len(sheet_files)
    shard_count = _compute_elastic_shard_count(total_sheets, max_sheets, max_workers, soft_max)
    base_size, extra = divmod(total_sheets, shard_count)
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
        slice_path.write_text(json.dumps({"shard_id": shard_idx, "sheet_paths": sheet_paths_str, "clip_ids": [int(c.get("_id", 0)) for c in shard_clips], **diff_meta, "clips": shard_clips}, ensure_ascii=False, indent=2), encoding="utf-8")
        shards.append({"shard_id": shard_idx, "slice_json": str(slice_path), "clip_count": len(shard_clips), "clip_ids": [int(c.get("_id", 0)) for c in shard_clips], "sheet_count": len(shard_sheets), "sheets": sheet_paths_str, **diff_meta})
        cursor += count
    fallback_payload: Dict[str, Any] = {"status": "ok", "script": str(script_path), "total_clips": len(script_items), "total_sheets": total_sheets, "shard_count": len(shards), "manifest_driven": False, "shards": shards}
    if allow_partial:
        fallback_payload["partial"] = True
    _emit(fallback_payload)


class _VfTableParseError(Exception):
    def __init__(self, message: str, *, line: str = "", source: str = "") -> None:
        super().__init__(message)
        self.line = line
        self.source = source


_VF_STATUS_TOKEN_RE = re.compile(r"(?<![A-Z])(?:PASS(?:ED)?|OK|MISMATCH(?:ED)?|FAIL(?:ED)?|SKIP(?:PED)?)(?![A-Z])")
_VF_EXACT_STATUS_RE = re.compile(r"^(?:PASS(?:ED)?|OK|MISMATCH(?:ED)?|FAIL(?:ED)?|SKIP(?:PED)?)$")
_VF_MISMATCH_TOKEN_RE = re.compile(r"(?<![A-Z])(?:MISMATCH(?:ED)?|FAIL(?:ED)?)(?![A-Z])")
_VF_SKIP_TOKEN_RE = re.compile(r"(?<![A-Z])SKIP(?:PED)?(?![A-Z])")
_VF_STATUS_HEADERS = frozenset({"status", "result", "verdict", "visual match", "match", "状态", "结论", "结果", "核验", "核验结果", "核验状态"})


def _parse_vf_markdown_rows(text: str, *, source: str = "") -> Tuple[Dict[int, Dict[str, str]], Optional[str]]:
    rows: Dict[int, Dict[str, str]] = {}
    hardcoded = _extract_hardcoded_subtitles(text)
    col_map: Optional[Dict[str, Optional[int]]] = None
    skip_table = False

    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            col_map = None
            skip_table = False
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 3:
            continue
        if all(not c or set(c) <= {"-", ":", " "} for c in cells):
            continue

        hdr_norm = [re.sub(r"\s+", " ", re.sub(r"[*`_]", "", c)).strip().lower() for c in cells]
        id_idx = next(
            (
                i
                for i, h in enumerate(hdr_norm)
                if (h in {"_id", "id", "clip", "clip_id", "片段", "序号"} or (len(h) <= 16 and "_id" in h and " " not in h))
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
                    and any(k in h for k in ("status", "result", "verdict", "visual match", "match", "状态", "结论", "结果", "核验"))
                ),
                None,
            )
        if id_idx is not None and st_idx is not None:
            skip_table = False
            ost_idx = next((i for i, h in enumerate(hdr_norm) if "ost" in h or "原声" in h), None)
            obs_idx = next((i for i, h in enumerate(hdr_norm) if any(k in h for k in ("observed", "scene", "visual", "画面", "观察", "描述")) and i != st_idx), None)
            act_idx = next((i for i, h in enumerate(hdr_norm) if any(k in h for k in ("action", "issue", "suggest", "note", "处理", "建议", "问题", "备注"))), None)
            col_map = {"id": id_idx, "ost": ost_idx, "status": st_idx, "observed": obs_idx, "action": act_idx}
            continue
        if id_idx is not None and st_idx is None:
            skip_table = True
            continue
        if skip_table:
            continue

        eff = col_map
        if eff is None:
            if len(cells) == 3:
                eff = {"id": 0, "ost": None, "status": 1, "observed": 2, "action": None}
            else:
                eff = {"id": 0, "ost": 1, "status": 2, "observed": 3, "action": 4 if len(cells) > 4 else None}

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
            # Per-row status-token fallback for mixed 5-col / 6-col tables
            fallback_idx: Optional[int] = None
            for cand_i in range(1, min(4, len(cells))):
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
                raise _VfTableParseError(
                    f"VF table row for _id={cid} missing status column (expected col {c_st_i}, got {len(cells)} cols)",
                    line=s,
                    source=source,
                )
            else:
                raise _VfTableParseError(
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


def cmd_assemble_vf_report(args: argparse.Namespace) -> None:
    base_rows: Dict[int, Dict[str, str]] = {}
    hardcoded_obs: Optional[str] = None
    try:
        if args.prev_report:
            pr = Path(args.prev_report).expanduser().resolve()
            if not pr.exists():
                _emit({"status": "error", "message": f"Previous report not found: {args.prev_report}"}, exit_code=1)
            prev_rows, hc = _parse_vf_markdown_rows(pr.read_text(encoding="utf-8"), source=str(pr))
            base_rows.update(prev_rows)
            hardcoded_obs = _merge_hardcoded_subtitles(hardcoded_obs, hc)
        for p_str in (args.parts or []):
            p = Path(p_str).expanduser().resolve()
            if not p.exists():
                _emit({"status": "error", "message": f"Part report not found: {p_str}"}, exit_code=1)
            part_rows, hc = _parse_vf_markdown_rows(p.read_text(encoding="utf-8"), source=str(p))
            base_rows.update(part_rows)
            hardcoded_obs = _merge_hardcoded_subtitles(hardcoded_obs, hc)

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

        id_map_used = False
        if id_map_paths:
            current_rows: Dict[int, Dict[str, str]] = dict(base_rows)
            for mp in id_map_paths:
                if not mp.exists():
                    _emit({"status": "error", "message": f"ID remap file not found: {mp}"}, exit_code=1)
                id_map_data = json.loads(mp.read_text(encoding="utf-8"))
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

        for r_str in (args.recheck or []):
            rp = Path(r_str).expanduser().resolve()
            if not rp.exists():
                _emit({"status": "error", "message": f"Recheck report not found: {r_str}"}, exit_code=1)
            rec_rows, hc = _parse_vf_markdown_rows(rp.read_text(encoding="utf-8"), source=str(rp))
            merged_rows.update(rec_rows)
            hardcoded_obs = _merge_hardcoded_subtitles(hardcoded_obs, hc)
    except _VfTableParseError as exc:
        _emit(
            {
                "status": "error",
                "error_code": "VF_TABLE_PARSE_ERROR",
                "message": str(exc),
                "source": exc.source,
                "line": exc.line,
            },
            exit_code=1,
        )

    count_shift_warning = ""
    if args.script:
        sp = Path(args.script).expanduser().resolve()
        if not sp.exists():
            _emit({"status": "error", "message": f"Script file not found: {args.script}"}, exit_code=1)
        script_items = _extract_items(json.loads(sp.read_text(encoding="utf-8")))
        if (args.recheck or []) and not id_map_used and base_rows and len(script_items) != len(base_rows):
            count_shift_warning = f"Detected clip count shift ({len(base_rows)} -> {len(script_items)}) without --id-map."
        for item in script_items:
            cid = int(item.get("_id", 0))
            if cid not in merged_rows:
                merged_rows[cid] = {"_id": str(cid), "ost": str(item.get("OST", 0)), "status": "MISMATCH", "observed": "(未覆盖)", "action": "缺少视觉核查记录"}
            else:
                merged_rows[cid]["ost"] = str(item.get("OST", merged_rows[cid]["ost"]))
        valid_ids = {int(it.get("_id", 0)) for it in script_items}
        merged_rows = {k: v for k, v in merged_rows.items() if k in valid_ids}

    sorted_ids = sorted(merged_rows.keys())
    mismatched_ids = [cid for cid in sorted_ids if merged_rows[cid]["status"] not in ("PASS", "SKIP")]
    passed_count = len(sorted_ids) - len(mismatched_ids)
    lines = [
        "# Visual Scene Verification Report",
        "",
        f"- **Passed**: {passed_count} / {len(sorted_ids)}",
        f"- **Mismatched IDs**: {mismatched_ids}",
        f"- **Hardcoded Subtitles**: {hardcoded_obs or 'unknown'}",
    ]
    if args.exclude_ranges:
        lines.append(f"- **Hard Exclusion Ranges**: {args.exclude_ranges}")
    lines.extend(["", "| _id | OST | Status | Observed Scene | Issue & Suggested Action |", "| ---: | ---: | :---: | :--- | :--- |"])
    for cid in sorted_ids:
        r = merged_rows[cid]
        lines.append(f"| {cid} | {r['ost']} | {r['status']} | {r['observed'].replace('|', '/')} | {r['action'].replace('|', '/')} |")
    out_path = Path(args.output).expanduser().resolve()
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
    if count_shift_warning:
        out_payload["warning"] = count_shift_warning
    _emit(out_payload)


def _parse_subtitle_blocks_with_video(raw_sub: str) -> Tuple[List[str], Dict[int, str], List[Tuple[int, int, str]]]:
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
            start_ms = int(round(_parse_time_to_sec(m.group(1)) * 1000)) if m else 0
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
            start_ms = int(round(_parse_time_to_sec(m.group(1)) * 1000))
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


def _parse_subtitle_header_and_blocks(raw_sub: str) -> Tuple[List[str], List[Tuple[int, str]]]:
    header_lines, _, blocks_v = _parse_subtitle_blocks_with_video(raw_sub)
    return header_lines, [(s_ms, txt) for _, s_ms, txt in blocks_v]


def _partition_copy_text(raw_copy: str, shard_count: int, *, copy_split_line: int = 0, copy_split_lines: Optional[List[int]] = None) -> Tuple[List[str], List[int]]:
    lines = raw_copy.splitlines()
    if shard_count <= 1:
        return [raw_copy.strip()], []
    if copy_split_lines and len(copy_split_lines) == shard_count - 1:
        indices = sorted(max(1, min(len(lines), int(ln) - 1)) for ln in copy_split_lines)
        bounds = [0] + indices + [len(lines)]
        return ["\n".join(lines[bounds[i] : bounds[i + 1]]).strip() for i in range(shard_count)], [x + 1 for x in indices]
    if shard_count == 2 and copy_split_line and copy_split_line > 1:
        split_idx = min(len(lines), int(copy_split_line) - 1)
        return ["\n".join(lines[:split_idx]).strip(), "\n".join(lines[split_idx:]).strip()], [split_idx + 1]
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
                split_indices.append(idx if (not split_indices or idx > split_indices[-1]) else min(len(lines) - 1, split_indices[-1] + 1))
                next_shard += 1
        while len(split_indices) < shard_count - 1:
            split_indices.append(min(len(lines), (split_indices[-1] if split_indices else 0) + 1))
        bounds = [0] + split_indices[: shard_count - 1] + [len(lines)]
        return ["\n".join(lines[bounds[i] : bounds[i + 1]]).strip() for i in range(shard_count)], [x + 1 for x in split_indices[: shard_count - 1]]
    sents = [s for s in re.split(r"(?<=[。！？；.!?;])", raw_copy.strip()) if s] or [raw_copy.strip()]
    weights = [len(re.sub(r"\s+", "", s)) for s in sents]
    total_chars = max(1, sum(weights))
    parts_acc: List[List[str]] = [[] for _ in range(shard_count)]
    cur, acc = 0, 0
    for idx, (sent, w) in enumerate(zip(sents, weights)):
        parts_acc[cur].append(sent)
        acc += w
        if cur < shard_count - 1 and (acc >= total_chars * (cur + 1) / shard_count or (len(sents) - idx - 1) <= (shard_count - cur - 1)):
            cur += 1
    return ["".join(p).strip() for p in parts_acc], []


def _extract_anchor_tokens(text: str) -> List[str]:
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


def _align_copy_shards_to_subtitles(copy_parts: Sequence[str], parsed_blocks: Sequence[Tuple[int, str]], *, plot_analysis_text: str = "") -> Tuple[Optional[List[float]], bool]:
    shard_count = len(copy_parts)
    if shard_count < 2 or len(parsed_blocks) < shard_count * 4:
        return None, False
    min_sec = parsed_blocks[0][0] / 1000.0
    max_sec = max(min_sec + 1.0, parsed_blocks[-1][0] / 1000.0)
    span_sec = max_sec - min_sec
    n_bins = max(shard_count * 4, min(60, int(round(span_sec / 35.0)) or shard_count * 4))
    bin_dur = span_sec / float(n_bins)
    bin_tokens: List[Dict[str, float]] = [{} for _ in range(n_bins)]
    for start_ms, block_text in parsed_blocks:
        b = min(n_bins - 1, max(0, int((start_ms / 1000.0 - min_sec) / bin_dur)))
        text_lines = [ln for ln in block_text.splitlines() if "-->" not in ln and not ln.strip().isdigit()]
        for tok in _extract_anchor_tokens(" ".join(text_lines)):
            bin_tokens[b][tok] = bin_tokens[b].get(tok, 0.0) + 1.0
    if plot_analysis_text:
        for line in plot_analysis_text.splitlines():
            if "|" not in line:
                continue
            m = _PLOT_TS_RANGE_RE.search(line)
            if not m:
                continue
            try:
                s_sec, e_sec = _parse_time_to_sec(m.group(1)), _parse_time_to_sec(m.group(2))
            except Exception:
                continue
            if e_sec <= s_sec:
                continue
            toks = _extract_anchor_tokens(line)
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
        return None, False
    idf = {tok: math.log((n_bins + 1.0) / (cnt + 1.0)) + 1.0 for tok, cnt in df.items()}
    shard_toks: List[Dict[str, float]] = []
    for idx, cp in enumerate(copy_parts):
        t_align = cp
        if idx == 0:
            paras = [p.strip() for p in re.split(r"\n\s*\n", cp.strip()) if p.strip()]
            if len(paras) >= 3:
                t_align = "\n\n".join(paras[1:])
        counts: Dict[str, float] = {}
        for tok in _extract_anchor_tokens(t_align):
            if tok in idf:
                counts[tok] = counts.get(tok, 0.0) + 1.0
        shard_toks.append(counts)
    opening_hook_hint = False
    first_paras = [p.strip() for p in re.split(r"\n\s*\n", copy_parts[0].strip()) if p.strip()]
    if len(first_paras) >= 2:
        p1_toks = set(_extract_anchor_tokens(first_paras[0])) & set(idf.keys())
        if p1_toks:
            early_hit = sum(idf[t] for t in p1_toks if any(t in bin_tokens[b] for b in range(0, max(1, n_bins // 4))))
            late_hit = sum(idf[t] for t in p1_toks if any(t in bin_tokens[b] for b in range(max(1, n_bins // 2), n_bins)))
            if late_hit >= max(6.0, early_hit * 0.75):
                opening_hook_hint = True
    score: List[List[float]] = []
    total_signal = 0.0
    for k in range(shard_count):
        row, st = [], shard_toks[k]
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
                cand = dp[k - 1][start_b] + (pref[k - 1][end_b] - pref[k - 1][start_b]) - bal_w * abs((end_b - start_b) - ideal_bins)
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


def _read_text_auto_encoding(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    if raw.startswith(b"\xff\xfe\x00\x00") or raw.startswith(b"\x00\x00\xfe\xff"):
        return raw.decode("utf-32", errors="replace")
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    for enc in ("utf-8", "gb18030", "big5", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _transform_srt_timestamps(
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
            s_ms = int(round(_parse_time_to_sec(m.group("start")) * 1000))
            e_ms = int(round(_parse_time_to_sec(m.group("end")) * 1000))
            dur = max(100, int(round((e_ms - s_ms) * _sc)))
            ns = max(0, int(round(s_ms * _sc + _off_ms)))
            ne = max(ns + min(dur, 100), int(round(e_ms * _sc + _off_ms)))
            if ne <= ns:
                ne = ns + 100
            return f"{_ms_to_timestamp(ns)} --> {_ms_to_timestamp(ne)}"

        out_lines.append(_SRT_ARROW_RE.sub(_rep, raw_line))
    return "".join(out_lines)


def _detect_unapplied_subtitle_calibration(sub_path: Path, raw_sub: str, out_dir: Path) -> Optional[Dict[str, Any]]:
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
    for d in dirs:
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
            except Exception as exc:
                print(f"[WARN] Failed to parse calibration report ({cal_p}): {exc}", file=sys.stderr)
    for d in dirs:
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
                if abs(off_val) > 0.5 or abs(scale_val - 1.0) > 0.0004 or has_cut:
                    return {
                        "offset_seconds": off_val,
                        "scale": scale_val,
                        "has_mid_cut": has_cut,
                        "suspected_cuts": est.get("suspected_cuts", []),
                        "source_path": prep_p,
                    }
            except Exception as exc:
                print(f"[WARN] Failed to parse stage1 prep manifest ({prep_p}): {exc}", file=sys.stderr)
    return None


_HOOK_TS_RE = re.compile(r"\b(\d{1,2}:\d{2}:\d{2})\b")


def _extract_packaging_hook_brief(packaging_path: Path, out_dir: Path) -> Dict[str, Any]:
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


def _estimate_paragraph_peak_vms(para_text: str, virtual_blocks: Sequence[Tuple[int, str]]) -> Optional[int]:
    """Estimate peak virtual timestamp (ms) of a copy paragraph against virtual subtitle blocks."""
    if not para_text or len(virtual_blocks) < 4:
        return None
    min_ms = virtual_blocks[0][0]
    max_ms = max(min_ms + 1000, virtual_blocks[-1][0])
    span_ms = max_ms - min_ms
    n_bins = max(8, min(80, int(round(span_ms / 30_000.0)) or 8))
    bin_ms = span_ms / float(n_bins)
    bin_toks: List[Dict[str, float]] = [{} for _ in range(n_bins)]
    for vms, btxt in virtual_blocks:
        b = min(n_bins - 1, max(0, int((vms - min_ms) / bin_ms)))
        t_lines = [ln for ln in btxt.splitlines() if "-->" not in ln and not ln.strip().isdigit()]
        for tok in _extract_anchor_tokens(" ".join(t_lines)):
            bin_toks[b][tok] = bin_toks[b].get(tok, 0.0) + 1.0
    df: Dict[str, int] = {}
    for bt in bin_toks:
        for tok in bt:
            df[tok] = df.get(tok, 0) + 1
    if not df:
        return None
    idf = {tok: math.log((n_bins + 1.0) / (cnt + 1.0)) + 1.0 for tok, cnt in df.items()}
    p_toks: Dict[str, float] = {}
    for tok in _extract_anchor_tokens(para_text):
        if tok in idf:
            p_toks[tok] = p_toks.get(tok, 0.0) + 1.0
    if not p_toks:
        return None
    best_b, best_score = -1, 0.0
    for b in range(n_bins):
        bt = bin_toks[b]
        sc = sum(min(cnt, bt[tok]) * idf[tok] for tok, cnt in p_toks.items() if tok in bt)
        if sc > best_score:
            best_score = sc
            best_b = b
    if best_b < 0 or best_score < 2.0:
        return None
    return int(round(min_ms + (best_b + 0.5) * bin_ms))


def cmd_split_episode(args: argparse.Namespace) -> None:
    sub_path = Path(args.subtitles).expanduser().resolve()
    if not sub_path.exists():
        _emit({"status": "error", "message": f"Subtitles file not found: {args.subtitles}"}, exit_code=1)
    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_sub = _read_text_auto_encoding(sub_path)
    apply_offset = getattr(args, "apply_offset", None)
    apply_scale = getattr(args, "apply_scale", None)
    ignore_offset_check = bool(getattr(args, "ignore_offset_check", False))
    calibrated_sub_path = ""
    applied_offset_sec: Optional[float] = None
    applied_offset_by_vid: Dict[int, float] = {}
    applied_scale_val: Optional[float] = None
    applied_scale_by_vid: Dict[int, float] = {}

    off_scalar, off_by_vid = _parse_per_video_float_map(apply_offset, default_scalar=0.0)
    sc_scalar, sc_by_vid = _parse_per_video_float_map(apply_scale, default_scalar=1.0)
    has_explicit_off = abs(off_scalar) > 1e-6 or any(abs(v) > 1e-6 for v in off_by_vid.values())
    has_explicit_scale = abs(sc_scalar - 1.0) > 1e-7 or any(abs(v - 1.0) > 1e-7 for v in sc_by_vid.values())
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
        raw_sub = cal_hdr + _transform_srt_timestamps(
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
            _emit(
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
                exit_code=1,
            )

    header_lines, video_headers, blocks_with_vid = _parse_subtitle_blocks_with_video(raw_sub)
    soft_exclude_ranges = _detect_cameo_soft_exclude_ranges(raw_sub)

    # Build monotonic virtual timeline across episodes so Episode 2 timestamps never collide with Episode 1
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
        return f"{vid}:{_ms_to_timestamp(local_ms)}" if multi_ep else _ms_to_timestamp(local_ms)

    def _parse_cut_to_vms(tok: str) -> float:
        t = str(tok or "").strip()
        if multi_ep and (":" in t or "@" in t):
            allow_colon = t.count(":") >= 3
            c_vid, c_time = _strip_optional_vid_prefix(t, allow_colon_vid=allow_colon)
            if c_vid is not None and c_vid in ep_base_ms:
                return (ep_base_ms[c_vid] + int(round(_parse_time_to_sec(c_time) * 1000))) / 1000.0
        return _parse_time_to_sec(t)

    hook_brief_info: Optional[Dict[str, Any]] = None
    packaging_arg = getattr(args, "packaging", "") or ""
    if packaging_arg:
        pkg_path = Path(packaging_arg).expanduser().resolve()
        if not pkg_path.exists():
            _emit({"status": "error", "message": f"Packaging file not found: {packaging_arg}"}, exit_code=1)
        hook_brief_info = _extract_packaging_hook_brief(pkg_path, out_dir)

    raw_copy, total_copy_chars = "", 0
    if args.copy:
        cp = Path(args.copy).expanduser().resolve()
        if not cp.exists():
            _emit({"status": "error", "message": f"Narration copy file not found: {args.copy}"}, exit_code=1)
        raw_copy = cp.read_text(encoding="utf-8")
        total_copy_chars = len(re.sub(r"\s+", "", raw_copy))
    plot_text = Path(args.plot_analysis).expanduser().resolve().read_text(encoding="utf-8") if (args.plot_analysis and Path(args.plot_analysis).expanduser().exists()) else ""
    read_buffer_sec = max(0.0, float(args.read_buffer or 0.0))

    explicit_cuts: Optional[List[float]] = None
    if (args.cut_points or "").strip():
        explicit_cuts = sorted(_parse_cut_to_vms(t) for t in args.cut_points.split(",") if t.strip())
        shard_count = len(explicit_cuts) + 1
    elif (args.midpoint or "").strip() and int(args.shards or 0) in (0, 2):
        explicit_cuts = [_parse_cut_to_vms(args.midpoint)]
        shard_count = 2
    else:
        shard_count = max(2, int(args.shards)) if int(args.shards or 0) > 0 else (4 if total_copy_chars > 3000 else 2)

    copy_parts: List[str] = []
    copy_paths: List[Path] = []
    split_lines_out: List[int] = []
    manual_lines: Optional[List[int]] = None
    if args.copy:
        manual_lines = [int(x.strip()) for x in (args.copy_split_lines or "").split(",") if x.strip()] or None
        copy_parts, split_lines_out = _partition_copy_text(raw_copy, shard_count, copy_split_line=int(args.copy_split_line or 0), copy_split_lines=manual_lines)

    alignment_mode, opening_hook_hint = "explicit", False
    if explicit_cuts is not None:
        cut_points_sec = explicit_cuts
    else:
        aligned_cuts = None
        if copy_parts and virtual_blocks:
            aligned_cuts, opening_hook_hint = _align_copy_shards_to_subtitles(
                copy_parts,
                virtual_blocks,
                plot_analysis_text=plot_text if len(video_ids) == 1 else "",
            )
        if aligned_cuts is not None:
            cut_points_sec, alignment_mode = aligned_cuts, "semantic_anchor"
        else:
            alignment_mode = "uniform"
            if virtual_blocks and len(virtual_blocks) >= shard_count:
                cut_points_sec = [round(virtual_blocks[max(1, min(len(virtual_blocks) - 1, int(round(len(virtual_blocks) * k / shard_count))))][0] / 1000.0, 2) for k in range(1, shard_count)]
            else:
                max_sec = (virtual_blocks[-1][0] / 1000.0) if virtual_blocks else float(shard_count * 60)
                cut_points_sec = [round(max_sec * k / shard_count, 2) for k in range(1, shard_count)]

    # 2-episode 4-shard episode boundary snapping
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

    # U-04: Bidirectional boundary paragraph migration & IDF-weighted copy-to-subtitle coverage (parity with CLI)
    ep_boundaries_ms = {ep_base_ms[vid] for vid in video_ids[1:]}
    migrated_paragraphs: List[Dict[str, Any]] = []
    shard_coverages_detail: List[Dict[str, Any]] = []
    shard_coverages: List[float] = [1.0] * shard_count
    drift_warning: Optional[Dict[str, Any]] = None
    _lore_para_re = re.compile(r"^\s*\[LORE(?:_BROLL)?\]", re.IGNORECASE)

    if copy_parts and virtual_blocks and len(virtual_blocks) >= shard_count * 2:
        v_min_s = virtual_blocks[0][0] / 1000.0
        v_max_s = max(v_min_s + 1.0, virtual_blocks[-1][0] / 1000.0)
        v_span = v_max_s - v_min_s
        n_b = max(shard_count * 4, min(60, int(round(v_span / 35.0)) or shard_count * 4))
        b_dur = v_span / float(n_b)
        b_toks: List[Dict[str, float]] = [{} for _ in range(n_b)]
        all_sub_df: Dict[str, int] = {}
        for v_ms, b_txt in virtual_blocks:
            bi = min(n_b - 1, max(0, int((v_ms / 1000.0 - v_min_s) / b_dur)))
            t_lines = [ln for ln in b_txt.splitlines() if "-->" not in ln and not ln.strip().isdigit()]
            for tok in _extract_anchor_tokens(" ".join(t_lines)):
                b_toks[bi][tok] = b_toks[bi].get(tok, 0.0) + 1.0
        for bt in b_toks:
            for tok in bt:
                all_sub_df[tok] = all_sub_df.get(tok, 0) + 1
        sub_idf = {tok: math.log((n_b + 1.0) / (cnt + 1.0)) + 1.0 for tok, cnt in all_sub_df.items()}

        def _para_peak_sec(para_text: str) -> Optional[float]:
            ptoks = set(_extract_anchor_tokens(para_text)) & set(sub_idf.keys())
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

        has_explicit_split = (explicit_cuts is not None) or bool(manual_lines) or bool(int(args.copy_split_line or 0))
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
                            hi_lim = (cut_points_sec[k + 1] - 5.0) if (k + 1 < len(cut_points_sec)) else (v_max_s - 5.0)
                            refreshed = round(max(lo_lim, min(hi_lim, (tail_peak + head_peak) / 2.0)), 2)
                            if lo_lim < refreshed < hi_lim:
                                cut_points_sec[k] = refreshed
                    migrated_paragraphs.append(
                        {"from_shard": k + 1, "to_shard": k + 2, "migrated_count": len(moved_fwd), "new_cut_sec": cut_points_sec[k]}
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
                                hi_lim = (cut_points_sec[k + 1] - 5.0) if (k + 1 < len(cut_points_sec)) else (v_max_s - 5.0)
                                refreshed = round(max(lo_lim, min(hi_lim, (tail_peak + head_peak) / 2.0)), 2)
                                if lo_lim < refreshed < hi_lim:
                                    cut_points_sec[k] = refreshed
                        migrated_paragraphs.append(
                            {"from_shard": k + 2, "to_shard": k + 1, "migrated_count": len(moved_back), "new_cut_sec": cut_points_sec[k]}
                        )

        cut_points_ms_check = [int(round(sec * 1000)) for sec in cut_points_sec]
        buf_ms_check = int(round(read_buffer_sec * 1000))
        min_cov = float(getattr(args, "min_coverage", 0.50))
        drifted_shards: List[Dict[str, Any]] = []
        warn_shards: List[Dict[str, Any]] = []
        for k in range(shard_count):
            if k > 0:
                c_lo = cut_points_ms_check[k - 1]
                w_lo = c_lo if (c_lo in ep_boundaries_ms) else max(0, c_lo - buf_ms_check)
            else:
                w_lo = 0
            if k < len(cut_points_ms_check):
                c_hi = cut_points_ms_check[k]
                w_hi = c_hi if (c_hi in ep_boundaries_ms) else (c_hi + buf_ms_check)
            else:
                w_hi = 10**12
            shard_sub_toks: Set[str] = set()
            for v_ms, b_txt in virtual_blocks:
                if w_lo <= v_ms < w_hi:
                    t_lines = [ln for ln in b_txt.splitlines() if "-->" not in ln and not ln.strip().isdigit()]
                    shard_sub_toks.update(_extract_anchor_tokens(" ".join(t_lines)))
            p_list = [p.strip() for p in re.split(r"\n\s*\n", copy_parts[k].strip()) if p.strip()]
            if k == 0 and opening_hook_hint and len(p_list) >= 2:
                p_list = p_list[1:]
            p_list = [p for p in p_list if not _lore_para_re.match(p)]
            cp_text = "\n\n".join(p_list)
            cp_grounded = set(_extract_anchor_tokens(cp_text)) & set(sub_idf.keys())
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
            _emit(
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
                exit_code=1,
            )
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
                w_lo = c_lo if (c_lo in ep_boundaries_ms) else max(0, c_lo - buf_ms)
            else:
                w_lo = 0
            if k < len(cut_points_ms):
                c_hi = cut_points_ms[k]
                w_hi = c_hi if (c_hi in ep_boundaries_ms) else (c_hi + buf_ms)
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
        w_start_str = _fmt_vms(cut_points_ms[k - 1]) if k > 0 else (_fmt_vms(0) if multi_ep else "00:00:00,000")
        w_end_str = _fmt_vms(cut_points_ms[k]) if k < len(cut_points_ms) else "END"
        note = f"# Write range: {w_start_str}-{w_end_str} (includes +/-{read_buffer_sec:.0f}s read-only context buffer)\n" if buf_ms > 0 else ""
        w_lo_ms = cut_points_ms[k - 1] if k > 0 else 0
        w_hi_ms = cut_points_ms[k] if k < len(cut_points_ms) else 10**12
        shard_soft = [
            r for r in soft_exclude_ranges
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
    if args.scene_cuts and Path(args.scene_cuts).expanduser().exists():
        sc_p = Path(args.scene_cuts).expanduser().resolve()
        cuts_by_vid = _load_scene_cut_entries(sc_p)
        all_v_cuts: List[Tuple[float, int, str]] = []
        for vid in sorted(cuts_by_vid.keys()):
            base_s = ep_base_ms.get(vid, 0) / 1000.0
            for sec, line in cuts_by_vid[vid]:
                all_v_cuts.append((base_s + sec, vid, line))
        for k in range(shard_count):
            lo = (cut_points_sec[k - 1] - max(2.0, read_buffer_sec)) if k > 0 else 0.0
            hi = (cut_points_sec[k] + max(2.0, read_buffer_sec)) if k < len(cut_points_sec) else float("inf")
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
            hdr = f"# Scene cuts part {k + 1}/{shard_count} ({lo:.1f}s - {hi:.1f}s, total={len(matched_cuts)})" if hi != float("inf") else f"# Scene cuts part {k + 1}/{shard_count} ({lo:.1f}s - end, total={len(matched_cuts)})"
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
                r for r in soft_exclude_ranges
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
        "opening_hook_hint": bool(opening_hook_hint or (hook_brief_info and hook_brief_info.get("hook_timestamps"))),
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
        payload.update({"midpoint_seconds": round(cut_points_sec[0], 2), "subtitles_part1": str(sub_paths[0]), "subtitles_part2": str(sub_paths[1]), "part1_subtitle_blocks": core_counts[0], "part2_subtitle_blocks": core_counts[1]})
        if copy_paths:
            payload.update({"copy_part1": str(copy_paths[0]), "copy_part2": str(copy_paths[1]), "copy_split_line": split_lines_out[0] if split_lines_out else 1, "part1_copy_chars": len(re.sub(r"\s+", "", copy_parts[0])), "part2_copy_chars": len(re.sub(r"\s+", "", copy_parts[1]))})
    _emit(payload)


def cmd_assemble_visual_notes(args: argparse.Namespace) -> None:
    part_paths = [Path(p).expanduser().resolve() for p in args.parts]
    hardcoded_obs: Optional[str] = None
    exclusion_hints: List[str] = []
    sections: List[str] = []

    for p in part_paths:
        if not p.exists():
            _emit({"status": "error", "message": f"Visual notes part not found: {p}"}, exit_code=1)
        txt = _read_text_auto_encoding(p)
        hc = _extract_hardcoded_subtitles(txt)
        hardcoded_obs = _merge_hardcoded_subtitles(hardcoded_obs, hc)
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


def _parse_shell_env_file(env_path: Path) -> Dict[str, str]:
    """Safely parse shell-style export KEY=VALUE files with simple $VAR expansion."""
    resolved: Dict[str, str] = {}
    try:
        if not env_path.exists():
            return resolved
        raw_text = env_path.read_text(encoding="utf-8")
    except OSError:
        return resolved
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _EXPORT_LINE_RE.match(line)
        if not match:
            continue
        key, raw_value = match.group(1), match.group(2).strip()
        if len(raw_value) >= 2 and raw_value[0] == raw_value[-1] and raw_value[0] in {'"', "'"}:
            quote = raw_value[0]
            value = raw_value[1:-1]
            if quote == '"':
                value = _VAR_REF_RE.sub(
                    lambda m: resolved.get(m.group(1), os.environ.get(m.group(1), "")),
                    value,
                )
        else:
            value = raw_value.split(" #", 1)[0].strip()
            value = _VAR_REF_RE.sub(
                lambda m: resolved.get(m.group(1), os.environ.get(m.group(1), "")),
                value,
            )
        resolved[key] = value
    return resolved


def _discover_mimo_env_path(
    explicit_path: Optional[Path] = None,
    profile_path: Optional[Path] = None,
) -> Optional[Path]:
    """Discover MiMo TTS env file in priority order without leaking secrets."""
    candidates: List[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path).expanduser())
    env_override = os.environ.get("MIMO_ENV_FILE", "").strip()
    if env_override:
        candidates.append(Path(env_override).expanduser())
    for env_key in ("NARRATOAI_PLUGIN_DIR", "PLUGIN_ROOT"):
        p_dir = os.environ.get(env_key, "").strip()
        if p_dir:
            candidates.append(Path(p_dir).expanduser() / "config" / "mimo_tts.env")
    here = Path(__file__).resolve()
    for parent in list(here.parents)[:5]:
        candidates.append(parent / "config" / "mimo_tts.env")
    if profile_path is not None:
        candidates.append(profile_path.parent / "mimo_tts.env")
    candidates.extend([
        Path.home() / ".gemini" / "config" / "plugins" / "narratoai-film-narration" / "config" / "mimo_tts.env",
        Path.home() / ".gemini" / "antigravity" / "plugins" / "narratoai-film-narration" / "config" / "mimo_tts.env",
        Path.home() / ".gemini" / "plugins" / "narratoai-film-narration" / "config" / "mimo_tts.env",
        Path.home() / ".config" / "video-recap" / "config.env",
    ])
    seen: Set[str] = set()
    for cand in candidates:
        key = str(cand)
        if key in seen:
            continue
        seen.add(key)
        try:
            if cand.exists() and cand.is_file():
                return cand
        except OSError:
            continue
    return None


def cmd_voice_config_show(args: argparse.Namespace) -> None:
    profile_path = Path(args.profile).expanduser().resolve() if args.profile else DEFAULT_VOICE_PROFILE_PATH
    sandbox_restricted = False
    profile_error = ""
    exists = False
    raw_profile: Dict[str, Any] = {}
    try:
        exists = profile_path.exists()
        if exists:
            if tomllib is None:
                _emit({"status": "error", "message": "Python 3.11+ tomllib is required to parse voice_config.toml"}, exit_code=1)
            with profile_path.open("rb") as fh:
                raw_profile = tomllib.load(fh)
    except OSError as exc:
        sandbox_restricted = True
        profile_error = str(exc)
        exists = False
        raw_profile = {}
    except Exception as exc:
        print(f"[WARN] Failed to parse voice_config.toml ({profile_path}): {exc}", file=sys.stderr)
        profile_error = str(exc)
        raw_profile = {}

    explicit_mimo = Path(args.mimo_env).expanduser().resolve() if getattr(args, "mimo_env", "") else None
    mimo_env_path = _discover_mimo_env_path(explicit_mimo, profile_path=profile_path)
    mimo_vars: Dict[str, str] = {}
    if mimo_env_path:
        try:
            mimo_vars = _parse_shell_env_file(mimo_env_path)
            if not mimo_vars and mimo_env_path.exists():
                # Double-check read permission explicitly
                mimo_env_path.open("rb").close()
        except OSError as exc:
            sandbox_restricted = True
            if not profile_error:
                profile_error = str(exc)
            mimo_vars = {}
    elif explicit_mimo is not None:
        try:
            explicit_mimo.exists()
        except OSError as exc:
            sandbox_restricted = True
            if not profile_error:
                profile_error = str(exc)

    mimo_tts_key = (
        mimo_vars.get("MIMO_TTS_API_KEY")
        or mimo_vars.get("MIMO_SPEECH_API_KEY")
        or os.environ.get("MIMO_TTS_API_KEY")
        or os.environ.get("MIMO_SPEECH_API_KEY")
        or ""
    )
    has_mimo_key = bool(mimo_tts_key)

    redacted_profile = _redact_recursive(raw_profile)
    filtered_mimo_vars = {k: v for k, v in mimo_vars.items() if str(k).startswith(("MIMO_", "TTS_"))}
    redacted_mimo = _redact_recursive(filtered_mimo_vars)
    if exists and raw_profile:
        active = raw_profile.get("active") or {}
        eff_engine = str(active.get("tts_engine") or active.get("engine") or "").strip()
        if not eff_engine:
            eff_engine = "mimo_tts" if has_mimo_key else "edge_tts"
        eff_hint = f"{eff_engine} (voice_config.toml)"
    elif has_mimo_key:
        eff_engine = "mimo_tts"
        eff_hint = f"mimo_tts ({mimo_env_path.name})" if mimo_env_path else "mimo_tts (env)"
        redacted_profile = _redact_recursive({
            "active": {
                "tts_engine": "mimo_tts",
                "voice_name": mimo_vars.get("MIMO_TTS_VOICE") or os.environ.get("MIMO_TTS_VOICE") or "冰糖",
                "voice_rate": 1.0,
            },
            "engines": {
                "mimo_tts": {
                    "api_key": mimo_tts_key,
                    "api_url": mimo_vars.get("MIMO_TTS_API_URL") or os.environ.get("MIMO_TTS_API_URL") or "https://api.xiaomimimo.com/v1",
                    "model": mimo_vars.get("MIMO_TTS_MODEL") or os.environ.get("MIMO_TTS_MODEL") or "mimo-v2.5-tts",
                    "env_file": str(mimo_env_path) if mimo_env_path else "",
                }
            },
        })
    elif sandbox_restricted:
        eff_engine = "unknown"
        eff_hint = "sandbox_restricted (run `film-narration voice-config show` outside sandbox)"
    else:
        eff_engine = "edge_tts"
        eff_hint = "edge_tts (default)"

    payload: Dict[str, Any] = {
        "status": "ok",
        "profile_path": str(profile_path),
        "exists": exists,
        "effective_engine": eff_engine,
        "effective_engine_hint": eff_hint,
        "mimo_env_detected": bool(mimo_env_path and has_mimo_key) or has_mimo_key,
        "mimo_env_path": str(mimo_env_path) if mimo_env_path else "",
        "profile": redacted_profile,
    }
    if sandbox_restricted:
        payload["sandbox_restricted"] = True
    if profile_error:
        payload["profile_error"] = profile_error
    if redacted_mimo:
        payload["mimo_env_config"] = redacted_mimo
    _emit(payload)


def main() -> None:
    global _COMPACT_MODE
    parser = argparse.ArgumentParser(description=f"Workspace-local zero-dep NarratoAI helper v{WORKER_TOOLS_VERSION}")
    parser.add_argument("--version", action="version", version=f"%(prog)s {WORKER_TOOLS_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_ac = sub.add_parser("audit-copy")
    p_ac.add_argument("--copy", required=True)
    p_ac.add_argument("--subtitles", default="")
    p_ac.add_argument("--target-chars", type=int, default=0)
    p_ac.add_argument("--tolerance", type=float, default=0.07)
    p_ac.add_argument("--forbid", nargs="+", default=[])
    p_ac.add_argument("--require", nargs="+", default=[])
    p_ac.add_argument("--terms", nargs="+", default=[])
    p_ac.add_argument("--packaging", default="")
    p_ac.add_argument("--title", default="")
    p_ac.add_argument("--thumb", default="")
    p_ac.add_argument("--drama-name", default="")
    p_ac.add_argument("--compact", action="store_true")
    p_ac.set_defaults(func=cmd_audit_copy)

    p_lp = sub.add_parser("lint-packaging")
    p_lp.add_argument("--packaging-file", default="")
    p_lp.add_argument("--title", default="")
    p_lp.add_argument("--thumb", default="")
    p_lp.add_argument("--platform", default="")
    p_lp.add_argument("--drama-name", default="")
    p_lp.add_argument("--spoiler-forbid", nargs="+", default=[])
    p_lp.add_argument("--hook", default="")
    p_lp.add_argument("--copy", default="")
    p_lp.add_argument("--compact", action="store_true")
    p_lp.set_defaults(func=cmd_lint_packaging)

    p_cs = sub.add_parser("check-shard")
    p_cs.add_argument("--script", "--input", dest="script", required=True)
    p_cs.add_argument("--copy", "--narration-copy", dest="copy", default="")
    p_cs.add_argument("--subtitles", default="")
    p_cs.add_argument("--write-range", default="")
    p_cs.add_argument("--exclude-ranges", default="")
    p_cs.add_argument("--voice-rate", type=float, default=0.0)
    p_cs.add_argument("--expected-cps", type=float, default=0.0)
    p_cs.add_argument("--p10-safe-cps", type=float, default=0.0)
    p_cs.add_argument("--target-ost-ratio", type=float, default=30.0)
    p_cs.add_argument("--ost-ratio", type=str, default=None)
    p_cs.add_argument("--allow-hook-clips", action="store_true")
    p_cs.add_argument("--shard-index", type=int, default=0)
    p_cs.add_argument("--shard", type=int, default=None)
    p_cs.add_argument("--compact", action="store_true")
    p_cs.set_defaults(func=cmd_check_shard)

    p_vs = sub.add_parser("validate-script")
    p_vs.add_argument("--script", required=True)
    p_vs.add_argument("--subtitles", default="")
    p_vs.add_argument("--narration-copy", default="")
    p_vs.add_argument("--strict-copy", action="store_true")
    p_vs.add_argument("--no-strict-copy", action="store_true")
    p_vs.add_argument("--exclude-ranges", default="")
    p_vs.add_argument("--voice-rate", type=float, default=0.0)
    p_vs.add_argument("--expected-cps", type=float, default=0.0)
    p_vs.add_argument("--p10-safe-cps", type=float, default=0.0)
    p_vs.add_argument("--series-profile", default="")
    p_vs.add_argument("--output", default="")
    p_vs.add_argument("--videos", nargs="*", default=[])
    p_vs.add_argument("--no-probe", action="store_true")
    p_vs.add_argument("--json-only", action="store_true")
    p_vs.add_argument("--compact", action="store_true")
    p_vs.set_defaults(func=cmd_validate_script)

    p_ms = sub.add_parser("merge-scripts")
    p_ms.add_argument("--inputs", nargs="+", required=True)
    p_ms.add_argument("--output", required=True)
    p_ms.add_argument("--subtitles", default="")
    p_ms.add_argument("--narration-copy", default="")
    p_ms.add_argument("--strict-copy", action="store_true")
    p_ms.add_argument("--no-strict-copy", action="store_true")
    p_ms.add_argument("--exclude-ranges", default="")
    p_ms.add_argument("--voice-rate", type=float, default=0.0)
    p_ms.add_argument("--expected-cps", type=float, default=0.0)
    p_ms.add_argument("--p10-safe-cps", type=float, default=0.0)
    p_ms.add_argument("--series-profile", default="")
    p_ms.add_argument("--validated-output", default="")
    p_ms.add_argument("--videos", nargs="*", default=[])
    p_ms.add_argument("--no-probe", action="store_true")
    p_ms.add_argument("--json-only", action="store_true")
    p_ms.add_argument("--compact", action="store_true")
    p_ms.set_defaults(func=cmd_merge_scripts)

    p_qc = sub.add_parser("query-cuts")
    p_qc.add_argument("--scene-cuts", required=True)
    p_qc.add_argument("--start", default="0")
    p_qc.add_argument("--end", default="")
    p_qc.add_argument("--video-id", type=int, default=None)
    p_qc.add_argument("--compact", action="store_true")
    p_qc.set_defaults(func=cmd_query_cuts)

    p_si = sub.add_parser("slice-ids")
    p_si.add_argument("--script", required=True)
    p_si.add_argument("--ids", nargs="+", required=True)
    p_si.add_argument("--output", default="")
    p_si.add_argument("--compact", action="store_true")
    p_si.set_defaults(func=cmd_slice_ids)

    p_cp = sub.add_parser("check-patch")
    p_cp.add_argument("--script", required=True)
    p_cp.add_argument("--patch", required=True)
    p_cp.add_argument("--exclude-ranges", default="")
    p_cp.add_argument("--voice-rate", type=float, default=0.0)
    p_cp.add_argument("--expected-cps", type=float, default=0.0)
    p_cp.add_argument("--p10-safe-cps", type=float, default=0.0)
    p_cp.add_argument("--compact", action="store_true")
    p_cp.set_defaults(func=cmd_check_patch)

    p_ic = sub.add_parser("inspect-clips")
    p_ic.add_argument("--script", required=True)
    p_ic.add_argument("--ids", nargs="+", required=True)
    p_ic.add_argument("--context", type=int, default=0)
    p_ic.add_argument("--compact", action="store_true")
    p_ic.set_defaults(func=cmd_inspect_clips)

    p_rs = sub.add_parser("run-state")
    p_rs.add_argument("action", choices=["show", "save"])
    p_rs.add_argument("--path", required=True)
    p_rs.add_argument("--phase", default="")
    p_rs.add_argument("--work-dir", default="")
    p_rs.add_argument("--video", action="append", default=[])
    p_rs.add_argument("--videos", action="extend", nargs="+", default=[])
    p_rs.add_argument("--subtitles", default="")
    p_rs.add_argument("--plot-analysis", default="")
    p_rs.add_argument("--packaging", default="")
    p_rs.add_argument("--narration-copy", default="")
    p_rs.add_argument("--visual-notes", default="")
    p_rs.add_argument("--scene-cuts", default="")
    p_rs.add_argument("--exclude-ranges", default="")
    p_rs.add_argument("--series-profile", default="")
    p_rs.add_argument("--script-validated", default="")
    p_rs.add_argument("--visual-verification", default="")
    p_rs.add_argument("--allow-partial-videos", action="store_true")
    p_rs.add_argument("--ost-ratio", default="")
    p_rs.add_argument("--quality", default="")
    p_rs.add_argument("--render-notes", default="")
    p_rs.add_argument("--voice-summary", default="")
    p_rs.add_argument("--set", dest="set_kv", action="append", default=[])
    p_rs.add_argument("--compact", action="store_true")
    p_rs.set_defaults(func=cmd_run_state)

    p_sp = sub.add_parser("series-profile")
    p_sp.add_argument("action", choices=["show", "save"])
    p_sp.add_argument("--path", required=True)
    p_sp.add_argument("--from-manifest", default="")
    p_sp.add_argument("--subtitle-mask", dest="subtitle_mask", action="store_true", default=None)
    p_sp.add_argument("--no-subtitle-mask", dest="subtitle_mask", action="store_false")
    p_sp.add_argument("--subtitle-mask-y", type=float, default=None)
    p_sp.add_argument("--subtitle-mask-height", type=float, default=None)
    p_sp.add_argument("--subtitle-mask-blur", type=int, default=None)
    p_sp.add_argument("--subtitle-mask-all", dest="subtitle_mask_all", action="store_true", default=None)
    p_sp.add_argument("--no-subtitle-mask-all", dest="subtitle_mask_all", action="store_false")
    p_sp.add_argument("--episode", default="")
    p_sp.add_argument("--set", dest="set_kv", action="append", default=[])
    p_sp.add_argument("--compact", action="store_true")
    p_sp.set_defaults(func=cmd_series_profile)

    p_se = sub.add_parser("split-episode")
    p_se.add_argument("--subtitles", required=True)
    p_se.add_argument("--midpoint", default="")
    p_se.add_argument("--cut-points", default="")
    p_se.add_argument("--shards", type=int, default=0)
    p_se.add_argument("--output-dir", required=True)
    p_se.add_argument("--copy", default="")
    p_se.add_argument("--copy-split-line", type=int, default=0)
    p_se.add_argument("--copy-split-lines", default="")
    p_se.add_argument("--scene-cuts", default="")
    p_se.add_argument("--plot-analysis", default="")
    p_se.add_argument("--packaging", default="")
    p_se.add_argument("--read-buffer", type=float, default=45.0)
    p_se.add_argument("--apply-offset", type=str, default=None)
    p_se.add_argument("--apply-scale", type=str, default=None)
    p_se.add_argument("--ignore-offset-check", action="store_true")
    p_se.add_argument("--min-coverage", type=float, default=0.50)
    p_se.add_argument("--compact", action="store_true")
    p_se.set_defaults(func=cmd_split_episode)

    p_sv = sub.add_parser("slice-verify")
    p_sv.add_argument("--script", required=True)
    p_sv.add_argument("--sheets-dir", required=True)
    p_sv.add_argument("--output-dir", required=True)
    p_sv.add_argument("--max-sheets-per-shard", type=int, default=6)
    p_sv.add_argument("--max-workers", type=int, default=6)
    p_sv.add_argument("--soft-max-sheets", type=int, default=8)
    p_sv.add_argument("--clips-per-sheet", type=int, default=6)
    p_sv.add_argument("--allow-partial", action="store_true")
    p_sv.add_argument("--compact", action="store_true")
    p_sv.set_defaults(func=cmd_slice_verify)

    p_av = sub.add_parser("assemble-vf-report")
    p_av.add_argument("--parts", "--inputs", dest="parts", nargs="*", default=[])
    p_av.add_argument("--prev-report", default="")
    p_av.add_argument("--id-map", "--id-remap", dest="id_map", action="append", default=[])
    p_av.add_argument("--recheck", nargs="*", default=[])
    p_av.add_argument("--script", default="")
    p_av.add_argument("--exclude-ranges", default="")
    p_av.add_argument("--output", required=True)
    p_av.add_argument("--compact", action="store_true")
    p_av.set_defaults(func=cmd_assemble_vf_report)

    p_avn = sub.add_parser("assemble-visual-notes")
    p_avn.add_argument("--parts", "--inputs", dest="parts", nargs="+", required=True)
    p_avn.add_argument("--output", required=True)
    p_avn.add_argument("--exclude-ranges", default="")
    p_avn.add_argument("--compact", action="store_true")
    p_avn.set_defaults(func=cmd_assemble_visual_notes)

    p_vcs = sub.add_parser("voice-config-show")
    p_vcs.add_argument("--profile", default="")
    p_vcs.add_argument("--mimo-env", default="")
    p_vcs.add_argument("--compact", action="store_true")
    p_vcs.set_defaults(func=cmd_voice_config_show)

    args = parser.parse_args()
    _COMPACT_MODE = bool(getattr(args, "compact", False))
    try:
        args.func(args)
    except Exception as exc:
        _emit({"status": "error", "message": str(exc)}, exit_code=1)


if __name__ == "__main__":
    main()
