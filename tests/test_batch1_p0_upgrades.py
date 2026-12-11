#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Unit & CLI integration tests for Batch 1 (P0 Core Speedup Pack):
- P0-1: Pure-stdlib _worker_tools.py v2.2.0 subcommands, auto version sync, phase_b_handoff.md
- P0-2: plan-recheck LPT bin-packing, interval<=1.0 pad tightening, --custom-window, hook warnings, cameo soft-exclude
- P0-3: slice-verify elastic concurrency packing (38 sheets -> [7,7,6,6,6,6], 56 sheets -> 8x7)
- P0-4: audit-copy nargs="+" multi-delimiter parsing, packaging_linter smart drama name normalization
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
from packaging_linter import lint_packaging, normalize_core_drama_name  # noqa: E402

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


def test_p0_2_lpt_packing_60_sheets_18_windows_spread_le_2():
    # 18 windows totaling 60 sheets: 6x4 + 12x3 = 60
    windows = []
    for i in range(18):
        sh = 4 if i < 6 else 3
        windows.append({"name": f"win_{i+1:02d}", "start": float(i * 60), "estimated_sheets": sh, "clip_ids": [i + 1]})
    groups = cli_mod._pack_windows_lpt(windows, max_sheets=8, max_workers=6)
    assert len(groups) == 6
    loads = [sum(w["estimated_sheets"] for w in g) for g in groups]
    assert sum(loads) == 60
    assert max(loads) - min(loads) <= 2
    assert sorted(loads) == [10, 10, 10, 10, 10, 10]


def test_p0_3_slice_verify_elastic_38_sheets_and_56_sheets(tmp_path: Path):
    # Build 38 sheets in verify_manifest.json with 1 clip per sheet -> expect 6 shards [7,7,6,6,6,6]
    sheets_dir = tmp_path / "sheets38"
    sheets_dir.mkdir()
    script_items = []
    manifest_sheets = []
    for idx in range(1, 39):
        sp = sheets_dir / f"verify_sheet_{idx:02d}.jpg"
        sp.write_bytes(b"fakejpg")
        script_items.append({
            "_id": idx,
            "video_id": 1,
            "video_name": "ep.mp4",
            "timestamp": f"00:{idx // 60:02d}:{idx % 60:02d},000-00:{(idx + 1) // 60:02d}:{(idx + 1) % 60:02d},000",
            "picture": f"scene {idx}",
            "narration": f"解说句子{idx}。",
            "OST": 0,
        })
        manifest_sheets.append({"sheet_path": str(sp), "clips": [{"_id": idx}]})
    (sheets_dir / "verify_manifest.json").write_text(json.dumps({"sheets": manifest_sheets}), encoding="utf-8")
    script_p = tmp_path / "script38.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")

    # 1. Test film_narration_cli._slice_verify_sheets
    res_cli = cli_mod._slice_verify_sheets(
        script_items=script_items,
        script_path_str=str(script_p),
        sheets_dir=sheets_dir,
        out_dir=tmp_path / "out_cli",
        max_sheets_per_shard=6,
        max_workers=6,
        soft_max_sheets=8,
    )
    assert res_cli["shard_count"] == 6
    assert [s["sheet_count"] for s in res_cli["shards"]] == [7, 7, 6, 6, 6, 6]

    # 2. Test worker_tools_template.py slice-verify (pure stdlib)
    code, res_wt = _run_wt(
        "slice-verify",
        "--script", str(script_p),
        "--sheets-dir", str(sheets_dir),
        "--output-dir", str(tmp_path / "out_wt"),
        cwd=tmp_path,
    )
    assert code == 0
    assert res_wt["shard_count"] == 6
    assert [s["sheet_count"] for s in res_wt["shards"]] == [7, 7, 6, 6, 6, 6]

    # 3. Overflow: 56 sheets -> 8 shards of 7 (2 balanced batches of 4+4)
    assert cli_mod._compute_elastic_shard_count(56, max_sheets=6, max_workers=6, soft_max_sheets=8) == 8


