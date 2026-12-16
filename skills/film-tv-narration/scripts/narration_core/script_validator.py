#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Pure-stdlib script validation, shard checking, patch checking, and clip inspection.

Python 3.9+ compatible, zero third-party dependencies, zero `__file__` lookups.
Reconciles all CLI vs worker_tools divergences (D1-D4, D10-D12).
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from .voice_reader import (
    EXPECTED_CPS_AT_1_2X,
    P10_SAFE_CPS_AT_1_2X,
    resolve_validation_cps_pair,
)

P10_FREEZE_RATIO_LIMIT = 1.50
WARN_RATIO_LIMIT = 1.30
OVERLONG_TRIM_RATIO = 1.35
OVERLONG_SOURCE_TRIM_MIN_SEC = 4.0

_SRT_ARROW_RE = re.compile(
    r"(?P<start>\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(?P<end>\d{2}:\d{2}:\d{2}[,.]\d{3})"
)
_TS_RANGE_RE = re.compile(
    r"^(?P<sh>\d{2}):(?P<sm>\d{2}):(?P<ss>\d{2})[,.](?P<sms>\d{3})-"
    r"(?P<eh>\d{2}):(?P<em>\d{2}):(?P<es>\d{2})[,.](?P<ems>\d{3})$"
)
_SCENE_CUT_RE = re.compile(r"\((?P<sec>[0-9]+(?:\.[0-9]+)?)s\)")
_SCENE_CUT_VIDEO_HDR_RE = re.compile(r"^#\s*Scene\s+cuts\s+for\s+video\s+(\d+)\b", re.IGNORECASE)
_SUB_VIDEO_HDR_RE = re.compile(r"^#\s*视频\s*(\d+)(?:\s*[:：]\s*(.+?))?\s*$")
_SUB_FILE_HDR_RE = re.compile(r"^#?\s*字幕文件\s*[:：]")
CAMEO_CREDIT_RE = re.compile(r"(感谢.{0,12}客串|特别出演|友情出演|友情客串|下集预告|本剧纯属虚构)")

_STRICT_HMS_RE = re.compile(r"^(?P<h>\d{1,2}):(?P<m>\d{2}):(?P<s>\d{2}(?:[.,]\d{1,3})?)$")
_STRICT_MS_RE = re.compile(r"^(?P<m>\d{1,3}):(?P<s>\d{2}(?:[.,]\d{1,3})?)$")
_STRICT_SEC_RE = re.compile(r"^\d+(?:\.\d+)?$")
_EXCLUDE_VID_AT_RE = re.compile(r"^(?:v|ep)?([1-9]\d*)$", re.IGNORECASE)
_EXCLUDE_VID_PREFIX_RE = re.compile(r"^(?:v|ep)([1-9]\d*):(.*)$", re.IGNORECASE)

_INTERNAL_STRONG_PAUSE_RE = re.compile(r"(?:…+|—+|[。！？!?])")
_INTERNAL_MEDIUM_PAUSE_RE = re.compile(r"[：；、:;]")
_INTERNAL_SOFT_PAUSE_RE = re.compile(r"[，,]")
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


def read_text_auto_encoding(path: Path) -> str:
    """Read text file handling UTF-8 BOM, UTF-16/32 BOM, GB18030, Big5, and Latin-1."""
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


