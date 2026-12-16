#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Unit & CLI integration tests for Batch 6 (v2.6.0 Retrospective-Driven Performance & Reliability Upgrades):
1. Parallel + downsampled `detect_scene_cuts` (`sample_fps=3.0`, chunking > 600s, short fallback)
2. `extract_boundary_prep_sheets` trailing silence/post-credit gap detection (`outro_gap_detected`)
3. `_min_validator_duration_sec` <-> `validate_narration_script_items` p10_safe_cps closure
4. Header-aware `assemble-vf-report` (3/5/7 cols, VF_TABLE_PARSE_ERROR hard fail, bold/backtick Hardcoded Subtitles) — CLI & _worker_tools parity
5. Partial `slice-verify` support (`partial: true` / `--allow-partial`) — CLI & _worker_tools parity
6. `plan-recheck` shard caps (`<=7` sheets, `<=5` clips, `recommended_waves`) & CPS forwarding
7. 4K subtitle mask geometry (`h=0.18`, scaled blur), `OST=1` default skip + `--subtitle-mask-all`, `build_stage5_render_qa` `[OST=0]` / `[OST=1 原声]` labels
8. Tier-1 `_worker_tools.py` v2.6.0 (`assemble-visual-notes`, `voice-config-show`, `check-shard --subtitles --write-range`, `run-state` hardcoded override)
9. Cross-file documentation consistency (`post_message`, no stale `1.55`/`120k`, `film-script-matcher` tools)
"""

from __future__ import annotations

import json
import os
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


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_v26_detect_scene_cuts_sample_fps_and_chunking(tmp_path: Path):
    src_v = tmp_path / "scene_test.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=red:s=320x180:d=2:r=25",
            "-f", "lavfi", "-i", "color=c=blue:s=320x180:d=2:r=25",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_v),
        ],
        capture_output=True, check=True,
    )
    res = media_mod.detect_scene_cuts(str(src_v), sample_fps=3.0, max_workers=0)
    assert res["sample_fps"] == 3.0
    assert res["chunk_count"] == 1
    assert res["cut_count"] >= 1
    assert any(1.5 <= c["seconds"] <= 2.5 for c in res["cuts"])


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_v26_extract_boundary_prep_sheets_trailing_outro_gap(tmp_path: Path, monkeypatch):
    # Create a tiny 10s dummy video, then mock duration & cues to simulate a 3020s episode
    # with final dialogue ending at 2705s followed by a 310s stylized credits gap + 3015s stinger card.
    src_v = tmp_path / "dummy.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=black:s=320x180:d=2:r=10",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_v),
        ],
        capture_output=True, check=True,
    )
    subs = tmp_path / "subs.txt"
    subs.write_text(
        "# 视频 1: dummy.mp4\n\n"
        "1\n00:00:04,000 --> 00:00:07,000\n第一句开场对白。\n\n"
        "2\n00:45:00,000 --> 00:45:05,000\n最后一句正片台词。\n\n"
        "3\n00:50:15,000 --> 00:50:20,000\n谢谢您莅临时管局。\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(media_mod, "probe_video", lambda _p: {
        "path": str(src_v), "duration_seconds": 3021.0, "width": 320, "height": 180,
        "fps": "25/1", "has_audio": False,
    })
    captured_ranges: list[tuple[float, float]] = []

    def fake_extract_sheets(video_path, output_dir, **kwargs):
        ts = kwargs.get("timestamps") or []
        if ts:
            captured_ranges.append((min(ts), max(ts)))
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        return [{"sheet_path": str(Path(output_dir) / "sheet_001.jpg")}]

    monkeypatch.setattr(media_mod, "extract_contact_sheets", fake_extract_sheets)
    res = media_mod.extract_boundary_prep_sheets(
        str(src_v), str(tmp_path / "b_out"), subtitles_path=str(subs), max_workers=4,
    )
    assert res["outro_gap_detected"] is True
    assert res["last_dialogue_seconds"] == 2705.0
    assert res["outro"]["start"] <= 2690.0
    assert res["outro"]["sheet_count"] <= 6


def test_v26_min_validator_duration_closure_passes_p10_gate(tmp_path: Path):
    subs = tmp_path / "subs.txt"
    subs.write_text("# 视频 1: ep.mp4\n\n1\n00:00:00,000 --> 00:10:00,000\n对白。\n", encoding="utf-8")

    # Test 10..50 chars at 1.2x voice rate: every clip at exact _min_validator_duration_sec must pass!
    items = []
    t_cursor = 10.0
    for idx, n_chars in enumerate([10, 15, 18, 24, 32, 45], start=1):
        min_dur = cli_mod._min_validator_duration_sec(n_chars, voice_rate=1.2)
        s_ms = int(round(t_cursor * 1000))
        e_ms = int(round((t_cursor + min_dur) * 1000))
        nar = "测" * (n_chars - 1) + "。"
        items.append({
            "_id": idx, "video_id": 1, "video_name": "ep.mp4",
            "timestamp": f"{cli_mod.ms_to_timestamp(s_ms)}-{cli_mod.ms_to_timestamp(e_ms)}",
            "picture": f"镜头{idx}", "narration": nar, "OST": 0,
        })
        t_cursor += min_dur + 0.5

    sub_idx = sub_mod.build_subtitle_index(subs.read_text(encoding="utf-8"), ["ep.mp4"])
    val = sub_mod.validate_narration_script_items(
        items, sub_idx, video_paths=["ep.mp4"], voice_rate=1.2,
    )
    assert val.valid is True, f"Expected valid script, got errors: {val.errors}"
    assert val.errors == []


def test_v26_assemble_vf_report_header_aware_hardcoded_and_error_gate(tmp_path: Path):
    script = [
        {"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:10,000-00:00:14,000", "picture": "a", "narration": "句一。", "OST": 0},
        {"_id": 2, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:15,000-00:00:19,000", "picture": "b", "narration": "播放原片+2", "OST": 1},
    ]
    sp = tmp_path / "script.json"
    sp.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

    # 7-col table + bold/backtick Hardcoded Subtitles
    vf_7col = tmp_path / "vf_7.md"
    vf_7col.write_text(
        "- **Hardcoded Subtitles**: `yes` (bottom bilingual)\n\n"
        "| _id | Timestamp | OST | Expected | Visual Match | Hardcoded Sub | Note |\n"
        "| ---: | --- | ---: | --- | :---: | --- | --- |\n"
        "| 1 | 00:00:10-00:00:14 | 0 | 镜头A | MISMATCH | yes | 换到 00:00:20 |\n"
        "| 2 | 00:00:15-00:00:19 | 1 | 原声B | PASS | yes | OK |\n",
        encoding="utf-8",
    )

    for runner in (_run_cli, _run_wt):
        out_md = tmp_path / f"out_{runner.__name__}.md"
        rc, res = runner(
            "assemble-vf-report",
            "--parts", str(vf_7col),
            "--script", str(sp),
            "--output", str(out_md),
            cwd=tmp_path,
        )
        assert rc == 0, res
        assert res["hardcoded_subtitles"] == "yes"
        assert res["mismatched_ids"] == [1]
        assert res["passed_count"] == 1

        # Self-referencing the generated bold report with a 3-col recheck must preserve hardcoded_subtitles='yes'
        vf_3col = tmp_path / "vf_3.md"
        vf_3col.write_text(
            "| _id | Verdict | Notes |\n"
            "| ---: | :---: | :--- |\n"
            "| 1 | PASS | fixed cleanly |\n",
            encoding="utf-8",
        )
        out2 = tmp_path / f"out2_{runner.__name__}.md"
        rc2, res2 = runner(
            "assemble-vf-report",
            "--prev-report", str(out_md),
            "--recheck", str(vf_3col),
            "--script", str(sp),
            "--output", str(out2),
            cwd=tmp_path,
        )
        assert rc2 == 0, res2
        assert res2["hardcoded_subtitles"] == "yes"
        assert res2["passed_count"] == 2
        assert res2["mismatched_count"] == 0

        # Corrupted status column (e.g. OST number 0/1 in status cell) must FAIL with VF_TABLE_PARSE_ERROR
        vf_bad = tmp_path / "vf_bad.md"
        vf_bad.write_text(
            "| _id | OST | Status | Observed | Action |\n"
            "| ---: | ---: | :---: | :--- | :--- |\n"
            "| 1 | 0 | 0 | wrong col | bad |\n",
            encoding="utf-8",
        )
        rc_bad, res_bad = runner(
            "assemble-vf-report",
            "--parts", str(vf_bad),
            "--output", str(tmp_path / "bad.md"),
            cwd=tmp_path,
        )
        assert rc_bad != 0
        assert (res_bad.get("error_code") or res_bad.get("code")) == "VF_TABLE_PARSE_ERROR"


def test_v26_slice_verify_partial_manifest_parity(tmp_path: Path):
    script = [
        {"_id": i, "video_id": 1, "video_name": "ep.mp4", "timestamp": f"00:00:{i*5:02d},000-00:00:{i*5+4:02d},000", "picture": f"p{i}", "narration": f"第{i}句。", "OST": 0}
        for i in range(1, 7)
    ]
    sp = tmp_path / "script.json"
    sp.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

    sdir = tmp_path / "partial_sheets"
    sdir.mkdir()
    jpg = sdir / "verify_sheet_001.jpg"
    jpg.write_bytes(b"fake")
    (sdir / "verify_manifest.json").write_text(
        json.dumps({
            "partial": True,
            "requested_clip_ids": [2, 5],
            "sheets": [{"sheet_path": str(jpg), "clips": [{"_id": 2}, {"_id": 5}]}],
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
        assert rc == 0, res
        assert res["shard_count"] == 1
        assert res["shards"][0]["clip_ids"] == [2, 5]


def test_v26_plan_recheck_shard_caps_and_waves(tmp_path: Path):
    # 12 well-separated mismatched clips -> capped at <=7 sheets & <=5 clips per shard, with waves <= 4
    items = []
    mids = []
    for k in range(12):
        cid = k + 1
        base = 30 + k * 90
        items.append({
            "_id": cid, "video_id": 1, "video_name": "ep.mp4",
            "timestamp": f"00:{base // 60:02d}:{base % 60:02d},000-00:{(base + 3) // 60:02d}:{(base + 3) % 60:02d},000",
            "picture": f"镜头{cid}", "narration": "测试十二个字片段内容。", "OST": 0,
        })
        mids.append(cid)
    sp = tmp_path / "script.json"
    sp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    rc, res = _run_cli(
        "plan-recheck",
        "--script", str(sp),
        "--video", str(tmp_path / "missing.mp4"),
        "--clip-ids", ",".join(str(x) for x in mids),
        "--max-workers", "4",
        "--output-dir", str(tmp_path / "pr_out"),
        cwd=tmp_path,
    )
    assert rc == 0, res
    assert all(sh["sheet_count"] <= 7 for sh in res["shards"])
    assert all(len(sh["clip_ids"]) <= 5 for sh in res["shards"])
    assert len(res["shards"]) >= 3
    if res["shard_count"] > 4:
        assert all(len(w) <= 4 for w in res["recommended_waves"])
    shard1 = json.loads(Path(res["shards"][0]["shard_json"]).read_text(encoding="utf-8"))
    assert "pacing_rule_hint" in shard1


def test_v26_4k_mask_geometry_ost1_skip_and_qa_labels(tmp_path: Path):
    # 1. Geometry at 4K defaults to y=0.78, h=0.18, blur=36
    mx, my, mw, mh, blur = media_mod._resolve_subtitle_mask_geometry(3840, 2160)
    assert my == int(2160 * 0.78)
    assert mh == int(2160 * 0.18)
    assert blur == 36

    # 2. OST=1 (clip_ass_path=None) skips mask by default unless subtitle_mask_ost1=True
    cfg_default = {
        "width": 3840, "height": 2160, "subtitle_enabled": True,
        "subtitle_mask_enabled": True, "subtitle_mask_ost1": False,
    }
    args_ost1, map_ost1 = media_mod._build_clip_video_filter_args("scale=3840:2160", single_pass_cfg=cfg_default, clip_ass_path=None)
    assert args_ost1[0] == "-vf" and "boxblur" not in args_ost1[1]
    assert map_ost1 == "0:v:0"

    cfg_all = dict(cfg_default, subtitle_mask_ost1=True)
    args_all, map_all = media_mod._build_clip_video_filter_args("scale=3840:2160", single_pass_cfg=cfg_all, clip_ass_path=None)
    assert args_all[0] == "-filter_complex" and "boxblur=36:1" in args_all[1]
    assert map_all == "[vout]"

    ass_p = tmp_path / "c.ass"
    ass_p.write_text("[Script Info]\n", encoding="utf-8")
    args_ost0, _ = media_mod._build_clip_video_filter_args("scale=3840:2160", single_pass_cfg=cfg_default, clip_ass_path=ass_p)
    assert args_ost0[0] == "-filter_complex" and "boxblur=36:1" in args_ost0[1]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_v26_stage5_qa_emits_ost_labels(tmp_path: Path):
    src_v = tmp_path / "qa_v.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=navy:s=640x360:d=4:r=25", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(src_v)],
        capture_output=True, check=True,
    )
    clip_manifest = [
        {"_id": 1, "ost": 0, "duration_ms": 2000},
        {"_id": 2, "ost": 1, "duration_ms": 2000},
    ]
    res = media_mod.build_stage5_render_qa(
        str(src_v), str(tmp_path / "qa_out"), clip_manifest=clip_manifest, sample_count=4,
    )
    assert "sampled_frames" in res and len(res["sampled_frames"]) >= 2
    osts = {f["ost"] for f in res["sampled_frames"]}
    assert osts == {0, 1}
    assert any(f["note"] == "original_sound" for f in res["sampled_frames"])


def test_v26_worker_tools_new_subcommands_and_run_state_override(tmp_path: Path):
    # 1. Version check
    env = {**os.environ, "PYTHONPATH": str(SCRIPTS_DIR)}
    proc_v = subprocess.run([sys.executable, "-m", "narration_core", "--version"], capture_output=True, text=True, check=True, env=env)
    assert NARRATION_CORE_VERSION in proc_v.stdout

    # 2. assemble-visual-notes
    p1 = tmp_path / "vc_boundary.md"
    p1.write_text("- **Hardcoded Subtitles**: `yes` (bilingual bottom)\n", encoding="utf-8")
    p2 = tmp_path / "vc_overview_1.md"
    p2.write_text("## 画面概览\n洛基被 TVA 押送。\n", encoding="utf-8")
    vn_out = tmp_path / "visual_notes.md"
    rc_vn, res_vn = _run_wt("assemble-visual-notes", "--parts", str(p1), str(p2), "--output", str(vn_out), "--exclude-ranges", "0-2,68-112", cwd=tmp_path)
    assert rc_vn == 0 and res_vn["hardcoded_subtitles"] == "yes"
    assert "Hardcoded Subtitles: yes" in vn_out.read_text(encoding="utf-8") or "**Hardcoded Subtitles**: yes" in vn_out.read_text(encoding="utf-8")

    # 3. voice-config-show redacts secret
    prof = tmp_path / "voice_config.toml"
    prof.write_text(
        '[active]\ntts_engine = "mimo_tts"\nvoice_name = "白桦"\n\n[engines.mimo_tts]\napi_key = "sk-1234567890abcdef"\n',
        encoding="utf-8",
    )
    rc_vc, res_vc = _run_wt("voice-config-show", "--profile", str(prof), cwd=tmp_path)
    assert rc_vc == 0 and res_vc["exists"] is True
    assert res_vc["profile"]["engines"]["mimo_tts"]["api_key"] == "sk-***def"

    # 4. check-shard accepts --subtitles & --write-range
    subs = tmp_path / "subs.txt"
    subs.write_text("# 视频 1: ep.mp4\n\n1\n00:00:10,000 --> 00:00:20,000\n对白。\n", encoding="utf-8")
    part_json = tmp_path / "script_part1.json"
    part_json.write_text(json.dumps([
        {"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:10,000-00:00:15,000", "picture": "a", "narration": "第一句解说词。", "OST": 0}
    ], ensure_ascii=False), encoding="utf-8")
    rc_cs, res_cs = _run_wt(
        "check-shard", "--script", str(part_json), "--subtitles", str(subs),
        "--write-range", "00:00:00,000-00:12:00,000", cwd=tmp_path,
    )
    assert rc_cs == 0 and res_cs["valid"] is True

    # 5. run-state save records hardcoded subtitle informational note without forcing mask override
    sp = tmp_path / "series_profile.json"
    sp.write_text(json.dumps({"render_options": {"subtitle_mask_enabled": False, "tts_engine": "mimo_tts", "voice_name": "白桦", "voice_rate": 1.2}}), encoding="utf-8")
    rs = tmp_path / "run_state.json"
    rc_rs, res_rs = _run_wt(
        "run-state", "save", "--path", str(rs), "--work-dir", str(tmp_path),
        "--visual-notes", str(vn_out), "--series-profile", str(sp),
        "--ost-ratio", "30%", "--quality", "2160p", "--render-notes", "原分辨率尽量无损",
        cwd=tmp_path,
    )
    assert rc_rs == 0
    handoff_txt = Path(res_rs["handoff_path"]).read_text(encoding="utf-8")
    assert "override series_profile=False" not in handoff_txt
    assert "默认不遮罩原字幕" in handoff_txt
    assert "30%" in handoff_txt and "2160p" in handoff_txt


def test_v26_cross_doc_consistency():
    workers_dir = PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "workers"
    base_txt = (workers_dir / "_worker_base.md").read_text(encoding="utf-8")
    assert "post_message" in base_txt

    sm_txt = (workers_dir / "script-matcher.md").read_text(encoding="utf-8")
    assert "<= 1.55" not in sm_txt
    assert "check-shard" in sm_txt
    assert "解说字数 / 5" not in sm_txt

    mr_txt = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "model-routing.md").read_text(encoding="utf-8")
    tb_txt = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "troubleshooting-and-best-practices.md").read_text(encoding="utf-8")
    assert "120k" not in mr_txt and "120k" not in tb_txt
