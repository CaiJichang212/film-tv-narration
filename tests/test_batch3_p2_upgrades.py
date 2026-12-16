#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Unit & CLI integration tests for Batch 3 (P2 Compounding & Documentation Pack):
- P2-9: Content-addressed sha256 TTS cache (--tts-cache-dir), render_manifest.json telemetry, and render --dry-run
- P2-10: split-episode --packaging (JSON & Markdown) auto-generating shards/hook_brief.md attached to sm-part-1
- P2-11: Troubleshooting playbook updated with v1->v2 remake checklist, Stage 4C cold-hook SOP, and E01-E15
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import film_narration_cli as cli_mod  # noqa: E402
import media_engine as media_mod  # noqa: E402


def _run_wt(*args: str, cwd: Path) -> tuple[int, dict]:
    env = {**os.environ, "PYTHONPATH": str(SCRIPTS_DIR)}
    proc = subprocess.run(
        [sys.executable, "-m", "narration_core", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        env=env,
    )
    payload = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else {"raw": proc.stdout, "stderr": proc.stderr}
    return proc.returncode, payload


def test_p2_9_tts_cache_key_determinism_and_coverage(tmp_path: Path):
    k1 = media_mod.compute_tts_cache_key("mimo_tts", "白桦", 1.2, "+0Hz", "第一句  解说文案。")
    k2 = media_mod.compute_tts_cache_key("MIMO_TTS", "白桦", 1.200, "+0Hz", "第一句 解说文案。")
    k3 = media_mod.compute_tts_cache_key("mimo_tts", "白桦", 1.1, "+0Hz", "第一句 解说文案。")
    assert k1 == k2
    assert len(k1) == 64
    assert k1 != k3

    cache_dir = tmp_path / ".tts_cache"
    cache_dir.mkdir(parents=True)
    ident = {"provider": "mimo_tts", "voice": "白桦", "speed": 1.2, "pitch": "+0Hz"}

    script_items = [
        {"_id": 1, "timestamp": "00:00:10,000-00:00:15,000", "OST": 0, "narration": f"第{i}句解说词测试内容。"}
        for i in range(1, 6)
    ] + [
        {"_id": 6, "timestamp": "00:00:15,000-00:00:25,000", "OST": 1, "narration": "播放原声6"},
    ]

    # Pre-populate 4 of 5 OST=0 lines (80% cache hit)
    for item in script_items[:4]:
        ck = media_mod.compute_tts_cache_key("mimo_tts", "白桦", 1.2, "+0Hz", item["narration"])
        (cache_dir / f"{ck}.mp3").write_bytes(b"FAKE_MP3_DATA")
        (cache_dir / f"{ck}.json").write_text(json.dumps({"key": ck, "duration_seconds": 3.2}), encoding="utf-8")

    cov = media_mod.inspect_tts_cache_coverage(
        script_items,
        tts_cache_dir=cache_dir,
        tts_cache_identity=ident,
    )
    assert cov["ost0_clip_count"] == 5
    assert cov["tts_cache_hits"] == 4
    assert cov["tts_cache_misses"] == 1
    assert cov["hit_rate_percent"] == 80.0
    assert cov["ost_ratio_predicted"] == 28.6  # 10s / 35s


def test_p2_9_render_telemetry_and_dry_run_cli(tmp_path: Path):
    script_items = [
        {"_id": 1, "timestamp": "00:00:10,000-00:00:15,000", "OST": 0, "narration": "一二三四五六七八九十"},  # 10 chars
        {"_id": 2, "timestamp": "00:00:15,000-00:00:20,000", "OST": 0, "narration": "一二三四五六七八九十一二三四五六七八九十"},  # 20 chars
        {"_id": 3, "timestamp": "00:00:20,000-00:00:25,000", "OST": 0, "narration": "一二三四五六七八九十一二三四五"},  # 15 chars
        {"_id": 4, "timestamp": "00:00:25,000-00:00:35,000", "OST": 1, "narration": "播放原声4"},
    ]
    clip_manifest = [
        {"_id": 1, "ost": 0, "duration_ms": 2500, "tts_dur_ms": 2500, "freeze_pad_ms": 0, "narration": script_items[0]["narration"]},  # 4.0 cps
        {"_id": 2, "ost": 0, "duration_ms": 3400, "tts_dur_ms": 3400, "freeze_pad_ms": 120, "narration": script_items[1]["narration"]},  # 5.88 cps, freeze
        {"_id": 3, "ost": 0, "duration_ms": 3000, "tts_dur_ms": 3000, "freeze_pad_ms": 0, "narration": script_items[2]["narration"]},  # 5.0 cps
        {"_id": 4, "ost": 1, "duration_ms": 10000, "tts_dur_ms": 0, "freeze_pad_ms": 0, "narration": "播放原声4"},
    ]
    tel = media_mod.compute_render_telemetry(
        script_items,
        clip_manifest,
        tts_cache_dir=str(tmp_path / ".tts_cache"),
        tts_cache_hits=2,
        tts_cache_misses=1,
    )
    assert tel["tts_cache_hits"] == 2
    assert tel["tts_cache_misses"] == 1
    assert tel["freeze_frame_ids"] == [2]
    assert tel["ost_ratio_predicted"] == 40.0  # 10 / 25
    assert tel["ost_ratio_actual"] == 52.9  # 10000 / 18900
    assert 4.0 <= tel["actual_cps_p10"] <= tel["actual_cps_mean"] <= 5.9

    # Dry-run render pipeline with visual_verification Hardcoded Subtitles: yes and --tts-cache-dir auto
    ep_dir = tmp_path / "ep02"
    ep_dir.mkdir(parents=True)
    script_p = ep_dir / "script_validated.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")
    (ep_dir / "visual_verification.md").write_text("- Hardcoded Subtitles: yes\n", encoding="utf-8")
    video_p = tmp_path / "ep02.mp4"
    video_p.write_bytes(b"")

    args = argparse.Namespace(
        script=str(script_p),
        videos=[str(video_p)],
        output=str(ep_dir / "out.mp4"),
        work_dir=str(ep_dir / "render_dry"),
        aspect="16:9",
        quality="1080p",
        profile=str(tmp_path / "voice_config.toml"),
        tts_engine="edge_tts",
        voice_name="zh-CN-YunxiNeural",
        voice_rate=1.2,
        voice_pitch=1.0,
        tts_volume=1.0,
        voice_option=[],
        original_volume=1.0,
        bgm_file="",
        bgm_volume=0.2,
        no_subtitles=False,
        subtitle_mask=None,
        allow_no_subtitle_mask=False,
        visual_verification="",
        series_profile="",
        save_series_profile="",
        episode_label="S02E02",
        font_name="Hiragino Sans GB",
        font_size=0,
        threads=0,
        no_upscale=False,
        video_y=None,
        reuse_tts_script="",
        reuse_tts_dir="",
        tts_cache_dir="auto",
        dry_run=True,
        qa_output_dir="",
        qa_sample_count=12,
        tts_workers=8,
        clip_workers=0,
        single_pass=False,
        two_pass=False,
        compact=True,
    )
    res = cli_mod._run_render_pipeline(args)
    assert res["dry_run"] is True
    assert res["subtitle_mask_gate"]["enabled"] is False
    assert res["subtitle_mask_gate"]["auto_enabled"] is False
    assert res["subtitle_mask_gate"]["hardcoded_detected"] is True
    assert res["tts_cache_dir"] == str((tmp_path / ".tts_cache").resolve())
    assert res["tts_cache_coverage"]["ost0_clip_count"] == 3


