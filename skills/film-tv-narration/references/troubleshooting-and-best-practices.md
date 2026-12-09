# Film & TV Narration Troubleshooting & Best Practices Playbook

Distilled from real-world end-to-end production runs (including multi-round visual, framing, and A/V sync audits). Consult this playbook whenever setting up a new run, debugging render anomalies, or iterating on a `v2`/`v3` revision.

---

## 1. Environment, Python Venv & Sandbox Execution

1. **`uv run` panic inside macOS Antigravity sandbox (`exit 101`)**:
   - **Symptom**: `uv run` panics in `system-configuration/src/dynamic_store.rs: Attempted to create a NULL object`.
   - **Fix**: Invoke the synced virtualenv Python directly instead of `uv run`:
     - Prefer `<PLUGIN_DIR>/.venv/bin/python` if present, otherwise fallback to the workspace root `.venv/bin/python` or `python3` with dependencies installed.
2. **When `BypassSandbox: true` is legitimately required**:
   - Commands reading/writing project assets outside the current workspace (e.g. `~/Documents/...` or `~/.gemini/config/narratoai-film-narration/`).
   - Network TTS/ASR calls (`test-tts`, `transcribe`, `render` with cloud TTS like MiMo/Edge/Doubao/Qwen3) or local proxy connections (`127.0.0.1:7890`).
   - Apple Silicon `h264_videotoolbox` hardware encoding (inside the macOS sandbox, `media_engine.py` runs a 1-frame `lavfi` probe and safely falls back to `libx264` CPU if VideoToolbox returns exit `187`; running `render` with `BypassSandbox: true` unlocks 10–15× hardware acceleration).
3. **Chinese filenames in macOS terminal output**:
   - Prefix shell inspection commands with `LC_ALL=en_US.UTF-8` when listing directories containing CJK filenames so `ls` does not display `?` placeholders.

---

## 2. Subtitle Cleaning, Fonts & Resolution-Aware Framing

1. **Automatic HTML/ASS Tag Stripping**:
   - `prepare-subtitles` automatically strips `<font ...>`, `<i>`, `<b>`, and `{\...}` ASS styling tags from `.srt` files (pass `--keep-tags` only if raw markup is explicitly needed). This saves LLM tokens and keeps contact-sheet headers clean.
2. **Never Use `PingFang SC` with FFmpeg `libass` on macOS**:
   - **Symptom**: All Chinese subtitles silently render as tofu boxes (`□□□`) with zero FFmpeg errors.
   - **Fix**: Default font is `Hiragino Sans GB` (with cross-platform CJK font fallback for contact-sheet `drawtext`). Always inspect a rendered frame after Stage 5 to verify glyph rendering.
3. **Always Use Explicit ASS (`PlayResX`/`PlayResY`) + Auto Font Scaling (`--font-size 0`)**:
   - **Why**: Raw SRT `force_style` without `PlayResY` causes `libass` to assume `PlayResY=288` and scale font size by `height / 288` (2.5× oversized at 720p).
   - `media_engine.py` generates `.ass` with explicit `PlayResX`/`PlayResY` and auto-scales `--font-size 0` proportionally (`~24px` at `576p`, `~30px` at `720p`, `~45px` at `1080p`), while adapting `max_chars` (`24` for landscape, `16` for `9:16` portrait).
4. **Avoiding 4-Sided Black Bars on Ultrawide (`2.37:1`) / `576P` TV Dramas**:
   - **Pitfall**: Combining `--quality 720p` (or `1080p`) with `--no-upscale` on an `864×364` source creates huge black borders on all 4 sides (208 px left/right + 178 px top/bottom).
   - **Recommended Layout**: Use `--quality 576p --video-y 64` (without `--no-upscale`). This scales the `2.37:1` picture cleanly to full canvas width (`1024×432`) positioned at `y=64`, eliminating side black bars while reserving a crisp `80 px` bottom strip for narration subtitles below any burned-in original drama subtitles.

---

## 3. Scene-to-Narration Alignment & Visual Verification SOP

1. **Map Scene Boundaries Before Stage 4 (Especially for Cross-Cuts & Flashbacks)**:
   - Before `script-matcher` writes `script_raw.json`, run `extract-sheets --video <v> --interval 25 --subtitles <work_dir>/combined_subtitles.txt --output-dir <work_dir>/overview_sheets` whenever a video has frequent cross-cuts (交叉剪辑), flashbacks (闪回), or voice-over/sound bridges (声画错位).
   - Note intro/outro hard-exclusion timestamps (e.g. license card, opening credits, ending song) and mark cross-cut location switches explicitly so narration stays inside the matching location's sub-window.
