#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Unit & CLI integration tests for Stage 2.5 packaging_linter, film_narration_cli, and worker_tools_template."""

from __future__ import annotations

import json
import subprocess
import sys
import os
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from packaging_linter import (  # noqa: E402
    audit_packaging_markdown,
    lint_packaging,
    parse_packaging_markdown,
    score_opening_hook,
)


def test_lint_packaging_strong_bilibili_pair_passes():
    res = lint_packaging(
        title="苦等10年回归！刚重逢就刀疯，他打通1989求杀掉自己《第二个信号》01",
        thumb_text="时间线彻底失控",
        platform="bilibili",
        drama_name="第二个信号",
        spoiler_forbid=["黑化检察官"],
    )
    assert res["passed"] is True
    assert res["packaging_score"] >= 90
    assert res["seo_drama_present"] is True
    assert res["title_thumb_overlap_ratio"] <= 0.45
    assert len(res["mobile_line1"]) == 15
    assert res["errors"] == []


def test_lint_packaging_flags_redundancy_and_clickbait_and_spoiler():
    res = lint_packaging(
        title="【深度悬疑影视解说合集】震惊！车秀贤竟成黑化检察官，全网疯传并且不看后悔《第二个信号》第1集",
        thumb_text="车秀贤竟成黑化检察官全网疯传必看",
        platform="bilibili",
        drama_name="第二个信号",
        spoiler_forbid=["黑化检察官"],
    )
    assert res["passed"] is False
    assert res["packaging_score"] < 40
    err_joined = " ".join(res["errors"])
    assert "超出 bilibili 平台上限" in err_joined
    assert "冗余括号前缀" in err_joined
    assert "廉价营销号词" in err_joined
    assert "剧透红线词" in err_joined
    assert "封面文案" in err_joined


def test_lint_packaging_flags_title_thumb_high_overlap():
    res = lint_packaging(
        title="濒死刑警接通1989求杀掉自己，结果对面竟是个假检察官！《第二个信号》01",
        thumb_text="接通1989求杀掉自己",
        platform="bilibili",
        drama_name="第二个信号",
    )
    assert res["title_thumb_overlap_ratio"] > 0.65
    assert res["passed"] is False
    assert any("高度重复" in e for e in res["errors"])


def test_lint_packaging_platform_thresholds():
    # Douyin max is 30 chars
    res_dy = lint_packaging(
        title="苦等10年神剧终于回归！开局刚重逢就惨死，他打通1989求杀掉自己《第二个信号》01",
        thumb_text="开局就刀疯",
        platform="douyin",
    )
    assert res_dy["passed"] is False
    assert any("douyin" in e for e in res_dy["errors"])

    # YouTube ASCII support
    res_yt = lint_packaging(
        title="He Begged 1989 to Kill Him, Then Time Reset! The Second Signal EP01",
        thumb_text="TIMELINE BROKEN",
        platform="youtube",
    )
    assert res_yt["passed"] is True


def test_score_opening_hook_strong_vs_weak():
    strong_hook = (
        "苦等整整十五年，车秀贤终于盼来师父李材韩苏醒。可三人刚冲出医院，就在临海悬崖窄路遭遇前堵后撞。"
        "越野车坠落海滩燃起烈火，车秀贤重伤惨死。满脸血沙的李材韩摸出老式对讲机，竟意外接通了1989年的信号。"
        "他崩溃嘶吼的根本不是求救，而是哀求对方杀掉当年的自己。这一切究竟是怎么失控的？"
    )
    s_res = score_opening_hook(
        strong_hook,
        title="苦等10年回归！刚重逢就刀疯，他打通1989求杀掉自己《第二个信号》01",
        thumb_text="时间线彻底失控",
        drama_name="第二个信号",
    )
    assert s_res["passed"] is True
    assert s_res["total_score"] >= 85
    assert s_res["dimensions"]["promise_alignment"] >= 20

    weak_hook = "大家好，欢迎来到我的频道。今天给大家带来一部韩剧的剧情介绍。这部剧讲了几个警察的故事。"
    w_res = score_opening_hook(
        weak_hook,
        title="苦等10年回归！刚重逢就刀疯，他打通1989求杀掉自己《第二个信号》01",
        thumb_text="时间线彻底失控",
        drama_name="第二个信号",
    )
    assert w_res["passed"] is False
    assert w_res["total_score"] < 55
    assert any("寒暄" in w for w in w_res["warnings"])
    assert any("呼应度偏低" in w for w in w_res["warnings"])


