#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Layer 1 P1 Governance Lints (<0.5s, zero network, 8 static gates + self-tests).

1. No test_*.py inside skills/
2. narration_core/ stdlib-only imports, zero __file__ AST refs, & Python 3.9 AST compat
3. Doc byte, line, max-line-length, full references/ coverage, strict 1-hop L3 depth, & worker runtime staging
4. All docs CLI & wt.pyz / <WT> / $WT subcommand + per-subcommand --flag parity against live parsers
5. SKILL.md frontmatter triggers & anti-shadowing, zero subagent/swarm shadowing, retired agents/, 1:1 worker role parity
6. E2E secret redaction + .gitignore *.env + git ls-files zero secret/personal-path leaks
7. Dynamic version parity (plugin.json == pyproject.toml == narration_core)
8. Load-bearing guardrail presence across SKILL.md, model-routing.md, and worker contracts
9. Negative self-tests proving the live gate helpers catch injected defects
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = PLUGIN_ROOT / "skills"
SKILL_DIR = SKILLS_DIR / "film-tv-narration"
SCRIPTS_DIR = SKILL_DIR / "scripts"
NARRATION_CORE_DIR = SCRIPTS_DIR / "narration_core"
REFS_DIR = SKILL_DIR / "references"
WORKERS_DIR = REFS_DIR / "workers"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import film_narration_cli as cli_mod  # noqa: E402
import tts_engine as tts_mod  # noqa: E402
import voice_profile as vp_mod  # noqa: E402
from narration_core import NARRATION_CORE_VERSION  # noqa: E402
from narration_core import cli_stdlib as nc_cli  # noqa: E402
from narration_core import voice_reader as nc_vr  # noqa: E402
from narration_core.zipapp_builder import stage_worker_runtime  # noqa: E402

_PY310_PLUS_STDLIB = {"tomllib", "annotationlib", "compression"}

_INVOCATION_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_/-])(?P<tool>film-narration)|(?P<wt>wt\.pyz|<WT>|\$WT))\s+(?P<subcmd>[a-z][a-z0-9-]+)"
)
_FLAG_RE = re.compile(r"(?<![A-Za-z0-9-])(--[a-z][a-z0-9-]+)")
_SPAN_STOP_RE = re.compile(
    r"[\n`\|→;]|(?<![A-Za-z0-9_/-])film-narration\s+|(?:wt\.pyz|<WT>|\$WT)\s+"
)
_IGNORED_SUBCMDS = {"subcmd", "cmd", "command", "help", "version"}
_IGNORED_FLAGS = {"--flag", "--flags", "--opt", "--option"}


# ---------------------------------------------------------------------------
# Reusable Pure Gate Helpers (shared by live repo tests & negative self-tests)
# ---------------------------------------------------------------------------

def _collect_subcommand_flags(parser: argparse.ArgumentParser) -> dict[str, set[str]]:
    """Return `{subcmd: {--long-flags}}` including top-level flags (e.g. `--help`)."""
    top_flags: set[str] = set()
    for action in parser._actions:
        for opt in action.option_strings:
            if opt.startswith("--"):
                top_flags.add(opt)

    def _gather_parser_flags(p: argparse.ArgumentParser, inherited: set[str]) -> set[str]:
        flags = set(inherited)
        for act in p._actions:
            for opt in act.option_strings:
                if opt.startswith("--"):
                    flags.add(opt)
            if isinstance(act, argparse._SubParsersAction):
                for nested in act.choices.values():
                    flags.update(_gather_parser_flags(nested, set()))
        return flags

    result: dict[str, set[str]] = {}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, subp in action.choices.items():
                result[name] = _gather_parser_flags(subp, top_flags)
    return result


def _handler_catches_import_error(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    names: set[str] = set()
    for node in ast.walk(handler.type):
        if isinstance(node, ast.Name):
            names.add(node.id)
    return bool(names & {"ImportError", "ModuleNotFoundError", "Exception"})


def _annotation_has_bitor(node: ast.AST | None) -> bool:
    if node is None:
        return False
    for sub in ast.walk(node):
        if isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr):
            return True
    return False


