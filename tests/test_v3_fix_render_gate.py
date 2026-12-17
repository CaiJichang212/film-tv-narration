#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Tests for P1-C pre-render script validation gate (User Decision #3),
parser updates (--align-ass nargs='+', --skip-validate), H4 start_sec >= src_duration guard,
and H7 series-profile save --upscale override.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import film_narration_cli as cli_mod  # noqa: E402
import media_engine as media_mod  # noqa: E402
from cli_commands import render as render_mod  # noqa: E402


def _run_cli(*args: str, cwd: Path) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "film_narration_cli.py"), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )
    out = proc.stdout.strip()
    payload = json.loads(out) if out else {"_stderr": proc.stderr}
    return proc.returncode, payload


def _make_valid_script() -> List[Dict[str, Any]]:
    return [
        {
            "_id": 1,
            "video_id": 1,
            "video_name": "ep01.mp4",
            "timestamp": "00:00:05,000-00:00:10,000",
            "picture": "主角推开门走进房间",
            "OST": 0,
            "narration": "这一天终于还是到来了。",
        },
        {
            "_id": 2,
            "video_id": 1,
            "video_name": "ep01.mp4",
            "timestamp": "00:00:10,500-00:00:15,000",
            "picture": "两人在桌前对峙",
            "OST": 1,
            "narration": "播放原片2",
        },
    ]


def _make_invalid_script() -> List[Dict[str, Any]]:
    return [
        {
            "_id": 1,
            "video_id": 1,
            "video_name": "ep01.mp4",
            "timestamp": "00:00:10,000-00:00:05,000",  # end < start
            "picture": "开场画面",
            "OST": 2,  # invalid OST
            "narration": "",  # empty narration
        },
    ]


# ---------------------------------------------------------------------------
# Parser tests: --align-ass nargs="+" & --skip-validate
# ---------------------------------------------------------------------------

def test_parser_align_ass_nargs_plus_and_skip_validate():
    parser = cli_mod.build_parser()

    ns_default_asr = parser.parse_args(["transcribe", "--videos", "ep1.mp4", "--output-dir", "out"])
    assert ns_default_asr.align_ass == []

    ns_single_ass = parser.parse_args(
        ["transcribe", "--videos", "ep1.mp4", "--output-dir", "out", "--align-ass", "ep1.ass"]
    )
    assert ns_single_ass.align_ass == ["ep1.ass"]

    ns_multi_ass = parser.parse_args(
        [
            "transcribe",
            "--videos",
            "ep1.mp4",
            "ep2.mp4",
            "--output-dir",
            "out",
            "--align-ass",
            "ep1.ass",
            "ep2.ass",
        ]
    )
    assert ns_multi_ass.align_ass == ["ep1.ass", "ep2.ass"]

    ns_render_def = parser.parse_args(["render", "--script", "s.json", "--videos", "v.mp4"])
    assert ns_render_def.skip_validate is False
    ns_render_skip = parser.parse_args(["render", "--script", "s.json", "--videos", "v.mp4", "--skip-validate"])
    assert ns_render_skip.skip_validate is True

    ns_jy_def = parser.parse_args(
        ["export-jianying", "--script", "s.json", "--videos", "v.mp4", "--draft-dir", "drafts"]
    )
    assert ns_jy_def.skip_validate is False
    ns_jy_skip = parser.parse_args(
        ["export-jianying", "--script", "s.json", "--videos", "v.mp4", "--draft-dir", "drafts", "--skip-validate"]
    )
    assert ns_jy_skip.skip_validate is True


# ---------------------------------------------------------------------------
# P1-C & User Decision #3: Pre-render script validation gate
# ---------------------------------------------------------------------------

