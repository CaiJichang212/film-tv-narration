#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""100% Standalone Lazy-Routed CLI for the NarratoAI Film & TV Narration Antigravity Plugin.

Zero heavy imports at startup: `build_parser()` imports only stdlib `argparse` and dispatches
each subcommand lazily via `(module_name, func_name)` into `cli_commands.*` or `narration_core.*`.
Module-level `__getattr__` preserves backward-compatible lazy attribute access for unit tests.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

CLI_VERSION = "3.0.0"
_WORKER_TOOLS_VERSION = "3.0.0"

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from cli_commands.parser import build_parser  # noqa: E402

# Lazy backward-compatibility export table: attr_name -> (module_name, target_attr)
_LAZY_EXPORTS: Dict[str, Tuple[str, str]] = {
    # common
    "_emit": ("cli_commands.common", "emit_json"),
    "_extract_script_items": ("cli_commands.common", "extract_script_items"),
    "_renumber_script_items": ("cli_commands.common", "renumber_script_items"),
    "_parse_time_arg_to_seconds": ("cli_commands.common", "parse_time_arg_to_seconds"),
    "_split_path_list_safe": ("cli_commands.common", "split_path_list_safe"),
    "_resolve_video_map": ("cli_commands.common", "resolve_video_map"),
    "_safe_parse_per_video_float_map": ("cli_commands.common", "safe_parse_per_video_float_map"),
    "_transform_combined_subtitles_per_video": ("cli_commands.common", "transform_combined_subtitles_per_video"),
    # prep
    "cmd_probe": ("cli_commands.prep", "cmd_probe"),
    "cmd_extract_frames": ("cli_commands.prep", "cmd_extract_frames"),
    "cmd_extract_sheets": ("cli_commands.prep", "cmd_extract_sheets"),
    "cmd_verify_frames": ("cli_commands.prep", "cmd_verify_frames"),
    "cmd_prepare_subtitles": ("cli_commands.prep", "cmd_prepare_subtitles"),
    "cmd_detect_srt_offset": ("cli_commands.prep", "cmd_detect_srt_offset"),
    "cmd_audit_subtitles": ("cli_commands.prep", "cmd_audit_subtitles"),
    "cmd_calibrate_subtitles": ("cli_commands.prep", "cmd_calibrate_subtitles"),
    "cmd_transcribe": ("cli_commands.prep", "cmd_transcribe"),
    "cmd_detect_scenes": ("cli_commands.prep", "cmd_detect_scenes"),
    "cmd_compress_images": ("cli_commands.prep", "cmd_compress_images"),
    "cmd_stage1_prep": ("cli_commands.prep", "cmd_stage1_prep"),
    "cmd_emit_worker_tools": ("cli_commands.prep", "cmd_emit_worker_tools"),
    "_emit_worker_tools": ("cli_commands.prep", "_emit_worker_tools"),
    "_read_worker_tools_version": ("cli_commands.prep", "_read_worker_tools_version"),
    # sharding / Tier-1 narration_core wrappers
    "cmd_validate_script": ("cli_commands.sharding", "cmd_validate_script"),
    "cmd_split_episode": ("cli_commands.sharding", "cmd_split_episode"),
    "cmd_merge_scripts": ("cli_commands.sharding", "cmd_merge_scripts"),
    "cmd_slice_verify": ("cli_commands.sharding", "cmd_slice_verify"),
    "cmd_assemble_vf_report": ("cli_commands.sharding", "cmd_assemble_vf_report"),
    "cmd_assemble_visual_notes": ("cli_commands.sharding", "cmd_assemble_visual_notes"),
    "cmd_audit_copy": ("cli_commands.sharding", "cmd_audit_copy"),
    "cmd_lint_packaging": ("cli_commands.sharding", "cmd_lint_packaging"),
    "cmd_check_shard": ("cli_commands.sharding", "cmd_check_shard"),
    "cmd_query_cuts": ("cli_commands.sharding", "cmd_query_cuts"),
    "cmd_check_patch": ("cli_commands.sharding", "cmd_check_patch"),
    "cmd_inspect_clips": ("cli_commands.sharding", "cmd_inspect_clips"),
    "cmd_slice_ids": ("cli_commands.sharding", "cmd_slice_ids"),
    "_validate_and_save_script": ("cli_commands.sharding", "_validate_and_save_script"),
    "_detect_unapplied_subtitle_calibration": ("cli_commands.sharding", "_detect_unapplied_subtitle_calibration"),
    "_detect_unapplied_subtitle_offset": ("cli_commands.sharding", "_detect_unapplied_subtitle_offset"),
    "_slice_verify_sheets": ("cli_commands.sharding", "_slice_verify_sheets"),
    "_parse_vf_markdown_rows": ("cli_commands.sharding", "_parse_vf_markdown_rows"),
    "_compute_elastic_shard_count": ("cli_commands.sharding", "_compute_elastic_shard_count"),
    "_parse_subtitle_header_and_blocks": ("cli_commands.sharding", "_parse_subtitle_header_and_blocks"),
    "_flatten_term_args": ("cli_commands.sharding", "_flatten_term_args"),
    "_resolve_validation_voice_rate": ("cli_commands.sharding", "_resolve_validation_voice_rate"),
    "_resolve_validation_cps_pair": ("cli_commands.sharding", "_resolve_validation_cps_pair"),
    # recheck
    "cmd_batch_recheck_sheets": ("cli_commands.recheck", "cmd_batch_recheck_sheets"),
    "cmd_plan_recheck": ("cli_commands.recheck", "cmd_plan_recheck"),
    "cmd_apply_patches": ("cli_commands.recheck", "cmd_apply_patches"),
    "_min_validator_duration_sec": ("cli_commands.recheck", "_min_validator_duration_sec"),
    "_build_window_context": ("cli_commands.recheck", "_build_window_context"),
    "_classify_recheck_shard_difficulty": ("cli_commands.recheck", "_classify_recheck_shard_difficulty"),
    "_classify_mismatch_category": ("cli_commands.recheck", "_classify_mismatch_category"),
    "_extract_mismatch_details_from_report": ("cli_commands.recheck", "_extract_mismatch_details_from_report"),
    "_extract_mismatched_ids_from_report": ("cli_commands.recheck", "_extract_mismatched_ids_from_report"),
    "_parse_custom_windows_arg": ("cli_commands.recheck", "_parse_custom_windows_arg"),
    "_bisect_oversized_window": ("cli_commands.recheck", "_bisect_oversized_window"),
    "_pack_windows_lpt": ("cli_commands.recheck", "_pack_windows_lpt"),
    "_load_broll_catalog_candidates": ("cli_commands.recheck", "_load_broll_catalog_candidates"),
    "_normalize_patch_entry": ("cli_commands.recheck", "_normalize_patch_entry"),
    "_parse_id_list_spec": ("cli_commands.recheck", "_parse_id_list_spec"),
    # render & voice
    "cmd_voice_config": ("cli_commands.render", "cmd_voice_config"),
    "cmd_voice_config_show": ("cli_commands.render", "cmd_voice_config_show"),
    "cmd_test_tts": ("cli_commands.render", "cmd_test_tts"),
    "cmd_render": ("cli_commands.render", "cmd_render"),
    "cmd_export_jianying": ("cli_commands.render", "cmd_export_jianying"),
    "cmd_stage5_qa": ("cli_commands.render", "cmd_stage5_qa"),
    "_run_render_pipeline": ("cli_commands.render", "_run_render_pipeline"),
    "_resolve_effective_subtitle_mask": ("cli_commands.render", "_resolve_effective_subtitle_mask"),
    "_resolve_tts_cache_dir": ("cli_commands.render", "_resolve_tts_cache_dir"),
    "_discover_render_manifest": ("cli_commands.render", "_discover_render_manifest"),
    # state
    "cmd_run_state": ("cli_commands.state", "cmd_run_state"),
    "cmd_series_profile": ("cli_commands.state", "cmd_series_profile"),
    "_PROTECTED_PROFILE_BOOL_KEYS": ("cli_commands.state", "_PROTECTED_PROFILE_BOOL_KEYS"),
    "_safe_merge_series_profile": ("cli_commands.state", "_safe_merge_series_profile"),
    # narration_core / media_engine / subtitle_engine re-exports used by tests
    "ms_to_timestamp": ("narration_core.script_validator", "ms_to_timestamp"),
    "audit_subtitle_sync_batch": ("media_engine", "audit_subtitle_sync_batch"),
    "extract_script_verification_sheets": ("media_engine", "extract_script_verification_sheets"),
    "probe_video": ("media_engine", "probe_video"),
    "batch_extract_recheck_sheets": ("media_engine", "batch_extract_recheck_sheets"),
    "detect_scene_cuts": ("media_engine", "detect_scene_cuts"),
    "extract_boundary_prep_sheets": ("media_engine", "extract_boundary_prep_sheets"),
    "extract_contact_sheets": ("media_engine", "extract_contact_sheets"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    mod = importlib.import_module(mod_name)
    return getattr(mod, attr_name)


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    compact = bool(getattr(args, "compact", True))
    try:
        spec = getattr(args, "handler_spec", None)
        if spec is not None:
            mod_name, fn_name = spec
            handler = getattr(importlib.import_module(mod_name), fn_name)
            handler(args)
        else:
            args.func(args)
    except SystemExit:
        raise
    except Exception as exc:
        payload = {"status": "error", "message": str(exc)}
        if compact:
            print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        else:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        sys.exit(1)


if __name__ == "__main__":
    main()