def _check_narration_core_py39_compat(core_dir: Path) -> list[str]:
    """Check all `.py` files under `core_dir` for Python 3.9 AST compatibility."""
    violations: list[str] = []
    match_cls = getattr(ast, "Match", None)

    for py_file in sorted(core_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))

        has_future_annotations = any(
            isinstance(stmt, ast.ImportFrom)
            and stmt.module == "__future__"
            and any(alias.name == "annotations" for alias in stmt.names)
            for stmt in tree.body
        )

        # Collect AST nodes inside `try: ... except (ImportError, ModuleNotFoundError): ...`
        guarded_import_ids: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Try) and any(
                _handler_catches_import_error(h) for h in node.handlers
            ):
                for body_stmt in node.body:
                    for sub in ast.walk(body_stmt):
                        if isinstance(sub, (ast.Import, ast.ImportFrom)):
                            guarded_import_ids.add(id(sub))

        for node in ast.walk(tree):
            lineno = getattr(node, "lineno", 0)
            if match_cls is not None and isinstance(node, match_cls):
                violations.append(f"{py_file.name}:{lineno}: Python 3.10+ match/case statement")

            if isinstance(node, ast.Call):
                func = node.func
                kw_names = {kw.arg for kw in node.keywords if kw.arg}
                if isinstance(func, ast.Name) and func.id == "zip" and "strict" in kw_names:
                    violations.append(f"{py_file.name}:{lineno}: Python 3.10+ zip(..., strict=...)")
                is_dataclass = (
                    (isinstance(func, ast.Name) and func.id == "dataclass")
                    or (isinstance(func, ast.Attribute) and func.attr == "dataclass")
                )
                if is_dataclass and (kw_names & {"slots", "kw_only"}):
                    bad_kws = sorted(kw_names & {"slots", "kw_only"})
                    violations.append(
                        f"{py_file.name}:{lineno}: Python 3.10+ dataclass({', '.join(bad_kws)}=...)"
                    )

            if not has_future_annotations:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    ann_nodes = [node.returns] + [
                        a.annotation
                        for a in (
                            list(node.args.posonlyargs)
                            + list(node.args.args)
                            + list(node.args.kwonlyargs)
                            + ([node.args.vararg] if node.args.vararg else [])
                            + ([node.args.kwarg] if node.args.kwarg else [])
                        )
                    ]
                    if any(_annotation_has_bitor(ann) for ann in ann_nodes):
                        violations.append(
                            f"{py_file.name}:{lineno}: PEP 604 `|` union in annotation without `from __future__ import annotations`"
                        )
                elif isinstance(node, ast.AnnAssign) and _annotation_has_bitor(node.annotation):
                    violations.append(
                        f"{py_file.name}:{lineno}: PEP 604 `|` union in AnnAssign without `from __future__ import annotations`"
                    )

            if isinstance(node, ast.Import) and id(node) not in guarded_import_ids:
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in _PY310_PLUS_STDLIB:
                        violations.append(
                            f"{py_file.name}:{lineno}: unguarded Python 3.10+ stdlib import `{root}`"
                        )
            elif (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module
                and id(node) not in guarded_import_ids
            ):
                root = node.module.split(".")[0]
                if root in _PY310_PLUS_STDLIB:
                    violations.append(
                        f"{py_file.name}:{lineno}: unguarded Python 3.10+ stdlib import `{root}`"
                    )

    return violations


def _check_single_doc_budget(
    rel: str,
    raw_bytes: bytes,
    max_bytes: int,
    max_lines: int,
    max_line_len: int | None,
) -> list[str]:
    """Validate byte size, line count, and optional max line length for a single doc."""
    violations: list[str] = []
    lines = raw_bytes.decode("utf-8").splitlines()
    if len(raw_bytes) > max_bytes:
        violations.append(f"{rel}: {len(raw_bytes)} B > {max_bytes} B")
    if len(lines) > max_lines:
        violations.append(f"{rel}: {len(lines)} lines > {max_lines} lines")
    if max_line_len is not None:
        longest = max((len(ln) for ln in lines), default=0)
        if longest > max_line_len:
            violations.append(f"{rel}: max line len {longest} > {max_line_len}")
    return violations


