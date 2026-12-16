#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Standalone automated tests for the NarratoAI Film & TV Narration Antigravity Plugin."""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import jianying_exporter  # noqa: E402
import media_engine  # noqa: E402
import subtitle_engine  # noqa: E402
import tts_engine  # noqa: E402
import voice_profile  # noqa: E402


ALLOWED_PLUGIN_JSON_FIELDS = {
    "name",
    "displayName",
    "version",
    "description",
    "logo",
    "suggestedPrompts",
    "author",
    "homepage",
    "repository",
    "disabled",
}


def _run_cli(*args: str, cwd: Path | None = None) -> tuple[int, dict]:
    cli_path = SCRIPTS_DIR / "film_narration_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli_path), *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        check=False,
    )
    payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return proc.returncode, payload


def test_plugin_manifest_structure_and_portability():
    manifest_path = PLUGIN_ROOT / "plugin.json"
    assert manifest_path.exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert set(manifest.keys()).issubset(ALLOWED_PLUGIN_JSON_FIELDS)
    assert manifest["name"] == "narratoai-film-narration"
    assert len(manifest["suggestedPrompts"]) == 3
    assert (PLUGIN_ROOT / manifest["logo"]).exists()
    assert (PLUGIN_ROOT / "pyproject.toml").exists()
    assert (PLUGIN_ROOT / ".gitignore").exists()
    assert (PLUGIN_ROOT / "config" / "mimo_tts.env.example").exists()
    assert (PLUGIN_ROOT / "rules" / "AGENTS.md").exists()
    assert (PLUGIN_ROOT / "skills" / "film-tv-narration" / "SKILL.md").exists()

    # Ensure zero personal hardcoded paths or NarratoAI app.* imports in publishable files
    for file_path in PLUGIN_ROOT.rglob("*"):
        if not file_path.is_file():
            continue
        if file_path.name in {"mimo_tts.env", "test_plugin_cli.py"} or ".venv" in file_path.parts or "__pycache__" in file_path.parts or "docs" in file_path.relative_to(PLUGIN_ROOT).parts[:1]:
            continue
        if file_path.suffix in {".py", ".md", ".json", ".toml", ".example"}:
            text = file_path.read_text(encoding="utf-8")
            assert "/Users/lzc" not in text, f"Hardcoded personal path found in {file_path}"
            if file_path.suffix == ".py":
                assert "from app." not in text, f"External NarratoAI import found in {file_path}"
                assert "import app." not in text, f"External NarratoAI import found in {file_path}"


def test_voice_profile_mimo_auto_and_shared_user_edge_fallback(tmp_path: Path, monkeypatch):
    # Case 1: User has MiMo config env -> defaults to mimo_tts
    mimo_env = tmp_path / "mimo_tts.env"
    mimo_env.write_text(
        'export MIMO_SPEECH_API_KEY=sk-mimo-unit-test-123456\n'
        'export MIMO_TTS_API_KEY="$MIMO_SPEECH_API_KEY"\n'
        'export MIMO_TTS_API_URL="https://api.xiaomimimo.com/v1"\n'
        'export MIMO_TTS_MODEL="mimo-v2.5-tts"\n'
        'export MIMO_TTS_VOICE="冰糖"\n'
        'export TTS_TIMEOUT=90\n'
        'export TTS_RETRIES=2\n',
        encoding="utf-8",
    )
    profile_path = tmp_path / "voice_config.toml"
    profile = voice_profile.load_voice_profile(profile_path, mimo_env_path=mimo_env)
    assert profile["active"]["tts_engine"] == "mimo_tts"
    assert profile["active"]["voice_name"] == "冰糖"
    assert profile["engines"] == {}

    eff_engine, eff_voice, _, _, _, eff_opts = voice_profile.resolve_effective_voice(profile, mimo_env_path=mimo_env)
    assert eff_engine == "mimo_tts"
    assert eff_voice == "冰糖"
    assert eff_opts["api_key"] == "sk-mimo-unit-test-123456"

    redacted = voice_profile.redact_profile({"engines": {"mimo_tts": {"api_key": "sk-mimo-unit-test-123456"}}})
    assert "***" in redacted["engines"]["mimo_tts"]["api_key"]
    assert "sk-mimo-unit-test-123456" not in json.dumps(redacted)

    # Case 2: Brand new shared user with no MiMo env -> automatically falls back to zero-config edge_tts
    monkeypatch.setattr(voice_profile, "PLUGIN_MIMO_ENV_PATH", tmp_path / "missing_plugin.env")
    monkeypatch.setattr(voice_profile, "LEGACY_MIMO_ENV_PATH", tmp_path / "missing_legacy.env")
    monkeypatch.delenv("MIMO_ENV_FILE", raising=False)
    monkeypatch.delenv("MIMO_TTS_API_KEY", raising=False)
    monkeypatch.delenv("MIMO_SPEECH_API_KEY", raising=False)
    shared_profile = voice_profile.load_voice_profile(tmp_path / "new_user.toml")
    assert shared_profile["active"]["tts_engine"] == "edge_tts"
    assert shared_profile["active"]["voice_name"] == "zh-CN-YunxiNeural"


