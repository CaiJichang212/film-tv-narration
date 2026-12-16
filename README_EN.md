<div align="center">
  <img src="assets/logo.svg" alt="NarratoAI Film & TV Narration Logo" width="108" />
  <h1>NarratoAI Film &amp; TV Narration</h1>
  <p>
    <strong>Standalone End-to-End Film &amp; TV Narration Plugin for Antigravity — Packaging-First, Gemini 4 Visual QA, and Pure FFmpeg Pipelines</strong>
  </p>

  <p>
    <a href="./README.md">简体中文</a> | <strong>English</strong> | <a href="./CHANGELOG.md">Changelog</a>
  </p>

  <p>
    <a href="https://github.com/CaiJichang212/film-tv-narration/releases"><img src="https://img.shields.io/badge/Version-v3.0.0-blue?style=flat-square" alt="Version v3.0.0" /></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-orange?style=flat-square" alt="License: PolyForm Noncommercial 1.0.0" /></a>
    <a href="https://github.com/CaiJichang212/film-tv-narration/stargazers"><img src="https://img.shields.io/github/stars/CaiJichang212/film-tv-narration?style=flat-square&logo=github" alt="GitHub Stars" /></a>
    <a href="https://github.com/CaiJichang212/film-tv-narration/network/members"><img src="https://img.shields.io/github/forks/CaiJichang212/film-tv-narration?style=flat-square&logo=git" alt="GitHub Forks" /></a>
    <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
    <img src="https://img.shields.io/badge/Engine-Pure%20FFmpeg-007808?style=flat-square&logo=ffmpeg&logoColor=white" alt="Pure FFmpeg" />
    <img src="https://img.shields.io/badge/Routing-Gemini%204%20Only-8A2BE2?style=flat-square&logo=google&logoColor=white" alt="Gemini 4 Task Routing" />
  </p>

  <p>
    <a href="#-key-features">Features</a> •
    <a href="#-architecture--workflow">Architecture</a> •
    <a href="#-quick-start">Quick Start</a> •
    <a href="#-documentation--references">References</a> •
    <a href="#-contributing--tests">Tests</a> •
    <a href="#-license">License</a>
  </p>
</div>

---

> **TL;DR**: Drop in any local movie or TV episode video (with optional subtitles) and let Antigravity run the complete narration pipeline — **subtitle sync & FPS drift calibration → deep plot analysis → Packaging-First title/cover/hook strategy → narration copywriting → sharded timestamp matching → pre-render & post-render visual QA → hardware-accelerated MP4 rendering & Jianying (CapCut) draft export**.

## ✨ Key Features

- **🎬 100% Standalone Pure-FFmpeg Media Engine**: Built-in Python + `ffmpeg`/`ffprobe` pipeline (media probing, fast contact-sheet extraction, keyframe scene detection, subtitle calibration & MLX Whisper + `transcribe --align-ass` DP bilingual `.ass` alignment, dual-CPS anti-freeze script validation, concurrent A/V mixing, default-OFF original-subtitle protection with `--auto-bottom-bar` / opt-in `--subtitle-mask`, and Jianying draft export). **Zero dependency on the NarratoAI main repository**.
- **🧠 Fixed Gemini 4 Task Routing (Zero Claude / Carbon Quota by Default)**: Runs natively on Antigravity Gemini 4 models and built-in `search_web`, with difficulty-adaptive `Medium` / `High` visual QA driven by `slice-verify` and `plan-recheck`. See [`references/model-routing.md`](./skills/film-tv-narration/references/model-routing.md).
- **🎯 Packaging-First Strategy (Stage 2.5)**: Locks high-CTR titles, cover text & base frames, spoiler redlines, and opening-15s hook promises (`lint-packaging`) before copywriting begins, then audits hook fulfillment via `audit-copy --packaging`. See [`references/packaging-methodology.md`](./skills/film-tv-narration/references/packaging-methodology.md).
- **👁️ Dual Visual QA Gates (Pre-Render & Post-Render)**: Mandatory Stage 4B/4C full-script frame verification and adaptive micro-window patching (`plan-recheck` → `apply-patches` + `id_remap.json`) to `N/N PASS`, followed by Stage 5 `sync_audit` and a hard `render-qa` re-render gate on `FAIL`.
- **🎙️ Smart Default + 12 Pluggable TTS Engines**: Auto-enables Xiaomi MiMo TTS when `config/mimo_tts.env` exists, or falls back to zero-config Edge TTS; supports Doubao, Qwen3, Azure Speech, SoulVoice, and local IndexTTS / OmniVoice / VoxCPM cloning. See [`references/voice-config.md`](./skills/film-tv-narration/references/voice-config.md).
- **⚡ v3.0 Single-Source Architecture & Zero-Approval Sandbox**:
  - **`narration_core/` + `.narratoai/wt.pyz`**: Pure-stdlib deterministic core packaged as a zero-approval zipapp inside `<work_dir>/.narratoai/wt.pyz`, paired with a lazy-loaded `film-narration` CLI router (~54 ms cold start).
  - **Modular Worker Contracts (`references/workers/*.md`)**: Unified `_worker_base.md` + 9 role contracts, Zero-Image Coordinator (`< 90k` context budget), and CP2/CP3 `run_state.json` dual-session handoff.