def test_parse_and_audit_packaging_markdown(tmp_path: Path):
    md = """# Packaging Plan

## Selected Packaging
- Target Platform: bilibili
- Drama Name: 第二个信号
- Selected Title: 苦等10年回归！刚重逢就刀疯，他打通1989求杀掉自己《第二个信号》01
- Selected Thumbnail Text: 时间线彻底失控
- Selected Cover Timestamps: 00:05:12, 00:22:30, 00:54:10
- keep_secret: 车秀贤黑化

## 二、候选标题与封面矩阵（4 流派 10 条）

| # | 流派 | 标题 | 封面短文案 | 情绪/钩子逻辑 |
| --- | --- | --- | --- | --- |
| 1 | 均衡王牌 | 苦等10年回归！刚重逢就刀疯，他打通1989求杀掉自己《第二个信号》01 | 时间线彻底失控 | 情怀+刀片+求死悬念 |
| 2 | 反差破圈 | 濒死刑警接通1989求杀掉自己，结果对面竟是个假检察官！《第二个信号》01 | 改命电话打给骗子 | 荒诞反差 |
| 3 | 违规示例 | 震惊！车秀贤黑化真相曝光《第二个信号》01 | 必看神作 | 测试拦截 |
"""
    pkg_file = tmp_path / "packaging.md"
    pkg_file.write_text(md, encoding="utf-8")

    parsed = parse_packaging_markdown(md)
    assert parsed["selected"]["platform"] == "bilibili"
    assert parsed["selected"]["drama_name"] == "第二个信号"
    assert parsed["selected"]["cover_timestamps"] == ["00:05:12", "00:22:30", "00:54:10"]
    assert parsed["selected"]["spoiler_forbid"] == ["车秀贤黑化"]
    assert len(parsed["candidates"]) == 3

    audited = audit_packaging_markdown(pkg_file)
    assert audited["passed"] is True
    assert audited["selected"]["passed"] is True
    assert audited["candidate_count"] == 3
    assert audited["passed_candidate_count"] == 2
    assert audited["candidates"][2]["passed"] is False


def test_cli_and_worker_tools_end_to_end(tmp_path: Path):
    pkg_file = tmp_path / "packaging.md"
    pkg_file.write_text(
        """## Selected Packaging
- Target Platform: bilibili
- Drama Name: 第二个信号
- Selected Title: 苦等10年回归！刚重逢就刀疯，他打通1989求杀掉自己《第二个信号》01
- Selected Thumbnail Text: 时间线彻底失控
- keep_secret: 无
""",
        encoding="utf-8",
    )
    copy_file = tmp_path / "narration_copy.txt"
    copy_file.write_text(
        "苦等整整十五年，车秀贤终于盼来师父李材韩苏醒。可三人刚冲出医院，越野车就坠落海滩燃起烈火，车秀贤重伤惨死。"
        "满脸血沙的李材韩接通1989年的老式对讲机，竟然哀求对方杀掉当年的自己。时间线彻底洗牌，这一切究竟是怎么失控的？",
        encoding="utf-8",
    )

    cli = SCRIPTS_DIR / "film_narration_cli.py"
    env = {**os.environ, "PYTHONPATH": str(SCRIPTS_DIR)}

    # 1. CLI lint-packaging
    p1 = subprocess.run(
        [sys.executable, str(cli), "lint-packaging", "--packaging-file", str(pkg_file), "--copy", str(copy_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    d1 = json.loads(p1.stdout)
    assert d1["status"] == "ok"
    assert d1["passed"] is True
    assert d1["selected"]["hook_audit"]["passed"] is True

    # 2. CLI audit-copy --packaging
    p2 = subprocess.run(
        [sys.executable, str(cli), "audit-copy", "--copy", str(copy_file), "--packaging", str(pkg_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    d2 = json.loads(p2.stdout)
    assert d2["status"] == "ok"
    assert d2["passed"] is True
    assert d2["hook_audit"]["total_score"] >= 80

    # 3. CLI run-state save --packaging
    rs_file = tmp_path / "run_state.json"
    p3 = subprocess.run(
        [
            sys.executable,
            str(cli),
            "run-state",
            "save",
            "--path",
            str(rs_file),
            "--phase",
            "phase_a_complete",
            "--packaging",
            str(pkg_file),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    d3 = json.loads(p3.stdout)
    assert d3["state"]["packaging"] == str(pkg_file.resolve())

    # 4. Zero-dep narration_core (wt.pyz backend) lint-packaging & audit-copy --packaging
    p4 = subprocess.run(
        [sys.executable, "-m", "narration_core", "lint-packaging", "--packaging-file", str(pkg_file), "--copy", str(copy_file)],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    d4 = json.loads(p4.stdout)
    assert d4["status"] == "ok"
    assert d4["passed"] is True

    p5 = subprocess.run(
        [sys.executable, "-m", "narration_core", "audit-copy", "--copy", str(copy_file), "--packaging", str(pkg_file)],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    d5 = json.loads(p5.stdout)
    assert d5["status"] == "ok"
    assert d5["hook_audit"]["passed"] is True