def _check_doc_budgets(
    budgets: list[tuple[Path, int, int, int | None]],
    *,
    plugin_root: Path = PLUGIN_ROOT,
) -> list[str]:
    """Validate byte, line, and max-line-length budgets across a list of docs."""
    violations: list[str] = []
    for path, max_bytes, max_lines, max_line_len in budgets:
        if not path.exists():
            violations.append(f"Missing required doc: {path}")
            continue
        rel = str(path.relative_to(plugin_root))
        violations.extend(
            _check_single_doc_budget(rel, path.read_bytes(), max_bytes, max_lines, max_line_len)
        )
    return violations


def _check_cli_and_wt_flag_parity(
    doc_items: list[tuple[str, str]],
    cli_flags: dict[str, set[str]],
    wt_flags: dict[str, set[str]],
) -> list[str]:
    """Validate all `film-narration`, `wt.pyz`, `<WT>`, and `$WT` subcommands & `--flags`."""
    issues: list[str] = []
    for rel, text in doc_items:
        for m in _INVOCATION_RE.finditer(text):
            is_cli = m.group("tool") is not None
            sub = m.group("subcmd")
            if sub in _IGNORED_SUBCMDS:
                continue
            table = cli_flags if is_cli else wt_flags
            kind = "film-narration" if is_cli else m.group("wt")
            if sub not in table:
                issues.append(f"{rel}: unknown `{kind} {sub}`")
                continue
            rest = text[m.end() :]
            stop_match = _SPAN_STOP_RE.search(rest)
            span = rest[: stop_match.start()] if stop_match else rest
            for fm in _FLAG_RE.finditer(span):
                flag = fm.group(1)
                if flag in _IGNORED_FLAGS:
                    continue
                if flag not in table[sub]:
                    issues.append(f"{rel}: unknown flag `{flag}` on `{kind} {sub}`")
    return issues


def _extract_frontmatter_description(fm: str) -> str | None:
    lines = fm.splitlines()
    for idx, line in enumerate(lines):
        m = re.match(r"^description\s*:\s*(.*)$", line)
        if not m:
            continue
        val = m.group(1).strip()
        if val in {">", ">-", "|", "|-"}:
            block_lines: list[str] = []
            for next_line in lines[idx + 1 :]:
                if re.match(r"^[A-Za-z0-9_-]+\s*:", next_line):
                    break
                if next_line.strip():
                    block_lines.append(next_line.strip())
            sep = " " if val.startswith(">") else "\n"
            return sep.join(block_lines)
        return val.strip("\"'")
    return None


def _check_frontmatter_and_shadowing(skill_text: str) -> list[str]:
    """Validate SKILL.md YAML frontmatter triggers, size budget, and anti-shadowing rules."""
    violations: list[str] = []
    fm_match = re.match(r"^---\n(.*?)\n---", skill_text, re.S)
    if fm_match is None:
        return ["SKILL.md missing YAML frontmatter"]
    fm = fm_match.group(1)

    if re.search(r"disable-model-invocation\s*:\s*true", fm, re.I):
        violations.append("SKILL.md must NOT set disable-model-invocation: true")

    desc = _extract_frontmatter_description(fm)
    if not desc:
        return violations + ["SKILL.md frontmatter missing description"]

    desc_bytes = len(desc.encode("utf-8"))
    if desc_bytes > 700:
        violations.append(f"SKILL.md description too long: {desc_bytes} B > 700 B")

    if "Use when" not in desc:
        violations.append("SKILL.md frontmatter missing 'Use when' trigger")
    if "Do NOT use when" not in desc:
        violations.append("SKILL.md frontmatter missing 'Do NOT use when' negative trigger")
    else:
        neg_part = desc.split("Do NOT use when", 1)[1].lstrip(": ").strip()
        neg_part = re.split(r"\bUse when\s*:", neg_part, maxsplit=1)[0].strip().rstrip(".")
        clauses = [
            c.strip(" .")
            for c in re.split(r"\s*(?:,|;|\bor\b)\s*", neg_part, flags=re.I)
            if c.strip(" .")
        ]
        if len(clauses) < 2:
            violations.append(
                f"SKILL.md 'Do NOT use when' must contain >= 2 distinct exclusion clauses, found {len(clauses)}: {clauses}"
            )

    use_when_segment = desc.split("Do NOT use when", 1)[0]
    if re.search(r"Use when:[^\n]*\bany\s+(?:video|ffmpeg|subtitle|tts)\b", use_when_segment, re.I):
        violations.append(
            "SKILL.md 'Use when' contains unanchored generic trigger-stealing pattern (`any video/ffmpeg/subtitle/tts`)"
        )

    return violations


