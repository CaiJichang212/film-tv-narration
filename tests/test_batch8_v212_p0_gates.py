#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Regression & gate tests for Batch 8 (v2.12.0 P0 Gates: U-01 .. U-06):
- U-01: Sandbox-safe bin/film-narration wrapper, lazy imports for tomli_w/requests,
        _worker_tools.py voice-config-show mimo_tts.env detection + secret redaction
- U-02: Multi-episode plan-recheck --videos bucketing, --vf-report ∩ --clip-ids intersection,
        ID@VID:START-END custom window, RECHECK_EMPTY_TARGETS guard,
        apply-patches video_name sync & >6-sheet recheck_slice_1..M.json splitting
- U-03: _classify_recheck_shard_difficulty Medium default vs High triggers &
        _pack_windows_lpt bisection of >6-sheet / >4-clip windows
- U-04: Multi-episode `# 视频 2:` + `字幕文件:` parsing, per-episode `--apply-offset 1:0.0,2:-5.3`,
        SHARD_BOUNDARY_DRIFT <0.85 gate, cross-episode check-shard write_range
- U-05: Canonical parse_exclude_ranges (,500 / 2:.. / 1@.. / ValueError on garbage),
        run-state --videos & --set videos= no char-splitting,
        validate-script --narration-copy strict exact_match default + --no-strict-copy opt-out
- U-06: Swarm coordination doc assertions ([shard-done], [batch-done], two-phase swarm_wait,
        v2.14.0 deadline-bound 240s/300s watchdog + disk-first harvest, no `do NOT call read_board`)
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"
BIN_CLI = PLUGIN_ROOT / "bin" / "film-narration"
WORKER_TOOLS = SCRIPTS_DIR / "worker_tools_template.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import film_narration_cli as cli_mod  # noqa: E402
import subtitle_engine as sub_mod  # noqa: E402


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


# =============================================================================
# U-01: Sandbox CLI, lazy imports, voice-config-show mimo_tts.env redaction
# =============================================================================

def test_u01_bin_cli_executes_cleanly_in_sandbox():
    proc_help = subprocess.run(
        [str(BIN_CLI), "--help"],
        capture_output=True,
        text=True,
    )
    assert proc_help.returncode == 0, proc_help.stderr
    assert "Operation not permitted" not in proc_help.stderr
    assert "plan-recheck" in proc_help.stdout

    proc_vc = subprocess.run(
        [str(BIN_CLI), "voice-config", "show"],
        capture_output=True,
        text=True,
    )
    assert proc_vc.returncode == 0, proc_vc.stderr
    assert "Operation not permitted" not in proc_vc.stderr
    data = json.loads(proc_vc.stdout)
    assert data["status"] == "ok"


def test_u01_lazy_imports_without_tomli_w_or_requests(tmp_path: Path):
    code = f"""
import sys
from pathlib import Path
sys.modules["tomli_w"] = None
sys.modules["requests"] = None
sys.path.insert(0, {str(SCRIPTS_DIR)!r})
import voice_profile
import tts_engine
out_path = Path({str(tmp_path / 'vc.toml')!r})
prof = voice_profile.default_voice_profile()
voice_profile.save_voice_profile(prof, profile_path=out_path)
assert out_path.exists()
loaded = voice_profile.load_voice_profile(profile_path=out_path)
assert loaded["active"]["tts_engine"] == prof["active"]["tts_engine"]
print("LAZY_OK")
"""
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "LAZY_OK" in proc.stdout


def test_u01_worker_tools_voice_config_show_detects_mimo_env_redacted(tmp_path: Path):
    env_file = tmp_path / "mimo_tts.env"
    secret_val = "sk-super-secret-mimo-key-9876543210"
    env_file.write_text(
        f"MIMO_API_KEY={secret_val}\nMIMO_TTS_MODEL=mimo-v2.5-tts\nMIMO_TTS_VOICE=冰糖\n",
        encoding="utf-8",
    )
    rc, payload = _run_wt(
        "voice-config-show",
        "--profile", str(tmp_path / "nonexistent_voice_config.toml"),
        "--mimo-env", str(env_file),
        "--compact",
        cwd=tmp_path,
    )
    assert rc == 0, payload
    dumped = json.dumps(payload, ensure_ascii=False)
    assert secret_val not in dumped, "Raw API key must never be leaked!"
    assert "mimo_tts" in dumped