---

## 📐 Architecture & Workflow

A **6-stage pipeline with 3 interactive Human Checkpoints**:

```mermaid
flowchart LR
    S1["Stage 1 Prep\nSync Calibration · Baseline"] --> S2["Stage 2-2.5 Strategy\nPlot Analysis · Packaging"]
    S2 -->|Checkpoint 1| S3["Stage 3 Copywriting\nScript · Hook Audit"]
    S3 -->|Checkpoint 2| S4["Stage 4 Match & QA\nSharded Clips · Visual Judge"]
    S4 -.->|Micro-Patch| S4
    S4 -->|Checkpoint 3| S5["Stage 5-6 Delivery\nMP4 · QA · Jianying Draft"]
```

---

## 🚀 Quick Start

### 1. Prerequisites
- **`ffmpeg`** (including `ffprobe`, e.g. `brew install ffmpeg`)
- **`uv`** (recommended) or **Python 3.11+**

### 2. Install the Plugin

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

```bash
cp config/mimo_tts.env.example config/mimo_tts.env
chmod 600 config/mimo_tts.env
# Fill in MIMO_SPEECH_API_KEY inside config/mimo_tts.env (gitignored)
```

> Without a MiMo key, the plugin automatically uses zero-config **Microsoft Edge TTS** (`zh-CN-YunxiNeural`).

### 4. Start Creating in Antigravity

- *"Create an 800-word Chinese narration video for `/path/to/movie.mp4` with 30% original sound ratio."*
- *"Audit and calibrate subtitle sync & FPS drift across `/path/to/series_dir` before starting Episode 1."*
- *"Show my current TTS voice config, switch to Doubao TTS or local IndexTTS cloning, and generate a preview clip."*

---

## 📚 Documentation & References

| Document | Contents |
| :--- | :--- |
| [`skills/film-tv-narration/SKILL.md`](./skills/film-tv-narration/SKILL.md) | 6-stage end-to-end SOP & decision tree |
| [`references/model-routing.md`](./skills/film-tv-narration/references/model-routing.md) | Fixed Gemini 4 role-to-model table, adaptive escalation & fallback ladder |
| [`references/packaging-methodology.md`](./skills/film-tv-narration/references/packaging-methodology.md) | 4 title archetypes, 3-element cover craft & 12 hook formulas |
| [`references/voice-config.md`](./skills/film-tv-narration/references/voice-config.md) | 12 TTS engines, CLI management & per-run overrides |
| [`references/troubleshooting-and-best-practices.md`](./skills/film-tv-narration/references/troubleshooting-and-best-practices.md) | macOS sandbox tiering, font/framing traps & cross-act hook craft |
| [`CHANGELOG.md`](./CHANGELOG.md) | Full `v1.0.0–v3.0.0` release history |

<details>
<summary><strong>Click to expand: v3.0 Repository Layout</strong></summary>

```text
narratoai-film-narration/
├── plugin.json                         # Antigravity plugin manifest (v3.0.0)
├── pyproject.toml & uv.lock            # Standalone Python 3.11+ dependencies
├── LICENSE                             # PolyForm Noncommercial License 1.0.0
├── CHANGELOG.md                        # Release history
├── bin/
│   ├── film-narration                  # Short-prefix CLI launcher
│   └── pytest                          # macOS sandbox-safe pytest wrapper
├── config/mimo_tts.env.example         # MiMo voice env template (real keys gitignored)
├── rules/AGENTS.md                     # Minimal L1 rules (secrets / routing / entry pointer)
├── skills/film-tv-narration/
│   ├── SKILL.md                        # 6-stage end-to-end SOP
│   ├── references/
│   │   ├── workers/                    # _worker_base.md + 9 modular worker contracts
│   │   └── *.md                        # Routing, packaging, voice & troubleshooting leaves
│   └── scripts/
│       ├── film_narration_cli.py       # Thin lazy CLI router
│       ├── cli_commands/               # Modular CLI subcommand handlers
│       ├── narration_core/             # Pure-stdlib core (packaged into .narratoai/wt.pyz)
│       └── *.py                        # Pure FFmpeg media engine, TTS/ASR, Jianying export
└── tests/                              # Regression, architecture & governance test suite
```

</details>

---

## 🤝 Contributing & Tests

Run the local test suite (macOS sandbox-safe):

```bash
./bin/pytest
```

If this plugin helps your video creation workflow, please consider giving it a **Star ⭐**!

[![Star History Chart](https://api.star-history.com/svg?repos=CaiJichang212/film-tv-narration&type=Date)](https://star-history.com/#CaiJichang212/film-tv-narration&Date)

---

## 📄 License

This project is licensed under the [**PolyForm Noncommercial License 1.0.0**](./LICENSE) (`PolyForm-Noncommercial-1.0.0`):

- ✅ **Permitted**: Free use, modification, and distribution for personal, educational, research, and non-commercial purposes.
- 🚫 **Restricted**: Any direct or indirect commercial use is prohibited without prior written authorization from the author.
