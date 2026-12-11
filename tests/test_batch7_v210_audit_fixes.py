#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Regression tests for Batch 7 (v2.10.0 Audit Fixes & Opt-In Subtitle-Mask Policy):
1. P0-1: Zero-drift contiguous contact-sheet extraction (exact match vs -ss) + lossless PNG preservation
2. P0-2: Explicit is_ost1 masking (--no-subtitles --subtitle-mask still masks OST=0, skips OST=1; Two-Pass enable)
3. P0-3: Pixel-value --subtitle-mask-y / --subtitle-mask-height normalization
4. P0-4: --sample-fps 0 not overridden back to 3.0 in detect-scenes & stage1-prep
5. P0-5: Spaceless Chinese hardcoded subtitle parsing & yes > no merge parity (CLI & worker_tools)
6. P1-1: VF parser word-boundary protection (LOKI/BYPASS), SKIP parity, and auxiliary table skipping
7. P1-2: check-shard non-first shard OST=1 allowed, _id<=5 write_range enforced, malformed JSON + --copy safe
8. P1-3: slice-verify partial mode requested_clip_ids completeness parity (CLI & worker_tools)
9. P1-4: MiMo TTS routed through _retry_tts (retries=0 runs once; HTTP 401/403 fail fast)
10. P1-5/P1-6/P2-2/P3-1: Opt-in default-OFF subtitle mask, --no-subtitle-mask-all, multi-ep recheck cue isolation,
    telemetry voice_rate forwarding, CLI assemble-visual-notes, and docs/version 2.10.0 parity
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import film_narration_cli as cli_mod  # noqa: E402
import media_engine as media_mod  # noqa: E402
import tts_engine as tts_mod  # noqa: E402

WORKER_TOOLS = SCRIPTS_DIR / "worker_tools_template.py"


def _run_wt(*args: str, cwd: Path) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(WORKER_TOOLS), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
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


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_v210_fast_contiguous_contact_sheets_zero_timestamp_drift_and_png_lossless(tmp_path: Path):
    src_v = tmp_path / "drift_test.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "testsrc2=d=8:r=25:s=160x90",
            "-c:v", "libx264", "-g", "25", "-pix_fmt", "yuv420p", str(src_v),
        ],
        capture_output=True,
        check=True,
    )

    # Compare contiguous interval=1.5 PNG sheet vs explicit exact timestamps PNG sheet:
    # Since both use lossless PNG and identical timestamps, the output sheets must have identical frame pixels!
    out_fast = tmp_path / "fast_png"
    out_seek = tmp_path / "seek_png"
    s_fast = media_mod.extract_contact_sheets(
        str(src_v), str(out_fast),
        interval_seconds=1.5, start_seconds=1.0, end_seconds=5.5,
        cols=2, rows=2, tile_width=160, image_format="png", max_workers=2,
    )
    s_seek = media_mod.extract_contact_sheets(
        str(src_v), str(out_seek),
        timestamps=[1.0, 2.5, 4.0, 5.5],
        cols=2, rows=2, tile_width=160, image_format="png", max_workers=2,
    )
    assert len(s_fast) == 1 and len(s_seek) == 1
    assert s_fast[0]["timestamps"] == [1.0, 2.5, 4.0, 5.5]
    # Bit-for-bit identical decoded RGB/YUV frame hash proves zero +iv/2 timestamp drift AND lossless PNG pipeline!
    def _frame_md5(img_path: str) -> str:
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", img_path, "-f", "framemd5", "-"],
            capture_output=True, text=True, check=True,
        )
        return [ln for ln in proc.stdout.splitlines() if not ln.startswith("#")][0]

    assert _frame_md5(s_fast[0]["sheet_path"]) == _frame_md5(s_seek[0]["sheet_path"])


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_v210_detect_scenes_sample_fps_zero_not_overridden(tmp_path: Path):
    src_v = tmp_path / "scene_zero.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=red:s=160x90:d=1.5:r=25",
            "-f", "lavfi", "-i", "color=c=green:s=160x90:d=1.5:r=25",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_v),
        ],
        capture_output=True,
        check=True,
    )
    rc, res = _run_cli(
        "detect-scenes", "--video", str(src_v), "--sample-fps", "0", "--compact",
        cwd=tmp_path,
    )
    assert rc == 0, res
    assert res["sample_fps"] == 0.0


