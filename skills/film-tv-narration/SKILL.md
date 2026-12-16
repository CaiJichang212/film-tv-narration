---
name: film-tv-narration
description: >-
  Standalone end-to-end Film & TV Narration (影视解说) plugin with pure FFmpeg media
  pipelines, Gemini 4 task routing (Gemini 4 Neon / Hydrogen for orchestration,
  generation & difficulty-adaptive Medium/High visual Evaluation & QA, with Claude
  models excluded by default), Antigravity native web search, and user-customizable TTS voice
  engines (MiMo TTS, Edge TTS, Doubao, Qwen3, Azure, SoulVoice, IndexTTS, OmniVoice, VoxCPM).
---

# Film & TV Narration (影视解说) — Standalone Plugin

This skill provides a **100% self-contained** Film & TV Narration workflow inside Antigravity. It has **zero dependency on the NarratoAI source repository**: all orchestration, generation, and multimodal Evaluation & QA run natively on Antigravity's **Gemini 4 Neon / Hydrogen** models (adaptive `Medium` / `High` thinking by visual task/shard difficulty, with Claude models excluded by default), web background uses Antigravity's built-in `search_web`, and all media/ASR/TTS/FFmpeg/Jianying operations run via the plugin's bundled Python scripts.

## Environment & CLI Entrypoint

Resolve `<PLUGIN_DIR>` as the directory containing this plugin's `plugin.json` (three levels up from `scripts/film_narration_cli.py`). Prefer the short-prefix launcher `film-narration <subcommand> ...` (if `<PLUGIN_DIR>/bin/film-narration` is symlinked on `PATH`, e.g. `~/.local/bin/film-narration`, so one "Always Allow" generalizes across all subcommands) or invoke `<PLUGIN_DIR>/bin/film-narration` / `<PLUGIN_DIR>/.venv/bin/python` directly (only `ffmpeg`/`ffprobe` is required on system `PATH`):

```bash
film-narration <subcommand> [args...]
# or directly:
"<PLUGIN_DIR>/bin/film-narration" <subcommand> [args...]
```

> **macOS Sandbox Zero-Friction Tiered Execution (`_worker_tools.py` v2.14.0 + Bare `film-narration`)**:
> - **Tier 1 — Zero-Approval Pure-Stdlib Workspace Helper (`python3 <work_dir>/_worker_tools.py <subcmd>`)**: Run `audit-copy`, `lint-packaging`, `check-shard`, `check-patch`, `inspect-clips`, `query-cuts`, `slice-ids`, `run-state`, `series-profile`, `split-episode`, `slice-verify`, `assemble-vf-report`, `assemble-visual-notes`, `voice-config-show`, `validate-script --no-probe`, and `merge-scripts --json-only` directly inside the macOS sandbox with zero `BypassSandbox` prompts (never ad-hoc `python3 -c`). (`stage1-prep`, `run-state save`, and `split-episode` automatically SHA-256 sync `<work_dir>/_worker_tools.py` and stage `<work_dir>/_prompt_templates.md`.)
> - **Tier 2 — Heavy Media / Network / `.venv` Commands (Bare `film-narration <subcmd>`)**: Only `audit-subtitles`, `calibrate-subtitles`, `detect-srt-offset`, `stage1-prep`, `extract-frames`, `verify-frames`, `batch-recheck-sheets`, `plan-recheck --extract`, `apply-patches --verify-output-dir`, `render`, `stage5-qa`, and `voice-config` need `film-narration`. Always invoke them with the bare prefix `film-narration <subcmd> ...` (never full absolute paths, never chained with `;` or `&&`), prefix CJK directory listings with `LC_ALL=en_US.UTF-8`, use `BypassSandbox: true` directly on cloud-TTS `render` with cold `.tts_cache`, and once any Tier-2 `film-narration` call hits macOS sandbox `Operation not permitted`, pass `BypassSandbox: true` directly on subsequent Tier-2 `film-narration` calls (never waste 4–7 retries). See [references/troubleshooting-and-best-practices.md](./references/troubleshooting-and-best-practices.md) for the full operational playbook.

Store intermediate files for a run (combined subtitles, plot analysis, narration copy, clip JSON, sampled keyframes, rendered clips) in a dedicated working directory (e.g. `<output_dir>/work_<timestamp>/`).

## Fixed Task-to-Model Routing (Swarm Authorization)

This skill **explicitly instructs** you to use the `swarm` tool to pin every orchestration, generation, and visual Evaluation & QA task to its designated **Gemini 4** model (with difficulty-adaptive `Medium` / `High` thinking levels for visual QA). All Claude models (`Claude Sonnet 5.5`, `Claude Opus 5.5`) and `Gemini 4 Carbon` are **excluded** from default routing. Read [references/model-routing.md](./references/model-routing.md) before spawning the first worker.

1. Call `swarm(action="models", all=true)` once at the start of a workflow to verify exact model identifiers and thinking-level variants available in the current session.
2. Call `swarm(action="title", title="Film TV Narration: <movie_name>")`.
3. Spawn workers with `workspace="inherit"` using the fixed model + thinking-level assignment:
   - **Coordinator**: `Orchestrator Gemini 4 Neon (High)`
   - **Subtitle correction / translation (`srt-helper`)**: `Gemini 4 Hydrogen (Low)`
   - **Plot analysis + Antigravity web background (`plot-analyst`)**: `Gemini 4 Neon (High)`
   - **Packaging strategy: title, cover & opening-hook anchor (`packager`)**: `Gemini 4 Neon (High)`
   - **Narration copywriting (`copywriter`)**: `Gemini 4 Neon (High)`
   - **Segment planning & timestamp matching (`script-matcher` / `sm-part-*`)**: `Gemini 4 Neon (Medium)`
   - **Script JSON repair (`script-repairer`)**: `Gemini 4 Hydrogen (Medium)` for Round 1; escalate to `Gemini 4 Neon (High)` if Round 2–3 is needed
   - **Stage 1 boundary & overview visual baseline (`frame-checker` / `vc-boundary` / `vc-overview-*`)**: `Gemini 4 Neon (Medium)`
   - **Stage 1 / 3 annotated screenshot extraction (`vc-annotate-*`)**: `Gemini 4 Neon (Medium)`
   - **Stage 4B pre-render scene verification (`vf-check-*`)**: `Gemini 4 Neon (Medium)` (auto-escalate shard to `Gemini 4 Neon (High)` when flagged by `slice-verify` `recommended_model`)
   - **Stage 4C mismatch micro-window patching (`vf-fix-*`)**: `Gemini 4 Neon (Medium)` (`>= 80%` of shards by default; escalate to `Gemini 4 Neon (High)` ONLY when a shard previously failed on `Medium` in Round 2+ OR has `len(clip_ids) >= 5` + `footage_deficit_sec > 0`, as flagged by `plan-recheck` `recommended_model`)
   - **Stage 4C post-patch final recheck (`vf-recheck-final`)**: `Gemini 4 Neon (Medium)` (`Gemini 4 Neon (High)` if `> 15` clips or Round 2+)
   - **Stage 5 post-render visual QA (`render-qa`)**: `Gemini 4 Neon (Medium)` (`Gemini 4 Neon (High)` on re-QA after `FAIL`)