def test_p1c_render_blocks_invalid_script_and_allows_dry_run_and_skip_validate(tmp_path: Path):
    invalid_p = tmp_path / "script_invalid.json"
    invalid_p.write_text(json.dumps(_make_invalid_script(), ensure_ascii=False), encoding="utf-8")
    valid_p = tmp_path / "script_valid.json"
    valid_p.write_text(json.dumps(_make_valid_script(), ensure_ascii=False), encoding="utf-8")
    video_p = tmp_path / "ep01.mp4"
    video_p.write_bytes(b"")
    profile_p = tmp_path / "voice_config.toml"

    # 1. Invalid script -> cmd_render exits 1 with SCRIPT_VALIDATION_FAILED
    rc, payload = _run_cli(
        "render",
        "--script",
        str(invalid_p),
        "--videos",
        str(video_p),
        "--profile",
        str(profile_p),
        "--work-dir",
        str(tmp_path / "render_fail"),
        cwd=tmp_path,
    )
    assert rc == 1, payload
    assert payload["status"] == "error"
    assert payload["code"] == "SCRIPT_VALIDATION_FAILED"
    assert payload["script_validation"]["passed"] is False
    assert payload["script_validation"]["skipped"] is False
    assert len(payload["script_validation"]["errors"]) >= 1

    # 2. Same invalid script with --dry-run -> exits 0, dry_run == True, script_validation.passed == False
    rc_dry, payload_dry = _run_cli(
        "render",
        "--script",
        str(invalid_p),
        "--videos",
        str(video_p),
        "--profile",
        str(profile_p),
        "--work-dir",
        str(tmp_path / "render_dry_invalid"),
        "--dry-run",
        cwd=tmp_path,
    )
    assert rc_dry == 0, payload_dry
    assert payload_dry["status"] == "ok"
    assert payload_dry["dry_run"] is True
    assert payload_dry["script_validation"]["passed"] is False
    assert payload_dry["script_validation"]["skipped"] is False
    assert len(payload_dry["script_validation"]["errors"]) >= 1

    # 3. Same invalid script with --skip-validate --dry-run -> exits 0, skipped == True, passed == True
    rc_skip, payload_skip = _run_cli(
        "render",
        "--script",
        str(invalid_p),
        "--videos",
        str(video_p),
        "--profile",
        str(profile_p),
        "--work-dir",
        str(tmp_path / "render_dry_skip"),
        "--skip-validate",
        "--dry-run",
        cwd=tmp_path,
    )
    assert rc_skip == 0, payload_skip
    assert payload_skip["status"] == "ok"
    assert payload_skip["dry_run"] is True
    assert payload_skip["script_validation"]["skipped"] is True
    assert payload_skip["script_validation"]["passed"] is True
    assert payload_skip["script_validation"]["errors"] == []

    # 4. Valid script with --dry-run -> exits 0, script_validation.passed == True
    rc_ok, payload_ok = _run_cli(
        "render",
        "--script",
        str(valid_p),
        "--videos",
        str(video_p),
        "--profile",
        str(profile_p),
        "--work-dir",
        str(tmp_path / "render_dry_valid"),
        "--dry-run",
        cwd=tmp_path,
    )
    assert rc_ok == 0, payload_ok
    assert payload_ok["status"] == "ok"
    assert payload_ok["dry_run"] is True
    assert payload_ok["script_validation"]["passed"] is True
    assert payload_ok["script_validation"]["skipped"] is False
    assert payload_ok["script_validation"]["errors"] == []


def test_p1c_export_jianying_blocks_invalid_script_and_handles_dry_run(tmp_path: Path):
    invalid_p = tmp_path / "script_invalid.json"
    invalid_p.write_text(json.dumps(_make_invalid_script(), ensure_ascii=False), encoding="utf-8")
    video_p = tmp_path / "ep01.mp4"
    video_p.write_bytes(b"")
    draft_dir = tmp_path / "drafts"
    profile_p = tmp_path / "voice_config.toml"

    # 1. Invalid script without --dry-run -> exits 1 with SCRIPT_VALIDATION_FAILED
    rc, payload = _run_cli(
        "export-jianying",
        "--script",
        str(invalid_p),
        "--videos",
        str(video_p),
        "--draft-dir",
        str(draft_dir),
        "--profile",
        str(profile_p),
        "--work-dir",
        str(tmp_path / "jy_fail"),
        cwd=tmp_path,
    )
    assert rc == 1, payload
    assert payload["status"] == "error"
    assert payload["code"] == "SCRIPT_VALIDATION_FAILED"
    assert payload["script_validation"]["passed"] is False
    assert len(payload["script_validation"]["errors"]) >= 1

    # 2. Invalid script with --dry-run -> exits 0 cleanly without KeyError on clips
    rc_dry, payload_dry = _run_cli(
        "export-jianying",
        "--script",
        str(invalid_p),
        "--videos",
        str(video_p),
        "--draft-dir",
        str(draft_dir),
        "--profile",
        str(profile_p),
        "--work-dir",
        str(tmp_path / "jy_dry"),
        "--dry-run",
        cwd=tmp_path,
    )
    assert rc_dry == 0, payload_dry
    assert payload_dry["status"] == "ok"
    assert payload_dry["dry_run"] is True
    assert payload_dry["script_validation"]["passed"] is False
    assert len(payload_dry["script_validation"]["errors"]) >= 1