# ---------------------------------------------------------------------------
# Gate 1: No test files inside skills/
# ---------------------------------------------------------------------------

def test_no_test_files_inside_skills_dir():
    stray = sorted(str(p.relative_to(PLUGIN_ROOT)) for p in SKILLS_DIR.rglob("test_*.py"))
    assert stray == [], f"Found misplaced test files under skills/: {stray}"


# ---------------------------------------------------------------------------
# Gate 2: narration_core/ stdlib-only, zero __file__, & Python 3.9 AST compat
# ---------------------------------------------------------------------------

def test_narration_core_stdlib_only_and_no_file_repo_lookup():
    py_files = sorted(NARRATION_CORE_DIR.glob("*.py"))
    assert len(py_files) >= 8, f"Expected >=8 modules in narration_core/, found {len(py_files)}"

    allowed_roots = set(sys.stdlib_module_names) | {"narration_core"}
    bad_imports: list[tuple[str, str]] = []
    file_refs: list[tuple[str, int]] = []

    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root not in allowed_roots:
                        bad_imports.append((py_file.name, root))
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                root = node.module.split(".")[0]
                if root not in allowed_roots:
                    bad_imports.append((py_file.name, root))
            elif isinstance(node, ast.Name) and node.id == "__file__":
                file_refs.append((py_file.name, getattr(node, "lineno", 0)))

    assert bad_imports == [], f"Non-stdlib imports in narration_core/: {bad_imports}"
    assert file_refs == [], f"Forbidden __file__ references in narration_core/: {file_refs}"

    py39_violations = _check_narration_core_py39_compat(NARRATION_CORE_DIR)
    assert py39_violations == [], "Python 3.9 compatibility violations in narration_core/:\n  " + "\n  ".join(
        py39_violations
    )


# ---------------------------------------------------------------------------
# Gate 3: Doc byte/line/max-line budgets, full refs coverage, 1-hop L3, & staging
# ---------------------------------------------------------------------------

def test_doc_byte_line_and_hop_budgets(tmp_path: Path):
    budgets: list[tuple[Path, int, int, int | None]] = [
        (PLUGIN_ROOT / "rules" / "AGENTS.md", 1_500, 20, 300),
        (SKILL_DIR / "SKILL.md", 13_500, 110, 240),
        (REFS_DIR / "model-routing.md", 3_500, 45, 250),
        (REFS_DIR / "troubleshooting-and-best-practices.md", 6_800, 50, None),
        (REFS_DIR / "packaging-methodology.md", 6_600, 65, 250),
        (REFS_DIR / "voice-config.md", 3_800, 75, 250),
    ]
    violations = _check_doc_budgets(budgets, plugin_root=PLUGIN_ROOT)

    # Every top-level references/*.md must be explicitly budgeted
    budgeted_paths = {p.resolve() for p, *_ in budgets}
    unbudgeted_refs = sorted(
        str(p.relative_to(PLUGIN_ROOT))
        for p in REFS_DIR.glob("*.md")
        if p.resolve() not in budgeted_paths
    )
    if unbudgeted_refs:
        violations.append(f"Unbudgeted references/*.md files: {unbudgeted_refs}")

    worker_files = sorted(WORKERS_DIR.glob("*.md"))
    assert len(worker_files) == 10, f"Expected 10 files in references/workers/, found {len(worker_files)}"
    for wf in worker_files:
        wlines = wf.read_text(encoding="utf-8").splitlines()
        if len(wlines) > 45:
            violations.append(f"{wf.relative_to(PLUGIN_ROOT)}: {len(wlines)} lines > 45 lines")

    # Strict 1-hop L3 depth: top-level references/*.md must not link to sibling references/*.md (except workers/)
    sibling_names = {p.name for p in REFS_DIR.glob("*.md")}
    link_re = re.compile(r"\]\(([^)]+)\)")
    for ref_doc in sorted(REFS_DIR.glob("*.md")):
        text = ref_doc.read_text(encoding="utf-8")
        for m in link_re.finditer(text):
            target = m.group(1).strip()
            if "workers/" in target:
                continue
            target_base = target.split("#", 1)[0].split("/")[-1]
            if target_base in sibling_names and target_base != ref_doc.name:
                violations.append(
                    f"L3 multi-hop link in {ref_doc.relative_to(PLUGIN_ROOT)} -> {target}"
                )

    # P1-B staging check: every references/<name>.md or _workers/<name>.md referenced in workers/ must be staged
    stage_worker_runtime(tmp_path, workers_src_dir=WORKERS_DIR)
    staged_workers_dir = tmp_path / "_workers"
    worker_ref_re = re.compile(r"(?:references|_workers)/([A-Za-z0-9._-]+\.md)")
    referenced_docs: set[str] = set()
    for wf in worker_files:
        for m in worker_ref_re.finditer(wf.read_text(encoding="utf-8")):
            referenced_docs.add(m.group(1))
    assert "packaging-methodology.md" in referenced_docs, (
        "Expected packaging-methodology.md to be referenced by references/workers/*.md"
    )
    for ref_name in sorted(referenced_docs):
        if not (staged_workers_dir / ref_name).is_file():
            violations.append(
                f"Worker-referenced doc `{ref_name}` missing from staged `_workers/` directory"
            )

    assert violations == [], "Doc budget / hop / staging violations:\n  " + "\n  ".join(violations)