4. Always pass each worker the exact section + line range from the workspace-local `<work_dir>/_prompt_templates.md` (staged by `stage1-prep` from [references/prompt-templates.md](./references/prompt-templates.md)) using the authoritative index below — **explicitly FORBID passing `~/.gemini/config/plugins/` symlink paths in worker briefs** (blocked by sandbox protection boundaries). For `vc-*`, `vf-check-*`, and `packager`, explicitly add `"Do NOT read _worker_tools.py"`, and pass absolute input/output paths so workers write clean artifacts without bloating chat context:

   | Section | Worker Role(s) | Exact Line Range (`prompt-templates.md`) |
   | :--- | :--- | :--- |
   | `§0` | Board Reporting Protocol (reference for all workers) | `L5–L10` |
   | `§1` | `plot-analyst` | `L14–L31` |
   | `§1.5` | `packager` | `L35–L61` |
   | `§2` | `copywriter` | `L65–L107` |
   | `§3` | `script-matcher` / `sm-part-*` | `L111–L151` |
   | `§4` | `script-repairer` / `script-repairer-2..3` | `L155–L163` |
   | `§5` | `srt-helper` | `L167–L175` |
   | `§6` | `frame-checker` / `vc-*` / `vf-check-*` / `vf-recheck-final` | `L179–L200` |
   | `§7` | `vf-fix-*` | `L204–L262` |
   | `§8` | `render-qa` | `L266–L282` |

5. **Two-Phase `swarm_wait`, Strict 2-Turn Worker Barrier & Fixed Wave Deadline Watchdog (Passive `monitor-*` Retired)**:
   - Never mix `read_board`, `swarm(kill)`, or `swarm(add)` with `swarm_wait` in the same turn, and never mix `read_board` with downstream `apply-patches` / `merge-scripts` in the same turn. **Never** call `swarm_wait` if all `swarm(add)` calls failed (0 active workers).
   - For parallel batches (`vc-*`, `sm-part-*`, `vf-check-*`, `vf-fix-*`), inject `<batch_id>`, `K`, and `<batch_start_seq>` into every worker brief, record `deadline = batch_spawn_ts + 300s`, and arm `schedule(DurationSeconds=240, TimerCondition="any")` before `swarm_wait` (aligned inside the ~250s KV-cache TTL): **Turn A** calls `post_message("[shard-done] <batch_id> (k/K) <path>")` **ALONE** (never with `read_board` in the same turn); **Turn B** calls `read_board(since=<batch_start_seq>, limit=100)` — counting terminal events as `[shard-done]` OR `[blocker]` across `1..K`, and only the highest-`seq` `[shard-done]` finisher posts `@coordinator [batch-done] <batch_id> (<done_count>/<K>)` (errors post `@coordinator [blocker]` immediately).
   - **Retire Default Passive `monitor-*` Workers**: Do **not** spawn `monitor-s1`/`s4a`/`s4b`/`s4c`. Instead, on a `240s` `schedule` wake, check `read_board` AND run a **disk-first harvest** (`ls <work_dir>/patch_*.json` + `_worker_tools.py check-patch` for silent finishers — accept valid outputs and kill silent workers immediately); if incomplete and before `deadline = batch_spawn_ts + 300s`, re-arm once with `re-arm = max(30, deadline - now)` (**max 1 re-arm**); at `300s` `deadline`, unconditionally `kill` stragglers with no valid output and retry downgraded on `Gemini 4 Neon (Medium)` with a narrower/custom window. For single-worker stages, arm `schedule(DurationSeconds=60, TimerCondition="any")` before `swarm_wait` on `vf-recheck-final` / `render-qa` (`360s` on `plot-analyst` / `packager` / `copywriter`). Kill completed workers with `swarm(action="kill", name=...)` in a dedicated harvest turn once their outputs are verified.

---

## End-to-End Workflow (6 Stages)

### Stage 0: Workspace Preflight Guard, Collect Parameters & Check Voice Profile
- **Step 0 — Workspace Preflight Guard (Run First)**: Before running any file or CLI command, compare `pwd` / `Active Workspaces` against the user's requested `drama_name` and target media folder. If the active workspace points to a different series/folder, **STOP and ask the user to add the target folder to Active Workspaces** (avoiding cross-workspace `BypassSandbox` mirror churn). When `film-narration` is on `PATH`, **NEVER scan or inspect sibling plugin directories** (e.g. `film-deep-explainer`); this plugin's scripts live strictly under `skills/film-tv-narration/scripts/`.

Confirm with the user (using sensible defaults if they want to start right away):
- **Video file(s)**: one or more local video paths (`mp4/mov/avi/flv/mkv/mpeg4`)
- **Subtitle file(s)**: optional existing `.srt` / `.ass` / `.ssa` file(s); if absent, transcribe in Stage 1
- **Film / TV Title (`drama_name`)** & **Genre (`drama_genre`)**: e.g. `剧情/情感`, `悬疑/犯罪`, `动作/冒险`, `喜剧/轻松`, `科幻/奇幻`, `历史/战争`, `恐怖/惊悚`, or custom
- **Narration Language (`narration_language`)**: default `简体中文（中国）`
- **Target Platform (`target_platform`)**: default `bilibili` (also supports `youtube`, `douyin`, `xiaohongshu`; used by Stage 2.5 title/cover packaging & `lint-packaging`, can be skipped if the user explicitly opts out of packaging)
- **Target Word Count (`narration_word_count`)**: `100`–`5000` (default `500`)
- **Original Sound Ratio (`original_sound_ratio`)**: `0`–`90` in steps of 10 (default `30`%)
- **Output Settings**: aspect ratio (`16:9` / `9:16` / `1:1`), quality (`480p` / `576p` / `720p` / `1080p` / `1440p` / `2160p`), optional `--video-y` vertical offset, `--font-size` (`0` = auto-scale by resolution height), subtitle mask (**default OFF** — never cover original video subtitles unless explicitly requested by the user), local BGM file (optional), single-pass parallel subtitle burn-in (**default when no BGM is used**, saving ~90s and avoiding secondary H.264 compression; pass `--two-pass` only if you want `merged_raw.mp4` preserved), Jianying draft export (optional).
  - *Ultrawide TV drama tip*: For `2.37:1` / `576P` sources (e.g. `864×364`), prefer `--aspect 16:9 --quality 576p --video-y 64` (avoid `--no-upscale` in `720p`/`1080p`, which creates 4-sided black bars) so the picture fills full `1024×432` width with a clean `80 px` bottom subtitle strip.