def test_mimo_tts_protocol(tmp_path: Path):
    captured = {}
    fake_mp3 = b"ID3FAKE_MP3_BYTES_STANDALONE"

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"audio": {"data": base64.b64encode(fake_mp3).decode("ascii")}}}]}

    def _fake_post(url, headers=None, json=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        return _FakeResp()

    out = tmp_path / "out.mp3"
    with patch("requests.post", side_effect=_fake_post):
        tts_engine.synthesize_tts(
            text="测试小米语音合成。",
            engine_id="mimo_tts",
            voice_name="冰糖",
            output_file=out,
            options={
                "api_key": "sk-test",
                "api_url": "https://api.xiaomimimo.com/v1",
                "model": "mimo-v2.5-tts",
                "style_instruction": "悬疑克制",
                "timeout": 90,
                "retries": 1,
            },
        )

    assert out.read_bytes() == fake_mp3
    assert captured["url"] == "https://api.xiaomimimo.com/v1/chat/completions"
    assert captured["json"]["audio"] == {"format": "mp3", "voice": "冰糖"}


def test_cli_validate_script_and_voice_config(tmp_path: Path):
    srt_file = tmp_path / "ep1.srt"
    srt_file.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\n他以为自己逃出了房间。\n\n"
        "2\n00:00:02,200 --> 00:00:04,000\n你真的以为能离开吗？\n",
        encoding="utf-8",
    )
    combined = tmp_path / "combined.txt"
    code, prep = _run_cli(
        "prepare-subtitles",
        "--videos",
        str(tmp_path / "ep1.mp4"),
        "--subtitles",
        str(srt_file),
        "--output",
        str(combined),
        cwd=tmp_path,
    )
    assert code == 0 and prep["status"] == "ok"

    valid_script = tmp_path / "valid.json"
    valid_script.write_text(
        json.dumps(
            {
                "items": [
                    {
                        "_id": 1,
                        "video_id": 1,
                        "video_name": "ep1.mp4",
                        "timestamp": "00:00:00,000-00:00:02,000",
                        "picture": "主角推开门",
                        "narration": "他以为自己逃出了那间房。",
                        "OST": 0,
                    },
                    {
                        "_id": 2,
                        "video_id": 1,
                        "video_name": "ep1.mp4",
                        "timestamp": "00:00:02,200-00:00:04,000",
                        "picture": "反派质问主角",
                        "narration": "播放原片+2",
                        "OST": 1,
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    cleaned = tmp_path / "cleaned.json"
    code, val = _run_cli(
        "validate-script",
        "--script",
        str(valid_script),
        "--subtitles",
        str(combined),
        "--videos",
        str(tmp_path / "ep1.mp4"),
        "--output",
        str(cleaned),
        cwd=tmp_path,
    )
    assert code == 0 and val["valid"] is True and cleaned.exists()

    # Verify --narration-copy exact match and --strict-copy failure when text is dropped
    copy_exact = tmp_path / "copy_exact.txt"
    copy_exact.write_text("他以为自己逃出了那间房。\n", encoding="utf-8")
    code_exact, val_exact = _run_cli(
        "validate-script",
        "--script",
        str(valid_script),
        "--subtitles",
        str(combined),
        "--videos",
        str(tmp_path / "ep1.mp4"),
        "--narration-copy",
        str(copy_exact),
        "--strict-copy",
        cwd=tmp_path,
    )
    assert code_exact == 0 and val_exact["valid"] is True
    assert val_exact["narration_copy_audit"]["exact_match"] is True
    assert val_exact["narration_copy_audit"]["coverage_ratio"] == 1.0

    copy_longer = tmp_path / "copy_longer.txt"
    copy_longer.write_text("他以为自己逃出了那间房。可门外的脚步声却越来越近，彻底断绝了退路。\n", encoding="utf-8")
    code_warn, val_warn = _run_cli(
        "validate-script",
        "--script",
        str(valid_script),
        "--subtitles",
        str(combined),
        "--videos",
        str(tmp_path / "ep1.mp4"),
        "--narration-copy",
        str(copy_longer),
        "--no-strict-copy",
        cwd=tmp_path,
    )
    assert code_warn == 0 and val_warn["valid"] is True
    assert val_warn["narration_copy_audit"]["exact_match"] is False
    assert any("Copy mismatch" in w for w in val_warn["warnings"])

    strict_out = tmp_path / "strict_should_not_write.json"
    code_strict, val_strict = _run_cli(
        "validate-script",
        "--script",
        str(valid_script),
        "--subtitles",
        str(combined),
        "--videos",
        str(tmp_path / "ep1.mp4"),
        "--narration-copy",
        str(copy_longer),
        "--output",
        str(strict_out),
        cwd=tmp_path,
    )
    assert code_strict == 1 and val_strict["valid"] is False
    assert not strict_out.exists()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_standalone_ffmpeg_render_and_jianying_export(tmp_path: Path):
    # Generate a real 4-second synthetic test video with audio using ffmpeg
    src_video = tmp_path / "sample.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=640x360:d=4:r=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=4",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-shortest",
            str(src_video),
        ],
        capture_output=True,
        check=True,
    )

    probe = media_engine.probe_video(str(src_video))
    assert probe["width"] == 640 and probe["height"] == 360 and probe["has_audio"] is True

    frames = media_engine.extract_frames(str(src_video), str(tmp_path / "frames"), timestamps=[1.0, 2.5])
    assert len(frames) == 2 and all(Path(f["path"]).exists() for f in frames)

    # Synthetic TTS helper creating a real 1.5s mp3 via ffmpeg
    def _fake_tts(_text: str, out_file: Path) -> Path:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=660:duration=1.5",
                "-c:a",
                "libmp3lame",
                str(out_file),
            ],
            capture_output=True,
            check=True,
        )
        return out_file

    script_items = [
        {
            "_id": 1,
            "video_id": 1,
            "video_name": "sample.mp4",
            "timestamp": "00:00:00,000-00:00:01,500",
            "picture": "蓝色开场画面",
            "narration": "他以为自己终于逃出了房间。",
            "OST": 0,
        },
        {
            "_id": 2,
            "video_id": 1,
            "video_name": "sample.mp4",
            "timestamp": "00:00:02,000-00:00:03,500",
            "picture": "原片片段",
            "narration": "播放原片+2",
            "OST": 1,
        },
    ]

    render_out = tmp_path / "final.mp4"
    res = media_engine.render_narration_video(
        script_items=script_items,
        video_paths=[str(src_video)],
        output_video_path=render_out,
        work_dir=tmp_path / "work",
        tts_synthesizer=_fake_tts,
        aspect="16:9",
        quality="480p",
        subtitle_enabled=False,
        subtitle_mask_enabled=True,
    )
    assert render_out.exists() and render_out.stat().st_size > 0
    assert res["clip_count"] == 2 and res["duration_seconds"] >= 2.5

    draft_root = tmp_path / "jianying_drafts"
    draft_root.mkdir()
    draft = jianying_exporter.export_plaintext_jianying_draft(
        draft_root_dir=draft_root,
        draft_name="TestDraft",
        clips=res["clips"],
        aspect="16:9",
        quality="480p",
    )
    draft_dir = Path(draft["draft_path"])
    assert (draft_dir / "draft_content.json").exists()
    assert (draft_dir / "draft_meta_info.json").exists()
    assert draft["video_clip_count"] == 2
    assert draft["audio_clip_count"] == 1
    assert draft["subtitle_count"] == 1


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")
def test_ost0_short_tts_trims_clip_and_syncs_subtitles(tmp_path):
    """Regression test: when script window >> TTS duration, OST=0 must trim to TTS duration with no silent tail."""
    src_video = tmp_path / "long_sample.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=640x360:d=8",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=8",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(src_video),
        ],
        capture_output=True,
        check=True,
    )

    def _short_tts(_text: str, out_file: Path) -> Path:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=520:duration=1.8",
                "-c:a",
                "libmp3lame",
                str(out_file),
            ],
            capture_output=True,
            check=True,
        )
        return out_file

    script_items = [
        {
            "_id": 1,
            "video_id": 1,
            "video_name": "long_sample.mp4",
            "timestamp": "00:00:00,000-00:00:06,000",
            "picture": "超市鱼档",
            "narration": "可转到白天，一位老爷子陪老伴在超市等打折鱼，从八点半等到九点。",
            "OST": 0,
        },
        {
            "_id": 2,
            "video_id": 1,
            "video_name": "long_sample.mp4",
            "timestamp": "00:00:06,000-00:00:07,500",
            "picture": "原片对话",
            "narration": "播放原片+2",
            "OST": 1,
        },
    ]

    render_out = tmp_path / "synced.mp4"
    res = media_engine.render_narration_video(
        script_items=script_items,
        video_paths=[str(src_video)],
        output_video_path=render_out,
        work_dir=tmp_path / "work_sync",
        tts_synthesizer=_short_tts,
        aspect="16:9",
        quality="480p",
        subtitle_enabled=True,
    )
    clip1 = res["clips"][0]
    # Clip 1 must match ~1.8s TTS duration, NOT the 6.0s script window
    assert 1500 <= clip1["duration_ms"] <= 2200
    assert 1500 <= clip1["tts_dur_ms"] <= 2100
    assert abs(clip1["duration_ms"] - clip1["tts_dur_ms"]) <= 200

    # Subtitle cues must finish at clip1's TTS end (~1.8s), never stretching to 6.0s
    srt_cues = subtitle_engine.build_subtitle_index(Path(res["subtitle_path"]).read_text(encoding="utf-8"))
    assert len(srt_cues) == 2
    assert srt_cues[0].start_ms == 0
    assert srt_cues[-1].end_ms <= clip1["tts_dur_ms"] + 50