def test_v210_subtitle_mask_pixel_values_opt_in_policy_and_is_ost1(tmp_path: Path):
    # 1. Pixel values > 1.0 normalize cleanly against video height (e.g. 4K 2160p)
    mx, my, mw, mh, blur = media_mod._resolve_subtitle_mask_geometry(
        3840, 2160, mask_y=1620.0, mask_height=324.0,
    )
    assert my == int(2160 * (1620.0 / 2160.0))  # 0.75 -> 1620
    assert mh == int(2160 * (324.0 / 2160.0))   # 0.15 -> 324
    assert blur == 36

    # 2. --no-subtitles (clip_ass_path=None) + --subtitle-mask STILL masks OST=0 when is_ost1=False,
    #    and skips OST=1 when is_ost1=True (unless subtitle_mask_ost1=True)
    cfg = {
        "width": 1920, "height": 1080,
        "subtitle_enabled": False,
        "subtitle_mask_enabled": True,
        "subtitle_mask_ost1": False,
    }
    args_ost0, map_ost0 = media_mod._build_clip_video_filter_args(
        "scale=1920:1080", single_pass_cfg=cfg, clip_ass_path=None, is_ost1=False,
    )
    assert args_ost0[0] == "-filter_complex" and "boxblur=" in args_ost0[1]
    assert map_ost0 == "[vout]"

    args_ost1, map_ost1 = media_mod._build_clip_video_filter_args(
        "scale=1920:1080", single_pass_cfg=cfg, clip_ass_path=None, is_ost1=True,
    )
    assert args_ost1[0] == "-vf" and "boxblur" not in args_ost1[1]
    assert map_ost1 == "0:v:0"

    # 3. Opt-in policy: even when series_profile has subtitle_mask_enabled=True AND visual_verification has yes,
    #    omitted --subtitle-mask keeps mask OFF by default; --no-subtitle-mask-all works on both parsers.
    script_p = tmp_path / "script.json"
    script_p.write_text("[]", encoding="utf-8")
    (tmp_path / "visual_verification.md").write_text("- **Hardcoded Subtitles**: 有中英双语硬字幕\n", encoding="utf-8")
    sp = tmp_path / "series_profile.json"
    sp.write_text(json.dumps({"render_options": {"subtitle_mask_enabled": True, "subtitle_mask_all": True}}), encoding="utf-8")

    parser = cli_mod.build_parser()
    ns_default = parser.parse_args([
        "render", "--script", str(script_p), "--videos", str(tmp_path / "v.mp4"),
        "--series-profile", str(sp),
    ])
    gate_def = cli_mod._resolve_effective_subtitle_mask(ns_default, script_p, tmp_path / "work")
    assert gate_def["enabled"] is False
    assert gate_def["subtitle_mask_all"] is False
    assert gate_def["hardcoded_detected"] is True
    assert gate_def["reason"] == "default_off"

    ns_clear_all = parser.parse_args([
        "series-profile", "save", "--path", str(sp), "--no-subtitle-mask-all",
    ])
    assert ns_clear_all.subtitle_mask_all is False