- **Series Continuity (`series_profile.json`) & First-Hand-Only Mode**:
  - For multi-episode series, check `<series_output_root>/<drama_name>_series_profile.json` via `film-narration series-profile show --path ...` (Stage 0 runs before `stage1-prep` emits `_worker_tools.py`) to inherit exact framing, voice, OST ratio, actor-dictionary, and `shared_actor_jpgs/` cache in 1 step (save/update after Stage 5 with `film-narration series-profile save --from-manifest ...`).
  - If the user provides local synopsis/character/actor-collage dictionaries, annotated screenshots, or requests first-hand-only mode without external contamination, record those constraints up front and skip `search_web` in Stage 2.

Run `film-narration voice-config-show` (or `film-narration voice-config show` — Stage 0 runs before `stage1-prep` emits `<work_dir>/_worker_tools.py`) to check the active TTS engine:
- If `<PLUGIN_DIR>/config/mimo_tts.env` (or `~/.config/video-recap/config.env` or `MIMO_TTS_API_KEY`) is configured, `mimo_tts` (`mimo-v2.5-tts`) is selected automatically by default.
- Otherwise, zero-config `edge_tts` (`zh-CN-YunxiNeural`) is used automatically so any user can run out-of-the-box.
- Users can customize or switch engines anytime following [references/voice-config.md](./references/voice-config.md).

### Stage 1: Probe Media, Batch Subtitle Sync Audit & Calibration, and One-Pass Visual Baseline
1. **Batch Subtitle Sync Audit & Calibration (Multi-Episode / Platform-Reencoded Sources — Run First)**:
   - Before processing a multi-episode folder or external `.ass`/`.ssa`/`.srt` subtitles paired with re-encoded platform videos (e.g. Bilibili `25 fps` re-encodes of `23.976 fps` Disney+/streaming masters, potential mid-episode censored cuts, or mixed `UTF-16 LE`/`GBK` encodings), run a fast parallel full-episode speech-band audit (~2s/episode):
     ```bash
     film-narration audit-subtitles --dir <media_dir> --compact
     ```
     This checks (1) BOM-first text encoding (`UTF-16 LE/BE`, `GBK` vs `UTF-8`), (2) constant global offset, (3) linear frame-rate drift (`24.000 fps ↔ 23.976 fps` = `1.001x` / `0.999x`, PAL `25 fps` ratios — which stay subtle in the first 10 min yet drift `2–3s` by episode end!), and (4) 4-minute windowed mid-episode cut jumps (`has_mid_cut`).
   - When `needs_calibration_count > 0` or `needs_utf8_count > 0` (and `has_mid_cut_count == 0`), batch-calibrate all native `.ass`/`.ssa`/`.srt` files in-place with automatic non-destructive backup (`<media_dir>/_sub_backup/`), style/tag preservation, UTF-8 normalization, and post-calibration sync re-verification:
     ```bash
     film-narration calibrate-subtitles --dir <media_dir> --auto --verify
     ```
     *(If `has_mid_cut: true` is flagged on any episode, `--auto` automatically skips that episode and reports exact `suspected_cuts` timestamp windows; pass `--piecewise` to `calibrate-subtitles` for automatic piecewise segmented calibration across cuts, or `--from-backup` for idempotent re-calibration.)*
2. **Single-Episode Subtitles & Automatic Offset/Scale Calibration** (native `.srt` / `.ass` / `.ssa`):
   - If the user provided `.srt`/`.ass`/`.ssa` files, pass them directly to `stage1-prep --raw-subtitles ...` (or run `prepare-subtitles --videos ... --subtitles ... [--offset-seconds <float>] [--time-scale <float>] --output <work_dir>/combined_subtitles.txt`).
   - `stage1-prep` automatically runs full-episode speech-band `detect-srt-offset` (300–3000 Hz FFmpeg envelope + stdlib FFT detecting constant offset, linear FPS scale drift, and mid-episode cuts) and records `srt_offset_estimate` in `stage1_prep_manifest.json`. Pass `--auto-align-srt` (or explicit `--time-scale 1.001` / `--offset-seconds -5.3`) to calibrate drifted/lagged external subtitles before Stage 2–4 so workers never do mental timestamp math (`--auto-align-srt` auto-blocks if `has_mid_cut: true`).
   - Otherwise, run `transcribe --videos ... --backend <mimo|local|firered|mlx> --output-dir <work_dir>/subtitles` and then `prepare-subtitles`.
     - *Cached MLX Whisper & Censored 25fps `.ass` Alignment (`--backend mlx`)*: Automatically resolves locally cached HuggingFace MLX Whisper snapshots (`whisper-base.en-mlx` for English dialogue, `whisper-large-v3-turbo` for Chinese/multilingual) with `condition_on_previous_text=False` (preventing repetition hallucinations) and supports DP lexical alignment of censored 25fps masters against bilingual `.ass` subtitles.
   - If subtitles have ASR typos or need translation to match `narration_language`, dispatch `srt-helper` (`Gemini 4 Hydrogen (Low)`) to clean/translate the SRT while preserving timestamps.
3. **One-Shot Parallel `stage1-prep` (Optional Raw Subtitles + Full-Episode Sync Detection + Probe + Fast Downscaled Scene Cuts + Boundary/Mid-OP/Overview Sheets + Image Compression + `_worker_tools.py` & `_prompt_templates.md`)**:
   - Run `film-narration stage1-prep --videos <v1> [v2 ...] [--raw-subtitles <s.srt> ... | --subtitles <work_dir>/combined_subtitles.txt] [--offset-seconds <float>] [--time-scale <float>] [--auto-align-srt] --output-dir <work_dir> [--overview-interval 25] [--sample-fps <float>] [--annotate-dir <dir>] [--actors-dir <dir> --shared-actors-cache <series_root>/shared_actor_jpgs]` (runs hardware-accelerated downscaled `detect-scenes` in parallel with boundary / `mid_op_sheets` / `overview_shards` / `annotate_sheets` extraction & image compression, builds `broll_catalog.json`, supports `--sample-fps` frame-rate sampling, records `timings_sec` + `srt_offset_estimate` in `stage1_prep_manifest.json`, and emits `<work_dir>/_worker_tools.py` + `<work_dir>/_prompt_templates.md` for zero-approval sandboxed workers).
   - Dispatch **4–5 consolidated** visual workers (`vc-boundary`, `vc-overview-1..2`, and `vc-annotate-1..2` on `Gemini 4 Neon (Medium)`, reading `boundary_sheets`, `mid_op_sheets`, `overview_shards`, and `annotate_sheets` from `stage1_prep_manifest.json`; cap at `≤ 6–8` compact JPEGs per worker, **no** full raw subtitle dump, pass exact `<work_dir>/_prompt_templates.md §6` (`L179–L200`) + `§0` (`L5–L10`) line ranges, `<batch_id>`, `K`, `<batch_start_seq>`, `"Do NOT read _worker_tools.py"`, and **always attach the lightweight character/actor lookup CSV** to every visual worker). Record `deadline = batch_spawn_ts + 300s` and arm `schedule(DurationSeconds=240, TimerCondition="any")` before `swarm_wait` (no passive `monitor-s1`). Lock 1-second-accurate hard-exclusion ranges (`--exclude-ranges`), hardcoded-subtitle status, **Hardcoded-vs-External SRT Offset (s)**, and visual baseline notes. Harvest the batch once converged, and merge cleanly via `python3 <work_dir>/_worker_tools.py assemble-visual-notes` into `<work_dir>/visual_notes.md`.

