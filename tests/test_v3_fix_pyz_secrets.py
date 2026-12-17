#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Regression tests for v3 PyZ integrity, sibling worker ref staging, Py3.9 guard, secret key single-source, and audio magic check."""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Set

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "film-tv-narration" / "scripts"
CORE_DIR = SCRIPTS_DIR / "narration_core"
WORKERS_SRC_DIR = REPO_ROOT / "skills" / "film-tv-narration" / "references" / "workers"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from narration_core import voice_reader  # noqa: E402
from narration_core.zipapp_builder import build_wt_pyz, stage_worker_runtime  # noqa: E402
import tts_engine  # noqa: E402
import voice_profile  # noqa: E402
from cli_commands import common as cli_common  # noqa: E402
from cli_commands import state as cli_state  # noqa: E402


# ---------------------------------------------------------------------------
# User Decision #1: pyproject.toml + Python 3.9 compatibility guard
# ---------------------------------------------------------------------------


def test_pyproject_requires_python_unchanged_with_comment() -> None:
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'requires-python = ">=3.11"' in text
    assert "narration_core/ (wt.pyz)" in text
    assert "Python 3.9+" in text


_PY310_PLUS_STDLIB = frozenset({"tomllib", "annotationlib", "compression", "string.templatelib"})


def _has_future_annotations(tree: ast.Module) -> bool:
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            if any(alias.name == "annotations" for alias in node.names):
                return True
    return False


def _collect_guarded_import_nodes(tree: ast.AST) -> Set[int]:
    guarded: Set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            catches_import_err = False
            for handler in node.handlers:
                if handler.type is None:
                    catches_import_err = True
                elif isinstance(handler.type, ast.Name) and handler.type.id in {
                    "ImportError",
                    "ModuleNotFoundError",
                    "Exception",
                }:
                    catches_import_err = True
                elif isinstance(handler.type, ast.Tuple):
                    for elt in handler.type.elts:
                        if isinstance(elt, ast.Name) and elt.id in {
                            "ImportError",
                            "ModuleNotFoundError",
                            "Exception",
                        }:
                            catches_import_err = True
            if catches_import_err:
                for stmt in node.body:
                    for sub in ast.walk(stmt):
                        if isinstance(sub, (ast.Import, ast.ImportFrom)):
                            guarded.add(id(sub))
    return guarded


def test_narration_core_py39_pure_stdlib_ast_guard() -> None:
    py_files = sorted(p for p in CORE_DIR.rglob("*.py") if "__pycache__" not in p.parts)
    assert py_files, "Expected narration_core/*.py files"
    stdlib_names = set(sys.stdlib_module_names)
    local_modules = {p.stem for p in py_files} | {"narration_core"}

    for pf in py_files:
        src = pf.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(pf))
        has_future_ann = _has_future_annotations(tree)
        guarded_imports = _collect_guarded_import_nodes(tree)

        for node in ast.walk(tree):
            # 1. Zero ast.Match (Python 3.10+)
            match_cls = getattr(ast, "Match", None)
            if match_cls is not None:
                assert not isinstance(node, match_cls), f"{pf.name}: ast.Match is Python 3.10+"

            # 2. Zero zip(..., strict=) and dataclass(..., slots=/kw_only=) (Python 3.10+)
            if isinstance(node, ast.Call):
                fn_name = ""
                if isinstance(node.func, ast.Name):
                    fn_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    fn_name = node.func.attr
                kw_names = {kw.arg for kw in node.keywords if kw.arg}
                if fn_name == "zip":
                    assert "strict" not in kw_names, f"{pf.name}: zip(..., strict=) is Python 3.10+"
                if fn_name == "dataclass":
                    assert "slots" not in kw_names, f"{pf.name}: dataclass(slots=) is Python 3.10+"
                    assert "kw_only" not in kw_names, f"{pf.name}: dataclass(kw_only=) is Python 3.10+"

            # 3. Any BinOp(BitOr) inside annotations requires `from __future__ import annotations`
            ann_nodes = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.returns is not None:
                    ann_nodes.append(node.returns)
                for arg in (
                    list(node.args.posonlyargs)
                    + list(node.args.args)
                    + list(node.args.kwonlyargs)
                    + ([node.args.vararg] if node.args.vararg else [])
                    + ([node.args.kwarg] if node.args.kwarg else [])
                ):
                    if arg.annotation is not None:
                        ann_nodes.append(arg.annotation)
            elif isinstance(node, ast.AnnAssign) and node.annotation is not None:
                ann_nodes.append(node.annotation)
            for ann in ann_nodes:
                for sub in ast.walk(ann):
                    if isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr):
                        assert has_future_ann, (
                            f"{pf.name}: union type `X | Y` in annotation requires "
                            "`from __future__ import annotations` for Python 3.9"
                        )

            # 4. Zero unguarded 3.10+ stdlib imports and zero third-party imports
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    if top in _PY310_PLUS_STDLIB:
                        assert id(node) in guarded_imports, (
                            f"{pf.name}: unguarded 3.10+ stdlib import '{alias.name}'"
                        )
                    else:
                        assert top in stdlib_names or top in local_modules, (
                            f"{pf.name}: non-stdlib import '{alias.name}'"
                        )
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    continue
                mod = node.module or ""
                top = mod.split(".", 1)[0]
                if top in _PY310_PLUS_STDLIB or mod in _PY310_PLUS_STDLIB:
                    assert id(node) in guarded_imports, (
                        f"{pf.name}: unguarded 3.10+ stdlib import from '{mod}'"
                    )
                else:
                    assert top in stdlib_names or top in local_modules, (
                        f"{pf.name}: non-stdlib import from '{mod}'"
                    )


