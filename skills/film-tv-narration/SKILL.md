---
name: film-tv-narration
description: >-
  Standalone end-to-end Film & TV Narration (影视解说) plugin with pure FFmpeg media
  pipelines, fixed task-routed Gemini 4 Neon / Hydrogen models (with thinking
  levels), Antigravity native web search, and user-customizable TTS voice engines
  (MiMo TTS, Edge TTS, Doubao, Qwen3, Azure, IndexTTS, OmniVoice, VoxCPM).
---

# Film & TV Narration (影视解说) — Standalone Plugin

This skill provides a **100% self-contained** Film & TV Narration workflow inside Antigravity. It has **zero dependency on the NarratoAI source repository**: all reasoning runs natively on Antigravity's **Gemini 4 Neon / Hydrogen** models (with task-routed thinking levels), web background uses Antigravity's built-in `search_web`, and all media/ASR/TTS/FFmpeg/Jianying operations run via the plugin's bundled Python scripts.

## Environment & CLI Entrypoint

Resolve `<PLUGIN_DIR>` as the directory containing this plugin's `plugin.json` (three levels up from `scripts/film_narration_cli.py`). Invoke the bundled CLI using the plugin's own `pyproject.toml` environment (`uv run --project <PLUGIN_DIR> python ...`, or `<PLUGIN_DIR>/.venv/bin/python` once synced; only `ffmpeg`/`ffprobe` is required on system `PATH`):

```bash
uv run --project "<PLUGIN_DIR>" python \
  "<PLUGIN_DIR>/skills/film-tv-narration/scripts/film_narration_cli.py" \
  <subcommand> [args...]
```

> **macOS Sandbox Note**: Inside Antigravity's macOS sandbox, `uv run` may panic in `SystemConfiguration` (`exit 101`). If that happens, invoke `<PLUGIN_DIR>/.venv/bin/python` (or workspace `.venv/bin/python`) directly. Commands that access files outside the workspace, call cloud TTS APIs, or use `h264_videotoolbox` hardware encoding require `BypassSandbox: true`. See [references/troubleshooting-and-best-practices.md](./references/troubleshooting-and-best-practices.md) for the full operational playbook.

Store intermediate files for a run (combined subtitles, plot analysis, narration copy, clip JSON, sampled keyframes, rendered clips) in a dedicated working directory (e.g. `<output_dir>/work_<timestamp>/`).

## Fixed Task-to-Model Routing (Swarm Authorization)

This skill **explicitly instructs** you to use the `swarm` tool to pin each reasoning/creative/multimodal task to its designated Gemini 4 model and thinking level (`Low` / `Medium` / `High`). Expensive or non-default tiers (`Gemini 4 Carbon`, `Claude Opus 5.5`, `Claude Sonnet 5.5`) are **not** used by default. Read [references/model-routing.md](./references/model-routing.md) before spawning the first worker.

1. Call `swarm(action="models", all=true)` once at the start of a workflow to verify exact model identifiers and thinking-level variants available in the current session.
2. Call `swarm(action="title", title="Film TV Narration: <movie_name>")`.
3. Spawn workers with `workspace="inherit"` using the fixed model + thinking-level assignment:
   - **Coordinator**: `Orchestrator Gemini 4 Neon (High)`
   - **Subtitle correction / translation (`srt-helper`)**: `Gemini 4 Hydrogen (Low)`
   - **Keyframe visual verification & QA (`frame-checker` / `vf-check-*` / `vf-fix-*` / `render-qa`)**: `Gemini 4 Neon (Low)`
   - **Plot analysis + Antigravity web background (`plot-analyst`)**: `Gemini 4 Neon (High)`
   - **Narration copywriting (`copywriter`)**: `Gemini 4 Neon (High)`
   - **Segment planning & timestamp matching (`script-matcher` / `sm-part-*`)**: `Gemini 4 Neon (Medium)`
   - **Script JSON repair (`script-repairer`)**: `Gemini 4 Hydrogen (Medium)` for Round 1; escalate to `Gemini 4 Neon (High)` if Round 2–3 is needed
