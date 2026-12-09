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

SCRIPTS_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPTS_DIR.parents[2]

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
        if file_path.name in {"mimo_tts.env", "test_plugin_cli.py"} or ".venv" in file_path.parts or "__pycache__" in file_path.parts:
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
    assert profile["engines"]["mimo_tts"]["api_key"] == "sk-mimo-unit-test-123456"

    redacted = voice_profile.redact_profile(profile)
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
        cwd=tmp_path,
    )
    assert code_warn == 0 and val_warn["valid"] is True
    assert val_warn["narration_copy_audit"]["exact_match"] is False
    assert val_warn["narration_copy_audit"]["warning"]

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
        "--strict-copy",
        "--output",
        str(strict_out),
        cwd=tmp_path,
    )
    assert code_strict == 0 and val_strict["valid"] is False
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
    assert Path(res_p["verify_frames"]["sheets"][0]["sheet_path"]).exists()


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
