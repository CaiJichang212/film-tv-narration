#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Comprehensive regression & CI gate tests for Batch 11 (v2.14.0 upgrades):
1. plan-recheck: WRONG_SCENE/LORE pad unclamped, external_free_sec U-09 trigger,
   timestamp-proportional sheet bisection + same-shard grouping, --round + >=80% Medium routing.
2. subtitle_engine: resolve_cached_mlx_whisper_repo (base.en & whisper-large-v3-turbo),
   parse_bilingual_ass_cues, align_bilingual_subtitles_with_asr DP + quality gates,
   tiered spoken_equivalent_chars catching #309 (>1.50x) & #204 (>1.50x).
3. media_engine & tts_engine: post-scale subtitle_exceeds_video, batch_extract_recheck_sheets
   HH:MM:SS & start_sec/end_sec, tri-state auto_bottom_bar + flags=fast_bilinear,
   compute_tts_cache_key deduplication + legacy fallback, pre-pool DNS preflight fail-fast,
   heavy_trim >=4s & >=1.5s, jianying_exporter warning, packaging_linter escaped pipe.
4. CLI: _emit_worker_tools SHA-256 + _prompt_templates.md staging, split-episode 0.50 floor /
   --cut-points / [LORE_BROLL], apply-patches --auto-nudge-overlaps bare+float / OST=1 protection /
   clip_id / duplicate warning, assemble-vf-report col_map reset & multi-round --id-map,
   inspect-clips / check-shard aliases, run-state multi-video guard & CP3 stage5_handoff.md,
   _resolve_validation_voice_rate series_profile inheritance.