4. Always pass each worker the exact prompt rules from [references/prompt-templates.md](./references/prompt-templates.md) and absolute file paths of inputs/outputs so it writes clean artifacts without bloating chat context.
5. Kill completed workers with `swarm(action="kill", name=...)` once their outputs are saved and verified.

---

## End-to-End Workflow (6 Stages)

### Stage 0: Collect Parameters & Check Voice Profile
Confirm with the user (using sensible defaults if they want to start right away):
- **Video file(s)**: one or more local video paths (`mp4/mov/avi/flv/mkv/mpeg4`)
- **Subtitle file(s)**: optional existing `.srt` file(s); if absent, transcribe in Stage 1
- **Film / TV Title (`drama_name`)** & **Genre (`drama_genre`)**: e.g. `剧情/情感`, `悬疑/犯罪`, `动作/冒险`, `喜剧/轻松`, `科幻/奇幻`, `历史/战争`, `恐怖/惊悚`, or custom
- **Narration Language (`narration_language`)**: default `简体中文（中国）`
- **Target Word Count (`narration_word_count`)**: `100`–`5000` (default `500`)
- **Original Sound Ratio (`original_sound_ratio`)**: `0`–`90` in steps of 10 (default `30`%)
- **Output Settings**: aspect ratio (`16:9` / `9:16` / `1:1`), quality (`480p` / `576p` / `720p` / `1080p` / `1440p` / `2160p`), optional `--video-y` vertical offset, `--font-size` (`0` = auto-scale by resolution height), subtitle mask (optional), local BGM file (optional), Jianying draft export (optional).
  - *Ultrawide TV drama tip*: For `2.37:1` / `576P` sources (e.g. `864×364`), prefer `--aspect 16:9 --quality 576p --video-y 64` (avoid `--no-upscale` in `720p`/`1080p`, which creates 4-sided black bars) so the picture fills full `1024×432` width with a clean `80 px` bottom subtitle strip.
- **First-Hand-Only Mode & Series Continuity**: If the user provides local synopsis/character/actor-collage dictionaries, annotated screenshots, or asks to reuse prior-episode settings without external contamination, record those constraints up front and skip `search_web` in Stage 2.

Run `voice-config show` to check the active TTS engine:
- If `<PLUGIN_DIR>/config/mimo_tts.env` (or `~/.config/video-recap/config.env` or `MIMO_TTS_API_KEY`) is configured, `mimo_tts` (`mimo-v2.5-tts`) is selected automatically by default.
- Otherwise, zero-config `edge_tts` (`zh-CN-YunxiNeural`) is used automatically so any user can run out-of-the-box.
- Users can customize or switch engines anytime following [references/voice-config.md](./references/voice-config.md).

### Stage 1: Probe Media, Prepare Subtitles & Optional Visual Spot-Check
1. Run `probe --videos <v1> [v2 ...]` to inspect duration, resolution, and audio streams.
2. **Subtitles**:
   - If the user provided `.srt` files, run `prepare-subtitles --videos ... --subtitles ... --output <work_dir>/combined_subtitles.txt`.
   - Otherwise, run `transcribe --videos ... --backend <mimo|local|firered> --output-dir <work_dir>/subtitles` and then `prepare-subtitles`.
   - If subtitles have ASR typos or need translation to match `narration_language`, dispatch `srt-helper` (`Gemini 4 Hydrogen (Low)`) to clean/translate the SRT while preserving timestamps.
3. **Optional Multimodal Spot-Check & Character Disambiguation**:
   - When visual details (character appearance/multi-era youth vs. adult versions, key props, or ad/intro/outro boundaries) are ambiguous in subtitles, run `extract-sheets --video <v> --interval <sec> --subtitles <work_dir>/combined_subtitles.txt --output-dir <work_dir>/overview_sheets` (which defaults to compact `--format jpg`; or `extract-frames`) and dispatch `frame-checker` (`Gemini 4 Neon (Low)`, falling back to `Gemini 4 Hydrogen (Medium)` if needed) to inspect the images (plus any user-supplied actor-character photo collages) with `read_file`. Keep each visual worker at `≤ 6–8` compact images and omit full raw subtitle files; record exact intro/outro hard-exclusion timestamps and hardcoded-subtitle status in `<work_dir>/visual_notes.md`.

