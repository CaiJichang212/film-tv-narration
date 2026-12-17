#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Tests for v3 fixes:
- P1-A: detect_unapplied_subtitle_calibration batch calibration_report.json support
- P1-F: cmd_transcribe multi-video --align-ass support & mismatch guards
- P2-1 / H1: _is_ep_boundary_ms tolerance prevents +/-45s bleed on non-10ms episode boundaries
- H3: pair_subtitles_to_videos multi-episode pairing safety
- P2-9: align_bilingual_subtitles_with_asr tight interpolation duration >= 1ms
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from cli_commands import prep as prep_mod  # noqa: E402
from narration_core import episode_splitter as es_mod  # noqa: E402
from narration_core.episode_splitter import detect_unapplied_subtitle_calibration  # noqa: E402
import subtitle_engine as sub_mod  # noqa: E402


def _run_core(*args: str, cwd: Path) -> tuple[int, dict]:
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


# ---------------------------------------------------------------------------
# P1-A: Batch calibration_report.json inspection
# ---------------------------------------------------------------------------

def test_p1a_batch_calibration_report_items_blocks_uncalibrated_and_passes_calibrated(tmp_path: Path):
    ep1_srt = tmp_path / "ep01.srt"
    ep1_srt.write_text("1\n00:00:10,000 --> 00:00:14,000\n第一集。\n", encoding="utf-8")

    combined = tmp_path / "combined_subtitles.txt"
    combined.write_text(
        "# 视频 1: ep01.mp4\n\n1\n00:00:10,000 --> 00:00:14,000\n第一集。\n",
        encoding="utf-8",
    )

    cal_report = tmp_path / "calibration_report.json"
    cal_report.write_text(
        json.dumps(
            {
                "status": "ok",
                "mode": "auto",
                "calibrated_count": 1,
                "unchanged_count": 0,
                "skipped_count": 0,
                "items": [
                    {
                        "status": "ok",
                        "subtitles": str(ep1_srt.resolve()),
                        "output_path": str(ep1_srt.resolve()),
                        "scale": 1.001,
                        "offset_seconds": -2.5,
                    }
                ],
                "post_verify": {
                    "needs_calibration_count": 0,
                    "has_mid_cut_count": 0,
                    "needs_utf8_count": 0,
                    "verified_ok": True,
                    "items": [
                        {
                            "subtitles": str(ep1_srt.resolve()),
                            "recommended_scale": 1.0,
                            "recommended_offset_seconds": 0.0,
                            "needs_calibration": False,
                        }
                    ],
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Uncalibrated combined_subtitles.txt MUST be blocked
    hit = detect_unapplied_subtitle_calibration(combined, combined.read_text(encoding="utf-8"), tmp_path / "out")
    assert hit is not None
    assert abs(hit["offset_seconds"] + 2.5) < 1e-6
    assert abs(hit["scale"] - 1.001) < 1e-6
    assert hit["source_path"] == cal_report.resolve()

    rc, res = _run_core("split-episode", "--subtitles", str(combined), "--output-dir", str(tmp_path / "out"), cwd=tmp_path)
    assert rc == 1
    assert res.get("code") == "SUBTITLE_OFFSET_UNAPPLIED"

    # The calibrated output file itself (ep01.srt) passes when post_verify.verified_ok is True
    hit_self = detect_unapplied_subtitle_calibration(ep1_srt, ep1_srt.read_text(encoding="utf-8"), tmp_path / "out_self")
    assert hit_self is None

    # A _calibrated combined file or one with # Calibrated header passes
    combined_cal = tmp_path / "combined_subtitles_calibrated.txt"
    combined_cal.write_text(combined.read_text(encoding="utf-8"), encoding="utf-8")
    assert detect_unapplied_subtitle_calibration(combined_cal, combined_cal.read_text(encoding="utf-8"), tmp_path / "out_cal") is None


def test_p1a_batch_calibration_report_post_verify_and_skipped(tmp_path: Path):
    combined = tmp_path / "combined_subtitles.txt"
    combined.write_text("# 视频 1: ep01.mp4\n\n1\n00:00:10,000 --> 00:00:14,000\n台词。\n", encoding="utf-8")
    cal_report = tmp_path / "calibration_report.json"

    # Case 1: post_verify.items[] has needs_calibration=True
    cal_report.write_text(
        json.dumps(
            {
                "status": "ok",
                "items": [],
                "post_verify": {
                    "needs_calibration_count": 1,
                    "has_mid_cut_count": 0,
                    "verified_ok": False,
                    "items": [
                        {
                            "subtitles": str(tmp_path / "ep01.srt"),
                            "recommended_scale": 1.0,
                            "recommended_offset_seconds": 0.3,
                            "needs_calibration": True,
                        }
                    ],
                },
            }
        ),
        encoding="utf-8",
    )
    hit1 = detect_unapplied_subtitle_calibration(combined, combined.read_text(encoding="utf-8"), tmp_path / "o1")
    assert hit1 is not None
    assert hit1["subtitles"] == str(tmp_path / "ep01.srt")

    # Case 2: post_verify.has_mid_cut_count > 0
    cal_report.write_text(
        json.dumps(
            {
                "status": "ok",
                "items": [],
                "post_verify": {
                    "needs_calibration_count": 0,
                    "has_mid_cut_count": 1,
                    "verified_ok": False,
                    "items": [],
                },
            }
        ),
        encoding="utf-8",
    )
    hit2 = detect_unapplied_subtitle_calibration(combined, combined.read_text(encoding="utf-8"), tmp_path / "o2")
    assert hit2 is not None
    assert hit2["has_mid_cut"] is True

    # Case 3: skipped[] has unapplied offset
    cal_report.write_text(
        json.dumps(
            {
                "status": "ok",
                "items": [],
                "skipped": [
                    {
                        "subtitles": str(tmp_path / "ep02.srt"),
                        "reason": "auto_align_unsafe",
                        "recommended_offset_seconds": -3.8,
                        "recommended_scale": 1.0,
                        "has_mid_cut": True,
                        "suspected_cuts": [{"at_seconds": 1200.0, "jump_seconds": -15.0}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    hit3 = detect_unapplied_subtitle_calibration(combined, combined.read_text(encoding="utf-8"), tmp_path / "o3")
    assert hit3 is not None
    assert hit3["has_mid_cut"] is True
    assert abs(hit3["offset_seconds"] + 3.8) < 1e-6


# ---------------------------------------------------------------------------
# P1-F: cmd_transcribe multi-video --align-ass
# ---------------------------------------------------------------------------

def _make_transcribe_args(
    videos: list[str],
    output_dir: str,
    align_ass=None,
    align_output: str = "",
) -> argparse.Namespace:
    return argparse.Namespace(
        videos=videos,
        output_dir=output_dir,
        backend="mlx",
        api_url="",
        api_key="",
        model="whisper-base.en-mlx",
        language="en",
        hotword="",
        enable_spk=False,
        align_ass=align_ass,
        align_output=align_output,
        compact=True,
    )


def test_p1f_transcribe_multi_video_align_ass_aligns_both(tmp_path: Path, monkeypatch):
    v1 = tmp_path / "Show.S01E01.mp4"
    v2 = tmp_path / "Show.S01E02.mp4"
    a1 = tmp_path / "Show.S01E01.ass"
    a2 = tmp_path / "Show.S01E02.ass"
    for p in (v1, v2):
        p.write_bytes(b"fake")
    a1.write_text("ass1", encoding="utf-8")
    a2.write_text("ass2", encoding="utf-8")

    def _fake_transcribe(video_path, target_srt, **kwargs):
        tag = "EP1" if "E01" in video_path else "EP2"
        Path(target_srt).write_text(f"1\n00:00:01,000 --> 00:00:03,000\n{tag} line\n", encoding="utf-8")
        return target_srt

    seen_pairs: list[tuple[str, str]] = []

    def _fake_parse_ass(ass_path):
        return [{"text": Path(ass_path).stem}]

    def _fake_align(ass_cues, asr_segments, language="en"):
        seen_pairs.append((ass_cues[0]["text"], asr_segments[0]["text"]))
        return {
            "passed": True,
            "matched_count": 1,
            "srt_text": f"1\n00:00:01,000 --> 00:00:03,000\naligned {ass_cues[0]['text']}\n",
        }

    emitted: list[tuple[dict, int]] = []

    def _fake_emit(payload, exit_code=0, compact=True):
        emitted.append((payload, exit_code))

    monkeypatch.setattr(sub_mod, "transcribe_video", _fake_transcribe)
    monkeypatch.setattr(sub_mod, "parse_bilingual_ass_cues", _fake_parse_ass)
    monkeypatch.setattr(sub_mod, "align_bilingual_subtitles_with_asr", _fake_align)
    monkeypatch.setattr(prep_mod, "emit_json", _fake_emit)

    out_dir = tmp_path / "out"
    # Intentionally pass ASS files in reverse order to verify smart pairing
    args = _make_transcribe_args(
        videos=[str(v1), str(v2)],
        output_dir=str(out_dir),
        align_ass=[str(a2), str(a1)],
    )
    prep_mod.cmd_transcribe(args)

    assert len(emitted) == 1
    payload, rc = emitted[0]
    assert rc == 0
    assert len(payload["alignments"]) == 2
    assert payload["alignment"]["passed"] is True
    assert payload["alignment"]["count"] == 2
    assert len(payload["alignment"]["items"]) == 2
    assert seen_pairs == [("Show.S01E01", "EP1 line"), ("Show.S01E02", "EP2 line")]
    assert (out_dir / "Show.S01E01_aligned.srt").exists()
    assert (out_dir / "Show.S01E02_aligned.srt").exists()


def test_p1f_transcribe_single_ass_for_multi_video_errors_loudly(tmp_path: Path, monkeypatch):
    v1 = tmp_path / "ep01.mp4"
    v2 = tmp_path / "ep02.mp4"
    a1 = tmp_path / "ep01.ass"
    for p in (v1, v2):
        p.write_bytes(b"fake")
    a1.write_text("ass1", encoding="utf-8")

    def _fake_transcribe(video_path, target_srt, **kwargs):
        Path(target_srt).write_text("1\n00:00:01,000 --> 00:00:03,000\nhello\n", encoding="utf-8")
        return target_srt

    emitted: list[tuple[dict, int]] = []

    def _fake_emit(payload, exit_code=0, compact=True):
        emitted.append((payload, exit_code))

    monkeypatch.setattr(sub_mod, "transcribe_video", _fake_transcribe)
    monkeypatch.setattr(prep_mod, "emit_json", _fake_emit)

    args = _make_transcribe_args(
        videos=[str(v1), str(v2)],
        output_dir=str(tmp_path / "out"),
        align_ass=[str(a1)],
    )
    prep_mod.cmd_transcribe(args)

    assert len(emitted) == 1
    payload, rc = emitted[0]
    assert rc == 1
    assert payload["status"] == "error"
    assert "1 ASS" in payload["message"] and "2 videos" in payload["message"]


def test_p1f_transcribe_multi_video_align_output_srt_errors(tmp_path: Path, monkeypatch):
    v1 = tmp_path / "ep01.mp4"
    v2 = tmp_path / "ep02.mp4"
    a1 = tmp_path / "ep01.ass"
    a2 = tmp_path / "ep02.ass"
    for p in (v1, v2, a1, a2):
        p.write_text("x", encoding="utf-8")

    def _fake_transcribe(video_path, target_srt, **kwargs):
        Path(target_srt).write_text("1\n00:00:01,000 --> 00:00:03,000\nhello\n", encoding="utf-8")
        return target_srt

    emitted: list[tuple[dict, int]] = []
    monkeypatch.setattr(sub_mod, "transcribe_video", _fake_transcribe)
    monkeypatch.setattr(prep_mod, "emit_json", lambda p, exit_code=0, compact=True: emitted.append((p, exit_code)))

    args = _make_transcribe_args(
        videos=[str(v1), str(v2)],
        output_dir=str(tmp_path / "out"),
        align_ass=[str(a1), str(a2)],
        align_output=str(tmp_path / "single.srt"),
    )
    prep_mod.cmd_transcribe(args)

    assert len(emitted) == 1
    payload, rc = emitted[0]
    assert rc == 1
    assert "directory" in payload["message"].lower()


# ---------------------------------------------------------------------------
# P2-1 / H1: Non-10ms episode boundary does not get +/-45s bleed
# ---------------------------------------------------------------------------

def test_p2_1_non_10ms_ep_boundary_no_bleed(tmp_path: Path):
    assert hasattr(es_mod, "_is_ep_boundary_ms"), "_is_ep_boundary_ms helper missing"
    assert es_mod._is_ep_boundary_ms(61230, {61234}) is True
    assert es_mod._is_ep_boundary_ms(61234, {61234}) is True
    assert es_mod._is_ep_boundary_ms(61200, {61234}) is False

    # Ep 1 ends at 60234ms -> ep_base_ms[2] = 61234ms (rounds to 61.23s -> 61230ms)
    sub_p = tmp_path / "combined_subtitles.txt"
    sub_p.write_text(
        "# 视频 1: ep01.mp4\n\n"
        "1\n00:00:10,000 --> 00:00:14,000\nEP1_EARLY\n\n"
        "2\n00:00:35,000 --> 00:00:39,000\nEP1_MID\n\n"
        "3\n00:00:55,000 --> 00:00:58,000\nEP1_NEAR_END\n\n"
        "4\n00:01:00,234 --> 00:01:02,000\nEP1_LAST_NON10MS\n\n"
        "# 视频 2: ep02.mp4\n\n"
        "1\n00:00:05,000 --> 00:00:09,000\nEP2_FIRST\n\n"
        "2\n00:00:25,000 --> 00:00:29,000\nEP2_MID\n\n"
        "3\n00:00:50,000 --> 00:00:54,000\nEP2_LATE\n\n"
        "4\n00:01:15,000 --> 00:01:19,000\nEP2_END\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "shards"
    rc, res = _run_core(
        "split-episode",
        "--subtitles", str(sub_p),
        "--output-dir", str(out_dir),
        "--shards", "4",
        "--read-buffer", "45",
        cwd=tmp_path,
    )
    assert rc == 0, res
    part2_txt = (out_dir / "subtitles_part2.txt").read_text(encoding="utf-8")
    part3_txt = (out_dir / "subtitles_part3.txt").read_text(encoding="utf-8")
    # Ep 2 cues must NOT bleed into shard 2, and Ep 1 cues must NOT bleed into shard 3
    assert "EP2_FIRST" not in part2_txt
    assert "EP1_LAST_NON10MS" not in part3_txt
    assert "EP1_NEAR_END" not in part3_txt


# ---------------------------------------------------------------------------
# H3: pair_subtitles_to_videos safety
# ---------------------------------------------------------------------------

def test_h3_pair_subtitles_to_videos_safety(tmp_path: Path):
    v1 = tmp_path / "Drama.S01E01.1080p.mp4"
    v2 = tmp_path / "Drama.S01E02.1080p.mp4"
    s1 = tmp_path / "Drama.S01E01.chs.ass"
    s2 = tmp_path / "Drama.S01E02.chs.ass"
    paired = sub_mod.pair_subtitles_to_videos([v1, v2], [s2, s1])
    assert paired[str(v1)] == s1
    assert paired[str(v2)] == s2

    # Missing E02 subtitle must NOT be cross-assigned E01 subtitle
    paired_missing = sub_mod.pair_subtitles_to_videos([v2], [s1])
    assert paired_missing[str(v2)] is None


# ---------------------------------------------------------------------------
# P2-9: Tight interpolation produces duration >= 1ms without overlap
# ---------------------------------------------------------------------------

def test_p2_9_tight_interpolation_nonzero_duration():
    ass_cues = [
        {"start_ms": 1000, "end_ms": 2000, "zh_text": "第一句", "en_text": "alpha bravo charlie", "text": "第一句 alpha bravo charlie"},
        # Overlapping / preceding ASS cue in a tight 40ms gap (< 100ms): rel_s=0, rel_e=max(rel_s, -50)=0
        {"start_ms": 1900, "end_ms": 1950, "zh_text": "漏掉一", "en_text": "unmatched xyz one", "text": "漏掉一 unmatched xyz one"},
        # Second missing cue near end of tight 40ms gap
        {"start_ms": 2039, "end_ms": 2040, "zh_text": "漏掉二", "en_text": "unmatched qrs two", "text": "漏掉二 unmatched qrs two"},
        {"start_ms": 2040, "end_ms": 3000, "zh_text": "结尾句", "en_text": "delta echo foxtrot", "text": "结尾句 delta echo foxtrot"},
    ]
    asr_segments = [
        {"start": 1.000, "end": 2.000, "text": "alpha bravo charlie"},
        {"start": 2.040, "end": 3.000, "text": "delta echo foxtrot"},
    ]
    res = sub_mod.align_bilingual_subtitles_with_asr(ass_cues, asr_segments, language="en")
    interp_cues = [c for c in res["aligned_cues"] if c["alignment_type"] == "interpolated"]
    assert len(interp_cues) == 2
    for c in interp_cues:
        assert c["end_ms"] - c["start_ms"] >= 1, f"Zero-duration interpolated cue: {c}"
    assert interp_cues[0]["end_ms"] <= interp_cues[1]["start_ms"]
    assert interp_cues[1]["end_ms"] <= 2040
