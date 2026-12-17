#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Voice configuration, TTS preview, Stage 5 rendering (with VF preflight gate), Jianying export, and Stage 5 QA."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import emit_json, extract_script_items, make_emitter, split_path_list_safe
from .recheck import _extract_mismatched_ids_from_report
from .state import _safe_merge_series_profile


def cmd_voice_config_show(args: argparse.Namespace) -> None:
    """Single-source delegation to `narration_core.voice_reader.cmd_voice_config_show`."""
    from narration_core.voice_reader import cmd_voice_config_show as _core

    _core(args, make_emitter(args))


def cmd_voice_config(args: argparse.Namespace) -> None:
    from voice_profile import (
        DEFAULT_PROFILE_PATH,
        SUPPORTED_TTS_ENGINES,
        import_from_mimo_env,
        load_voice_profile,
        parse_kv_options,
        redact_profile,
        save_voice_profile,
        update_voice_profile,
    )

    compact = bool(getattr(args, "compact", True))
    profile_path = Path(args.profile).expanduser().resolve() if args.profile else DEFAULT_PROFILE_PATH

    if args.voice_action == "show":
        profile = load_voice_profile(profile_path)
        emit_json(
            {
                "status": "ok",
                "profile_path": str(profile_path),
                "exists": profile_path.exists() if str(profile_path) else False,
                "profile": redact_profile(profile),
            },
            compact=compact,
        )
        return

    if args.voice_action == "list-engines":
        engines_summary = {
            eid: {
                "display_name": spec["display_name"],
                "deployment": spec["deployment"],
                "default_voice": spec["default_voice"],
                "option_keys": list(spec["options"].keys()),
            }
            for eid, spec in SUPPORTED_TTS_ENGINES.items()
        }
        emit_json({"status": "ok", "engines": engines_summary}, compact=compact)
        return

    if args.voice_action == "import-from-mimo-env":
        source_env = Path(args.source_env).expanduser().resolve() if args.source_env else None
        profile = import_from_mimo_env(source_env)
        saved_path = save_voice_profile(profile, profile_path)
        emit_json(
            {"status": "ok", "profile_path": str(saved_path), "profile": redact_profile(profile)},
            compact=compact,
        )
        return

    if args.voice_action == "set":
        profile = load_voice_profile(profile_path)
        eng_hint = str(args.engine or (profile.get("active") or {}).get("tts_engine") or "").strip() or None
        options = parse_kv_options(args.option, engine_id=eng_hint)
        updated = update_voice_profile(
            profile,
            engine=args.engine,
            voice_name=args.voice_name,
            voice_rate=args.rate,
            voice_pitch=args.pitch,
            tts_volume=args.volume,
            options=options,
        )
        saved_path = save_voice_profile(updated, profile_path)
        emit_json(
            {"status": "ok", "profile_path": str(saved_path), "profile": redact_profile(updated)},
            compact=compact,
        )
        return

    emit_json({"status": "error", "message": f"Unknown voice-config action: {args.voice_action}"}, exit_code=1, compact=compact)


def cmd_test_tts(args: argparse.Namespace) -> None:
    from tts_engine import synthesize_tts
    from voice_profile import DEFAULT_PROFILE_PATH, load_voice_profile, parse_kv_options, resolve_effective_voice

    compact = bool(getattr(args, "compact", True))
    profile_path = Path(args.profile).expanduser().resolve() if args.profile else DEFAULT_PROFILE_PATH
    profile = load_voice_profile(profile_path)
    eng_hint = str(args.tts_engine or (profile.get("active") or {}).get("tts_engine") or "").strip() or None
    override_opts = parse_kv_options(args.option, engine_id=eng_hint)
    engine_id, voice_name, rate, pitch, _vol, merged_opts = resolve_effective_voice(
        profile,
        override_engine=args.tts_engine,
        override_voice_name=args.voice_name,
        override_rate=args.voice_rate,
        override_pitch=args.voice_pitch,
        override_options=override_opts,
    )
    out_path = synthesize_tts(
        text=args.text,
        engine_id=engine_id,
        voice_name=voice_name,
        output_file=args.output,
        options=merged_opts,
        rate=rate,
        pitch=pitch,
    )
    emit_json(
        {
            "status": "ok",
            "tts_engine": engine_id,
            "voice_name": voice_name,
            "output": str(out_path),
            "size_bytes": out_path.stat().st_size,
        },
        compact=compact,
    )


