#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Unit & CLI integration tests for Evaluation & QA Model Routing (Gemini 4-only default):
- Gemini 4 Neon (Medium) default visual QA + adaptive Gemini 4 Neon (High) hard-shard escalation
- Deterministic Stage 4B `slice-verify` shard difficulty classification (CLI + _worker_tools.py parity)
- Deterministic Stage 4C `plan-recheck` shard difficulty classification (`0.5s` dense / Hook / cluster / neighbor shift)
- Cross-file documentation & rules consistency guard (Claude models excluded by default; Gemini 4 only)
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


def test_b5_vf_shard_difficulty_classification_parity(tmp_path: Path):
    # Shard 1: standard monotonic clips (>= 4s each) -> difficulty=medium, recommended=Medium
    # Shard 2: dense rapid-cut short OST=0 clips (< 2.5s ratio >= 0.35) -> difficulty=high, recommended=High
    # Shard 3: non-monotonic flashback jumps (>= 3) -> difficulty=high, recommended=High
    script_items = [
        # Shard 1 (IDs 1..6)
        {"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:10,000-00:00:15,000", "picture": "a", "narration": "第一句正常镜头。", "OST": 0},
        {"_id": 2, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:16,000-00:00:21,000", "picture": "b", "narration": "第二句正常镜头。", "OST": 0},
        {"_id": 3, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:22,000-00:00:27,000", "picture": "c", "narration": "播放原片+3", "OST": 1},
        {"_id": 4, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:28,000-00:00:33,000", "picture": "d", "narration": "第四句正常镜头。", "OST": 0},
        {"_id": 5, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:34,000-00:00:39,000", "picture": "e", "narration": "第五句正常镜头。", "OST": 0},
        {"_id": 6, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:40,000-00:00:45,000", "picture": "f", "narration": "第六句正常镜头。", "OST": 0},
        # Shard 2 (IDs 7..12): 4 out of 6 OST=0 clips < 2.5s (66.7% >= 35%)
        {"_id": 7, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:01:00,000-00:01:01,800", "picture": "g", "narration": "快切特写一。", "OST": 0},
        {"_id": 8, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:01:02,000-00:01:03,900", "picture": "h", "narration": "快切特写二。", "OST": 0},
        {"_id": 9, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:01:04,000-00:01:06,000", "picture": "i", "narration": "快切特写三。", "OST": 0},
        {"_id": 10, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:01:06,500-00:01:08,500", "picture": "j", "narration": "快切特写四。", "OST": 0},
        {"_id": 11, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:01:10,000-00:01:15,000", "picture": "k", "narration": "普通镜头五。", "OST": 0},
        {"_id": 12, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:01:16,000-00:01:21,000", "picture": "l", "narration": "普通镜头六。", "OST": 0},
        # Shard 3 (IDs 13..18): 3 non-monotonic jumps (flashback cross-cuts)
        {"_id": 13, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:05:00,000-00:05:05,000", "picture": "m", "narration": "现在线一。", "OST": 0},
        {"_id": 14, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:02:10,000-00:02:15,000", "picture": "n", "narration": "闪回一。", "OST": 0},
        {"_id": 15, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:05:10,000-00:05:15,000", "picture": "o", "narration": "现在线二。", "OST": 0},
        {"_id": 16, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:02:20,000-00:02:25,000", "picture": "p", "narration": "闪回二。", "OST": 0},
        {"_id": 17, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:05:20,000-00:05:25,000", "picture": "q", "narration": "现在线三。", "OST": 0},
        {"_id": 18, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:02:30,000-00:02:35,000", "picture": "r", "narration": "闪回三。", "OST": 0},
    ]

    script_p = tmp_path / "script_validated.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")

    sheets_dir = tmp_path / "verify_sheets"
    sheets_dir.mkdir()
    manifest_sheets = []
    for idx, cid_group in enumerate([[1, 2, 3, 4, 5, 6], [7, 8, 9, 10, 11, 12], [13, 14, 15, 16, 17, 18]], start=1):
        sp = sheets_dir / f"verify_sheet_{idx:03d}.jpg"
        sp.write_bytes(b"fakejpg")
        manifest_sheets.append({"sheet_path": str(sp), "clips": [{"_id": c} for c in cid_group]})
    (sheets_dir / "verify_manifest.json").write_text(json.dumps({"sheets": manifest_sheets}, ensure_ascii=False), encoding="utf-8")

    # 1. Main CLI _slice_verify_sheets
    cli_out = cli_mod._slice_verify_sheets(
        script_items=script_items,
        script_path_str=str(script_p),
        sheets_dir=sheets_dir,
        out_dir=tmp_path / "out_cli",
        max_sheets_per_shard=1,
        max_workers=6,
        soft_max_sheets=1,
    )
    assert cli_out["shard_count"] == 3
    s1, s2, s3 = cli_out["shards"]
    assert s1["difficulty"] == "medium"
    assert s1["recommended_thinking"] == "Medium"
    assert s1["recommended_model"] == "Gemini 4 Neon (Medium)"

    assert s2["difficulty"] == "high"
    assert s2["recommended_thinking"] == "High"
    assert s2["recommended_model"] == "Gemini 4 Neon (High)"
    assert any("short_ost0_ratio" in r for r in s2["difficulty_reasons"])

    assert s3["difficulty"] == "high"
    assert s3["recommended_thinking"] == "High"
    assert s3["recommended_model"] == "Gemini 4 Neon (High)"
    assert any("non_monotonic_jumps" in r for r in s3["difficulty_reasons"])

    # Verify vf_slice_*.json persists recommended_model
    s2_json = json.loads(Path(s2["slice_json"]).read_text(encoding="utf-8"))
    assert s2_json["recommended_model"] == "Gemini 4 Neon (High)"

    # 2. _worker_tools.py slice-verify parity
    rc, wt_out = _run_wt(
        "slice-verify",
        "--script", str(script_p),
        "--sheets-dir", str(sheets_dir),
        "--output-dir", str(tmp_path / "out_wt"),
        "--max-sheets-per-shard", "1",
        "--soft-max-sheets", "1",
        cwd=tmp_path,
    )
    assert rc == 0
    assert wt_out["shard_count"] == 3
    for c_sh, w_sh in zip(cli_out["shards"], wt_out["shards"]):
        assert c_sh["difficulty"] == w_sh["difficulty"]
        assert c_sh["recommended_thinking"] == w_sh["recommended_thinking"]
        assert c_sh["recommended_model"] == w_sh["recommended_model"]
        assert c_sh["difficulty_reasons"] == w_sh["difficulty_reasons"]


def test_b5_plan_recheck_shard_difficulty_routing(tmp_path: Path):
    # Direct unit test of _classify_recheck_shard_difficulty across all triggers
    res_std = cli_mod._classify_recheck_shard_difficulty(
        [{"name": "win_01", "clip_ids": [20], "interval": 1.5, "custom_window": False}],
        [{"adjustable_neighbors": []}],
    )
    assert res_std["difficulty"] == "medium"
    assert res_std["recommended_thinking"] == "Medium"
    assert res_std["recommended_model"] == "Gemini 4 Neon (Medium)"

    res_dense = cli_mod._classify_recheck_shard_difficulty(
        [{"name": "win_02", "clip_ids": [25], "interval": 0.5, "custom_window": False}],
        [{"adjustable_neighbors": []}],
    )
    assert res_dense["difficulty"] == "medium"
    assert res_dense["recommended_thinking"] == "Medium"
    assert res_dense["recommended_model"] == "Gemini 4 Neon (Medium)"
    assert "dense_0.5s_window" not in res_dense["difficulty_reasons"]

    res_hook = cli_mod._classify_recheck_shard_difficulty(
        [{"name": "win_03", "clip_ids": [3], "interval": 1.0, "custom_window": True}],
        [{"adjustable_neighbors": []}],
    )
    assert res_hook["difficulty"] == "high"
    assert res_hook["recommended_model"] == "Gemini 4 Neon (High)"
    assert "hook_or_custom_window" in res_hook["difficulty_reasons"]

    res_cluster = cli_mod._classify_recheck_shard_difficulty(
        [{"name": "win_04", "clip_ids": [40, 41, 42], "interval": 1.5, "custom_window": False}],
        [{"adjustable_neighbors": []}],
    )
    assert res_cluster["difficulty"] == "high"
    assert res_cluster["recommended_model"] == "Gemini 4 Neon (High)"
    assert "multi_clip_cluster>=3" in res_cluster["difficulty_reasons"]

    res_neighbors = cli_mod._classify_recheck_shard_difficulty(
        [{"name": "win_05", "clip_ids": [55], "interval": 1.5, "custom_window": False}],
        [{"adjustable_neighbors": [{"_id": 54}, {"_id": 56}]}],
    )
    assert res_neighbors["difficulty"] == "medium"
    assert res_neighbors["recommended_thinking"] == "Medium"
    assert res_neighbors["recommended_model"] == "Gemini 4 Neon (Medium)"
    assert "coordinated_neighbor_shift" not in res_neighbors["difficulty_reasons"]

    # End-to-end cmd_plan_recheck CLI check (without --extract, no video needed)
    script_items = [
        {"_id": 2, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:10,000-00:00:15,000", "picture": "hook", "narration": "开场悬念钩子。", "OST": 0},
        {"_id": 30, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:05:10,000-00:05:16,000", "picture": "std", "narration": "中段普通画面。", "OST": 0},
    ]
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "recheck_out"

    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "film_narration_cli.py"),
            "plan-recheck",
            "--script", str(script_p),
            "--clip-ids", "2,30",
            "--video", str(tmp_path / "missing_ok.mp4"),
            "--max-sheets-per-shard", "1",
            "--max-workers", "6",
            "--output-dir", str(out_dir),
            "--compact",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    res = json.loads(proc.stdout)
    assert res["shard_count"] == 2
    by_cid = {sh["clip_ids"][0]: sh for sh in res["shards"]}
    assert by_cid[2]["recommended_model"] == "Gemini 4 Neon (High)"
    assert by_cid[30]["recommended_model"] == "Gemini 4 Neon (Medium)"

    shard_hook = json.loads(Path(by_cid[2]["shard_json"]).read_text(encoding="utf-8"))
    assert shard_hook["recommended_model"] == "Gemini 4 Neon (High)"
    assert "hook_or_custom_window" in shard_hook["difficulty_reasons"]


def test_b5_eval_model_routing_docs_consistency():
    skill_md = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "SKILL.md").read_text(encoding="utf-8")
    routing_md = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "model-routing.md").read_text(encoding="utf-8")
    prompts_md = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "prompt-templates.md").read_text(encoding="utf-8")
    playbook_md = (PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "troubleshooting-and-best-practices.md").read_text(encoding="utf-8")
    agents_md = (PLUGIN_ROOT / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    readme_md = (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")
    readme_en = (PLUGIN_ROOT / "README_EN.md").read_text(encoding="utf-8")
    plugin_json = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))

    # 1. Gemini 4-only routing present across all docs; no active Claude Sonnet 5.5 (Low/Medium) assignments
    for text in (skill_md, routing_md, prompts_md, playbook_md, agents_md, readme_md, readme_en, plugin_json["description"]):
        assert "Gemini 4" in text
    for text in (skill_md, routing_md, prompts_md, playbook_md, agents_md, plugin_json["description"]):
        assert "Claude Sonnet 5.5 (Low)" not in text
        assert "Claude Sonnet 5.5 (Medium)" not in text

    # 2. Gemini 4 Carbon and Claude models remain explicitly excluded by default
    for text in (skill_md, routing_md, agents_md, readme_md, readme_en):
        assert "Gemini 4 Carbon" in text and "Claude Opus 5.5" in text and "Claude Sonnet 5.5" in text

    # 3. Default QA uses Gemini 4 Neon (Medium); no stale Gemini 4 Neon (Low) primary QA
    for text in (skill_md, prompts_md, agents_md):
        assert "Gemini 4 Neon (Medium)" in text
        assert "Gemini 4 Neon (Low)" not in text

    # 4. Stage 4B/4C prompt templates & SKILL assign Gemini 4 Neon (Medium / High) with zero Claude references in prompts
    assert "Claude" not in prompts_md
    assert "Gemini 4 Neon (Medium / High)" in prompts_md
    assert "Gemini 4 Neon (Medium)` (auto-escalate shard to `Gemini 4 Neon (High)`" in skill_md

    # 5. Fallback chain in model-routing.md uses Gemini 4 tiers only
    assert "`Gemini 4 Neon (High)` -> `Gemini 4 Neon (Medium)` -> `Gemini 4 Hydrogen (High)`" in routing_md
    assert "`Gemini 4 Neon (Medium)` -> `Gemini 4 Hydrogen (High)` -> `Gemini 4 Hydrogen (Medium)`" in routing_md
