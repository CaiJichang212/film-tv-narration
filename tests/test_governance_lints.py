#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Layer 1 P1 Governance Lints (<0.5s, zero network, 7 static gates).

1. No test_*.py inside skills/
2. narration_core/ stdlib-only imports & zero __file__ AST references
3. Doc byte, line, max-line-length, and strict 1-hop L3 depth budgets
4. All docs `film-narration <subcmd>` & `wt.pyz <subcmd>` parity against live parsers
5. SKILL.md frontmatter triggers, zero subagent/swarm shadowing, retired agents/, 1:1 worker role parity
6. E2E secret redaction + .gitignore *.env + git ls-files zero secret/personal-path leaks
7. Dynamic version parity (plugin.json == pyproject.toml == narration_core)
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


def _collect_top_subcommands(parser: argparse.ArgumentParser) -> set[str]:
    cmds: set[str] = set()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            cmds.update(action.choices.keys())
    return cmds


# ---------------------------------------------------------------------------
# Gate 1: No test files inside skills/
# ---------------------------------------------------------------------------

def test_no_test_files_inside_skills_dir():
    stray = sorted(str(p.relative_to(PLUGIN_ROOT)) for p in SKILLS_DIR.rglob("test_*.py"))
    assert stray == [], f"Found misplaced test files under skills/: {stray}"


# ---------------------------------------------------------------------------
# Gate 2: narration_core/ stdlib-only & zero __file__ AST references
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


# ---------------------------------------------------------------------------
# Gate 3: Doc byte, line, max-line-length, and strict 1-hop L3 depth budgets
# ---------------------------------------------------------------------------

def test_doc_byte_line_and_hop_budgets():
    budgets: list[tuple[Path, int, int, int | None]] = [
        (PLUGIN_ROOT / "rules" / "AGENTS.md", 1_500, 20, 300),
        (SKILL_DIR / "SKILL.md", 16_000, 250, None),
        (REFS_DIR / "model-routing.md", 4_500, 55, None),
        (REFS_DIR / "troubleshooting-and-best-practices.md", 7_500, 65, None),
    ]
    violations: list[str] = []
    for path, max_bytes, max_lines, max_line_len in budgets:
        assert path.exists(), f"Missing required doc: {path}"
        raw = path.read_bytes()
        lines = raw.decode("utf-8").splitlines()
        if len(raw) > max_bytes:
            violations.append(f"{path.relative_to(PLUGIN_ROOT)}: {len(raw)} B > {max_bytes} B")
        if len(lines) > max_lines:
            violations.append(f"{path.relative_to(PLUGIN_ROOT)}: {len(lines)} lines > {max_lines} lines")
        if max_line_len is not None:
            longest = max((len(ln) for ln in lines), default=0)
            if longest > max_line_len:
                violations.append(f"{path.relative_to(PLUGIN_ROOT)}: max line len {longest} > {max_line_len}")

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

    assert violations == [], "Doc budget / hop violations:\n  " + "\n  ".join(violations)


# ---------------------------------------------------------------------------
# Gate 4: All docs CLI & wt.pyz subcommand parity against live parsers
# ---------------------------------------------------------------------------

def test_all_docs_cli_and_wt_flag_parity():
    cli_cmds = _collect_top_subcommands(cli_mod.build_parser())
    wt_cmds = _collect_top_subcommands(nc_cli.build_parser())

    doc_files: list[Path] = []
    doc_files.extend(sorted((PLUGIN_ROOT / "rules").glob("*.md")))
    doc_files.extend(sorted(SKILLS_DIR.rglob("*.md")))
    doc_files.extend(sorted(PLUGIN_ROOT.glob("README*.md")))

    cli_re = re.compile(r"(?<![A-Za-z0-9_/-])film-narration\s+([a-z][a-z0-9-]+)")
    wt_re = re.compile(r"wt\.pyz\s+([a-z][a-z0-9-]+)")
    ignored_tokens = {"subcmd", "cmd", "command", "help", "version"}

    unknown: list[str] = []
    for doc in doc_files:
        text = doc.read_text(encoding="utf-8")
        rel = doc.relative_to(PLUGIN_ROOT)
        for m in cli_re.finditer(text):
            sub = m.group(1)
            if sub in ignored_tokens:
                continue
            if sub not in cli_cmds:
                unknown.append(f"{rel}: unknown `film-narration {sub}`")
        for m in wt_re.finditer(text):
            sub = m.group(1)
            if sub in ignored_tokens:
                continue
            if sub not in wt_cmds:
                unknown.append(f"{rel}: unknown `wt.pyz {sub}`")

    assert unknown == [], "Unknown CLI/wt.pyz subcommands in docs:\n  " + "\n  ".join(unknown)


# ---------------------------------------------------------------------------
# Gate 5: Frontmatter triggers, zero shadowing, retired agents/, 1:1 worker parity
# ---------------------------------------------------------------------------

def test_frontmatter_and_shadowing_lint():
    skill_text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    fm_match = re.match(r"^---\n(.*?)\n---", skill_text, re.S)
    assert fm_match is not None, "SKILL.md missing YAML frontmatter"
    fm = fm_match.group(1)
    assert "Use when" in fm, "SKILL.md frontmatter missing 'Use when' trigger"
    assert "Do NOT use when" in fm, "SKILL.md frontmatter missing 'Do NOT use when' negative trigger"
    assert not re.search(r"disable-model-invocation\s*:\s*true", fm, re.I), (
        "SKILL.md must NOT set disable-model-invocation: true"
    )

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
