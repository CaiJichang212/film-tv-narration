#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Regression & self-healing tests for Batch 9 (v2.12.0 U-07..U-11, U-13..U-16):
- U-07: Mid-OP detection + credits keyword filtering + 150s tail expansion
- U-08: build_broll_catalog (>=3.0s dialogue-free segments) + overview_shards (<=6) +
        film-script-matcher.md no `末条字幕结束 + 5s`
- U-09: footage_deficit_sec auto-expansion, OST=1 first_dialogue_sec, check-patch,
        inspect-clips, apply-patches --skip-missing --auto-nudge-overlaps 1.5
- U-10: Resolution/language suffix subtitle pairing, auto_align_safe=False on overflow /
        <2 valid windows, calibrate_subtitles_piecewise piecewise shift
- U-11: visual_notes.md hardcoded-subtitle fallback (mask OFF by default), single-line
        unmasked layout (no \\N), --auto-bottom-bar filter string (0.92 + black bar),
        4-risk + 4-uniform QA frame selection
- U-13: _resolve_validation_cps_pair reads tts_engine & propagates expected_cps -> p10_safe_cps;
        spoken_equivalent_chars weights punctuation & years
- U-14: audit-copy hook failure -> passed: False + top_longest_paragraphs; agents/*.md tools
- U-15: jianying_exporter atempo/unscaled TTS non-truncation + --from-manifest export
- U-16: `%` in narration drawtext (:expansion=none:), plugin.json/pyproject.toml == 2.12.0,
        _build_verify_sheet_xstack_cmd builder
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import film_narration_cli as cli_mod  # noqa: E402
import jianying_exporter as jy_mod  # noqa: E402
import media_engine as media_mod  # noqa: E402
import subtitle_engine as sub_mod  # noqa: E402
from narration_core import NARRATION_CORE_VERSION  # noqa: E402


def _run_wt(*args: str, cwd: Path) -> tuple[int, dict]:
    env = {**os.environ, "PYTHONPATH": str(SCRIPTS_DIR)}
    proc = subprocess.run(
        [sys.executable, "-m", "narration_core", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        env=env,
    )
    out = (proc.stdout or "").strip()
    payload = json.loads(out) if out.startswith("{") else {"raw": proc.stdout, "stderr": proc.stderr}
    return proc.returncode, payload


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
# U-07: Mid-OP detection, credits keyword filtering, 150s tail expansion
# =============================================================================

def test_u07_boundary_prep_mid_op_credits_filter_and_150s_tail(tmp_path: Path, monkeypatch):
    # Video duration 2400s (40m).
    # Cold-open dialogue at 10..60s, then 60s..115s (55s dialogue-free gap with dense cuts -> mid_op),
    # then normal dialogue up to 2200s, plus trailing credits at 2350s and an overflow subtitle at 2450s!
    srt_p = tmp_path / "ep01.srt"
    srt_p.write_text(
        "1\n00:00:10,000 --> 00:00:20,000\n冷开场第一句\n\n"
        "2\n00:00:50,000 --> 00:01:00,000\n冷开场结束\n\n"
        "3\n00:01:55,000 --> 00:02:05,000\n片头曲结束回到正片\n\n"
        "4\n00:36:30,000 --> 00:36:40,000\n正片最后一句台词\n\n"
        "5\n00:39:00,000 --> 00:39:10,000\nDirected by Test Director\n\n"
        "6\n00:40:40,000 --> 00:40:50,000\n选角：某演员\n",
        encoding="utf-8",
    )
    scene_cuts = [62.0, 68.0, 74.0, 80.0, 86.0, 92.0, 98.0, 104.0, 110.0]

    extracted_calls = []

    def fake_extract_contact_sheets(video_path, output_dir, **kwargs):
        extracted_calls.append({"output_dir": str(output_dir), **kwargs})
        p = Path(output_dir)
        p.mkdir(parents=True, exist_ok=True)
        img = p / "sheet_01.jpg"
        img.write_bytes(b"jpg")
        return [{"sheet_path": str(img), "timestamps": [kwargs.get("start_seconds", 0.0)]}]

    monkeypatch.setattr(media_mod, "probe_video", lambda p: {"duration_seconds": 2400.0, "width": 1280, "height": 720})
    monkeypatch.setattr(media_mod, "extract_contact_sheets", fake_extract_contact_sheets)

    res = media_mod.extract_boundary_prep_sheets(
        str(tmp_path / "ep01.mp4"),
        str(tmp_path / "prep"),
        subtitles_path=str(srt_p),
        scene_cuts_seconds=scene_cuts,
    )
    assert res["credits_filtered_count"] >= 2
    assert res["subtitles_exceed_video"] is True
    assert len(res.get("mid_op_windows", [])) >= 1
    assert len(res.get("mid_op_sheets", [])) >= 1

    # Tail window ("outro") must expand to 150s when subtitles exceed video duration
    outro_calls = [c for c in extracted_calls if "outro" in c["output_dir"] or "tail" in c["output_dir"]]
    assert outro_calls, f"Expected outro/tail extraction call, got {[c['output_dir'] for c in extracted_calls]}"
    ts_list = outro_calls[0].get("timestamps") or []
    tail_span = (max(ts_list) - min(ts_list)) if ts_list else (outro_calls[0].get("end_seconds", 0.0) - outro_calls[0].get("start_seconds", 0.0))
    assert tail_span >= 145.0, f"Expected >=150s tail expansion, got {tail_span}"


# =============================================================================
# U-08: build_broll_catalog, overview_shards <=6, film-script-matcher.md cap removed
# =============================================================================

def test_u08_build_broll_catalog_and_matcher_doc():
    subs = {
        1: [
            {"start_ms": 0, "end_ms": 5000, "text": "开场台词"},
            {"start_ms": 20000, "end_ms": 25000, "text": "后续台词"},
            {"start_ms": 26000, "end_ms": 28000, "text": "短间隙台词"},
        ]
    }
    cuts = {1: [5.0, 12.0, 20.0, 28.0, 35.0]}
    cat = media_mod.build_broll_catalog(
        ["ep01.mp4"],
        subs,
        cuts,
        min_duration_sec=3.0,
        video_durations_by_vid={1: 40.0},
    )
    segs = cat["segments"]
    assert len(segs) >= 2
    assert all(s["duration_sec"] >= 3.0 for s in segs)
    assert all(s["video_id"] == 1 and s["video_name"] == "ep01.mp4" for s in segs)
    assert "1" in cat["by_video"]

    matcher_md = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "workers" / "script-matcher.md").read_text(encoding="utf-8")
    assert "start_ms <= 末条字幕结束 + 5s" not in matcher_md
    assert "<= 末条字幕结束 + 5s" not in matcher_md


def test_u08_stage1_prep_overview_shards_le_6(tmp_path: Path, monkeypatch):
    ep1 = tmp_path / "ep01.mp4"
    ep1.write_bytes(b"")
    sub1 = tmp_path / "ep01.srt"
    sub1.write_text("1\n00:00:05,000 --> 00:00:08,000\n第一句\n\n2\n00:00:25,000 --> 00:00:28,000\n第二句\n", encoding="utf-8")

    # Mock heavy FFmpeg operations in stage1-prep (patch both media_mod and cli_mod direct imports)
    fake_probe = lambda p: {"duration_seconds": 600.0, "width": 1280, "height": 720}
    fake_cuts = lambda p, *a, **kw: {
        "video": str(p),
        "threshold": 0.35,
        "min_gap_seconds": 1.0,
        "cut_count": 3,
        "cuts": [
            {"seconds": 5.0, "hms": "00:00:05"},
            {"seconds": 15.0, "hms": "00:00:15"},
            {"seconds": 25.0, "hms": "00:00:25"},
        ],
    }
    monkeypatch.setattr(media_mod, "probe_video", fake_probe)
    monkeypatch.setattr(cli_mod, "probe_video", fake_probe)
    monkeypatch.setattr(media_mod, "detect_scene_cuts", fake_cuts)
    monkeypatch.setattr(cli_mod, "detect_scene_cuts", fake_cuts)
    fake_overview = []
    ov_dir = tmp_path / "work" / "overview_sheets"
    ov_dir.mkdir(parents=True)
    for i in range(1, 10):
        sp = ov_dir / f"ov_{i:02d}.jpg"
        sp.write_bytes(b"jpg")
        fake_overview.append({"sheet_path": str(sp), "timestamps": [float(i * 10)]})
    fake_bp = lambda *a, **kw: {"head_sheets": [], "tail_sheets": [], "overview_sheets": fake_overview, "mid_op_sheets": []}
    fake_cs = lambda *a, **kw: fake_overview
    monkeypatch.setattr(media_mod, "extract_boundary_prep_sheets", fake_bp)
    monkeypatch.setattr(cli_mod, "extract_boundary_prep_sheets", fake_bp)
    monkeypatch.setattr(media_mod, "extract_contact_sheets", fake_cs)
    monkeypatch.setattr(cli_mod, "extract_contact_sheets", fake_cs)

    ns = cli_mod.build_parser().parse_args([
        "stage1-prep",
        "--videos", str(ep1),
        "--output-dir", str(tmp_path / "work"),
        "--raw-subtitles", str(sub1),
        "--overview-interval", "15",
        "--compact",
    ])
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli_mod.cmd_stage1_prep(ns)
    assert rc in (0, None), buf.getvalue()
    out = json.loads(buf.getvalue())
    shards = out.get("overview_shards", [])
    assert len(shards) >= 2
    assert all(len(sh.get("sheet_paths") or sh.get("sheets") or []) <= 6 for sh in shards)
    assert (tmp_path / "work" / "broll_catalog.json").exists()


# =============================================================================
# U-09: footage_deficit_sec, OST=1 first_dialogue_sec, check-patch, inspect-clips, apply-patches
# =============================================================================

def test_u09_deficit_auto_expansion_and_ost1_leading_silence(tmp_path: Path):
    # Case A: Clip 10 needs ~6.05s; free gap is 4.0s and locked neighbor Clip 11 has 4.5s leading silence
    # -> solvable_sec (4.0 + 4.0 = 8.0s) resolves the deficit without unnecessary ±45s/±90s expansion!
    script_items = [
        {"_id": 9, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:01:30,000-00:01:59,000", "picture": "ost0", "narration": "播放原片+1", "OST": 1},
        {"_id": 10, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:02:00,000-00:02:02,000", "picture": "short", "narration": "这是一段非常非常长的解说词需要超过七秒以上的画面才够用来支撑旁白节奏。", "OST": 0},
        {"_id": 11, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:02:03,000-00:02:30,000", "picture": "ost1", "narration": "播放原片+2", "OST": 1},
    ]
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")
    subs_p = tmp_path / "subtitles.txt"
    subs_p.write_text(
        "# 视频 1: ep01.mp4\n\n1\n00:02:07,500 --> 00:02:12,000\n正式开口对白\n",
        encoding="utf-8",
    )

    rc, res = _run_cli(
        "plan-recheck",
        "--script", str(script_p),
        "--clip-ids", "10",
        "--video", str(tmp_path / "ep01.mp4"),
        "--subtitles", str(subs_p),
        "--output-dir", str(tmp_path / "recheck_solvable"),
        "--compact",
        cwd=tmp_path,
    )
    assert rc == 0, res
    all_wins = []
    for sh in res["shards"]:
        sj = json.loads(Path(sh["shard_json"]).read_text(encoding="utf-8"))
        all_wins.extend(sj.get("windows", []))
    assert all_wins[0]["footage_deficit_sec"] == 0.0
    locked = [n for w in all_wins for n in w.get("locked_neighbors", [])]
    assert any(n.get("first_dialogue_sec") is not None and n.get("leading_silence_sec", 0.0) >= 2.0 for n in locked)

    # Case B: True footage deficit (no leading silence on Clip 11, and real free gap exists outside ±15s at 01:15..01:30)
    # -> window auto-expands beyond base ±15s to capture the earlier free footage!
    subs_no_silence = tmp_path / "subtitles_tight.txt"
    subs_no_silence.write_text(
        "# 视频 1: ep01.mp4\n\n1\n00:02:03,200 --> 00:02:12,000\n立刻开口对白\n",
        encoding="utf-8",
    )
    rc_exp, res_exp = _run_cli(
        "plan-recheck",
        "--script", str(script_p),
        "--clip-ids", "10",
        "--video", str(tmp_path / "ep01.mp4"),
        "--subtitles", str(subs_no_silence),
        "--output-dir", str(tmp_path / "recheck_expand"),
        "--compact",
        cwd=tmp_path,
    )
    assert rc_exp == 0, res_exp
    exp_wins = []
    for sh in res_exp["shards"]:
        sj = json.loads(Path(sh["shard_json"]).read_text(encoding="utf-8"))
        exp_wins.extend(sj.get("windows", []))
    total_span = max(w["end_sec"] for w in exp_wins) - min(w["start_sec"] for w in exp_wins)
    assert total_span >= 60.0, f"Expected expanded span >=60s on true deficit, got {total_span}"


def test_u09_check_patch_inspect_clips_and_apply_patches_nudge(tmp_path: Path):
    script_items = [
        {"_id": 1, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:10,000-00:00:16,000", "picture": "a", "narration": "第一句旁白。", "OST": 0},
        {"_id": 2, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:16,000-00:00:22,000", "picture": "b", "narration": "第二句旁白。", "OST": 0},
        {"_id": 3, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:25,000-00:00:31,000", "picture": "c", "narration": "第三句旁白。", "OST": 0},
    ]
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")

    # 1. inspect-clips (both CLI & worker_tools)
    rc_i1, r_i1 = _run_cli("inspect-clips", "--script", str(script_p), "--ids", "2,99", "--compact", cwd=tmp_path)
    rc_i2, r_i2 = _run_wt("inspect-clips", "--script", str(script_p), "--ids", "2,99", "--compact", cwd=tmp_path)
    assert rc_i1 == 0 and rc_i2 == 0
    assert r_i1["count"] == 1 and r_i1["missing_ids"] == [99]
    assert r_i2["count"] == 1 and r_i2["missing_ids"] == [99]

    # 2. check-patch (both CLI & worker_tools): overlapping patch must be explicitly invalid
    patch_p = tmp_path / "patch.json"
    patch_p.write_text(json.dumps([{"_id": 1, "timestamp": "00:00:10,000-00:00:17,000"}], ensure_ascii=False), encoding="utf-8")
    rc_c1, r_c1 = _run_cli("check-patch", "--script", str(script_p), "--patch", str(patch_p), "--compact", cwd=tmp_path)
    rc_c2, r_c2 = _run_wt("check-patch", "--script", str(script_p), "--patch", str(patch_p), "--compact", cwd=tmp_path)
    assert rc_c1 == 1 and rc_c2 == 1
    assert r_c1["patch_count"] == 1 and r_c2["patch_count"] == 1
    assert r_c1["valid"] is False and r_c2["valid"] is False

    # 2b. check-patch canonical replace_with + delete: true must validate cleanly
    patch_canon = tmp_path / "patch_canon.json"
    patch_canon.write_text(
        json.dumps(
            [
                {
                    "_id": 1,
                    "replace_with": [
                        {"timestamp": "00:00:10,000-00:00:13,000", "narration": "第一句"},
                        {"timestamp": "00:00:13,000-00:00:16,000", "narration": "旁白。"},
                    ],
                },
                {"_id": 3, "delete": True},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    rc_ok1, r_ok1 = _run_cli("check-patch", "--script", str(script_p), "--patch", str(patch_canon), "--compact", cwd=tmp_path)
    rc_ok2, r_ok2 = _run_wt("check-patch", "--script", str(script_p), "--patch", str(patch_canon), "--compact", cwd=tmp_path)
    assert rc_ok1 == 0 and rc_ok2 == 0
    assert r_ok1["valid"] is True and r_ok2["valid"] is True

    # 3. apply-patches --skip-missing --auto-nudge-overlaps 1.5
    out_p = tmp_path / "patched.json"
    rc_ap, r_ap = _run_cli(
        "apply-patches",
        "--script", str(script_p),
        "--patches", str(patch_p), str(tmp_path / "missing_patch.json"),
        "--output", str(out_p),
        "--skip-missing",
        "--auto-nudge-overlaps", "1.5",
        "--compact",
        cwd=tmp_path,
    )
    assert rc_ap == 0, r_ap
    patched = json.loads(out_p.read_text(encoding="utf-8"))
    # Clip 1 ends at 17s; clip 2 was 16..22s (1s overlap <= 1.5s) -> nudged cleanly so no overlap!
    s1, e1, *_ = sub_mod.parse_script_timestamp_range(patched[0]["timestamp"])
    s2, e2, *_ = sub_mod.parse_script_timestamp_range(patched[1]["timestamp"])
    assert e1 <= s2, f"Overlap was not auto-nudged: clip1_end={e1}, clip2_start={s2}"


# =============================================================================
# U-10: Subtitle pairing, auto_align_safe guardrails, calibrate_subtitles_piecewise
# =============================================================================

def test_u10_subtitle_pairing_resolution_and_language_suffixes(tmp_path: Path):
    v1 = tmp_path / "Loki.S01E01-1080P.mp4"
    v2 = tmp_path / "Loki.S01E02-720P.mp4"
    s1 = tmp_path / "Loki.S01E01.chs.srt"
    s2 = tmp_path / "Loki_第2集_bilingual.ass"
    for p in (v1, v2, s1, s2):
        p.write_text("", encoding="utf-8")

    paired = sub_mod.pair_subtitles_to_videos([v1, v2], [s1, s2])
    assert paired[str(v1)] == s1
    assert paired[str(v2)] == s2


def test_u10_auto_align_safe_guardrails_and_piecewise_calibration(tmp_path: Path, monkeypatch):
    # 1. Unclipped subtitle > video_dur + 30s -> auto_align_safe=False ("subtitle_exceeds_video_duration")
    srt_p = tmp_path / "overflow.srt"
    srt_p.write_text(
        "1\n00:00:10,000 --> 00:00:15,000\n第一句\n\n"
        "2\n00:00:25,000 --> 00:00:30,000\n第二句\n\n"
        "3\n00:00:40,000 --> 00:00:45,000\n第三句\n\n"
        "4\n00:00:55,000 --> 00:01:00,000\n第四句\n\n"
        "5\n00:01:10,000 --> 00:01:15,000\n第五句\n\n"
        "6\n00:10:00,000 --> 00:10:05,000\n超出视频时长\n",
        encoding="utf-8",
    )
    vid_p = tmp_path / "short.mp4"
    vid_p.write_bytes(b"")

    monkeypatch.setattr(media_mod, "probe_video", lambda p: {"duration_seconds": 300.0, "has_audio": True})
    # Non-silent envelope so full windowed check runs
    monkeypatch.setattr(media_mod, "_extract_speech_envelope_ffmpeg", lambda *a, **kw: [0.0, 1.0] * 1500)

    rep = media_mod.detect_srt_audio_offset(str(vid_p), str(srt_p))
    assert rep["auto_align_safe"] is False
    reasons = rep.get("auto_align_unsafe_reasons") or [rep.get("auto_align_unsafe_reason", "")]
    assert any("subtitle_exceeds_video_duration" in str(r) for r in reasons)

    # Also verify degenerate/silent audio early-return STILL blocks auto_align_safe on overflow
    monkeypatch.setattr(media_mod, "_extract_speech_envelope_ffmpeg", lambda *a, **kw: [0.0] * 3000)
    rep_silent = media_mod.detect_srt_audio_offset(str(vid_p), str(srt_p))
    assert rep_silent["auto_align_safe"] is False

    # 2. calibrate_subtitles_piecewise with precomputed window_reports applies segmented shift
    srt_pw = tmp_path / "piecewise.srt"
    srt_pw.write_text(
        "1\n00:00:20,000 --> 00:00:24,000\n前段台词\n\n"
        "2\n00:05:00,000 --> 00:05:04,000\n后段台词\n",
        encoding="utf-8",
    )
    out_pw = tmp_path / "piecewise_out.srt"
    pw_rep = media_mod.calibrate_subtitles_piecewise(
        str(srt_pw),
        str(vid_p),
        output_path=str(out_pw),
        window_reports=[
            {"start_sec": 0.0, "end_sec": 180.0, "residual_shift_sec": 1.0, "confidence": 0.8, "confident": True},
            {"start_sec": 180.0, "end_sec": 400.0, "residual_shift_sec": -5.0, "confidence": 0.8, "confident": True},
        ],
    )
    assert out_pw.exists()
    out_txt = out_pw.read_text(encoding="utf-8")
    assert "00:00:21,000 --> 00:00:25,000" in out_txt
    assert "00:04:55,000 --> 00:04:59,000" in out_txt
    assert pw_rep.get("status") == "ok" or pw_rep.get("segments")


# =============================================================================
# U-11: visual_notes fallback, single-line unmasked layout, auto-bottom-bar, 4+4 QA
# =============================================================================

def test_u11_hardsub_fallback_single_line_and_auto_bottom_bar(tmp_path: Path):
    # 1. visual_notes.md fallback sets has_hardcoded_subtitles=True while mask stays OFF
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    (work_dir / "visual_notes.md").write_text("- **Hardcoded Subtitles**: `yes`\n", encoding="utf-8")
    ns = argparse.Namespace(
        subtitle_mask=False,
        no_subtitle_mask=False,
        no_subtitle_mask_all=False,
        series_profile="",
        auto_bottom_bar=False,
    )
    eff = cli_mod._resolve_effective_subtitle_mask(ns, work_dir / "script.json", work_dir)
    assert eff["enabled"] is False
    assert eff["has_hardcoded_subtitles"] is True

    # 2. Single-line unmasked hardsub layout: MarginV <= 20 and _split_subtitle_cues produces NO \N
    font_sz, margin_v, margin_lr, max_chars = media_mod._resolve_subtitle_layout(
        1920, 1080, has_hardcoded_subtitles=True, subtitle_mask_enabled=False, auto_bottom_bar=False
    )
    assert margin_v <= 24
    cues = media_mod._split_subtitle_cues(
        0, 6000, "这是一段非常非常长的解说旁白用来测试单行拆分绝对不允许出现换行符导致撞到双语硬字幕。",
        max_chars=max_chars, single_line=True,
    )
    assert len(cues) >= 2
    assert all("\\N" not in c[2] for c in cues)

    # 3. auto_bottom_bar filter string: 0.92 height top-anchored + black bar pad
    vf = media_mod._build_scale_pad_vf(1920, 1080, auto_bottom_bar=True)
    assert "994" in vf or "992" in vf or "0.92" in vf
    assert "pad=1920:1080" in vf and ":0:black" in vf


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_u11_stage5_render_qa_4_risk_plus_4_uniform(tmp_path: Path):
    src_v = tmp_path / "qa_test.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc2=d=16:r=10:s=160x90", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_v)],
        capture_output=True, check=True,
    )
    manifest = [
        {"_id": i + 1, "ost": 0, "duration_ms": 2000, "narration": ("很长的高风险解说台词" * (i + 1)) if i < 4 else "短句"}
        for i in range(8)
    ]
    res = media_mod.build_stage5_render_qa(
        str(src_v), str(tmp_path / "qa_out"), clip_manifest=manifest, sample_count=8,
    )
    frames = res.get("sampled_frames", [])
    assert len(frames) == 8
    high_risk = [f for f in frames if f.get("high_risk") or "high_risk" in str(f.get("note", ""))]
    assert len(high_risk) >= 4


# =============================================================================
# U-13: _resolve_validation_cps_pair & spoken_equivalent_chars
# =============================================================================

def test_u13_cps_pair_tts_engine_and_spoken_equivalent_chars(tmp_path: Path, monkeypatch):
    from narration_core.voice_reader import resolve_validation_cps_pair

    vc_toml = tmp_path / "voice_config.toml"
    vc_toml.write_text(
        '[active]\ntts_engine = "mimo_tts"\nvoice_rate = 1.0\nexpected_cps = 5.2\n',
        encoding="utf-8",
    )
    exp, p10 = resolve_validation_cps_pair(1.0, profile_path=vc_toml)
    assert exp == pytest.approx(5.2, abs=0.05)
    assert p10 > 0 and p10 < exp

    # spoken_equivalent_chars weights punctuation (+0.8) and expands years (e.g. 2024 -> 4 syllables)
    plain = sub_mod.spoken_equivalent_chars("今天天气很好")
    punct = sub_mod.spoken_equivalent_chars("今天，天气，很好。")
    assert punct > plain + 1.5
    year_len = sub_mod.spoken_equivalent_chars("2024年")
    assert year_len >= 5.0


# =============================================================================
# U-14: audit-copy hook failure -> passed: False + top_longest_paragraphs; agents/*.md tools
# =============================================================================

def test_u14_audit_copy_hook_failure_and_agent_tools(tmp_path: Path):
    copy_p = tmp_path / "copy.txt"
    # Deliberately flat opening without hook + banned cliché ("大家好", "今天给大家讲") + one very long paragraph
    copy_p.write_text(
        "大家好，今天给大家讲一部普通的电视剧，这部剧拍得还不错，演员表现也可以。\n\n"
        + ("这是一段超级长的解说段落用来测试最长段落排行榜输出功能，" * 6) + "。\n\n"
        + "接下来主角走到了大厅里面看了一眼四周。\n",
        encoding="utf-8",
    )
    pkg_p = tmp_path / "packaging.md"
    pkg_p.write_text(
        "# Packaging Plan\n"
        "- **Selected Title**: 《测试剧》第1集解说\n"
        "- **keep_secret**: 幕后黑手是管家\n"
        "- **Core Drama**: 测试剧\n",
        encoding="utf-8",
    )
    rc1, r1 = _run_cli("audit-copy", "--copy", str(copy_p), "--packaging", str(pkg_p), "--compact", cwd=tmp_path)
    rc2, r2 = _run_wt("audit-copy", "--copy", str(copy_p), "--packaging", str(pkg_p), "--compact", cwd=tmp_path)
    assert rc1 == 0 and rc2 == 0
    assert "top_longest_paragraphs" in r1 and len(r1["top_longest_paragraphs"]) >= 1
    assert "top_longest_paragraphs" in r2 and len(r2["top_longest_paragraphs"]) >= 1
    # Deterministic failing-hook assertions (no vacuous conditional!)
    assert r1["hook_audit"]["passed"] is False and r1["passed"] is False
    assert r2["hook_audit"]["passed"] is False and r2["passed"] is False
    assert r1["hook_audit"]["total_score"] is not None
    assert r2["hook_audit"]["total_score"] == r1["hook_audit"]["total_score"]

    # Verify modular worker contracts exist for packager, copywriter, plot-analyst
    workers_dir = PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "workers"
    for fname in ("packager.md", "copywriter.md", "plot-analyst.md"):
        txt = (workers_dir / fname).read_text(encoding="utf-8")
        assert len(txt.strip()) > 0, f"{fname} is empty"
    cw_txt = (workers_dir / "copywriter.md").read_text(encoding="utf-8")
    assert "edit_file" in cw_txt or "audit-copy" in cw_txt


# =============================================================================
# U-15: jianying_exporter atempo/unscaled non-truncation & --from-manifest
# =============================================================================

@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_u15_jianying_exporter_unscaled_atempo_and_from_manifest(tmp_path: Path):
    clip_v = tmp_path / "clip_001.mp4"
    tts_a = tmp_path / "tts_001.mp3"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=blue:s=160x90:d=3:r=25", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip_v)],
        capture_output=True, check=True,
    )
    # 3.6s raw unscaled TTS played at voice_rate=1.2 -> 3.0s paced duration (must NOT be truncated!)
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3.6", "-c:a", "libmp3lame", str(tts_a)],
        capture_output=True, check=True,
    )

    manifest_p = tmp_path / "render_manifest.json"
    manifest_p.write_text(
        json.dumps(
            {
                "render_options": {"voice_rate": 1.2, "tts_raw_unscaled": True},
                "voice_rate": 1.2,
                "clips": [
                    {
                        "_id": 1,
                        "ost": 0,
                        "narration": "第一句旁白内容。",
                        "start_ms": 0,
                        "duration_ms": 3000,
                        "clean_clip_path": str(clip_v),
                        "tts_path": str(tts_a),
                        "tts_raw_unscaled": True,
                        "tts_dur_ms": 3600,
                    },
                    {
                        "_id": 2,
                        "ost": 1,
                        "narration": "播放原片+1",
                        "start_ms": 3000,
                        "duration_ms": 2000,
                        "clean_clip_path": str(clip_v),
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    draft_root = tmp_path / "jianying_drafts"
    draft_root.mkdir(parents=True, exist_ok=True)
    res = jy_mod.export_jianying_from_manifest(
        manifest_path=str(manifest_p),
        draft_root_dir=str(draft_root),
        draft_name="u15_test",
    )
    draft_dir = Path(res.get("draft_dir") or res.get("draft_path"))
    draft_content = json.loads((draft_dir / "draft_content.json").read_text(encoding="utf-8"))

    # Editable text track must include OST=0 narration and skip OST=1 "播放原片+1"
    texts = [t.get("content", "") for t in draft_content.get("materials", {}).get("texts", [])]
    joined_texts = " ".join(str(x) for x in texts)
    assert "第一句旁白内容" in joined_texts
    assert "播放原片+1" not in joined_texts

    # Audio material for clip 1 must be atempo-paced (~3.0s) or carry speed ratio != 1.0
    audios = draft_content.get("materials", {}).get("audios", [])
    assert len(audios) >= 1
    assert res.get("atempo_synthesized_count", 0) >= 1
    dst_audio = Path(audios[0]["path"])
    assert dst_audio.exists()
    paced_dur_ms = jy_mod._probe_audio_duration_ms(dst_audio)
    assert 2700 <= paced_dur_ms <= 3300, f"Expected ~3000ms atempo-paced audio, got {paced_dur_ms}ms"


# =============================================================================
# U-16: `%` drawtext :expansion=none:, version == 2.12.0, xstack builder
# =============================================================================

def test_u16_percent_drawtext_expansion_none_version_and_xstack(tmp_path: Path):
    # 1. Dynamic version parity across plugin.json, pyproject.toml & narration_core
    plugin_ver = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
    pyproj_txt = (PLUGIN_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m_ver = re.search(r'^version\s*=\s*"([^"]+)"', pyproj_txt, re.M)
    assert m_ver is not None
    assert plugin_ver == m_ver.group(1) == NARRATION_CORE_VERSION

    # 2. All drawtext filters in media_engine.py carry :expansion=none:
    media_src = (SCRIPTS_DIR / "media_engine.py").read_text(encoding="utf-8")
    drawtext_lines = [ln for ln in media_src.splitlines() if "drawtext=" in ln and not ln.strip().startswith("#")]
    assert len(drawtext_lines) >= 2
    for ln in drawtext_lines:
        assert "expansion=none" in ln, f"Missing :expansion=none: in drawtext line: {ln}"

    # 3. _build_verify_sheet_xstack_cmd builds a single multi-input xstack command with expansion=none
    specs = [
        {"src_video": str(tmp_path / "ep01.mp4"), "sample_second": float(i * 5 + 1), "label": f"#{i+1} 50% 概率"}
        for i in range(4)
    ]
    label_files = []
    for i, sp in enumerate(specs):
        lf = tmp_path / f"lbl_{i}.txt"
        lf.write_text(sp["label"], encoding="utf-8")
        label_files.append(lf)
    cmd = media_mod._build_verify_sheet_xstack_cmd(
        specs,
        label_files,
        tmp_path / "sheet.jpg",
        cols=2,
        rows=2,
        tile_w=320,
        tile_h_video=180,
        font_opt="",
        image_format="jpg",
        jpeg_quality=4,
    )
    cmd_str = " ".join(cmd)
    assert "xstack=" in cmd_str
    assert "expansion=none" in cmd_str
    assert cmd.count("-i") == 4