def test_v210_hardcoded_subtitles_cjk_no_space_and_yes_dominates_no_parity(tmp_path: Path):
    script = [
        {"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:10,000-00:00:14,000", "picture": "a", "narration": "句一。", "OST": 0},
        {"_id": 2, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:15,000-00:00:19,000", "picture": "b", "narration": "句二。", "OST": 0},
    ]
    sp = tmp_path / "script.json"
    sp.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

    # Part 1 reports no (spaceless Chinese + fullwidth colon); Part 2 reports yes (spaceless Chinese)
    p1 = tmp_path / "vf_part_1.md"
    p1.write_text(
        "- **Hardcoded Subtitles**：无硬字幕\n\n"
        "| _id | OST | Status | Observed Scene | Issue & Suggested Action |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 1 | 0 | PASS | 开场 | - |\n",
        encoding="utf-8",
    )
    p2 = tmp_path / "vf_part_2.md"
    p2.write_text(
        "- **Hardcoded Subtitles**: 有中英双语硬字幕\n\n"
        "| _id | OST | Status | Observed Scene | Issue & Suggested Action |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 2 | 0 | SKIP | 跳过片段 | - |\n",
        encoding="utf-8",
    )

    for runner in (_run_cli, _run_wt):
        out_md = tmp_path / f"vf_{runner.__name__}.md"
        rc, res = runner(
            "assemble-vf-report",
            "--parts", str(p1), str(p2),
            "--script", str(sp),
            "--output", str(out_md),
            cwd=tmp_path,
        )
        assert rc == 0, res
        assert res["hardcoded_subtitles"] == "yes"
        assert res["mismatched_count"] == 0
        assert res["passed_count"] == 2

        # Also test assemble-visual-notes parity on BOTH CLI and worker_tools
        vn_out = tmp_path / f"vn_{runner.__name__}.md"
        rc_vn, res_vn = runner(
            "assemble-visual-notes",
            "--parts", str(p1), str(p2),
            "--output", str(vn_out),
            cwd=tmp_path,
        )
        assert rc_vn == 0, res_vn
        assert res_vn["hardcoded_subtitles"] == "yes"


def test_v210_vf_parser_word_boundary_loki_bypass_and_aux_table_parity(tmp_path: Path):
    # 1. Word-boundary rejection: "LOKI" contains "OK", "BYPASS" contains "PASS" -> both MUST fail!
    for bad_token in ("LOKI", "BYPASS"):
        vf_bad = tmp_path / f"vf_{bad_token}.md"
        vf_bad.write_text(
            "| _id | OST | Status | Observed Scene | Action |\n"
            "| --- | --- | --- | --- | --- |\n"
            f"| 1 | 0 | {bad_token} | 画面 | 无 |\n",
            encoding="utf-8",
        )
        for runner in (_run_cli, _run_wt):
            rc, res = runner(
                "assemble-vf-report", "--parts", str(vf_bad),
                "--output", str(tmp_path / f"bad_{bad_token}_{runner.__name__}.md"),
                cwd=tmp_path,
            )
            assert rc != 0, f"{runner.__name__} wrongly accepted {bad_token}: {res}"
            assert res["error_code"] == "VF_TABLE_PARSE_ERROR"

    # 2. Auxiliary non-VF table in the same report must NOT crash or clobber col_map
    vf_aux = tmp_path / "vf_aux.md"
    vf_aux.write_text(
        "- Hardcoded Subtitles: no\n\n"
        "| _id | OST | Status | Observed Scene | Action |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 1 | 0 | PASS | 正确 | - |\n\n"
        "### 附表：时间参考\n"
        "| Clip | Timestamp | Notes |\n"
        "| --- | --- | --- |\n"
        "| 1 | 00:00:10-00:00:14 | 仅参考 |\n",
        encoding="utf-8",
    )
    for runner in (_run_cli, _run_wt):
        rc, res = runner(
            "assemble-vf-report", "--parts", str(vf_aux),
            "--output", str(tmp_path / f"aux_{runner.__name__}.md"),
            cwd=tmp_path,
        )
        assert rc == 0, res
        assert res["passed_count"] == 1
        assert res["mismatched_count"] == 0


def test_v210_check_shard_non_first_shard_ost1_write_range_and_malformed_json(tmp_path: Path):
    # 1. Shard 2 (write_range starts at 00:12:00) starting with OST=1 must PASS,
    #    AND clip _id=2 outside write_range must be caught (not exempted by cid <= 5!).
    part2_ok = tmp_path / "part2_ok.json"
    part2_ok.write_text(json.dumps([
        {"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:12:05,000-00:12:10,000", "picture": "原声开场", "narration": "播放原片+1", "OST": 1},
        {"_id": 2, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:12:12,000-00:12:18,000", "picture": "解说镜头", "narration": "第二分片正常解说句子内容。", "OST": 0},
    ], ensure_ascii=False), encoding="utf-8")
    rc_ok, res_ok = _run_wt(
        "check-shard", "--script", str(part2_ok),
        "--write-range", "00:12:00,000-00:24:00,000", cwd=tmp_path,
    )
    assert rc_ok == 0 and res_ok["valid"] is True, res_ok

    part2_drift = tmp_path / "part2_drift.json"
    part2_drift.write_text(json.dumps([
        {"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:05:00,000-00:05:06,000", "picture": "越界前段", "narration": "越界到第一分片的解说词。", "OST": 0},
    ], ensure_ascii=False), encoding="utf-8")
    rc_dr, res_dr = _run_wt(
        "check-shard", "--script", str(part2_drift),
        "--write-range", "00:12:00,000-00:24:00,000", cwd=tmp_path,
    )
    assert rc_dr == 0 and res_dr["valid"] is False
    assert any("WRITE_RANGE_OUT_OF_BOUNDS" in e for e in res_dr["errors"])

    # 2. Malformed JSON item + --copy must produce structured validation error (never crash with traceback)
    bad_json = tmp_path / "bad_item.json"
    bad_json.write_text(json.dumps([
        "not_a_dict",
        {"_id": 2, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:10,000-00:00:15,000", "picture": "a", "narration": "文案。", "OST": "bad"},
    ], ensure_ascii=False), encoding="utf-8")
    copy_p = tmp_path / "copy.txt"
    copy_p.write_text("文案。\n", encoding="utf-8")
    rc_bad, res_bad = _run_wt("check-shard", "--script", str(bad_json), "--copy", str(copy_p), cwd=tmp_path)
    assert rc_bad == 0
    assert res_bad["valid"] is False
    assert len(res_bad["errors"]) >= 2


def test_v210_slice_verify_partial_missing_requested_ids_parity(tmp_path: Path):
    script = [
        {"_id": i, "video_id": 1, "video_name": "ep.mp4", "timestamp": f"00:00:{i*5:02d},000-00:00:{i*5+4:02d},000", "picture": f"p{i}", "narration": f"第{i}句。", "OST": 0}
        for i in range(1, 6)
    ]
    sp = tmp_path / "script.json"
    sp.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

    sdir = tmp_path / "broken_partial"
    sdir.mkdir()
    jpg = sdir / "verify_sheet_001.jpg"
    jpg.write_bytes(b"fake")
    # Manifest promises [2, 4, 5] but sheet only covers [2] -> both CLI and worker_tools MUST fail!
    (sdir / "verify_manifest.json").write_text(
        json.dumps({
            "partial": True,
            "requested_clip_ids": [2, 4, 5],
            "sheets": [{"sheet_path": str(jpg), "clips": [{"_id": 2}]}],
        }),
        encoding="utf-8",
    )

    for runner in (_run_cli, _run_wt):
        rc, res = runner(
            "slice-verify",
            "--script", str(sp),
            "--sheets-dir", str(sdir),
            "--output-dir", str(tmp_path / f"out_{runner.__name__}"),
            cwd=tmp_path,
        )
        assert rc != 0, f"{runner.__name__} should have rejected missing requested_clip_ids: {res}"


def test_v210_mimo_tts_retries_zero_and_4xx_fast_fail(tmp_path: Path, monkeypatch):
    # 1. HTTP 401 must fail fast with 1 attempt (zero retries / zero sleep)
    calls = {"count": 0}
    sleeps = []

    def fake_post_401(url, **kwargs):
        calls["count"] += 1
        resp = MagicMock()
        resp.status_code = 401
        err = requests.HTTPError("401 Unauthorized", response=resp)
        resp.raise_for_status.side_effect = err
        return resp

    monkeypatch.setattr(tts_mod.requests, "post", fake_post_401)
    monkeypatch.setattr(tts_mod.time, "sleep", lambda d: sleeps.append(d))

    with pytest.raises(requests.HTTPError):
        tts_mod.synthesize_tts(
            text="测试文案",
            output_file=tmp_path / "out_401.mp3",
            engine_id="mimo_tts",
            voice_name="白桦",
            options={"api_key": "sk-test", "retries": 3},
        )
    assert calls["count"] == 1
    assert sleeps == []

    # 2. retries=0 on transient 500 must run exactly 1 attempt (not falsy-overridden to 3!)
    calls["count"] = 0

    def fake_post_500(url, **kwargs):
        calls["count"] += 1
        resp = MagicMock()
        resp.status_code = 500
        err = requests.HTTPError("500 Server Error", response=resp)
        resp.raise_for_status.side_effect = err
        return resp

    monkeypatch.setattr(tts_mod.requests, "post", fake_post_500)
    with pytest.raises(requests.HTTPError):
        tts_mod.synthesize_tts(
            text="测试文案",
            output_file=tmp_path / "out_500.mp3",
            engine_id="mimo_tts",
            voice_name="白桦",
            options={"api_key": "sk-test", "retries": 0},
        )
    assert calls["count"] == 1
    assert sleeps == []


def test_v210_multi_episode_recheck_cue_isolation_and_telemetry_voice_rate(tmp_path: Path, monkeypatch):
    # 1. compute_render_telemetry respects explicit voice_rate
    script_items = [
        {"_id": 1, "timestamp": "00:00:00,000-00:00:10,000", "OST": 0, "narration": "一二三四五六七八九十一二三四五六七八九十"},  # 20 chars
        {"_id": 2, "timestamp": "00:00:10,000-00:00:15,000", "OST": 1, "narration": "播放原片+2"},  # 5s
    ]
    clip_manifest = [
        {"_id": 1, "ost": 0, "duration_ms": 4000, "tts_dur_ms": 4000, "freeze_pad_ms": 0, "narration": script_items[0]["narration"]},
        {"_id": 2, "ost": 1, "duration_ms": 5000, "tts_dur_ms": 0, "freeze_pad_ms": 0, "narration": "播放原片+2"},
    ]
    tel_10 = media_mod.compute_render_telemetry(script_items, clip_manifest, voice_rate=1.0)
    tel_14 = media_mod.compute_render_telemetry(script_items, clip_manifest, voice_rate=1.4)
    # At faster speech rate (1.4x), OST=0 trims shorter, so post-trim OST=1% MUST be strictly higher than at 1.0x!
    assert tel_14["ost_ratio_post_trim_predicted"] > tel_10["ost_ratio_post_trim_predicted"]

    # 2. batch_extract_recheck_sheets passes distinct video_id per episode
    ep1 = tmp_path / "ep01.mp4"
    ep2 = tmp_path / "ep02.mp4"
    ep1.write_bytes(b"")
    ep2.write_bytes(b"")
    subs = tmp_path / "combined_subtitles.txt"
    subs.write_text(
        "# 视频 1: ep01.mp4\n\n1\n00:00:05,000 --> 00:00:08,000\n第一集台词\n\n"
        "# 视频 2: ep02.mp4\n\n1\n00:00:05,000 --> 00:00:08,000\n第二集台词\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(media_mod, "probe_video", lambda p: {
        "path": str(p), "duration_seconds": 60.0, "width": 640, "height": 360, "fps": "25/1", "has_audio": False,
    })
    captured_vids = []

    def fake_extract(video_path, output_dir, **kwargs):
        captured_vids.append((Path(video_path).name, kwargs.get("video_id")))
        return [{"sheet_path": str(Path(output_dir) / "sheet_001.jpg")}]

    monkeypatch.setattr(media_mod, "extract_contact_sheets", fake_extract)
    media_mod.batch_extract_recheck_sheets(
        str(ep1),
        [
            {"name": "w_ep2", "video": str(ep2), "start": 4.0, "end": 10.0, "interval": 1.5, "clip_ids": [10]},
            {"name": "w_ep1", "video": str(ep1), "start": 4.0, "end": 10.0, "interval": 1.5, "clip_ids": [1]},
        ],
        str(tmp_path / "rc_out"),
        subtitles_path=str(subs),
    )
    assert ("ep02.mp4", 2) in captured_vids
    assert ("ep01.mp4", 1) in captured_vids


def test_v210_docs_and_version_parity():
    plugin_ver = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
    pyproj_txt = (PLUGIN_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    wt_txt = WORKER_TOOLS.read_text(encoding="utf-8")
    skill_txt = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "SKILL.md").read_text(encoding="utf-8")
    readme_zh = (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")
    readme_en = (PLUGIN_ROOT / "README_EN.md").read_text(encoding="utf-8")
    voice_doc = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "voice-config.md").read_text(encoding="utf-8")

    assert plugin_ver == "2.11.0"
    assert 'version = "2.11.0"' in pyproj_txt
    assert 'WORKER_TOOLS_VERSION = "2.11.0"' in wt_txt
    assert "v2.11.0" in skill_txt
    assert "v2.11.0" in readme_zh and "v2.11.0" in readme_en

    # verify-frames example in SKILL.md must NOT contain nonexistent --sample-fps flag
    m_vf = re.search(r"film-narration verify-frames[\s\S]{0,260}?--compact", skill_txt)
    assert m_vf is not None
    assert "--sample-fps" not in m_vf.group(0)
    assert "±45s" in skill_txt
    assert "±15s" not in skill_txt
    assert "film_narration_cli.py" not in voice_doc