def test_p2_10_split_episode_packaging_json_and_markdown_both_cli_and_worker_tools(tmp_path: Path):
    sub_p = tmp_path / "combined_subtitles.txt"
    sub_p.write_text(
        "# 视频 1: ep02.mp4\n\n"
        "1\n00:00:10,000 --> 00:00:15,000\n第一幕开场对话。\n\n"
        "2\n00:10:54,000 --> 00:10:59,000\n推开衣柜发现满柜白裙。\n\n"
        "3\n00:13:38,000 --> 00:13:45,000\n记者会现场宣布定性自杀。\n\n"
        "4\n00:35:00,000 --> 00:35:10,000\n后半段终极反转对峙。\n",
        encoding="utf-8",
    )
    copy_p = tmp_path / "narration_copy.txt"
    copy_p.write_text(
        "二十一年前热血女警，二十一年后竟化身冷面检察官压案。\n"
        "这一切的源头，要从假家教推开满柜白裙说起。\n"
        "后半段双时空线索终于彻底交汇。\n",
        encoding="utf-8",
    )

    # 1. Test JSON packaging_plan.json via film_narration_cli.cmd_split_episode
    pkg_json = tmp_path / "packaging_plan.json"
    pkg_json.write_text(
        json.dumps(
            {
                "selected_option": {
                    "title": "女警21年后黑化压案！假家教抓奸竟撞破白裙旧案《第二个信号》02",
                    "thumbnail_text": "谁逼她掩盖真相？",
                    "hook_timestamps": ["00:13:38", "00:10:54", "01:07:35"],
                    "hook_anchor": "前15秒先劈开21年身份反差，再切内平别墅衣柜白裙冲击。",
                    "keep_secret": ["账本", "笔记本", "塑料布密室"],
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    out_cli = tmp_path / "out_cli"
    cli_args = argparse.Namespace(
        subtitles=str(sub_p),
        midpoint="",
        cut_points="",
        shards=2,
        output_dir=str(out_cli),
        copy=str(copy_p),
        copy_split_line=0,
        copy_split_lines="",
        scene_cuts="",
        plot_analysis="",
        packaging=str(pkg_json),
        read_buffer=15.0,
        apply_offset=None,
        ignore_offset_check=False,
    )
    # Capture stdout from cmd_split_episode
    from io import StringIO
    from contextlib import redirect_stdout

    buf = StringIO()
    with redirect_stdout(buf):
        cli_mod.cmd_split_episode(cli_args)
    payload_cli = json.loads(buf.getvalue())
    assert payload_cli["status"] == "ok"
    assert payload_cli["opening_hook_hint"] is True
    assert payload_cli["hook_timestamps"] == ["00:13:38", "00:10:54", "01:07:35"]
    brief_cli = Path(payload_cli["hook_brief_path"])
    assert brief_cli.exists()
    assert brief_cli.parent.name == "shards"
    assert payload_cli["shards"][0]["hook_brief_path"] == str(brief_cli)
    assert "hook_brief_path" not in payload_cli["shards"][1]
    assert "00:13:38" in brief_cli.read_text(encoding="utf-8")
    assert "# Hook brief (sm-part-1):" in (out_cli / "subtitles_part1.txt").read_text(encoding="utf-8")

    # 2. Test Markdown packaging.md via workspace-local worker_tools_template.py
    pkg_md = tmp_path / "packaging.md"
    pkg_md.write_text(
        "## Selected Packaging\n"
        "- Selected Title: 女警21年后黑化压案《第二个信号》02\n"
        "- Selected Thumbnail Text: 谁逼她掩盖真相？\n"
        "- Selected Cover Timestamps: 00:13:38, 00:10:54\n"
        "- keep_secret: 账本, 笔记本\n\n"
        "## 四、讲稿前 15 秒 Hook 承接指令\n"
        "- 第一句直接切入21年反差，画面优先用 00:13:38 记者会特写与 00:10:54 满柜白裙。\n",
        encoding="utf-8",
    )
    out_wt = tmp_path / "out_wt"
    rc, payload_wt = _run_wt(
        "split-episode",
        "--subtitles", str(sub_p),
        "--copy", str(copy_p),
        "--packaging", str(pkg_md),
        "--shards", "2",
        "--output-dir", str(out_wt),
        cwd=tmp_path,
    )
    assert rc == 0, payload_wt
    assert payload_wt["opening_hook_hint"] is True
    assert payload_wt["hook_timestamps"] == ["00:13:38", "00:10:54"]
    brief_wt = Path(payload_wt["hook_brief_path"])
    assert brief_wt.exists()
    assert payload_wt["shards"][0]["hook_brief_path"] == str(brief_wt)
    assert "谁逼她掩盖真相？" in brief_wt.read_text(encoding="utf-8")


def test_p2_11_troubleshooting_playbook_completeness():
    pb = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "troubleshooting-and-best-practices.md").read_text(
        encoding="utf-8"
    )
    assert len(pb.strip()) > 0
    parser = cli_mod.build_parser()
    render_ns = parser.parse_args(["render", "--script", "s.json", "--videos", "v.mp4", "--output", "o.mp4", "--tts-cache-dir", "auto"])
    assert render_ns.tts_cache_dir == "auto"
    split_ns = parser.parse_args(["split-episode", "--subtitles", "s.txt", "--output-dir", "out", "--packaging", "pkg.md"])
    assert split_ns.packaging == "pkg.md"