### Stage 2: Plot Analysis (`Gemini 4 Neon (High)`)
1. If web background is enabled and `drama_name` is provided (and the user has **not** restricted to first-hand sources only), **do NOT use Tavily** (`tavily_search.py` / `tavily_api_key`). Always use **Antigravity's built-in `search_web` tool** to gather public synopsis, official character names, and background context, and save concise findings to `<work_dir>/web_context.txt`.
2. Dispatch `plot-analyst` (`Gemini 4 Neon (High)`) with a compact brief pointing to `<work_dir>/_prompt_templates.md §1` (`L14–L31`), `<work_dir>/combined_subtitles.txt`, optional `<work_dir>/web_context.txt` / local first-hand docs, and optional `<work_dir>/visual_notes.md` (arm `schedule(DurationSeconds=360, TimerCondition="any")` before `swarm_wait`). Have it write `<work_dir>/plot_analysis.md` (cross-checking manual notes against on-screen subtitle years/arithmetic, pre-tagging off-screen worldbuilding topics as `[LORE_BROLL]` in `§5`, and surfacing any first-hand vs. external-case tension cleanly). Do not `read_file` the full `plot_analysis.md` into Coordinator context; read only its header/summary or rely on structured metrics. **Lore Sync**: If `plot-analyst §6` flags any factual conflict between `web_context.txt` and on-screen subtitles, immediately write those `§6` corrections back into `<work_dir>/web_context.txt` before spawning `packager` and `copywriter`.

### Stage 2.5: Packaging Strategy — Title, Cover & Opening-Hook Anchor (`Gemini 4 Neon (High)`)
> **Packaging First**: Lock the video's title, cover short-text/framing, spoiler redlines, and opening 15s hook promise **before** writing `narration_copy.txt`, so the script and edits fulfill the exact click promise without wasted rewrites. Skip only if the user explicitly opts out.

1. *(Optional, non-First-Hand-Only runs only)* Run at most 1 lightweight `search_web` query for recent high-CTR title patterns of the same show/genre on `target_platform` and save concise takeaways to `<work_dir>/packaging_refs.txt` (skip automatically in First-Hand-Only mode).
2. Dispatch `packager` (`Gemini 4 Neon (High)`) with a compact brief pointing to `<work_dir>/_prompt_templates.md §1.5` (`L35–L61`, plus `"Do NOT read _worker_tools.py"`), `references/packaging-methodology.md`, `<work_dir>/plot_analysis.md`, `<work_dir>/visual_notes.md` (and optional `packaging_refs.txt`), `drama_name`, `drama_genre`, and `target_platform` (default `bilibili`; arm `schedule(DurationSeconds=360, TimerCondition="any")` before `swarm_wait`). Have it write `<work_dir>/packaging.md` and self-validate all candidates inside the sandbox via `python3 <work_dir>/_worker_tools.py lint-packaging --packaging-file <work_dir>/packaging.md`. (Do not re-run `lint-packaging` in the Coordinator if `packager` already ran it on the same file and reported `passed: true` / `100/100`.)
3. Extract clean, full-resolution cover candidate base frames from the Top 3 candidate timestamps in `packaging.md` (takes `< 2s`):
   ```bash
   film-narration extract-frames --video <v1> --timestamps "<ts1>,<ts2>,<ts3>" --output-dir <work_dir>/cover_candidates
   ```
4. **Human Checkpoint 1 (Merged Plot + Packaging Gate)**: Present `<work_dir>/plot_analysis.md` summary (plus any first-hand vs. real-world case decision) **together with** `<work_dir>/packaging.md` Top 3 title/cover pairs (with `lint-packaging` scores & `<work_dir>/cover_candidates/` links). Ask the user to confirm plot accuracy and pick 1 primary packaging direction, then record the selection in `<work_dir>/packaging.md` (`## Selected Packaging`) before proceeding to Stage 3.

### Stage 3: Narration Copywriting (`Gemini 4 Neon (High)`)
1. Dispatch `copywriter` (`Gemini 4 Neon (High)`) with a compact brief pointing to `<work_dir>/_prompt_templates.md §2` (`L65–L107`), `<work_dir>/plot_analysis.md`, `<work_dir>/packaging.md` (locked selected title, cover text, spoiler redlines, and opening 15s hook anchor), `<work_dir>/combined_subtitles.txt` (plus any user-supplied local authoritative case compilations directly to `copywriter`—do not read 600+ line case files into Coordinator), `drama_name`, `drama_genre`, `narration_language`, and `narration_word_count` (`±7%` tolerance; max 1 localized `edit_file` pass—never repeated full-file `write_file` rewrites, and any `edit_file` MUST be followed by a fresh `audit-copy` pass; arm `schedule(DurationSeconds=360, TimerCondition="any")` before `swarm_wait`). Have it write plain text narration copy to `<work_dir>/narration_copy.txt`.
2. **Pre-Checkpoint Deterministic Audit (`audit-copy`) & Annotated-Frame Enrichment (`v2`/`v3`)**:
   - If `copywriter` did not already run `audit-copy` on the final copy with the same inputs and report `passed: true` / `100/100`, run `film-narration audit-copy --copy <work_dir>/narration_copy.txt --subtitles <work_dir>/combined_subtitles.txt --packaging <work_dir>/packaging.md --target-chars <N> [--forbid ...] [--require ...] [--terms ...]` (or `_worker_tools.py audit-copy`) to verify word count, zero Markdown/OST meta-clichés/fourth-wall wording, timeline arithmetic redlines, annotation keyword coverage, proper-noun spelling, AND `hook_audit` (opening 15s promise alignment & score `>= 70`). Do not `read_file` the full `narration_copy.txt` into Coordinator context unless reviewing a targeted user edit.
   - If the user provides annotated screenshots (`第X集标注/`), compress them via `compress-images` and inspect across lightweight parallel `Gemini 4 Neon (Medium)` visual shards (`≤ 6–8` compact JPEGs per worker, no full subtitle dump) into `<work_dir>/tradecraft_visual_details.md`, then dispatch `copywriter-v2` to weave those verified details into the user's edited base copy.
