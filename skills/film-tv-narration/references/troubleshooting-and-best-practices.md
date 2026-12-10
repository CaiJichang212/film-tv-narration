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

1. **Native `.srt` / `.ass` / `.ssa` Support & Automatic Markup Stripping**:
   - `prepare-subtitles` natively parses `.srt`, `.ass`, and `.ssa` subtitle files (stripping `<font ...>`, `<i>`, `<b>`, and `{\...}` ASS tags, ignoring `Comment:`/vector-drawing lines, converting `\N` to spaces, and inserting a clean blank line after `# 视频 N:` headers so `split-episode` never swallows Cue #1). Pass `--keep-tags` only if raw markup is explicitly needed.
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
3. **Silent Post-Dialogue Ending Footage vs. `validate-script` & Hard Exclusions**:
   - Always pass `--videos <v1> ...` and `--exclude-ranges "00:00:00-00:00:08,..."` to `validate-script`, `merge-scripts`, and `apply-patches`. When real video files are provided, `validate-script` validates timestamps against the true video duration (bounded by `--exclude-ranges`) instead of capping at `last_subtitle_end + 5s`, so silent suspense endings can be split cleanly into standard 20–35 char clips rather than forced into one 80+ char clip.
4. **Mandatory Pre-Render Gate (`verify-frames` + `slice-verify` + `vf-check-*`)**:
   - Always run `verify-frames --compact` and `slice-verify` (each `vf_slice_k.json` embeds exact absolute `sheet_paths` to prevent missing-subdirectory errors) and have parallel `vf-check-*` workers inspect every `verify_sheet_*.jpg`.
   - Enforce **Opening-Frame Priority (`OST=0`)**: Frame `[1/2]` (~20% into the clip) must already depict the target scene/character. Because `_render_single_clip` trims from the tail when TTS is shorter than the clip window, a clip whose target scene only appears at `[2/2]` will show the wrong scene in the rendered video!
5. **Unified Script JSON Shape**:
   - Sharded inputs (`script_part*.json`) may be either `{"items": [...]}` or a top-level list `[...]`, while `vf_slice_*.json` / `recheck_slice.json` use `{"sheet_paths": [...], "clips": [...]}`. All CLI subcommands normalize via `_extract_script_items`, and canonical validated outputs (`script_raw.json`, `script_validated.json`) are always top-level JSON arrays `[...]`.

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
4. **Long-Episode `script-matcher` `EOF` Deadlock & 4-Shard Sandbox Protocol**:
   - **Symptom**: On 3,000+ char scripts (`150+` clips), a single `script-matcher` stalls, OR when `WORK_DIR` is outside the workspace, a sandboxed worker generates a 900-line JSON in `/tmp`, reads the entire JSON back via `read_file`, and tries to re-emit it via `write_file`, triggering repeated upstream `streamGenerateContent: EOF` loops.
   - **Fix**:
     1. Run `stage1-prep` (or `detect-scenes --compact`) for shot-boundary anchors and run `film_narration_cli.py split-episode --subtitles ... --copy ... --scene-cuts ... --output-dir <work_dir>` (auto-defaults to **4 shards** `sm-part-1..4` when copy `> 3,000` chars, or 2 shards otherwise; each shard gets its own `scene_cuts_part{k}.txt`).
     2. **Never read back >300-line JSON to re-emit via `write_file`**: when `WORK_DIR` is outside the workspace, let each `sm-part-k` write & self-check `script_part{k}.json` inside `/tmp/narratoai_<run_id>/`, report the absolute path on the board, and have the Coordinator run one `BypassSandbox: true` `merge-scripts --inputs /tmp/.../script_part1.json ... --output <work_dir>/script_raw.json --subtitles ... --videos ... --narration-copy ... --exclude-ranges ... --validated-output <work_dir>/script_validated.json`.
5. **Zero-Image Coordinator, `< 120k` Context Budget & One-Round Stage 4C Convergence**:
   - **Symptom**: Reading contact sheets, plugin source code, large external case compilations, or full `vf_part_*.md` in Coordinator bloats context past 300k tokens (slowing every turn from 12s to 40–59s and causing 5-minute timeouts); coarse `1.5s` recheck windows miss 1.5s close-ups; missing locked neighbors cause patch overlaps; `vf-recheck-final` reading 1,800-line full scripts takes 144s instead of 20s; double-quoted `zsh` `python -c "..."` with Markdown backticks corrupts reports.
   - **Fix**:
     1. **Never** call `read_file` on images, plugin `.py` source, 600+ line docs, or full `vf_part_*.md` in Coordinator; pass `--compact` on verbose CLI calls; harvest parallel workers in batches (avoid per-worker wakeup/kill churn); never toggle Plan Mode once execution starts; hand off from Phase A (Stage 0–3) to Phase B (Stage 4–5) via `<work_dir>/run_state.json` if context approaches `120k` after Checkpoint 2.
     2. Run `film_narration_cli.py assemble-vf-report --parts vf_part_*.md --script script_validated.json --output visual_verification.md` (zero shell backtick hazards; never use double-quoted `python -c "..."` with backticks—if ad-hoc Python is ever needed, use single-quoted heredoc `python3 - <<'PY'`).
     3. Run `film_narration_cli.py plan-recheck --script ... --vf-report visual_verification.md --video ... --scene-cuts ... --subtitles ... --exclude-ranges ... --output-dir recheck_sheets --extract --compact` to auto-cluster mismatches with adaptive **`0.5s`/`0.75s`/`1.5s`** intervals, locked neighbors, exact `free_gaps`, and balanced `recheck_shard_1..N.json`.
     4. Dispatch parallel `vf-fix-1..N` (`Gemini 4 Neon (Low)`) reading only their `recheck_shard_k.json` + JPEGs to output `patch_1..N.json` (proactively splitting dual-beat short close-ups on Round 1 via `replace_with`).
     5. Run `film_narration_cli.py apply-patches ... --exclude-ranges ... --verify-output-dir verify_sheets_recheck --compact` (automatically emits lightweight `verify_sheets_recheck/recheck_slice.json` containing only modified clips + sheet paths), dispatch a fresh `vf-recheck-final` (~20s) reading only `recheck_slice.json` + those JPEGs, and finalize with `assemble-vf-report --recheck vf_recheck_final.md`.
6. **Copy, Role-Dictionary & First-Hand-Only QA Checklist Before Checkpoint 2**:
   - **Deterministic `audit-copy`**: Always run `film_narration_cli.py audit-copy --copy <narration_copy.txt> --subtitles <combined_subtitles.txt> --target-chars <N> --forbid ... --require ... --terms ...` before Checkpoint 2; give `copywriter` a `±7%` tolerance band and max 1 localized `edit_file` pass to avoid 6-round full-file rewrite loops.
   - **Role dictionary on ALL visual workers**: Attach lightweight `_演员角色对照.csv` to every Stage 1 visual worker (including intro/outro boundary checkers) so character names are never misspelled.
   - **Anti-spoiler & real-case compliance**: Never import future-episode plots into current narration; if the user supplies local authoritative real-world case compilations, enforce the 3 compliance redlines (separate fiction from reality, official public pseudonyms/outcomes only with zero actionable details, anchor to statutes/public hotlines).
   - **Manual-note cross-check & timeline math**: When manual notes conflict with on-screen subtitle years/durations, subtitles win; avoid `"镜头正对着..."` fourth-wall wording; avoid verbatim-quoting an `OST=1` line right before the `OST=1` clip.
