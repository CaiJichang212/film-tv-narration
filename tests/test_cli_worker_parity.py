#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""CLI <-> _worker_tools.py parity tests (U-12):
1. Every CLI subcommand and every _worker_tools.py subcommand supports `--compact`
2. CLI registers all parity subcommands: `check-shard`, `query-cuts`, `slice-ids`,
   `voice-config-show`, `check-patch`, `inspect-clips`
3. `parse_exclude_ranges` strict parity across 12+ valid & invalid inputs between
   `subtitle_engine.py` and `worker_tools_template.py`
4. `worker_tools_template.py` remains 100% pure Python stdlib (zero third-party imports)
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"
WORKER_TOOLS = SCRIPTS_DIR / "worker_tools_template.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import film_narration_cli as cli_mod  # noqa: E402
import packaging_linter as pkg_mod  # noqa: E402
import subtitle_engine as sub_mod  # noqa: E402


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


def _load_worker_tools_module():
    spec = importlib.util.spec_from_file_location("worker_tools_template_mod", str(WORKER_TOOLS))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _iter_leaf_subparsers(parser: argparse.ArgumentParser, prefix: str = ""):
    """Yield (full_cmd_name, subparser) for all leaf subcommands (and sub-subcommands)."""
    sub_actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if not sub_actions:
        return
    for sa in sub_actions:
        for name, sp in sa.choices.items():
            full_name = f"{prefix} {name}".strip()
            nested = [a for a in sp._actions if isinstance(a, argparse._SubParsersAction)]
            if nested:
                yield from _iter_leaf_subparsers(sp, prefix=full_name)
            else:
                yield full_name, sp


def _parser_has_flag(parser: argparse.ArgumentParser, flag: str) -> bool:
    for action in parser._actions:
        if flag in (action.option_strings or []):
            return True
    return False


def test_u12_every_cli_subcommand_supports_compact():
    parser = cli_mod.build_parser()
    leaves = list(_iter_leaf_subparsers(parser))
    assert len(leaves) >= 35, f"Expected >=35 CLI subcommands, found {len(leaves)}"

    missing = [name for name, sp in leaves if not _parser_has_flag(sp, "--compact")]
    assert missing == [], f"CLI subcommands missing --compact: {missing}"


def test_u12_every_worker_tools_subcommand_supports_compact(monkeypatch):
    wt_mod = _load_worker_tools_module()
    captured: list[argparse.ArgumentParser] = []

    class _StopParse(Exception):
        pass

    def _capture_parse(self, *args, **kwargs):
        captured.append(self)
        raise _StopParse()

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", _capture_parse)
    with pytest.raises(_StopParse):
        wt_mod.main()

    assert len(captured) == 1
    parser = captured[0]
    leaves = list(_iter_leaf_subparsers(parser))
    assert len(leaves) >= 15, f"Expected >=15 worker_tools subcommands, found {len(leaves)}"

    missing = [name for name, sp in leaves if not _parser_has_flag(sp, "--compact")]
    assert missing == [], f"_worker_tools.py subcommands missing --compact: {missing}"


def test_u12_cli_registers_all_worker_parity_subcommands():
    parser = cli_mod.build_parser()
    sub_actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    top_level = set()
    for sa in sub_actions:
        top_level.update(sa.choices.keys())

    required = {
        "check-shard",
        "query-cuts",
        "slice-ids",
        "voice-config-show",
        "check-patch",
        "inspect-clips",
    }
    missing = required - top_level
    assert not missing, f"CLI missing parity subcommands: {sorted(missing)}"


@pytest.mark.parametrize(
    "raw_input",
    [
        "",
        "00:00:00-00:01:30",
        "00:00:00,000-00:01:30,500",
        "1:00:00:00-00:01:30",
        "2:00:39:00-00:42:00",
        "1@00:00:00-00:01:00",
        "v2:00:10:00,250-00:12:30,750",
        "1:00:39:00,500-00:42:00,000,2:00:39:00,000-00:42:00,500",
        "1:00:00:00-00:01:00; 2@00:40:00-00:43:00",
        "0-90, 2340-2520",
        "00:01:00.500-00:02:00.250",
    ],
)
def test_u12_parse_exclude_ranges_valid_parity(raw_input: str):
    wt_mod = _load_worker_tools_module()
    wt_fn = getattr(wt_mod, "parse_exclude_ranges", None) or getattr(wt_mod, "_parse_exclude_ranges")
    assert sub_mod.parse_exclude_ranges(raw_input) == wt_fn(raw_input)