def test_split_subtitle_cues_snaps_to_acoustic_silence():
    text = "可转到白天，一位老爷子陪老伴在超市等打折鱼，从八点半等到九点。"
    # Real silence intervals from MiMo TTS (total 5474ms; pause before "从八点半等到九点" at 3377..3693ms)
    silences = [(771, 1038), (3377, 3693), (4368, 4626)]
    cues = media_engine._split_subtitle_cues(10000, 15474, text, silences_ms=silences)
    assert len(cues) == 2
    assert cues[0][0] == 10000
    assert cues[0][1] == 10000 + (3377 + 3693) // 2
    assert cues[1][0] == cues[0][1]
    assert cues[1][1] == 15474
    assert "打折鱼" in cues[0][2]
    assert "从八点半等到九点" in cues[1][2]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_cli_verify_frames_script_sheets_and_clip_filter(tmp_path: Path):
    src_video = tmp_path / "ep2.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=darkgreen:s=640x360:d=6:r=25",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src_video),
        ],
        capture_output=True,
        check=True,
    )

    script_path = tmp_path / "script_validated.json"
    script_path.write_text(
        json.dumps(
            [
                {
                    "_id": 1,
                    "video_id": 1,
                    "video_name": "ep2.mp4",
                    "timestamp": "00:00:00,000-00:00:02,500",
                    "picture": "主角推门进入办公室",
                    "narration": "他刚推开办公室的门，就察觉到气氛不对。",
                    "OST": 0,
                },
                {
                    "_id": 2,
                    "video_id": 1,
                    "video_name": "ep2.mp4",
                    "timestamp": "00:00:03,000-00:00:05,500",
                    "picture": "反派冷笑摊牌",
                    "narration": "播放原片+2",
                    "OST": 1,
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "verify_sheets"
    code, payload = _run_cli(
        "verify-frames",
        "--script",
        str(script_path),
        "--videos",
        str(src_video),
        "--output-dir",
        str(out_dir),
        "--frames-per-clip",
        "2",
        "--verbose",
        cwd=tmp_path,
    )
    assert code == 0 and payload["status"] == "ok"
    assert payload["clip_count"] == 2
    assert payload["sheet_count"] == 1
    sheet_file = Path(payload["sheets"][0]["sheet_path"])
    assert sheet_file.exists() and sheet_file.stat().st_size > 0
    clip_entries = payload["sheets"][0]["clips"]
    assert len(clip_entries) == 4
    # OST=0 header uses narration snippet; OST=1 header uses picture snippet
    assert "办公室" in clip_entries[0]["label"]
    assert "反派冷笑摊牌" in clip_entries[2]["label"]

    # Spot-check filtering by --clip-ids
    out_dir_filtered = tmp_path / "verify_filtered"
    code2, payload2 = _run_cli(
        "verify-frames",
        "--script",
        str(script_path),
        "--videos",
        str(src_video),
        "--output-dir",
        str(out_dir_filtered),
        "--clip-ids",
        "2",
        "--verbose",
        cwd=tmp_path,
    )
    assert code2 == 0 and payload2["clip_count"] == 1
    assert all(c["_id"] == 2 for c in payload2["sheets"][0]["clips"])
    assert Path(payload["sheets"][0]["sheet_path"]).suffix == ".jpg"

    # Explicit --format png backward compatibility on verify-frames & extract-sheets
    out_dir_png = tmp_path / "verify_png"
    code3, payload3 = _run_cli(
        "verify-frames",
        "--script",
        str(script_path),
        "--videos",
        str(src_video),
        "--output-dir",
        str(out_dir_png),
        "--format",
        "png",
        "--verbose",
        cwd=tmp_path,
    )
    assert code3 == 0 and Path(payload3["sheets"][0]["sheet_path"]).suffix == ".png"

    sheets_jpg = tmp_path / "sheets_jpg"
    code4, payload4 = _run_cli(
        "extract-sheets",
        "--video",
        str(src_video),
        "--timestamps",
        "1.0,2.5",
        "--output-dir",
        str(sheets_jpg),
        "--verbose",
        cwd=tmp_path,
    )
    assert code4 == 0 and Path(payload4["sheets"][0]["sheet_path"]).suffix == ".jpg"

    sheets_png = tmp_path / "sheets_png"
    code5, payload5 = _run_cli(
        "extract-sheets",
        "--video",
        str(src_video),
        "--timestamps",
        "1.0,2.5",
        "--output-dir",
        str(sheets_png),
        "--format",
        "png",
        "--verbose",
        cwd=tmp_path,
    )
    assert code5 == 0 and Path(payload5["sheets"][0]["sheet_path"]).suffix == ".png"


def test_strip_subtitle_markup_and_prepare_subtitles(tmp_path: Path):
    raw_srt = tmp_path / "styled.srt"
    raw_srt.write_text(
        '1\n00:00:01,000 --> 00:00:03,000\n<font face="Noto Sans S Chinese Regular" size="22">{\\an8}你好世界</font>\n',
        encoding="utf-8",
    )
    combined = subtitle_engine.combine_subtitles([str(raw_srt)], ["ep1.mp4"])
    assert "<font" not in combined
    assert "{\\an8}" not in combined
    assert "你好世界" in combined

    cues = subtitle_engine.build_subtitle_index(raw_srt.read_text(encoding="utf-8"), ["ep1.mp4"])
    assert len(cues) == 1
    assert cues[0].text == "你好世界"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")
def test_resolution_aware_subtitle_layout_and_sync_audit(tmp_path: Path):
    fs_576, mv_576, _, mc_land = media_engine._resolve_subtitle_layout(1024, 576, 0)
    fs_1080, mv_1080, _, _ = media_engine._resolve_subtitle_layout(1920, 1080, 0)
    fs_port, _, _, mc_port = media_engine._resolve_subtitle_layout(1080, 1920, 0)
    fs_fixed, _, _, _ = media_engine._resolve_subtitle_layout(1920, 1080, 28)

    assert fs_576 == 24
    assert fs_1080 == 45
    assert mv_1080 > mv_576
    assert mc_land == 24
    assert mc_port == 16
    assert fs_port == 45
    assert fs_fixed == 28

    # Render a minimal video and verify built-in sync_audit payload
    src_video = tmp_path / "src_audit.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=640x360:d=5:r=25",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(src_video),
        ],
        capture_output=True,
        check=True,
    )

    def _fake_tts(text: str, out_path: Path) -> Path:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=520:duration=1.5",
                "-c:a",
                "libmp3lame",
                str(out_path),
            ],
            capture_output=True,
            check=True,
        )
        return out_path

    res = media_engine.render_narration_video(
        script_items=[
            {
                "_id": 1,
                "video_id": 1,
                "video_name": "src_audit.mp4",
                "timestamp": "00:00:00,000-00:00:04,500",
                "picture": "测试画面",
                "narration": "测试字幕与音频同步审计。",
                "OST": 0,
            }
        ],
        video_paths=[str(src_video)],
        output_video_path=tmp_path / "out_audit.mp4",
        work_dir=tmp_path / "work_audit",
        tts_synthesizer=_fake_tts,
        aspect="16:9",
        quality="576p",
        font_size=0,
    )
    assert res["font_size_effective"] == 24
    assert res["sync_audit"]["passed"] is True
    assert res["sync_audit"]["ost0_tail_gap_over_500ms_count"] == 0
    assert res["sync_audit"]["av_delta_seconds"] <= 0.25


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_stage4_detect_scenes_cli(tmp_path: Path):
    src_video = tmp_path / "cut_test.mp4"
    # Concatenate 2s red + 2s blue to create an unmistakable scene cut at ~2.0s
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=320x180:d=2:r=25",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=320x180:d=2:r=25",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src_video),
        ],
        capture_output=True,
        check=True,
    )
    cuts_txt = tmp_path / "scene_cuts.txt"
    code, payload = _run_cli(
        "detect-scenes",
        "--video",
        str(src_video),
        "--threshold",
        "0.3",
        "--output",
        str(cuts_txt),
        "--verbose",
        cwd=tmp_path,
    )
    assert code == 0 and payload["status"] == "ok"
    assert payload["cut_count"] >= 1
    assert any(1.7 <= c["seconds"] <= 2.3 for c in payload["cuts"])
    assert cuts_txt.exists() and "Scene cuts" in cuts_txt.read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_stage4_split_merge_slice_recheck_and_apply_patches(tmp_path: Path):
    src_video = tmp_path / "ep3.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=darkgreen:s=640x360:d=12:r=25",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src_video),
        ],
        capture_output=True,
        check=True,
    )

    subs = tmp_path / "combined_subtitles.txt"
    subs.write_text(
        "# 视频 1: ep3.mp4\n\n"
        "1\n00:00:00,500 --> 00:00:03,000\n第一段台词。\n\n"
        "2\n00:00:03,500 --> 00:00:05,800\n第二段台词。\n\n"
        "3\n00:00:06,200 --> 00:00:09,000\n第三段台词。\n\n"
        "4\n00:00:09,200 --> 00:00:11,500\n第四段台词。\n",
        encoding="utf-8",
    )
    copy_file = tmp_path / "narration_copy.txt"
    copy_file.write_text("开场第一句解说。\n中间第二句解说，后半句也保留。\n", encoding="utf-8")

    # 1. split-episode
    code_s, res_s = _run_cli(
        "split-episode",
        "--subtitles",
        str(subs),
        "--copy",
        str(copy_file),
        "--midpoint",
        "00:00:06",
        "--output-dir",
        str(tmp_path),
        cwd=tmp_path,
    )
    assert code_s == 0 and res_s["part1_subtitle_blocks"] == 2 and res_s["part2_subtitle_blocks"] == 2
    assert Path(res_s["copy_part1"]).exists() and Path(res_s["copy_part2"]).exists()

    # 2. merge-scripts (with deterministic renumber + OST=1 refresh + validation)
    p1 = tmp_path / "script_part1.json"
    p2 = tmp_path / "script_part2.json"
    p1.write_text(
        json.dumps(
            [
                {
                    "_id": 1,
                    "video_id": 1,
                    "video_name": "ep3.mp4",
                    "timestamp": "00:00:00,500-00:00:03,500",
                    "picture": "开场画面",
                    "narration": "开场第一句解说。",
                    "OST": 0,
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    p2.write_text(
        json.dumps(
            [
                {
                    "_id": 1,
                    "video_id": 1,
                    "video_name": "ep3.mp4",
                    "timestamp": "00:00:04,000-00:00:06,000",
                    "picture": "高光原声",
                    "narration": "播放原片+1",
                    "OST": 1,
                },
                {
                    "_id": 2,
                    "video_id": 1,
                    "video_name": "ep3.mp4",
                    "timestamp": "00:00:06,500-00:00:11,000",
                    "picture": "中段长镜头",
                    "narration": "中间第二句解说，后半句也保留。",
                    "OST": 0,
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    merged_raw = tmp_path / "script_raw.json"
    validated = tmp_path / "script_validated.json"
    code_m, res_m = _run_cli(
        "merge-scripts",
        "--inputs",
        str(p1),
        str(p2),
        "--output",
        str(merged_raw),
        "--subtitles",
        str(subs),
        "--videos",
        str(src_video),
        "--narration-copy",
        str(copy_file),
        "--validated-output",
        str(validated),
        cwd=tmp_path,
    )
    assert code_m == 0 and res_m["item_count"] == 3
    assert res_m["validation"]["valid"] is True
    assert res_m["validation"]["narration_copy_audit"]["exact_match"] is True
    merged_items = json.loads(validated.read_text(encoding="utf-8"))
    assert merged_items[1]["_id"] == 2 and merged_items[1]["narration"] == "播放原片+2"

    # 3. verify-frames + slice-verify
    vf_dir = tmp_path / "verify_sheets"
    code_v, res_v = _run_cli(
        "verify-frames",
        "--script",
        str(validated),
        "--videos",
        str(src_video),
        "--output-dir",
        str(vf_dir),
        "--rows",
        "2",
        cwd=tmp_path,
    )
    assert code_v == 0 and res_v["sheet_count"] == 2

    code_sl, res_sl = _run_cli(
        "slice-verify",
        "--script",
        str(validated),
        "--sheets-dir",
        str(vf_dir),
        "--output-dir",
        str(tmp_path),
        "--max-sheets-per-shard",
        "1",
        "--clips-per-sheet",
        "2",
        cwd=tmp_path,
    )
    assert code_sl == 0 and res_sl["shard_count"] == 2
    assert Path(res_sl["shards"][0]["slice_json"]).exists()

    # 4. batch-recheck-sheets
    win_json = tmp_path / "recheck_windows.json"
    win_json.write_text(
        json.dumps([{"name": "clip3_win", "clip_ids": [3], "start": 6.0, "end": 10.0, "interval": 2.0}]),
        encoding="utf-8",
    )
    code_b, res_b = _run_cli(
        "batch-recheck-sheets",
        "--video",
        str(src_video),
        "--windows-json",
        str(win_json),
        "--output-dir",
        str(tmp_path / "recheck_sheets"),
        "--subtitles",
        str(subs),
        cwd=tmp_path,
    )
    assert code_b == 0 and res_b["window_count"] == 1 and res_b["total_sheet_count"] >= 1

    # 5. apply-patches (update #1 timestamp + split #3 into two sub-clips, auto-validate + re-verify)
    patch_file = tmp_path / "patch_1.json"
    patch_file.write_text(
        json.dumps(
            {
                "patches": [
                    {"_id": 1, "timestamp": "00:00:00,600-00:00:03,600"},
                    {
                        "_id": 3,
                        "replace_with": [
                            {
                                "timestamp": "00:00:06,200-00:00:08,600",
                                "picture": "前半镜头",
                                "narration": "中间第二句解说，",
                                "OST": 0,
                            },
                            {
                                "timestamp": "00:00:08,700-00:00:11,200",
                                "picture": "后半镜头",
                                "narration": "后半句也保留。",
                                "OST": 0,
                            },
                        ],
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    recheck_vf_dir = tmp_path / "verify_sheets_recheck"
    code_p, res_p = _run_cli(
        "apply-patches",
        "--script",
        str(validated),
        "--patches",
        str(patch_file),
        "--output",
        str(merged_raw),
        "--subtitles",
        str(subs),
        "--videos",
        str(src_video),
        "--narration-copy",
        str(copy_file),
        "--validated-output",
        str(validated),
        "--verify-output-dir",
        str(recheck_vf_dir),
        cwd=tmp_path,
    )
    assert code_p == 0 and res_p["applied_patch_count"] == 2
    assert res_p["item_count"] == 4
    assert res_p["modified_clip_ids"] == [1, 3, 4]
    assert res_p["validation"]["valid"] is True
    assert res_p["validation"]["narration_copy_audit"]["exact_match"] is True
    assert res_p["verify_frames"]["clip_count"] == 3
    vf_first = (
        res_p["verify_frames"]["sheets"][0]["sheet_path"]
        if "sheets" in res_p["verify_frames"]
        else res_p["verify_frames"]["sheet_paths"][0]
    )
    assert Path(vf_first).exists()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_stage5_render_with_auto_qa_and_standalone_stage5_qa(tmp_path: Path):
    src_video = tmp_path / "src_s5.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=640x360:d=8:r=25",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=8",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(src_video),
        ],
        capture_output=True,
        check=True,
    )

    def _fake_tts(text: str, out_path: Path) -> Path:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=520:duration=1.6",
                "-c:a",
                "libmp3lame",
                str(out_path),
            ],
            capture_output=True,
            check=True,
        )
        return out_path

    work_dir = tmp_path / "render_build"
    out_mp4 = tmp_path / "final_s5.mp4"
    auto_qa_dir = tmp_path / "verify_render_auto"

    res = media_engine.render_narration_video(
        script_items=[
            {
                "_id": 1,
                "video_id": 1,
                "video_name": "src_s5.mp4",
                "timestamp": "00:00:00,000-00:00:03,000",
                "picture": "开场解说镜头",
                "narration": "第一段解说台词。",
                "OST": 0,
            },
            {
                "_id": 2,
                "video_id": 1,
                "video_name": "src_s5.mp4",
                "timestamp": "00:00:03,000-00:00:05,500",
                "picture": "高光原声镜头",
                "narration": "播放原片+2",
                "OST": 1,
            },
            {
                "_id": 3,
                "video_id": 1,
                "video_name": "src_s5.mp4",
                "timestamp": "00:00:05,500-00:00:08,000",
                "picture": "结尾解说镜头",
                "narration": "结尾总结解说。",
                "OST": 0,
            },
        ],
        video_paths=[str(src_video)],
        output_video_path=out_mp4,
        work_dir=work_dir,
        tts_synthesizer=_fake_tts,
        aspect="16:9",
        quality="576p",
        font_size=0,
        qa_output_dir=str(auto_qa_dir),
        qa_sample_count=6,
    )
    assert Path(res["manifest_path"]).exists()
    assert res["sync_audit"]["passed"] is True
    assert "render_qa" in res
    assert res["render_qa"]["sheet_count"] >= 1
    assert Path(res["render_qa"]["sheets"][0]).exists()

    # Standalone stage5-qa CLI auto-discovers render_build/render_manifest.json
    standalone_qa_dir = tmp_path / "verify_render_cli"
    code, payload = _run_cli(
        "stage5-qa",
        "--video",
        str(out_mp4),
        "--output-dir",
        str(standalone_qa_dir),
        "--sample-count",
        "6",
        cwd=tmp_path,
    )
    assert code == 0 and payload["status"] == "ok"
    assert payload["sync_audit"]["passed"] is True
    assert payload["resolution"] == "1024x576"
    assert payload["sheet_count"] >= 1
    assert len(payload["sampled_timestamps"]) >= 3
    assert Path(payload["sheets"][0]).exists()


def test_split_episode_preserves_first_cue_and_auto_4_shards(tmp_path: Path):
    # Case 1: Legacy combined_subtitles.txt with NO blank line between header and cue #1 must NOT swallow cue #1
    legacy_sub = tmp_path / "legacy_combined.txt"
    legacy_sub.write_text(
        "# 视频 1: ep8.mp4\n"
        "字幕文件: ep8.srt\n"
        "1\n00:00:08,480 --> 00:00:10,200\n首条台词绝不能被吞并或泄漏。\n\n"
        "2\n00:00:20,000 --> 00:00:23,000\n第二条台词。\n\n"
        "3\n00:01:10,000 --> 00:01:14,000\n第三条台词。\n\n"
        "4\n00:01:25,000 --> 00:01:29,000\n第四条台词。\n",
        encoding="utf-8",
    )
    out2 = tmp_path / "split2"
    code2, res2 = _run_cli(
        "split-episode",
        "--subtitles",
        str(legacy_sub),
        "--midpoint",
        "00:01:00",
        "--output-dir",
        str(out2),
        cwd=tmp_path,
    )
    assert code2 == 0
    assert res2["shard_count"] == 2
    assert res2["part1_subtitle_blocks"] == 2 and res2["part2_subtitle_blocks"] == 2
    assert res2["total_subtitle_blocks"] == 4
    p1_txt = Path(res2["subtitles_part1"]).read_text(encoding="utf-8")
    p2_txt = Path(res2["subtitles_part2"]).read_text(encoding="utf-8")
    assert "首条台词绝不能被吞并或泄漏" in p1_txt
    assert "首条台词绝不能被吞并或泄漏" not in p2_txt
    assert "00:00:08,480" not in p2_txt

    # Case 2: Long episode (>3000 chars) auto-defaults to 4 shards + slices scene_cuts.txt
    long_cues = []
    for idx in range(1, 21):
        s_sec = idx * 10
        long_cues.append(f"{idx}\n00:{s_sec // 60:02d}:{s_sec % 60:02d},000 --> 00:{(s_sec + 4) // 60:02d}:{(s_sec + 4) % 60:02d},000\n台词{idx}。")
    long_sub = tmp_path / "long_sub.txt"
    long_sub.write_text("# 视频 1: ep8.mp4\n字幕文件: ep8.srt\n\n" + "\n\n".join(long_cues) + "\n", encoding="utf-8")
    long_copy = tmp_path / "long_copy.txt"
    para = "这是一段用于测试长集自动四分片机制的高密度剧情解说文案内容，每段恰好一百字左右以验证无损切分效果。" * 2
    long_copy.write_text("\n".join(f"第{i:02d}段：{para}" for i in range(1, 35)) + "\n", encoding="utf-8")
    cuts_file = tmp_path / "scene_cuts.txt"
    cuts_file.write_text(
        "# Scene cuts\n" + "\n".join(f"00:{(i * 10) // 60:02d}:{(i * 10) % 60:02d}.00 ({i * 10:.2f}s)" for i in range(1, 21)) + "\n",
        encoding="utf-8",
    )
    out4 = tmp_path / "split4"
    code4, res4 = _run_cli(
        "split-episode",
        "--subtitles",
        str(long_sub),
        "--copy",
        str(long_copy),
        "--scene-cuts",
        str(cuts_file),
        "--output-dir",
        str(out4),
        cwd=tmp_path,
    )
    assert code4 == 0
    assert res4["shard_count"] == 4
    assert len(res4["shards"]) == 4
    assert sum(s["subtitle_blocks"] for s in res4["shards"]) == 20
    orig_norm = "".join(long_copy.read_text(encoding="utf-8").split())
    rejoined = "".join(
        "".join(Path(s["copy_path"]).read_text(encoding="utf-8").split()) for s in res4["shards"]
    )
    assert rejoined == orig_norm
    assert all(Path(s["scene_cuts_path"]).exists() for s in res4["shards"])


def test_prepare_subtitles_supports_ass_and_ssa(tmp_path: Path):
    ass_file = tmp_path / "ep8.ass"
    ass_file.write_text(
        "[Script Info]\n"
        "ScriptType: v4.00+\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Comment: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,这是注释行不应输出\n"
        "Dialogue: 0,0:00:12.50,0:00:15.25,Default,,0,0,0,,{\\an8\\fs22}别动，把手机交出来！\n"
        "Dialogue: 0,0:00:08.48,0:00:10.10,Default,,0,0,0,,第一行\\N第二行，带逗号\n"
        "Dialogue: 0,0:00:16.00,0:00:18.00,Default,,0,0,0,,{\\p1}m 0 0 l 100 100\n",
        encoding="utf-8",
    )
    out_combined = tmp_path / "combined_ass.txt"
    code, res = _run_cli(
        "prepare-subtitles",
        "--videos",
        str(tmp_path / "ep8.mp4"),
        "--subtitles",
        str(ass_file),
        "--output",
        str(out_combined),
        cwd=tmp_path,
    )
    assert code == 0 and res["status"] == "ok"
    text = out_combined.read_text(encoding="utf-8")
    assert "字幕文件: ep8.ass\n\n1\n" in text
    assert "注释行" not in text
    assert "{\\an8" not in text
    assert "m 0 0 l 100 100" not in text
    cues = subtitle_engine.build_subtitle_index(text, ["ep8.mp4"])
    assert len(cues) == 2
    # Sorted by start time
    assert cues[0].timestamp == "00:00:08,480-00:00:10,100"
    assert cues[0].text == "第一行 第二行，带逗号"
    assert cues[1].timestamp == "00:00:12,500-00:00:15,250"
    assert cues[1].text == "别动，把手机交出来！"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_validate_script_exclude_ranges_video_tail_and_warnings(tmp_path: Path):
    src_video = tmp_path / "tail_test.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:d=20:r=25",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src_video),
        ],
        capture_output=True,
        check=True,
    )
    subs = tmp_path / "subs.txt"
    subs.write_text(
        "# 视频 1: tail_test.mp4\n\n"
        "1\n00:00:02,500 --> 00:00:06,000\n正片对白结束得很早。\n",
        encoding="utf-8",
    )
    # Clip 1 (>45 chars) triggers non-blocking warning; Clip 2 at 13s-17s (> last subtitle 6s + 5s) PASSES with real --videos
    long_nar = "这段结尾无对白悬疑监控镜头长达四秒多，用来测试真实视频总时长放宽校验以及超过四十五字时的非阻断长度软告警机制。"
    script_ok = tmp_path / "script_ok.json"
    script_ok.write_text(
        json.dumps(
            [
                {
                    "_id": 1,
                    "video_id": 1,
                    "video_name": "tail_test.mp4",
                    "timestamp": "00:00:02,500-00:00:12,500",
                    "picture": "正片长镜头",
                    "narration": long_nar,
                    "OST": 0,
                },
                {
                    "_id": 2,
                    "video_id": 1,
                    "video_name": "tail_test.mp4",
                    "timestamp": "00:00:13,000-00:00:17,000",
                    "picture": "片尾无对白悬疑监控",
                    "narration": "片尾无对白悬疑镜头轻松通过。",
                    "OST": 0,
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    code_ok, val_ok = _run_cli(
        "validate-script",
        "--script",
        str(script_ok),
        "--subtitles",
        str(subs),
        "--videos",
        str(src_video),
        "--exclude-ranges",
        "00:00:00-00:00:02,00:00:17.5-00:00:20,2:00:00:10-00:00:18",
        cwd=tmp_path,
    )
    assert code_ok == 0 and val_ok["valid"] is True
    assert len(val_ok["warnings"]) == 1 and "_id=1" in val_ok["warnings"][0]

    # Now test exclusion hit failure (both unscoped and video-scoped 1:)
    code_ex, val_ex = _run_cli(
        "validate-script",
        "--script",
        str(script_ok),
        "--subtitles",
        str(subs),
        "--videos",
        str(src_video),
        "--exclude-ranges",
        "00:00:00-00:00:02,00:00:16-00:00:20",
        cwd=tmp_path,
    )
    assert code_ex == 1 and val_ex["valid"] is False
    assert any("exclude range" in err or "硬排除区间" in err for err in val_ex["errors"])

    code_ex1, val_ex1 = _run_cli(
        "validate-script",
        "--script",
        str(script_ok),
        "--subtitles",
        str(subs),
        "--videos",
        str(src_video),
        "--exclude-ranges",
        "1:00:00:16-00:00:20",
        cwd=tmp_path,
    )
    assert code_ex1 == 1 and val_ex1["valid"] is False
    assert any("exclude range" in err or "硬排除区间" in err for err in val_ex1["errors"])


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_plan_recheck_recheck_slice_assemble_report_and_compact(tmp_path: Path):
    src_video = tmp_path / "ep_rc.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=320x180:d=15:r=25",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src_video),
        ],
        capture_output=True,
        check=True,
    )
    subs = tmp_path / "subs.txt"
    subs.write_text("# 视频 1: ep_rc.mp4\n\n1\n00:00:01,000 --> 00:00:14,000\n台词。\n", encoding="utf-8")
    copy_f = tmp_path / "copy.txt"
    copy_f.write_text("第一句。第二短句。第三句。\n", encoding="utf-8")
    script = tmp_path / "script_validated.json"
    script.write_text(
        json.dumps(
            [
                {
                    "_id": 1,
                    "video_id": 1,
                    "video_name": "ep_rc.mp4",
                    "timestamp": "00:00:01,000-00:00:04,000",
                    "picture": "一",
                    "narration": "第一句。",
                    "OST": 0,
                },
                {
                    "_id": 2,
                    "video_id": 1,
                    "video_name": "ep_rc.mp4",
                    "timestamp": "00:00:05,000-00:00:07,000",
                    "picture": "二",
                    "narration": "第二短句。",
                    "OST": 0,
                },
                {
                    "_id": 3,
                    "video_id": 1,
                    "video_name": "ep_rc.mp4",
                    "timestamp": "00:00:10,000-00:00:13,000",
                    "picture": "三",
                    "narration": "第三句。",
                    "OST": 0,
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # verify-frames --compact + slice-verify embedded sheet_paths
    vf_dir = tmp_path / "verify_sheets"
    c_vf, r_vf = _run_cli(
        "verify-frames",
        "--script",
        str(script),
        "--videos",
        str(src_video),
        "--output-dir",
        str(vf_dir),
        "--compact",
        cwd=tmp_path,
    )
    assert c_vf == 0 and "sheets" not in r_vf and len(r_vf["sheet_paths"]) == 1
    assert Path(r_vf["manifest_path"]).exists()

    c_sl, r_sl = _run_cli(
        "slice-verify",
        "--script",
        str(script),
        "--sheets-dir",
        str(vf_dir),
        "--output-dir",
        str(tmp_path),
        cwd=tmp_path,
    )
    assert c_sl == 0
    slice_data = json.loads(Path(r_sl["shards"][0]["slice_json"]).read_text(encoding="utf-8"))
    assert "sheet_paths" in slice_data and len(slice_data["sheet_paths"]) == 1
    assert len(slice_data["clips"]) == 3

    # assemble-vf-report merges part reports
    part1_md = tmp_path / "vf_part_1.md"
    part1_md.write_text(
        "- Hardcoded Subtitles: yes\n\n"
        "| _id | OST | Status | Observed Scene | Issue & Suggested Action |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 1 | 0 | PASS | 正确 | |\n"
        "| 2 | 0 | MISMATCH | 切错镜头 | 需微调 |\n"
        "| 3 | 0 | PASS | 正确 | |\n",
        encoding="utf-8",
    )
    vf_report = tmp_path / "visual_verification.md"
    c_asm, r_asm = _run_cli(
        "assemble-vf-report",
        "--parts",
        str(part1_md),
        "--script",
        str(script),
        "--output",
        str(vf_report),
        cwd=tmp_path,
    )
    assert c_asm == 0 and r_asm["passed_count"] == 2 and r_asm["mismatched_ids"] == [2]

    # plan-recheck --vf-report --extract --compact
    rc_dir = tmp_path / "recheck_sheets"
    c_pr, r_pr = _run_cli(
        "plan-recheck",
        "--script",
        str(script),
        "--vf-report",
        str(vf_report),
        "--video",
        str(src_video),
        "--subtitles",
        str(subs),
        "--output-dir",
        str(rc_dir),
        "--pad",
        "4",
        "--extract",
        "--compact",
        cwd=tmp_path,
    )
    assert c_pr == 0 and r_pr["window_count"] == 1 and r_pr["shard_count"] == 1
    shard1 = json.loads(Path(r_pr["shards"][0]["shard_json"]).read_text(encoding="utf-8"))
    # Clip 2 duration is 2.0s (<2.5s) -> adaptive interval must be 0.5s
    assert shard1["windows"][0]["interval"] == 0.5
    neighbor_ids = [n["_id"] for n in shard1["windows"][0]["locked_neighbors"]]
    assert 1 in neighbor_ids and 3 in neighbor_ids
    assert len(shard1["windows"][0]["free_gaps"]) >= 1
    assert len(shard1["sheet_paths"]) >= 1

    # apply-patches --compact emits lightweight recheck_slice.json
    patch_f = tmp_path / "patch_1.json"
    patch_f.write_text(json.dumps({"patches": [{"_id": 2, "timestamp": "00:00:05,500-00:00:08,500"}]}), encoding="utf-8")
    recheck_vf = tmp_path / "verify_sheets_recheck"
    c_ap, r_ap = _run_cli(
        "apply-patches",
        "--script",
        str(script),
        "--patches",
        str(patch_f),
        "--output",
        str(tmp_path / "script_raw.json"),
        "--subtitles",
        str(subs),
        "--videos",
        str(src_video),
        "--narration-copy",
        str(copy_f),
        "--validated-output",
        str(script),
        "--verify-output-dir",
        str(recheck_vf),
        "--compact",
        cwd=tmp_path,
    )
    assert c_ap == 0 and r_ap["validation"]["valid"] is True
    rc_slice = json.loads(Path(r_ap["recheck_slice"]).read_text(encoding="utf-8"))
    assert rc_slice["modified_clip_ids"] == [2]
    assert len(rc_slice["clips"]) == 1 and len(rc_slice["sheet_paths"]) == 1

    # assemble-vf-report with --recheck updates to 3/3 PASS
    recheck_md = tmp_path / "vf_recheck_final.md"
    recheck_md.write_text("| 2 | 0 | PASS | 修正后准确 | |\n", encoding="utf-8")
    c_asm2, r_asm2 = _run_cli(
        "assemble-vf-report",
        "--parts",
        str(part1_md),
        "--recheck",
        str(recheck_md),
        "--script",
        str(script),
        "--output",
        str(vf_report),
        cwd=tmp_path,
    )
    assert c_asm2 == 0 and r_asm2["passed_count"] == 3 and r_asm2["mismatched_ids"] == []


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_audit_copy_compress_images_and_stage1_prep(tmp_path: Path):
    # 1. audit-copy
    sub_f = tmp_path / "sub.txt"
    sub_f.write_text("# 视频 1: ep.mp4\n\n1\n00:00:01,000 --> 00:00:03,000\n林妍柒去了桑普卡。\n", encoding="utf-8")
    bad_copy = tmp_path / "bad_copy.txt"
    bad_copy.write_text("# 标题\n直接听这段原声，镜头正对着林妍柒，十九年前在桑普卡。\n", encoding="utf-8")
    c_bad, r_bad = _run_cli(
        "audit-copy",
        "--copy",
        str(bad_copy),
        "--subtitles",
        str(sub_f),
        "--target-chars",
        "100",
        "--forbid",
        "十九年前",
        "--require",
        "十四年前",
        "--terms",
        "林妍柒,桑普卡",
        cwd=tmp_path,
    )
    assert c_bad == 0 and r_bad["passed"] is False
    assert "markdown_heading" in r_bad["markdown_hits"]
    assert "直接听" in r_bad["ost_meta_hits"]
    assert "镜头正对着" in r_bad["fourth_wall_hits"]
    assert "十九年前" in r_bad["forbid_hits"]
    assert "十四年前" in r_bad["missing_required"]
    assert r_bad["term_counts"]["林妍柒"]["in_subtitles"] == 1

    good_copy = tmp_path / "good_copy.txt"
    good_copy.write_text("十四年前林妍柒在桑普卡留下了关键线索，如今真相终于浮出水面。\n", encoding="utf-8")
    c_good, r_good = _run_cli(
        "audit-copy",
        "--copy",
        str(good_copy),
        "--subtitles",
        str(sub_f),
        "--target-chars",
        "30",
        "--tolerance",
        "0.15",
        "--forbid",
        "十九年前",
        "--require",
        "十四年前,桑普卡",
        cwd=tmp_path,
    )
    assert c_good == 0 and r_good["passed"] is True

    # 2. compress-images + skip-existing cache reuse
    raw_imgs = tmp_path / "raw_imgs"
    raw_imgs.mkdir()
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=green:s=1600x900:d=0.1",
            "-frames:v",
            "1",
            str(raw_imgs / "shot1.png"),
        ],
        capture_output=True,
        check=True,
    )
    jpg_out = tmp_path / "jpg_out"
    c_ci1, r_ci1 = _run_cli("compress-images", "--input-dir", str(raw_imgs), "--output-dir", str(jpg_out), cwd=tmp_path)
    assert c_ci1 == 0 and r_ci1["count"] == 1 and r_ci1["reused_count"] == 0
    assert Path(r_ci1["files"][0]).exists()
    c_ci2, r_ci2 = _run_cli(
        "compress-images", "--input-dir", str(raw_imgs), "--output-dir", str(jpg_out), "--skip-existing", "--compact", cwd=tmp_path
    )
    assert c_ci2 == 0 and r_ci2["reused_count"] == 1 and r_ci2["count"] == 1

    # 3. stage1-prep
    src_v = tmp_path / "prep_v.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=320x180:d=3:r=25",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=320x180:d=3:r=25",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src_v),
        ],
        capture_output=True,
        check=True,
    )
    prep_out = tmp_path / "s1_work"
    shared_actors = tmp_path / "shared_actors"
    c_s1, r_s1 = _run_cli(
        "stage1-prep",
        "--video",
        str(src_v),
        "--subtitles",
        str(sub_f),
        "--output-dir",
        str(prep_out),
        "--actors-dir",
        str(raw_imgs),
        "--shared-actors-cache",
        str(shared_actors),
        cwd=tmp_path,
    )
    assert c_s1 == 0 and Path(r_s1["scene_cuts_path"]).exists()
    assert r_s1["boundaries"]["intro"]["sheet_count"] >= 1
    assert r_s1["boundaries"]["outro"]["sheet_count"] >= 1
    assert r_s1["actor_images"]["count"] == 1


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_render_pipeline_overlap_single_pass_atempo_stage5_autodiscovery_and_profiles(tmp_path: Path):
    src_video = tmp_path / "src_p2.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=640x360:d=8:r=25",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=8",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(src_video),
        ],
        capture_output=True,
        check=True,
    )

    # Raw 2.4s audio; with inline tts_atempo_rate=1.2 -> effective duration should be ~2.0s without pre-scaling MP3
    def _raw_tts(_text: str, out_path: Path) -> Path:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=520:duration=2.4",
                "-c:a",
                "libmp3lame",
                str(out_path),
            ],
            capture_output=True,
            check=True,
        )
        return out_path

    # Use a render_<uuid8> directory (NOT render_build) to test stage5-qa auto-discovery
    uuid_work = tmp_path / "render_deadbeef"
    out_mp4 = tmp_path / "final_single_pass.mp4"
    res = media_engine.render_narration_video(
        script_items=[
            {
                "_id": 1,
                "video_id": 1,
                "video_name": "src_p2.mp4",
                "timestamp": "00:00:00,000-00:00:03,500",
                "picture": "开场画面",
                "narration": "流式重叠与单次直烧测试。",
                "OST": 0,
            },
            {
                "_id": 2,
                "video_id": 1,
                "video_name": "src_p2.mp4",
                "timestamp": "00:00:04,000-00:00:06,000",
                "picture": "原声片段",
                "narration": "播放原片+2",
                "OST": 1,
            },
        ],
        video_paths=[str(src_video)],
        output_video_path=out_mp4,
        work_dir=uuid_work,
        tts_synthesizer=_raw_tts,
        aspect="16:9",
        quality="576p",
        video_y=0,
        font_size=0,
        tts_workers=8,
        clip_workers=4,
        tts_atempo_rate=1.2,
        single_pass=True,
        render_options={"tts_engine": "mimo_tts", "voice_name": "白桦", "voice_rate": 1.2},
    )
    assert res["single_pass"] is True
    assert not (uuid_work / "merged_raw.mp4").exists()
    assert res["sync_audit"]["passed"] is True
    # Inline 1.2x atempo turns 2.4s raw audio into ~2.0s effective TTS & clip duration
    clip1 = res["clips"][0]
    assert 1800 <= clip1["tts_dur_ms"] <= 2200
    assert abs(clip1["duration_ms"] - clip1["tts_dur_ms"]) <= 200

    # Manifest persists render_options & summary
    mdata = json.loads(Path(res["manifest_path"]).read_text(encoding="utf-8"))
    assert mdata["render_options"]["aspect"] == "16:9"
    assert mdata["render_options"]["quality"] == "576p"
    assert mdata["render_options"]["video_y"] == 0
    assert mdata["render_options"]["tts_raw_unscaled"] is True
    assert mdata["render_options"]["voice_name"] == "白桦"
    assert mdata["summary"]["clip_count"] == 2

    # stage5-qa auto-discovers render_deadbeef/render_manifest.json without --manifest
    qa_dir = tmp_path / "qa_auto"
    c_qa, r_qa = _run_cli("stage5-qa", "--video", str(out_mp4), "--output-dir", str(qa_dir), "--sample-count", "4", cwd=tmp_path)
    assert c_qa == 0 and r_qa["sync_audit"]["passed"] is True
    assert Path(r_qa["manifest_path"]).resolve() == Path(res["manifest_path"]).resolve()

    # series-profile save --from-manifest + show
    sp_path = tmp_path / "drama_series_profile.json"
    c_sp, r_sp = _run_cli(
        "series-profile",
        "save",
        "--path",
        str(sp_path),
        "--from-manifest",
        res["manifest_path"],
        "--set",
        "drama_name=测试剧",
        cwd=tmp_path,
    )
    assert c_sp == 0 and r_sp["profile"]["render_options"]["video_y"] == 0 and r_sp["profile"]["drama_name"] == "测试剧"
    c_sp2, r_sp2 = _run_cli("series-profile", "show", "--path", str(sp_path), cwd=tmp_path)
    assert c_sp2 == 0 and r_sp2["exists"] is True

    # run-state save + show (Phase A -> Phase B handoff)
    rs_path = tmp_path / "run_state.json"
    c_rs, r_rs = _run_cli(
        "run-state",
        "save",
        "--path",
        str(rs_path),
        "--phase",
        "phase_a_complete",
        "--work-dir",
        str(tmp_path),
        "--video",
        str(src_video),
        "--exclude-ranges",
        "00:00:00-00:00:08",
        cwd=tmp_path,
    )
    assert c_rs == 0 and r_rs["state"]["phase"] == "phase_a_complete"
    c_rs2, r_rs2 = _run_cli("run-state", "show", "--path", str(rs_path), cwd=tmp_path)
    assert c_rs2 == 0 and r_rs2["state"]["exclude_ranges"] == "00:00:00-00:00:08"



@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_v140_apply_patches_id_remap_and_assemble(tmp_path: Path):
    src_video = tmp_path / "remap_v.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=teal:s=320x180:d=12:r=25",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_video),
        ],
        capture_output=True, check=True,
    )
    subs = tmp_path / "subs.txt"
    subs.write_text(
        "# 视频 1: remap_v.mp4\n\n"
        "1\n00:00:00,000 --> 00:00:11,500\n对白测试。\n",
        encoding="utf-8",
    )
    copy_f = tmp_path / "copy.txt"
    copy_f.write_text("第一句开场。第二句前半，第二句后半。第三句收尾。\n", encoding="utf-8")
    script = tmp_path / "script.json"
    script.write_text(
        json.dumps([
            {"_id": 1, "video_id": 1, "video_name": "remap_v.mp4", "timestamp": "00:00:00,000-00:00:02,500", "picture": "A", "narration": "第一句开场。", "OST": 0},
            {"_id": 2, "video_id": 1, "video_name": "remap_v.mp4", "timestamp": "00:00:03,000-00:00:07,000", "picture": "B", "narration": "第二句前半，第二句后半。", "OST": 0},
            {"_id": 3, "video_id": 1, "video_name": "remap_v.mp4", "timestamp": "00:00:08,000-00:00:11,000", "picture": "C", "narration": "第三句收尾。", "OST": 0},
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    part1_md = tmp_path / "vf_part_1.md"
    part1_md.write_text(
        "- Hardcoded Subtitles: no\n\n"
        "| _id | OST | Status | Observed Scene | Issue & Suggested Action |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 1 | 0 | PASS | A准确 | |\n"
        "| 2 | 0 | MISMATCH | B跨场 | 需拆分 |\n"
        "| 3 | 0 | PASS | C准确 | |\n",
        encoding="utf-8",
    )
    patch_f = tmp_path / "patch_split.json"
    patch_f.write_text(
        json.dumps({
            "patches": [{
                "_id": 2,
                "replace_with": [
                    {"timestamp": "00:00:03,000-00:00:05,000", "picture": "B1", "narration": "第二句前半，", "OST": 0},
                    {"timestamp": "00:00:05,200-00:00:07,200", "picture": "B2", "narration": "第二句后半。", "OST": 0},
                ],
            }]
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    recheck_dir = tmp_path / "verify_recheck"
    c_ap, r_ap = _run_cli(
        "apply-patches", "--script", str(script), "--patches", str(patch_f),
        "--output", str(tmp_path / "script_raw.json"), "--subtitles", str(subs),
        "--videos", str(src_video), "--narration-copy", str(copy_f),
        "--validated-output", str(script), "--verify-output-dir", str(recheck_dir), "--compact",
        cwd=tmp_path,
    )
    assert c_ap == 0 and r_ap["validation"]["valid"] is True and r_ap["item_count"] == 4
    assert r_ap["modified_clip_ids"] == [2, 3]
    id_map_p = Path(r_ap["id_remap_path"])
    assert id_map_p.exists()
    remap_data = json.loads(id_map_p.read_text(encoding="utf-8"))
    assert remap_data["old_to_new"] == {"1": [1], "2": [2, 3], "3": [4]}

    recheck_md = tmp_path / "vf_recheck_final.md"
    recheck_md.write_text("| 2 | 0 | PASS | B1准确 | |\n| 3 | 0 | PASS | B2准确 | |\n", encoding="utf-8")

    # Without --id-map -> emits shift warning
    c_warn, r_warn = _run_cli(
        "assemble-vf-report", "--parts", str(part1_md), "--recheck", str(recheck_md),
        "--script", str(script), "--output", str(tmp_path / "vf_warn.md"), cwd=tmp_path,
    )
    assert c_warn == 0 and "warning" in r_warn and r_warn["id_map_used"] is False

    # With --id-map -> clean 4/4 PASS with zero ghost mismatches!
    c_ok, r_ok = _run_cli(
        "assemble-vf-report", "--parts", str(part1_md), "--id-map", str(id_map_p),
        "--recheck", str(recheck_md), "--script", str(script),
        "--output", str(tmp_path / "vf_clean.md"), cwd=tmp_path,
    )
    assert c_ok == 0 and r_ok["id_map_used"] is True
    assert r_ok["passed_count"] == 4 and r_ok["total_count"] == 4 and r_ok["mismatched_ids"] == []


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_v140_slice_verify_manifest_driven_short_clips_no_drop(tmp_path: Path):
    src_video = tmp_path / "short_v.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=maroon:s=320x180:d=15:r=25",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_video),
        ],
        capture_output=True, check=True,
    )
    # 7 clips including clip #2 < 0.8s (1 frame) -> 13 tiles across 2 sheets (rows=6, cols=2)
    items = [
        {"_id": 1, "video_id": 1, "video_name": "short_v.mp4", "timestamp": "00:00:00,000-00:00:02,000", "picture": "p1", "narration": "片段一。", "OST": 0},
        {"_id": 2, "video_id": 1, "video_name": "short_v.mp4", "timestamp": "00:00:02,100-00:00:02,700", "picture": "p2", "narration": "短镜。", "OST": 0},
        {"_id": 3, "video_id": 1, "video_name": "short_v.mp4", "timestamp": "00:00:03,000-00:00:05,000", "picture": "p3", "narration": "片段三。", "OST": 0},
        {"_id": 4, "video_id": 1, "video_name": "short_v.mp4", "timestamp": "00:00:05,200-00:00:07,000", "picture": "p4", "narration": "片段四。", "OST": 0},
        {"_id": 5, "video_id": 1, "video_name": "short_v.mp4", "timestamp": "00:00:07,200-00:00:09,000", "picture": "p5", "narration": "片段五。", "OST": 0},
        {"_id": 6, "video_id": 1, "video_name": "short_v.mp4", "timestamp": "00:00:09,200-00:00:11,000", "picture": "p6", "narration": "片段六。", "OST": 0},
        {"_id": 7, "video_id": 1, "video_name": "short_v.mp4", "timestamp": "00:00:11,200-00:00:13,500", "picture": "p7", "narration": "片段七收尾。", "OST": 0},
    ]
    script = tmp_path / "script7.json"
    script.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    vf_dir = tmp_path / "vf_out"
    c_vf, r_vf = _run_cli("verify-frames", "--script", str(script), "--videos", str(src_video), "--output-dir", str(vf_dir), "--compact", cwd=tmp_path)
    assert c_vf == 0 and r_vf["clip_count"] == 7

    c_sl, r_sl = _run_cli(
        "slice-verify", "--script", str(script), "--sheets-dir", str(vf_dir),
        "--output-dir", str(tmp_path / "slices"), "--max-sheets-per-shard", "1", cwd=tmp_path,
    )
    assert c_sl == 0 and r_sl["manifest_driven"] is True
    covered = set()
    for sh in r_sl["shards"]:
        covered.update(sh["clip_ids"])
    assert covered == {1, 2, 3, 4, 5, 6, 7}


def test_v140_validate_script_freeze_frame_pacing_guard(tmp_path: Path):
    subs = tmp_path / "sub.txt"
    subs.write_text("# 视频 1: ep.mp4\n\n1\n00:00:00,000 --> 00:00:10,000\n对白。\n", encoding="utf-8")
    # 17 chars in 1.4s -> ~3.08s @ 1.2x -> 2.20x freeze-frame -> must FAIL
    bad_script = tmp_path / "bad_pacing.json"
    bad_script.write_text(
        json.dumps([{
            "_id": 1, "video_id": 1, "video_name": "ep.mp4",
            "timestamp": "00:00:01,000-00:00:02,400",
            "picture": "黑车急停", "narration": "多辆黑色轿车疾驰停在正贤疗养医院外，", "OST": 0,
        }], ensure_ascii=False),
        encoding="utf-8",
    )
    c_bad, r_bad = _run_cli("validate-script", "--script", str(bad_script), "--subtitles", str(subs), "--voice-rate", "1.2", cwd=tmp_path)
    assert c_bad == 1 and r_bad["valid"] is False
    assert any("slow-tail freeze" in e or "减速定格" in e for e in r_bad["errors"])


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
def test_v140_stage1_prep_raw_subtitles_parallel_and_worker_tools(tmp_path: Path):
    src_v = tmp_path / "s1_v.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=red:s=320x180:d=2:r=25",
            "-f", "lavfi", "-i", "color=c=blue:s=320x180:d=2:r=25",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_v),
        ],
        capture_output=True, check=True,
    )
    raw_srt = tmp_path / "raw.srt"
    raw_srt.write_text("1\n00:00:00,500 --> 00:00:03,500\n测试字幕。\n", encoding="utf-8")
    work = tmp_path / "work"
    c_s1, r_s1 = _run_cli(
        "stage1-prep", "--video", str(src_v), "--raw-subtitles", str(raw_srt),
        "--output-dir", str(work), cwd=tmp_path,
    )
    assert c_s1 == 0
    assert Path(r_s1["subtitles_path"]).exists()
    assert "timings_sec" in r_s1 and "detect_scenes" in r_s1["timings_sec"]
    wt_path = Path(r_s1["worker_tools_path"])
    assert wt_path.exists()

    # Run workspace-local zero-dep _worker_tools.py directly
    copy_f = tmp_path / "copy.txt"
    copy_f.write_text("这是一段干净的解说文案测试。\n", encoding="utf-8")
    proc_ac = subprocess.run(
        [sys.executable, str(wt_path), "audit-copy", "--copy", str(copy_f), "--target-chars", "14"],
        capture_output=True, text=True, check=True,
    )
    ac_res = json.loads(proc_ac.stdout)
    assert ac_res["passed"] is True

    proc_qc = subprocess.run(
        [sys.executable, str(wt_path), "query-cuts", "--scene-cuts", r_s1["scene_cuts_path"], "--start", "0", "--end", "4"],
        capture_output=True, text=True, check=True,
    )
    qc_res = json.loads(proc_qc.stdout)
    assert qc_res["status"] == "ok" and qc_res["count"] >= 1