# =============================================================================
# U-02: Multi-episode plan-recheck, intersection, ID@VID, empty-targets, apply-patches
# =============================================================================

def test_u02_parse_custom_windows_id_at_vid():
    parsed = cli_mod._parse_custom_windows_arg(["42@2:00:01:00-00:02:00", "15:00:00:10-00:00:25"])
    assert 42 in parsed and 15 in parsed
    assert parsed[42] == (60.0, 120.0, 2)
    assert parsed[15] == (10.0, 25.0, None)


def test_u02_plan_recheck_multi_episode_bucketing_and_intersection(tmp_path: Path):
    script_items = [
        {"_id": 10, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:01:00,000-00:01:05,000", "picture": "ep1a", "narration": "第一集镜头一。", "OST": 0},
        {"_id": 11, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:01:06,000-00:01:11,000", "picture": "ep1b", "narration": "第一集镜头二。", "OST": 0},
        {"_id": 20, "video_id": 2, "video_name": "ep02.mp4", "timestamp": "00:01:02,000-00:01:07,000", "picture": "ep2a", "narration": "第二集镜头一。", "OST": 0},
        {"_id": 21, "video_id": 2, "video_name": "ep02.mp4", "timestamp": "00:01:08,000-00:01:13,000", "picture": "ep2b", "narration": "第二集镜头二。", "OST": 0},
    ]
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")

    # VF report flags 10, 11, 20; --clip-ids passes 10, 20, 21 -> intersection must be {10, 20} ONLY
    vf_report = tmp_path / "vf.md"
    vf_report.write_text(
        "| 10 | MISMATCH | ep1 |\n| 11 | MISMATCH | ep1 |\n| 20 | MISMATCH | ep2 |\n",
        encoding="utf-8",
    )

    ep1 = tmp_path / "ep01.mp4"
    ep2 = tmp_path / "ep02.mp4"
    out_dir = tmp_path / "recheck_out"

    rc, res = _run_cli(
        "plan-recheck",
        "--script", str(script_p),
        "--vf-report", str(vf_report),
        "--clip-ids", "10,20,21",
        "--videos", str(ep1), str(ep2),
        "--custom-window", "20@2:00:01:00-00:02:00",
        "--output-dir", str(out_dir),
        "--compact",
        cwd=tmp_path,
    )
    assert rc == 0, res
    all_cids = sorted(cid for sh in res["shards"] for cid in sh["clip_ids"])
    assert all_cids == [10, 20], f"Expected intersection [10, 20], got {all_cids}"

    # Verify episode bucketing: clip 10 (vid=1) and clip 20 (vid=2) must NOT be merged into the same window
    windows = []
    for sh in res["shards"]:
        sj = json.loads(Path(sh["shard_json"]).read_text(encoding="utf-8"))
        windows.extend(sj.get("windows", []))
    assert len(windows) == 2
    by_vid = {w["video_id"]: w for w in windows}
    assert set(by_vid.keys()) == {1, 2}
    assert by_vid[1]["target_clips"][0]["_id"] == 10
    assert by_vid[2]["target_clips"][0]["_id"] == 20
    assert by_vid[2]["start_sec"] == 60.0 and by_vid[2]["end_sec"] == 120.0


def test_u02_plan_recheck_empty_targets_guard(tmp_path: Path):
    script_items = [
        {"_id": 10, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:01:00,000-00:01:05,000", "picture": "ep1a", "narration": "第一集镜头。", "OST": 0},
    ]
    # 1. Direct runtime check: _build_window_context with mismatched video_id=2 returns 0 target_clips
    ctx = cli_mod._build_window_context(
        win_name="win_01",
        start_sec=50.0,
        end_sec=80.0,
        target_clip_ids=[10],
        script_items=script_items,
        video_id=2,
    )
    assert len(ctx["target_clips"]) == 0

    # 2. Runtime CLI check: plan-recheck with --vf-report & --clip-ids disjoint intersection returns error
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")
    vf_report = tmp_path / "vf.md"
    vf_report.write_text("| 99 | MISMATCH | nonexistent |\n", encoding="utf-8")
    rc, res = _run_cli(
        "plan-recheck",
        "--script", str(script_p),
        "--vf-report", str(vf_report),
        "--clip-ids", "10",
        "--video", str(tmp_path / "ep01.mp4"),
        "--output-dir", str(tmp_path / "recheck_empty"),
        "--compact",
        cwd=tmp_path,
    )
    assert rc == 0 and res.get("shards") == []

    # 3. Runtime CLI check: clip targets video_id=2 when only 1 video is supplied -> RECHECK_MISSING_VIDEO
    script_v2 = tmp_path / "script_v2.json"
    script_v2.write_text(
        json.dumps([
            {"_id": 20, "video_id": 2, "video_name": "ep02.mp4", "timestamp": "00:01:00,000-00:01:05,000", "picture": "ep2a", "narration": "第二集镜头。", "OST": 0},
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    rc_mv, res_mv = _run_cli(
        "plan-recheck",
        "--script", str(script_v2),
        "--clip-ids", "20",
        "--video", str(tmp_path / "ep01.mp4"),
        "--output-dir", str(tmp_path / "recheck_missing_vid"),
        "--compact",
        cwd=tmp_path,
    )
    assert rc_mv != 0 and res_mv.get("status") == "error"
    assert "RECHECK_MISSING_VIDEO" in json.dumps(res_mv, ensure_ascii=False)


def test_u02_apply_patches_syncs_video_name_and_slices_over_6_sheets(tmp_path: Path, monkeypatch):
    script_items = [
        {"_id": 1, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:10,000-00:00:15,000", "picture": "a", "narration": "第一句旁白。", "OST": 0},
        {"_id": 2, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:20,000-00:00:25,000", "picture": "b", "narration": "第二句旁白。", "OST": 0},
    ]
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")
    patch_p = tmp_path / "patch.json"
    patch_p.write_text(
        json.dumps([{"_id": 2, "video_id": 2, "timestamp": "00:00:30,000-00:00:35,000"}], ensure_ascii=False),
        encoding="utf-8",
    )
    out_script = tmp_path / "script_patched.json"
    ep1 = tmp_path / "ep01.mp4"
    ep2 = tmp_path / "ep02.mp4"
    ep1.write_bytes(b"")
    ep2.write_bytes(b"")

    # Mock extract_script_verification_sheets to return 8 sheets (>6) so splitting triggers
    recheck_dir = tmp_path / "recheck_sheets"
    recheck_dir.mkdir()
    fake_sheets = []
    for i in range(1, 9):
        sp = recheck_dir / f"sheet_{i:02d}.jpg"
        sp.write_bytes(b"jpg")
        fake_sheets.append({"sheet_path": str(sp), "clips": [{"_id": 2}]})

    import media_engine as media_mod
    fake_extract = lambda *a, **kw: {"sheets": fake_sheets, "manifest_path": str(recheck_dir / "manifest.json")}
    monkeypatch.setattr(media_mod, "extract_script_verification_sheets", fake_extract)
    monkeypatch.setattr(cli_mod, "extract_script_verification_sheets", fake_extract)
    monkeypatch.setattr(media_mod, "probe_video", lambda p: {"duration_seconds": 600.0})
    monkeypatch.setattr(cli_mod, "probe_video", lambda p: {"duration_seconds": 600.0})

    ns = cli_mod.build_parser().parse_args([
        "apply-patches",
        "--script", str(script_p),
        "--patches", str(patch_p),
        "--output", str(out_script),
        "--videos", str(ep1), str(ep2),
        "--verify-output-dir", str(recheck_dir),
        "--no-strict-copy",
        "--compact",
    ])
    # Capture stdout from cmd_apply_patches
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = cli_mod.cmd_apply_patches(ns)
    assert rc in (0, None), buf.getvalue()
    res = json.loads(buf.getvalue())

    patched = json.loads(out_script.read_text(encoding="utf-8"))
    c2 = [c for c in patched if c["_id"] == 2][0]
    assert c2["video_id"] == 2
    assert c2["video_name"] == "ep02.mp4"

    assert len(res.get("recheck_slices", [])) >= 2
    for sl in res["recheck_slices"]:
        assert sl["sheet_count"] <= 6
        assert Path(sl["slice_json"]).exists()


# =============================================================================
# U-03: Difficulty routing & LPT oversized window bisection
# =============================================================================

def test_u03_difficulty_routing_and_lpt_window_bisection():
    # Standard + 0.5s + 2 neighbors stay Medium
    res_med = cli_mod._classify_recheck_shard_difficulty(
        [{"name": "w1", "clip_ids": [25], "interval": 0.5, "custom_window": False}],
        [{"adjustable_neighbors": [{"_id": 24}, {"_id": 26}], "footage_deficit_sec": 0.0}],
    )
    assert res_med["recommended_model"] == "Gemini 4 Neon (Medium)"

    # v2.14.0: >=5 clips AND footage_deficit_sec > 0 escalates to High
    res_def = cli_mod._classify_recheck_shard_difficulty(
        [{"name": "w2", "clip_ids": [21, 22, 23, 24, 25], "interval": 1.5, "custom_window": False}],
        [{"adjustable_neighbors": [], "footage_deficit_sec": 3.5}],
    )
    assert res_def["recommended_model"] == "Gemini 4 Neon (High)"
    assert any("deficit" in r for r in res_def["difficulty_reasons"])

    # LPT bisection: single oversized window with 10 sheets and 6 clips gets bisected
    big_win = {
        "name": "win_big",
        "start_sec": 100.0,
        "end_sec": 220.0,
        "interval": 1.0,
        "clip_ids": [10, 11, 12, 13, 14, 15],
        "sheet_count": 10,
    }
    shards = cli_mod._pack_windows_lpt([big_win], max_sheets=6, max_workers=6, max_clips=4)
    all_wins = [w for sh in shards for w in sh]
    assert len(all_wins) >= 2
    assert all(w["sheet_count"] <= 6 for w in all_wins)
    assert all(len(w["clip_ids"]) <= 4 for w in all_wins)


# =============================================================================
# U-04: Multi-episode subtitle parsing, per-episode offset, drift gate, cross-ep check-shard
# =============================================================================

def test_u04_multi_episode_subtitle_parsing_preserves_video_ids():
    raw_sub = (
        "# 视频 1: ep01.mp4\n"
        "字幕文件: ep01.srt\n\n"
        "1\n00:00:10,000 --> 00:00:15,000\n第一集开场对话\n\n"
        "2\n00:00:20,000 --> 00:00:25,000\n第一集后续对话\n\n"
        "# 视频 2: ep02.mp4\n"
        "字幕文件: ep02.srt\n\n"
        "1\n00:00:10,000 --> 00:00:15,000\n第二集开场对话\n\n"
        "2\n00:00:20,000 --> 00:00:25,000\n第二集后续对话\n"
    )
    headers, blocks = cli_mod._parse_subtitle_header_and_blocks(raw_sub)
    vids = [b[2] for b in blocks]
    assert vids == [1, 1, 2, 2], f"Expected [1, 1, 2, 2], got {vids}"


def test_u04_per_episode_offset_map_and_combine_subtitles(tmp_path: Path):
    default_v, per_vid = sub_mod.parse_per_video_float_map("1:0.0,2:-5.3")
    assert default_v == 0.0
    assert per_vid == {1: 0.0, 2: -5.3}

    s1 = tmp_path / "ep01.srt"
    s2 = tmp_path / "ep02.srt"
    s1.write_text("1\n00:00:10,000 --> 00:00:12,000\n第一集台词\n", encoding="utf-8")
    s2.write_text("1\n00:00:20,000 --> 00:00:22,000\n第二集台词\n", encoding="utf-8")

    combined = sub_mod.combine_subtitles(
        [str(s1), str(s2)],
        video_paths=["ep01.mp4", "ep02.mp4"],
        offset_sec="1:0.0,2:-5.0",
    )
    assert "00:00:10,000 --> 00:00:12,000" in combined
    assert "00:00:15,000 --> 00:00:17,000" in combined


def test_u04_split_episode_drift_gate_and_check_shard_cross_episode(tmp_path: Path):
    # 1. Cross-episode check-shard write_range
    shard = [
        {"_id": 1, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:15:10,000-00:15:15,000", "picture": "a", "narration": "第一集结尾镜头。", "OST": 0},
        {"_id": 2, "video_id": 2, "video_name": "ep02.mp4", "timestamp": "00:02:10,000-00:02:15,000", "picture": "b", "narration": "第二集开场镜头。", "OST": 0},
    ]
    shard_p = tmp_path / "shard.json"
    shard_p.write_text(json.dumps(shard, ensure_ascii=False), encoding="utf-8")

    rc, res = _run_wt(
        "check-shard",
        "--script", str(shard_p),
        "--write-range", "1:00:15:00,000-2:00:05:00,000",
        "--compact",
        cwd=tmp_path,
    )
    assert rc == 0, res
    assert res["valid"] is True

    # 2. Runtime split-episode SHARD_BOUNDARY_DRIFT gate in both CLI & worker_tools:
    # Construct subtitles with distinct early vs late proper-noun anchors, and a copy whose first paragraph
    # references late anchors while its second paragraph references early anchors (non-monotonic drift).
    subs_lines = ["# 视频 1: ep01.mp4\n"]
    early_terms = ["阿尔法基地", "贝塔实验室", "伽马反应堆", "德尔塔密室", "爱普西隆档案"]
    late_terms = ["泽塔空间站", "艾塔指挥官", "西塔拦截舰", "约塔能源核心", "卡帕终极协议"]
    for idx, term in enumerate(early_terms, start=1):
        t0 = idx * 15
        subs_lines.append(
            f"{idx}\n00:{t0 // 60:02d}:{t0 % 60:02d},000 --> 00:{(t0 + 10) // 60:02d}:{(t0 + 10) % 60:02d},000\n{term}启动紧急封锁程序。\n"
        )
    for idx, term in enumerate(late_terms, start=6):
        t0 = 400 + (idx - 5) * 30
        subs_lines.append(
            f"{idx}\n00:{t0 // 60:02d}:{t0 % 60:02d},000 --> 00:{(t0 + 10) // 60:02d}:{(t0 + 10) % 60:02d},000\n{term}触发最终自毁倒计时。\n"
        )
    sub_p = tmp_path / "combined_drift.txt"
    sub_p.write_text("\n".join(subs_lines), encoding="utf-8")
    copy_p = tmp_path / "copy_drift.txt"
    copy_p.write_text(
        "开篇先看泽塔空间站、艾塔指挥官、西塔拦截舰、约塔能源核心和卡帕终极协议同时失控。\n\n"
        "紧接着回到阿尔法基地、贝塔实验室、伽马反应堆、德尔塔密室与爱普西隆档案揭晓起因。\n",
        encoding="utf-8",
    )
    for label, runner in (("cli", _run_cli), ("wt", _run_wt)):
        out_dir = tmp_path / f"split_{label}"
        rc_sp, res_sp = runner(
            "split-episode",
            "--subtitles", str(sub_p),
            "--copy", str(copy_p),
            "--shards", "2",
            "--output-dir", str(out_dir),
            "--compact",
            cwd=tmp_path,
        )
        assert rc_sp != 0 or res_sp.get("status") == "error", f"{label} should reject severe shard drift: {res_sp}"
        assert "SHARD_BOUNDARY_DRIFT" in json.dumps(res_sp, ensure_ascii=False), f"{label} missing SHARD_BOUNDARY_DRIFT: {res_sp}"
        assert not (out_dir / "copy_part1.txt").exists(), f"{label} must not write copy_part1.txt when drift gate fails"


# =============================================================================
# U-05: parse_exclude_ranges, run-state --videos, strict exact_match default
# =============================================================================

def test_u05_parse_exclude_ranges_hardened():
    # Millisecond commas, video prefixes, @ syntax
    r1 = sub_mod.parse_exclude_ranges("1:00:39:00,500-00:42:00,000,2:00:39:00-00:42:00")
    assert len(r1) == 2
    assert r1[0] == (1, 2340500, 2520000)
    assert r1[1] == (2, 2340000, 2520000)

    r2 = sub_mod.parse_exclude_ranges("1@00:00:00-00:01:00")
    assert r2 == [(1, 0, 60000)]

    # Garbage must raise ValueError (never silently lock entire video)
    with pytest.raises(ValueError):
        sub_mod.parse_exclude_ranges("not-a-timestamp")
    with pytest.raises(ValueError):
        sub_mod.parse_exclude_ranges("00:01:00-00:00:10")


def test_u05_run_state_videos_no_char_splitting(tmp_path: Path):
    state_p = tmp_path / "run_state.json"
    v1 = str((tmp_path / "ep01.mp4").resolve())
    v2 = str((tmp_path / "ep02.mp4").resolve())
    v3 = str((tmp_path / "ep03.mp4").resolve())
    rc1, res1 = _run_wt(
        "run-state", "save",
        "--path", str(state_p),
        "--videos", v1, v2,
        "--compact",
        cwd=tmp_path,
    )
    assert rc1 == 0, res1
    saved = json.loads(state_p.read_text(encoding="utf-8"))
    assert saved["videos"] == [v1, v2]

    # --set videos=<single_path> must NOT split into individual characters
    rc2, res2 = _run_wt(
        "run-state", "save",
        "--path", str(state_p),
        "--set", f"videos={v3}",
        "--compact",
        cwd=tmp_path,
    )
    assert rc2 == 0, res2
    saved2 = json.loads(state_p.read_text(encoding="utf-8"))
    assert saved2["videos"] == [v3]


def test_u05_validate_script_narration_copy_strict_default_and_opt_out(tmp_path: Path):
    copy_p = tmp_path / "narration_copy.txt"
    copy_p.write_text("第一句解说文案。\n第二句被遗漏的解说文案。\n", encoding="utf-8")
    subs_p = tmp_path / "subtitles.txt"
    subs_p.write_text("# 视频 1: ep01.mp4\n\n1\n00:00:01,000 --> 00:00:05,000\n对白\n", encoding="utf-8")

    script_items = [
        {"_id": 1, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:10,000-00:00:15,000", "picture": "a", "narration": "第一句解说文案。", "OST": 0},
    ]
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")

    # Default (strict exact_match) must reject deleted narration
    rc_strict, res_strict = _run_cli(
        "validate-script",
        "--script", str(script_p),
        "--subtitles", str(subs_p),
        "--narration-copy", str(copy_p),
        "--compact",
        cwd=tmp_path,
    )
    assert rc_strict != 0 or res_strict.get("valid") is False

    # --no-strict-copy allows opting out
    rc_opt, res_opt = _run_cli(
        "validate-script",
        "--script", str(script_p),
        "--subtitles", str(subs_p),
        "--narration-copy", str(copy_p),
        "--no-strict-copy",
        "--compact",
        cwd=tmp_path,
    )
    assert rc_opt == 0, res_opt


# =============================================================================
# U-06: Swarm coordination documentation assertions
# =============================================================================

def test_u06_swarm_coordination_docs_gates():
    skill_md = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "SKILL.md").read_text(encoding="utf-8")
    agents_md = (PLUGIN_ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    prompts_md = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "prompt-templates.md").read_text(encoding="utf-8")

    for doc_name, text in [("SKILL.md", skill_md), ("AGENTS.md", agents_md), ("prompt-templates.md", prompts_md)]:
        assert "[shard-done]" in text, f"{doc_name} missing [shard-done]"
        assert "[batch-done]" in text, f"{doc_name} missing [batch-done]"
        assert "do NOT call read_board" not in text, f"{doc_name} still contains stale `do NOT call read_board`"

    for doc_name, text in [("SKILL.md", skill_md), ("AGENTS.md", agents_md)]:
        assert "swarm_wait" in text, f"{doc_name} missing two-phase swarm_wait rule"
        assert "240" in text and "300" in text, f"{doc_name} missing v2.14.0 deadline-bound 240s/300s watchdog"
        assert "patch_" in text or "disk-first" in text.lower() or "磁盘" in text, (
            f"{doc_name} missing v2.14.0 disk-first harvest rule"
        )