@pytest.mark.parametrize(
    "bad_input",
    [
        "garbage",
        "abc-def",
        "00:05:00-00:01:00",
        "1:bad-00:01:00",
        "1:00:01:00-",
        "foo@00:00:00-00:01:00",
    ],
)
def test_u12_parse_exclude_ranges_invalid_parity_raises_value_error(bad_input: str):
    wt_mod = _load_worker_tools_module()
    wt_fn = getattr(wt_mod, "parse_exclude_ranges", None) or getattr(wt_mod, "_parse_exclude_ranges")
    with pytest.raises(ValueError):
        sub_mod.parse_exclude_ranges(bad_input)
    with pytest.raises(ValueError):
        wt_fn(bad_input)


def test_u12_worker_tools_is_pure_stdlib():
    tree = ast.parse(WORKER_TOOLS.read_text(encoding="utf-8"))
    stdlib_names = set(sys.stdlib_module_names)
    non_stdlib = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_pkg = alias.name.split(".")[0]
                if root_pkg not in stdlib_names:
                    non_stdlib.append(root_pkg)
        elif isinstance(node, ast.ImportFrom) and node.module:
            root_pkg = node.module.split(".")[0]
            if root_pkg not in stdlib_names:
                non_stdlib.append(root_pkg)
    assert non_stdlib == [], f"worker_tools_template.py has non-stdlib imports: {non_stdlib}"


# =============================================================================
# v2.13.0 Expanded Parity Tests
# =============================================================================

@pytest.mark.parametrize(
    "sample",
    [
        "",
        "今天天气很好",
        "今天，天气，很好。",
        "他停住了脚步……",
        "1895年冬天，一切改变了！",
        "2024年的这场危机无人能料。",
        "特工007潜入了基地。",
        "悬赏100000000元！",
        "成功率只有50%，A+B=C？",
        "《洛基》第一季「神圣时间线」",
        "Hello world, welcome to TVA!",
    ],
)
def test_v213_spoken_equivalent_chars_exact_parity(sample: str):
    wt_mod = _load_worker_tools_module()
    sub_val = sub_mod.spoken_equivalent_chars(sample)
    wt_val = wt_mod.spoken_equivalent_chars(sample)
    assert sub_val == pytest.approx(wt_val, abs=1e-6), f"Mismatch on {sample!r}: sub={sub_val}, wt={wt_val}"


def test_v213_resolve_validation_cps_pair_485_and_default_1x(tmp_path: Path, monkeypatch):
    wt_mod = _load_worker_tools_module()
    missing_cfg = tmp_path / "does_not_exist_voice_config.toml"
    monkeypatch.setattr(cli_mod, "DEFAULT_VOICE_CONFIG_PATH", missing_cfg, raising=False)
    monkeypatch.setattr(cli_mod, "DEFAULT_PROFILE_PATH", missing_cfg, raising=False)
    monkeypatch.setattr(wt_mod, "DEFAULT_VOICE_CONFIG_PATH", missing_cfg, raising=False)
    monkeypatch.setattr(wt_mod, "DEFAULT_PROFILE_PATH", missing_cfg, raising=False)
    monkeypatch.setattr(wt_mod, "DEFAULT_VOICE_PROFILE_PATH", missing_cfg, raising=False)
    monkeypatch.chdir(tmp_path)

    # 1. At 1.2x explicit voice_rate, p10_safe_cps must be exact 4.85 (not 4.802)
    exp_cli_12, p10_cli_12 = cli_mod._resolve_validation_cps_pair(1.2)
    exp_wt_12, p10_wt_12 = wt_mod._resolve_validation_cps_pair(1.2)
    assert p10_cli_12 == pytest.approx(4.85, abs=1e-3)
    assert p10_wt_12 == pytest.approx(4.85, abs=1e-3)
    assert exp_cli_12 == pytest.approx(exp_wt_12, abs=1e-3)

    # 2. When voice_config.toml is absent and explicit rate <= 0, default voice_rate must be 1.0x
    rate_cli = cli_mod._resolve_validation_voice_rate(0.0)
    rate_wt = wt_mod._resolve_validation_voice_rate(0.0)
    assert rate_cli == pytest.approx(1.0, abs=1e-6)
    assert rate_wt == pytest.approx(1.0, abs=1e-6)
    exp_cli_10, p10_cli_10 = cli_mod._resolve_validation_cps_pair(rate_cli)
    exp_wt_10, p10_wt_10 = wt_mod._resolve_validation_cps_pair(rate_wt)
    assert p10_cli_10 == pytest.approx(4.85 / 1.2, abs=1e-2)
    assert p10_wt_10 == pytest.approx(p10_cli_10, abs=1e-3)
    assert exp_cli_10 == pytest.approx(exp_wt_10, abs=1e-3)