3. **Human Checkpoint 2 & Default Phase A → Phase B Session-Split Gate**:
   - Present `<work_dir>/narration_copy.txt` (or enriched `v2`) link and `audit-copy` summary (including `hook_audit` score) to the user for review.
   - **Default CP2 Split Gate (`> 80k` tokens or `> 120` expected clips)**: At Checkpoint 2, automatically persist `<work_dir>/run_state.json` (passing **all** input videos via `--videos`, which also auto-renders `<work_dir>/phase_b_handoff.md` in the same zero-approval step):
     ```bash
     python3 <work_dir>/_worker_tools.py run-state save \
       --path <work_dir>/run_state.json \
       --phase phase_a_complete \
       --work-dir <work_dir> \
       --videos <v1> [<v2> ...] \
       --subtitles <work_dir>/combined_subtitles.txt \
       --plot-analysis <work_dir>/plot_analysis.md \
       --packaging <work_dir>/packaging.md \
       --narration-copy <work_dir>/narration_copy.txt \
       --visual-notes <work_dir>/visual_notes.md \
       --scene-cuts <work_dir>/scene_cuts.txt \
       --exclude-ranges "<intro/outro ranges>" \
       [--ost-ratio 30 --quality 720p --render-notes "<notes>"] \
       [--series-profile <series_profile.json>]
     ```
     and **default to starting a fresh Phase B (Stage 4–5) session** by prominently emitting the copy-ready handoff prompt from `<work_dir>/phase_b_handoff.md` (only continue Stage 4 in-place if the user explicitly overrides, e.g. *"继续在当前会话执行"*). This keeps Phase B `< 90k` tokens (ideally `< 85k`) and `< 18` Coordinator turns without cache cold-recomputes.

### Stage 4: Script Matching, Deterministic Validation & Mandatory Visual Scene Verification (`Gemini 4 Neon (Medium/High)` + `Gemini 4 Hydrogen (Medium)`)
> **Stage 4 Speed, Quality Gates & Silent Batch Convergence (Two-Phase `swarm_wait` & Last-Sibling Monotonic `seq` Barrier)**:
> - **Zero-Image & `< 90k` Coordinator**: Never call `read_file` on contact sheets, plugin source code, full `plot_analysis.md`, full `narration_copy.txt`, full `vf_part_*.md`, or full `patch_*.json` in the Coordinator (keep peak context `< 90k`, ideally `< 85k`). Pass `--compact` to verbose CLI commands.
> - **Two-Phase `swarm_wait` Iron Rule & 0-Worker Guard**: Never mix `read_board`, `swarm(kill)`, or `swarm(add)` with `swarm_wait` in the same turn, and never mix `read_board` with downstream `apply-patches` / `merge-scripts` in the same turn. Separate turns cleanly: (1) harvest (`read_board` + `swarm(kill)`), (2) run downstream CLI / spawn next batch, (3) arm `schedule` fallback timer + call `swarm_wait(since=<last_seen_seq>)` alone. **Never** call `swarm_wait` if all `swarm(add)` calls failed (0 active workers).
> - **Strict 2-Turn Worker Barrier**: In parallel batches (`sm-part-*`, `vf-check-*`, `vf-fix-*`), Coordinator injects `<batch_id>`, `K`, and `<batch_start_seq>` into every worker brief, records `deadline = batch_spawn_ts + 300s`, and arms `schedule(DurationSeconds=240, TimerCondition="any")` before `swarm_wait`. Each worker executes **Turn A**: `post_message("[shard-done] <batch_id> (k/K) <path>")` **ALONE** (never with `read_board` in the same turn); **Turn B**: `read_board(since=<batch_start_seq>, limit=100)` — counting terminal events as `[shard-done]` OR `[blocker]` across `1..K`, and ONLY the worker whose `[shard-done]` has the highest `seq` once all `K` shards have terminated posts `@coordinator [batch-done] <batch_id> (<done_count>/<K>)` (errors still post `@coordinator [blocker]` immediately). Harvest all outputs and kill the batch in 1 pass, keeping Phase B `< 18` Coordinator turns (avoiding the 30-turn `[plan review due]` cache cold-recompute).
> - **Fixed Wave Deadline, Disk-First Harvest & Watchdogs (Passive `monitor-*` Retired)**: Do **not** spawn passive `monitor-s4a`/`s4b`/`s4c` workers.
>   - **Early Blocker Fast-Path**: If any worker posts `@coordinator [blocker]` or enters `waiting` within `< 90s` of spawn, immediately `read_board` to resolve it without waiting for siblings.
>   - **Single-Worker `schedule` Watchdog**: Arm `schedule(DurationSeconds=60, TimerCondition="any")` before `swarm_wait` on single-worker `vf-recheck-final` / `render-qa` (`360s` on `plot-analyst` / `packager` / `copywriter`). If a single lightweight QA worker stays `waiting` for `> 45s` with no board message, `kill` and respawn with explicit `post_message` instruction.
>   - **Fixed Wave Deadline (`batch_spawn_ts + 300s`) & Disk-First Harvest**: On `240s` `schedule` wake, check `read_board` AND inspect disk (`ls <work_dir>/patch_*.json` + `_worker_tools.py check-patch` for silent finishers — accept valid patches and kill silent workers immediately). If incomplete and before `deadline`, re-arm once with `re-arm = max(30, deadline - now)` (**max 1 re-arm**); at `deadline` (`300s`), unconditionally `kill` any straggler lacking a valid output and retry downgraded on `Gemini 4 Neon (Medium)` with a new roster suffix and narrower/custom window.
> - **No Plan-Mode Flip-Flopping**: Once execution starts, never toggle Plan Mode between checkpoints; keep the Coordinator model and prompt cache warm.
> - **Subtitle Offset / FPS-Drift / Mid-Cut Pre-Gate & Dual-CPS Validation**: `split-episode` blocks (`SUBTITLE_OFFSET_UNAPPLIED`) if `calibration_report.json` / `stage1_prep_manifest.json` reports an unapplied constant offset (`|offset| > 0.5s`), unapplied linear FPS drift (`|scale - 1.0| > 0.0004`, e.g. `1.001x`), OR an unaddressed mid-episode cut (`has_mid_cut: true`)—pass `--apply-offset <sec>` and/or `--apply-scale <float>` to generate `combined_subtitles_calibrated.txt` automatically so workers never do mental timestamp math. `validate-script` and `check-shard` enforce dual-CPS pacing (`expected_cps ≈ 5.65` for duration & post-trim OST ratio, `p10_safe_cps ≈ 4.85` with `> 1.50x` hard error to prevent slow-tail `tpad` freeze-frames, plus `OVERLONG_SOURCE_TRIM` warning when `src_dur > 6s` and `src/tts > 1.35x`).
> - **Worker Sandbox Delivery Protocol (Prevents `EOF` Deadlocks)**: When `<work_dir>` is outside the workspace, instruct `sm-part-*` workers to write and Python-validate `script_part{k}.json` inside a sandbox-writable path (e.g. `/tmp/narratoai_<run_id>/script_part{k}.json`) and report the absolute path on the board—**never** read back a `>300`-line JSON into LLM context to re-emit via `write_file`.
> - **Use Bundled CLI Subcommands**: Always use `detect-scenes`, `split-episode`, `merge-scripts`, `slice-verify`, `plan-recheck`, `batch-recheck-sheets`, `apply-patches`, and `assemble-vf-report` instead of ad-hoc `python -c` scripts (never put Markdown backticks inside double-quoted `zsh` `python -c "..."`).

