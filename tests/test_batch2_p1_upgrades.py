#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Unit & CLI integration tests for Batch 2 (P1 Quality Gate Pack):
- P1-5: Stage 4A subtitle offset pre-gate (calibration_report.json / --apply-offset) & single-shard OST tolerance band
- P1-6: Dual-CPS slow-tail freeze-frame guard (S02E02 _id=38 replay), OVERLONG_SOURCE_TRIM warning, post-trim OST ratio
- P1-7: Hardcoded-subtitle auto-mask gate & tri-state series_profile.json anti-clobber protection
- P1-8: Silent batch convergence protocol present in SKILL.md / model-routing.md / AGENTS.md
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import film_narration_cli as cli_mod  # noqa: E402
from subtitle_engine import build_subtitle_index, validate_narration_script_items  # noqa: E402

WORKER_TOOLS = SCRIPTS_DIR / "worker_tools_template.py"


def _run_wt(*args: str, cwd: Path) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(WORKER_TOOLS), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )
    payload = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else {"raw": proc.stdout, "stderr": proc.stderr}
    return proc.returncode, payload


def test_p1_5_split_episode_subtitle_offset_gate_and_apply_offset(tmp_path: Path):
    sub_p = tmp_path / "combined_subtitles.txt"
    sub_p.write_text(
        "# 视频 1: ep01.mp4\n\n"
        "1\n00:00:15,500 --> 00:00:19,500\n第一句台词。\n\n"
        "2\n00:00:35,500 --> 00:00:40,500\n第二句台词。\n\n"
        "3\n00:01:05,500 --> 00:01:10,500\n第三句台词。\n\n"
        "4\n00:01:35,500 --> 00:01:40,500\n第四句台词。\n",
        encoding="utf-8",
    )
    (tmp_path / "calibration_report.json").write_text(
        json.dumps({"offset_sec": -5.5, "applied": False}, ensure_ascii=False),
        encoding="utf-8",
    )

    # 1. Without --apply-offset, _worker_tools.py split-episode must block with SUBTITLE_OFFSET_UNAPPLIED
    code_blk, res_blk = _run_wt(
        "split-episode",
        "--subtitles", str(sub_p),
        "--output-dir", str(tmp_path / "shards_blk"),
        cwd=tmp_path,
    )
    assert code_blk == 1
    assert res_blk["status"] == "error"
    assert res_blk["code"] == "SUBTITLE_OFFSET_UNAPPLIED"
    assert res_blk["detected_offset_seconds"] == -5.5
    assert "--apply-offset -5.50" in res_blk["hint"]

    # 2. With --apply-offset -5.5, generates combined_subtitles_calibrated.txt with shifted timestamps
    code_ok, res_ok = _run_wt(
        "split-episode",
        "--subtitles", str(sub_p),
        "--output-dir", str(tmp_path / "shards_cal"),
        "--apply-offset", "-5.5",
        cwd=tmp_path,
    )
    assert code_ok == 0
    assert res_ok["applied_offset_seconds"] == -5.5
    cal_path = Path(res_ok["calibrated_subtitles_path"])
    assert cal_path.exists()
    cal_txt = cal_path.read_text(encoding="utf-8")
    assert "# Calibrated offset: -5.50s" in cal_txt
    assert "00:00:10,000 --> 00:00:14,000" in cal_txt

    # 3. Re-running on calibrated file passes without needing --apply-offset
    code_cal2, res_cal2 = _run_wt(
        "split-episode",
        "--subtitles", str(cal_path),
        "--output-dir", str(tmp_path / "shards_cal2"),
        cwd=tmp_path,
    )
    assert code_cal2 == 0
    assert res_cal2["status"] == "ok"

    # 4. Also verify film_narration_cli._detect_unapplied_subtitle_offset matches
    det = cli_mod._detect_unapplied_subtitle_offset(sub_p, sub_p.read_text(encoding="utf-8"), tmp_path / "shards_blk")
    assert det is not None
    assert det[0] == -5.5