def _locate_vf_report(args: argparse.Namespace, script_path: Path, work_dir: Path) -> Optional[Path]:
    explicit_vf = getattr(args, "visual_verification", "") or ""
    if explicit_vf:
        cand = Path(explicit_vf).expanduser().resolve()
        return cand if cand.exists() else None
    for cand in (
        script_path.parent / "visual_verification.md",
        work_dir / "visual_verification.md",
        work_dir.parent / "visual_verification.md",
    ):
        if cand.exists():
            return cand
    return None


def _check_script_validation_preflight(
    args: argparse.Namespace,
    script_path: Path,
    script_items: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Mandatory pre-render script validation gate (pure-stdlib, no media probing)."""
    if bool(getattr(args, "skip_validate", False)):
        return {"passed": True, "skipped": True, "errors": [], "warnings": []}

    from narration_core.script_validator import validate_script_stdlib

    voice_rate_raw = getattr(args, "voice_rate", None)
    voice_rate = float(voice_rate_raw) if voice_rate_raw is not None else 0.0
    series_profile = str(getattr(args, "series_profile", "") or "").strip()
    res = validate_script_stdlib(
        script_items,
        voice_rate=voice_rate,
        series_profile=series_profile,
        search_dirs=[script_path.parent],
    )
    return {
        "passed": bool(res.get("valid", False)),
        "skipped": False,
        "errors": list(res.get("errors") or []),
        "warnings": list(res.get("warnings") or []),
    }


def _check_vf_preflight_gate(
    args: argparse.Namespace,
    script_path: Path,
    work_dir: Path,
) -> Dict[str, Any]:
    """Stage 4B VF preflight gate: block render if visual_verification.md has mismatches (or is missing when --require-vf)."""
    skip_gate = bool(getattr(args, "skip_vf_gate", False))
    require_vf = bool(getattr(args, "require_vf", False))
    vf_path = _locate_vf_report(args, script_path, work_dir)
    if vf_path is None:
        if require_vf and not skip_gate:
            return {
                "passed": False,
                "code": "VF_REPORT_MISSING",
                "vf_path": "",
                "mismatched_ids": [],
                "message": (
                    "VF_REPORT_MISSING: visual_verification.md not found (--require-vf is set). "
                    "Run `film-narration verify-frames` and assemble `visual_verification.md` before rendering, "
                    "or pass --skip-vf-gate to override."
                ),
            }
        return {"passed": True, "vf_path": "", "mismatched_ids": [], "skipped": skip_gate}

    mismatched_ids = _extract_mismatched_ids_from_report(vf_path)
    if mismatched_ids and not skip_gate:
        return {
            "passed": False,
            "code": "VF_MISMATCH_GATE",
            "vf_path": str(vf_path),
            "mismatched_count": len(mismatched_ids),
            "mismatched_ids": mismatched_ids,
            "message": (
                f"VF_MISMATCH_GATE: {vf_path.name} reports {len(mismatched_ids)} unresolved mismatch(es) "
                f"(IDs: {mismatched_ids[:15]}). Run `film-narration plan-recheck` + `apply-patches` + `verify-frames` "
                "to resolve mismatches before rendering, or pass --skip-vf-gate to override."
            ),
        }
    return {
        "passed": True,
        "vf_path": str(vf_path),
        "mismatched_count": len(mismatched_ids),
        "mismatched_ids": mismatched_ids,
        "skipped": skip_gate,
    }


def _parse_hardcoded_subtitles_from_vf(vf_path: Optional[Path]) -> Optional[bool]:
    from narration_core.script_validator import read_text_auto_encoding
    from narration_core.vf_parser import extract_hardcoded_subtitles

    if not vf_path or not vf_path.exists():
        return None
    try:
        text = read_text_auto_encoding(vf_path)
    except OSError:
        return None
    norm = extract_hardcoded_subtitles(text)
    if norm == "yes":
        return True
    if norm == "no":
        return False
    return None


def _resolve_effective_subtitle_mask(
    args: argparse.Namespace,
    script_path: Path,
    work_dir: Path,
) -> Dict[str, Any]:
    from narration_core.vf_parser import normalize_hardcoded_subtitles

    cli_mask = getattr(args, "subtitle_mask", None)
    vf_path = _locate_vf_report(args, script_path, work_dir)
    hardcoded_detected = _parse_hardcoded_subtitles_from_vf(vf_path)
    hardcoded_source = str(vf_path) if (vf_path and hardcoded_detected is not None) else ""

    if hardcoded_detected is None:
        for vn_cand in (
            script_path.parent / "visual_notes.md",
            work_dir / "visual_notes.md",
            work_dir.parent / "visual_notes.md",
        ):
            if vn_cand.exists():
                vn_det = _parse_hardcoded_subtitles_from_vf(vn_cand)
                if vn_det is not None:
                    hardcoded_detected = vn_det
                    hardcoded_source = str(vn_cand)
                    break

    profile_ropts: Dict[str, Any] = {}
    profile_data: Dict[str, Any] = {}
    sp_arg = getattr(args, "series_profile", "") or getattr(args, "save_series_profile", "") or ""
    if sp_arg:
        sp_p = Path(sp_arg).expanduser().resolve()
        if sp_p.exists():
            try:
                profile_data = json.loads(sp_p.read_text(encoding="utf-8"))
                profile_ropts = dict(profile_data.get("render_options") or {})
            except Exception:
                profile_data = {}
                profile_ropts = {}

    if hardcoded_detected is None and (profile_data or profile_ropts):
        for raw_hc in (
            profile_ropts.get("has_hardcoded_subtitles"),
            profile_ropts.get("hardcoded_subtitles"),
            profile_data.get("has_hardcoded_subtitles"),
            profile_data.get("hardcoded_subtitles"),
        ):
            if isinstance(raw_hc, bool):
                hardcoded_detected = raw_hc
                hardcoded_source = sp_arg
                break
            if isinstance(raw_hc, str):
                norm_hc = normalize_hardcoded_subtitles(raw_hc)
                if norm_hc in ("yes", "no"):
                    hardcoded_detected = norm_hc == "yes"
                    hardcoded_source = sp_arg
                    break

    explicit = cli_mask is not None
    if cli_mask is True:
        effective = True
        reason = "explicit_cli"
    elif cli_mask is False:
        effective = False
        reason = "explicit_no_mask"
    else:
        effective = False
        reason = "default_off"
        if hardcoded_detected is True:
            print(
                "[INFO] Detected hardcoded subtitles in visual_verification.md; subtitle mask remains OFF by default unless user explicitly passes --subtitle-mask.",
                file=sys.stderr,
            )

    cli_mask_y = getattr(args, "subtitle_mask_y", None)
    cli_mask_h = getattr(args, "subtitle_mask_height", None)
    cli_mask_blur = getattr(args, "subtitle_mask_blur", None)
    cli_mask_all = getattr(args, "subtitle_mask_all", None)

    eff_mask_y = (
        float(cli_mask_y)
        if cli_mask_y is not None
        else (float(profile_ropts["subtitle_mask_y"]) if profile_ropts.get("subtitle_mask_y") is not None else None)
    )
    eff_mask_h = (
        float(cli_mask_h)
        if cli_mask_h is not None
        else (float(profile_ropts["subtitle_mask_height"]) if profile_ropts.get("subtitle_mask_height") is not None else None)
    )
    eff_mask_blur = (
        int(cli_mask_blur)
        if cli_mask_blur is not None
        else (int(profile_ropts["subtitle_mask_blur"]) if profile_ropts.get("subtitle_mask_blur") is not None else None)
    )
    eff_mask_all = bool(cli_mask_all) if cli_mask_all is not None else False

    return {
        "enabled": effective,
        "explicit": explicit,
        "auto_enabled": False,
        "inherited_from_profile": False,
        "hardcoded_detected": hardcoded_detected,
        "has_hardcoded_subtitles": bool(hardcoded_detected),
        "hardcoded_source": hardcoded_source,
        "auto_bottom_bar": getattr(args, "auto_bottom_bar", None),
        "vf_path": str(vf_path) if vf_path else "",
        "reason": reason,
        "subtitle_mask_y": eff_mask_y,
        "subtitle_mask_height": eff_mask_h,
        "subtitle_mask_blur": eff_mask_blur,
        "subtitle_mask_all": eff_mask_all,
    }


def _resolve_tts_cache_dir(args: argparse.Namespace, script_path: Path) -> str:
    raw = str(getattr(args, "tts_cache_dir", "auto") or "auto").strip()
    if raw.lower() in {"none", "off", "false", "0"}:
        return ""
    if raw.lower() == "auto":
        sp = str(getattr(args, "series_profile", "") or getattr(args, "save_series_profile", "") or "").strip()
        if sp:
            return str((Path(sp).expanduser().resolve().parent / ".tts_cache").resolve())
        return str((script_path.parent.parent / ".tts_cache").resolve())
    return str(Path(raw).expanduser().resolve())


def _run_render_pipeline(args: argparse.Namespace, *, force_no_subtitles: bool = False) -> Dict[str, Any]:
    from media_engine import inspect_tts_cache_coverage, render_narration_video
    from tts_engine import engine_uses_post_atempo, synthesize_tts
    from voice_profile import DEFAULT_PROFILE_PATH, load_voice_profile, parse_kv_options, resolve_effective_voice

    profile_path = Path(args.profile).expanduser().resolve() if args.profile else DEFAULT_PROFILE_PATH
    profile = load_voice_profile(profile_path)

    series_ropts: Dict[str, Any] = {}
    sp_arg = str(getattr(args, "series_profile", "") or "").strip()
    if sp_arg:
        sp_path = Path(sp_arg).expanduser().resolve()
        if sp_path.exists():
            try:
                sp_data = json.loads(sp_path.read_text(encoding="utf-8"))
                series_ropts = dict(sp_data.get("render_options") or {})
            except Exception as exc:
                print(f"[WARN] Failed to parse series profile {sp_path}: {exc}", file=sys.stderr)

    eff_override_engine = args.tts_engine if args.tts_engine is not None else series_ropts.get("tts_engine")
    eff_override_voice = args.voice_name if args.voice_name is not None else series_ropts.get("voice_name")
    eff_override_rate = args.voice_rate if args.voice_rate is not None else series_ropts.get("voice_rate")
    eff_override_pitch = args.voice_pitch if args.voice_pitch is not None else series_ropts.get("voice_pitch")
    target_engine_hint = str(eff_override_engine or (profile.get("active") or {}).get("tts_engine") or "").strip() or None
    override_opts = parse_kv_options(args.voice_option, engine_id=target_engine_hint)
    engine_id, voice_name, rate, pitch, tts_vol, merged_opts = resolve_effective_voice(
        profile,
        override_engine=eff_override_engine,
        override_voice_name=eff_override_voice,
        override_rate=eff_override_rate,
        override_pitch=eff_override_pitch,
        override_volume=args.tts_volume,
        override_options=override_opts,
    )

    eff_aspect = str(getattr(args, "aspect", None) or series_ropts.get("aspect") or "16:9")
    eff_quality = str(getattr(args, "quality", None) or series_ropts.get("quality") or "1080p")
    cli_no_upscale = getattr(args, "no_upscale", None)
    eff_no_upscale = bool(cli_no_upscale) if cli_no_upscale is not None else bool(series_ropts.get("no_upscale", False))
    cli_auto_bottom_bar = getattr(args, "auto_bottom_bar", None)
    eff_auto_bottom_bar: Optional[bool] = (
        bool(cli_auto_bottom_bar)
        if cli_auto_bottom_bar is not None
        else (bool(series_ropts["auto_bottom_bar"]) if series_ropts.get("auto_bottom_bar") is not None else None)
    )

    script_path = Path(args.script).expanduser().resolve()
    script_items = extract_script_items(json.loads(script_path.read_text(encoding="utf-8")))
    video_paths = [str(Path(v).expanduser().resolve()) for v in split_path_list_safe(args.videos or [])]

    work_dir = (
        Path(args.work_dir).expanduser().resolve()
        if getattr(args, "work_dir", "")
        else (script_path.parent / f"render_{uuid.uuid4().hex[:8]}")
    )
    output_video = (
        Path(args.output).expanduser().resolve()
        if getattr(args, "output", "")
        else (work_dir / "final_narration.mp4")
    )

    val_gate = _check_script_validation_preflight(args, script_path, script_items)
    if not bool(getattr(args, "dry_run", False)) and not val_gate["passed"]:
        emit_json(
            {
                "status": "error",
                "code": "SCRIPT_VALIDATION_FAILED",
                "message": "Pre-render script validation failed; fix errors or pass --skip-validate.",
                "script_validation": val_gate,
            },
            exit_code=1,
            compact=bool(getattr(args, "compact", True)),
        )

    vf_gate = _check_vf_preflight_gate(args, script_path, work_dir)
    if not bool(getattr(args, "dry_run", False)) and not vf_gate.get("passed", True):
        emit_json(
            {"status": "error", **{k: v for k, v in vf_gate.items() if k != "passed"}},
            exit_code=1,
            compact=bool(getattr(args, "compact", True)),
        )

    inline_atempo_rate = rate if (engine_uses_post_atempo(engine_id) and abs(rate - 1.0) > 0.01) else 1.0

    def _tts_fn(text: str, out_file: Path) -> Path:
        return synthesize_tts(
            text=text,
            engine_id=engine_id,
            voice_name=voice_name,
            output_file=out_file,
            options=merged_opts,
            rate=rate,
            pitch=pitch,
            apply_atempo=(inline_atempo_rate == 1.0),
        )

    reuse_tts_map: Dict[str, Path] = {}
    reuse_tts_unscaled = False
    reuse_script_arg = getattr(args, "reuse_tts_script", "")
    reuse_dir_arg = getattr(args, "reuse_tts_dir", "")
    if reuse_script_arg and reuse_dir_arg:
        old_script_path = Path(reuse_script_arg).expanduser().resolve()
        old_tts_dir = Path(reuse_dir_arg).expanduser().resolve()
        old_manifest = old_tts_dir.parent / "render_manifest.json"
        reuse_compatible = True
        if old_manifest.exists():
            try:
                old_mdata = json.loads(old_manifest.read_text(encoding="utf-8"))
                old_ropts = old_mdata.get("render_options") or {}
                reuse_tts_unscaled = bool(old_ropts.get("tts_raw_unscaled", False))
                old_eng = str(old_ropts.get("tts_engine") or "").strip()
                old_voice = str(old_ropts.get("voice_name") or "").strip()
                old_rate = old_ropts.get("voice_rate")
                old_pitch = old_ropts.get("voice_pitch")
                if old_eng and old_eng != engine_id:
                    reuse_compatible = False
                if old_voice and old_voice != voice_name:
                    reuse_compatible = False
                if old_rate is not None and abs(float(old_rate) - float(rate)) > 0.01:
                    reuse_compatible = False
                if old_pitch is not None and abs(float(old_pitch) - float(pitch)) > 0.01:
                    reuse_compatible = False
            except Exception:
                reuse_tts_unscaled = False
        if reuse_compatible and old_script_path.exists() and old_tts_dir.exists():
            old_items = extract_script_items(json.loads(old_script_path.read_text(encoding="utf-8")))
            for old_idx, old_item in enumerate(old_items, start=1):
                if int(old_item.get("OST", 0)) == 0:
                    old_text = str(old_item.get("narration") or "").strip()
                    old_mp3 = old_tts_dir / f"tts_{old_idx:04d}.mp3"
                    if old_text and old_mp3.exists() and old_mp3.stat().st_size > 0:
                        reuse_tts_map[old_text] = old_mp3

    mask_info = _resolve_effective_subtitle_mask(args, script_path, work_dir)
    use_single_pass = not bool(getattr(args, "two_pass", False))
    tts_cache_dir = _resolve_tts_cache_dir(args, script_path)
    tts_cache_identity = {
        "provider": engine_id,
        "voice": voice_name,
        "speed": rate,
        "pitch": pitch,
        "extra_options": merged_opts,
    }

    if bool(getattr(args, "dry_run", False)):
        cache_cov = inspect_tts_cache_coverage(
            script_items,
            tts_cache_dir=tts_cache_dir,
            tts_cache_identity=tts_cache_identity,
            reuse_tts_map=reuse_tts_map or None,
        )
        return {
            "dry_run": True,
            "script_path": str(script_path),
            "video_paths": video_paths,
            "output_video_path": str(output_video),
            "work_dir": str(work_dir),
            "tts_engine": engine_id,
            "voice_name": voice_name,
            "voice_rate": rate,
            "voice_pitch": pitch,
            "aspect": eff_aspect,
            "quality": eff_quality,
            "no_upscale": eff_no_upscale,
            "auto_bottom_bar": eff_auto_bottom_bar,
            "single_pass": use_single_pass,
            "clip_count": len(script_items),
            "ost0_clip_count": cache_cov["ost0_clip_count"],
            "ost1_clip_count": len(script_items) - cache_cov["ost0_clip_count"],
            "ost_ratio_predicted": cache_cov["ost_ratio_predicted"],
            "subtitle_mask_gate": mask_info,
            "script_validation": val_gate,
            "vf_preflight_gate": vf_gate,
            "tts_cache_dir": tts_cache_dir,
            "tts_cache_coverage": cache_cov,
        }

    eff_sub_enabled = False if force_no_subtitles else (not bool(getattr(args, "no_subtitles", False)))
    render_opts_payload: Dict[str, Any] = {
        "tts_engine": engine_id,
        "voice_name": voice_name,
        "voice_rate": rate,
        "voice_pitch": pitch,
        "aspect": eff_aspect,
        "quality": eff_quality,
        "no_upscale": eff_no_upscale,
        "tts_cache_dir": tts_cache_dir,
        "subtitle_mask_explicit": bool(mask_info["explicit"]),
        "subtitle_mask_auto_enabled": bool(mask_info["auto_enabled"]),
        "subtitle_mask_all": bool(mask_info.get("subtitle_mask_all", False)),
        "has_hardcoded_subtitles": bool(mask_info.get("hardcoded_detected")),
        "auto_bottom_bar": eff_auto_bottom_bar,
    }
    if mask_info.get("subtitle_mask_y") is not None:
        render_opts_payload["subtitle_mask_y"] = mask_info["subtitle_mask_y"]
    if mask_info.get("subtitle_mask_height") is not None:
        render_opts_payload["subtitle_mask_height"] = mask_info["subtitle_mask_height"]
    if mask_info.get("subtitle_mask_blur") is not None:
        render_opts_payload["subtitle_mask_blur"] = mask_info["subtitle_mask_blur"]

    result = render_narration_video(
        script_items=script_items,
        video_paths=video_paths,
        output_video_path=output_video,
        work_dir=work_dir,
        tts_synthesizer=_tts_fn,
        aspect=eff_aspect,
        quality=eff_quality,
        tts_volume=tts_vol,
        original_volume=float(getattr(args, "original_volume", 1.0)),
        bgm_file=getattr(args, "bgm_file", ""),
        bgm_volume=float(getattr(args, "bgm_volume", 0.2)),
        subtitle_enabled=eff_sub_enabled,
        subtitle_mask_enabled=bool(mask_info["enabled"]),
        subtitle_mask_y=mask_info.get("subtitle_mask_y"),
        subtitle_mask_height=mask_info.get("subtitle_mask_height"),
        subtitle_mask_blur=mask_info.get("subtitle_mask_blur"),
        subtitle_mask_all=bool(mask_info.get("subtitle_mask_all", False)),
        has_hardcoded_subtitles=bool(mask_info.get("hardcoded_detected")),
        auto_bottom_bar=eff_auto_bottom_bar,
        font_name=getattr(args, "font_name", "Hiragino Sans GB"),
        font_size=int(getattr(args, "font_size", 0)),
        threads=int(getattr(args, "threads", 0)),
        no_upscale=eff_no_upscale,
        video_y=getattr(args, "video_y", None),
        reuse_tts_map=reuse_tts_map or None,
        tts_cache_dir=tts_cache_dir,
        tts_cache_identity=tts_cache_identity,
        qa_output_dir=getattr(args, "qa_output_dir", "") or "",
        qa_sample_count=int(getattr(args, "qa_sample_count", 12) or 12),
        tts_workers=int(getattr(args, "tts_workers", 8) or 8),
        clip_workers=int(getattr(args, "clip_workers", 0) or 0),
        tts_atempo_rate=inline_atempo_rate,
        reuse_tts_unscaled=reuse_tts_unscaled,
        single_pass=use_single_pass,
        render_options=render_opts_payload,
        allow_overwrite=bool(getattr(args, "overwrite", False)),
    )
    result["tts_engine"] = engine_id
    result["voice_name"] = voice_name
    result["work_dir"] = str(work_dir)
    result["subtitle_mask_gate"] = mask_info
    result["script_validation"] = val_gate
    result["vf_preflight_gate"] = vf_gate

    save_prof_path = getattr(args, "save_series_profile", "") or ""
    if save_prof_path and result.get("manifest_path"):
        prof_path = Path(save_prof_path).expanduser().resolve()
        existing_prof: Dict[str, Any] = {}
        if prof_path.exists():
            try:
                existing_prof = json.loads(prof_path.read_text(encoding="utf-8"))
            except Exception:
                existing_prof = {}
        explicit_bools: List[str] = []
        if mask_info["explicit"]:
            explicit_bools.append("subtitle_mask_enabled")
        if getattr(args, "subtitle_mask_all", None) is not None:
            explicit_bools.append("subtitle_mask_all")
        if bool(getattr(args, "no_subtitles", False)):
            explicit_bools.append("subtitle_enabled")
        if cli_no_upscale is not None:
            explicit_bools.append("no_upscale")
        if cli_auto_bottom_bar is not None:
            explicit_bools.append("auto_bottom_bar")
        ep_label = getattr(args, "episode_label", "") or script_path.parent.name
        existing_prof = _safe_merge_series_profile(
            existing_prof,
            result.get("render_options") or {},
            explicit_bool_keys=explicit_bools,
            episode_label=ep_label,
        )
        if result.get("summary"):
            existing_prof["last_episode_summary"] = result["summary"]
        prof_path.parent.mkdir(parents=True, exist_ok=True)
        prof_path.write_text(json.dumps(existing_prof, ensure_ascii=False, indent=2), encoding="utf-8")
        result["series_profile_path"] = str(prof_path)

    return result


def cmd_render(args: argparse.Namespace) -> None:
    compact = bool(getattr(args, "compact", True))
    result = _run_render_pipeline(args)
    if compact:
        compact_res = {k: v for k, v in result.items() if k != "clips"}
        emit_json({"status": "ok", **compact_res}, compact=True)
        return
    emit_json({"status": "ok", **result}, compact=False)


def cmd_export_jianying(args: argparse.Namespace) -> None:
    from jianying_exporter import export_jianying_from_manifest, export_plaintext_jianying_draft

    compact = bool(getattr(args, "compact", True))
    skip_text_if_burned = getattr(args, "skip_text_if_burned", None)
    from_manifest = getattr(args, "from_manifest", "") or ""
    if from_manifest:
        draft_res = export_jianying_from_manifest(
            manifest_path=from_manifest,
            draft_root_dir=args.draft_dir,
            draft_name=args.draft_name,
            aspect=args.aspect or "",
            quality=args.quality or "",
            skip_text_if_burned=skip_text_if_burned,
        )
        emit_json(
            {"status": "ok", "from_manifest": str(Path(from_manifest).expanduser().resolve()), "draft": draft_res},
            compact=compact,
        )
        return
    if not getattr(args, "script", "") or not getattr(args, "videos", None):
        emit_json(
            {"status": "error", "message": "Provide either --from-manifest <render_manifest.json> or both --script and --videos"},
            exit_code=1,
            compact=compact,
        )
    render_res = _run_render_pipeline(args, force_no_subtitles=True)
    if bool(getattr(args, "dry_run", False)):
        emit_json({"status": "ok", **render_res}, compact=compact)
        return
    ropts = render_res.get("render_options") or {}
    draft_res = export_plaintext_jianying_draft(
        draft_root_dir=args.draft_dir,
        draft_name=args.draft_name,
        clips=render_res["clips"],
        aspect=args.aspect or str(ropts.get("aspect") or "16:9"),
        quality=args.quality or str(ropts.get("quality") or "1080p"),
        voice_rate=float(ropts.get("voice_rate") or 1.0),
        tts_raw_unscaled=bool(ropts.get("tts_raw_unscaled", False)),
        skip_text_if_burned=skip_text_if_burned,
    )
    render_out = {k: v for k, v in render_res.items() if k != "clips"} if compact else render_res
    emit_json({"status": "ok", "render": render_out, "draft": draft_res}, compact=compact)


def _discover_render_manifest(video_path: str) -> Optional[Path]:
    vid = Path(video_path).expanduser().resolve()
    vid_parent = vid.parent
    for direct in (vid_parent / "render_build" / "render_manifest.json", vid_parent / "render_manifest.json"):
        if direct.exists():
            try:
                mdata = json.loads(direct.read_text(encoding="utf-8"))
                if Path(str(mdata.get("video_path") or "")).expanduser().resolve() == vid:
                    return direct
            except Exception:
                pass
    globbed = sorted(vid_parent.glob("render_*/render_manifest.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for cand in globbed:
        try:
            mdata = json.loads(cand.read_text(encoding="utf-8"))
            if Path(str(mdata.get("video_path") or "")).expanduser().resolve() == vid:
                return cand
        except Exception:
            continue
    default_manifest = vid_parent / "render_build" / "render_manifest.json"
    if default_manifest.exists():
        return default_manifest
    if (vid_parent / "render_manifest.json").exists():
        return vid_parent / "render_manifest.json"
    return globbed[0] if globbed else None


def cmd_stage5_qa(args: argparse.Namespace) -> None:
    from media_engine import build_stage5_render_qa

    compact = bool(getattr(args, "compact", True))
    clip_manifest = None
    sync_audit = None
    subtitles_path = args.subtitles or ""
    manifest_used = ""

    manifest_arg = getattr(args, "manifest", "") or ""
    mpath = Path(manifest_arg).expanduser().resolve() if manifest_arg else _discover_render_manifest(args.video)
    if mpath and mpath.exists():
        mdata = json.loads(mpath.read_text(encoding="utf-8"))
        clip_manifest = mdata.get("clips")
        sync_audit = mdata.get("sync_audit")
        manifest_used = str(mpath)
        if not subtitles_path and mdata.get("subtitle_path"):
            subtitles_path = str(mdata["subtitle_path"])

    qa = build_stage5_render_qa(
        args.video,
        args.output_dir,
        subtitles_path=subtitles_path,
        clip_manifest=clip_manifest,
        sync_audit=sync_audit,
        sample_count=args.sample_count,
        cols=args.cols,
        rows=args.rows,
        tile_width=args.tile_width,
        image_format=args.format,
        jpeg_quality=args.jpeg_quality,
    )
    emit_json({"status": "ok", "manifest_path": manifest_used, **qa}, compact=compact)