2. **Hook Clip Timestamp Allocation**:
   - Because `validate-script` enforces strict non-overlap within each `video_id`, opening hook clips (`_id=1..N`) that preview later plot moments must claim small dedicated sub-windows so they do not starve or shift the later chronological scene.
3. **Pre-Dialogue Opening Footage vs. `validate-script`**:
   - `validate-script` checks that every clip overlaps `[first_subtitle_start - 5s, last_subtitle_end + 5s]`. Avoid assigning clips to completely silent opening seconds before `first_subtitle_start - 5s` unless you intentionally extend the clip's `end_ms` into that range.
4. **Mandatory Pre-Render Gate (`verify-frames` + `frame-checker`)**:
   - Always run `verify-frames` and have `frame-checker` inspect every `verify_sheet_*.png`.
   - Enforce **Opening-Frame Priority (`OST=0`)**: Frame `[1/2]` (~20% into the clip) must already depict the target scene/character. Because `_render_single_clip` trims from the tail when TTS is shorter than the clip window, a clip whose target scene only appears at `[2/2]` will show the wrong scene in the rendered video!

---

## 4. Audio-Subtitle Sync, Pacing & Fast Iteration

1. **TTS-Master Timeline Rule (`OST=0`)**:
   - For every `OST=0` clip, synthesized TTS duration (`tts_dur`) is the master duration:
     - If `clip_dur >= tts_dur`: video is trimmed to `tts_dur` (never `apad` silence onto the end of shorter TTS, which causes silent trailing gaps and subtitle drift).
     - If `tts_dur > clip_dur`: video never bleeds past `end_ms`; it smoothly slows down (capped at `1.6×`) and freeze-pads (`tpad`) only if still short.
   - **Script Budget Rule**: Keep `OST=0` narration concise (`15–32` Chinese chars, ~3–7s) and target `tts_dur / clip_dur <= 1.35` so renders avoid freeze-frames.
2. **Acoustic Pause Snapping**:
   - `media_engine.py` runs FFmpeg `silencedetect` (`noise=-35dB:d=0.12`) on each TTS clip and snaps internal multi-chunk subtitle boundaries to natural vocal pauses within `min(actual_dur_ms, tts_dur_ms)`.
   - To debug any remaining sync complaint, inspect the TTS waveform directly:
     ```bash
     ffmpeg -i <work_dir>/render_build/tts_audio/tts_0002.mp3 -af silencedetect=noise=-35dB:d=0.12 -f null -
     ```
3. **Mandatory Post-Render Gate (`sync_audit` + `stage5-qa` + `render-qa` Worker)**:
   - Pass `--qa-output-dir <work_dir>/verify_render` directly to `render` (or run `film_narration_cli.py stage5-qa --video <final.mp4> --output-dir <work_dir>/verify_render` for existing renders) so `sync_audit` verification and 12-frame `OST=0`/`OST=1` QA sheet extraction run in one CLI call.
   - Confirm `sync_audit.passed` is `true` (`av_delta_seconds <= 0.25`, `ost0_tail_gap_over_500ms_count == 0`, `ost0_max_tail_gap_ms` typically `< 100 ms`).
   - Dispatch a fresh, zero-history `render-qa` (`Gemini 4 Neon (Low)`) worker to inspect `verify_render/sheet_*.jpg` (never call `read_file` on images in the Coordinator turn) and confirm CJK glyph rendering, framing/black bars, and subtitle-to-scene alignment.
4. **Fast, Zero-Waste Re-Renders (`v2`/`v3`)**:
   - Never overwrite a previous delivery (name iterations `...-v2.mp4`, `...-v3.mp4` with separate `--work-dir render_build_v2`).
   - Pass `--reuse-tts-script <prev_script.json> --reuse-tts-dir <prev_work>/tts_audio` to reuse unchanged TTS audio files with zero extra API calls.
   - For **subtitle-only or style-only fixes** (font, size, margin) where clips and audio are unchanged, re-burn `narration.ass` directly onto `render_build/merged_raw.mp4` with `-c:a copy` and hardware encoding (~1 min for a 15-min video).

---

## 5. Swarm Stability, Lightweight Sharding & Multi-Round QA Playbook

Distilled from complex multi-timeline episode production (flashbacks + dense cross-cuts + 120+ clips + user-annotated screenshot enrichment):

1. **Multimodal Worker Stalls on Large PNGs + Full Subtitles**:
   - **Symptom**: A single visual worker hangs or times out when asked to read 20–40 raw 2–3 MB PNGs alongside a 3,000-line `combined_subtitles.txt`.
   - **Fix**: `extract-sheets` and `verify-frames` default to compact FFmpeg `--format jpg` (`--rows 6` on `verify-frames`, cutting ~42 PNGs down to ~21 JPEGs). Partition verification across **2–3 parallel shards** (`vf-check-1..3`), giving each worker **`≤ 6–8` compact JPEGs** and its clip JSON slice only—**never** attach full multi-thousand-line subtitles to visual workers.