def test_p1_5_check_shard_ost_tolerance_band(tmp_path: Path):
    # Effective OST% ~= 10s / (30s + 10s) = 25.0% -> inside [24.0%, 36.0%] -> OK
    script_ok = tmp_path / "part_ok.json"
    script_ok.write_text(
        json.dumps([
            {"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:10,000-00:00:25,000", "picture": "a", "narration": "这是一段节奏舒适的解说词内容，用来测试分片原声占比容忍带，确保不会触发整文件重写，总计大约八十五个中文字符左右让配音正好接近十五秒钟的时长。", "OST": 0},
            {"_id": 2, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:26,000-00:00:41,000", "picture": "b", "narration": "第二段同样保持大约十五秒的均匀配音长度，用来平衡整个分片的有效时长，使接下来的十秒原声片段落在百分之二十五左右的合理区间之内不会被误报。", "OST": 0},
            {"_id": 3, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:42,000-00:00:52,000", "picture": "c", "narration": "播放原片+3", "OST": 1},
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    code, res = _run_wt("check-shard", "--script", str(script_ok), "--target-ost-ratio", "30", cwd=tmp_path)
    assert code == 0
    assert res["valid"] is True
    assert res["ost_status"] == "OK"
    assert res["ost_tolerance_band"] == [24.0, 36.0]


def test_p1_6_dual_cps_blocks_s02e02_clip38_slow_tail_freeze(tmp_path: Path):
    # S02E02 _id=38 replay: 28 CJK chars in a 3.5s window.
    # Old 5.52 cps: 28 / 5.52 / 3.5 = 1.449x (< 1.55x -> passed as warning, then froze 120ms in render!)
    # New p10_safe_cps=4.85: 28 / 4.85 / 3.5 = 1.649x (> 1.50x -> blocked as hard ERROR before render!)
    sub_text = "# 视频 1: ep02.mp4\n\n1\n00:00:01,000 --> 00:02:00,000\n对白测试。\n"
    sub_p = tmp_path / "combined_subtitles.txt"
    sub_p.write_text(sub_text, encoding="utf-8")

    clip38_text = "他盯着桌上的旧对讲机，突然意识到这个时间点根本对不上号。"  # 28 non-ws chars
    assert len(clip38_text) == 28

    items = [
        {"_id": 1, "video_id": 1, "video_name": "ep02.mp4", "timestamp": "00:00:05,000-00:00:10,000", "picture": "开场", "narration": "这是一句正常的开场解说词。", "OST": 0},
        {"_id": 38, "video_id": 1, "video_name": "ep02.mp4", "timestamp": "00:00:20,000-00:00:23,500", "picture": "盯对讲机", "narration": clip38_text, "OST": 0},
    ]

    # 1. Core subtitle_engine.validate_narration_script_items blocks _id=38 as Error
    res_core = validate_narration_script_items(items, build_subtitle_index(sub_text, ["ep02.mp4"]), ["ep02.mp4"], voice_rate=1.2)
    assert res_core.valid is False
    assert any("_id=38" in e and "p10" in e for e in res_core.errors)

    # 2. film_narration_cli._validate_and_save_script blocks _id=38 as Error
    res_cli = cli_mod._validate_and_save_script(items, subtitles_path=str(sub_p), videos=[], voice_rate=1.2)
    assert res_cli["valid"] is False
    assert res_cli["expected_cps"] == 5.65
    assert res_cli["p10_safe_cps"] == 4.85
    assert any("_id=38" in e for e in res_cli["errors"])

    # 3. _worker_tools.py validate-script & check-shard also block _id=38 as Error
    script_p = tmp_path / "script_clip38.json"
    script_p.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    code_wt, res_wt = _run_wt("validate-script", "--script", str(script_p), "--subtitles", str(sub_p), "--voice-rate", "1.2", cwd=tmp_path)
    assert code_wt == 0
    assert res_wt["valid"] is False
    assert any("_id=38" in e for e in res_wt["errors"])

    # 4. Extending _id=38 window by +1.0s (3.5s -> 4.5s) brings p10 ratio to 1.28x <= 1.50x -> PASS
    items[1]["timestamp"] = "00:00:20,000-00:00:24,500"
    res_fixed = validate_narration_script_items(items, build_subtitle_index(sub_text, ["ep02.mp4"]), ["ep02.mp4"], voice_rate=1.2)
    assert res_fixed.valid is True


def test_p1_6_overlong_source_trim_and_effective_ost_ratio(tmp_path: Path):
    sub_p = tmp_path / "combined_subtitles.txt"
    sub_p.write_text("# 视频 1: ep.mp4\n\n1\n00:00:01,000 --> 00:02:00,000\n对白。\n", encoding="utf-8")

    # Clip 1: OST=0, 10s window but only 17 chars (~3.0s TTS -> src/tts = 3.33x > 1.35x and > 6s -> OVERLONG_SOURCE_TRIM)
    # Clip 2: OST=1, 3.0s window
    # Raw OST% = 3 / (10 + 3) = 23.1%; Effective post-trim OST% = 3 / (3.01 + 3) = 49.9%
    items = [
        {"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:05,000-00:00:15,000", "picture": "长镜头", "narration": "画面窗口明显过长会触发重度裁剪。", "OST": 0},
        {"_id": 2, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:20,000-00:00:23,000", "picture": "原声", "narration": "播放原片+2", "OST": 1},
    ]
    res_cli = cli_mod._validate_and_save_script(items, subtitles_path=str(sub_p), videos=[], voice_rate=1.2)
    assert res_cli["valid"] is True
    assert res_cli["overlong_source_trim_count"] == 1
    assert any("OVERLONG_SOURCE_TRIM" in w for w in res_cli["warnings"])
    assert res_cli["raw_ost_ratio_percent"] == 23.1
    assert res_cli["estimated_ost_ratio_percent"] > 45.0


def test_p1_7_hardcoded_subtitles_auto_mask_gate(tmp_path: Path, capsys):
    script_p = tmp_path / "script_validated.json"
    script_p.write_text("[]", encoding="utf-8")
    vf_p = tmp_path / "visual_verification.md"
    vf_p.write_text(
        "# Visual Scene Verification Report\n\n"
        "- **Passed**: 226 / 226\n"
        "- **Hardcoded Subtitles**: yes (bottom burned-in Chinese subs)\n",
        encoding="utf-8",
    )

    parser = cli_mod.build_parser()
    # 1. Omitted --subtitle-mask when Hardcoded Subtitles: yes -> remains OFF by default (opt-in policy) & logs [INFO]
    ns = parser.parse_args(["render", "--script", str(script_p), "--videos", str(tmp_path / "ep02.mp4")])
    assert ns.subtitle_mask is None
    gate = cli_mod._resolve_effective_subtitle_mask(ns, script_p, tmp_path / "render_build")
    assert gate["enabled"] is False
    assert gate["auto_enabled"] is False
    assert gate["explicit"] is False
    assert gate["hardcoded_detected"] is True
    assert gate["reason"] == "default_off"
    err_out = capsys.readouterr().err
    assert "[INFO]" in err_out

    # 2. Explicit --subtitle-mask enables mask (and --no-subtitle-mask explicitly keeps it disabled)
    ns_on = parser.parse_args([
        "render", "--script", str(script_p), "--videos", str(tmp_path / "ep02.mp4"),
        "--subtitle-mask",
    ])
    gate_on = cli_mod._resolve_effective_subtitle_mask(ns_on, script_p, tmp_path / "render_build")
    assert gate_on["enabled"] is True
    assert gate_on["explicit"] is True
    assert gate_on["reason"] == "explicit_cli"

    ns_off = parser.parse_args([
        "render", "--script", str(script_p), "--videos", str(tmp_path / "ep02.mp4"),
        "--no-subtitle-mask",
    ])
    gate_off = cli_mod._resolve_effective_subtitle_mask(ns_off, script_p, tmp_path / "render_build")
    assert gate_off["enabled"] is False
    assert gate_off["explicit"] is True
    assert gate_off["reason"] == "explicit_no_mask"


def test_p1_7_series_profile_tri_state_no_clobber_and_episode_label(tmp_path: Path):
    prof_p = tmp_path / "series_profile.json"
    prof_p.write_text(
        json.dumps({
            "render_options": {
                "subtitle_mask_enabled": True,
                "quality": "1080p",
                "tts_engine": "mimo_tts",
            },
            "updated_by_episode": "S02E01_v2",
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    # Simulate an episode manifest where subtitle_mask was omitted (defaulted False, explicit=False)
    manifest_p = tmp_path / "work_s02e02_v2" / "render_manifest.json"
    manifest_p.parent.mkdir(parents=True, exist_ok=True)
    manifest_p.write_text(
        json.dumps({
            "render_options": {
                "subtitle_mask_enabled": False,
                "subtitle_mask_explicit": False,
                "quality": "1080p",
                "voice_rate": 1.2,
            },
            "summary": {"clip_count": 226},
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    # 1. Saving via _worker_tools.py series-profile save --from-manifest MUST NOT clobber subtitle_mask_enabled=True -> False
    code1, res1 = _run_wt(
        "series-profile", "save",
        "--path", str(prof_p),
        "--from-manifest", str(manifest_p),
        "--episode", "S02E02_v2",
        cwd=tmp_path,
    )
    assert code1 == 0
    assert res1["profile"]["render_options"]["subtitle_mask_enabled"] is True
    assert res1["profile"]["render_options"]["voice_rate"] == 1.2
    assert res1["profile"]["updated_by_episode"] == "S02E02_v2"

    # 2. Explicit --no-subtitle-mask DOES update subtitle_mask_enabled to False
    code2, res2 = _run_wt(
        "series-profile", "save",
        "--path", str(prof_p),
        "--no-subtitle-mask",
        "--episode", "S02E03_v1",
        cwd=tmp_path,
    )
    assert code2 == 0
    assert res2["profile"]["render_options"]["subtitle_mask_enabled"] is False
    assert res2["profile"]["updated_by_episode"] == "S02E03_v1"

    # 3. Direct helper test in film_narration_cli
    merged = cli_mod._safe_merge_series_profile(
        {"render_options": {"subtitle_mask_enabled": True}},
        {"subtitle_mask_enabled": False, "quality": "1080p"},
        explicit_bool_keys=[],
        episode_label="S02E02_v2",
    )
    assert merged["render_options"]["subtitle_mask_enabled"] is True
    assert merged["updated_by_episode"] == "S02E02_v2"


def test_p1_8_silent_batch_convergence_docs():
    skill_md = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "SKILL.md").read_text(encoding="utf-8")
    routing_md = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "model-routing.md").read_text(encoding="utf-8")
    agents_md = (PLUGIN_ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert "Silent Batch Convergence" in skill_md and "plan review due" in skill_md
    assert "Silent Batch Convergence" in routing_md and "plan review due" in routing_md
    assert "Silent Batch Convergence" in agents_md and "plan review due" in agents_md
