---
name: film-tv-narration
description: >-
  Standalone end-to-end Film & TV Narration (影视解说) plugin with pure FFmpeg media
  pipelines, fixed task-routed Gemini 4 / Claude Sonnet 5.5 models (with thinking
  levels), Antigravity native web search, and user-customizable TTS voice engines
  (MiMo TTS, Edge TTS, Doubao, Qwen3, Azure, IndexTTS, OmniVoice, VoxCPM).
---

# Film & TV Narration (影视解说) — Standalone Plugin

This skill provides a **100% self-contained** Film & TV Narration workflow inside Antigravity. It has **zero dependency on the NarratoAI source repository**: all reasoning runs natively on Antigravity's **Gemini 4** and **Claude Sonnet 5.5** models, web background uses Antigravity's built-in `search_web`, and all media/ASR/TTS/FFmpeg/Jianying operations run via the plugin's bundled Python scripts.

## Environment & CLI Entrypoint

Resolve `<PLUGIN_DIR>` as the directory containing this plugin's `plugin.json` (three levels up from `scripts/film_narration_cli.py`). Invoke the bundled CLI using the plugin's own `pyproject.toml` environment (`uv run --project <PLUGIN_DIR> python ...`, or `<PLUGIN_DIR>/.venv/bin/python` once synced; only `ffmpeg`/`ffprobe` is required on system `PATH`):

```bash
uv run --project "<PLUGIN_DIR>" python \
  "<PLUGIN_DIR>/skills/film-tv-narration/scripts/film_narration_cli.py" \
  <subcommand> [args...]
```

Store intermediate files for a run (combined subtitles, plot analysis, narration copy, clip JSON, sampled keyframes, rendered clips) in a dedicated working directory (e.g. `<output_dir>/work_<timestamp>/`).

## Fixed Task-to-Model Routing (Swarm Authorization)

This skill **explicitly instructs** you to use the `swarm` tool to pin each reasoning/creative/multimodal task to its designated model and thinking level (`Low` / `Medium` / `High`). Expensive tiers (`Claude Opus 5.5` and `Gemini 4 Carbon`) are **not** used by default. Read [references/model-routing.md](./references/model-routing.md) before spawning the first worker.

1. Call `swarm(action="models", all=true)` once at the start of a workflow to verify exact model identifiers and thinking-level variants available in the current session.
2. Call `swarm(action="title", title="Film TV Narration: <movie_name>")`.
3. Spawn workers with `workspace="inherit"` using the fixed model + thinking-level assignment:
   - **Coordinator**: `Orchestrator Gemini 4 Neon (High)`
   - **Subtitle correction / translation (`srt-helper`)**: `Gemini 4 Hydrogen (Low)`
   - **Keyframe visual verification (`frame-checker`)**: `Gemini 4 Neon (Low)`
   - **Plot analysis + Antigravity web background (`plot-analyst`)**: `Gemini 4 Neon (High)`
   - **Narration copywriting (`copywriter`)**: `Claude Sonnet 5.5 (High)`
   - **Segment planning & timestamp matching (`script-matcher`)**: `Claude Sonnet 5.5 (Medium)`
   - **Script JSON repair (`script-repairer`)**: `Gemini 4 Hydrogen (Medium)` for Round 1; escalate to `Claude Sonnet 5.5 (High)` if Round 2–3 is needed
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
- **Output Settings**: aspect ratio (`16:9` / `9:16` / `1:1`), quality (`480p`–`2160p`), subtitle mask (optional), local BGM file (optional), Jianying draft export (optional)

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
3. **Optional Multimodal Spot-Check**:
   - When visual details (character appearance, key props, on-screen text, or ad/intro boundaries) are ambiguous in subtitles, run `extract-frames --video <v> --timestamps <t1,t2,...> --output-dir <work_dir>/frames` and dispatch `frame-checker` (`Gemini 4 Neon (Low)`) to inspect the extracted JPGs with `read_file`.

### Stage 2: Plot Analysis (`Gemini 4 Neon (High)`)
1. If web background is enabled and `drama_name` is provided, **do NOT use Tavily** (`tavily_search.py` / `tavily_api_key`). Always use **Antigravity's built-in `search_web` tool** to gather public synopsis, official character names, and background context, and save concise findings to `<work_dir>/web_context.txt`.
2. Dispatch `plot-analyst` (`Gemini 4 Neon (High)`) with the `plot_analysis` rules from [references/prompt-templates.md](./references/prompt-templates.md), `<work_dir>/combined_subtitles.txt`, optional `<work_dir>/web_context.txt`, and optional visual notes. Have it write `<work_dir>/plot_analysis.md`.
3. **Human Checkpoint 1**: Present `<work_dir>/plot_analysis.md` to the user for review/edits before continuing.

### Stage 3: Narration Copywriting (`Claude Sonnet 5.5 (High)`)
1. Dispatch `copywriter` (`Claude Sonnet 5.5 (High)`) with the `narration_copy` rules from [references/prompt-templates.md](./references/prompt-templates.md), `<work_dir>/plot_analysis.md`, `<work_dir>/combined_subtitles.txt`, `drama_name`, `drama_genre`, `narration_language`, and `narration_word_count`. Have it write plain text narration copy to `<work_dir>/narration_copy.txt`.
2. **Human Checkpoint 2**: Present `<work_dir>/narration_copy.txt` to the user for review or wording tweaks.

### Stage 4: Script Matching & Deterministic Validation Loop (`Claude Sonnet 5.5 (Medium)` + `Gemini 4 Hydrogen (Medium)`)
1. Dispatch `script-matcher` (`Claude Sonnet 5.5 (Medium)`) with the `script_matching` rules from [references/prompt-templates.md](./references/prompt-templates.md), `<work_dir>/plot_analysis.md`, `<work_dir>/narration_copy.txt`, `<work_dir>/combined_subtitles.txt`, and `original_sound_ratio`. Have it write strict JSON to `<work_dir>/script_raw.json`.
2. Run deterministic validation:
   ```bash
   film_narration_cli.py validate-script \
     --script <work_dir>/script_raw.json \
     --subtitles <work_dir>/combined_subtitles.txt \
     --videos <v1> [v2 ...] \
     --output <work_dir>/script_validated.json
   ```
3. If `validate-script` returns `"valid": false`:
   - Round 1: dispatch `script-repairer` (`Gemini 4 Hydrogen (Medium)`) with `script_repair` rules, the validation errors JSON, and the invalid script.
   - Round 2–3 (if still invalid): escalate to `Claude Sonnet 5.5 (High)` to fix remaining structural/timing errors.
   - Re-run `validate-script` until `"valid": true`.
4. **Human Checkpoint 3**: Show the validated clip count, estimated duration, OST ratio, clickable link to `<work_dir>/script_validated.json`, and active voice configuration (`voice-config show`). Offer `test-tts` preview if desired.

### Stage 5: Render Final Video
Run `film_narration_cli.py render --script <work_dir>/script_validated.json --videos <v1> [v2 ...] --output <work_dir>/final_narration.mp4 --aspect <16:9|9:16> --quality <480p|720p|1080p|1440p|2160p>` (plus optional `--subtitle-mask`, `--bgm-file`, or per-run `--tts-engine` / `--voice-name` overrides). Report the rendered video path with a clickable `file://` link.

### Stage 6 (Optional): Export Jianying Draft
If the user requests a Jianying draft, run `film_narration_cli.py export-jianying --script <work_dir>/script_validated.json --videos ... --draft-dir <jianying_draft_folder> --draft-name <name>` and report the exported draft path.
