#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Unit & CLI integration tests for Batch 4 (v2.4.0 Subtitle Audit, FPS Drift & Batch Calibration):
- BOM-first UTF-16 LE/BE detection & UTF-8 normalization
- Affine timestamp transform (scale + offset) for SRT and ASS (preserving styles/override tags)
- Pure-FFmpeg speech-band + stdlib FFT sync detection (offset, 1.001x FPS drift, mid-episode cuts)
- Batch `audit-subtitles` & `calibrate-subtitles` CLI with non-destructive backup + idempotent `--from-backup`
- Stage 4A `split-episode` pre-gate parity for `recommended_offset_seconds`, `recommended_scale`, and `has_mid_cut`
- Workflow docs (`SKILL.md`, `AGENTS.md`, `troubleshooting-and-best-practices.md` E16) & v2.4.0 version alignment
"""

from __future__ import annotations

import json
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
import media_engine as me  # noqa: E402
from subtitle_engine import (  # noqa: E402
    calibrate_subtitle_file,
    combine_subtitles,
    detect_subtitle_encoding,
    read_subtitle_text,
    transform_ass_timestamps,
    transform_srt_timestamps,
)

WORKER_TOOLS = SCRIPTS_DIR / "worker_tools_template.py"
CLI_SCRIPT = SCRIPTS_DIR / "film_narration_cli.py"


def _run_py(script: Path, *args: str, cwd: Path) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(script), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )
    out = proc.stdout.strip()
    payload = json.loads(out) if out.startswith("{") else {"raw": out, "stderr": proc.stderr}
    return proc.returncode, payload


def test_bom_first_utf16_and_ass_affine_calibration(tmp_path: Path):
    ass_text = (
        "[Script Info]\n"
        "Title: Loki S01E03\n"
        "PlayResX: 1920\n"
        "PlayResY: 1080\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:10.00,0:00:14.00,*Default,,0,0,0,,{\\an8}第一句台词\\NFirst line\n"
        "Dialogue: 0,0:40:00.00,0:40:04.00,*Default,,0,0,0,,结尾台词\\NEnding line\n"
        "Comment: 0,0:40:05.00,0:40:08.00,*Default,,0,0,0,,注释行\n"
    )
    ass_path = tmp_path / "Loki.S01E03.ass"
    ass_path.write_bytes(ass_text.encode("utf-16"))

    assert detect_subtitle_encoding(ass_path) == "utf-16"
    decoded = read_subtitle_text(ass_path)
    assert "第一句台词" in decoded
    assert "结尾台词" in decoded

    # Combine with 1.001x scale: 40:00.00 (2400s) -> 2402.40s (00:40:02,400)
    combined = combine_subtitles([str(ass_path)], ["Loki.S01E03.mp4"], time_scale=1.001)
    assert "00:40:02,400 --> 00:40:06,404" in combined
    assert "第一句台词 First line" in combined

    # In-place calibration preserves ASS tags, normalizes to UTF-8, and backs up original
    bdir = tmp_path / "_sub_backup"
    cal = calibrate_subtitle_file(ass_path, scale=1.001, offset_seconds=0.0, backup_dir=bdir)
    assert cal["status"] == "ok"
    assert cal["format"] == "ass"
    assert cal["encoding_before"] == "utf-16"
    assert cal["encoding_after"] == "utf-8"
    assert cal["cues_transformed"] == 3
    assert (bdir / "Loki.S01E03.ass").exists()
    assert detect_subtitle_encoding(bdir / "Loki.S01E03.ass") == "utf-16"
    assert detect_subtitle_encoding(ass_path) == "utf-8"

    updated = ass_path.read_text(encoding="utf-8")
    assert "{\\an8}第一句台词\\NFirst line" in updated
    assert "Dialogue: 0,0:40:02.40,0:40:06.40,*Default" in updated
    assert "Comment: 0,0:40:07.40,0:40:10.41,*Default" in updated

    # Idempotent re-calibration from backup with different offset
    cal2 = calibrate_subtitle_file(ass_path, scale=1.0, offset_seconds=2.0, backup_dir=bdir, from_backup=True)
    assert cal2["encoding_before"] == "utf-16"
    updated2 = ass_path.read_text(encoding="utf-8")
    assert "Dialogue: 0,0:40:02.00,0:40:06.00,*Default" in updated2


def test_transform_srt_and_ass_preserves_order_and_clamps_zero():
    srt = "1\n00:00:02,000 --> 00:00:04,000\n早\n\n2\n00:30:00,000 --> 00:30:03,000\n晚\n"
    out = transform_srt_timestamps(srt, scale=1.001, offset_seconds=-3.0)
    assert "00:00:00,000 --> 00:00:01,004" in out
    # 1800s * 1.001 - 3.0s = 1798.8s = 00:29:58,800
    assert "00:29:58,800 --> 00:30:01,803" in out

    ass_out, cnt = transform_ass_timestamps(
        "[Events]\nDialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,Hi\n",
        scale=1.001,
        offset_seconds=1.5,
    )
    assert cnt == 1
    assert "0:00:02.50,0:00:04.50" in ass_out


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")
def test_detect_srt_audio_offset_ffmpeg_speech_envelope_real_clip(tmp_path: Path):
    """Synthesize a 30s test video with speech-band 1000Hz tone bursts and verify constant offset recovery."""
    video = tmp_path / "ep01.mp4"
    # Bursts at [3-6s], [10-13s], [17-20s], [23-26s], [27-29s]
    expr = (
        "0.4*sin(2*PI*1000*t)*("
        "between(t,3,6)+between(t,10,13)+between(t,17,20)+between(t,23,26)+between(t,27,29)"
        ")"
    )
    proc = subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-v", "error",
            "-f", "lavfi", "-i", "color=c=black:s=160x90:r=10:d=30",
            "-f", "lavfi", "-i", f"aevalsrc='{expr}':s=16000:d=30",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
            str(video),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr

    # Aligned subtitles
    aligned_srt = tmp_path / "ep01_aligned.srt"
    aligned_srt.write_text(
        "1\n00:00:03,000 --> 00:00:06,000\n第一句\n\n"
        "2\n00:00:10,000 --> 00:00:13,000\n第二句\n\n"
        "3\n00:00:17,000 --> 00:00:20,000\n第三句\n\n"
        "4\n00:00:23,000 --> 00:00:26,000\n第四句\n\n"
        "5\n00:00:27,000 --> 00:00:29,000\n第五句\n",
        encoding="utf-8",
    )
    res_ok = me.detect_srt_audio_offset(str(video), str(aligned_srt))
    assert res_ok["status"] == "ok"
    assert abs(res_ok["recommended_offset_seconds"]) <= 0.4
    assert res_ok["needs_calibration"] is False

    # Lagged subtitles (+2.5s late -> needs -2.5s shift)
    lagged_srt = tmp_path / "ep01_lagged.srt"
    lagged_srt.write_text(
        transform_srt_timestamps(aligned_srt.read_text(encoding="utf-8"), offset_seconds=2.5),
        encoding="utf-8",
    )
    res_lag = me.detect_srt_audio_offset(str(video), str(lagged_srt), max_offset_seconds=8.0)
    assert res_lag["status"] == "ok"
    assert -2.9 <= res_lag["recommended_offset_seconds"] <= -2.1
    assert res_lag["needs_calibration"] is True
    assert res_lag["auto_align_safe"] is True


def test_detect_srt_audio_offset_1001_drift_and_mid_cut_detection(tmp_path: Path, monkeypatch):
    """Test 24fps->23.976fps (1.001x) linear drift AND mid-episode cut detection on synthetic 40-min speech envelopes."""
    import random

    rng = random.Random(42)
    fs = 10
    dur_sec = 2400  # 40 min
    n_bins = dur_sec * fs

    # Build realistic irregular subtitle cues across 40 min
    srt_lines = []
    t = 10.0
    idx = 1
    cues = []
    while t < 2340.0:
        d = rng.uniform(1.5, 4.0)
        cues.append((t, t + d))
        srt_lines.append(
            f"{idx}\n{me.ms_to_timestamp(int(t*1000))} --> {me.ms_to_timestamp(int((t+d)*1000))}\n台词{idx}\n"
        )
        idx += 1
        t += d + rng.uniform(1.0, 5.5)

    sub_p = tmp_path / "ep.srt"
    sub_p.write_text("\n".join(srt_lines), encoding="utf-8")
    vid_p = tmp_path / "ep.mp4"
    vid_p.write_bytes(b"fake")

    monkeypatch.setattr(me, "probe_video", lambda _p: {"has_audio": True, "duration_seconds": float(dur_sec), "fps": 25.0})

    # Case 1: Pure 1.001x drift (video audio speech at t * 1.001)
    env_drift = [-0.2] * n_bins
    for st, ed in cues:
        i0 = max(0, min(n_bins, int(round(st * 1.001 * fs))))
        i1 = max(i0, min(n_bins, int(round(ed * 1.001 * fs))))
        for k in range(i0, i1):
            env_drift[k] = 0.6
    monkeypatch.setattr(me, "_extract_speech_envelope_ffmpeg", lambda *a, **kw: list(env_drift))

    res_drift = me.detect_srt_audio_offset(str(vid_p), str(sub_p))
    assert res_drift["status"] == "ok"
    assert abs(res_drift["recommended_scale"] - 1.001) < 1e-5
    assert res_drift["drift_type"] == "24fps_to_23.976fps"
    assert res_drift["recommended_offset_seconds"] == 0.0
    assert res_drift["has_mid_cut"] is False
    assert res_drift["needs_calibration"] is True
    assert res_drift["auto_align_safe"] is True
    assert res_drift["max_window_deviation_seconds"] <= 0.3

    # Case 2: Mid-episode Bilibili 15s cut at 20:00 (1200s): audio after 1200s occurs 15s earlier!
    env_cut = [-0.2] * n_bins
    for st, ed in cues:
        shift = 0.0 if st < 1200.0 else -15.0
        i0 = max(0, min(n_bins, int(round((st + shift) * fs))))
        i1 = max(i0, min(n_bins, int(round((ed + shift) * fs))))
        for k in range(i0, i1):
            env_cut[k] = 0.6
    monkeypatch.setattr(me, "_extract_speech_envelope_ffmpeg", lambda *a, **kw: list(env_cut))

    res_cut = me.detect_srt_audio_offset(str(vid_p), str(sub_p))
    assert res_cut["status"] == "ok"
    assert res_cut["has_mid_cut"] is True
    assert res_cut["auto_align_safe"] is False
    assert res_cut["needs_calibration"] is True
    assert any(abs(c["jump_seconds"] + 15.0) <= 1.0 for c in res_cut["suspected_cuts"])


def test_split_episode_scale_and_mid_cut_gates_parity(tmp_path: Path):
    """Both film_narration_cli and worker_tools_template must block on unapplied 1.001x scale or mid-cut in stage1_prep_manifest.json."""
    sub_p = tmp_path / "combined_subtitles.txt"
    sub_p.write_text(
        "# 视频 1: ep01.mp4\n\n"
        "1\n00:00:10,000 --> 00:00:14,000\n第一句。\n\n"
        "2\n00:40:00,000 --> 00:40:04,000\n结尾句。\n",
        encoding="utf-8",
    )
    manifest_p = tmp_path / "stage1_prep_manifest.json"
    manifest_p.write_text(
        json.dumps(
            {
                "status": "ok",
                "srt_offset_estimate": {
                    "status": "ok",
                    "recommended_offset_seconds": 0.0,
                    "recommended_scale": 1.001,
                    "drift_type": "24fps_to_23.976fps",
                    "has_mid_cut": False,
                    "needs_calibration": True,
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    for script in (WORKER_TOOLS, CLI_SCRIPT):
        rc_blk, res_blk = _run_py(
            script, "split-episode",
            "--subtitles", str(sub_p),
            "--output-dir", str(tmp_path / f"blk_{script.stem}"),
            cwd=tmp_path,
        )
        assert rc_blk == 1
        assert res_blk["code"] == "SUBTITLE_OFFSET_UNAPPLIED"
        assert abs(res_blk["detected_scale"] - 1.001) < 1e-6
        assert "--apply-scale 1.001000" in res_blk["hint"]

        rc_ok, res_ok = _run_py(
            script, "split-episode",
            "--subtitles", str(sub_p),
            "--output-dir", str(tmp_path / f"cal_{script.stem}"),
            "--apply-scale", "1.001",
            cwd=tmp_path,
        )
        assert rc_ok == 0, res_ok
        assert abs(res_ok["applied_scale"] - 1.001) < 1e-6
        cal_txt = Path(res_ok["calibrated_subtitles_path"]).read_text(encoding="utf-8")
        assert "00:40:02,400 --> 00:40:06,404" in cal_txt

    # Verify applied_srt_scale in manifest satisfies gate without false blocking
    manifest_p.write_text(
        json.dumps(
            {
                "status": "ok",
                "applied_srt_scale": 1.001,
                "srt_offset_applied": True,
                "srt_offset_estimate": {
                    "recommended_offset_seconds": 0.0,
                    "recommended_scale": 1.001,
                    "needs_calibration": True,
                    "auto_applied": True,
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    rc_pass, res_pass = _run_py(
        WORKER_TOOLS, "split-episode",
        "--subtitles", str(sub_p),
        "--output-dir", str(tmp_path / "already_applied"),
        cwd=tmp_path,
    )
    assert rc_pass == 0, res_pass


def test_cli_batch_calibrate_subtitles_and_docs_e16(tmp_path: Path):
    media_dir = tmp_path / "season1"
    media_dir.mkdir()
    for ep in (1, 2):
        p = media_dir / f"Show.S01E0{ep}.ass"
        body = (
            "[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            "Dialogue: 0,0:30:00.00,0:30:04.00,Default,,0,0,0,,测试字幕\n"
        )
        if ep == 2:
            p.write_bytes(body.encode("utf-16"))
        else:
            p.write_text(body, encoding="utf-8-sig")

    rc, res = _run_py(
        CLI_SCRIPT, "calibrate-subtitles",
        "--dir", str(media_dir),
        "--scale", "1.001",
        cwd=tmp_path,
    )
    assert rc == 0, res
    assert res["calibrated_count"] == 2
    assert (media_dir / "_sub_backup" / "Show.S01E02.ass").exists()
    assert detect_subtitle_encoding(media_dir / "Show.S01E02.ass") == "utf-8"
    assert "0:30:01.80,0:30:05.80" in (media_dir / "Show.S01E02.ass").read_text(encoding="utf-8")

    # Docs & SOP checks
    pb = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "troubleshooting-and-best-practices.md").read_text(
        encoding="utf-8"
    )
    skill_md = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "SKILL.md").read_text(encoding="utf-8")
    agents_md = (PLUGIN_ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert "**E16**" in pb
    assert "audit-subtitles" in skill_md and "calibrate-subtitles" in skill_md
    assert "audit-subtitles" in agents_md and "--apply-scale" in agents_md
