#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""CLI <-> _worker_tools.py parity tests (U-12):
1. Every CLI subcommand and every _worker_tools.py subcommand supports `--compact`
2. CLI registers all parity subcommands: `check-shard`, `query-cuts`, `slice-ids`,
   `voice-config-show`, `check-patch`, `inspect-clips`
3. `parse_exclude_ranges` strict parity across 12+ valid & invalid inputs between
   `subtitle_engine.py` and `worker_tools_template.py`
4. `worker_tools_template.py` remains 100% pure Python stdlib (zero third-party imports)
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import sys
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "film-tv-narration" / "scripts"
WORKER_TOOLS = SCRIPTS_DIR / "worker_tools_template.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import film_narration_cli as cli_mod  # noqa: E402
import subtitle_engine as sub_mod  # noqa: E402


def _load_worker_tools_module():
    spec = importlib.util.spec_from_file_location("worker_tools_template_mod", str(WORKER_TOOLS))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _iter_leaf_subparsers(parser: argparse.ArgumentParser, prefix: str = ""):
    """Yield (full_cmd_name, subparser) for all leaf subcommands (and sub-subcommands)."""
    sub_actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if not sub_actions:
        return
    for sa in sub_actions:
        for name, sp in sa.choices.items():
            full_name = f"{prefix} {name}".strip()
            nested = [a for a in sp._actions if isinstance(a, argparse._SubParsersAction)]
            if nested:
                yield from _iter_leaf_subparsers(sp, prefix=full_name)
            else:
                yield full_name, sp


def _parser_has_flag(parser: argparse.ArgumentParser, flag: str) -> bool:
    for action in parser._actions:
        if flag in (action.option_strings or []):
            return True
    return False


def test_u12_every_cli_subcommand_supports_compact():
    parser = cli_mod.build_parser()
    leaves = list(_iter_leaf_subparsers(parser))
    assert len(leaves) >= 35, f"Expected >=35 CLI subcommands, found {len(leaves)}"

    missing = [name for name, sp in leaves if not _parser_has_flag(sp, "--compact")]
    assert missing == [], f"CLI subcommands missing --compact: {missing}"


def test_u12_every_worker_tools_subcommand_supports_compact(monkeypatch):
    wt_mod = _load_worker_tools_module()
    captured: list[argparse.ArgumentParser] = []

    class _StopParse(Exception):
        pass

    def _capture_parse(self, *args, **kwargs):
        captured.append(self)
        raise _StopParse()

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", _capture_parse)
    with pytest.raises(_StopParse):
        wt_mod.main()

    assert len(captured) == 1
    parser = captured[0]
    leaves = list(_iter_leaf_subparsers(parser))
    assert len(leaves) >= 15, f"Expected >=15 worker_tools subcommands, found {len(leaves)}"

    missing = [name for name, sp in leaves if not _parser_has_flag(sp, "--compact")]
    assert missing == [], f"_worker_tools.py subcommands missing --compact: {missing}"


def test_u12_cli_registers_all_worker_parity_subcommands():
    parser = cli_mod.build_parser()
    sub_actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    top_level = set()
    for sa in sub_actions:
        top_level.update(sa.choices.keys())

    required = {
        "check-shard",
        "query-cuts",
        "slice-ids",
        "voice-config-show",
        "check-patch",
        "inspect-clips",
    }
    missing = required - top_level
    assert not missing, f"CLI missing parity subcommands: {sorted(missing)}"


@pytest.mark.parametrize(
    "raw_input",
    [
        "",
        "00:00:00-00:01:30",
        "00:00:00,000-00:01:30,500",
        "1:00:00:00-00:01:30",
        "2:00:39:00-00:42:00",
        "1@00:00:00-00:01:00",
        "v2:00:10:00,250-00:12:30,750",
        "1:00:39:00,500-00:42:00,000,2:00:39:00,000-00:42:00,500",
        "1:00:00:00-00:01:00; 2@00:40:00-00:43:00",
        "0-90, 2340-2520",
        "00:01:00.500-00:02:00.250",
    ],
)
def test_u12_parse_exclude_ranges_valid_parity(raw_input: str):
    wt_mod = _load_worker_tools_module()
    wt_fn = getattr(wt_mod, "parse_exclude_ranges", None) or getattr(wt_mod, "_parse_exclude_ranges")
    assert sub_mod.parse_exclude_ranges(raw_input) == wt_fn(raw_input)


@pytest.mark.parametrize(
    "bad_input",
    [
        "garbage",
        "abc-def",
        "00:05:00-00:01:00",
        "1:bad-00:01:00",
        "1:00:01:00-",
        "foo@00:00:00-00:01:00",
    ],
)
def test_u12_parse_exclude_ranges_invalid_parity_raises_value_error(bad_input: str):
    wt_mod = _load_worker_tools_module()
    wt_fn = getattr(wt_mod, "parse_exclude_ranges", None) or getattr(wt_mod, "_parse_exclude_ranges")
    with pytest.raises(ValueError):
        sub_mod.parse_exclude_ranges(bad_input)
    with pytest.raises(ValueError):
        wt_fn(bad_input)


def test_u12_worker_tools_is_pure_stdlib():
    tree = ast.parse(WORKER_TOOLS.read_text(encoding="utf-8"))
    stdlib_names = set(sys.stdlib_module_names)
    non_stdlib = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_pkg = alias.name.split(".")[0]
                if root_pkg not in stdlib_names:
                    non_stdlib.append(root_pkg)
        elif isinstance(node, ast.ImportFrom) and node.module:
            root_pkg = node.module.split(".")[0]
            if root_pkg not in stdlib_names:
                non_stdlib.append(root_pkg)
    assert non_stdlib == [], f"worker_tools_template.py has non-stdlib imports: {non_stdlib}"