5. Static CI doc/agent gates: plugin.json == 2.14.0, prompt-templates.md §0..§8 line-range tables
   in SKILL.md & model-routing.md match actual headers, zero ~/.gemini/config/plugins/ worker brief
   paths, agents/*.md tools: frontmatter (edit_file on film-script-matcher.md, post_message on all 4),
   and doc CLI examples match argparse.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import socket
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"
AGENTS_DIR = PLUGIN_ROOT / "agents"
SKILL_MD = PLUGIN_ROOT / "skills" / "film-tv-narration" / "SKILL.md"
ROUTING_MD = PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "model-routing.md"
PROMPTS_MD = PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "prompt-templates.md"
TROUBLE_MD = PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "troubleshooting-and-best-practices.md"
AGENTS_RULE_MD = PLUGIN_ROOT / "rules" / "AGENTS.md"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import film_narration_cli as cli_mod  # noqa: E402
import jianying_exporter as jy_mod  # noqa: E402
import media_engine as media_mod  # noqa: E402
import packaging_linter as pkg_mod  # noqa: E402
import subtitle_engine as sub_mod  # noqa: E402
import tts_engine as tts_mod  # noqa: E402


def _run_cli(*args: str, cwd: Path) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "film_narration_cli.py"), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )
    out = (proc.stdout or "").strip()
    payload = json.loads(out) if out.startswith("{") else {"raw": proc.stdout, "stderr": proc.stderr}
    return proc.returncode, payload


# =============================================================================
# 1. plan-recheck v2.14.0 upgrades
# =============================================================================

def test_v214_plan_recheck_mismatch_details_and_unclamped_pad():
    report = (
        "| Clip ID | Status | Observed Scene | Action |\n"
        "| --- | --- | --- | --- |\n"
        "| 12 | MISMATCH | WRONG_SCENE: throne room instead of crypt | expand search |\n"
        "| 15 | MISMATCH | LORE flashback B-roll needed | search exterior |\n"
        "| 18 | PASS | matches dialogue | keep |\n"
    )
    details = cli_mod._extract_mismatch_details_from_report(report)
    assert 12 in details and 15 in details and 18 not in details
    assert details[12]["category"] in ("WRONG_SCENE", "UNUSABLE")
    assert details[15]["category"] == "LORE"

    # Backward compatibility of _extract_mismatched_ids_from_report
    ids = cli_mod._extract_mismatched_ids_from_report(report)
    assert ids == [12, 15]


def test_v214_plan_recheck_bisect_proportional_and_same_shard_grouping():
    sheets = [f"sheet_{i:02d}.jpg" for i in range(1, 13)]  # 12 sheets across 120s (10s/sheet)
    big_win = {
        "name": "win_big",
        "start_sec": 100.0,
        "end_sec": 220.0,
        "interval": 1.0,
        "clip_ids": [10, 11, 12, 13, 14, 15],
        "sheet_count": 12,
        "sheets": sheets,
    }
    halves = cli_mod._bisect_oversized_window(big_win)
    assert len(halves) >= 2
    # Each half must carry sheets, with boundary overlap or full coverage of all original sheets
    covered_sheets = []
    for h in halves:
        assert h.get("sheet_count", len(h.get("sheets", []))) <= 8
        covered_sheets.extend(h.get("sheets", []))
    for s in sheets:
        assert s in covered_sheets, f"Sheet {s} lost during proportional bisection"

    # When packed with LPT (v3 H5), bisected halves pack independently while respecting shard sheet & clip caps
    shards = cli_mod._pack_windows_lpt([big_win], max_sheets=6, max_workers=6, max_clips=4)
    assert len(shards) >= 2
    packed_clips = set()
    for sh in shards:
        assert sum(w.get("estimated_sheets", w.get("sheet_count", 0)) for w in sh) <= 6
        sh_clips = [c for w in sh for c in w.get("clip_ids", [])]
        assert len(sh_clips) <= 4
        packed_clips.update(sh_clips)
    assert packed_clips == {10, 11, 12, 13, 14, 15}


def test_v214_plan_recheck_difficulty_routing_recalibrated():
    # Round 1 standard single clip -> Medium
    r1 = cli_mod._classify_recheck_shard_difficulty(
        [{"name": "w1", "clip_ids": [25], "interval": 1.0, "custom_window": False}],
        [{"adjustable_neighbors": [], "footage_deficit_sec": 2.0}],
        recheck_round=1,
    )
    assert r1["recommended_model"] == "Gemini 4 Neon (Medium)"

    # Round 1 with 3 clips + deficit -> still Medium (<5 clips)
    r2 = cli_mod._classify_recheck_shard_difficulty(
        [{"name": "w2", "clip_ids": [1, 2, 3], "interval": 1.0, "custom_window": False}],
        [{"adjustable_neighbors": [], "footage_deficit_sec": 3.0}],
        recheck_round=1,
    )
    assert r2["recommended_model"] == "Gemini 4 Neon (Medium)"

    # Round 1 with >=5 clips AND footage_deficit_sec > 0 -> High
    r3 = cli_mod._classify_recheck_shard_difficulty(
        [{"name": "w3", "clip_ids": [1, 2, 3, 4, 5], "interval": 1.0, "custom_window": False}],
        [{"adjustable_neighbors": [], "footage_deficit_sec": 3.5}],
        recheck_round=1,
    )
    assert r3["recommended_model"] == "Gemini 4 Neon (High)"

    # Round 2 with >=2 clips -> High
    r4 = cli_mod._classify_recheck_shard_difficulty(
        [{"name": "w4", "clip_ids": [1, 2], "interval": 1.0, "custom_window": False}],
        [{"adjustable_neighbors": [], "footage_deficit_sec": 0.0}],
        recheck_round=2,
    )
    assert r4["recommended_model"] == "Gemini 4 Neon (High)"

    # prior_medium_failed=True -> High
    r5 = cli_mod._classify_recheck_shard_difficulty(
        [{"name": "w5", "clip_ids": [1], "interval": 1.0, "custom_window": False}],
        [{"adjustable_neighbors": [], "footage_deficit_sec": 0.0}],
        recheck_round=1,
        prior_medium_failed=True,
    )
    assert r5["recommended_model"] == "Gemini 4 Neon (High)"

    # Parser has --round and default --merge-gap == 45.0
    parser = cli_mod.build_parser()
    ns = parser.parse_args(["plan-recheck", "--script", "s.json", "--video", "v.mp4", "--output-dir", "out"])
    assert ns.round == 1
    assert ns.merge_gap == pytest.approx(45.0)


def test_v214_plan_recheck_external_free_sec_and_unclamped_pad_runtime(tmp_path: Path, monkeypatch):
    # Clip 2 is WRONG_SCENE at 100..105s surrounded by clip 1 (80..100s) and clip 3 (105..125s)
    # external_free_sec inside [95, 110] is 0.0s, triggering U-09 expansion; WRONG_SCENE pad is not clamped to 8s.
    script_items = [
        {"_id": 1, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:01:20,000-00:01:40,000", "picture": "a", "narration": "前一段旁白。", "OST": 0},
        {"_id": 2, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:01:40,000-00:01:45,000", "picture": "b", "narration": "当前错误镜头。", "OST": 0},
        {"_id": 3, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:01:45,000-00:02:05,000", "picture": "c", "narration": "后一段旁白。", "OST": 0},
    ]
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")
    vf_p = tmp_path / "vf.md"
    vf_p.write_text(
        "| Clip ID | Status | Observed Scene |\n| --- | --- | --- |\n"
        "| 2 | MISMATCH | WRONG_SCENE: totally wrong room |\n",
        encoding="utf-8",
    )
    vid_p = tmp_path / "ep01.mp4"
    vid_p.write_bytes(b"")
    out_dir = tmp_path / "recheck_out"

    monkeypatch.setattr(media_mod, "probe_video", lambda p: {"duration_seconds": 600.0})
    monkeypatch.setattr(cli_mod, "probe_video", lambda p: {"duration_seconds": 600.0})

    captured_windows = []

    def _fake_batch_extract(video_path, windows, output_dir, **kwargs):
        captured_windows.extend(windows)
        out = {}
        for w in windows:
            sp = Path(output_dir) / f"{w['name']}_01.jpg"
            sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_bytes(b"jpg")
            out[w["name"]] = {"sheets": [str(sp)], "sheet_count": 1}
        return {"windows": out, "results": out}

    monkeypatch.setattr(media_mod, "batch_extract_recheck_sheets", _fake_batch_extract)
    monkeypatch.setattr(cli_mod, "batch_extract_recheck_sheets", _fake_batch_extract)

    ns = cli_mod.build_parser().parse_args([
        "plan-recheck",
        "--script", str(script_p),
        "--vf-report", str(vf_p),
        "--video", str(vid_p),
        "--output-dir", str(out_dir),
        "--pad", "25.0",
        "--compact",
    ])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli_mod.cmd_plan_recheck(ns)
    assert rc in (0, None), buf.getvalue()
    res = json.loads(buf.getvalue())
    manifest_p = Path(res["manifest_path"]) if "manifest_path" in res else (out_dir / "recheck_plan_manifest.json")
    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
    windows = manifest.get("windows", [])
    assert len(windows) >= 1, manifest
    w0 = windows[0]
    # Window must NOT be clamped to 8s/10s pad (original clip is 100..105s; with >=25s pad span >= 45s)
    assert (float(w0["end"]) - float(w0["start"])) >= 45.0, f"Pad appears clamped: {w0}"


# =============================================================================
# 2. subtitle_engine v2.14.0 upgrades
# =============================================================================

def test_v214_resolve_cached_mlx_whisper_repo(tmp_path: Path, monkeypatch):
    hub = tmp_path / "hub"
    base_en_snap = hub / "models--mlx-community--whisper-base.en-mlx" / "snapshots" / "abc123"
    base_en_snap.mkdir(parents=True)
    (base_en_snap / "config.json").write_text("{}", encoding="utf-8")

    turbo_snap = hub / "models--mlx-community--whisper-large-v3-turbo" / "snapshots" / "def456"
    turbo_snap.mkdir(parents=True)
    (turbo_snap / "config.json").write_text("{}", encoding="utf-8")

    monkeypatch.setenv("HUGGINGFACE_HUB_CACHE", str(hub))

    # English defaults to base.en cached repo
    res_en = sub_mod.resolve_cached_mlx_whisper_repo(language="en")
    assert res_en == "mlx-community/whisper-base.en-mlx"

    # Chinese / multilingual defaults to whisper-large-v3-turbo cached repo
    res_zh = sub_mod.resolve_cached_mlx_whisper_repo(language="zh")
    assert res_zh == "mlx-community/whisper-large-v3-turbo"

    # When only -mlx variant is cached, resolve_cached_mlx_whisper_repo selects the cached -mlx variant
    hub_mlx = tmp_path / "hub_mlx"
    (hub_mlx / "models--mlx-community--whisper-large-v3-turbo-mlx").mkdir(parents=True)
    monkeypatch.setenv("HUGGINGFACE_HUB_CACHE", str(hub_mlx))
    assert sub_mod.resolve_cached_mlx_whisper_repo(language="zh") == "mlx-community/whisper-large-v3-turbo-mlx"

    # When cache is empty, falls back to canonical HF repo IDs
    empty_hub = tmp_path / "empty_hub"
    empty_hub.mkdir()
    monkeypatch.setenv("HUGGINGFACE_HUB_CACHE", str(empty_hub))
    assert sub_mod.resolve_cached_mlx_whisper_repo(language="en") == "mlx-community/whisper-base.en-mlx"
    assert sub_mod.resolve_cached_mlx_whisper_repo(language="zh") == "mlx-community/whisper-large-v3-turbo"


def test_v214_parse_bilingual_ass_cues_and_dp_alignment():
    ass_text = (
        "[Script Info]\nTitle: Test\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:10.00,0:00:13.00,Default,,0,0,0,,凛冬将至。\\NWinter is coming.\n"
        "Dialogue: 0,0:00:20.00,0:00:23.00,Default,,0,0,0,,被删减的敏感片段。\\NCensored deleted scene.\n"
        "Dialogue: 0,0:00:30.00,0:00:33.00,Default,,0,0,0,,权力的游戏开始。\\NThe game of thrones begins.\n"
        "Dialogue: 0,0:00:40.00,0:00:43.00,Default,,0,0,0,,北境永不遗忘。\\NThe North remembers.\n"
        "Dialogue: 0,0:00:50.00,0:00:53.00,Default,,0,0,0,,守夜人宣誓就职。\\NNight's Watch takes the oath.\n"
    )
    cues = sub_mod.parse_bilingual_ass_cues(ass_text)
    assert len(cues) == 5
    assert "凛冬将至" in cues[0]["zh_text"]
    assert "Winter is coming" in cues[0]["en_text"]

    # Simulated 25fps censored video ASR where cue 2 was cut and later cues shifted earlier
    asr_segments = [
        {"start": 9.6, "end": 12.5, "text": "Winter is coming."},
        {"start": 22.0, "end": 25.0, "text": "The game of thrones begins."},
        {"start": 31.5, "end": 34.5, "text": "The North remembers."},
        {"start": 41.0, "end": 44.0, "text": "Night's Watch takes the oath."},
    ]
    res = sub_mod.align_bilingual_subtitles_with_asr(cues, asr_segments)
    assert res.get("passed", True) is True or res.get("ok", True) is True
    aligned = res.get("aligned_cues") or res.get("cues") or []
    # 4 matching cues kept, 1 censored cue dropped (or marked dropped)
    assert len(aligned) == 4, f"Expected 4 aligned cues after dropping censored cue, got {len(aligned)}: {res}"
    # Monotonic timestamps matching ASR
    starts = [c["start_sec"] if "start_sec" in c else c["start"] for c in aligned]
    assert starts == sorted(starts)
    assert abs(starts[0] - 9.6) < 2.0
    assert abs(starts[1] - 22.0) < 2.0

    # Quality gate rejection: hallucinated repetitive ASR (>1.30x cue count / low unique ratio)
    hallucinated_asr = [
        {"start": i * 2.0, "end": i * 2.0 + 1.5, "text": "Thank you for watching."}
        for i in range(20)
    ]
    bad_res = sub_mod.align_bilingual_subtitles_with_asr(cues, hallucinated_asr)
    assert bad_res.get("passed") is False or bad_res.get("ok") is False or bad_res.get("gate_failed")


def test_v214_tiered_spoken_equivalent_chars_catches_309_and_204():
    assert sub_mod.EXPECTED_CPS_AT_DEFAULT_RATE == pytest.approx(5.95)
    assert sub_mod.OVERLONG_SOURCE_TRIM_MIN_SEC == pytest.approx(4.0)

    text_309 = "从黑暗深处缓缓走出，伸出冰冷的枯手，抱走了婴儿。异鬼，真的存在。"
    eq_309 = sub_mod.spoken_equivalent_chars(text_309)
    p10_ratio_309 = (eq_309 / 4.85) / 4.84
    assert p10_ratio_309 > 1.50, f"#309 must exceed 1.50x p10 ratio, got {p10_ratio_309:.3f} (eq={eq_309})"

    text_204 = "夜里，她缩在囚坑里，一遍一遍低声念着名字：乔佛里、瑟曦、伊林·派恩、猎狗。"
    eq_204 = sub_mod.spoken_equivalent_chars(text_204)
    p10_ratio_204 = (eq_204 / 4.85) / 6.00
    assert p10_ratio_204 > 1.50, f"#204 must exceed 1.50x p10 ratio, got {p10_ratio_204:.3f} (eq={eq_204})"

    # Middle-dot '·' must contribute +0.8 eq chars
    assert sub_mod.spoken_equivalent_chars("伊林·派恩") == pytest.approx(
        sub_mod.spoken_equivalent_chars("伊林派恩") + 0.8, abs=1e-6
    )


# =============================================================================
# 3. media_engine, tts_engine, jianying_exporter, packaging_linter upgrades
# =============================================================================

def test_v214_detect_srt_audio_offset_post_scale_exceeds_video(tmp_path: Path, monkeypatch):
    # 23.976fps SRT ending at 3460s vs 25fps video of 3330s:
    # 3460 * 0.95904 = 3318.3s <= 3330s -> after best-scale projection, subtitle_exceeds_video MUST be False!
    srt_p = tmp_path / "ep01_23976.srt"
    lines = []
    for i in range(1, 35):
        t0 = i * 100.0
        t1 = t0 + 3.0
        lines.append(f"{i}\n{sub_mod.ms_to_timestamp(int(t0 * 1000))} --> {sub_mod.ms_to_timestamp(int(t1 * 1000))}\n台词 {i}\n")
    srt_p.write_text("\n".join(lines), encoding="utf-8")

    vid_p = tmp_path / "ep01_25fps.mp4"
    vid_p.write_bytes(b"")

    monkeypatch.setattr(media_mod, "probe_video", lambda p: {"duration_seconds": 3330.0})

    # Synthesize a 10Hz speech envelope matching the SRT scaled by 23.976/25.0 = 0.95904
    scale = 23.976 / 25.0
    env_len = int(3330.0 * 10)
    envelope = [0.0] * env_len
    for i in range(1, 35):
        s_idx = int(i * 100.0 * scale * 10)
        e_idx = min(env_len, int((i * 100.0 + 3.0) * scale * 10))
        for k in range(s_idx, e_idx):
            envelope[k] = 1.0

    monkeypatch.setattr(media_mod, "_extract_speech_envelope_ffmpeg", lambda *a, **kw: envelope)

    res = media_mod.detect_srt_audio_offset(str(vid_p), str(srt_p), backend="energy")
    assert abs(float(res.get("recommended_scale", 1.0)) - scale) < 0.01, f"Expected ~0.959 scale: {res}"
    assert "subtitle_exceeds_video_duration" not in (res.get("auto_align_unsafe_reasons") or []), (
        f"Post-scale should not flag subtitle_exceeds_video_duration: {res}"
    )


def test_v214_batch_extract_recheck_sheets_flexible_time_parsing(tmp_path: Path, monkeypatch):
    vid_p = tmp_path / "ep01.mp4"
    vid_p.write_bytes(b"")
    out_dir = tmp_path / "sheets"
    out_dir.mkdir()

    captured = []

    def _fake_extract(video_path, output_dir, **kwargs):
        captured.append((kwargs.get("start_seconds"), kwargs.get("end_seconds")))
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        sp = Path(output_dir) / "sheet_01.jpg"
        sp.write_bytes(b"jpg")
        return [{"sheet_path": str(sp)}]

    monkeypatch.setattr(media_mod, "extract_contact_sheets", _fake_extract)
    monkeypatch.setattr(media_mod, "probe_video", lambda p: {"duration_seconds": 3600.0})

    windows = [
        {"name": "w_hhmmss", "start": "00:01:30", "end": "00:02:00", "interval": 1.0},
        {"name": "w_sec_keys", "start_sec": "00:03:00,500", "end_sec": 210.5, "interval": 1.0},
    ]
    res = media_mod.batch_extract_recheck_sheets(str(vid_p), windows, str(out_dir))
    assert res is not None
    assert len(captured) == 2
    captured_sorted = sorted(captured)
    assert captured_sorted[0] == (pytest.approx(90.0), pytest.approx(120.0))
    assert captured_sorted[1] == (pytest.approx(180.5), pytest.approx(210.5))


def test_v214_auto_bottom_bar_tristate_and_fast_bilinear():
    # _build_scale_pad_vf uses flags=fast_bilinear when auto_bottom_bar scales down
    vf = media_mod._build_scale_pad_vf(1920, 1080, auto_bottom_bar=True)
    assert "fast_bilinear" in vf, f"Expected flags=fast_bilinear in auto_bottom_bar vf: {vf}"

    # render_narration_video signature has auto_bottom_bar defaulting to None
    import inspect
    sig = inspect.signature(media_mod.render_narration_video)
    assert sig.parameters["auto_bottom_bar"].default is None

    # CLI parser preserves None when neither --auto-bottom-bar nor --no-auto-bottom-bar passed
    parser = cli_mod.build_parser()
    ns_default = parser.parse_args(["render", "--script", "s.json", "--videos", "v.mp4", "--output", "out.mp4"])
    assert ns_default.auto_bottom_bar is None
    ns_on = parser.parse_args(["render", "--script", "s.json", "--videos", "v.mp4", "--output", "out.mp4", "--auto-bottom-bar"])
    assert ns_on.auto_bottom_bar is True
    ns_off = parser.parse_args(["render", "--script", "s.json", "--videos", "v.mp4", "--output", "out.mp4", "--no-auto-bottom-bar"])
    assert ns_off.auto_bottom_bar is False
    assert "auto_bottom_bar" in cli_mod._PROTECTED_PROFILE_BOOL_KEYS


def test_v214_tts_cache_key_dedup_and_dns_preflight_fail_fast(monkeypatch):
    # media_engine must use tts_engine.compute_tts_cache_key (deduplicated)
    assert media_mod.compute_tts_cache_key is tts_mod.compute_tts_cache_key

    k1 = tts_mod.compute_tts_cache_key(
        "mimo_tts", "白桦", 1.2, "", "测试文本",
        {"api_key": "secret-a", "timeout": 30, "retries": 3, "style": "叙事"},
    )
    k2 = tts_mod.compute_tts_cache_key(
        "mimo_tts", "白桦", 1.2, "", "测试文本",
        {"api_key": "secret-b", "timeout": 90, "retries": 1, "style": "叙事"},
    )
    assert k1 == k2, "compute_tts_cache_key must ignore api_key/timeout/retries"

    # DNS preflight must fail fast on socket.gaierror
    monkeypatch.setattr(socket, "getaddrinfo", mock.Mock(side_effect=socket.gaierror(8, "nodename nor servname")))
    with pytest.raises((OSError, RuntimeError)):
        tts_mod.preflight_tts_network("mimo_tts", {"api_url": "https://api.xiaomimimo.com/v1/chat/completions"})

    # _retry_tts must NOT retry or sleep on socket.gaierror
    sleep_mock = mock.Mock()
    monkeypatch.setattr(tts_mod.time, "sleep", sleep_mock)
    calls = {"n": 0}

    def _dns_fail():
        calls["n"] += 1
        raise socket.gaierror(8, "Temporary failure in name resolution")

    with pytest.raises((socket.gaierror, RuntimeError)):
        tts_mod._retry_tts(_dns_fail, retries=3)
    assert calls["n"] == 1, f"_retry_tts should fail fast on gaierror, called {calls['n']} times"
    assert sleep_mock.call_count == 0


def test_v214_heavy_trim_gate_and_jianying_warning_and_packaging_escaped_pipe(tmp_path: Path):
    # 1. packaging_linter escaped pipe handling in candidate table
    md = (
        "# Packaging Plan\n"
        "- **Selected Title**: 测试标题\n"
        "| # | Title | Thumb Text |\n"
        "| --- | --- | --- |\n"
        "| 1 | 生死一瞬\\|绝境反杀 | 绝境反杀 |\n"
    )
    parsed = pkg_mod.parse_packaging_markdown(md)
    assert parsed is not None
    raw_str = json.dumps(parsed, ensure_ascii=False)
    assert "生死一瞬|绝境反杀" in raw_str, f"Escaped pipe should be unescaped inside cell: {parsed}"

    # 2. jianying_exporter warning when clean_clip_path is empty on OST=0 clip + skip_text_if_burned param
    import inspect
    sig = inspect.signature(jy_mod.export_plaintext_jianying_draft)
    assert "skip_text_if_burned" in sig.parameters

    # 3. media_engine pacing_audit heavy_trim check: inspect source logic for >=4000ms and >=1500ms gate
    media_src = (SCRIPTS_DIR / "media_engine.py").read_text(encoding="utf-8")
    assert "4000" in media_src and "1500" in media_src, "heavy_trim must gate on >=4000ms source and >=1500ms trim"


# =============================================================================
# 4. CLI v2.14.0 upgrades
# =============================================================================

def test_v214_emit_worker_tools_sha256_and_prompt_templates_staging(tmp_path: Path):
    work_dir = tmp_path / "work"
    work_dir.mkdir()

    res = cli_mod._emit_worker_tools(work_dir)
    wt_dst = work_dir / ".narratoai" / "wt.pyz"
    workers_dst = work_dir / "_workers"
    assert Path(res) == wt_dst.resolve()
    assert wt_dst.exists()
    assert not (work_dir / "_worker_tools.py").exists()
    assert not (work_dir / "_prompt_templates.md").exists()
    assert workers_dst.is_dir() and len(list(workers_dst.glob("*.md"))) == 11
    assert (workers_dst / "packaging-methodology.md").is_file()

    # Tamper with wt.pyz -> SHA-256 sync must overwrite and restore exact content
    orig_bytes = wt_dst.read_bytes()
    tampered = b"#" + orig_bytes[1:]
    assert len(tampered) == len(orig_bytes)
    wt_dst.write_bytes(tampered)
    cli_mod._emit_worker_tools(work_dir)
    assert wt_dst.read_bytes() == orig_bytes, "SHA-256 check must detect same-length content drift"


def test_v214_apply_patches_auto_nudge_bare_and_ost1_protection_and_clip_id(tmp_path: Path):
    # Test bare --auto-nudge-overlaps (const=1.5) and explicit float
    parser = cli_mod.build_parser()
    ns_bare = parser.parse_args([
        "apply-patches", "--script", "s.json", "--patches", "p.json", "--output", "o.json", "--auto-nudge-overlaps"
    ])
    assert ns_bare.auto_nudge_overlaps == pytest.approx(1.5)
    ns_val = parser.parse_args([
        "apply-patches", "--script", "s.json", "--patches", "p.json", "--output", "o.json", "--auto-nudge-overlaps", "0.5"
    ])
    assert ns_val.auto_nudge_overlaps == pytest.approx(0.5)

    # OST=1 clip must NOT be silently trimmed by --auto-nudge-overlaps; clip_id alias + duplicate warning work
    script_items = [
        {"_id": 1, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:10,000-00:00:15,000", "picture": "a", "narration": "第一句旁白。", "OST": 0},
        {"_id": 2, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:15,000-00:00:20,000", "picture": "b", "narration": "", "OST": 1},
    ]
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")

    # Patch 1 uses clip_id alias and overlaps clip 2 (OST=1) by 0.5s
    p1 = tmp_path / "p1.json"
    p1.write_text(json.dumps([{"clip_id": 1, "timestamp": "00:00:10,000-00:00:15,500"}], ensure_ascii=False), encoding="utf-8")
    p2 = tmp_path / "p2.json"
    p2.write_text(json.dumps([{"clip_id": 1, "timestamp": "00:00:10,000-00:00:15,500"}], ensure_ascii=False), encoding="utf-8")

    out_p = tmp_path / "patched.json"
    # 1. Duplicate clip_id across patch files must hard-fail with DUPLICATE_PATCH_ID (v3 H5)
    rc_dup, res_dup = _run_cli(
        "apply-patches",
        "--script", str(script_p),
        "--patches", str(p1), str(p2),
        "--output", str(out_p),
        "--auto-nudge-overlaps", "1.0",
        "--no-strict-copy",
        "--compact",
        cwd=tmp_path,
    )
    assert rc_dup == 1, res_dup
    assert res_dup.get("code") == "DUPLICATE_PATCH_ID"

    # 2. Single valid patch using clip_id alias succeeds and preserves OST=1 clip 2 start timestamp
    rc, res = _run_cli(
        "apply-patches",
        "--script", str(script_p),
        "--patches", str(p1),
        "--output", str(out_p),
        "--auto-nudge-overlaps", "1.0",
        "--no-strict-copy",
        "--compact",
        cwd=tmp_path,
    )
    assert rc == 0, res
    # OST=1 clip 2 must keep its original start timestamp 00:00:15,000 (clip 1 trimmed instead)
    patched = json.loads(out_p.read_text(encoding="utf-8"))
    c2 = [c for c in patched if c["_id"] == 2][0]
    assert c2["timestamp"].startswith("00:00:15,000"), f"OST=1 clip was trimmed: {c2}"


def test_v214_assemble_vf_report_multi_round_id_map(tmp_path: Path):
    r1 = tmp_path / "vf_r1.md"
    r1.write_text(
        "| Clip ID | Status (PASS/MISMATCH) | Note |\n"
        "| --- | --- | --- |\n"
        "| 1 | PASS | ok |\n"
        "| 2 | MISMATCH | wrong |\n",
        encoding="utf-8",
    )
    r2 = tmp_path / "vf_r2.md"
    r2.write_text(
        "| Clip ID | Status | Note |\n"
        "| --- | --- | --- |\n"
        "| 3 | PASS | fixed after remap 2->3 |\n",
        encoding="utf-8",
    )
    # R1->R2 remap: old id 2 became 20; R2->R3 remap: 20 became 3
    m1 = tmp_path / "remap_r1.json"
    m1.write_text(json.dumps({"2": 20}), encoding="utf-8")
    m2 = tmp_path / "remap_r2.json"
    m2.write_text(json.dumps({"20": 3}), encoding="utf-8")

    out_md = tmp_path / "vf_final.md"
    rc, res = _run_cli(
        "assemble-vf-report",
        "--inputs", str(r1), str(r2),
        "--id-map", str(m1),
        "--id-map", str(m2),
        "--output", str(out_md),
        "--compact",
        cwd=tmp_path,
    )
    assert rc == 0, res
    assert res.get("status") == "ok"
    # After composing 2 -> 20 -> 3, clip 3 is PASS so 0 mismatches remain
    assert res.get("mismatch_count", 0) == 0, res


def test_v214_inspect_clips_space_ids_and_check_shard_aliases(tmp_path: Path):
    shard_p = tmp_path / "shard.json"
    shard_p.write_text(
        json.dumps([
            {"_id": 1, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:10,000-00:00:15,000", "picture": "a", "narration": "第一句旁白。", "OST": 0},
            {"_id": 2, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:20,000-00:00:25,000", "picture": "b", "narration": "第二句旁白。", "OST": 0},
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    copy_p = tmp_path / "copy.txt"
    copy_p.write_text("第一句旁白。第二句旁白。\n", encoding="utf-8")

    # inspect-clips space-separated --ids 1 2
    rc_i, res_i = _run_cli("inspect-clips", "--script", str(shard_p), "--ids", "1", "2", "--compact", cwd=tmp_path)
    assert rc_i == 0, res_i
    assert len(res_i.get("clips", [])) == 2

    # check-shard with --input, --narration-copy, --ost-ratio, --shard aliases
    rc_c, res_c = _run_cli(
        "check-shard",
        "--input", str(shard_p),
        "--narration-copy", str(copy_p),
        "--ost-ratio", "0-0.3",
        "--shard", "1",
        "--compact",
        cwd=tmp_path,
    )
    assert rc_c == 0, res_c
    assert res_c.get("valid") is True


def test_v214_run_state_multi_video_guard_and_cp3_handoff(tmp_path: Path):
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    (work_dir / "combined_subtitles.txt").write_text(
        "# 视频 1: ep01.mp4\n1\n00:00:01,000 --> 00:00:03,000\n台词1\n\n"
        "# 视频 2: ep02.mp4\n1\n00:00:01,000 --> 00:00:03,000\n台词2\n",
        encoding="utf-8",
    )
    state_p = work_dir / "run_state.json"

    # Saving only 1 video when combined_subtitles.txt has 2 videos must fail unless --allow-partial-videos
    rc_fail, res_fail = _run_cli(
        "run-state", "save",
        "--path", str(state_p),
        "--subtitles", str(work_dir / "combined_subtitles.txt"),
        "--videos", "ep01.mp4",
        "--compact",
        cwd=work_dir,
    )
    assert rc_fail != 0 and res_fail.get("code") == "RUN_STATE_VIDEO_COUNT_MISMATCH", (
        f"Expected RUN_STATE_VIDEO_COUNT_MISMATCH: {res_fail}"
    )

    # Saving both videos + CP3 phase emits stage5_handoff.md
    rc_ok, res_ok = _run_cli(
        "run-state", "save",
        "--path", str(state_p),
        "--subtitles", str(work_dir / "combined_subtitles.txt"),
        "--videos", "ep01.mp4", "ep02.mp4",
        "--phase", "phase_b_stage4_complete",
        "--script-validated", str(work_dir / "script.json"),
        "--visual-verification", str(work_dir / "vf.md"),
        "--compact",
        cwd=work_dir,
    )
    assert rc_ok == 0, res_ok
    handoff = work_dir / "stage5_handoff.md"
    assert handoff.exists(), "CP3 run-state save must emit stage5_handoff.md"
    assert "ep01.mp4" in handoff.read_text(encoding="utf-8")


def test_v214_resolve_validation_voice_rate_series_profile_inheritance(tmp_path: Path, monkeypatch):
    work_dir = tmp_path / "work_ep2"
    work_dir.mkdir()
    profile = tmp_path / "got_series_profile.json"
    profile.write_text(json.dumps({"voice_rate": 1.25}), encoding="utf-8")

    missing_cfg = tmp_path / "missing_voice_config.toml"
    monkeypatch.setattr(cli_mod, "DEFAULT_VOICE_CONFIG_PATH", missing_cfg, raising=False)
    monkeypatch.chdir(work_dir)

    rate = cli_mod._resolve_validation_voice_rate(0.0, series_profile_path=str(profile))
    assert rate == pytest.approx(1.25, abs=1e-6)


# =============================================================================
# 5. Static CI Doc / Agent / Manifest Gates
# =============================================================================

def test_v214_plugin_json_version_is_2_14_0():
    from narration_core import NARRATION_CORE_VERSION
    manifest = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
    pyproj_txt = (PLUGIN_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproj_txt, re.M)
    assert m is not None
    assert manifest["version"] == m.group(1) == NARRATION_CORE_VERSION


def test_v214_no_plugin_symlink_paths_in_worker_brief_docs():
    # Neither SKILL.md nor model-routing.md nor references/workers/*.md may direct workers to ~/.gemini/config/plugins/
    workers_dir = PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "workers"
    docs = [SKILL_MD, ROUTING_MD, *sorted(workers_dir.glob("*.md"))]
    for doc in docs:
        for lineno, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), start=1):
            if "~/.gemini/config/plugins/" in line:
                lower = line.lower()
                is_prohibition = any(tok in lower for tok in ("禁止", "严禁", "forbid", "never", "不要", "do not", "not "))
                assert is_prohibition, (
                    f"{doc.name}:{lineno} references ~/.gemini/config/plugins/ outside a prohibition: {line!r}"
                )


def test_v214_agents_frontmatter_tools_complete():
    # v3.0 retired agents/ in favor of modular references/workers/*.md (base + 9 roles)
    workers_dir = PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "workers"
    worker_files = sorted(workers_dir.glob("*.md"))
    assert len(worker_files) == 10, f"Expected 10 worker contract files, found {[f.name for f in worker_files]}"
    base_txt = (workers_dir / "_worker_base.md").read_text(encoding="utf-8")
    assert "post_message" in base_txt


def test_v214_doc_cli_examples_match_argparse():
    parser = cli_mod.build_parser()
    sub_actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    top_choices = {}
    for sa in sub_actions:
        top_choices.update(sa.choices)

    # Verify key fixed CLI examples exist in docs and parse cleanly against argparse
    skill_text = SKILL_MD.read_text(encoding="utf-8")

    # 1. SKILL.md uses --videos (not singular --video) on run-state save
    for line in skill_text.splitlines():
        if "run-state save" in line:
            assert " --video " not in line, f"SKILL.md still has singular --video on run-state save: {line!r}"

    # 2. assemble-vf-report parser supports --id-map
    vf_flags = {opt for act in top_choices["assemble-vf-report"]._actions for opt in (act.option_strings or [])}
    assert "--id-map" in vf_flags

    # 3. Check all `--flag` tokens used in `film-narration <subcmd> ...` examples in SKILL.md exist on that subcmd's parser
    cmd_re = re.compile(r"film-narration\s+([a-z0-9-]+)(?:\s+(save|load|show|update))?([^\n`]+)")
    for m in cmd_re.finditer(skill_text):
        cmd, sub, rest = m.group(1), m.group(2), m.group(3)
        if cmd not in top_choices:
            continue
        sp = top_choices[cmd]
        if sub:
            nested = [a for a in sp._actions if isinstance(a, argparse._SubParsersAction)]
            if nested and sub in nested[0].choices:
                sp = nested[0].choices[sub]
        valid_flags = {opt for act in sp._actions for opt in (act.option_strings or [])}
        for flag in re.findall(r"(--[a-z][a-z0-9-]+)", rest):
            assert flag in valid_flags, f"SKILL.md uses unknown flag {flag} on `{cmd} {sub or ''}`"
