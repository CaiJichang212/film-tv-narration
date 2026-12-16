<div align="center">
  <img src="assets/logo.svg" alt="NarratoAI Film & TV Narration Logo" width="108" />
  <h1>NarratoAI Film &amp; TV Narration</h1>
  <p>
    <strong>Standalone End-to-End Film &amp; TV Narration Plugin for Antigravity — Packaging-First, Gemini 4 Visual QA, and Pure FFmpeg Pipelines</strong>
  </p>

  <p>
    <a href="./README.md">简体中文</a> | <strong>English</strong>
  </p>

  <p>
    <a href="https://github.com/CaiJichang212/film-tv-narration/releases"><img src="https://img.shields.io/badge/Version-v2.14.0-blue?style=flat-square" alt="Version v2.14.0" /></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-orange?style=flat-square" alt="License: PolyForm Noncommercial 1.0.0" /></a>
    <a href="https://github.com/CaiJichang212/film-tv-narration/stargazers"><img src="https://img.shields.io/github/stars/CaiJichang212/film-tv-narration?style=flat-square&logo=github" alt="GitHub Stars" /></a>
    <a href="https://github.com/CaiJichang212/film-tv-narration/network/members"><img src="https://img.shields.io/github/forks/CaiJichang212/film-tv-narration?style=flat-square&logo=git" alt="GitHub Forks" /></a>
    <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
    <img src="https://img.shields.io/badge/Engine-Pure%20FFmpeg-007808?style=flat-square&logo=ffmpeg&logoColor=white" alt="Pure FFmpeg" />
    <img src="https://img.shields.io/badge/Routing-Gemini%204%20Only-8A2BE2?style=flat-square" alt="Gemini 4 Task Routing" />
  </p>

  <p>
    <a href="#-key-features">Features</a> •
    <a href="#-architecture--workflow">Architecture</a> •
    <a href="#-cross-model-task-routing">Model Routing</a> •
    <a href="#-quick-start">Quick Start</a> •
    <a href="#-12-supported-tts-engines">TTS Engines</a> •
    <a href="#-release-highlights">Releases</a> •
    <a href="#-license">License</a>
  </p>
</div>

---

> **TL;DR**: Drop in any local movie or TV episode video (with optional subtitles) and let Antigravity run the complete narration production pipeline — **subtitle sync & FPS drift calibration → deep plot analysis → Packaging-First title/cover/hook strategy → narration copywriting → sharded timestamp matching → pre-render & post-render cross-model visual QA → hardware-accelerated MP4 rendering & Jianying (CapCut) draft export**.

## ✨ Key Features

- **🎬 100% Standalone Pure-FFmpeg Media Engine**: Built-in Python + `ffmpeg`/`ffprobe` pipeline (media probing, zero-drift fast contact-sheet extraction, keyframe scene-cut detection, subtitle calibration & merging, MiMo/FunASR/FireRedASR transcription, deterministic script validation, concurrent audio/video mixing, opt-in 4K bilingual subtitle masking [OFF by default unless explicitly requested; skips `OST=1` by default when enabled], single-pass parallel subtitle burn-in, and Jianying draft export). Ships with `pyproject.toml` and `uv.lock` with **zero dependency on the NarratoAI main repository**.
- **🧠 Gemini 4-Only Task Routing (Zero Claude Quota by Default)**: Runs natively on Antigravity Gemini 4 models and built-in `search_web` (no external LLM or Tavily API keys required), excluding all Claude models (`Claude Sonnet 5.5` / `Claude Opus 5.5`) and `Gemini 4 Carbon` by default. Visual baselines, annotated extraction, standard QA/patching, and Round-1 checks run on `Gemini 4 Neon (Medium)`, while high-difficulty Stage 4B/4C shards and escalated re-QA automatically scale up to `Gemini 4 Neon (High)`.
- **🎯 Packaging-First Strategy (Stage 2.5)**: Locks high-CTR, anti-clickbait titles, complementary cover text & base frames, spoiler redlines, and opening-15s hook promises (`lint-packaging`) **before** copywriting begins, then audits hook fulfillment via `audit-copy --packaging`.
- **⏱️ Full-Episode Subtitle Sync Audit & FPS Drift Calibration (v2.4)**: Pure FFmpeg 300–3000 Hz speech-band envelope + stdlib FFT detects `UTF-16`/`GBK` encodings, constant offsets, linear frame-rate drift (`24 ↔ 23.976 fps` = `1.001x`), and mid-episode platform cuts (`audit-subtitles` / `calibrate-subtitles --auto --verify`), with automatic non-destructive backups and `.ass`/`.ssa` style preservation.
- **👁️ Dual Visual QA Gates (Pre-Render & Post-Render)**:
  - **Pre-Render (Stage 4B/4C)**: Mandatory full-script frame verification (`verify-frames` + `slice-verify`) → adaptive `0.5s / 0.75s / 1.5s` micro-window mismatch clustering & patching (`plan-recheck` + `apply-patches` + `id_remap.json` to prevent ghost ID shifts on clip splits) → `100% (N/N)` pass gate before render.
  - **Post-Render (Stage 5)**: Automated `sync_audit` (A/V stream parity, zero `OST=0` silent tails) + independent `render-qa` visual inspection (CJK glyph legibility, framing, hardcoded-subtitle clearance, subtitle-scene sync).