### Stage 2: Plot Analysis (`Gemini 4 Neon (High)`)
1. If web background is enabled and `drama_name` is provided (and the user has **not** restricted to first-hand sources only), **do NOT use Tavily** (`tavily_search.py` / `tavily_api_key`). Always use **Antigravity's built-in `search_web` tool** to gather public synopsis, official character names, and background context, and save concise findings to `<work_dir>/web_context.txt`.
2. Dispatch `plot-analyst` (`Gemini 4 Neon (High)`) with the `plot_analysis` rules from [references/prompt-templates.md](./references/prompt-templates.md), `<work_dir>/combined_subtitles.txt`, optional `<work_dir>/web_context.txt` / local first-hand docs, and optional `<work_dir>/visual_notes.md`. Have it write `<work_dir>/plot_analysis.md`.
3. **Human Checkpoint 1**: Present `<work_dir>/plot_analysis.md` to the user for review/edits before continuing.

### Stage 3: Narration Copywriting (`Gemini 4 Neon (High)`)
1. Dispatch `copywriter` (`Gemini 4 Neon (High)`) with the `narration_copy` rules from [references/prompt-templates.md](./references/prompt-templates.md), `<work_dir>/plot_analysis.md`, `<work_dir>/combined_subtitles.txt` (or `<work_dir>/visual_notes.md` + `plot_analysis.md`), `drama_name`, `drama_genre`, `narration_language`, and `narration_word_count`. Have it write plain text narration copy to `<work_dir>/narration_copy.txt`.
2. **Pre-Checkpoint QA & Annotated-Frame Enrichment (`v2`/`v3`)**:
   - Before presenting copy, run a quick sanity check on non-whitespace char count, forbidden Markdown/cliché cues, timeline/year arithmetic consistency, no verbatim `OST=1` pre-duplication, and no fourth-wall camera wording.
   - If the user provides annotated screenshots or scene notes (`第X集标注/`), inspect them across lightweight parallel visual shards (`≤ 6–8` compact JPEGs per worker, no full subtitle dump) into `<work_dir>/tradecraft_visual_details.md`, then dispatch `copywriter-v2` to weave those verified tradecraft/visual details into the user's edited base copy without overwriting their structure.
3. **Human Checkpoint 2**: Present `<work_dir>/narration_copy.txt` (or enriched `v2`) to the user for review or wording tweaks.

### Stage 4: Script Matching, Deterministic Validation & Mandatory Visual Scene Verification (`Gemini 4 Neon (Medium)` + `Gemini 4 Hydrogen (Medium)` + `Gemini 4 Neon (Low)`)
> **Stage 4 Speed & Context Hygiene Rules**:
> - **Zero-Image Coordinator**: Never call `read_file` on any contact sheet (`.jpg`/`.png`) directly in the main Coordinator conversation. Delegate ALL image inspection (Round-1 verification, Stage 4C micro-window mismatch fixing, and final re-verification) to fresh, zero-history `Gemini 4 Neon (Low)` workers.
> - **No Plan-Mode Flip-Flopping**: Once execution starts, do not toggle Plan Mode between checkpoints; keep the Coordinator model and prompt cache warm.
> - **Use Bundled CLI Subcommands**: Use `detect-scenes`, `split-episode`, `merge-scripts`, `slice-verify`, `batch-recheck-sheets`, and `apply-patches` instead of ad-hoc `python -c` scripts.