def test_prepare_subtitles_offset_shift(tmp_path: Path) -> None:
    raw_srt = tmp_path / "lagged.srt"
    raw_srt.write_text(
        "1\n00:00:03,000 --> 00:00:05,000\n第一句被钳位。\n\n"
        "2\n00:00:15,300 --> 00:00:18,300\n第二句精确平移。\n",
        encoding="utf-8",
    )
    out_txt = tmp_path / "combined_shifted.txt"
    code, res = _run_cli(
        "prepare-subtitles",
        "--subtitles", str(raw_srt),
        "--offset-seconds", "-5.3",
        "--output", str(out_txt),
        cwd=tmp_path,
    )
    assert code == 0
    assert res["offset_seconds"] == -5.3
    text = out_txt.read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:00,100" in text
    assert "00:00:10,000 --> 00:00:13,000" in text


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")
def test_detect_srt_audio_offset_synthetic(tmp_path: Path) -> None:
    # Build a 24s synthetic video with distinct alternating 2s speech-tone / 2s silence bursts
    # Tone bursts at: [2..4], [6..8], [10..12], [14..16], [18..20]
    src_v = tmp_path / "offset_test.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=320x180:d=24:r=10",
            "-f", "lavfi", "-i", "aevalsrc='if(between(t,2,4)+between(t,6,8)+between(t,10,12)+between(t,14,16)+between(t,18,20),0.5*sin(2*PI*440*t),0)':s=16000:d=24",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(src_v),
        ],
        capture_output=True, check=True,
    )
    # Create an SRT lagged by +3.0s (cues at [5..7], [9..11], [13..15], [17..19], [21..23])
    lagged_srt = tmp_path / "lagged_3s.srt"
    cues = []
    for idx, t0 in enumerate([5, 9, 13, 17, 21], start=1):
        cues.append(f"{idx}\n00:00:{t0:02d},000 --> 00:00:{t0 + 2:02d},000\n第{idx}句测试对白。")
    lagged_srt.write_text("\n\n".join(cues) + "\n", encoding="utf-8")

    code, res = _run_cli(
        "detect-srt-offset",
        "--video", str(src_v),
        "--subtitles", str(lagged_srt),
        "--scan-seconds", "24",
        "--max-offset", "6",
        cwd=tmp_path,
    )
    assert code == 0
    assert res["status"] == "ok"
    assert abs(res["recommended_offset_seconds"] - (-3.0)) <= 0.5
    assert res["needs_calibration"] is True

    # Also verify stage1-prep --auto-align-srt records srt_offset_estimate and shifts combined_subtitles.txt
    work = tmp_path / "work_align"
    c_s1, r_s1 = _run_cli(
        "stage1-prep",
        "--video", str(src_v),
        "--raw-subtitles", str(lagged_srt),
        "--auto-align-srt",
        "--output-dir", str(work),
        cwd=tmp_path,
    )
    assert c_s1 == 0
    assert "srt_offset_estimate" in r_s1
    assert r_s1["srt_offset_estimate"].get("auto_applied") is True
    assert abs(r_s1.get("applied_srt_offset_seconds", 0.0) - (-3.0)) <= 0.5


