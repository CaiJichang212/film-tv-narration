# Changelog

All notable changes to **NarratoAI Film & TV Narration** are documented in this file.

## v3.0.0 — Single-Source Core, Lazy CLI & Anti-Degradation Prose Architecture
- **Single-Source Pure-Stdlib Core (`narration_core/`) & Zipapp Worker Runtime (`.narratoai/wt.pyz`)**: Replaced the duplicated 4,611-line `worker_tools_template.py` with a modular `narration_core/` package compiled into a zero-approval `<work_dir>/.narratoai/wt.pyz` zipapp staged alongside `<work_dir>/_workers/*.md`.
- **Thin Lazy CLI Router (`cli_commands/`)**: Split the 7,977-line monolithic `film_narration_cli.py` into a 156-line lazy router + modular `cli_commands/` subpackages, cutting `film-narration --help` cold-start latency by **56%** (`122 ms → 54 ms`).
- **Modular Worker Contracts (`references/workers/`) & Ghost Subagent Retirement**: Replaced the monolithic `prompt-templates.md` (and brittle hardcoded line-range tables) and 4 orphan `agents/film-*.md` files with `_worker_base.md` + 9 role contracts in `skills/film-tv-narration/references/workers/`.
- **Anti-Degradation Prose Slimming**: Cut `rules/AGENTS.md` by >90% (`≤ 1,200 B`), `SKILL.md` by >70% (`≤ 13,500 B`, top-80-line Stage 0–6 decision tree, explicit `Use when` / `Do NOT use when` trigger boundaries), and trimmed L3 references to strict 1-hop leaves.
- **CLI & Media Upgrades**: Added `transcribe --align-ass` / `--align-output` for censored 25fps DP bilingual `.ass` alignment, `calibrate-subtitles --piecewise-on-cut`, `assemble-vf-report --auto-plan-recheck-dir`, `render` VF preflight gate (`--require-vf` / `--skip-vf-gate`), mandatory script validation by default on `render` / `export-jianying` (escape `--skip-validate`; `--dry-run` report-only), `export-jianying --skip-text-if-burned`, `series-profile --upscale`, and defaults flipped to ON for `--compact` JSON output (escape `--verbose`) and `stage1-prep --auto-align-srt` (escape `--no-auto-align-srt`).

## v2.14.0 — End-to-End Speedups, Rebalanced Stage 4C Routing & Zero-Friction Workspace Guards
- Retired passive `monitor-*` workers in favor of Coordinator fixed wave deadlines (`batch_spawn_ts + 300s`) + cache-TTL-aligned `240s` `schedule` timers + disk-first `patch_*.json` harvest.
- Rebalanced `plan-recheck` & `vf-fix-*` routing to `>=80%` `Gemini 4 Neon (Medium)` with `WRONG_SCENE`/`LORE` window expansion and timestamp-proportional sheet bisection.
- Added Stage 0 workspace preflight guard, auto-enabled `--auto-bottom-bar` on hardcoded subtitles (`--no-auto-bottom-bar` override), cached MLX Whisper (`whisper-base.en-mlx`/`whisper-large-v3-turbo`), default CP2 session split + mandatory CP3 `run-state save`, tiered pause-weight CPS anti-freeze validation, secret-free TTS cache keys, and cloud-TTS DNS preflight fail-fast.

## v2.13.0 — Reliability Hardening, Anti-Deadlock Swarm & Multi-Episode Parity
- Upgraded to the Strict 2-Turn Worker Barrier (`[shard-done]` alone → `read_board(limit=100)` counting `[shard-done]`/`[blocker]`) and `schedule`-backed watchdogs.
- Unified `spoken_equivalent_chars` & `voice_rate` parity across CLI and media engine; hardened TTS secret redaction, atomic TOML writes, non-MiMo backends (SoulVoice/Qwen3/Doubao/Azure/local cloning), and cache identity.
- Closed multi-episode `stage1-prep`/`plan-recheck --videos`/fuzzy subtitle pairing/`mlx` ASR/`check-patch` `replace_with` gaps.

## v2.12.0 — Zero-Churn Swarm Convergence & Hard Render-QA Gate
- Introduced the Two-Phase `swarm_wait` iron rule, Last-Sibling Monotonic `seq` Barrier, and prominent CP2 `phase_b_handoff.md` handoff (`> 120` clips or `> 80k` context).
- Codified `render-qa: FAIL` as a hard re-render gate auto-switching to `--auto-bottom-bar` (92% top-anchored + `8%` black bottom bar, ~30s re-render via `.tts_cache`); unblocked silent post-dialogue climax timestamps, added `broll_catalog.json`, and `[COPY_HALLUCINATION]` anti-loop tag.

## v2.11.0 — Routing Tier Cost Optimization
- Downgraded visual verification tiers by 1 level while preserving difficulty-adaptive escalation in `slice-verify` and `plan-recheck`.

## v2.10.0 — Opt-In Original-Subtitle Protection & Docs Sync
- Enforced default-OFF original-subtitle protection (`--subtitle-mask` only when explicitly requested, plus `--no-subtitle-mask-all`); upgraded `split-episode` read-only subtitle buffer to `±45s` and added `plan-recheck` `recommended_waves`.

## v2.6.0–v2.9.0 — End-to-End Speedups & Tier-1 Zero-Approval Tools
- Fast Stage 1 keyframe scene detection & outro gap anchors (`v2.6`); Stage 4 deterministic gates, `p10` min-duration parity & anti-false-positive VF parser (`v2.7`); zero-drift fast contact-sheet extraction, 4K bilingual subtitle mask (`OST=1` default skip) & `--tts-cache-dir auto` resilient TTS cache (`v2.8`); Tier-1 sandbox zero-approval tools & Phase B handoff overrides (`v2.9`).

## v2.5.0 — Difficulty-Adaptive Visual Evaluation
- Upgraded Evaluation & QA visual workers with difficulty-adaptive thinking levels driven by `slice-verify` and `plan-recheck`.

## v2.4.0 — Subtitle Sync Audit & FPS Drift Calibration
- Added `audit-subtitles`, `calibrate-subtitles`, and `detect-srt-offset` (300–3000 Hz speech-band FFT) to fix `1.001x` (`24 ↔ 23.976 fps`) drift, platform cuts, and `UTF-16`/`GBK` encodings.

## v2.1.0–v2.3.0 — Speedup & Quality Gate Packs (P0/P1/P2)
- Silent Batch Convergence, sandbox-tiered helper execution, single-pass parallel subtitle burn-in, `series_profile.json` continuity, dual-CPS anti-freeze gate, and `id_remap.json` patch safety.

## v2.0.0 — Packaging-First (Stage 2.5)
- Introduced packaging methodology, `lint-packaging` deterministic scoring, and cover base-frame extraction merged into Checkpoint 1.

## v1.3.0–v1.5.0 — Long-Episode Stability & Smart Alignment
- Anti-stall governance, Phase A → B dual-session handoff (`run_state.json`), IDF semantic-anchor 2/4 sharding, and LPT visual shard bin-packing.

## v1.0.0–v1.2.0 — Standalone Foundation
- Pure FFmpeg media pipeline, Stage 4 visual scene verification & micro-window repair loop, and Stage 5 `sync_audit` + `render-qa`.