- **🎙️ Smart Default + 12 Pluggable TTS Engines**: Auto-enables **Xiaomi MiMo TTS** (`mimo-v2.5-tts`) if `config/mimo_tts.env` is present; otherwise falls back to zero-config **Microsoft Edge TTS** out of the box. Switch anytime to Doubao (Volcengine), Qwen3 TTS, Azure Speech, SoulVoice, or local zero-shot voice cloning (IndexTTS / OmniVoice / VoxCPM).
- **⚡ Production-Grade Engineering & Context Hygiene**:
  - **Zero-Image Coordinator & Silent Batch Convergence**: Keeps main Coordinator peak context `< 90k` tokens; automatically saves `run_state.json` and `phase_b_handoff.md` at Checkpoint 2 for seamless Phase A → Phase B dual-session handoff on long episodes.
  - **Tier-1 `_worker_tools.py` Zero-Approval Sandbox Tiering**: Pure-stdlib checks and sharding tools run zero-approval inside the macOS sandbox via `<work_dir>/_worker_tools.py`, while heavy media commands use the bare `film-narration <subcmd>` launcher for single-approval session reuse.
  - **Multi-Episode Continuity & Content-Addressed TTS Cache**: Reuse series-wide framing/voice/actor caches via `series_profile.json` and skip redundant TTS synthesis on revisions via `--tts-cache-dir auto` content-addressed caching (with `--reuse-tts-script` compatibility).

---

## 📐 Architecture & Workflow

A **6-stage pipeline with 3 interactive Human Checkpoints** ensures plot fidelity, strong packaging, and frame-accurate narration before final rendering:

```mermaid
flowchart LR
    S1["Stage 1 Prep\nSync Calibration · Baseline"] --> S2["Stage 2-2.5 Strategy\nPlot Analysis · Packaging"]
    S2 -->|Checkpoint 1| S3["Stage 3 Copywriting\nScript · Hook Audit"]
    S3 -->|Checkpoint 2| S4["Stage 4 Match & QA\nSharded Clips · Visual Judge"]
    S4 -.->|Micro-Patch| S4
    S4 -->|Checkpoint 3| S5["Stage 5 Render\nMP4 · QA · Jianying Draft"]
```

---

## 🧩 Cross-Model Task Routing

Antigravity `swarm` enforces fixed task-level routing, separating **Orchestration & Generation** from **Multimodal Evaluation & QA**:

