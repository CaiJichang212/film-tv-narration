#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Single-source wrappers for `run-state` and `series-profile` delegating to `narration_core.state_store`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from narration_core.state_store import (
    PROTECTED_PROFILE_BOOL_KEYS as _PROTECTED_PROFILE_BOOL_KEYS,
    safe_merge_series_profile as _safe_merge_series_profile,
)

from .common import emit_json, make_emitter, stage_worker_runtime_for_dir

__all__ = [
    "_PROTECTED_PROFILE_BOOL_KEYS",
    "_safe_merge_series_profile",
    "cmd_run_state",
    "cmd_series_profile",
]


def cmd_series_profile(args: argparse.Namespace) -> None:
    """Delegate to `narration_core.state_store.cmd_series_profile` with H7 `--upscale`/`--no-upscale` override."""
    from narration_core.state_store import cmd_series_profile as _core

    cli_no_upscale = getattr(args, "no_upscale", None)
    if args.action == "save" and cli_no_upscale is not None:
        set_kv = list(getattr(args, "set_kv", None) or [])
        set_kv.append(f"render_options.no_upscale={'true' if cli_no_upscale else 'false'}")
        args.set_kv = set_kv
    _core(args, make_emitter(args))


def cmd_run_state(args: argparse.Namespace) -> None:
    """Delegate to `narration_core.state_store.cmd_run_state` and stage `.narratoai/wt.pyz` + `_workers/*.md` on save."""
    from narration_core.state_store import cmd_run_state as _core

    if args.action != "save":
        _core(args, make_emitter(args))
        return

    compact = bool(getattr(args, "compact", True))
    captured: Dict[str, Any] = {}

    def _cap(payload: Dict[str, Any], exit_code: int = 0) -> None:
        captured["payload"] = payload
        captured["exit_code"] = exit_code

    _core(args, _cap)
    payload = dict(captured.get("payload") or {})
    exit_code = int(captured.get("exit_code", 0))
    if exit_code == 0 and payload.get("status") == "ok":
        state_data = payload.get("state") or {}
        state_path = Path(args.path).expanduser().resolve()
        work_dir = Path(state_data.get("work_dir") or state_path.parent).expanduser().resolve()
        try:
            rt = stage_worker_runtime_for_dir(work_dir)
            payload["wt_pyz_path"] = rt.get("wt_pyz_path", "")
            payload["workers_dir"] = rt.get("workers_dir", "")
            payload["worker_tools_path"] = rt.get("wt_pyz_path", "")
        except Exception as exc:
            payload["worker_runtime_error"] = str(exc)
            print(f"[WARN] Failed to stage worker runtime during run-state save: {exc}", file=sys.stderr)
    emit_json(payload, exit_code=exit_code, compact=compact)
