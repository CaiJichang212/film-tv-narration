#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Comprehensive unit & integration tests for Batch 10 (v2.13.0 Audit Fixes):
1. voice_profile: no env key persistence into TOML, numeric/hex token preservation,
   recursive redaction (nested/non-str/URL), atomic 0600 TOML save, TOMLDecodeError fallback,
   voice_rate bounds (0.25..4.0), os.environ > .env precedence.
2. tts_engine: build_atempo_filter_chain rejects 0/-1/nan/inf, Azure SSML escaping (&<>),
   mocked protocol tests for soulvoice, indextts/voxcpm/omnivoice, qwen3_tts (post-atempo),
   doubaotts (pitch + permanent fast-fail), compute_tts_cache_key with extra_options.
3. subtitle_engine & media_engine: ASS \\fsp2 preserved while {\\p1}...{\\p0} stripped,
   UTF-32 BOM + CP1252 no-mojibake, WebVTT short MM:SS.mmm + <00:00:12.500>,
   native .ass piecewise calibration + --from-backup, pair_subtitles_to_videos wired into
   discover_video_subtitle_pairs, _build_balanced_enable_expr with 150 intervals,
   480p boxblur chroma clamp, _escape_ffmpeg_filter_path with single quotes (Marvel's Loki),
   _format_hms(59.996) == "00:01:00.00", OST=1 apad + sync_audit timeline check.
4. film_narration_cli & jianying_exporter: plan-recheck solvable_sec (no false ±90s explosion),
   no 1-clip bisection duplication, RECHECK_MISSING_VIDEO, apply-patches --auto-nudge-overlaps
   chronological + min_dur + id_remap, export_jianying_from_manifest inheriting 9:16/2160p
   and unscaled TTS duration.
"""

from __future__ import annotations

import base64
import json
import math
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import film_narration_cli as cli_mod  # noqa: E402
import jianying_exporter as jy_mod  # noqa: E402
import media_engine as media_mod  # noqa: E402
import subtitle_engine as sub_mod  # noqa: E402
import tts_engine as tts_mod  # noqa: E402
import voice_profile as vp_mod  # noqa: E402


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
# 1. voice_profile tests
# =============================================================================

def test_v213_voice_profile_no_env_key_persistence_and_atomic_0600(tmp_path: Path):
    mimo_env = tmp_path / "mimo_tts.env"
    mimo_env.write_text(
        'export MIMO_SPEECH_API_KEY="sk-never-persist-this-secret-999"\n'
        'export MIMO_TTS_VOICE="冰糖"\n',
        encoding="utf-8",
    )
    prof_path = tmp_path / "voice_config.toml"
    prof = vp_mod.load_voice_profile(prof_path, mimo_env_path=mimo_env)
    assert prof["engines"] == {}

    vp_mod.save_voice_profile(prof, profile_path=prof_path)
    assert prof_path.exists()
    raw_toml = prof_path.read_text(encoding="utf-8")
    assert "sk-never-persist-this-secret-999" not in raw_toml

    # Verify atomic 0600 permissions on POSIX
    if os.name == "posix":
        mode = stat.S_IMODE(prof_path.stat().st_mode)
        assert mode == 0o600, f"Expected 0o600 permissions, got {oct(mode)}"

    # Dynamic resolution still gets the secret from mimo_env
    eff_engine, eff_voice, _, _, _, eff_opts = vp_mod.resolve_effective_voice(prof, mimo_env_path=mimo_env)
    assert eff_engine == "mimo_tts"
    assert eff_voice == "冰糖"
    assert eff_opts["api_key"] == "sk-never-persist-this-secret-999"


def test_v213_voice_profile_numeric_hex_token_preservation():
    assert vp_mod.parse_typed_value("012345") == "012345"
    assert isinstance(vp_mod.parse_typed_value("012345"), str)
    assert vp_mod.parse_typed_value("48291e30") == "48291e30"
    assert vp_mod.parse_typed_value("12345e999") == "12345e999"
    assert vp_mod.parse_typed_value("nan") == "nan"
    assert vp_mod.parse_typed_value("inf") == "inf"
    assert vp_mod.parse_typed_value("12345", key="api_key") == "12345"
    assert vp_mod.parse_typed_value("42") == 42
    assert vp_mod.parse_typed_value("1.25") == pytest.approx(1.25)
    assert vp_mod.parse_typed_value("true") is True


def test_v213_voice_profile_recursive_redaction():
    payload = {
        "active": {"tts_engine": "mimo_tts"},
        "engines": {
            "custom": {
                "api_key": "short1234",
                "nested": {
                    "access_token": 9876543210,
                    "proxy_url": "https://user:superpass@example.com/v1?token=abc1234567890xyz&foo=bar",
                },
                "items": [{"client_secret": "sk-very-long-secret-token-abcdef"}],
            }
        },
    }
    redacted = vp_mod.redact_profile(payload)
    dumped = json.dumps(redacted, ensure_ascii=False)
    assert "short1234" not in dumped
    assert "9876543210" not in dumped
    assert "superpass" not in dumped
    assert "abc1234567890xyz" not in dumped
    assert "sk-very-long-secret-token-abcdef" not in dumped
    assert redacted["engines"]["custom"]["api_key"] == "***"
    assert "foo=bar" in redacted["engines"]["custom"]["nested"]["proxy_url"]


def test_v213_voice_profile_corrupt_toml_fallback_and_rate_bounds_and_env_precedence(tmp_path: Path, monkeypatch, capsys):
    # 1. Corrupt TOML -> graceful fallback + stderr [WARN]
    bad_toml = tmp_path / "bad_voice.toml"
    bad_toml.write_text("[active\nnot valid toml ===\n", encoding="utf-8")
    monkeypatch.setattr(vp_mod, "PLUGIN_MIMO_ENV_PATH", tmp_path / "missing1.env")
    monkeypatch.setattr(vp_mod, "LEGACY_MIMO_ENV_PATH", tmp_path / "missing2.env")
    monkeypatch.delenv("MIMO_ENV_FILE", raising=False)
    monkeypatch.delenv("MIMO_TTS_API_KEY", raising=False)
    monkeypatch.delenv("MIMO_SPEECH_API_KEY", raising=False)

    prof = vp_mod.load_voice_profile(bad_toml)
    assert prof["active"]["tts_engine"] == "edge_tts"
    err_txt = capsys.readouterr().err
    assert "[WARN]" in err_txt

    # 2. voice_rate bounds (0.25..4.0)
    assert vp_mod.validate_voice_rate(0.25) == pytest.approx(0.25)
    assert vp_mod.validate_voice_rate(4.0) == pytest.approx(4.0)
    for bad_rate in (0.0, -1.0, 0.2, 4.5, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            vp_mod.validate_voice_rate(bad_rate)

    # 3. os.environ > .env precedence
    env_file = tmp_path / "mimo.env"
    env_file.write_text(
        'export MIMO_SPEECH_API_KEY="sk-from-dotenv"\n'
        'export MIMO_TTS_VOICE="dotenv_voice"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("MIMO_SPEECH_API_KEY", "sk-from-os-environ")
    monkeypatch.setenv("MIMO_TTS_VOICE", "env_voice")
    loaded_env = vp_mod.load_mimo_speech_from_env(env_path=env_file)
    assert loaded_env["tts_options"]["api_key"] == "sk-from-os-environ"
    assert loaded_env["voice_name"] == "env_voice"


# =============================================================================
# 2. tts_engine tests
# =============================================================================

def test_v213_tts_atempo_validation_and_azure_ssml_escaping(tmp_path: Path):
    for bad in (0.0, -1.0, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            tts_mod.build_atempo_filter_chain(bad)
    assert "atempo=1.2" in tts_mod.build_atempo_filter_chain(1.2)
    assert tts_mod.build_atempo_filter_chain(2.5).count("atempo=") >= 2

    # Azure SSML escaping (& < > in text)
    captured = {}

    class _Resp:
        content = b"FAKE_AZURE_MP3"
        status_code = 200

        def raise_for_status(self):
            return None

    def _fake_post(url, headers=None, data=None, timeout=None):
        captured["url"] = url
        captured["data"] = data.decode("utf-8") if isinstance(data, bytes) else str(data)
        return _Resp()

    out = tmp_path / "azure.mp3"
    with patch.object(tts_mod, "_http_post", side_effect=_fake_post):
        tts_mod.synthesize_tts(
            text="A & B < C > D",
            engine_id="azure_speech",
            voice_name="zh-CN-YunxiNeural",
            output_file=out,
            options={"speech_key": "az-key", "speech_region": "eastus"},
        )
    assert out.read_bytes() == b"FAKE_AZURE_MP3"
    assert "A &amp; B &lt; C &gt; D" in captured["data"]


def test_v213_tts_mocked_protocols_soulvoice_local_qwen3_doubao_and_cache_key(tmp_path: Path):
    # 1. soulvoice: Authorization Bearer header, no api_key in JSON body, strips soulvoice: prefix
    sv_cap = {}

    class _BinResp:
        content = b"FAKE_SOULVOICE_WAV"
        status_code = 200
        headers = {"Content-Type": "audio/wav"}

        def raise_for_status(self):
            return None

    def _fake_sv(url, headers=None, json=None, timeout=None):
        sv_cap["url"] = url
        sv_cap["headers"] = headers or {}
        sv_cap["json"] = json or {}
        return _BinResp()

    out_sv = tmp_path / "sv.wav"
    with patch.object(tts_mod, "_http_post", side_effect=_fake_sv):
        tts_mod.synthesize_tts(
            text="测试 SoulVoice 合成。",
            engine_id="soulvoice",
            voice_name="soulvoice:narrator_01",
            output_file=out_sv,
            options={"api_key": "sv-secret-key", "api_url": "https://soul.example.com/v1/tts", "timeout": 30, "retries": 1},
        )
    assert out_sv.read_bytes() == b"FAKE_SOULVOICE_WAV"
    assert sv_cap["headers"].get("Authorization") == "Bearer sv-secret-key"
    assert "api_key" not in sv_cap["json"]
    assert "timeout" not in sv_cap["json"]
    assert sv_cap["json"].get("voice") == "narrator_01"

    # 2. voxcpm / indextts / omnivoice local HTTP TTS: appends /tts on empty-path voxcpm URL & strips prefix
    vox_cap = {}

    def _fake_vox(url, headers=None, json=None, timeout=None):
        vox_cap["url"] = url
        vox_cap["json"] = json or {}
        return _BinResp()

    out_vox = tmp_path / "vox.wav"
    with patch.object(tts_mod, "_http_post", side_effect=_fake_vox):
        tts_mod.synthesize_tts(
            text="测试本地语音。",
            engine_id="voxcpm_05b",
            voice_name="voxcpm_05b:speaker_a",
            output_file=out_vox,
            options={"api_url": "http://127.0.0.1:8899", "api_key": "local-key", "retries": 1},
        )
    assert vox_cap["url"].endswith("/tts")
    assert "api_key" not in vox_cap["json"]
    assert vox_cap["json"].get("voice") == "speaker_a"

    # 3. qwen3_tts uses post-atempo
    assert tts_mod.engine_uses_post_atempo("qwen3_tts") is True

    # 4. doubaotts forwards pitch & fast-fails permanent error without retrying
    doubao_calls = []

    class _DoubaoErrResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"code": 3001, "message": "invalid auth token"}

    def _fake_doubao(url, headers=None, json=None, timeout=None):
        doubao_calls.append(json)
        return _DoubaoErrResp()

    with patch.object(tts_mod, "_http_post", side_effect=_fake_doubao):
        with pytest.raises(RuntimeError):
            tts_mod.synthesize_tts(
                text="豆包测试。",
                engine_id="doubaotts",
                voice_name="BV001_streaming",
                output_file=tmp_path / "db.mp3",
                pitch=1.15,
                options={"appid": "123", "token": "tok", "cluster": "volcano_tts", "retries": 3},
            )
    assert len(doubao_calls) == 1, f"Permanent doubaotts error should fast-fail without retries, got {len(doubao_calls)} calls"
    assert doubao_calls[0]["audio"]["pitch_ratio"] == pytest.approx(1.15)

    # 5. compute_tts_cache_key with extra_options & reference_audio
    k_base = tts_mod.compute_tts_cache_key("mimo_tts", "冰糖", 1.2, 1.0, "你好")
    k_same = tts_mod.compute_tts_cache_key("mimo_tts", "冰糖", 1.2, 1.0, "你好", extra_options={"api_key": "sk-123"})
    k_diff = tts_mod.compute_tts_cache_key("mimo_tts", "冰糖", 1.2, 1.0, "你好", extra_options={"style_instruction": "悬疑"})
    assert k_base == k_same
    assert k_base != k_diff

    ref_a = tmp_path / "ref.wav"
    ref_a.write_bytes(b"RIFF0000")
    k_ref1 = tts_mod.compute_tts_cache_key("indextts", "clone", 1.0, 1.0, "你好", extra_options={"reference_audio": str(ref_a)})
    ref_a.write_bytes(b"RIFF000011112222")
    k_ref2 = tts_mod.compute_tts_cache_key("indextts", "clone", 1.0, 1.0, "你好", extra_options={"reference_audio": str(ref_a)})
    assert k_ref1 != k_ref2


# =============================================================================
# 3. subtitle_engine & media_engine tests
# =============================================================================

def test_v213_subtitle_ass_drawing_utf32_cp1252_webvtt_and_pairing(tmp_path: Path):
    # 1. ASS \fsp2 preserved while {\p1}...{\p0} stripped, and multi-layer duplicate deduped
    ass_text = (
        "[Script Info]\nTitle: Test\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,{\\fsp2}正常字幕{\\p1}m 0 0 l 100 0 100 100{\\p0}\n"
        "Dialogue: 1,0:00:01.00,0:00:03.00,Default,,0,0,0,,{\\fsp2}正常字幕\n"
    )
    srt_out = sub_mod.ass_to_srt_text(ass_text)
    assert "正常字幕" in srt_out
    assert "m 0 0 l 100" not in srt_out
    assert srt_out.count("正常字幕") == 1, f"Duplicate multi-layer cue should be deduplicated: {srt_out}"

    # 2. UTF-32 BOM + CP1252 no-mojibake
    u32_le = tmp_path / "u32_le.srt"
    u32_le.write_bytes("1\n00:00:01,000 --> 00:00:02,000\n你好世界\n".encode("utf-32"))
    assert sub_mod.detect_subtitle_encoding(u32_le).lower().startswith("utf-32")
    assert "你好世界" in sub_mod.read_subtitle_text(u32_le)

    cp1252_p = tmp_path / "cp1252.srt"
    cp1252_p.write_bytes("1\n00:00:01,000 --> 00:00:02,000\nCafé — smart quote’s\n".encode("cp1252"))
    cp_txt = sub_mod.read_subtitle_text(cp1252_p)
    assert "Café" in cp_txt

    # 3. WebVTT short MM:SS.mmm + inline <00:00:12.500>
    vtt_raw = (
        "WEBVTT\n\n"
        "01:12.500 --> 01:15.200\n"
        "Hello <00:01:13.000><c>world</c> <01:14.000>again\n"
    )
    assert sub_mod.timestamp_to_ms("01:12.500") == 72500
    assert sub_mod.strip_subtitle_markup("Hello <00:01:13.000><c>world</c> <01:14.000>again") == "Hello world again"
    vtt_p = tmp_path / "ep01.vtt"
    vtt_p.write_text(vtt_raw, encoding="utf-8")
    comb_vtt = sub_mod.combine_subtitles([str(vtt_p)], ["ep01.mp4"])
    assert "Hello world again" in comb_vtt

    # 4. pair_subtitles_to_videos wired into discover_video_subtitle_pairs (including .vtt)
    pair_dir = tmp_path / "pair_test"
    pair_dir.mkdir()
    v1 = pair_dir / "Show.S01E01.1080p.mp4"
    s1 = pair_dir / "Show.S01E01.chs.vtt"
    v1.write_bytes(b"")
    s1.write_text(vtt_raw, encoding="utf-8")
    pairs = media_mod.discover_video_subtitle_pairs(pair_dir)
    assert len(pairs) == 1
    assert pairs[0][0].name == v1.name and pairs[0][1].name == s1.name


def test_v213_native_ass_piecewise_calibration_and_from_backup(tmp_path: Path, monkeypatch):
    ass_p = tmp_path / "ep01.ass"
    ass_p.write_text(
        "[Script Info]\nTitle: Ep01\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:20.00,0:00:24.00,Default,,0,0,0,,前段台词\n"
        "Dialogue: 0,0:05:00.00,0:05:04.00,Default,,0,0,0,,后段台词\n",
        encoding="utf-8",
    )
    vid_p = tmp_path / "ep01.mp4"
    vid_p.write_bytes(b"")
    out_ass = tmp_path / "ep01_cal.ass"

    rep = media_mod.calibrate_subtitles_piecewise(
        str(ass_p),
        str(vid_p),
        output_path=str(out_ass),
        window_reports=[
            {"start_sec": 0.0, "end_sec": 180.0, "residual_shift_sec": 1.0, "confidence": 0.85, "confident": True},
            {"start_sec": 180.0, "end_sec": 400.0, "residual_shift_sec": -4.0, "confidence": 0.85, "confident": True},
        ],
    )
    assert out_ass.exists()
    out_txt = out_ass.read_text(encoding="utf-8")
    assert "[Events]" in out_txt and "Dialogue:" in out_txt
    assert "0:00:21.00,0:00:25.00" in out_txt
    assert "0:04:56.00,0:05:00.00" in out_txt
    assert rep.get("status") == "ok" or rep.get("segments")

    # Verify calibrate-subtitles --from-backup resolves backup before auditing
    bak_dir = tmp_path / "cal_work"
    bak_dir.mkdir()
    live_srt = bak_dir / "ep01.srt"
    live_srt.write_text("1\n00:00:50,000 --> 00:00:52,000\nshifted\n", encoding="utf-8")
    backup_dir = bak_dir / "subtitle_backups"
    backup_dir.mkdir()
    bak_srt = backup_dir / "ep01.srt"
    bak_srt.write_text("1\n00:00:10,000 --> 00:00:12,000\noriginal\n", encoding="utf-8")
    seen_audit_subs = []

    def _fake_audit_batch(pairs, **kwargs):
        seen_audit_subs.extend(str(s) for _, s in pairs)
        return {
            "status": "ok",
            "total": 1,
            "needs_calibration_count": 1,
            "items": [
                {
                    "video": str(vid_p),
                    "subtitles": str(pairs[0][1]),
                    "status": "ok",
                    "needs_calibration": True,
                    "auto_align_safe": True,
                    "recommended_offset_seconds": 2.0,
                    "recommended_scale": 1.0,
                    "windows": [],
                }
            ],
        }

    monkeypatch.setattr(cli_mod, "audit_subtitle_sync_batch", _fake_audit_batch)
    import io, contextlib
    ns = cli_mod.build_parser().parse_args([
        "calibrate-subtitles",
        "--videos", str(vid_p),
        "--subtitles", str(live_srt),
        "--backup-dir", str(backup_dir),
        "--from-backup",
        "--auto",
        "--compact",
    ])
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cli_mod.cmd_calibrate_subtitles(ns)
    assert seen_audit_subs and Path(seen_audit_subs[0]).parent == backup_dir
    assert "00:00:12,000 --> 00:00:14,000" in live_srt.read_text(encoding="utf-8")


def test_v213_media_engine_filter_helpers_and_format_hms():
    # 1. _build_balanced_enable_expr with 150 intervals
    terms = [f"between(t,{i * 2:.2f},{i * 2 + 1:.2f})" for i in range(150)]
    expr = media_mod._build_balanced_enable_expr(terms)
    assert "between(t,0.00,1.00)" in expr
    assert "between(t,298.00,299.00)" in expr
    # Balanced binary tree depth for 150 leaves is ceil(log2(150)) == 8 -> max paren nesting <= 12
    depth = max_depth = 0
    for ch in expr:
        if ch == "(":
            depth += 1
            max_depth = max(max_depth, depth)
        elif ch == ")":
            depth -= 1
    assert max_depth <= 12, f"Unbalanced enable expr nesting depth={max_depth}"

    # 2. 480p boxblur chroma clamp (yuv420p-safe)
    flt = media_mod._build_boxblur_filter(mw=854, mh=48, luma_r=20)
    assert "boxblur=" in flt
    # For mh=48 in yuv420p, chroma height is 24 -> max chroma radius <= 11
    parts = flt.split("boxblur=")[1].split(":")
    chroma_r = int(parts[2])
    assert chroma_r <= 11, f"Chroma radius {chroma_r} exceeds yuv420p safe limit for mh=48"

    # 3. _escape_ffmpeg_filter_path with single quotes
    escaped = media_mod._escape_ffmpeg_filter_path("/tmp/Marvel's Loki/sub.ass")
    assert "'\\''" in escaped

    # 4. _format_hms(59.996) rollover
    assert media_mod._format_hms(59.996) == "00:01:00.00"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")
def test_v213_ost1_apad_and_sync_audit_timeline_check(tmp_path: Path):
    # Create a 6s video whose audio stream is only 2s (shorter than video!) so OST=1 needs apad
    src_v = tmp_path / "short_audio.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-v", "error",
            "-f", "lavfi", "-i", "color=c=navy:s=320x180:r=25:d=6",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            str(src_v),
        ],
        capture_output=True,
        check=True,
    )
    script_items = [
        {
            "_id": 1,
            "video_id": 1,
            "video_name": src_v.name,
            "timestamp": "00:00:00,000-00:00:04,000",
            "picture": "ost1 short audio",
            "narration": "播放原片+1",
            "OST": 1,
        }
    ]
    out_mp4 = tmp_path / "rendered_ost1.mp4"
    res = media_mod.render_narration_video(
        script_items=script_items,
        video_paths=[str(src_v)],
        output_video_path=str(out_mp4),
        work_dir=str(tmp_path / "render_work"),
        tts_synthesizer=lambda *a, **kw: None,
        aspect="16:9",
        quality="480p",
        subtitle_enabled=False,
    )
    assert out_mp4.exists()
    meta = media_mod.probe_video(str(out_mp4))
    assert 3.7 <= float(meta["duration_seconds"]) <= 4.3
    audit = res.get("sync_audit") or {}
    assert audit.get("passed") is True
    assert "expected_duration_seconds" in audit
    assert "timeline_delta_seconds" in audit


# =============================================================================
# 4. film_narration_cli & jianying_exporter tests
# =============================================================================

def test_v213_plan_recheck_no_1clip_bisection_and_missing_video(tmp_path: Path):
    # 1. _pack_windows_lpt must NEVER duplicate/bisect a 1-clip window even if sheet_count > max_sheets
    single_big = {
        "name": "win_single",
        "start_sec": 100.0,
        "end_sec": 220.0,
        "interval": 1.0,
        "clip_ids": [42],
        "sheet_count": 10,
    }
    shards = cli_mod._pack_windows_lpt([single_big], max_sheets=6, max_workers=4, max_clips=4)
    all_wins = [w for sh in shards for w in sh]
    assert len(all_wins) == 1
    assert all_wins[0]["clip_ids"] == [42]

    # 2. RECHECK_MISSING_VIDEO error when clip references video_id not in --videos
    script_p = tmp_path / "s.json"
    script_p.write_text(
        json.dumps([
            {"_id": 1, "video_id": 3, "video_name": "ep03.mp4", "timestamp": "00:00:10,000-00:00:15,000", "picture": "a", "narration": "第三集。", "OST": 0},
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    rc, res = _run_cli(
        "plan-recheck",
        "--script", str(script_p),
        "--clip-ids", "1",
        "--videos", str(tmp_path / "ep01.mp4"), str(tmp_path / "ep02.mp4"),
        "--output-dir", str(tmp_path / "out"),
        "--compact",
        cwd=tmp_path,
    )
    assert rc != 0 and res.get("status") == "error"
    assert "RECHECK_MISSING_VIDEO" in json.dumps(res, ensure_ascii=False)


def test_v213_apply_patches_auto_nudge_chronological_min_dur_and_id_remap(tmp_path: Path):
    # Unordered clips on same video + delete clip 1 -> triggers id_remap & chronological overlap nudge
    # Clip 3 is OST=1 (locked), so extending it to 00:00:21,000 forces --auto-nudge-overlaps to nudge neighbor Clip 2!
    script_items = [
        {"_id": 1, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:02,000-00:00:05,000", "picture": "del", "narration": "待删片段。", "OST": 0},
        {"_id": 2, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:20,000-00:00:26,000", "picture": "b", "narration": "第二句旁白。", "OST": 0},
        {"_id": 3, "video_id": 1, "video_name": "ep01.mp4", "timestamp": "00:00:10,000-00:00:15,000", "picture": "a", "narration": "播放原片+1", "OST": 1},
    ]
    script_p = tmp_path / "script.json"
    script_p.write_text(json.dumps(script_items, ensure_ascii=False), encoding="utf-8")

    # Delete clip 1 and extend clip 3 to 00:00:21,000 (1s overlap with clip 2 starting at 00:00:20,000)
    patch_p = tmp_path / "patch.json"
    patch_p.write_text(
        json.dumps([
            {"_id": 1, "delete": True},
            {"_id": 3, "timestamp": "00:00:10,000-00:00:21,000"},
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    out_p = tmp_path / "patched.json"
    rc, res = _run_cli(
        "apply-patches",
        "--script", str(script_p),
        "--patches", str(patch_p),
        "--output", str(out_p),
        "--auto-nudge-overlaps", "1.5",
        cwd=tmp_path,
    )
    assert rc == 0, res
    assert out_p.exists()
    patched = json.loads(out_p.read_text(encoding="utf-8"))
    assert len(patched) == 2
    assert [c["_id"] for c in patched] == [1, 2]
    assert len(res.get("nudged_overlaps") or []) >= 1
    assert set(res.get("modified_clip_ids") or []) >= {1, 2}
    assert res.get("id_remap_path") and Path(res["id_remap_path"]).exists()

    # Verify chronological overlap was resolved cleanly and min_dur preserved
    by_start = sorted(
        [(sub_mod.parse_script_timestamp_range(c["timestamp"])[0], sub_mod.parse_script_timestamp_range(c["timestamp"])[1]) for c in patched]
    )
    assert by_start[0][1] <= by_start[1][0], f"Chronological overlap not nudged: {by_start}"
    assert (by_start[1][1] - by_start[1][0]) >= 3000


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required")
def test_v213_export_jianying_from_manifest_inherits_9_16_2160p_and_unscaled_tts(tmp_path: Path):
    clip_v = tmp_path / "clip_001.mp4"
    tts_a = tmp_path / "tts_001.mp3"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=blue:s=180x320:d=3:r=25", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip_v)],
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3.6", "-c:a", "libmp3lame", str(tts_a)],
        capture_output=True,
        check=True,
    )
    manifest_p = tmp_path / "render_manifest.json"
    manifest_p.write_text(
        json.dumps(
            {
                "render_options": {
                    "aspect": "9:16",
                    "quality": "2160p",
                    "voice_rate": 1.2,
                    "tts_raw_unscaled": True,
                },
                "clips": [
                    {
                        "_id": 1,
                        "ost": 0,
                        "narration": "竖屏超清测试旁白。",
                        "start_ms": 0,
                        "duration_ms": 3000,
                        "clean_clip_path": str(clip_v),
                        "tts_path": str(tts_a),
                        "tts_raw_unscaled": True,
                        "raw_tts_dur_ms": 3600,
                        "voice_rate": 1.2,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    draft_root = tmp_path / "jy_drafts"
    draft_root.mkdir()
    res = jy_mod.export_jianying_from_manifest(
        manifest_path=str(manifest_p),
        draft_root_dir=str(draft_root),
        draft_name="v213_portrait_4k",
    )
    draft_dir = Path(res.get("draft_dir") or res.get("draft_path"))
    content = json.loads((draft_dir / "draft_content.json").read_text(encoding="utf-8"))
    canvas = content.get("canvas_config") or {}
    assert canvas.get("width") == 2160 and canvas.get("height") == 3840, f"Expected 9:16 2160p canvas, got {canvas}"
    assert res.get("atempo_synthesized_count", 0) >= 1
    audio_mat = content["materials"]["audios"][0]
    paced_ms = jy_mod._probe_audio_duration_ms(Path(audio_mat["path"]))
    assert 2700 <= paced_ms <= 3300, f"Expected ~3000ms paced audio without truncation, got {paced_ms}ms"