| Stage / Task | Worker Role | Fixed Target Model | Thinking Level | Responsibility |
| :--- | :--- | :--- | :--- | :--- |
| **Global Orchestration** | `coordinator` | `Orchestrator Gemini 4 Neon` | `High` | Workflow scheduling, CLI coordination, checkpoints (Zero-Image) |
| **Subtitle Cleanup / Translation** | `srt-helper` | `Gemini 4 Hydrogen` | `Low` | Fast ASR typo cleanup & timestamp-preserving translation |
| **Plot Analysis & Web Context** | `plot-analyst` | `Gemini 4 Neon` | `High` | Long-context multi-episode plot analysis + `search_web` grounding |
| **Packaging Strategy** | `packager` | `Gemini 4 Neon` | `High` | High-CTR title/cover psychology, spoiler redlines, 15s hook anchor |
| **Narration Copywriting** | `copywriter` | `Gemini 4 Neon` | `High` | Narrative pacing, hook payoff, and engaging scriptwriting |
| **Sharded Script Matching** | `sm-part-1..4` | `Gemini 4 Neon` | `Medium` | Scene-cut alignment, timestamp matching, OST ratio enforcement |
| **Script Validation Repair** | `script-repairer` | `Gemini 4 Hydrogen` / `Neon` | `Medium` → `High` | Round 1 fast JSON fixes; Round 2–3 escalated re-splits |
| **Stage 1 Visual Baseline** | `vc-boundary` / `vc-overview-*` | `Gemini 4 Neon` | `Medium` | Intro/outro/ad boundaries, hardcoded-subtitle status & offset, overview |
| **Annotated Frame Extraction** | `vc-annotate-*` | `Gemini 4 Neon` | `Medium` | Fine-grained props, on-screen text, actions, and character mapping |
| **Stage 4B Scene Verification** | `vf-check-*` | `Gemini 4 Neon` | `Medium` (auto-`High`) | Fresh zero-history visual-semantic gate, opening-frame priority, leakage check |
| **Stage 4C Mismatch Patching** | `vf-fix-*` | `Gemini 4 Neon` | `Medium` (auto-`High`) | `0.5s/0.75s/1.5s` micro-window constraint solving & `replace_with` splits |
| **Patch Recheck & Render QA** | `vf-recheck-final` / `render-qa` | `Gemini 4 Neon` | `Medium` (`High` on re-QA) | Fresh zero-history verification of patched clips and rendered output |

<details>
<summary><strong>Click to expand: Gemini 4 Neon Adaptive Escalation Criteria</strong></summary>

- **Stage 4B (`slice-verify`) auto-escalates to `High`** (standard shards default to `Medium`) when a shard has frequent flashbacks/non-monotonic jumps (`non_monotonic_jumps >= 3`) or dense short clips (`short_ost0_ratio >= 0.35` with `>= 5` clips under `2.5s`).
- **Stage 4C (`plan-recheck`) auto-escalates to `High`** (`>= 80%` of shards run on `Medium` by default) ONLY when a shard previously failed on `Medium` (Round 2+ retry) OR has `>= 5` clustered mismatches with `footage_deficit_sec > 0` in a dense cross-cut/flashback scene.
- **Rate-Limit Safety**: On `429` or quota limits, workers gracefully fall back down the Gemini 4 cost-safe ladder (`Gemini 4 Neon (High)` → `Gemini 4 Neon (Medium)` → `Gemini 4 Hydrogen (High/Medium)`) without silently switching to Claude models or expensive tiers.

</details>

---

## 🚀 Quick Start

### 1. Prerequisites
- **`ffmpeg`** (including `ffprobe`, e.g. `brew install ffmpeg`)
- **`uv`** (recommended) or **Python 3.11+**

### 2. Install the Plugin

Clone into Antigravity's global plugins directory (recommended) or a workspace `.agents/plugins/` folder:

```bash
# Global installation (recommended)
git clone https://github.com/CaiJichang212/film-tv-narration.git ~/.gemini/config/plugins/narratoai-film-narration

# Initialize standalone virtual environment
cd ~/.gemini/config/plugins/narratoai-film-narration
uv sync

# (Recommended) Symlink short CLI launcher for single-approval session reuse
mkdir -p ~/.local/bin
ln -sf ~/.gemini/config/plugins/narratoai-film-narration/bin/film-narration ~/.local/bin/film-narration
```

### 3. (Optional) Configure Xiaomi MiMo Speech

If you have a MiMo Speech API key (`mimo-v2.5-tts` / `mimo-v2.5-asr`), copy the template (`config/mimo_tts.env` is gitignored):

```bash
cp config/mimo_tts.env.example config/mimo_tts.env
chmod 600 config/mimo_tts.env
# Fill in MIMO_SPEECH_API_KEY inside config/mimo_tts.env
```

> Without a MiMo key, the plugin automatically falls back to zero-config **Microsoft Edge TTS** (`zh-CN-YunxiNeural`).

### 4. Start Creating in Antigravity