2. **Plugin `.venv` Pure-FFmpeg Boundary (No `PIL`/`Pillow`)**:
   - **Symptom**: Ad-hoc image-packing scripts executed with `<PLUGIN_DIR>/.venv/bin/python` fail with `ModuleNotFoundError: No module named 'PIL'`.
   - **Fix**: The plugin's `pyproject.toml` intentionally keeps zero Pillow dependency and uses pure FFmpeg (`mjpeg -q:v 4`, `xstack`). Always rely on `film_narration_cli.py extract-sheets --format jpg` and `verify-frames --format jpg` rather than writing Pillow helpers inside plugin workflows.
3. **Worker `PERMISSION_DENIED (403)` & Killed Roster Name Collision**:
   - **Symptom**: A swarm worker fails at launch with `PERMISSION_DENIED (403)` on a specific model tier, or `swarm(action="add")` errors with `the swarm already has a member named "<name>"` after killing a previous worker.
   - **Fix**: Switch immediately along the cost-safe fallback chain in `model-routing.md` (e.g., `Gemini 4 Neon (Low)` -> `Gemini 4 Hydrogen (Medium)`) and inform the user. Never reuse a killed worker's exact name—always append a version or shard suffix (`frame-checker-2`, `copywriter-v2`, `vc-shard-1..3`).
4. **Long-Episode `script-matcher` EOF / Timeout**:
   - **Symptom**: On 3,500+ char scripts (`100+` clips), a single `script-matcher` pass reading full copy + full 3,000-line subtitles + visual logs can stall or hit output limits.
   - **Fix**: Run `film_narration_cli.py detect-scenes --video <v> --output <work_dir>/scene_cuts.txt` for shot-boundary anchors and `film_narration_cli.py split-episode --subtitles ... --copy ... --midpoint ... --output-dir <work_dir>` to partition cleanly into two non-overlapping halves (`sm-part-1` and `sm-part-2`). Merge, renumber `_id`/`播放原片+<_id>`, and validate 100% text preservation in one command with `film_narration_cli.py merge-scripts --inputs script_part1.json script_part2.json --output script_raw.json --subtitles ... --videos ... --narration-copy ... --validated-output script_validated.json`.
5. **Zero-Image Coordinator & Parallel Micro-Window Fix Loop for Stage 4C Mismatches**:
   - **Symptom**: Reading 30–50 micro-window / recheck JPEG sheets directly in the Coordinator's main conversation context bloats context past 330k–360k tokens, causing 180–280s per-turn latency and repeated 5-minute `stream idle timeout` failures that also poison Stage 5.
   - **Fix**:
     1. **Never** call `read_file` on images in the main Coordinator turn.
     2. Auto-shard Round-1 verification with `film_narration_cli.py slice-verify --script ... --sheets-dir ... --output-dir ... --max-sheets-per-shard 6`.
     3. Cluster all mismatched `_id`s into `<work_dir>/recheck_windows.json` and run `film_narration_cli.py batch-recheck-sheets` in one CLI call.
     4. Dispatch 2–4 fresh, parallel `vf-fix-1..N` (`Gemini 4 Neon (Low)`) workers to inspect `≤ 6–8` JPEGs each and write structured JSON patch files (`patch_1.json .. patch_N.json`).
     5. Run `film_narration_cli.py apply-patches --script ... --patches patch_*.json --output script_raw.json --subtitles ... --videos ... --narration-copy ... --validated-output script_validated.json --verify-output-dir verify_sheets_recheck` in **one CLI call**, then dispatch a fresh `vf-recheck-final` (`Gemini 4 Neon (Low)`) worker to confirm **`N/N` PASS**.
     6. Keep the Coordinator model consistent across Checkpoints (avoid toggling Plan Mode once execution begins) so prompt caching remains active.
6. **Copy & First-Hand-Only QA Checklist Before Checkpoint 2**:
   - **Anti-spoiler isolation**: Never import future-episode plots (or unshown characters from series synopsis) into the current episode's narration.
   - **Multi-era & cast disambiguation**: Verify actor-character photo collages and on-screen identity cards (e.g., young flashback actor vs. adult lead; exact spelling of on-screen character names) before copywriting.
   - **Timeline math & fourth-wall check**: Verify flashback year + contract years vs. elapsed disappearance years; avoid `"镜头正对着..."` when describing in-scene props; avoid verbatim-quoting an `OST=1` line right before the `OST=1` clip.