def test_wt_pyz_executes_under_system_python3(tmp_path: Path) -> None:
    sys_py = Path("/usr/bin/python3")
    if not sys_py.is_file():
        pytest.skip("/usr/bin/python3 not present on this host")
    pyz_path = tmp_path / "wt.pyz"
    build_wt_pyz(pyz_path, core_src_dir=CORE_DIR)
    proc = subprocess.run(
        [str(sys_py), str(pyz_path), "--help"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"


# ---------------------------------------------------------------------------
# P1-B: stage_worker_runtime stages sibling referenced markdown files
# ---------------------------------------------------------------------------


def test_stage_worker_runtime_stages_packaging_methodology(tmp_path: Path) -> None:
    res = stage_worker_runtime(
        tmp_path,
        workers_src_dir=WORKERS_SRC_DIR,
        core_src_dir=CORE_DIR,
    )
    staged_ref = tmp_path / "_workers" / "packaging-methodology.md"
    assert staged_ref.is_file(), "packaging-methodology.md should be staged into _workers/"
    assert str(staged_ref) in res["staged_workers"]
    assert str(staged_ref) in res.get("staged_refs", [])
    assert staged_ref.read_bytes() == (WORKERS_SRC_DIR.parent / "packaging-methodology.md").read_bytes()


def test_stage_worker_runtime_for_dir_stages_packaging_methodology(tmp_path: Path) -> None:
    res = cli_common.stage_worker_runtime_for_dir(tmp_path)
    staged_ref = tmp_path / "_workers" / "packaging-methodology.md"
    assert staged_ref.is_file()
    assert str(staged_ref) in res.get("staged_refs", [])


# ---------------------------------------------------------------------------
# P2-6: Truncated wt.pyz with intact .sha256 rebuilds; run-state save records error
# ---------------------------------------------------------------------------


def test_build_wt_pyz_rebuilds_when_truncated_with_intact_sha256(tmp_path: Path) -> None:
    pyz_path = tmp_path / ".narratoai" / "wt.pyz"
    first = build_wt_pyz(pyz_path, core_src_dir=CORE_DIR)
    assert first["rebuilt"] is True
    assert zipfile.is_zipfile(pyz_path)

    # Normal cache hit
    second = build_wt_pyz(pyz_path, core_src_dir=CORE_DIR)
    assert second["rebuilt"] is False

    # Corrupt / truncate wt.pyz while keeping .sha256 intact
    pyz_path.write_bytes(b"#!/usr/bin/env python3\ntruncated-not-a-zip")
    third = build_wt_pyz(pyz_path, core_src_dir=CORE_DIR)
    assert third["rebuilt"] is True
    assert zipfile.is_zipfile(pyz_path)
    with zipfile.ZipFile(pyz_path, "r") as zf:
        assert zf.testzip() is None
        assert "narration_core/__main__.py" in zf.namelist()


def test_cmd_run_state_save_records_worker_runtime_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def _boom(_work_dir: Path) -> dict:
        raise RuntimeError("disk full staging runtime")

    monkeypatch.setattr(cli_state, "stage_worker_runtime_for_dir", _boom)
    rs_path = tmp_path / "run_state.json"
    args = argparse.Namespace(
        action="save",
        path=str(rs_path),
        work_dir=str(tmp_path),
        drama_name="TestDrama",
        phase="phase_a",
        compact=True,
    )
    cli_state.cmd_run_state(args)
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["status"] == "ok"
    assert "disk full staging runtime" in payload.get("worker_runtime_error", "")
    assert "disk full staging runtime" in captured.err


# ---------------------------------------------------------------------------
# P2-7: Single source of truth for is_secret_key & parse_shell_env_file
# ---------------------------------------------------------------------------


def test_secret_key_and_env_parser_single_source() -> None:
    assert voice_profile.is_secret_key is voice_reader.is_secret_key
    assert tts_engine.is_secret_key is voice_reader.is_secret_key
    assert voice_profile.parse_shell_env_file is voice_reader.parse_shell_env_file


@pytest.mark.parametrize(
    "non_secret",
    [
        "max_tokens",
        "max_new_tokens",
        "token_limit",
        "num_tokens",
        "total_tokens",
        "keyword",
        "keywords",
        "author",
        "key_frame",
        "keyframe",
        "maxTokens",
        "tokenLimit",
        "keyFrame",
    ],
)
def test_is_secret_key_no_false_positives(non_secret: str) -> None:
    assert voice_reader.is_secret_key(non_secret) is False, f"False positive on {non_secret!r}"


@pytest.mark.parametrize(
    "secret_key",
    [
        "api_key",
        "apikey",
        "app_key",
        "app_secret",
        "client_secret",
        "access_key",
        "secret_key",
        "private_key",
        "subscription_key",
        "tts_key",
        "mimo_key",
        "key",
        "token",
        "access_token",
        "refresh_token",
        "auth_token",
        "api_token",
        "id_token",
        "session_token",
        "password",
        "passwd",
        "pwd",
        "secret",
        "credential",
        "credentials",
        "authorization",
        "cookie",
        "bearer",
        "auth",
        "x_api_key",
        "MIMO_TTS_API_KEY",
        "speech_key",
        "sk",
        "ak",
        "apiKey",
        "accessToken",
    ],
)
def test_is_secret_key_matches_real_secrets(secret_key: str) -> None:
    assert voice_reader.is_secret_key(secret_key) is True, f"Missed real secret key {secret_key!r}"


# ---------------------------------------------------------------------------
# P2-8: _validate_audio_response audio magic check before rejecting text/*
# ---------------------------------------------------------------------------


def test_validate_audio_response_accepts_audio_magic_with_text_plain() -> None:
    mp3_id3 = b"ID3" + b"\x03\x00" + b"\x00" * 80
    resp_mp3 = SimpleNamespace(headers={"Content-Type": "text/plain; charset=utf-8"}, content=mp3_id3)
    assert tts_engine._validate_audio_response(resp_mp3, "TestTTS") == mp3_id3

    mp3_sync = b"\xff\xfb\x90\x00" + b"\x00" * 80
    resp_sync = SimpleNamespace(headers={"Content-Type": "text/plain"}, content=mp3_sync)
    assert tts_engine._validate_audio_response(resp_sync, "TestTTS") == mp3_sync

    wav_bytes = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 64
    resp_wav = SimpleNamespace(headers={"Content-Type": "text/plain"}, content=wav_bytes)
    assert tts_engine._validate_audio_response(resp_wav, "TestTTS") == wav_bytes

    ogg_bytes = b"OggS" + b"\x00" * 80
    resp_ogg = SimpleNamespace(headers={"Content-Type": "text/plain"}, content=ogg_bytes)
    assert tts_engine._validate_audio_response(resp_ogg, "TestTTS") == ogg_bytes

    flac_bytes = b"fLaC" + b"\x00" * 80
    resp_flac = SimpleNamespace(headers={"Content-Type": "text/plain"}, content=flac_bytes)
    assert tts_engine._validate_audio_response(resp_flac, "TestTTS") == flac_bytes

    m4a_bytes = b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 64
    resp_m4a = SimpleNamespace(headers={"Content-Type": "text/plain"}, content=m4a_bytes)
    assert tts_engine._validate_audio_response(resp_m4a, "TestTTS") == m4a_bytes


def test_validate_audio_response_rejects_text_and_html_errors() -> None:
    resp_html = SimpleNamespace(
        headers={"Content-Type": "text/html"},
        content=b"<html><body>502 Bad Gateway" + b" " * 80 + b"</body></html>",
    )
    with pytest.raises(tts_engine._PermanentTTSError):
        tts_engine._validate_audio_response(resp_html, "TestTTS")

    resp_json_text = SimpleNamespace(
        headers={"Content-Type": "text/plain"},
        content=b'{"error": "invalid voice_id", "code": 400}' + b" " * 40,
    )
    with pytest.raises(tts_engine._PermanentTTSError):
        tts_engine._validate_audio_response(resp_json_text, "TestTTS")

    # Too short (< 64 bytes) even with magic header must still be rejected
    resp_short = SimpleNamespace(headers={"Content-Type": "text/plain"}, content=b"ID3short")
    with pytest.raises(tts_engine._PermanentTTSError):
        tts_engine._validate_audio_response(resp_short, "TestTTS")