1. **Stage 4A — Scene-Cut Anchors & Sharded Script Matching (Default 4 Shards for Long Episodes)**:
   - Ensure `<work_dir>/scene_cuts.txt` exists (from `stage1-prep` or `film-narration detect-scenes --video <v> --output <work_dir>/scene_cuts.txt --compact`).
   - *Sharded matching (`> 2,500` chars or `> 80` expected clips)*: Run `python3 <work_dir>/_worker_tools.py split-episode --subtitles <work_dir>/combined_subtitles.txt --copy <work_dir>/narration_copy.txt --plot-analysis <work_dir>/plot_analysis.md --packaging <work_dir>/packaging.md --scene-cuts <work_dir>/scene_cuts.txt --output-dir <work_dir>` (uses IDF-weighted semantic anchor DP alignment so each `copy_part{k}` matches its true video `write_range`, includes `±45s` read-only subtitle buffer, auto-generates `shards/hook_brief.md` attached to `sm-part-1`, and reports `opening_hook_hint`).
     - **Default shard count**: automatically selects **4 shards (`sm-part-1..4`)** when copy `> 3,000` non-whitespace chars (`> 150` expected clips), or **2 shards (`sm-part-1..2`)** otherwise (override explicitly with `--shards 2|4`, `--midpoint`, or `--cut-points`).
     - If `opening_hook_hint: true` (or Part 1 previews later scenes), pre-allocate 2–3 mutually exclusive 4–5s hook windows in the worker briefs so shards never collide.
     - Dispatch `sm-part-1..N` (`Gemini 4 Neon (Medium)`) in parallel with **concise `≤ 150`-word briefs** pointing to `<work_dir>/_prompt_templates.md §3` (`L111–L151`) + `§0` (`L5–L10`), `<batch_id>`, `K`, `<batch_start_seq>`, `<work_dir>/plot_analysis.md`, `<work_dir>/visual_notes.md`, optional `<work_dir>/broll_catalog.json`, their `subtitles_part{k}.txt`, `copy_part{k}.txt`, `scene_cuts_part{k}.txt`, exact `write_range`, `original_sound_ratio`, and exact validation command `python3 <work_dir>/_worker_tools.py check-shard --script <part.json> --copy <copy_part.txt> --exclude-ranges "<ranges>"` (do not `read_file` all `copy_part*.txt` or `visual_notes.md` into Coordinator). Record `deadline = batch_spawn_ts + 300s` and arm `schedule(DurationSeconds=240, TimerCondition="any")` before `swarm_wait` (no `monitor-s4a`).
   - Merge, renumber `_id` (`1..N`) + `"播放原片+<_id>"`, enforce hard-exclusion ranges + voice-rate freeze-frame pacing guard, validate 100% `OST=0` copy preservation, AND optionally extract + slice Stage 4B verify sheets in **one compound CLI call**:
     ```bash
     film-narration merge-scripts \
       --inputs <part1_path> <part2_path> [<part3_path> <part4_path>] \
       --output <work_dir>/script_raw.json \
       --subtitles <work_dir>/combined_subtitles.txt \
       --videos <v1> [v2 ...] \
       --narration-copy <work_dir>/narration_copy.txt \
       --exclude-ranges "<intro/outro ranges>" \
       --validated-output <work_dir>/script_validated.json \
       --verify-output-dir <work_dir>/verify_sheets \
       --slice-output-dir <work_dir> \
       --max-sheets-per-shard 6
     ```
   - *(Short single-pass episodes)* Dispatch a single `script-matcher` (`Gemini 4 Neon (Medium)`) writing `<work_dir>/script_raw.json`, then run `film-narration validate-script --script <work_dir>/script_raw.json --subtitles <work_dir>/combined_subtitles.txt --videos <v1> [v2 ...] --narration-copy <work_dir>/narration_copy.txt --exclude-ranges "<ranges>" --output <work_dir>/script_validated.json`.
2. **Deterministic Repair (only if `"valid": false`)**:
   - Round 1: dispatch `script-repairer` (`Gemini 4 Hydrogen (Medium)`) with `<work_dir>/_prompt_templates.md §4` (`L155–L163`), validation errors JSON, and the invalid script.
   - Round 2–3 (if still invalid): escalate to `Gemini 4 Neon (High)`. Re-run `validate-script` until `"valid": true`.
3. **Stage 4B — Mandatory Visual Scene Verification Gate (`verify-frames` + `slice-verify` + Parallel Checkers + `assemble-vf-report`)**:
   - Never skip directly from `validate-script` to `render`. Run parallelized `verify-frames --compact` and `slice-verify` (each `vf_slice_k.json` embeds exact absolute `sheet_paths`; pass `--allow-partial` on `slice-verify` if slicing partial/debug sheets):
     ```bash
     film-narration verify-frames \
       --script <work_dir>/script_validated.json \
       --videos <v1> [v2 ...] \
       --output-dir <work_dir>/verify_sheets \
       --compact

     film-narration slice-verify \
       --script <work_dir>/script_validated.json \
       --sheets-dir <work_dir>/verify_sheets \
       --output-dir <work_dir> \
       --max-sheets-per-shard 6 \
       [--allow-partial]
     ```
   - Dispatch parallel `vf-check-1..K` workers using each shard's `recommended_model` from `slice-verify` (default `Gemini 4 Neon (Medium)`; auto-escalated to `Gemini 4 Neon (High)` for dense cross-cut/flashback/hook shards; each worker reading only `vf_slice_k.json` and its embedded `sheet_paths`, **no** full subtitle file) with exact `<work_dir>/_prompt_templates.md §6` (`L179–L200`) + `§0` (`L5–L10`) line ranges, `<batch_id>`, `K`, `<batch_start_seq>`, and `"Do NOT read _worker_tools.py"`, writing `<work_dir>/vf_part_1..K.md`. Record `deadline = batch_spawn_ts + 300s` and arm `schedule(DurationSeconds=240, TimerCondition="any")` before `swarm_wait` (no `monitor-s4b`). Harvest the batch once all finish.
   - Merge all part reports deterministically (without reading full tables into Coordinator):
     ```bash
     film-narration assemble-vf-report \
       --parts <work_dir>/vf_part_*.md \
       --script <work_dir>/script_validated.json \
       --exclude-ranges "<ranges>" \
       --output <work_dir>/visual_verification.md
     ```