@pytest.mark.parametrize(
    "bad_items",
    [
        [],  # empty script
        [
            {
                "_id": 1,
                "video_id": 1,
                "video_name": "ep01.mp4",
                "timestamp": "not-a-timestamp",
                "picture": "画面",
                "OST": 0,
                "narration": "解说词",
            }
        ],
        [
            {
                "_id": 1,
                "video_id": 1,
                "video_name": "ep01.mp4",
                "timestamp": "00:00:05,000-00:00:05,000",  # zero duration
                "picture": "画面",
                "OST": 0,
                "narration": "解说词",
            }
        ],
        [
            {
                "_id": 1,
                "video_id": 1,
                "video_name": "ep01.mp4",
                "timestamp": "00:00:05,000-00:00:10,000",
                "picture": "画面1",
                "OST": 0,
                "narration": "第一句解说。",
            },
            {
                "_id": 2,
                "video_id": 1,
                "video_name": "ep01.mp4",
                "timestamp": "00:00:08,000-00:00:12,000",  # overlaps _id=1
                "picture": "画面2",
                "OST": 0,
                "narration": "第二句解说。",
            },
        ],
        [
            {
                "_id": 1,
                "video_id": 1,
                "video_name": "ep01.mp4",
                "timestamp": "00:00:05,000-00:00:10,000",
                "picture": "画面",
                "OST": 0,
                "narration": "   ",  # empty OST=0 narration
            }
        ],
    ],
)
def test_p1c_preflight_helper_rejects_invalid_variants(tmp_path: Path, bad_items: List[Dict[str, Any]]):
    args = argparse.Namespace(skip_validate=False, voice_rate=None, series_profile="")
    res = render_mod._check_script_validation_preflight(args, tmp_path / "script.json", bad_items)
    assert res["passed"] is False
    assert res["skipped"] is False
    assert len(res["errors"]) >= 1


# ---------------------------------------------------------------------------
# H4: media_engine._render_single_clip start_sec >= src_duration guard
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "timestamp_range",
    [
        "00:01:00,000-00:01:05,000",  # start_sec == src_duration (60.0s)
        "00:01:10,000-00:01:15,000",  # start_sec > src_duration (70.0s > 60.0s)
    ],
)
def test_h4_render_single_clip_guards_start_sec_out_of_bounds(tmp_path: Path, timestamp_range: str):
    item = {
        "_id": 7,
        "video_id": 1,
        "video_name": "ep01.mp4",
        "timestamp": timestamp_range,
        "picture": "越界片段",
        "OST": 1,
        "narration": "播放原片7",
    }
    meta = {
        "duration_seconds": 60.0,
        "has_audio": True,
        "width": 1920,
        "height": 1080,
        "video_codec": "h264",
    }
    with pytest.raises(ValueError, match="out of bounds"):
        media_mod._render_single_clip(
            idx=7,
            item=item,
            src_video=str(tmp_path / "ep01.mp4"),
            meta=meta,
            clips_dir=tmp_path / "clips",
            audio_dir=tmp_path / "audio",
            scale_pad_vf="scale=1920:1080",
            target_fps="30",
            tts_volume=1.0,
            original_volume=1.0,
            threads=1,
            video_enc_args=["-c:v", "libx264"],
        )


# ---------------------------------------------------------------------------
# H7: series-profile save --upscale override
# ---------------------------------------------------------------------------

def test_h7_series_profile_save_upscale_override(tmp_path: Path):
    prof_path = tmp_path / "series_profile.json"

    # 1. Save with --no-upscale -> no_upscale == True
    rc1, res1 = _run_cli(
        "series-profile",
        "save",
        "--path",
        str(prof_path),
        "--no-upscale",
        cwd=tmp_path,
    )
    assert rc1 == 0, res1
    assert res1["profile"]["render_options"]["no_upscale"] is True

    # 2. Save without --upscale / --no-upscale -> preserves True
    rc2, res2 = _run_cli(
        "series-profile",
        "save",
        "--path",
        str(prof_path),
        "--set",
        "drama_name=测试剧",
        cwd=tmp_path,
    )
    assert rc2 == 0, res2
    assert res2["profile"]["render_options"]["no_upscale"] is True

    # 3. Save with --upscale -> overrides to False
    rc3, res3 = _run_cli(
        "series-profile",
        "save",
        "--path",
        str(prof_path),
        "--upscale",
        cwd=tmp_path,
    )
    assert rc3 == 0, res3
    assert res3["profile"]["render_options"]["no_upscale"] is False
    persisted = json.loads(prof_path.read_text(encoding="utf-8"))
    assert persisted["render_options"]["no_upscale"] is False