def test_split_episode_semantic_anchor_alignment(tmp_path: Path) -> None:
    # Build 40 subtitle cues across 0..800s with 4 distinct thematic zones (unequal durations!):
    # Zone 1 (0..120s): 疗养医院 / 蓝色代码 / 李材韩苏醒
    # Zone 2 (120..300s): 临海悬崖 / 卡车夹击 / 沙滩对讲机
    # Zone 3 (300..520s): 1989年 / 裴金柱 / 诈骗前科 / 钟表店
    # Zone 4 (520..800s): 富贤公寓 / 零级警报 / 车秀贤检察官记者会
    zone_specs = [
        (0, 120, 10, "疗养医院 蓝色代码 李材韩苏醒 球囊面罩"),
        (120, 300, 10, "临海悬崖 卡车夹击 沙滩残骸 对讲机求死"),
        (300, 520, 10, "1989年 裴金柱 诈骗前科 钟表修理店"),
        (520, 800, 10, "富贤公寓 零级警报 车秀贤检察官 记者会"),
    ]
    blocks = []
    idx = 1
    for s0, s1, count, text in zone_specs:
        step = (s1 - s0) / float(count)
        for j in range(count):
            t_a = int(round((s0 + j * step) * 1000))
            t_b = t_a + 3000
            h1, r1 = divmod(t_a, 3_600_000)
            m1, r1 = divmod(r1, 60_000)
            sec1, ms1 = divmod(r1, 1000)
            h2, r2 = divmod(t_b, 3_600_000)
            m2, r2 = divmod(r2, 60_000)
            sec2, ms2 = divmod(r2, 1000)
            blocks.append(f"{idx}\n{h1:02d}:{m1:02d}:{sec1:02d},{ms1:03d} --> {h2:02d}:{m2:02d}:{sec2:02d},{ms2:03d}\n{text}")
            idx += 1

    sub_file = tmp_path / "combined_subtitles.txt"
    sub_file.write_text("# 视频 1: ep1.mp4\n\n" + "\n\n".join(blocks) + "\n", encoding="utf-8")

    # Copy with flash-forward hook in P1 + 4 narrative paragraphs matching the 4 unequal zones
    copy_file = tmp_path / "narration_copy.txt"
    copy_file.write_text(
        "开场悬念：记者会现场车秀贤检察官神情冷峻，富贤公寓零级警报震动全城。\n\n"
        "正片回到疗养医院，医院广播响起蓝色代码，李材韩苏醒后戴着球囊面罩抢救。\n\n"
        "三人逃往临海悬崖窄路遭遇卡车夹击，坠落沙滩残骸后李材韩握着对讲机求死。\n\n"
        "时空切回1989年，背负诈骗前科的裴金柱闯入钟表修理店触发蝴蝶效应。\n\n"
        "现代线富贤公寓拉响零级警报，车秀贤检察官站在记者会话筒前彻底翻脸。\n",
        encoding="utf-8",
    )
    plot_file = tmp_path / "plot_analysis.md"
    plot_file.write_text(
        "## 四、分段剧情解析\n"
        "| 1 | 00:00:00-00:02:00 | 医院 | 疗养医院蓝色代码李材韩苏醒 | 开局 |\n"
        "| 1 | 00:02:00-00:05:00 | 悬崖 | 临海悬崖卡车夹击沙滩残骸 | 冲突 |\n"
        "| 1 | 00:05:00-00:08:40 | 1989 | 1989年裴金柱诈骗前科钟表修理店 | 重置 |\n"
        "| 1 | 00:08:40-00:13:20 | 现代 | 富贤公寓零级警报车秀贤检察官记者会 | 高潮 |\n",
        encoding="utf-8",
    )

    out_dir = tmp_path / "shards"
    code, res = _run_cli(
        "split-episode",
        "--subtitles", str(sub_file),
        "--copy", str(copy_file),
        "--plot-analysis", str(plot_file),
        "--shards", "4",
        "--read-buffer", "15",
        "--output-dir", str(out_dir),
        cwd=tmp_path,
    )
    assert code == 0
    assert res["alignment_mode"] == "semantic_anchor"
    assert res["opening_hook_hint"] is True
    assert res["read_buffer_seconds"] == 15.0
    cuts = res["cut_points_seconds"]
    assert len(cuts) == 3
    # Cuts should track the true zone boundaries (~120, ~300, ~520) within tolerance
    assert 60 <= cuts[0] <= 200
    assert 220 <= cuts[1] <= 380
    assert 440 <= cuts[2] <= 620
    # Verify write_range and read buffer header emitted
    assert "write_range" in res["shards"][0]
    p2_sub = Path(res["shards"][1]["subtitles_path"]).read_text(encoding="utf-8")
    assert "Write range:" in p2_sub