def test_p0_4_audit_copy_forbid_mixed_delimiters(tmp_path: Path):
    copy_p = tmp_path / "copy.txt"
    copy_p.write_text("他们在1956年翻出了一本旧账本，里面记录着秘密笔记本的线索。", encoding="utf-8")

    # Space-separated nargs="+" + comma + Chinese comma mixed
    code, res_wt = _run_wt(
        "audit-copy",
        "--copy", str(copy_p),
        "--forbid", "账本", "笔记本，1956,不存在词",
        "--require", "线索", "旧账本",
        cwd=tmp_path,
    )
    assert code == 0
    assert res_wt["passed"] is False
    assert set(res_wt["forbid_hits"]) == {"账本", "笔记本", "1956"}
    assert res_wt["missing_required"] == []

    # Also verify CLI parser directly
    parser = cli_mod.build_parser()
    ns = parser.parse_args(["audit-copy", "--copy", str(copy_p), "--forbid", "账本", "笔记本", "1956"])
    assert cli_mod._flatten_term_args(ns.forbid) == ["账本", "笔记本", "1956"]


def test_p0_4_packaging_linter_drama_name_normalization(tmp_path: Path):
    raw_dn = "第二个信号 第2集（Signal S02E02）"
    assert normalize_core_drama_name(raw_dn) == "第二个信号"

    title = "苦等10年回归！刚重逢就刀疯，他打通1989求杀掉自己《第二个信号》02"
    thumb = "时间线彻底失控"
    res = lint_packaging(title, thumb, platform="bilibili", drama_name=raw_dn)
    assert res["passed"] is True
    assert res["seo_drama_present"] is True
    assert res["core_drama_name"] == "第二个信号"
    assert not any("精确作品名" in w for w in res["warnings"])

    # Also verify worker_tools_template.py lint-packaging
    code, res_wt = _run_wt(
        "lint-packaging",
        "--title", title,
        "--thumb", thumb,
        "--platform", "bilibili",
        "--drama-name", raw_dn,
        cwd=tmp_path,
    )
    assert code == 0
    assert res_wt["passed"] is True
    assert res_wt["seo_drama_present"] is True
    assert res_wt["core_drama_name"] == "第二个信号"