Simply prompt Antigravity in natural language:
- *"Create an 800-word Chinese narration video for `/path/to/movie.mp4` with 30% original sound ratio."*
- *"Audit and calibrate subtitle sync & FPS drift across `/path/to/series_dir` before starting Episode 1."*
- *"Transcribe `/path/to/ep1.mp4`, generate plot analysis and title/cover packaging first, then render and export a Jianying draft after my review."*
- *"Show my current TTS voice config, switch to Doubao TTS or local IndexTTS voice cloning, and generate a preview clip."*

---

## 🎤 12 Supported TTS Engines

Custom voice profiles are persisted independently in `~/.gemini/config/narratoai-film-narration/voice_config.toml` (`chmod 600`):

| Category | Engine ID | Notes |
| :--- | :--- | :--- |
| **Cloud** | `mimo_tts` | Xiaomi MiMo TTS (`mimo-v2.5-tts`, auto-enabled when `config/mimo_tts.env` is present) |
| **Cloud** | `edge_tts` | Microsoft Edge TTS (**zero-config default fallback**) |
| **Cloud** | `doubaotts` | Volcengine Doubao TTS (supports API key and legacy AppID/Token) |
| **Cloud** | `qwen3_tts` | Alibaba Cloud Qwen3 TTS (`qwen3-tts-flash`) |
| **Cloud** | `azure_speech` | Azure Speech Services (direct REST API, no heavy C++ SDK) |
| **Cloud** | `soulvoice` | SoulVoice (CosyVoice2 custom voice URI) |
| **Local Clone** | `indextts` / `indextts_macos` / `indextts2` | IndexTTS-1.5 / macOS MLX / IndexTTS-2 (zero-shot cloning & emotion blending) |
| **Local Clone** | `omnivoice` | OmniVoice (`auto` / `voice_design` / `voice_clone`) |
| **Local Clone** | `voxcpm_05b` / `voxcpm_2b` | VoxCPM-0.5B / 2B local services (`design` / `clone`, 48kHz support) |

See [`skills/film-tv-narration/references/voice-config.md`](./skills/film-tv-narration/references/voice-config.md) for full options:

```bash
film-narration voice-config show              # Inspect active config (secrets redacted)
film-narration voice-config list-engines      # List all 12 supported engines
film-narration test-tts --text "Voice preview test." --output /tmp/preview.mp3
```

---

## 🔧 CLI Toolchain & Repository Structure

<details>
<summary><strong>Click to expand: 35+ Bundled Deterministic CLI Subcommands</strong></summary>

| Stage | Subcommands | Purpose |
| :--- | :--- | :--- |
| **Stage 1 Prep & Sync** | `audit-subtitles`, `calibrate-subtitles`, `detect-srt-offset`, `stage1-prep`, `probe`, `transcribe`, `prepare-subtitles`, `detect-scenes`, `extract-frames`, `extract-sheets`, `compress-images`, `assemble-visual-notes` | Batch encoding/offset/FPS-drift/mid-cut sync calibration (`--piecewise`), parallel prep, hardware scene detection, frame & sheet extraction, visual baseline assembly |
| **Stage 2.5–3 Packaging & Copy** | `lint-packaging`, `audit-copy` | Deterministic title/cover/spoiler/hook scoring and narration copy redline audit |
| **Stage 4 Sharding & Visual QA** | `split-episode`, `check-shard`, `query-cuts`, `slice-ids`, `merge-scripts`, `validate-script`, `verify-frames`, `slice-verify`, `plan-recheck`, `batch-recheck-sheets`, `check-patch`, `inspect-clips`, `apply-patches`, `assemble-vf-report` | 2/4-shard semantic alignment, sandbox shard/patch validation & clip lookup, script merging, dual-CPS anti-freeze validation, visual verification slicing, adaptive micro-window patching with `id_remap.json` |
| **Stage 5 Render & Delivery** | `render`, `stage5-qa`, `export-jianying` | Concurrent TTS + hardware render, opt-in subtitle masking (OFF by default; `OST=1` skipped by default), `--auto-bottom-bar`, `--tts-cache-dir auto`, `sync_audit`, post-render visual QA, Jianying draft export (`--from-manifest`) |
| **State & Config** | `voice-config`, `voice-config-show`, `test-tts`, `series-profile`, `run-state`, `emit-worker-tools` | Voice management & redacted inspection, multi-episode profile continuity, Phase A → B handoff state, sandbox helper sync |

</details>

<details>
<summary><strong>Click to expand: Repository Layout</strong></summary>