1. **Stage 4A — Scene-Cut Anchors & Sharded Script Matching**:
   - *(Recommended for dense cross-cut episodes)* Run `film_narration_cli.py detect-scenes --video <v> --output <work_dir>/scene_cuts.txt` (~5s) so `script-matcher` can align `OST=0` start timestamps right after real visual shot cuts (`+0.2s`), drastically reducing Round-1 mismatches.
   - *Long-episode sharding (`> 2,500` chars or `> 80` expected clips)*: Run `film_narration_cli.py split-episode --subtitles <work_dir>/combined_subtitles.txt --copy <work_dir>/narration_copy.txt --midpoint <sec_or_HH:MM:SS> --output-dir <work_dir>` to produce clean non-overlapping halves (`subtitles_part1/2.txt`, `copy_part1/2.txt`). Dispatch `sm-part-1` and `sm-part-2` (`Gemini 4 Neon (Medium)`) in parallel with `script_matching` rules from [references/prompt-templates.md](./references/prompt-templates.md), `<work_dir>/plot_analysis.md`, `<work_dir>/visual_notes.md`, optional `<work_dir>/scene_cuts.txt`, and `original_sound_ratio`.
   - Merge, renumber `_id` (`1..N`) + `"播放原片+<_id>"`, and validate 100% `OST=0` copy preservation in **one CLI call**:
     ```bash
     film_narration_cli.py merge-scripts \
       --inputs <work_dir>/script_part1.json <work_dir>/script_part2.json \
       --output <work_dir>/script_raw.json \
       --subtitles <work_dir>/combined_subtitles.txt \
       --videos <v1> [v2 ...] \
       --narration-copy <work_dir>/narration_copy.txt \
       --validated-output <work_dir>/script_validated.json
     ```
   - *(Short single-pass episodes)* Dispatch a single `script-matcher` (`Gemini 4 Neon (Medium)`) writing `<work_dir>/script_raw.json`, then run `film_narration_cli.py validate-script --script <work_dir>/script_raw.json --subtitles <work_dir>/combined_subtitles.txt --videos <v1> [v2 ...] --narration-copy <work_dir>/narration_copy.txt --output <work_dir>/script_validated.json`.
2. **Deterministic Repair (only if `"valid": false`)**:
   - Round 1: dispatch `script-repairer` (`Gemini 4 Hydrogen (Medium)`) with `script_repair` rules, the validation errors JSON, and the invalid script.
   - Round 2–3 (if still invalid): escalate to `Gemini 4 Neon (High)`. Re-run `validate-script` until `"valid": true`.
3. **Stage 4B — Mandatory Visual Scene Verification Gate (`verify-frames` + `slice-verify` + Parallel Checkers)**:
   - Never skip directly from `validate-script` to `render`. Run parallelized `verify-frames` (defaults to `--format jpg --rows 6`) and auto-shard with `slice-verify`:
     ```bash
     film_narration_cli.py verify-frames \
       --script <work_dir>/script_validated.json \
       --videos <v1> [v2 ...] \
       --output-dir <work_dir>/verify_sheets

     film_narration_cli.py slice-verify \
       --script <work_dir>/script_validated.json \
       --sheets-dir <work_dir>/verify_sheets \
       --output-dir <work_dir> \
       --max-sheets-per-shard 6
     ```
   - Dispatch parallel `vf-check-1..K` workers (`Gemini 4 Neon (Low)`, each reading only its `≤ 6` JPEGs + `vf_slice_k.json`, **no** full subtitle file) with Prompt Template §6 (`visual_verification`), then merge their concise reports.
4. **Stage 4C — Zero-Image Parallel Mismatch Fix & Re-Verification Loop (only if any `MISMATCH` exists)**:
   - **Never read `recheck_sheets` or `verify_sheets_recheck` images in the Coordinator**.
   - Cluster all mismatched `_id`s by timestamp window into `<work_dir>/recheck_windows.json` (`[{"name": "win_01", "clip_ids": [...], "start": s1, "end": s2, "interval": 1.5}, ...]`) and extract ALL micro-window sheets in **one CLI call**:
     ```bash
     film_narration_cli.py batch-recheck-sheets \
       --video <v> \
       --windows-json <work_dir>/recheck_windows.json \
       --subtitles <work_dir>/combined_subtitles.txt \
       --output-dir <work_dir>/recheck_sheets
     ```
   - Dispatch 2–4 fresh, parallel `vf-fix-1..N` workers (`Gemini 4 Neon (Low)`, `≤ 6–8` JPEGs each) using Prompt Template §7 (`Visual Mismatch Micro-Window Patching`) to inspect the micro-window sheets and output structured JSON patch files (`<work_dir>/patch_1.json .. patch_N.json`).
   - Apply all patches, renumber `_id`, re-validate 100% text preservation, AND extract recheck contact sheets for modified clips in **one CLI call**:
     ```bash
     film_narration_cli.py apply-patches \
       --script <work_dir>/script_validated.json \
       --patches <work_dir>/patch_1.json [<work_dir>/patch_2.json ...] \
       --output <work_dir>/script_raw.json \
       --subtitles <work_dir>/combined_subtitles.txt \
       --videos <v1> [v2 ...] \
       --narration-copy <work_dir>/narration_copy.txt \
       --validated-output <work_dir>/script_validated.json \
       --verify-output-dir <work_dir>/verify_sheets_recheck
     ```
   - Dispatch a fresh `vf-recheck-final` worker (`Gemini 4 Neon (Low)`) to inspect `<work_dir>/verify_sheets_recheck/verify_sheet_*.jpg` and write/finalize `<work_dir>/visual_verification.md` until **100% (`N/N`) pass**.