def ms_to_timestamp(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{milli:03d}"


def parse_time_to_sec(raw: str) -> float:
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


def parse_script_range_ms(raw: str) -> Tuple[int, int]:
    m = _TS_RANGE_RE.match(str(raw or "").strip())
    if not m:
        raise ValueError(f"Invalid timestamp range: {raw}")
    s_ms = (
        (int(m.group("sh")) * 60 + int(m.group("sm"))) * 60 + int(m.group("ss"))
    ) * 1000 + int(m.group("sms"))
    e_ms = (
        (int(m.group("eh")) * 60 + int(m.group("em"))) * 60 + int(m.group("es"))
    ) * 1000 + int(m.group("ems"))
    return s_ms, e_ms


def strict_time_to_ms(raw: str) -> int:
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


def strip_optional_vid_prefix(
    part: str, *, allow_colon_vid: bool = False
) -> Tuple[Optional[int], str]:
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


def parse_exclude_ranges(raw: str) -> List[Tuple[Optional[int], int, int]]:
    """Canonical hard-exclusion range parser."""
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

        s_ms = strict_time_to_ms(s_raw)
        e_ms = strict_time_to_ms(e_raw)
        if e_ms <= s_ms:
            raise ValueError(f"排除区间结束时间必须大于开始时间: {tok}")
        out.append((vid, s_ms, e_ms))
    return out


def parse_per_video_float_map(
    raw: Optional[Any], *, default_scalar: float = 0.0
) -> Tuple[float, Dict[int, float]]:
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


def _int_to_zh_syllables(n: int) -> int:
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
    if len(num_str) == 4 and 1800 <= n <= 2099:
        return 4
    if len(num_str) > 1 and num_str.startswith("0"):
        return len(num_str)
    return _int_to_zh_syllables(n)


def spoken_equivalent_chars(text: str) -> float:
    """Compute spoken-equivalent Chinese character count for TTS duration & pacing estimation."""
    raw = str(text or "").strip()
    if not raw:
        return 0.0

    spoken_units = 0.0
    for m in _SPOKEN_TOKEN_RE.finditer(raw):
        if m.group("pct"):
            num_part = m.group("pct")[:-1]
            spoken_units += 3 + _number_str_to_zh_syllables(num_part)
        elif m.group("year"):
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


def extract_items(raw_data: Any) -> List[Dict[str, Any]]:
    if isinstance(raw_data, list):
        return raw_data
    if isinstance(raw_data, dict):
        if isinstance(raw_data.get("items"), list):
            return raw_data["items"]
        if isinstance(raw_data.get("clips"), list):
            return raw_data["clips"]
    raise ValueError("Script JSON must be a list or an object with 'items'/'clips'")


def renumber_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for new_id, raw_it in enumerate(items, start=1):
        it = dict(raw_it)
        it["_id"] = new_id
        if int(it.get("OST", 0)) == 1:
            it["narration"] = f"播放原片+{new_id}"
        out.append(it)
    return out


def detect_cameo_soft_exclude_ranges(
    subtitle_text: str, pad_ms: int = 2000
) -> List[Dict[str, Any]]:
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
            s_ms = int(round(parse_time_to_sec(mt.group(1)) * 1000))
            e_ms = int(round(parse_time_to_sec(mt.group(2)) * 1000))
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
            merged[-1]["range"] = (
                f"{ms_to_timestamp(merged[-1]['start_ms'])}-{ms_to_timestamp(merged[-1]['end_ms'])}"
            )
            if txt not in merged[-1]["matched_text"]:
                merged[-1]["matched_text"] += f" / {txt}"
        else:
            merged.append(
                {
                    "video_id": vid,
                    "start_ms": s_ms,
                    "end_ms": e_ms,
                    "start_sec": round(s_ms / 1000.0, 2),
                    "end_sec": round(e_ms / 1000.0, 2),
                    "range": f"{ms_to_timestamp(s_ms)}-{ms_to_timestamp(e_ms)}",
                    "matched_text": txt[:80],
                }
            )
    return merged


def parse_id_list_spec(raw: Any) -> List[int]:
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


def load_scene_cut_entries(sc_path: Path) -> Dict[int, List[Tuple[float, str]]]:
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
    for raw_line in read_text_auto_encoding(sc_path).splitlines():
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
        sec = float(m.group("sec")) if m else parse_time_to_sec(line.split()[0])
        by_vid.setdefault(cur_vid, []).append((sec, line))
    return by_vid


def parse_write_range_spec(raw: str) -> Tuple[Optional[int], int, Optional[int], Optional[int]]:
    """Parse single-episode or cross-episode write_range into (start_vid, start_ms, end_vid, end_ms)."""
    text = str(raw or "").strip()
    if "-" not in text:
        raise ValueError(f"Invalid write-range (expected start-end): {raw}")
    start_raw, end_raw = (p.strip() for p in text.split("-", 1))
    if not start_raw:
        raise ValueError(f"Invalid write-range (empty start): {raw}")
    s_allow_colon = start_raw.count(":") >= 3
    start_vid, start_time = strip_optional_vid_prefix(start_raw, allow_colon_vid=s_allow_colon)
    s_ms = strict_time_to_ms(start_time)

    end_tok = end_raw.strip()
    if not end_tok or end_tok.upper() in {"END", "INF"}:
        return start_vid, s_ms, None, None
    m_vend = re.match(r"^[vV]?(\d+)[:@](?:END|INF)$", end_tok, re.IGNORECASE)
    if m_vend:
        e_vid = int(m_vend.group(1))
        if e_vid < 1 or (start_vid is not None and e_vid < start_vid):
            raise ValueError(f"Invalid write-range end video_id: {raw}")
        return start_vid, s_ms, e_vid, None

    e_allow_colon = end_tok.count(":") >= 3
    end_vid, end_time = strip_optional_vid_prefix(end_tok, allow_colon_vid=e_allow_colon)
    e_ms = strict_time_to_ms(end_time)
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


def parse_ost_ratio_target(raw_str: Optional[str], fallback: float = 30.0) -> float:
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


def validate_script_stdlib(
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
    video_durations_ms: Optional[Dict[int, int]] = None,
) -> Dict[str, Any]:
    """Validate script JSON items using pure stdlib rules."""
    eff_expected_cps, eff_p10_cps = resolve_validation_cps_pair(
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
    ex_ranges = parse_exclude_ranges(exclude_ranges_raw)

    cameo_ranges: List[Dict[str, Any]] = []
    sub_video_ids: Set[int] = set()
    sub_bounds_by_vid: Dict[int, Tuple[int, int]] = {}
    if subtitles_path and Path(subtitles_path).expanduser().exists():
        sub_txt = read_text_auto_encoding(Path(subtitles_path).expanduser())
        cameo_ranges = detect_cameo_soft_exclude_ranges(sub_txt)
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
                cs_ms = int(round(parse_time_to_sec(mt.group("start")) * 1000))
                ce_ms = int(round(parse_time_to_sec(mt.group("end")) * 1000))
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
            s_ms, e_ms = parse_script_range_ms(it.get("timestamp", ""))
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
                warnings.append(
                    f"CAMEO_CREDIT_OVERLAP: _id={cid} ({it.get('timestamp', '')}) overlaps {cr['range']} ({cr['matched_text']})"
                )
        probed_dur_ms = int((video_durations_ms or {}).get(vid, 0) or 0)
        if probed_dur_ms > 0:
            if e_ms > probed_dur_ms + 500:
                errors.append(
                    f"_id={cid} (video_id={vid}): ends at {e_ms / 1000.0:.2f}s which exceeds video duration {probed_dur_ms / 1000.0:.2f}s."
                )
        elif vid in sub_bounds_by_vid:
            sub_min_s, sub_max_e = sub_bounds_by_vid[vid]
            if s_ms > sub_max_e + 5000 or e_ms < max(0, sub_min_s - 5000):
                errors.append(
                    f"_id={cid}: timestamp {it.get('timestamp', '')} outside video_id={vid} subtitle bounds "
                    f"({ms_to_timestamp(sub_min_s)}-{ms_to_timestamp(sub_max_e)})"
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
            spoken_chars = spoken_equivalent_chars(nar)
            est_tts_s = spoken_chars / max(0.1, eff_expected_cps)
            p10_tts_s = spoken_chars / max(0.1, eff_p10_cps)
            eff_ost0_s += min(dur_s, est_tts_s)
            est_ratio = est_tts_s / max(0.01, dur_s)
            p10_ratio = p10_tts_s / max(0.01, dur_s)
            max_chars = max(2, int(dur_s * eff_p10_cps * P10_FREEZE_RATIO_LIMIT))
            warn_chars = max(2, int(dur_s * eff_expected_cps * WARN_RATIO_LIMIT))
            if chars > 45:
                warnings.append(
                    f"_id={cid}: narration length {chars} > 45 chars (consider splitting for tighter pacing)"
                )
            if p10_ratio > P10_FREEZE_RATIO_LIMIT and spoken_chars > max_chars:
                errors.append(
                    f"_id={cid}: slow-tail freeze risk ({spoken_chars:.1f} spoken chars / {chars} raw > p10 limit {max_chars} for {dur_s:.2f}s; "
                    f"mean={est_ratio:.2f}x@{eff_expected_cps}, p10={p10_ratio:.2f}x@{eff_p10_cps} > {P10_FREEZE_RATIO_LIMIT:.2f}x)"
                )
            elif spoken_chars > warn_chars:
                warnings.append(
                    f"_id={cid}: tight pacing ({spoken_chars:.1f} spoken chars / {dur_s:.2f}s, mean={est_ratio:.2f}x, p10={p10_ratio:.2f}x)"
                )
            if (
                est_tts_s > 0.01
                and dur_s > OVERLONG_SOURCE_TRIM_MIN_SEC
                and (dur_s / est_tts_s) > OVERLONG_TRIM_RATIO
            ):
                warnings.append(
                    f"OVERLONG_SOURCE_TRIM: _id={cid} window too long ({dur_s:.1f}s vs est TTS {est_tts_s:.1f}s, "
                    f"src/tts={dur_s / est_tts_s:.2f}x > {OVERLONG_TRIM_RATIO:.2f}x); tighten window to avoid heavy_trim"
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
        copy_audit = {
            "copy_path": str(cp),
            "copy_norm_chars": len(c_norm),
            "script_norm_chars": len(s_norm),
            "exact_match": exact,
            "coverage_ratio": cov,
        }
        if strict_copy and not exact:
            errors.append(
                f"Copy exact_match failed: script={len(s_norm)} vs copy={len(c_norm)} normalized chars (coverage={cov:.2%})"
            )
        elif not strict_copy and not exact:
            warnings.append(
                f"Copy mismatch: script={len(s_norm)} vs copy={len(c_norm)} normalized chars"
            )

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


def extract_patch_entries(raw_patch: Any) -> List[Dict[str, Any]]:
    if isinstance(raw_patch, list):
        return [p for p in raw_patch if isinstance(p, dict)]
    if isinstance(raw_patch, dict):
        for key in ("patches", "updates", "items", "clips"):
            if isinstance(raw_patch.get(key), list):
                return [p for p in raw_patch[key] if isinstance(p, dict)]
        if "_id" in raw_patch or "target_id" in raw_patch or "clip_id" in raw_patch:
            return [raw_patch]
    raise ValueError(
        "Patch JSON must be a list of patch objects or an object with 'patches'/'updates'/'items'/'clips'"
    )


def cmd_check_shard(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        emit_fn({"status": "error", "message": f"Script file not found: {args.script}"}, 1)
        return
    items = extract_items(json.loads(script_path.read_text(encoding="utf-8")))
    sub_arg = getattr(args, "subtitles", "") or ""
    sub_path_str = ""
    sub_blocks_count: Optional[int] = None
    if sub_arg:
        sub_p = Path(sub_arg).expanduser().resolve()
        if not sub_p.exists():
            emit_fn({"status": "error", "message": f"Subtitles file not found: {sub_arg}"}, 1)
            return
        sub_txt = read_text_auto_encoding(sub_p)
        sub_path_str = str(sub_p)
        sub_blocks_count = len(_SRT_ARROW_RE.findall(sub_txt))

    write_range_arg = (getattr(args, "write_range", "") or "").strip()
    wr_start_vid: Optional[int] = None
    wr_start_ms = 0
    wr_end_vid: Optional[int] = None
    wr_end_ms: Optional[int] = None
    if write_range_arg:
        wr_start_vid, wr_start_ms, wr_end_vid, wr_end_ms = parse_write_range_spec(write_range_arg)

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

    res = validate_script_stdlib(
        items,
        subtitles_path=sub_path_str,
        copy_path=getattr(args, "copy", "") or "",
        strict_copy=False,
        exclude_ranges_raw=getattr(args, "exclude_ranges", "") or "",
        voice_rate=float(getattr(args, "voice_rate", 0.0) or 0.0),
        expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
        p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
        require_opening_ost0=is_first_shard,
        search_dirs=search_dirs,
    )
    if getattr(args, "copy", "") and res.get("copy_audit") and not res["copy_audit"]["exact_match"]:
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
                continue
            try:
                s_ms, e_ms = parse_script_range_ms(it.get("timestamp", ""))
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
                    under_ms = (
                        max(0, (wr_start_ms - tol_ms) - s_ms) if clip_vid == eff_start_vid else 0
                    )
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
                wr_violations.append(
                    {
                        "_id": cid,
                        "video_id": clip_vid,
                        "severity": "error",
                        "outside_sec": round(outside_ms / 1000.0, 2),
                        "timestamp": it.get("timestamp", ""),
                    }
                )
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
        target_pct = parse_ost_ratio_target(args.ost_ratio, fallback=target_pct)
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
    emit_fn({"status": "ok", **res}, 0 if res.get("valid", False) else 1)


def cmd_validate_script(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        emit_fn({"status": "error", "message": f"Script file not found: {args.script}"}, 1)
        return
    items = extract_items(json.loads(script_path.read_text(encoding="utf-8")))
    if getattr(args, "json_only", False):
        is_valid = isinstance(items, list) and len(items) > 0
        emit_fn(
            {
                "status": "ok",
                "json_only": True,
                "no_probe": True,
                "valid": is_valid,
                "item_count": len(items),
                "errors": [] if is_valid else ["Script items must be a non-empty list"],
                "warnings": [],
            },
            0 if is_valid else 1,
        )
        return
    eff_strict_copy = bool(getattr(args, "strict_copy", True))
    if getattr(args, "no_strict_copy", False):
        eff_strict_copy = False
    search_dirs = [script_path.parent, script_path.parent.parent]
    res = validate_script_stdlib(
        items,
        subtitles_path=getattr(args, "subtitles", "") or "",
        copy_path=getattr(args, "narration_copy", "") or "",
        strict_copy=eff_strict_copy,
        exclude_ranges_raw=getattr(args, "exclude_ranges", "") or "",
        voice_rate=float(getattr(args, "voice_rate", 0.0) or 0.0),
        expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
        p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
        output_path=getattr(args, "output", "") or "",
        series_profile=getattr(args, "series_profile", "") or "",
        search_dirs=search_dirs,
    )
    emit_fn({"status": "ok", "no_probe": True, **res}, 0 if res.get("valid", False) else 1)


def cmd_merge_scripts(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    merged: List[Dict[str, Any]] = []
    input_counts: List[Dict[str, Any]] = []
    for inp in args.inputs:
        p = Path(inp).expanduser().resolve()
        if not p.exists():
            emit_fn({"status": "error", "message": f"Input script not found: {inp}"}, 1)
            return
        part_items = extract_items(json.loads(p.read_text(encoding="utf-8")))
        merged.extend(part_items)
        input_counts.append({"path": str(p), "count": len(part_items)})

    renumbered = renumber_items(merged)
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
    exit_code = 0
    if not json_only and (
        getattr(args, "subtitles", "")
        or getattr(args, "narration_copy", "")
        or getattr(args, "validated_output", "")
    ):
        eff_strict_copy = bool(getattr(args, "strict_copy", True))
        if getattr(args, "no_strict_copy", False):
            eff_strict_copy = False
        search_dirs = [out_path.parent, out_path.parent.parent]
        val_res = validate_script_stdlib(
            renumbered,
            subtitles_path=getattr(args, "subtitles", "") or "",
            copy_path=getattr(args, "narration_copy", "") or "",
            strict_copy=eff_strict_copy,
            exclude_ranges_raw=getattr(args, "exclude_ranges", "") or "",
            voice_rate=float(getattr(args, "voice_rate", 0.0) or 0.0),
            expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
            p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
            output_path=getattr(args, "validated_output", "") or "",
            series_profile=getattr(args, "series_profile", "") or "",
            search_dirs=search_dirs,
        )
        payload["validation"] = val_res
        if not val_res.get("valid", False):
            exit_code = 1
    emit_fn(payload, exit_code)


def cmd_query_cuts(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    lo = parse_time_to_sec(args.start)
    hi = parse_time_to_sec(args.end) if args.end else float("inf")
    raw_vid = getattr(args, "video_id", None)
    req_vid = int(raw_vid) if raw_vid is not None else 0
    sc_path = Path(args.scene_cuts).expanduser().resolve()
    if not sc_path.exists():
        emit_fn({"status": "error", "message": f"Scene cuts file not found: {args.scene_cuts}"}, 1)
        return
    by_vid = load_scene_cut_entries(sc_path)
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
    emit_fn(payload, 0)


def cmd_check_patch(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    """Validate a Stage 4C patch JSON against a script JSON (unified D1-D4 parity)."""
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        emit_fn({"status": "error", "message": f"Script file not found: {args.script}"}, 1)
        return
    patch_path = Path(args.patch).expanduser().resolve()
    if not patch_path.exists():
        emit_fn({"status": "error", "message": f"Patch file not found: {args.patch}"}, 1)
        return

    orig_items = extract_items(json.loads(script_path.read_text(encoding="utf-8")))
    patch_entries = extract_patch_entries(json.loads(patch_path.read_text(encoding="utf-8")))
    ex_ranges = parse_exclude_ranges(getattr(args, "exclude_ranges", "") or "")
    search_dirs = [script_path.parent, script_path.parent.parent, patch_path.parent]
    eff_expected_cps, eff_p10_cps = resolve_validation_cps_pair(
        float(getattr(args, "voice_rate", 0.0) or 0.0),
        expected_cps=float(getattr(args, "expected_cps", 0.0) or 0.0),
        p10_safe_cps=float(getattr(args, "p10_safe_cps", 0.0) or 0.0),
        series_profile=getattr(args, "series_profile", "") or "",
        search_dirs=search_dirs,
    )

    working: List[Dict[str, Any]] = [dict(it) for it in orig_items]
    id_to_pos: Dict[int, int] = {
        int(it.get("_id", idx)): idx - 1 for idx, it in enumerate(working, start=1)
    }
    errors: List[str] = []
    warnings: List[str] = []
    checked_ids: List[int] = []
    deleted_ids: Set[int] = set()
    replacements: Dict[int, List[Dict[str, Any]]] = {}

    seen_patch_ids: Set[int] = set()
    duplicate_patch_ids: List[int] = []
    for p_idx, patch in enumerate(patch_entries, start=1):
        raw_cid = (
            patch.get("_id")
            if patch.get("_id") is not None
            else (patch.get("target_id") if patch.get("target_id") is not None else patch.get("clip_id"))
        )
        try:
            cid = int(raw_cid)
        except (TypeError, ValueError):
            errors.append(f"patch #{p_idx}: missing or invalid _id")
            continue
        if cid in seen_patch_ids:
            if cid not in duplicate_patch_ids:
                duplicate_patch_ids.append(cid)
            errors.append(
                f"DUPLICATE_PATCH_ID: _id={cid} appears multiple times in patch file"
            )
            continue
        seen_patch_ids.add(cid)
        if cid not in checked_ids:
            checked_ids.append(cid)
        if cid not in id_to_pos:
            errors.append(f"UNKNOWN_PATCH_ID: patch #{p_idx} target _id={cid} not found in script")
            continue
        action = str(patch.get("action") or patch.get("op") or "update").strip().lower()
        if bool(patch.get("delete")) or action in {"delete", "remove"}:
            deleted_ids.add(cid)
            continue
        raw_repl = None
        if "replace_with" in patch and patch.get("replace_with") is not None:
            raw_repl = patch.get("replace_with")
        elif action in {"split", "replace"} and isinstance(
            patch.get("clips") or patch.get("items"), list
        ):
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
                # D1: punctuation-normalized narration preservation (matches validate-script)
                orig_nar = re.sub(r"[^\w\u4e00-\u9fff]", "", str(base.get("narration") or ""))
                repl_nar_parts: List[str] = []
                for fc in filled:
                    try:
                        fc_ost = int(fc.get("OST", 0) or 0)
                    except (TypeError, ValueError):
                        fc_ost = 0
                    if fc_ost == 0:
                        repl_nar_parts.append(str(fc.get("narration") or ""))
                repl_nar = re.sub(r"[^\w\u4e00-\u9fff]", "", "".join(repl_nar_parts))
                if orig_nar != repl_nar:
                    errors.append(
                        f"_id={cid}: replace_with narration mismatch (orig={len(orig_nar)} vs replacement={len(repl_nar)} normalized chars); must preserve 100% narration text"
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
    ost1_run_ids: List[int] = []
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

        # D3: Scoped OST=1 sequence checks (only flag when a patched clip participates)
        if ost == 1:
            ost1_run_ids.append(cid)
            if len(ost1_run_ids) >= 3 and any(rid in checked_set for rid in ost1_run_ids):
                errors.append(f"_id={cid}: 3+ consecutive OST=1 (run={ost1_run_ids})")
            if (
                prev_ost == 1
                and prev_vid is not None
                and vid != prev_vid
                and (cid in checked_set or (prev_cid is not None and prev_cid in checked_set))
            ):
                errors.append(
                    f"_id={cid}: cross-video consecutive OST=1 (video_id={prev_vid} _id={prev_cid} -> video_id={vid} _id={cid})"
                )
        else:
            ost1_run_ids = []
        prev_ost = ost
        prev_vid = vid
        prev_cid = cid

        try:
            s_ms, e_ms = parse_script_range_ms(it.get("timestamp", ""))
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
            spoken_chars = spoken_equivalent_chars(nar)
            est_tts_s = spoken_chars / max(0.1, eff_expected_cps)
            p10_tts_s = spoken_chars / max(0.1, eff_p10_cps)
            est_ratio = est_tts_s / max(0.01, dur_s)
            p10_ratio = p10_tts_s / max(0.01, dur_s)
            max_chars = max(2, int(dur_s * eff_p10_cps * P10_FREEZE_RATIO_LIMIT))
            warn_chars = max(2, int(dur_s * eff_expected_cps * WARN_RATIO_LIMIT))
            if p10_ratio > P10_FREEZE_RATIO_LIMIT and spoken_chars > max_chars:
                errors.append(
                    f"_id={cid}: slow-tail freeze risk ({spoken_chars:.1f} spoken chars > p10 limit {max_chars} for {dur_s:.2f}s; "
                    f"mean={est_ratio:.2f}x@{eff_expected_cps}, p10={p10_ratio:.2f}x@{eff_p10_cps})"
                )
            elif spoken_chars > warn_chars:
                warnings.append(f"_id={cid}: tight pacing ({spoken_chars:.1f} spoken chars / {dur_s:.2f}s)")
            if (
                est_tts_s > 0.01
                and dur_s > OVERLONG_SOURCE_TRIM_MIN_SEC
                and (dur_s / est_tts_s) > OVERLONG_TRIM_RATIO
            ):
                warnings.append(
                    f"OVERLONG_SOURCE_TRIM: _id={cid} window too long ({dur_s:.1f}s vs est TTS {est_tts_s:.1f}s)"
                )

    is_valid = len(errors) == 0
    out_payload: Dict[str, Any] = {
        "status": "ok",
        "valid": is_valid,
        "errors": errors,
        "warnings": warnings,
        "patch_count": len(patch_entries),
        "checked_ids": checked_ids,
        "expected_cps": eff_expected_cps,
        "p10_safe_cps": eff_p10_cps,
    }
    if duplicate_patch_ids:
        out_payload["duplicate_patch_ids"] = duplicate_patch_ids
    emit_fn(out_payload, 0 if is_valid else 1)


def cmd_inspect_clips(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    script_path = Path(args.script).expanduser().resolve()
    if not script_path.exists():
        emit_fn({"status": "error", "message": f"Script file not found: {args.script}"}, 1)
        return
    items = extract_items(json.loads(script_path.read_text(encoding="utf-8")))
    req_ids = parse_id_list_spec(args.ids)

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
    if bool(getattr(args, "compact", False)):
        clips = [
            {
                "_id": c.get("_id"),
                "video_id": c.get("video_id", 1),
                "OST": c.get("OST", 0),
                "timestamp": c.get("timestamp", ""),
                "narration": c.get("narration", ""),
            }
            for c in clips
        ]
    emit_fn(
        {
            "status": "ok",
            "count": len(clips),
            "clips": clips,
            "missing_ids": missing_ids,
        },
        0,
    )


def cmd_slice_ids(
    args: argparse.Namespace,
    emit_fn: Callable[[Dict[str, Any], int], None],
) -> None:
    items = extract_items(json.loads(Path(args.script).expanduser().read_text(encoding="utf-8")))
    wanted = set(parse_id_list_spec(args.ids))
    subset = [it for it in items if int(it.get("_id", 0)) in wanted]
    payload = {"clip_ids": [int(it.get("_id", 0)) for it in subset], "items": subset}
    if getattr(args, "output", ""):
        out_p = Path(args.output).expanduser().resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    emit_fn(
        {
            "status": "ok",
            "count": len(subset),
            "clip_ids": payload["clip_ids"],
            "output": getattr(args, "output", "") or "",
        },
        0,
    )