# ---------------------------------------------------------------------------
# Gate 4: All docs CLI & wt.pyz / <WT> / $WT subcommand + flag parity
# ---------------------------------------------------------------------------

def test_all_docs_cli_and_wt_flag_parity():
    cli_flags = _collect_subcommand_flags(cli_mod.build_parser())
    wt_flags = _collect_subcommand_flags(nc_cli.build_parser())

    doc_files: list[Path] = []
    doc_files.extend(sorted((PLUGIN_ROOT / "rules").glob("*.md")))
    doc_files.extend(sorted(SKILLS_DIR.rglob("*.md")))
    doc_files.extend(sorted(PLUGIN_ROOT.glob("README*.md")))

    doc_items = [
        (str(doc.relative_to(PLUGIN_ROOT)), doc.read_text(encoding="utf-8"))
        for doc in doc_files
    ]
    issues = _check_cli_and_wt_flag_parity(doc_items, cli_flags, wt_flags)
    assert issues == [], "Unknown CLI/wt.pyz subcommands or flags in docs:\n  " + "\n  ".join(issues)


# ---------------------------------------------------------------------------
# Gate 5: Frontmatter triggers, anti-shadowing, retired agents/, 1:1 worker parity
# ---------------------------------------------------------------------------

def test_frontmatter_and_shadowing_lint():
    skill_text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    fm_violations = _check_frontmatter_and_shadowing(skill_text)
    assert fm_violations == [], "Frontmatter / anti-shadowing violations:\n  " + "\n  ".join(fm_violations)

    # Retired agents/ directory must have zero files
    agents_dir = PLUGIN_ROOT / "agents"
    if agents_dir.exists():
        leftover_agents = [str(p.relative_to(PLUGIN_ROOT)) for p in agents_dir.rglob("*") if p.is_file()]
        assert leftover_agents == [], f"Retired agents/ still has files: {leftover_agents}"

    # Zero subagent: true files referencing post_message
    for md in PLUGIN_ROOT.rglob("*.md"):
        if any(part in {".git", ".venv", "tests", "docs"} for part in md.relative_to(PLUGIN_ROOT).parts):
            continue
        txt = md.read_text(encoding="utf-8")
        m = re.match(r"^---\n(.*?)\n---", txt, re.S)
        if m and re.search(r"subagent\s*:\s*true", m.group(1), re.I):
            assert "post_message" not in txt, f"subagent: true file {md} must not reference post_message"

    # 1:1 role parity between references/workers/ (9 roles excluding _worker_base.md) and model-routing.md
    role_files = sorted(p for p in WORKERS_DIR.glob("*.md") if p.name != "_worker_base.md")
    assert len(role_files) == 9, f"Expected 9 worker role files, found {[p.name for p in role_files]}"
    routing_text = (REFS_DIR / "model-routing.md").read_text(encoding="utf-8")
    missing_roles = [p.stem for p in role_files if p.stem not in routing_text]
    assert missing_roles == [], f"Worker roles missing from model-routing.md: {missing_roles}"


# ---------------------------------------------------------------------------
# Gate 6: Secret redaction & git hygiene
# ---------------------------------------------------------------------------