5. **Human Checkpoint 3**: Show the validated clip count, visual verification pass status (e.g., `N/N clips visually verified`), estimated duration, OST ratio, clickable link to `<work_dir>/script_validated.json` and `<work_dir>/visual_verification.md`, and active voice configuration (`voice-config show`). Offer `test-tts` preview if desired.

### Stage 5: Render Final Video & Zero-Image Post-Render Verification (`render-qa`)
> **Stage 5 Speed & Context Hygiene Rules**:
> - **No Plan-Mode Toggle at Checkpoint 3**: Start rendering immediately in the active execution mode so the Coordinator model and prompt cache stay warm.
> - **Zero-Image Coordinator**: Never call `read_file` on `verify_render/sheet_*.jpg` directly in the main Coordinator conversation; always delegate final visual QA to a fresh, zero-history `render-qa` (`Gemini 4 Neon (Low)`) worker.

1. Run `film_narration_cli.py render` with `--qa-output-dir <work_dir>/verify_render` so rendering, `sync_audit`, and representative 12-frame (`OST=0` + `OST=1`) QA sheet extraction finish in **one single CLI call**:
   ```bash
   film_narration_cli.py render \
     --script <work_dir>/script_validated.json \
     --videos <v1> [v2 ...] \
     --output <work_dir>/final_narration.mp4 \
     --aspect <16:9|9:16|1:1> \
     --quality <480p|576p|720p|1080p|1440p|2160p> \
     [--video-y <px>] [--font-size 0] [--subtitle-mask] [--bgm-file <path>] \
     [--reuse-tts-script <prev_script.json> --reuse-tts-dir <prev_work>/tts_audio] \
     --qa-output-dir <work_dir>/verify_render
   ```
   - On iterative fixes (`v2`, `v3`, ...), **never overwrite** prior output files; use a new output filename and pass `--reuse-tts-script` + `--reuse-tts-dir` to reuse unchanged TTS audio with zero extra API calls.
   - *(Standalone QA for already-rendered or subtitle-re-burned videos)* Run `film_narration_cli.py stage5-qa --video <work_dir>/final_narration.mp4 --output-dir <work_dir>/verify_render` (auto-detects `<work_dir>/render_build/render_manifest.json` and `narration.srt`).
2. **Mandatory Post-Render Verification Gate (`sync_audit` + `render-qa` Worker)**:
   - Inspect `sync_audit` in the `render` (or `stage5-qa`) JSON output and confirm `passed: true` (`av_delta_seconds <= 0.25` and `ost0_tail_gap_over_500ms_count == 0`).
   - Dispatch a fresh, zero-history `render-qa` worker (`Gemini 4 Neon (Low)`) with Prompt Template §8 (`Post-Render Visual QA`) and the `verify_render/sheet_*.jpg` paths (typically 2 compact JPEGs) to verify CJK subtitle glyph rendering (no tofu boxes), framing/black bars, hardcoded-subtitle clearance, and subtitle-to-scene sync. Kill `render-qa` once its concise 5-line verdict is received.
   - Report the rendered video path with a clickable `file://` link along with resolution, duration, `sync_audit`, and `render-qa` summary.

### Stage 6 (Optional): Export Jianying Draft
If the user requests a Jianying draft, run `film_narration_cli.py export-jianying --script <work_dir>/script_validated.json --videos ... --draft-dir <jianying_draft_folder> --draft-name <name>` and report the exported draft path.