4. **Stage 4C — One-Round Zero-Image Mismatch Fix & Re-Verification Loop (only if `mismatched_count > 0`)**:
   - **Never read `recheck_sheets` or `verify_sheets_recheck` images in the Coordinator**.
   - Auto-cluster all mismatches with adaptive **`0.5s`/`0.75s`/`1.5s`** intervals (auto-tightening pad to `≤ 8s` on `0.5s` and `≤ 10s` on `≤ 1.0s` windows), `locked_neighbors`, **`adjustable_neighbors`** (flexible adjacent `OST=0` clips with slack for coordinated 1-round shifts), exact `free_gaps`, **`--custom-window <id>:<start>-<end>`** (for cross-act cold-open Hook mismatches instead of blind local expansion), and **LPT bin-packed** `recheck_shard_1..N.json` (capped at `--max-workers 6`, spread `≤ 2` sheets; emits `recommended_waves` whenever shards exceed `--max-workers`), AND extract all micro-window JPEGs in **one CLI call**:
     ```bash
     film-narration plan-recheck \
       --script <work_dir>/script_validated.json \
       --vf-report <work_dir>/visual_verification.md \
       --videos <v1> [v2 ...] \
       --scene-cuts <work_dir>/scene_cuts.txt \
       --subtitles <work_dir>/combined_subtitles.txt \
       --exclude-ranges "<ranges>" \
       [--custom-window 3:00:19:25-00:19:50] \
       --max-workers 6 \
       --output-dir <work_dir>/recheck_sheets \
       --extract --compact
     ```
   - Dispatch parallel `vf-fix-1..N` workers using each shard's `recommended_model` from `plan-recheck` (`>= 80%` on `Gemini 4 Neon (Medium)` by default; escalate to `Gemini 4 Neon (High)` ONLY when a shard previously failed on `Medium` in Round 2+ OR has `len(clip_ids) >= 5` + `footage_deficit_sec > 0`; reading only `recheck_shard_k.json` + its `≤ 6–8` JPEGs) with `<work_dir>/_prompt_templates.md §7` (`L204–L262`) + `§0` (`L5–L10`), `<batch_id>`, `K`, `<batch_start_seq>`, `<work_dir>/script_validated.json` path (for `_worker_tools.py check-patch` / `inspect-clips` CLI flags ONLY — never `read_file`), and the **3 hard-inlined `§7` bans** (`NO bare run_command`, `max 4 turns -> @coordinator [blocker]`, `NEVER write "(do not block)"`) to output `<work_dir>/patch_1.json .. patch_N.json` (proactively splitting dual-beat short close-ups via `replace_with` on Round 1). Record `deadline = batch_spawn_ts + 300s` and arm `schedule(DurationSeconds=240, TimerCondition="any")` before `swarm_wait` (no `monitor-s4c`). On timer wake, run disk-first `patch_*.json` harvest (`check-patch`), re-arm at most once (`max(30, deadline - now)`), and unconditionally `kill` + retry downgraded on `Medium` at `300s`.
   - Apply all patches, renumber `_id`, emit `<work_dir>/verify_sheets_recheck/id_remap.json` (so `replace_with` splits never cause ghost ID mismatches!), re-validate 100% text preservation + exclusions + pacing, extract recheck sheets, AND emit lightweight `<work_dir>/verify_sheets_recheck/recheck_slice.json` in **one CLI call**:
     ```bash
     film-narration apply-patches \
       --script <work_dir>/script_validated.json \
       --patches <work_dir>/patch_1.json [<work_dir>/patch_2.json ...] \
       --output <work_dir>/script_raw.json \
       --subtitles <work_dir>/combined_subtitles.txt \
       --videos <v1> [v2 ...] \
       --narration-copy <work_dir>/narration_copy.txt \
       --exclude-ranges "<ranges>" \
       [--skip-missing] [--auto-nudge-overlaps 0.5] \
       --validated-output <work_dir>/script_validated.json \
       --verify-output-dir <work_dir>/verify_sheets_recheck \
       --compact
     ```
   - Dispatch a fresh `vf-recheck-final` worker (`Gemini 4 Neon (Medium)`, or `Gemini 4 Neon (High)` if `> 15` modified clips or Round 2+) reading **only** `<work_dir>/verify_sheets_recheck/recheck_slice.json` + its `sheet_paths` (~20s; arm `schedule(DurationSeconds=60, TimerCondition="any")` before `swarm_wait`) to write `<work_dir>/vf_recheck_final.md`, then finalize with `film-narration assemble-vf-report --parts <work_dir>/vf_part_*.md --id-map <work_dir>/verify_sheets_recheck/id_remap.json --recheck <work_dir>/vf_recheck_final.md --script <work_dir>/script_validated.json --output <work_dir>/visual_verification.md` until **100% (`N/N`) pass** (always pass `--id-map` after `apply-patches` so `replace_with` splits never create ghost mismatches!).
5. **Human Checkpoint 3 & Mandatory CP3 `run-state save`**:
   - Before presenting Checkpoint 3, run mandatory CP3 state persistence (also auto-generates `<work_dir>/stage5_handoff.md` so a fresh Stage 5 session resumes with zero discovery overhead):
     ```bash
     python3 <work_dir>/_worker_tools.py run-state save \
       --path <work_dir>/run_state.json \
       --phase phase_b_stage4_complete \
       --work-dir <work_dir> \
       --videos <v1> [<v2> ...] \
       --script-validated <work_dir>/script_validated.json \
       --visual-verification <work_dir>/visual_verification.md
     ```
   - Show the validated clip count, visual verification pass status (`N/N` PASS), estimated duration, OST ratio, clickable links to `<work_dir>/script_validated.json` and `<work_dir>/visual_verification.md`, and active voice configuration (`voice-config show`). Offer `test-tts` preview if desired.

### Stage 5: Render Final Video & Zero-Image Post-Render Verification (`render-qa`)
> **Stage 5 Speed & Context Hygiene Rules**:
> - **No Plan-Mode Toggle at Checkpoint 3**: Start rendering immediately in the active execution mode so the Coordinator model and prompt cache stay warm.
> - **Cloud-TTS `BypassSandbox: true` Fast-Path**: When `voice-config show` reports a cloud TTS engine (`mimo_tts`, `edge_tts`, `doubaotts`, `qwen3_tts`, `azure_speech`, `soulvoice`) with cold `.tts_cache`, invoke `film-narration render` directly with `BypassSandbox: true` (skipping the guaranteed sandboxed DNS crash).
> - **Zero-Image Coordinator**: Never call `read_file` on `verify_render/sheet_*.jpg` directly in the main Coordinator conversation; always delegate final visual QA to a fresh, zero-history `render-qa` (`Gemini 4 Neon (Medium)`, or `Gemini 4 Neon (High)` on re-QA after `FAIL`) worker.

