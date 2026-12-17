#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Pure-stdlib zipapp packager and modular worker-contract stager.

Packs `narration_core/` into `<work_dir>/.narratoai/wt.pyz` via stdlib `zipapp`
with deterministic SHA-256 skip-if-unchanged caching, and stages
`references/workers/*.md` into `<work_dir>/_workers/`.
Never emits legacy `_worker_tools.py` or `_prompt_templates.md`.
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
import shutil
import tempfile
import zipapp
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

_WORKER_SIBLING_REF_RE = re.compile(r"(?:references|_workers)/([A-Za-z0-9._-]+\.md)")


def _resolve_core_src_dir(core_src_dir: Optional[str | Path]) -> Path:
    if core_src_dir is not None:
        p = Path(core_src_dir).expanduser().resolve()
        if not p.is_dir():
            raise FileNotFoundError(f"narration_core source directory not found: {p}")
        return p
    spec = importlib.util.find_spec("narration_core")
    if spec and spec.submodule_search_locations:
        cand = Path(next(iter(spec.submodule_search_locations))).resolve()
        if cand.is_dir():
            return cand
    raise RuntimeError(
        "Cannot auto-locate narration_core directory (possibly running inside .pyz); pass core_src_dir explicitly."
    )


def _compute_core_sha256(core_dir: Path, interpreter: str) -> str:
    h = hashlib.sha256()
    h.update(f"interpreter={interpreter}\n".encode("utf-8"))
    py_files = sorted(
        p for p in core_dir.rglob("*.py") if "__pycache__" not in p.parts and p.is_file()
    )
    for pf in py_files:
        rel = pf.relative_to(core_dir).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(pf.read_bytes())
        h.update(b"\x00")
    return h.hexdigest()


def build_wt_pyz(
    target_pyz: str | Path,
    *,
    core_src_dir: Optional[str | Path] = None,
    interpreter: Optional[str] = "/usr/bin/env python3",
) -> Dict[str, Any]:
    """Pack narration_core/ into a compressed .pyz zipapp (SHA-256 skip-if-unchanged)."""
    core_dir = _resolve_core_src_dir(core_src_dir)
    out_pyz = Path(target_pyz).expanduser().resolve()
    out_pyz.parent.mkdir(parents=True, exist_ok=True)
    sha_file = out_pyz.with_name(out_pyz.name + ".sha256")
    interp = interpreter or "/usr/bin/env python3"
    digest = _compute_core_sha256(core_dir, interp)

    if out_pyz.is_file() and sha_file.is_file():
        try:
            existing = sha_file.read_text(encoding="utf-8").strip()
            if existing == digest and zipfile.is_zipfile(out_pyz):
                with zipfile.ZipFile(out_pyz, "r") as zf:
                    if zf.testzip() is None and "narration_core/__main__.py" in zf.namelist():
                        return {
                            "wt_pyz_path": str(out_pyz),
                            "sha256": digest,
                            "rebuilt": False,
                            "size_bytes": out_pyz.stat().st_size,
                        }
        except (OSError, zipfile.BadZipFile):
            pass

    with tempfile.TemporaryDirectory(prefix="narratoai_zipapp_") as tmp_str:
        stage_root = Path(tmp_str)
        pkg_dest = stage_root / "narration_core"
        pkg_dest.mkdir(parents=True, exist_ok=True)
        for pf in sorted(core_dir.rglob("*.py")):
            if "__pycache__" in pf.parts or not pf.is_file():
                continue
            rel = pf.relative_to(core_dir)
            dest = pkg_dest / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pf, dest)

        tmp_pyz = out_pyz.with_name(out_pyz.name + ".tmp")
        if tmp_pyz.exists():
            tmp_pyz.unlink()
        zipapp.create_archive(
            stage_root,
            target=tmp_pyz,
            interpreter=interp,
            main="narration_core.__main__:main",
            compressed=True,
        )
        tmp_pyz.replace(out_pyz)
        sha_file.write_text(digest + "\n", encoding="utf-8")

    return {
        "wt_pyz_path": str(out_pyz),
        "sha256": digest,
        "rebuilt": True,
        "size_bytes": out_pyz.stat().st_size,
    }


def stage_worker_runtime(
    work_dir: str | Path,
    workers_src_dir: Optional[str | Path] = None,
    *,
    core_src_dir: Optional[str | Path] = None,
    interpreter: Optional[str] = "/usr/bin/env python3",
) -> Dict[str, Any]:
    """Stage `<work_dir>/.narratoai/wt.pyz` and `<work_dir>/_workers/*.md`.

    Never emits legacy `_worker_tools.py` or `_prompt_templates.md`.
    """
    wd = Path(work_dir).expanduser().resolve()
    wd.mkdir(parents=True, exist_ok=True)
    pyz_path = wd / ".narratoai" / "wt.pyz"
    pyz_info = build_wt_pyz(pyz_path, core_src_dir=core_src_dir, interpreter=interpreter)

    staged_workers: List[str] = []
    staged_refs: List[str] = []
    workers_out_dir = wd / "_workers"
    if workers_src_dir is not None:
        src_w = Path(workers_src_dir).expanduser().resolve()
        if not src_w.is_dir():
            raise FileNotFoundError(f"Workers source directory not found: {src_w}")
        workers_out_dir.mkdir(parents=True, exist_ok=True)
        staged_names: Set[str] = set()
        referenced_siblings: Set[str] = set()
        for md_file in sorted(src_w.glob("*.md")):
            if not md_file.is_file():
                continue
            dest = workers_out_dir / md_file.name
            src_bytes = md_file.read_bytes()
            if not dest.is_file() or dest.read_bytes() != src_bytes:
                dest.write_bytes(src_bytes)
            staged_workers.append(str(dest))
            staged_names.add(md_file.name)
            for match in _WORKER_SIBLING_REF_RE.finditer(src_bytes.decode("utf-8", errors="replace")):
                referenced_siblings.add(match.group(1))

        refs_parent = src_w.parent.resolve()
        for ref_name in sorted(referenced_siblings):
            if ref_name in staged_names:
                continue
            cand = (refs_parent / ref_name).resolve()
            if cand.parent != refs_parent or not cand.is_file():
                continue
            dest = workers_out_dir / ref_name
            ref_bytes = cand.read_bytes()
            if not dest.is_file() or dest.read_bytes() != ref_bytes:
                dest.write_bytes(ref_bytes)
            staged_workers.append(str(dest))
            staged_refs.append(str(dest))
            staged_names.add(ref_name)

    return {
        "status": "ok",
        "work_dir": str(wd),
        "wt_pyz_path": pyz_info["wt_pyz_path"],
        "wt_pyz_sha256": pyz_info["sha256"],
        "wt_pyz_rebuilt": pyz_info["rebuilt"],
        "wt_pyz_size_bytes": pyz_info["size_bytes"],
        "workers_dir": str(workers_out_dir) if staged_workers else "",
        "staged_workers": staged_workers,
        "staged_refs": staged_refs,
    }
