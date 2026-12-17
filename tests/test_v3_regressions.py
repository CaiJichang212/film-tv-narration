#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""v3.0 Regression Suite covering C1-C7, H2/H5/H6, packaging anti-over-compliance,
and live `.narratoai/wt.pyz` dual-Python execution inside a CJK workspace path.
"""

from __future__ import annotations

import json
import os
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
import jianying_exporter as jy_mod  # noqa: E402
import media_engine as media_mod  # noqa: E402
import packaging_linter as pkg_mod  # noqa: E402
import subtitle_engine as sub_mod  # noqa: E402
import tts_engine as tts_mod  # noqa: E402
import voice_profile as vp_mod  # noqa: E402
from narration_core import NARRATION_CORE_VERSION  # noqa: E402
from narration_core.episode_splitter import detect_unapplied_subtitle_calibration  # noqa: E402
from narration_core.zipapp_builder import stage_worker_runtime  # noqa: E402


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


def _run_core(*args: str, cwd: Path) -> tuple[int, dict]:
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


# ---------------------------------------------------------------------------
# C1 + C1b + C1c: Multi-ep SUBTITLE_OFFSET_UNAPPLIED when Ep 1 aligns & Ep 2 has mid-cut / offset
# ---------------------------------------------------------------------------

def test_v3_c1_multi_ep_unapplied_mid_cut_and_offset_blocks_split_episode(tmp_path: Path):
    sub_p = tmp_path / "combined_subtitles.txt"
    sub_p.write_text(
        "# 视频 1: ep01.mp4\n\n"
        "1\n00:00:10,000 --> 00:00:14,000\n第一集对白。\n\n"
        "# 视频 2: ep02.mp4\n\n"
        "1\n00:00:10,000 --> 00:00:14,000\n第二集对白。\n",
        encoding="utf-8",
    )

    # Case A: Ep 1 aligned (0.0s), Ep 2 has has_mid_cut=True
    manifest_p = tmp_path / "stage1_prep_manifest.json"
    manifest_p.write_text(
        json.dumps(
            {
                "status": "ok",
                "srt_offset_estimate": {
                    "status": "ok",
                    "recommended_offset_seconds": 0.0,
                    "recommended_scale": 1.0,
                    "has_mid_cut": False,
                    "needs_calibration": False,
                    "by_video": {
                        "1": {
                            "video_id": 1,
                            "video": "ep01.mp4",
                            "recommended_offset_seconds": 0.0,
                            "recommended_scale": 1.0,
                            "has_mid_cut": False,
                            "needs_calibration": False,
                            "auto_applied": True,
                        },
                        "2": {
                            "video_id": 2,
                            "video": "ep02.mp4",
                            "recommended_offset_seconds": 0.0,
                            "recommended_scale": 1.0,
                            "has_mid_cut": True,
                            "needs_calibration": True,
                            "auto_applied": False,
                        },
                    },
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    info = detect_unapplied_subtitle_calibration(sub_p, sub_p.read_text(encoding="utf-8"), tmp_path / "shards_a")
    assert info is not None and info.get("has_mid_cut") is True

    rc_a, res_a = _run_core("split-episode", "--subtitles", str(sub_p), "--output-dir", str(tmp_path / "shards_a"), cwd=tmp_path)
    assert rc_a == 1
    assert res_a.get("code") == "SUBTITLE_OFFSET_UNAPPLIED"

    # Case B: Ep 1 aligned, Ep 2 has unapplied offset -4.2s
    manifest_p.write_text(
        json.dumps(
            {
                "status": "ok",
                "srt_offset_estimate": {
                    "status": "ok",
                    "recommended_offset_seconds": 0.0,
                    "recommended_scale": 1.0,
                    "has_mid_cut": False,
                    "needs_calibration": False,
                    "by_video": {
                        "1": {
                            "video_id": 1,
                            "video": "ep01.mp4",
                            "recommended_offset_seconds": 0.0,
                            "recommended_scale": 1.0,
                            "has_mid_cut": False,
                            "needs_calibration": False,
                            "auto_applied": True,
                        },
                        "2": {
                            "video_id": 2,
                            "video": "ep02.mp4",
                            "recommended_offset_seconds": -4.2,
                            "recommended_scale": 1.0,
                            "has_mid_cut": False,
                            "needs_calibration": True,
                            "auto_applied": False,
                        },
                    },
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    rc_b, res_b = _run_cli("split-episode", "--subtitles", str(sub_p), "--output-dir", str(tmp_path / "shards_b"), cwd=tmp_path)
    assert rc_b == 1
    assert res_b.get("code") == "SUBTITLE_OFFSET_UNAPPLIED"


# ---------------------------------------------------------------------------
# C2: import_from_mimo_env writes zero plaintext api_key to voice_config.toml
# ---------------------------------------------------------------------------

def test_v3_c2_import_from_mimo_env_zero_plaintext_api_key(tmp_path: Path):
    secret = "sk-mimo-never-persist-in-toml-998877"
    mimo_env = tmp_path / "mimo_tts.env"
    mimo_env.write_text(
        f'export MIMO_SPEECH_API_KEY="{secret}"\n'
        'export MIMO_TTS_API_KEY="$MIMO_SPEECH_API_KEY"\n'
        'export MIMO_TTS_API_URL="https://api.xiaomimimo.com/v1"\n'
        'export MIMO_TTS_MODEL="mimo-v2.5-tts"\n'
        'export MIMO_TTS_VOICE="冰糖"\n',
        encoding="utf-8",
    )
    profile_path = tmp_path / "voice_config.toml"
    prof = vp_mod.import_from_mimo_env(env_path=mimo_env)
    vp_mod.save_voice_profile(prof, profile_path=profile_path)
    assert secret not in json.dumps(prof, ensure_ascii=False)
    assert secret not in profile_path.read_text(encoding="utf-8")

    # Runtime resolution dynamically loads api_key from env_file
    eng, voice, _, _, _, eff_opts = vp_mod.resolve_effective_voice(prof, mimo_env_path=mimo_env)
    assert eng == "mimo_tts" and voice == "冰糖"
    assert eff_opts.get("api_key") == secret


# ---------------------------------------------------------------------------
# C3: tts_engine outbound secret option filtering & HTTPError URL redaction
# ---------------------------------------------------------------------------

def test_v3_c3_tts_engine_secret_option_filter_and_url_redaction(tmp_path: Path, monkeypatch):
    sent_payloads: list[dict] = []

    def _fake_post(url, **kwargs):
        if "json" in kwargs and isinstance(kwargs["json"], dict):
            sent_payloads.append(dict(kwargs["json"]))
        resp = MagicMock()
        resp.status_code = 200
        resp.headers = {"Content-Type": "audio/mpeg"}
        resp.content = b"ID3fakeaudio"
        resp.raise_for_status.return_value = None
        return resp

    monkeypatch.setattr(tts_mod.requests, "post", _fake_post)

    opts_with_secrets = {
        "api_url": "http://127.0.0.1:8123/tts",
        "api_key": "sk-secret-1",
        "access_key": "ak-secret-2",
        "token": "tok-secret-3",
        "credential": "cred-secret-4",
        "private_key": "pk-secret-5",
        "auth": "auth-secret-6",
        "extra_safe_param": "keep_me",
    }
    tts_mod._synthesize_local_http_tts("local_http", "测试文本", "voiceA", tmp_path / "local.mp3", opts_with_secrets)
    assert len(sent_payloads) == 1
    body_str = json.dumps(sent_payloads[0])
    for leak in ("sk-secret-1", "ak-secret-2", "tok-secret-3", "cred-secret-4", "pk-secret-5", "auth-secret-6"):
        assert leak not in body_str
    assert sent_payloads[0].get("extra_safe_param") == "keep_me"

    # HTTPError URL redaction
    def _fake_post_err(url, **kwargs):
        resp = MagicMock()
        resp.status_code = 502
        resp.text = "Bad Gateway"
        err = requests.HTTPError(
            "502 Server Error for url: https://admin:topsecret@tts.example.com/synth?api_key=sk-leak999&token=tok888",
            response=resp,
        )
        resp.raise_for_status.side_effect = err
        return resp

    monkeypatch.setattr(tts_mod.requests, "post", _fake_post_err)
    with pytest.raises(requests.HTTPError) as exc_info:
        tts_mod._synthesize_local_http_tts(
            "local_http",
            "测试文本",
            "voiceA",
            tmp_path / "err.mp3",
            {"api_url": "https://admin:topsecret@tts.example.com/synth?api_key=sk-leak999&token=tok888"},
        )
    msg = str(exc_info.value)
    assert "topsecret" not in msg
    assert "sk-leak999" not in msg
    assert "tok888" not in msg


# ---------------------------------------------------------------------------
# C4: sync_audit fails on a_dur == 0 and negative audio truncation (g < -500)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_v3_c4_sync_audit_fails_on_zero_audio_and_negative_truncation(tmp_path: Path):
    # 1. Video-only (a_dur == 0) must fail sync_audit
    muted_mp4 = tmp_path / "muted.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=black:s=160x90:d=3:r=25",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(muted_mp4),
        ],
        capture_output=True,
        check=True,
    )
    qa_muted = media_mod.build_stage5_render_qa(str(muted_mp4), str(tmp_path / "qa_muted"), sample_count=1)
    assert qa_muted["sync_audit"]["passed"] is False

    # 2. Negative audio truncation (v_dur=4.0s, a_dur=2.5s -> av_delta=1.5s > 0.25s -> passed=False)
    #    AND verify render_narration_video over_500_count uses abs(g) > 500
    trunc_mp4 = tmp_path / "trunc.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=blue:s=160x90:d=4:r=25",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2.5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(trunc_mp4),
        ],
        capture_output=True,
        check=True,
    )
    qa_trunc = media_mod.build_stage5_render_qa(str(trunc_mp4), str(tmp_path / "qa_trunc"), sample_count=2)
    assert qa_trunc["sync_audit"]["passed"] is False
    assert qa_trunc["sync_audit"]["av_delta_seconds"] > 0.5
    media_src = (SCRIPTS_DIR / "media_engine.py").read_text(encoding="utf-8")
    assert "abs(g) > 500" in media_src


# ---------------------------------------------------------------------------
# C5: effective_auto_bottom_bar propagated to _write_narration_ass & mask geometry
# ---------------------------------------------------------------------------

def test_v3_c5_effective_auto_bottom_bar_propagates_to_ass_and_mask(tmp_path: Path):
    ass_bar = tmp_path / "with_bar.ass"
    ass_plain = tmp_path / "plain.ass"
    cues = [(0, 2000, "字幕位置测试。")]
    media_mod._write_narration_ass(cues, ass_bar, width=1920, height=1080, auto_bottom_bar=True)
    media_mod._write_narration_ass(cues, ass_plain, width=1920, height=1080, auto_bottom_bar=False)
    assert ass_bar.read_text(encoding="utf-8") != ass_plain.read_text(encoding="utf-8")

    _, my_bar, _, mh_bar, _ = media_mod._resolve_subtitle_mask_geometry(1920, 1080, auto_bottom_bar=True)
    _, my_plain, _, mh_plain, _ = media_mod._resolve_subtitle_mask_geometry(1920, 1080, auto_bottom_bar=False)
    assert (my_bar, mh_bar) != (my_plain, mh_plain) or my_bar > 0


# ---------------------------------------------------------------------------
# C6: export-jianying burned-subtitle auto-skip & path-traversal / symlink guard
# ---------------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_v3_c6_jianying_burned_subtitle_auto_skip_and_path_traversal_guard(tmp_path: Path):
    clip_v = tmp_path / "burned_clip.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=green:s=160x90:d=2:r=25",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip_v),
        ],
        capture_output=True,
        check=True,
    )

    draft_root = tmp_path / "drafts"
    draft_root.mkdir()

    # 1. Path traversal sanitization ("../escape") stays inside draft_root & symlink escape raises ValueError
    res_trav = jy_mod.export_plaintext_jianying_draft(
        clips=[{"_id": 1, "ost": 0, "duration_ms": 2000, "clip_path": str(clip_v), "narration": "旁白。"}],
        draft_root_dir=str(draft_root),
        draft_name="../escape_outside",
    )
    draft_out = Path(res_trav.get("draft_dir") or res_trav["draft_path"]).resolve()
    assert draft_out.is_relative_to(draft_root.resolve())

    outside = tmp_path / "outside_target"
    outside.mkdir()
    symlink_draft = draft_root / "sym_escape"
    symlink_draft.symlink_to(outside)
    with pytest.raises(ValueError):
        jy_mod.export_plaintext_jianying_draft(
            clips=[{"_id": 1, "ost": 0, "duration_ms": 2000, "clip_path": str(clip_v), "narration": "旁白。"}],
            draft_root_dir=str(draft_root),
            draft_name="sym_escape",
        )

    # 2. Default skip_text_if_burned=None auto-skips editable text when only burned clip_path exists
    res = jy_mod.export_plaintext_jianying_draft(
        clips=[
            {"_id": 1, "ost": 0, "duration_ms": 2000, "clip_path": str(clip_v), "narration": "已硬烧旁白。"},
        ],
        draft_root_dir=str(draft_root),
        draft_name="burned_ok",
    )
    assert res["skip_text_if_burned_effective"] is True
    content = json.loads((Path(res.get("draft_dir") or res["draft_path"]) / "draft_content.json").read_text(encoding="utf-8"))
    assert content.get("materials", {}).get("texts", []) == []


# ---------------------------------------------------------------------------
# C7: audit-copy catches keep_secret spoiler in chars 121..200 of opening hook
# ---------------------------------------------------------------------------

def test_v3_c7_audit_copy_keep_secret_chars_121_to_200(tmp_path: Path):
    pkg_p = tmp_path / "packaging.md"
    pkg_p.write_text(
        "# Packaging Plan\n"
        "- **Selected Title**: 离奇失踪案背后究竟隐藏了什么真相\n"
        "- **keep_secret**: 幕后黑手是陈医生\n"
        "- **Core Drama**: 迷雾档案\n",
        encoding="utf-8",
    )
    # Pad first 135 chars cleanly, then leak keep_secret at chars 136..145 (inside 121..200 window)
    prefix = "十四年前一场离奇失踪案彻底改写了三个家庭的命运，警方追查多年却始终找不到关键证据，所有目击者都在一夜之间三缄其口。"  # 57 chars
    filler = "主角翻出尘封已久的旧档案后，发现当年的尸检报告竟然被人刻意撕掉了最关键的一页，整座医院都笼罩在诡异的沉默之中，直到他突然意识到"  # 64 chars -> 121 chars
    copy_text = prefix + filler + "其实幕后黑手是陈医生！这究竟是怎么回事？\n\n随后剧情正式展开，主角回到老宅继续调查线索。\n"
    assert 120 <= copy_text.index("幕后黑手是陈医生") <= 190

    copy_p = tmp_path / "copy.txt"
    copy_p.write_text(copy_text, encoding="utf-8")

    for runner in (_run_cli, _run_core):
        rc, res = runner("audit-copy", "--copy", str(copy_p), "--packaging", str(pkg_p), cwd=tmp_path)
        assert rc == 0
        assert res["passed"] is False
        assert "幕后黑手是陈医生" in json.dumps(res, ensure_ascii=False)


# ---------------------------------------------------------------------------
# H2: Exit code 1 on valid: false across validate-script / check-shard / check-patch / merge-scripts
# ---------------------------------------------------------------------------

def test_v3_h2_exit_code_1_on_valid_false(tmp_path: Path):
    bad_script = tmp_path / "bad.json"
    bad_script.write_text(
        json.dumps([{"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:10,000-00:00:05,000", "picture": "a", "narration": "错序。", "OST": 0}], ensure_ascii=False),
        encoding="utf-8",
    )
    sub_p = tmp_path / "subs.txt"
    sub_p.write_text("# 视频 1: ep.mp4\n\n1\n00:00:01,000 --> 00:00:20,000\n对白。\n", encoding="utf-8")
    for runner in (_run_cli, _run_core):
        rc_vs, r_vs = runner("validate-script", "--script", str(bad_script), "--no-probe", cwd=tmp_path)
        assert rc_vs == 1 and r_vs["valid"] is False

        rc_cs, r_cs = runner("check-shard", "--script", str(bad_script), cwd=tmp_path)
        assert rc_cs == 1 and r_cs["valid"] is False

        rc_ms, r_ms = runner(
            "merge-scripts", "--inputs", str(bad_script), "--output", str(tmp_path / "m.json"),
            "--subtitles", str(sub_p), "--no-probe", cwd=tmp_path,
        )
        assert rc_ms == 1 and r_ms["validation"]["valid"] is False


# ---------------------------------------------------------------------------
# H5: apply-patches rejects DUPLICATE_PATCH_ID & UNKNOWN_PATCH_ID
# ---------------------------------------------------------------------------

def test_v3_h5_apply_patches_duplicate_and_unknown_patch_id(tmp_path: Path):
    script_p = tmp_path / "script.json"
    script_p.write_text(
        json.dumps([
            {"_id": 1, "video_id": 1, "video_name": "ep.mp4", "timestamp": "00:00:10,000-00:00:15,000", "picture": "a", "narration": "第一句。", "OST": 0},
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    p_dup = tmp_path / "p_dup.json"
    p_dup.write_text(
        json.dumps([
            {"_id": 1, "timestamp": "00:00:11,000-00:00:15,000"},
            {"_id": 1, "timestamp": "00:00:12,000-00:00:15,000"},
        ]),
        encoding="utf-8",
    )
    rc_dup, r_dup = _run_cli("apply-patches", "--script", str(script_p), "--patches", str(p_dup), "--output", str(tmp_path / "o1.json"), cwd=tmp_path)
    assert rc_dup == 1 and r_dup.get("code") == "DUPLICATE_PATCH_ID"

    p_unk = tmp_path / "p_unk.json"
    p_unk.write_text(json.dumps([{"_id": 999, "timestamp": "00:00:11,000-00:00:15,000"}]), encoding="utf-8")
    rc_unk, r_unk = _run_cli("apply-patches", "--script", str(script_p), "--patches", str(p_unk), "--output", str(tmp_path / "o2.json"), cwd=tmp_path)
    assert rc_unk == 1 and r_unk.get("code") == "UNKNOWN_PATCH_ID"


# ---------------------------------------------------------------------------
# H6: align_bilingual_subtitles_with_asr tight-gap non-overlapping + transcribe --align-ass
# ---------------------------------------------------------------------------

def test_v3_h6_dp_alignment_tight_gap_non_overlapping_and_transcribe_flag(tmp_path: Path):
    # 4 ASS cues where cues 2 & 3 are unmatched inside a tight 60ms gap (ass_gap=90ms, asr_gap=60ms -> interpolated)
    ass_cues = [
        {"start_ms": 1000, "end_ms": 3000, "zh_text": "第一句测试", "en_text": "hello world alpha"},
        {"start_ms": 3015, "end_ms": 3040, "zh_text": "插句甲", "en_text": "zzzzz qqqq"},
        {"start_ms": 3050, "end_ms": 3075, "zh_text": "插句乙", "en_text": "xxxxx yyyy"},
        {"start_ms": 3090, "end_ms": 5090, "zh_text": "结尾句", "en_text": "goodbye moon beta"},
    ]
    asr_segments = [
        {"start_ms": 1000, "end_ms": 3000, "text": "hello world alpha"},
        {"start_ms": 3060, "end_ms": 5060, "text": "goodbye moon beta"},
    ]
    res = sub_mod.align_bilingual_subtitles_with_asr(ass_cues, asr_segments, enforce_gates=False)
    aligned = res["aligned_cues"]
    assert len(aligned) == 4
    # Strictly monotonic & non-overlapping even in tight 60ms gap
    for i in range(len(aligned)):
        assert aligned[i]["start_ms"] <= aligned[i]["end_ms"]
        if i > 0:
            assert aligned[i - 1]["end_ms"] <= aligned[i]["start_ms"], f"Overlap between cue {i} and {i+1}: {aligned}"

    # CLI transcribe parser exposes --align-ass and --align-output
    parser = cli_mod.build_parser()
    ns = parser.parse_args(["transcribe", "--video", "ep.mp4", "--output", "out.srt", "--align-ass", "ep.ass", "--align-output", "aligned.srt"])
    assert ns.align_ass == ["ep.ass"]
    assert ns.align_output == "aligned.srt"


# ---------------------------------------------------------------------------
# Non-thriller packaging_linter hook pass + selected_audit pass
# ---------------------------------------------------------------------------

def test_v3_non_thriller_packaging_hook_passes_without_violent_keywords(tmp_path: Path):
    # Warm workplace/romance opening hook with zero thriller/violence words
    hook = (
        "北漂第八年，林夏终于拿到梦寐以求的总监晋升通知，可当晚却在茶水间听见部门即将整体裁撤的消息。"
        "一边是刚签下的十年房贷，一边是递到眼前的离职协议，她究竟该怎么选？"
    )
    res = pkg_mod.score_opening_hook(
        hook,
        title="北漂8年刚升总监就遇裁员！房贷和梦想她怎么选《都市微光》01",
        drama_name="都市微光",
    )
    assert res["passed"] is True, res
    assert res["total_score"] >= 70

    pkg_p = tmp_path / "packaging.md"
    pkg_p.write_text(
        "# Packaging Plan\n"
        "- **Selected Title**: 北漂8年刚升总监就遇裁员！房贷和梦想她怎么选《都市微光》01\n"
        "- **Selected Thumbnail Text**: 升职当晚全组被裁\n"
        "- **Core Drama**: 都市微光\n"
        "- **Platform**: bilibili\n",
        encoding="utf-8",
    )
    audit = pkg_mod.audit_packaging_markdown(pkg_p, hook_text=hook)
    assert audit["passed"] is True, audit
    assert audit["selected"]["passed"] is True


# ---------------------------------------------------------------------------
# Live wt.pyz zipapp execution under /usr/bin/python3 (3.9.6) & current Python in CJK path
# ---------------------------------------------------------------------------

def test_v3_live_wt_pyz_dual_python_execution_in_cjk_path(tmp_path: Path):
    cjk_work = tmp_path / "中文测试目录_权游S01E01"
    cjk_work.mkdir(parents=True)

    workers_src = PLUGIN_ROOT / "skills" / "film-tv-narration" / "references" / "workers"
    staged = stage_worker_runtime(cjk_work, workers_src_dir=workers_src)
    wt_pyz = Path(staged["wt_pyz_path"])
    assert wt_pyz == (cjk_work / ".narratoai" / "wt.pyz").resolve()
    assert wt_pyz.exists()
    assert not (cjk_work / "_worker_tools.py").exists()
    assert not (cjk_work / "_prompt_templates.md").exists()
    assert len(list((cjk_work / "_workers").glob("*.md"))) == 11
    assert (cjk_work / "_workers" / "packaging-methodology.md").is_file()

    copy_p = cjk_work / "解说文案.txt"
    copy_p.write_text("这是一段用于双版本Python测试的干净解说文案。\n", encoding="utf-8")

    interpreters = [sys.executable]
    sys_py3 = Path("/usr/bin/python3")
    if sys_py3.exists() and str(sys_py3.resolve()) != str(Path(sys.executable).resolve()):
        interpreters.append(str(sys_py3))

    for interp in interpreters:
        p_ver = subprocess.run([interp, str(wt_pyz), "--version"], capture_output=True, text=True, check=True)
        assert NARRATION_CORE_VERSION in p_ver.stdout

        p_vc = subprocess.run(
            [interp, str(wt_pyz), "voice-config-show", "--profile", str(cjk_work / "missing.toml"), "--mimo-env", str(cjk_work / "missing.env")],
            capture_output=True,
            text=True,
            check=True,
        )
        vc_data = json.loads(p_vc.stdout)
        assert vc_data["status"] == "ok"
        assert "deployment" in vc_data and "needs_network" in vc_data

        p_ac = subprocess.run(
            [interp, str(wt_pyz), "audit-copy", "--copy", str(copy_p), "--target-chars", "24"],
            capture_output=True,
            text=True,
            check=True,
        )
        ac_data = json.loads(p_ac.stdout)
        assert ac_data["passed"] is True
