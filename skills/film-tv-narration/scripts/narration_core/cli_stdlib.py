#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Pure-stdlib CLI entrypoint for all 16 Tier-1 worker subcommands (`wt.pyz`).

Defaults to `--compact` (`separators=(",", ":")`) to minimize worker token overhead;
pass `--verbose` for indented JSON output. Exits with code 1 whenever `valid` is
False in `validate-script`, `check-shard`, `merge-scripts`, or `check-patch`.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, Optional, Sequence

from .episode_splitter import cmd_split_episode
from .packaging import cmd_audit_copy, cmd_lint_packaging
from .script_validator import (
    cmd_check_patch,
    cmd_check_shard,
    cmd_inspect_clips,
    cmd_merge_scripts,
    cmd_query_cuts,
    cmd_slice_ids,
    cmd_validate_script,
)
from .state_store import cmd_run_state, cmd_series_profile
from .vf_parser import (
    cmd_assemble_vf_report,
    cmd_assemble_visual_notes,
    cmd_slice_verify,
)
from .voice_reader import cmd_voice_config_show

NARRATION_CORE_VERSION = "3.0.0"


def _add_compact_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--compact",
        dest="compact",
        action="store_true",
        default=True,
        help="Emit compact JSON (default).",
    )
    parser.add_argument(
        "--verbose",
        dest="compact",
        action="store_false",
        help="Emit indented verbose JSON.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wt.pyz",
        description=f"NarratoAI pure-stdlib worker runtime v{NARRATION_CORE_VERSION}",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {NARRATION_CORE_VERSION}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. audit-copy
    p_ac = sub.add_parser("audit-copy", help="Audit narration copy length, prose rules, and opening hook")
    p_ac.add_argument("--copy", required=True)
    p_ac.add_argument("--subtitles", default="")
    p_ac.add_argument("--target-chars", type=int, default=0)
    p_ac.add_argument("--tolerance", type=float, default=0.07)
    p_ac.add_argument("--forbid", nargs="+", default=[])
    p_ac.add_argument("--require", nargs="+", default=[])
    p_ac.add_argument("--terms", nargs="+", default=[])
    p_ac.add_argument("--packaging", default="")
    p_ac.add_argument("--title", default="")
    p_ac.add_argument("--thumb", default="")
    p_ac.add_argument("--drama-name", default="")
    _add_compact_flags(p_ac)
    p_ac.set_defaults(func=cmd_audit_copy)

    # 2. lint-packaging
    p_lp = sub.add_parser("lint-packaging", help="Lint Stage 2.5 packaging.md or title/thumb pair")
    p_lp.add_argument("--packaging-file", default="")
    p_lp.add_argument("--title", default="")
    p_lp.add_argument("--thumb", default="")
    p_lp.add_argument("--platform", default="")
    p_lp.add_argument("--drama-name", default="")
    p_lp.add_argument("--spoiler-forbid", nargs="+", default=[])
    p_lp.add_argument("--hook", default="")
    p_lp.add_argument("--copy", default="")
    _add_compact_flags(p_lp)
    p_lp.set_defaults(func=cmd_lint_packaging)

    # 3. check-shard
    p_cs = sub.add_parser("check-shard", help="Validate a Stage 4A script shard JSON")
    p_cs.add_argument("--script", "--input", dest="script", required=True)
    p_cs.add_argument("--copy", "--narration-copy", dest="copy", default="")
    p_cs.add_argument("--subtitles", default="")
    p_cs.add_argument("--write-range", default="")
    p_cs.add_argument("--exclude-ranges", default="")
    p_cs.add_argument("--voice-rate", type=float, default=0.0)
    p_cs.add_argument("--expected-cps", type=float, default=0.0)
    p_cs.add_argument("--p10-safe-cps", type=float, default=0.0)
    p_cs.add_argument("--target-ost-ratio", type=float, default=30.0)
    p_cs.add_argument("--ost-ratio", type=str, default=None)
    p_cs.add_argument("--allow-hook-clips", action="store_true")
    p_cs.add_argument("--shard-index", type=int, default=0)
    p_cs.add_argument("--shard", type=int, default=None)
    _add_compact_flags(p_cs)
    p_cs.set_defaults(func=cmd_check_shard)

    # 4. validate-script
    p_vs = sub.add_parser("validate-script", help="Validate a full clip script JSON (no media probe)")
    p_vs.add_argument("--script", required=True)
    p_vs.add_argument("--subtitles", default="")
    p_vs.add_argument("--narration-copy", default="")
    p_vs.add_argument("--strict-copy", dest="strict_copy", action="store_true", default=True)
    p_vs.add_argument("--no-strict-copy", dest="no_strict_copy", action="store_true", default=False)
    p_vs.add_argument("--exclude-ranges", default="")
    p_vs.add_argument("--voice-rate", type=float, default=0.0)
    p_vs.add_argument("--expected-cps", type=float, default=0.0)
    p_vs.add_argument("--p10-safe-cps", type=float, default=0.0)
    p_vs.add_argument("--series-profile", default="")
    p_vs.add_argument("--output", default="")
    p_vs.add_argument("--videos", nargs="*", default=[])
    p_vs.add_argument("--no-probe", action="store_true")
    p_vs.add_argument("--json-only", action="store_true")
    _add_compact_flags(p_vs)
    p_vs.set_defaults(func=cmd_validate_script)

    # 5. merge-scripts
    p_ms = sub.add_parser("merge-scripts", help="Merge, renumber, and optionally validate script shards")
    p_ms.add_argument("--inputs", nargs="+", required=True)
    p_ms.add_argument("--output", required=True)
    p_ms.add_argument("--subtitles", default="")
    p_ms.add_argument("--narration-copy", default="")
    p_ms.add_argument("--strict-copy", dest="strict_copy", action="store_true", default=True)
    p_ms.add_argument("--no-strict-copy", dest="no_strict_copy", action="store_true", default=False)
    p_ms.add_argument("--exclude-ranges", default="")
    p_ms.add_argument("--voice-rate", type=float, default=0.0)
    p_ms.add_argument("--expected-cps", type=float, default=0.0)
    p_ms.add_argument("--p10-safe-cps", type=float, default=0.0)
    p_ms.add_argument("--series-profile", default="")
    p_ms.add_argument("--validated-output", default="")
    p_ms.add_argument("--videos", nargs="*", default=[])
    p_ms.add_argument("--no-probe", action="store_true")
    p_ms.add_argument("--json-only", action="store_true")
    _add_compact_flags(p_ms)
    p_ms.set_defaults(func=cmd_merge_scripts)

    # 6. query-cuts
    p_qc = sub.add_parser("query-cuts", help="Query scene cuts within a timestamp range")
    p_qc.add_argument("--scene-cuts", required=True)
    p_qc.add_argument("--start", default="0")
    p_qc.add_argument("--end", default="")
    p_qc.add_argument("--video-id", type=int, default=None)
    _add_compact_flags(p_qc)
    p_qc.set_defaults(func=cmd_query_cuts)

    # 7. slice-ids
    p_si = sub.add_parser("slice-ids", help="Extract a subset of clips by _id list")
    p_si.add_argument("--script", required=True)
    p_si.add_argument("--ids", nargs="+", required=True)
    p_si.add_argument("--output", default="")
    _add_compact_flags(p_si)
    p_si.set_defaults(func=cmd_slice_ids)

    # 8. check-patch
    p_cp = sub.add_parser("check-patch", help="Validate a Stage 4C patch JSON before apply-patches")
    p_cp.add_argument("--script", required=True)
    p_cp.add_argument("--patch", required=True)
    p_cp.add_argument("--exclude-ranges", default="")
    p_cp.add_argument("--voice-rate", type=float, default=0.0)
    p_cp.add_argument("--expected-cps", type=float, default=0.0)
    p_cp.add_argument("--p10-safe-cps", type=float, default=0.0)
    p_cp.add_argument("--series-profile", default="")
    _add_compact_flags(p_cp)
    p_cp.set_defaults(func=cmd_check_patch)

    # 9. inspect-clips
    p_ic = sub.add_parser("inspect-clips", help="Inspect specific clips and optional neighbor context")
    p_ic.add_argument("--script", required=True)
    p_ic.add_argument("--ids", nargs="+", required=True)
    p_ic.add_argument("--context", type=int, default=0)
    _add_compact_flags(p_ic)
    p_ic.set_defaults(func=cmd_inspect_clips)

    # 10. run-state
    p_rs = sub.add_parser("run-state", help="Show or save run_state.json and fresh-session handoffs")
    p_rs.add_argument("action", choices=["show", "save"])
    p_rs.add_argument("--path", required=True)
    p_rs.add_argument("--phase", default="")
    p_rs.add_argument("--work-dir", default="")
    p_rs.add_argument("--video", action="append", default=[])
    p_rs.add_argument("--videos", action="extend", nargs="+", default=[])
    p_rs.add_argument("--subtitles", default="")
    p_rs.add_argument("--plot-analysis", default="")
    p_rs.add_argument("--packaging", default="")
    p_rs.add_argument("--narration-copy", default="")
    p_rs.add_argument("--visual-notes", default="")
    p_rs.add_argument("--scene-cuts", default="")
    p_rs.add_argument("--exclude-ranges", default="")
    p_rs.add_argument("--series-profile", default="")
    p_rs.add_argument("--script-validated", default="")
    p_rs.add_argument("--visual-verification", default="")
    p_rs.add_argument("--allow-partial-videos", action="store_true")
    p_rs.add_argument("--ost-ratio", default="")
    p_rs.add_argument("--quality", default="")
    p_rs.add_argument("--render-notes", default="")
    p_rs.add_argument("--voice-summary", default="")
    p_rs.add_argument("--set", dest="set_kv", action="append", default=[])
    _add_compact_flags(p_rs)
    p_rs.set_defaults(func=cmd_run_state)

    # 11. series-profile
    p_sp = sub.add_parser("series-profile", help="Show or save series_profile.json with tri-state bool safety")
    p_sp.add_argument("action", choices=["show", "save"])
    p_sp.add_argument("--path", required=True)
    p_sp.add_argument("--from-manifest", default="")
    p_sp.add_argument("--subtitle-mask", dest="subtitle_mask", action="store_true", default=None)
    p_sp.add_argument("--no-subtitle-mask", dest="subtitle_mask", action="store_false")
    p_sp.add_argument("--subtitle-mask-y", type=float, default=None)
    p_sp.add_argument("--subtitle-mask-height", type=float, default=None)
    p_sp.add_argument("--subtitle-mask-blur", type=int, default=None)
    p_sp.add_argument("--subtitle-mask-all", dest="subtitle_mask_all", action="store_true", default=None)
    p_sp.add_argument("--no-subtitle-mask-all", dest="subtitle_mask_all", action="store_false")
    p_sp.add_argument("--episode", default="")
    p_sp.add_argument("--set", dest="set_kv", action="append", default=[])
    _add_compact_flags(p_sp)
    p_sp.set_defaults(func=cmd_series_profile)

    # 12. split-episode
    p_se = sub.add_parser("split-episode", help="Split subtitles, copy, and scene cuts into aligned shards")
    p_se.add_argument("--subtitles", required=True)
    p_se.add_argument("--midpoint", default="")
    p_se.add_argument("--cut-points", default="")
    p_se.add_argument("--shards", type=int, default=0)
    p_se.add_argument("--output-dir", required=True)
    p_se.add_argument("--copy", default="")
    p_se.add_argument("--copy-split-line", type=int, default=0)
    p_se.add_argument("--copy-split-lines", default="")
    p_se.add_argument("--scene-cuts", default="")
    p_se.add_argument("--plot-analysis", default="")
    p_se.add_argument("--packaging", default="")
    p_se.add_argument("--read-buffer", type=float, default=45.0)
    p_se.add_argument("--apply-offset", type=str, default=None)
    p_se.add_argument("--apply-scale", type=str, default=None)
    p_se.add_argument("--ignore-offset-check", action="store_true")
    p_se.add_argument("--min-coverage", type=float, default=0.50)
    _add_compact_flags(p_se)
    p_se.set_defaults(func=cmd_split_episode)

    # 13. slice-verify
    p_sv = sub.add_parser("slice-verify", help="Partition verification contact sheets into worker shards")
    p_sv.add_argument("--script", required=True)
    p_sv.add_argument("--sheets-dir", required=True)
    p_sv.add_argument("--output-dir", required=True)
    p_sv.add_argument("--max-sheets-per-shard", type=int, default=6)
    p_sv.add_argument("--max-workers", type=int, default=6)
    p_sv.add_argument("--soft-max-sheets", type=int, default=8)
    p_sv.add_argument("--clips-per-sheet", type=int, default=6)
    p_sv.add_argument("--allow-partial", action="store_true")
    _add_compact_flags(p_sv)
    p_sv.set_defaults(func=cmd_slice_verify)

    # 14. assemble-vf-report
    p_av = sub.add_parser("assemble-vf-report", help="Merge visual verification shard reports and rechecks")
    p_av.add_argument("--parts", "--inputs", dest="parts", nargs="*", default=[])
    p_av.add_argument("--prev-report", default="")
    p_av.add_argument("--id-map", "--id-remap", dest="id_map", action="append", default=[])
    p_av.add_argument("--recheck", nargs="*", default=[])
    p_av.add_argument("--script", default="")
    p_av.add_argument("--exclude-ranges", default="")
    p_av.add_argument("--output", required=True)
    _add_compact_flags(p_av)
    p_av.set_defaults(func=cmd_assemble_vf_report)

    # 15. assemble-visual-notes
    p_avn = sub.add_parser("assemble-visual-notes", help="Merge Stage 1 visual baseline note shards")
    p_avn.add_argument("--parts", "--inputs", dest="parts", nargs="+", required=True)
    p_avn.add_argument("--output", required=True)
    p_avn.add_argument("--exclude-ranges", default="")
    _add_compact_flags(p_avn)
    p_avn.set_defaults(func=cmd_assemble_visual_notes)

    # 16. voice-config-show
    p_vcs = sub.add_parser("voice-config-show", help="Show redacted voice config, deployment, and network need")
    p_vcs.add_argument("--profile", default="")
    p_vcs.add_argument("--mimo-env", default="")
    _add_compact_flags(p_vcs)
    p_vcs.set_defaults(func=cmd_voice_config_show)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    compact = bool(getattr(args, "compact", True))

    def _emit(payload: Dict[str, Any], exit_code: int = 0) -> None:
        if compact:
            print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
        else:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        if exit_code != 0:
            sys.exit(exit_code)

    try:
        args.func(args, _emit)
    except Exception as exc:
        _emit({"status": "error", "message": str(exc)}, 1)