1. Run `film-narration render` with `--qa-output-dir <work_dir>/verify_render --compact` (runs 8-worker TTS overlapped with concurrent hardware clip encoding, inline `atempo`, `sync_audit`, and 12-frame QA extraction in **one single CLI call**):
   ```bash
   film-narration render \
     --script <work_dir>/script_validated.json \
     --videos <v1> [v2 ...] \
     --output <work_dir>/final_narration.mp4 \
     --aspect <16:9|9:16|1:1> \
     --quality <480p|576p|720p|1080p|1440p|2160p> \
     [--video-y <px>] [--auto-bottom-bar | --no-auto-bottom-bar] [--font-size 0] [--subtitle-mask] \
     [--subtitle-mask-y <float>] [--subtitle-mask-height <float>] \
     [--subtitle-mask-blur <int>] [--subtitle-mask-all | --no-subtitle-mask-all] \
     [--bgm-file <path>] [--two-pass] \
     [--series-profile <series_root>/<drama_name>_series_profile.json] \
     [--save-series-profile <series_root>/<drama_name>_series_profile.json] \
     [--tts-cache-dir auto] \
     [--reuse-tts-script <prev_script.json> --reuse-tts-dir <prev_work>/tts_audio] \
     [--dry-run] \
     --qa-output-dir <work_dir>/verify_render \
     --compact
   ```
   - **Original-Subtitle Protection Policy (Opt-In `--subtitle-mask` Only, Auto-Enabled `--auto-bottom-bar` on Hardsubs, `OST=1` Default Skip & Safe `series_profile.json` Merge)**: **By default, original video subtitles are NEVER covered/masked** (`--subtitle-mask` is **OFF by default**, even when `visual_verification.md` / `visual_notes.md` reports `Hardcoded Subtitles: yes` or `series_profile.json` exists). When `Hardcoded Subtitles: yes` is detected and `--subtitle-mask` is OFF, **`--auto-bottom-bar` is automatically enabled** (92% top-anchored scale + proportional `8%` black bottom bar using fast `flags=fast_bilinear`, preventing subtitle overlap on the very first render; pass `--no-auto-bottom-bar` to explicitly opt out). Only pass `--subtitle-mask` when the **user explicitly requests** masking original subtitles. When `--subtitle-mask` is explicitly enabled, **`OST=1` clips still skip the subtitle mask by default** so original burned-in dialogue stays crisp and readable unless `--subtitle-mask-all` is also explicitly requested (use `--no-subtitle-mask-all` to clear); customize mask geometry/blur with `--subtitle-mask-y`, `--subtitle-mask-height` (e.g. `0.18` for 4K bilingual subtitles), and `--subtitle-mask-blur`. Saving `series_profile.json` uses tri-state boolean protection so omitted flags never silently overwrite explicit settings (and records `updated_by_episode`).
   - When no BGM is used, **single-pass parallel per-clip subtitle burn-in is enabled by default** (eliminates the ~100s serial Pass-2 re-encode and secondary H.264 compression; pass `--two-pass` only if you want `merged_raw.mp4` preserved for subtitle re-burn). Pass `--save-series-profile` to persist series defaults in the same CLI call.
   - **Content-Addressed TTS Cache & Telemetry**: Prefer `--tts-cache-dir auto` (resolves to shared `<series_dir>/.tts_cache/`, keyed by `sha256(provider|voice|speed|pitch|normalized_text)`) so iterative `v2`/`v3` revisions instantly hit unchanged lines with zero extra TTS API calls and zero manual `tts_audio` path probing. On iterative fixes (`v2`, `v3`, ...), **never overwrite** prior output files; use a new output filename (legacy `--reuse-tts-script` + `--reuse-tts-dir` also remains supported). After render, check `render_manifest.json -> telemetry` (`tts_cache_hits`, `actual_cps_mean`, `actual_cps_p10`, `ost_ratio_predicted`, `ost_ratio_actual`, `freeze_frame_ids`) and the `[RENDER-SUMMARY]` stderr line.
   - *(Standalone QA for already-rendered videos)* Run `film-narration stage5-qa --video <work_dir>/final_narration.mp4 --output-dir <work_dir>/verify_render` (auto-discovers `render_build/render_manifest.json` or `render_*/render_manifest.json`).
2. **Mandatory Post-Render Verification Gate (`sync_audit` + `render-qa` Hard Re-Render Gate)**:
   - Inspect `sync_audit` (`passed: true`, `av_delta_seconds <= 0.25`, `ost0_tail_gap_over_500ms_count == 0`), `pacing_audit` (`ost0_freeze_pad_count == 0`, `max_tts_src_ratio`, `worst_clips`), and `timings_sec` in the `render` (or `stage5-qa`) JSON output.
   - Dispatch a fresh, zero-history `render-qa` worker (`Gemini 4 Neon (Medium)`, escalating to `Gemini 4 Neon (High)` if re-verifying after a `FAIL`) with `<work_dir>/_prompt_templates.md §8` (`L266–L282`) and the `verify_render/sheet_*.jpg` paths (typically 2 compact JPEGs; arm `schedule(DurationSeconds=60, TimerCondition="any")` before `swarm_wait`) to verify CJK subtitle glyph rendering (no tofu boxes), framing/black bars, hardcoded-subtitle clearance, and subtitle-to-scene sync. Kill `render-qa` once its concise 5-line verdict is received.
   - **Hard Re-Render Gate on `render-qa: FAIL` (Never Deliver on `FAIL`)**: If `render-qa` returns `Verdict: FAIL` (e.g., narration subtitles overlapping burned-in original subtitles or clipped framing), **never deliver the failed MP4**. Immediately re-render to a new output filename with `--auto-bottom-bar` (scales video to 92% height anchored at top + adds a proportional `8%` black bottom bar, e.g. `86px` at `1080p`, for clean narration subtitle clearance) while reusing `--tts-cache-dir auto` (`.tts_cache` hits make the re-render complete in ~30s), then re-verify with a fresh `render-qa-2` worker on `Gemini 4 Neon (High)` until `Verdict: PASS`.
   - *(For multi-episode series)* Persist series defaults for the next episode via `film-narration series-profile save --path <series_root>/<drama_name>_series_profile.json --from-manifest <render_manifest.json>`.
   - Report the rendered video path with a clickable `file://` link along with resolution, duration, `sync_audit`, and `render-qa` summary, **plus a Final Publishing Packaging Bundle** (if `<work_dir>/packaging.md` exists: final title, cover short-text, clickable links to `<work_dir>/cover_candidates/*.jpg`, concise video description, recommended SEO tags, and a quick check that the rendered opening 15s fulfills the title/cover promise).

### Stage 6 (Optional): Export Jianying Draft
If the user requests a Jianying draft after Stage 5 render, prefer `--from-manifest` so already-rendered clips/TTS are reused without a duplicate full re-render:
```bash
film-narration export-jianying \
  --from-manifest <work_dir>/render_build/render_manifest.json \
  --draft-dir <jianying_draft_folder> \
  --draft-name <name>
```
*(Or standalone: `film-narration export-jianying --script <work_dir>/script_validated.json --videos <v1> [v2 ...] --draft-dir <jianying_draft_folder> --draft-name <name>`.)* Report the exported draft path.