def test_plan_recheck_ffd_packing_and_adjustable_neighbors(tmp_path: Path) -> None:
    # Build a script with 10 separated mismatches + adjacent OST=0 surplus neighbor + OST=1 neighbor
    items = []
    cid = 1
    mismatch_ids = []
    for k in range(10):
        base = 40 + k * 90  # well separated (>20s merge_gap) so 10 distinct windows
        # Target mismatched short clip (2.0s -> triggers 0.5s interval + tight 8s pad!)
        items.append({
            "_id": cid, "video_id": 1, "video_name": "ep.mp4",
            "timestamp": f"00:{base // 60:02d}:{base % 60:02d},000-00:{(base + 2) // 60:02d}:{(base + 2) % 60:02d},000",
            "picture": f"错位镜头{k}", "narration": "短短十个字测试画面。", "OST": 0,
        })
        mismatch_ids.append(cid)
        cid += 1
        # Immediate adjacent OST=0 neighbor with huge surplus slack (5.0s for 12 chars) -> adjustable_neighbors!
        nb_s = base + 2
        nb_e = base + 7
        items.append({
            "_id": cid, "video_id": 1, "video_name": "ep.mp4",
            "timestamp": f"00:{nb_s // 60:02d}:{nb_s % 60:02d},000-00:{nb_e // 60:02d}:{nb_e % 60:02d},000",
            "picture": f"富余邻居{k}", "narration": "相邻解说只有十二个字。", "OST": 0,
        })
        cid += 1
        # Nearby OST=1 neighbor inside tightened [32, 50] window -> must remain locked only (never adjustable)!
        ost_s = base + 7
        ost_e = base + 10
        items.append({
            "_id": cid, "video_id": 1, "video_name": "ep.mp4",
            "timestamp": f"00:{ost_s // 60:02d}:{ost_s % 60:02d},000-00:{ost_e // 60:02d}:{ost_e % 60:02d},000",
            "picture": f"原声对白{k}", "narration": f"播放原片+{cid}", "OST": 1,
        })
        cid += 1

    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "recheck_out"
    code, res = _run_cli(
        "plan-recheck",
        "--script", str(script_p),
        "--video", str(tmp_path / "nonexistent_ok_for_plan.mp4"),
        "--clip-ids", ",".join(str(i) for i in mismatch_ids),
        "--max-sheets-per-shard", "8",
        "--max-workers", "4",
        "--output-dir", str(out_dir),
        "--verbose",
        cwd=tmp_path,
    )
    assert code == 0
    assert res["window_count"] == 10
    # v2.6.0 LPT wave-packing keeps every shard <= max_sheets_per_shard (8) and waves <= 4 instead of 10!
    assert res["shard_count"] <= 5
    assert all(sh["sheet_count"] <= 8 for sh in res["shards"])
    assert all(len(sh["clip_ids"]) <= 5 for sh in res["shards"])
    assert all(len(wave) <= 4 for wave in res["recommended_waves"])
    # Verify high-density 0.5s window auto-tightened pad to 8.0s (40-8=32 .. 42+8=50)
    w0 = res["windows"][0]
    assert w0["interval"] == 0.5
    assert w0["start"] == 32.0 and w0["end"] == 50.0
    # Verify adjustable_neighbors vs locked_neighbors classification in window_context.json
    w0_ctx = json.loads(Path(w0["window_context"]).read_text(encoding="utf-8"))
    adj_ids = [n["_id"] for n in w0_ctx["adjustable_neighbors"]]
    lock_ids = [n["_id"] for n in w0_ctx["locked_neighbors"]]
    assert 2 in adj_ids
    assert 3 in lock_ids and 3 not in adj_ids