def test_v213_check_patch_canonical_replace_with_and_delete_parity(tmp_path: Path):
    script_items = [
        {"_id": 1, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:10,000-00:00:18,000", "picture": "a", "narration": "第一句旁白，第二句旁白。", "OST": 0},
        {"_id": 2, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:20,000-00:00:26,000", "picture": "b", "narration": "第三句旁白。", "OST": 0},
    ]
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")

    # 1. Valid canonical replace_with + delete: true
    p_valid = tmp_path / "p_valid.json"
    p_valid.write_text(
        json.dumps([
            {
                "_id": 1,
                "replace_with": [
                    {"timestamp": "00:00:10,000-00:00:14,000", "narration": "第一句旁白，"},
                    {"timestamp": "00:00:14,000-00:00:18,000", "narration": "第二句旁白。"},
                ],
            },
            {"_id": 2, "delete": True},
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    rc1, r1 = _run_cli("check-patch", "--script", str(script_p), "--patch", str(p_valid), "--compact", cwd=tmp_path)
    rc2, r2 = _run_wt("check-patch", "--script", str(script_p), "--patch", str(p_valid), "--compact", cwd=tmp_path)
    assert rc1 == 0 and rc2 == 0
    assert r1["valid"] is True and r2["valid"] is True

    # 2. Invalid replace_with: internal overlap (>0ms)
    p_overlap = tmp_path / "p_overlap.json"
    p_overlap.write_text(
        json.dumps([
            {
                "_id": 1,
                "replace_with": [
                    {"timestamp": "00:00:10,000-00:00:15,000", "narration": "第一句旁白，"},
                    {"timestamp": "00:00:14,000-00:00:18,000", "narration": "第二句旁白。"},
                ],
            },
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    rc_o1, r_o1 = _run_cli("check-patch", "--script", str(script_p), "--patch", str(p_overlap), "--compact", cwd=tmp_path)
    rc_o2, r_o2 = _run_wt("check-patch", "--script", str(script_p), "--patch", str(p_overlap), "--compact", cwd=tmp_path)
    assert rc_o1 == 0 and rc_o2 == 0
    assert r_o1["valid"] is False and r_o2["valid"] is False

    # 3. Invalid replace_with: narration concatenation mismatch
    p_mismatch = tmp_path / "p_mismatch.json"
    p_mismatch.write_text(
        json.dumps([
            {
                "_id": 1,
                "replace_with": [
                    {"timestamp": "00:00:10,000-00:00:14,000", "narration": "改写了台词"},
                    {"timestamp": "00:00:14,000-00:00:18,000", "narration": "丢了一半。"},
                ],
            },
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    rc_m1, r_m1 = _run_cli("check-patch", "--script", str(script_p), "--patch", str(p_mismatch), "--compact", cwd=tmp_path)
    rc_m2, r_m2 = _run_wt("check-patch", "--script", str(script_p), "--patch", str(p_mismatch), "--compact", cwd=tmp_path)
    assert rc_m1 == 0 and rc_m2 == 0
    assert r_m1["valid"] is False and r_m2["valid"] is False


def test_v213_audit_copy_hook_parity_and_keep_secret_opening_only(tmp_path: Path):
    wt_mod = _load_worker_tools_module()

    # 1. Exact _score_hook_light vs packaging_linter.score_opening_hook parity
    strong_hook = (
        "14年前一场离奇火灾夺走三条人命！所有人都以为凶手早已伏法，殊不知真凶至今仍在暗中操控全局。"
        "他到底隐藏了什么秘密？"
    )
    weak_hook = "大家好，今天给大家讲一部普通的悬疑剧，剧情慢慢展开，主角开始调查线索。"
    for text in (strong_hook, weak_hook):
        r_pkg = pkg_mod.score_opening_hook(text, title="14年前火灾真凶竟在暗中操控全局", drama_name="测试悬疑剧")
        r_wt = wt_mod._score_hook_light(text, title="14年前火灾真凶竟在暗中操控全局", drama_name="测试悬疑剧")
        assert r_pkg["total_score"] == r_wt["total_score"]
        assert r_pkg["passed"] == r_wt["passed"]
        assert r_pkg["dimensions"] == r_wt["dimensions"]

    # 2. keep_secret check must only block opening hook, allowing finale twist in Act 3!
    pkg_p = tmp_path / "packaging.md"
    pkg_p.write_text(
        "# Packaging Plan\n"
        "- **Selected Title**: 14年前火灾真凶竟在暗中操控全局\n"
        "- **keep_secret**: 真正凶手是老管家\n"
        "- **Core Drama**: 测试悬疑剧\n",
        encoding="utf-8",
    )
    copy_act3_ok = tmp_path / "copy_act3_ok.txt"
    copy_act3_ok.write_text(
        strong_hook + "\n\n"
        + ("主角顺着十四年前的火灾档案逐一排查线索，发现了被刻意篡改的证词记录。" * 6) + "\n\n"
        + "直到最后真相揭晓，真正凶手是老管家，一切谜团终于水落石出。\n",
        encoding="utf-8",
    )
    rc1, r1 = _run_cli("audit-copy", "--copy", str(copy_act3_ok), "--packaging", str(pkg_p), "--compact", cwd=tmp_path)
    rc2, r2 = _run_wt("audit-copy", "--copy", str(copy_act3_ok), "--packaging", str(pkg_p), "--compact", cwd=tmp_path)
    assert rc1 == 0 and rc2 == 0
    assert r1["passed"] is True and r2["passed"] is True

    # Spoiler leaked inside the opening hook -> MUST fail in both CLI and worker_tools
    copy_spoiler_open = tmp_path / "copy_spoiler_open.txt"
    copy_spoiler_open.write_text(
        "14年前火灾真正凶手是老管家！所有人都以为凶手早已伏法，殊不知他一直在暗中操控全局，他究竟为何这么做？\n\n"
        + "随后主角开始调查线索。\n",
        encoding="utf-8",
    )
    rc_s1, r_s1 = _run_cli("audit-copy", "--copy", str(copy_spoiler_open), "--packaging", str(pkg_p), "--compact", cwd=tmp_path)
    rc_s2, r_s2 = _run_wt("audit-copy", "--copy", str(copy_spoiler_open), "--packaging", str(pkg_p), "--compact", cwd=tmp_path)
    assert rc_s1 == 0 and rc_s2 == 0
    assert r_s1["passed"] is False and r_s2["passed"] is False


def test_v213_subcommand_cli_worker_parity_flags(tmp_path: Path):
    # 1. check-shard with 1:, 1@, END
    shard_p = tmp_path / "shard.json"
    shard_p.write_text(
        json.dumps([
            {"_id": 1, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:10,000-00:00:15,000", "picture": "a", "narration": "第一句旁白。", "OST": 0},
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    for wr in ("1:00:00:00,000-END", "1@00:00:00,000-1@00:01:00,000"):
        rc1, r1 = _run_cli("check-shard", "--script", str(shard_p), "--write-range", wr, "--compact", cwd=tmp_path)
        rc2, r2 = _run_wt("check-shard", "--script", str(shard_p), "--write-range", wr, "--compact", cwd=tmp_path)
        assert rc1 == 0 and rc2 == 0
        assert r1["valid"] is True and r2["valid"] is True

    # 2. assemble-visual-notes & assemble-vf-report --inputs alias
    vn_part = tmp_path / "vn_1.md"
    vn_part.write_text("## Boundary\n- Hardcoded Subtitles: no\n", encoding="utf-8")
    vf_part = tmp_path / "vf_1.md"
    vf_part.write_text("| Clip | Status | Note |\n| --- | --- | --- |\n| 1 | PASS | ok |\n", encoding="utf-8")
    for label, runner in (("cli", _run_cli), ("wt", _run_wt)):
        rc_vn, r_vn = runner("assemble-visual-notes", "--inputs", str(vn_part), "--output", str(tmp_path / f"vn_{label}.md"), "--compact", cwd=tmp_path)
        assert rc_vn == 0 and r_vn.get("status") == "ok"
        rc_vf, r_vf = runner("assemble-vf-report", "--inputs", str(vf_part), "--output", str(tmp_path / f"vf_{label}.md"), "--compact", cwd=tmp_path)
        assert rc_vf == 0 and r_vf.get("status") == "ok"

    # 3. query-cuts --video-id
    cuts_p = tmp_path / "scene_cuts.txt"
    cuts_p.write_text(
        "# Scene cuts for video 1: ep01.mp4 (threshold=0.35, min_gap=1.0s, total=2)\n"
        "00:00:10 (10.00s)\n00:00:25 (25.00s)\n"
        "# Scene cuts for video 2: ep02.mp4 (threshold=0.35, min_gap=1.0s, total=1)\n"
        "00:00:12 (12.00s)\n",
        encoding="utf-8",
    )
    rc_q1, r_q1 = _run_cli("query-cuts", "--scene-cuts", str(cuts_p), "--video-id", "2", "--start", "0", "--end", "30", "--compact", cwd=tmp_path)
    rc_q2, r_q2 = _run_wt("query-cuts", "--scene-cuts", str(cuts_p), "--video-id", "2", "--start", "0", "--end", "30", "--compact", cwd=tmp_path)
    assert rc_q1 == 0 and rc_q2 == 0
    assert r_q1["count"] == 1 and r_q2["count"] == 1
    assert r_q1["cuts"][0]["seconds"] == pytest.approx(12.0)
    assert r_q2["cuts"][0]["seconds"] == pytest.approx(12.0)

    # 4. validate-script --no-probe & --videos
    sub_p = tmp_path / "sub.txt"
    sub_p.write_text("# 视频 1: ep01.mp4\n\n1\n00:00:05,000 --> 00:00:20,000\n台词\n", encoding="utf-8")
    rc_v1, r_v1 = _run_cli("validate-script", "--script", str(shard_p), "--subtitles", str(sub_p), "--videos", str(tmp_path / "ep01.mp4"), "--no-probe", "--compact", cwd=tmp_path)
    rc_v2, r_v2 = _run_wt("validate-script", "--script", str(shard_p), "--subtitles", str(sub_p), "--videos", str(tmp_path / "ep01.mp4"), "--no-probe", "--compact", cwd=tmp_path)
    assert rc_v1 == 0 and rc_v2 == 0
    assert r_v1["valid"] is True and r_v2["valid"] is True


def test_v213_prompt_templates_line_range_index_matches_actual_headers():
    pt_path = PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "prompt-templates.md"
    skill_path = PLUGIN_ROOT / "skills" / "film-tv-narration" / "SKILL.md"
    routing_path = PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "model-routing.md"

    pt_lines = pt_path.read_text(encoding="utf-8").splitlines()
    row_re = re.compile(r"\|\s*`§([0-9.]+)`\s*\|[^|]+\|\s*`L(\d+)[–-]L(\d+)`\s*\|")

    def _parse_index(doc_path: Path) -> dict[str, tuple[int, int]]:
        found = {}
        for m in row_re.finditer(doc_path.read_text(encoding="utf-8")):
            found[m.group(1)] = (int(m.group(2)), int(m.group(3)))
        return found

    skill_idx = _parse_index(skill_path)
    routing_idx = _parse_index(routing_path)
    expected_sections = {"0", "1", "1.5", "2", "3", "4", "5", "6", "7", "8"}
    assert set(skill_idx.keys()) == expected_sections, f"SKILL.md index keys mismatch: {skill_idx}"
    assert skill_idx == routing_idx, f"SKILL.md vs model-routing.md index mismatch: {skill_idx} != {routing_idx}"

    for sec, (start_ln, end_ln) in skill_idx.items():
        assert 1 <= start_ln <= end_ln <= len(pt_lines), f"§{sec} range L{start_ln}-L{end_ln} out of bounds (total {len(pt_lines)})"
        line_text = pt_lines[start_ln - 1]
        if sec == "0":
            assert "Board Reporting Protocol" in line_text or "§0" in line_text or "Reporting" in line_text, (
                f"§0 L{start_ln} unexpected header: {line_text!r}"
            )
        else:
            assert line_text.startswith(f"## {sec}") or line_text.startswith(f"## {sec}."), (
                f"§{sec} L{start_ln} does not match section header: {line_text!r}"
            )


# =============================================================================
# v2.14.0 Full Argparse & Behavioral Parity Tests
# =============================================================================

def _capture_wt_parser(monkeypatch) -> argparse.ArgumentParser:
    wt_mod = _load_worker_tools_module()
    captured: list[argparse.ArgumentParser] = []

    class _StopParse(Exception):
        pass

    def _capture_parse(self, *args, **kwargs):
        captured.append(self)
        raise _StopParse()

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", _capture_parse)
    with pytest.raises(_StopParse):
        wt_mod.main()
    assert len(captured) == 1
    return captured[0]


def _parser_option_flags(parser: argparse.ArgumentParser) -> set[str]:
    flags: set[str] = set()
    for action in parser._actions:
        for opt in (action.option_strings or []):
            if opt not in ("-h", "--help"):
                flags.add(opt)
    return flags


def _get_action_by_flag(parser: argparse.ArgumentParser, flag: str):
    for action in parser._actions:
        if flag in (action.option_strings or []):
            return action
    return None


def test_v214_shared_subcommands_argparse_parity(monkeypatch):
    cli_parser = cli_mod.build_parser()
    wt_parser = _capture_wt_parser(monkeypatch)

    cli_leaves = dict(_iter_leaf_subparsers(cli_parser))
    wt_leaves = dict(_iter_leaf_subparsers(wt_parser))
    shared = sorted(set(cli_leaves.keys()) & set(wt_leaves.keys()))
    assert len(shared) >= 16, f"Expected >=16 shared subcommands, found {len(shared)}: {shared}"

    # Every worker_tools subcommand must exist in CLI
    wt_only = sorted(set(wt_leaves.keys()) - set(cli_leaves.keys()))
    assert wt_only == [], f"Subcommands in worker_tools but missing in CLI: {wt_only}"

    # Every option flag accepted by worker_tools on a shared subcommand must exist in CLI
    wt_extra_diffs: dict[str, list[str]] = {}
    cli_extra_diffs: dict[str, list[str]] = {}
    # Explicit narrow allowlist for CLI-only flags that rely on heavy non-stdlib engines (e.g. ffprobe/cv2/ffmpeg)
    allowed_cli_only: dict[str, set[str]] = {
        "validate-script": {"--exclude-ranges", "--voice-config", "--expected-cps", "--p10-safe-cps"},
        "merge-scripts": {
            "--exclude-ranges",
            "--voice-config",
            "--expected-cps",
            "--p10-safe-cps",
            "--max-sheets-per-shard",
            "--max-workers",
            "--slice-output-dir",
            "--soft-max-sheets",
            "--verify-output-dir",
        },
        "check-shard": {"--exclude-ranges", "--voice-config", "--expected-cps", "--p10-safe-cps"},
        "split-episode": {"--exclude-ranges"},
        "run-state save": {"--videos-dir"},
    }
    for cmd in shared:
        cli_flags = _parser_option_flags(cli_leaves[cmd])
        wt_flags = _parser_option_flags(wt_leaves[cmd])
        only_in_wt = sorted(wt_flags - cli_flags)
        only_in_cli = sorted((cli_flags - wt_flags) - allowed_cli_only.get(cmd, set()))
        if only_in_wt:
            wt_extra_diffs[cmd] = only_in_wt
        if only_in_cli:
            cli_extra_diffs[cmd] = only_in_cli

    assert wt_extra_diffs == {}, f"Flags in worker_tools missing from CLI: {wt_extra_diffs}"
    assert cli_extra_diffs == {}, f"Unintended CLI flags missing from worker_tools: {cli_extra_diffs}"

    # Specific v2.14.0 flag semantics parity checks
    for label, leaves in (("cli", cli_leaves), ("wt", wt_leaves)):
        # inspect-clips & slice-ids: --ids nargs="+"
        for sub in ("inspect-clips", "slice-ids"):
            act = _get_action_by_flag(leaves[sub], "--ids")
            assert act is not None and act.nargs == "+", f"{label} {sub} --ids must have nargs='+'"

        # assemble-vf-report: --id-map / --id-remap action="append"
        act_map = _get_action_by_flag(leaves["assemble-vf-report"], "--id-map")
        assert act_map is not None and isinstance(act_map, argparse._AppendAction), (
            f"{label} assemble-vf-report --id-map must use action='append'"
        )

        # query-cuts: --video-id defaults to None
        act_vid = _get_action_by_flag(leaves["query-cuts"], "--video-id")
        assert act_vid is not None and act_vid.default is None, (
            f"{label} query-cuts --video-id default must be None, got {act_vid.default if act_vid else 'missing'}"
        )

        # split-episode: --min-coverage defaults to 0.50
        act_cov = _get_action_by_flag(leaves["split-episode"], "--min-coverage")
        assert act_cov is not None and act_cov.default == pytest.approx(0.50), (
            f"{label} split-episode --min-coverage default must be 0.50"
        )

        # check-shard aliases: --narration-copy, --ost-ratio, --input, --shard
        for alias in ("--narration-copy", "--ost-ratio", "--input", "--shard"):
            assert _parser_has_flag(leaves["check-shard"], alias), f"{label} check-shard missing {alias}"

        # run-state: --script-validated, --visual-verification, --allow-partial-videos
        for flag in ("--script-validated", "--visual-verification", "--allow-partial-videos"):
            assert _parser_has_flag(leaves["run-state"], flag), f"{label} run-state missing {flag}"


@pytest.mark.parametrize(
    "sample",
    [
        # Exact freeze clips from v2.14.0 RCA (#309 and #204)
        "从黑暗深处缓缓走出，伸出冰冷的枯手，抱走了婴儿。异鬼，真的存在。",
        "夜里，她缩在囚坑里，一遍一遍低声念着名字：乔佛里、瑟曦、伊林·派恩、猎狗。",
        "她猛地回头——身后空无一人……难道是幻觉？不！脚步声越来越近！",
        "第一条规则：不准说话；第二条：不准回头；第三条：不准停下。",
        "提利昂·兰尼斯特、艾莉亚·史塔克、琼恩·雪诺。",
        "只有一次顿号：剑、盾。",
        "单独顿号无冒号：苹果、香蕉。",
    ],
)
def test_v214_spoken_equivalent_chars_tiered_parity(sample: str):
    wt_mod = _load_worker_tools_module()
    sub_val = sub_mod.spoken_equivalent_chars(sample)
    wt_val = wt_mod.spoken_equivalent_chars(sample)
    assert sub_val == pytest.approx(wt_val, abs=1e-6), f"Mismatch on {sample!r}: sub={sub_val}, wt={wt_val}"

    # Verify #309 and #204 both exceed 1.50x p10 ratio under the tiered formula
    if "异鬼，真的存在" in sample:
        assert (sub_val / 4.85) / 4.84 > 1.50, f"#309 must exceed 1.50x p10 ratio, got {(sub_val / 4.85) / 4.84:.3f}"
    if "伊林·派恩" in sample:
        assert (sub_val / 4.85) / 6.00 > 1.50, f"#204 must exceed 1.50x p10 ratio, got {(sub_val / 4.85) / 6.00:.3f}"


def test_v214_split_episode_floor_and_lore_broll_parity(tmp_path: Path):
    # Build subtitles with distinct early/late proper nouns
    subs_lines = ["# 视频 1: ep01.mp4\n"]
    early = ["临冬城主厅", "北境守夜人", "长城绝境", "冰原狼幼崽"]
    late = ["君临红堡", "铁王座大厅", "黑水河战船", "野火炼金室"]
    for i, term in enumerate(early, 1):
        t0 = i * 20
        subs_lines.append(f"{i}\n00:{t0 // 60:02d}:{t0 % 60:02d},000 --> 00:{(t0 + 10) // 60:02d}:{(t0 + 10) % 60:02d},000\n{term}出现重要线索。\n")
    for i, term in enumerate(late, 5):
        t0 = 400 + (i - 4) * 20
        subs_lines.append(f"{i}\n00:{t0 // 60:02d}:{t0 % 60:02d},000 --> 00:{(t0 + 10) // 60:02d}:{(t0 + 10) % 60:02d},000\n{term}爆发激烈冲突。\n")
    sub_p = tmp_path / "subs.txt"
    sub_p.write_text("\n".join(subs_lines), encoding="utf-8")

    # Copy with a [LORE_BROLL] paragraph referencing unrelated/late lore + valid early/late paragraphs
    copy_p = tmp_path / "copy_lore.txt"
    copy_p.write_text(
        "[LORE_BROLL] 三百年前坦格利安家族驾驭巨龙征服维斯特洛，铸造了铁王座与君临红堡的传奇。\n\n"
        "画面来到临冬城主厅，北境守夜人汇报长城绝境发现冰原狼幼崽。\n\n"
        "与此同时，君临红堡铁王座大厅下令黑水河战船与野火炼金室全面戒备。\n",
        encoding="utf-8",
    )

    results = {}
    for label, runner in (("cli", _run_cli), ("wt", _run_wt)):
        out_dir = tmp_path / f"split_lore_{label}"
        rc, res = runner(
            "split-episode",
            "--subtitles", str(sub_p),
            "--copy", str(copy_p),
            "--shards", "2",
            "--output-dir", str(out_dir),
            "--compact",
            cwd=tmp_path,
        )
        assert rc == 0, f"{label} failed on [LORE_BROLL]: {res}"
        assert res.get("status") != "error", f"{label} errored: {res}"
        results[label] = res

    assert len(results["cli"].get("shards", [])) == len(results["wt"].get("shards", [])) == 2

    # Explicit --cut-points with low coverage must auto-downgrade to warning (not abort) in both
    copy_drift = tmp_path / "copy_drift.txt"
    copy_drift.write_text(
        "开篇先看君临红堡铁王座大厅黑水河战船野火炼金室。\n\n"
        "再回看临冬城主厅北境守夜人长城绝境冰原狼幼崽。\n",
        encoding="utf-8",
    )
    for label, runner in (("cli", _run_cli), ("wt", _run_wt)):
        out_dir = tmp_path / f"split_cutpts_{label}"
        rc, res = runner(
            "split-episode",
            "--subtitles", str(sub_p),
            "--copy", str(copy_drift),
            "--shards", "2",
            "--cut-points", "00:05:00",
            "--output-dir", str(out_dir),
            "--compact",
            cwd=tmp_path,
        )
        assert rc == 0, f"{label} should downgrade drift to warning with --cut-points: {res}"
        assert (out_dir / "copy_part1.txt").exists(), f"{label} must write copy_part1.txt when --cut-points given"


def test_v214_parse_vf_markdown_rows_parity():
    wt_mod = _load_worker_tools_module()
    md = (
        "### Round 1\n"
        "| Clip ID | Status (PASS/MISMATCH) | Observed Scene |\n"
        "| --- | --- | --- |\n"
        "| 1 | PASS | ok scene |\n"
        "| 2 | MISMATCH | wrong room |\n"
        "\n"
        "Some prose paragraph resetting col_map.\n"
        "\n"
        "| Note | Match | Clip |\n"
        "| --- | --- | --- |\n"
        "| fixed clip | PASS | 2 |\n"
        "| still wrong | MISMATCH | 3 |\n"
    )
    cli_rows, _ = cli_mod._parse_vf_markdown_rows(md)
    wt_rows, _ = wt_mod._parse_vf_markdown_rows(md)
    assert cli_rows == wt_rows, f"cli={cli_rows}, wt={wt_rows}"
    assert set(cli_rows.keys()) == {1, 2, 3}
    assert cli_rows[1]["status"] == "PASS"
    assert cli_rows[2]["status"] == "PASS"
    assert cli_rows[3]["status"] == "MISMATCH"