```text
narratoai-film-narration/
├── plugin.json                         # Antigravity plugin manifest (v2.14.0)
├── pyproject.toml & uv.lock            # Standalone Python 3.11+ dependencies
├── LICENSE                             # PolyForm Noncommercial License 1.0.0
├── bin/film-narration                  # Short-prefix CLI launcher
├── assets/logo.svg                     # Plugin vector logo
├── config/mimo_tts.env.example         # MiMo voice env template (real keys gitignored)
├── rules/AGENTS.md                     # Hard rules (routing, QA gates, context hygiene)
├── agents/                             # Specialized subagent definitions
│   ├── film-plot-analyst.md            #   Plot analyst
│   ├── film-packager.md                #   Packaging strategist (Stage 2.5)
│   ├── film-copywriter.md              #   Narration copywriter
│   └── film-script-matcher.md          #   Script matcher & repair specialist
├── skills/film-tv-narration/
│   ├── SKILL.md                        # 6-stage end-to-end SOP
│   ├── references/                     # Routing, packaging methodology, prompt templates, voice & troubleshooting
│   └── scripts/                        # Pure Python + FFmpeg core engines & CLI
└── tests/                              # Regression & quality-gate test suite (pytest)
```

</details>

---

## 📈 Release Highlights

| Release | Key Milestones |
| :--- | :--- |
| **`v2.14`** | **End-to-End Speedups, Rebalanced Stage 4C Routing & Zero-Friction Workspace Guards**: Retired zero-ROI passive `monitor-*` workers in favor of Coordinator fixed wave deadlines (`batch_spawn_ts + 300s`) + cache-TTL-aligned `240s` `schedule` timers + disk-first `patch_*.json` harvest; rebalanced `plan-recheck` & `vf-fix-*` routing to `>=80%` `Gemini 4 Neon (Medium)` with `WRONG_SCENE`/`LORE` window expansion and timestamp-proportional sheet bisection; added Stage 0 workspace preflight guard, symlink-safe `<work_dir>/_prompt_templates.md` staging, auto-enabled `--auto-bottom-bar` on hardcoded subtitles (`--no-auto-bottom-bar` override), cached MLX Whisper (`whisper-base.en-mlx`/`whisper-large-v3-turbo`) + censored `.ass` DP alignment, default CP2 session split + mandatory CP3 `run-state save`, tiered pause-weight CPS anti-freeze validation, secret-free TTS cache keys, and cloud-TTS DNS preflight fail-fast. |
| **`v2.13`** | **End-to-End Reliability Hardening, Anti-Deadlock Swarm & Multi-Episode Parity**: Upgraded to the Strict 2-Turn Worker Barrier (`[shard-done]` alone → `read_board(limit=100)` counting `[shard-done]`/`[blocker]`), numbered batch monitors (`monitor-s1/s4a/s4b/s4c`), and `schedule`-backed watchdogs; unified `spoken_equivalent_chars` & `voice_rate` parity across CLI/`_worker_tools.py`/`media_engine.py`; hardened TTS secret redaction, atomic TOML writes, non-MiMo backends (SoulVoice/Qwen3/Doubao/Azure/local cloning), and cache identity; closed multi-episode `stage1-prep`/`plan-recheck --videos`/fuzzy subtitle pairing/`mlx` ASR/`check-patch` `replace_with` gaps, and synced `packaging_linter.py` plus authoritative `prompt-templates.md` line-range tables. |
| **`v2.12`** | **Zero-Churn Swarm Convergence & Hard Render-QA Gate**: Introduced the two-phase `swarm_wait` iron rule, Last-Sibling Monotonic `seq` Barrier (`[shard-done]` → single `@coordinator [batch-done]`), batch-scoped `monitor` lifecycle (keeping Phase B `< 18` turns with prominent `phase_b_handoff.md` handoff at CP2 when `> 120` clips or `> 80k` context), and `vf-fix` watchdog; codified `render-qa: FAIL` as a mandatory re-render gate auto-switching to `--auto-bottom-bar` (92% top-anchored + proportional `8%` black bottom bar [`86px@1080p`], ~30s re-render via `.tts_cache`); unblocked silent post-dialogue climax timestamps, added `broll_catalog.json` worldbuilding lookup, `[COPY_HALLUCINATION]` anti-loop tag, and strict `vf-fix` sandbox tool allowlist. |
| **`v2.11`** | **Cost-Optimized 1-Tier Claude Routing Downgrade**: Downgraded all `Claude Sonnet 5.5` thinking tiers by 1 level (`High → Medium`, `Medium → Low`, and former `Low` baseline/Round-1 confirmation workers to `Gemini 4 Neon (Medium)`). `slice-verify` and `plan-recheck` now default to `Low` and auto-escalate hard shards to `Medium`, preserving Cross-Model Judge accuracy while cutting Claude token quota usage. |
| **`v2.10`** | **Opt-In Original-Subtitle Protection & Docs Sync**: Enforced default-OFF original-subtitle protection (`--subtitle-mask` only when explicitly requested by the user, plus `--no-subtitle-mask-all`); upgraded `split-episode` read-only subtitle buffer to `±45s`, added `plan-recheck` `recommended_waves` guidance, and synced all CLI/docs to `v2.10.0`. |
| **`v2.6`–`v2.9`** | **End-to-End Speedups & Tier-1 Zero-Approval Tools**: Fast Stage 1 keyframe scene detection & outro gap anchors (`v2.6`); Stage 4 deterministic gates, `p10` min-duration parity & anti-false-positive VF parser (`v2.7`); zero-drift fast contact-sheet extraction, 4K bilingual subtitle mask (`OST=1` default skip) & `--tts-cache-dir auto` resilient TTS cache (`v2.8`); Tier-1 `_worker_tools.py` zero-approval tools, Phase B handoff overrides & Swarm anti-deadlock protocol (`v2.9`). |
| **`v2.5`** | **Cross-Model Visual Judge**: Upgraded all Evaluation & QA visual workers to **Claude Sonnet 5.5** with difficulty-adaptive `Low`/`Medium`/`High` thinking levels driven by `slice-verify` and `plan-recheck`. |
| **`v2.4`** | **Subtitle Sync Audit & FPS Drift Calibration**: Added `audit-subtitles`, `calibrate-subtitles`, and `detect-srt-offset` (300–3000 Hz speech-band FFT) to fix `1.001x` FPS drift, platform cuts, and `UTF-16/GBK` encodings. |
| **`v2.1`–`v2.3`** | **P0/P1/P2 Speedup & Quality Gate Packs**: Silent Batch Convergence, sandbox-tiered `_worker_tools.py`, single-pass parallel subtitle burn-in, hardcoded-subtitle mask & `series_profile.json` continuity, dual-CPS anti-freeze gate, and `id_remap.json` patch safety. |
| **`v2.0`** | **Packaging-First (Stage 2.5)**: Introduced `film-packager`, packaging methodology, `lint-packaging` deterministic scoring, and cover base-frame extraction merged into Checkpoint 1. |
| **`v1.3`–`v1.5`** | **Long-Episode Stability & Smart Alignment**: Anti-stall governance, Phase A → B dual-session handoff (`run_state.json`), IDF semantic-anchor 2/4 sharding, and LPT visual shard bin-packing. |
| **`v1.0`–`v1.2`** | **Standalone Foundation**: Pure FFmpeg media pipeline, Stage 4 visual scene verification & micro-window repair loop, and Stage 5 `sync_audit` + `render-qa`. |

---

## 🤝 Contributing & Support

Issues, feature proposals, new TTS adapters, and platform packaging templates are warmly welcome!

Run the test suite locally (sandbox-safe):

```bash
# Recommended (macOS sandbox-safe wrapper)
./bin/pytest

# Or outside the sandbox via uv
uv run pytest
```

If this plugin helps your video creation workflow, please consider giving it a **Star ⭐**!

[![Star History Chart](https://api.star-history.com/svg?repos=CaiJichang212/film-tv-narration&type=Date)](https://star-history.com/#CaiJichang212/film-tv-narration&Date)

---

## 📄 License

This project is licensed under the [**PolyForm Noncommercial License 1.0.0**](./LICENSE) (`PolyForm-Noncommercial-1.0.0`):

- ✅ **Permitted**: Free use, modification, and distribution for personal, educational, research, and non-commercial purposes.
- 🚫 **Restricted**: Any direct or indirect commercial use is prohibited without prior written authorization from the author. Please open an issue or contact the repository owner for commercial licensing inquiries.