def test_p0_2_plan_recheck_custom_window_hook_warning_and_pad_10s(tmp_path: Path):
    items = [
        # _id=3 in opening Hook zone (will be overridden by --custom-window)
        {"_id": 3, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:07:24,000-00:07:28,000", "picture": "错位医院", "narration": "海滩坠车烈火。", "OST": 0},
        # _id=4 in opening Hook zone WITHOUT --custom-window -> triggers hook_window_warnings
        {"_id": 4, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:08:00,000-00:08:03,500", "picture": "开场悬念", "narration": "他接通了1989对讲机。", "OST": 0},
        # _id=20 medium clip 3.0s -> triggers interval=0.75s and pad tightened from 15s to 10s
        {"_id": 20, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:12:00,000-00:12:03,000", "picture": "中景镜头", "narration": "走廊里脚步声逼近。", "OST": 0},
    ]
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "recheck"

    parser = cli_mod.build_parser()
    ns = parser.parse_args([
        "plan-recheck",
        "--script", str(script_p),
        "--video", str(tmp_path / "missing.mp4"),
        "--clip-ids", "3,4,20",
        "--custom-window", "3:00:19:25-00:19:50",
        "--pad", "15",
        "--output-dir", str(out_dir),
    ])
    cli_mod.cmd_plan_recheck(ns)
    manifest = json.loads((out_dir / "recheck_plan_manifest.json").read_text(encoding="utf-8"))

    # Check custom window for _id=3
    w_custom = [w for w in manifest["windows"] if w["clip_ids"] == [3]][0]
    assert w_custom["custom_window"] is True
    assert w_custom["start"] == 1165.0 and w_custom["end"] == 1190.0

    # Check hook warning emitted for _id=4, NOT for _id=3 (since _id=3 has custom window)
    warn_ids = [w["_id"] for w in manifest["hook_window_warnings"]]
    assert 4 in warn_ids and 3 not in warn_ids

    # Check _id=20 (3.0s -> interval=0.75s <= 1.0 -> pad tightened to 10s: 720-10=710 .. 723+10=733)
    w_med = [w for w in manifest["windows"] if w["clip_ids"] == [20]][0]
    assert w_med["interval"] == 0.75
    assert w_med["start"] == 710.0 and w_med["end"] == 733.0


def test_p0_2_cameo_soft_exclude_in_split_and_validate(tmp_path: Path):
    sub_p = tmp_path / "combined_subtitles.txt"
    sub_p.write_text(
        "# 视频 1: ep.mp4\n\n"
        "1\n00:00:10,000 --> 00:00:14,000\n正片对白开始。\n\n"
        "2\n00:00:40,000 --> 00:00:44,000\n感谢演员金某客串演出\n\n"
        "3\n00:01:00,000 --> 00:01:04,000\n正片继续推进。\n",
        encoding="utf-8",
    )
    # 1. split-episode via _worker_tools.py detects soft_exclude_ranges (38s..46s)
    code_se, res_se = _run_wt(
        "split-episode",
        "--subtitles", str(sub_p),
        "--output-dir", str(tmp_path / "shards"),
        cwd=tmp_path,
    )
    assert code_se == 0
    assert len(res_se["soft_exclude_ranges"]) == 1
    assert res_se["soft_exclude_ranges"][0]["start_sec"] == 38.0
    assert res_se["soft_exclude_ranges"][0]["end_sec"] == 46.0

    # 2. validate-script warns CAMEO_CREDIT_OVERLAP when a clip overlaps 38s..46s
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps([
        {"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:10,000-00:00:14,000", "picture": "开场", "narration": "正片开场解说。", "OST": 0},
        {"_id": 2, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:41,000-00:00:45,000", "picture": "客串镜头", "narration": "误切到客串致谢。", "OST": 0},
    ], ensure_ascii=False), encoding="utf-8")

    code_vs, res_vs = _run_wt(
        "validate-script",
        "--script", str(script_p),
        "--subtitles", str(sub_p),
        "--no-probe",
        cwd=tmp_path,
    )
    assert code_vs == 0
    assert any("CAMEO_CREDIT_OVERLAP" in w for w in res_vs["warnings"])


def test_p0_1_worker_tools_version_sync_and_phase_b_handoff(tmp_path: Path):
    work_dir = tmp_path / "work_v2"
    work_dir.mkdir()
    # Seed stale v1 _worker_tools.py
    stale = work_dir / "_worker_tools.py"
    stale.write_text('# stale old worker tools\nWORKER_TOOLS_VERSION = "1.0.0"\n', encoding="utf-8")

    # Calling _emit_worker_tools should auto-upgrade to the template's current version
    synced = cli_mod._emit_worker_tools(work_dir)
    assert Path(synced) == stale
    assert cli_mod._read_worker_tools_version(stale) == cli_mod._read_worker_tools_version(WORKER_TOOLS)

    # run-state save via workspace-local _worker_tools.py auto-generates phase_b_handoff.md
    state_p = work_dir / "run_state.json"
    code_rs, res_rs = _run_wt(
        "run-state", "save",
        "--path", str(state_p),
        "--phase", "phase_a_complete",
        "--work-dir", str(work_dir),
        "--video", str(tmp_path / "ep02.mp4"),
        "--exclude-ranges", "00:00:00-00:00:10",
        cwd=work_dir,
    )
    assert code_rs == 0
    handoff_p = Path(res_rs["handoff_path"])
    assert handoff_p.exists()
    handoff_txt = handoff_p.read_text(encoding="utf-8")
    assert "Phase B (Stage 4–5)" in handoff_txt
    assert str(state_p) in handoff_txt
    assert "00:00:00-00:00:10" in handoff_txt

    # series-profile save & show via _worker_tools.py
    sp_p = work_dir / "series_profile.json"
    code_sp, res_sp = _run_wt(
        "series-profile", "save",
        "--path", str(sp_p),
        "--set", "render_options.subtitle_mask_enabled=true",
        cwd=work_dir,
    )
    assert code_sp == 0
    assert res_sp["profile"]["render_options"]["subtitle_mask_enabled"] is True

    # merge-scripts --json-only via _worker_tools.py
    p1 = work_dir / "part1.json"
    p2 = work_dir / "part2.json"
    p1.write_text(json.dumps([{"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:01,000-00:00:05,000", "picture": "a", "narration": "第一句解说。", "OST": 0}], ensure_ascii=False), encoding="utf-8")
    p2.write_text(json.dumps([{"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:06,000-00:00:10,000", "picture": "b", "narration": "播放原片+1", "OST": 1}], ensure_ascii=False), encoding="utf-8")
    code_ms, res_ms = _run_wt(
        "merge-scripts",
        "--inputs", str(p1), str(p2),
        "--output", str(work_dir / "merged.json"),
        "--json-only",
        cwd=work_dir,
    )
    assert code_ms == 0
    merged = json.loads((work_dir / "merged.json").read_text(encoding="utf-8"))
    assert [m["_id"] for m in merged] == [1, 2]
    assert merged[1]["narration"] == "播放原片+2"


def test_p0_1_version_metadata_aligned():
    import re
    plugin_json = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
    pyproject_txt = (PLUGIN_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject_txt, re.M)
    assert m is not None
    wt_ver = cli_mod._read_worker_tools_version(WORKER_TOOLS)
    assert plugin_json["version"] == m.group(1) == wt_ver