def test_secret_redaction_and_git_hygiene(tmp_path: Path):
    # 1. E2E secret redaction across voice_reader, voice_profile, and tts_engine URL scrubber
    secret_key = "sk-live-secret-token-9876543210abcdef"
    prof_path = tmp_path / "voice_config.toml"
    prof_path.write_text(
        f'[active]\ntts_engine = "mimo_tts"\nvoice_name = "白桦"\n\n'
        f'[engines.mimo_tts]\napi_key = "{secret_key}"\naccess_token = "tok-secret-99999999"\n',
        encoding="utf-8",
    )
    payload = nc_vr.build_voice_config_show_payload(profile=str(prof_path), mimo_env=str(tmp_path / "missing.env"))
    serialized = json.dumps(payload, ensure_ascii=False)
    assert secret_key not in serialized
    assert "tok-secret-99999999" not in serialized

    vp_redacted = vp_mod.redact_profile({"engines": {"mimo_tts": {"api_key": secret_key, "credential": "cred-secret-xyz"}}})
    vp_ser = json.dumps(vp_redacted, ensure_ascii=False)
    assert secret_key not in vp_ser
    assert "cred-secret-xyz" not in vp_ser

    raw_url = "https://user:superpass@tts.example.com/v1/synth?api_key=sk-secret999&token=abc123&voice=x"
    redacted_url = tts_mod._redact_urls_in_text(f"HTTP 500 for {raw_url}")
    assert "superpass" not in redacted_url
    assert "sk-secret999" not in redacted_url
    assert "abc123" not in redacted_url

    # 2. .gitignore ignores *.env
    gitignore_txt = (PLUGIN_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "*.env" in gitignore_txt or "mimo_tts.env" in gitignore_txt

    # 3. git ls-files zero .env, sk-, AIza, or /Users/<user>/ leaks outside tests/
    proc = subprocess.run(
        ["git", "ls-files"],
        cwd=str(PLUGIN_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    tracked = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    leaks: list[str] = []
    secret_re = re.compile(r"(?:sk-[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_-]{20,}|/Users/(?!<)[A-Za-z0-9._-]+/)")
    for rel in tracked:
        if rel.endswith(".env") and not rel.endswith(".env.example"):
            leaks.append(f"Tracked .env file: {rel}")
            continue
        if rel.startswith("tests/"):
            continue
        p = PLUGIN_ROOT / rel
        if not p.is_file() or p.suffix not in {".py", ".md", ".json", ".toml", ".yml", ".yaml", ".sh", ".example"}:
            continue
        content = p.read_text(encoding="utf-8", errors="ignore")
        m = secret_re.search(content)
        if m:
            leaks.append(f"Potential secret/path leak in {rel}: {m.group(0)[:24]}...")

    assert leaks == [], "Git hygiene leaks detected:\n  " + "\n  ".join(leaks)


# ---------------------------------------------------------------------------
# Gate 7: Dynamic version parity (plugin.json == pyproject.toml == narration_core)
# ---------------------------------------------------------------------------

def test_version_parity_dynamic():
    plugin_ver = json.loads((PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
    pyproject_raw = (PLUGIN_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    if tomllib is not None:
        pyproject_ver = tomllib.loads(pyproject_raw)["project"]["version"]
    else:
        m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject_raw, re.M)
        assert m is not None
        pyproject_ver = m.group(1)

    assert plugin_ver == pyproject_ver == NARRATION_CORE_VERSION


# ---------------------------------------------------------------------------
# Gate 8: Lightweight Load-Bearing Guardrail Presence (P2-3 + Decision #2)
# ---------------------------------------------------------------------------

def test_load_bearing_guardrail_presence():
    skill_text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "render_gates.all_passed" in skill_text
    assert "Zero-Image" in skill_text
    assert "hook ≥ 70" not in skill_text
    assert "hook >= 70" not in skill_text

    copywriter_text = (WORKERS_DIR / "copywriter.md").read_text(encoding="utf-8")
    assert "keep_secret" in copywriter_text
    assert "Three Redlines" in copywriter_text

    worker_base_text = (WORKERS_DIR / "_worker_base.md").read_text(encoding="utf-8")
    assert "/tmp/" in worker_base_text

    vf_fix_text = (WORKERS_DIR / "vf-fix.md").read_text(encoding="utf-8")
    assert 'NEVER write "(do not block)"' in vf_fix_text

    routing_text = (REFS_DIR / "model-routing.md").read_text(encoding="utf-8")
    assert "Gemini 4 Neon" in routing_text
    assert re.search(r"Claude[^\n]*excluded", routing_text, re.I)


# ---------------------------------------------------------------------------
# Gate Self-Tests: Prove live gate helpers catch injected defects
# ---------------------------------------------------------------------------

def test_governance_gates_catch_injected_defects(tmp_path: Path):
    cli_flags = _collect_subcommand_flags(cli_mod.build_parser())
    wt_flags = _collect_subcommand_flags(nc_cli.build_parser())

    # Defect 1: fake flags on a valid `film-narration` subcommand -> caught by Gate 4
    d1 = _check_cli_and_wt_flag_parity(
        [("fake.md", "Run `film-narration render --totally-fake-flag 1 --also-fake`")],
        cli_flags,
        wt_flags,
    )
    assert any("--totally-fake-flag" in msg for msg in d1), f"Gate 4 missed --totally-fake-flag: {d1}"
    assert any("--also-fake" in msg for msg in d1), f"Gate 4 missed --also-fake: {d1}"

    # Defect 2: bogus `<WT>` subcommand -> caught by Gate 4
    d2 = _check_cli_and_wt_flag_parity(
        [("fake.md", "Run `<WT> bogus-subcmd --x`")],
        cli_flags,
        wt_flags,
    )
    assert any("bogus-subcmd" in msg for msg in d2), f"Gate 4 missed `<WT> bogus-subcmd`: {d2}"

    # Defect 3: bogus `wt.pyz` subcommand -> caught by Gate 4
    d3 = _check_cli_and_wt_flag_parity(
        [("fake.md", "Run `python3 <W>/.narratoai/wt.pyz not-a-cmd`")],
        cli_flags,
        wt_flags,
    )
    assert any("not-a-cmd" in msg for msg in d3), f"Gate 4 missed `wt.pyz not-a-cmd`: {d3}"

    # Defect 4: 300-char line in SKILL.md -> caught by Gate 3 (max_line_len=240)
    d4 = _check_single_doc_budget(
        "skills/film-tv-narration/SKILL.md",
        ("x" * 300 + "\n").encode("utf-8"),
        max_bytes=13_500,
        max_lines=110,
        max_line_len=240,
    )
    assert any("max line len 300 > 240" in msg for msg in d4), f"Gate 3 missed 300-char line: {d4}"

    # Defect 5: generic trigger-stealing frontmatter without proper Do NOT use when -> caught by Gate 5
    bad_skill = (
        "---\n"
        "name: film-tv-narration\n"
        "description: >-\n"
        "  Use when: the user asks for any video, ffmpeg, subtitle, TTS task.\n"
        "---\n"
        "# Body\n"
    )
    d5 = _check_frontmatter_and_shadowing(bad_skill)
    assert any("Do NOT use when" in msg for msg in d5), f"Gate 5 missed missing Do NOT use when: {d5}"
    assert any("trigger-stealing" in msg for msg in d5), f"Gate 5 missed trigger-stealing pattern: {d5}"

    # Bonus: Python 3.9 AST gate catches 3.10+ features in narration_core/
    bad_core = tmp_path / "bad_core"
    bad_core.mkdir()
    (bad_core / "py310_sample.py").write_text(
        "import tomllib\n"
        "from dataclasses import dataclass\n"
        "@dataclass(slots=True)\n"
        "class Foo:\n"
        "    x: int | str\n"
        "def f(a, b):\n"
        "    return list(zip(a, b, strict=True))\n",
        encoding="utf-8",
    )
    d6 = _check_narration_core_py39_compat(bad_core)
    assert any("tomllib" in msg for msg in d6), f"Gate 2 missed unguarded tomllib: {d6}"
    assert any("slots" in msg for msg in d6), f"Gate 2 missed dataclass(slots=True): {d6}"
    assert any("PEP 604" in msg for msg in d6), f"Gate 2 missed PEP 604 union without future import: {d6}"
    assert any("zip(..., strict=...)" in msg for msg in d6), f"Gate 2 missed zip(strict=...): {d6}"
