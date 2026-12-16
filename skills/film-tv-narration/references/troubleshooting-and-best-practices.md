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

1. **Native `.srt` / `.ass` / `.ssa` Support, BOM-First UTF-16 Decoding & Batch Sync Calibration**:
   - `prepare-subtitles` and `read_subtitle_text` detect BOMs (`UTF-8 BOM`, `UTF-16 LE/BE`) before falling back to `UTF-8`/`GB18030`/`GBK`, natively parse `.srt`/`.ass`/`.ssa` (stripping `<font ...>`, `<i>`, `<b>`, and `{\...}` ASS tags, ignoring `Comment:`/vector-drawing lines, converting `\N` to spaces), and support affine `--time-scale` + `--offset-seconds`.
   - **Bilibili / Platform Re-Encode `1.001x` Drift, Censored 25fps `.ass` Alignment & Cached MLX Whisper SOP**: Streaming masters (`23.976 fps`) re-encoded by platforms to `25 fps` often preserve `23.976 fps` playback duration while fansub `.ass` files are timed to `24.000 fps` (`24 / 23.976 = 1.001`). In the first 10 minutes this looks synced (`+0.1s..+0.5s`), then progressively drifts **`+2.2s..+2.7s` early** by episode end. Always run `film-narration audit-subtitles --dir <media_dir> --compact` (pure-FFmpeg 300–3000 Hz speech-band envelope + stdlib FFT across full episodes + 4-min windowed cut detection) and `film-narration calibrate-subtitles --dir <media_dir> --auto --verify` before Stage 1–4. Original subtitles are backed up non-destructively to `_sub_backup/`, `.ass` styles/tags are preserved, UTF-16 files are normalized to UTF-8, and any episode with `has_mid_cut: true` is safely skipped for segmented alignment. For censored 25fps masters needing ASR-assisted DP bilingual `.ass` alignment (or local transcription), `--backend mlx` resolves locally cached HuggingFace MLX Whisper snapshots automatically (`whisper-base.en-mlx` for English dialogue, `whisper-large-v3-turbo` for Chinese/multilingual) with `condition_on_previous_text=False` to prevent repetition hallucinations.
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
3. **Mandatory Post-Render Gate (`sync_audit` + `stage5-qa` + `render-qa` Hard Re-Render Gate)**:
   - Pass `--qa-output-dir <work_dir>/verify_render` directly to `render` (or run `film-narration stage5-qa --video <final.mp4> --output-dir <work_dir>/verify_render` for existing renders) so `sync_audit` verification and 12-frame `OST=0`/`OST=1` QA sheet extraction run in one CLI call.
   - Confirm `sync_audit.passed` is `true` (`av_delta_seconds <= 0.25`, `ost0_tail_gap_over_500ms_count == 0`, `ost0_max_tail_gap_ms` typically `< 100 ms`).
   - Dispatch a fresh, zero-history `render-qa` (`Gemini 4 Neon (Medium)`, or `Gemini 4 Neon (High)` on re-QA after `FAIL`) worker to inspect `verify_render/sheet_*.jpg` (never call `read_file` on images in the Coordinator turn) and confirm CJK glyph rendering, framing/black bars, and subtitle-to-scene alignment.
   - **Hard Re-Render Gate on `render-qa: FAIL` & Auto-Bottom-Bar Default**: When `Hardcoded Subtitles: yes` is detected and `--subtitle-mask` is OFF (the default), `render` automatically enables `--auto-bottom-bar` (92% top-anchored scale + proportional `8%` black bottom bar, e.g. `86px` at `1080p`, using fast `flags=fast_bilinear`; pass `--no-auto-bottom-bar` to explicitly opt out) so narration subtitles clear original hardcoded subtitles on the very first render. If `render-qa` still returns `Verdict: FAIL` (e.g., clipped framing or subtitle overlap), **never deliver the failed file** — immediately re-render to a new output path with `--auto-bottom-bar` (or adjusted `--video-y`) and `--tts-cache-dir auto` (reusing `.tts_cache` for a ~30s re-render), then run a fresh `render-qa-2` worker on `Gemini 4 Neon (High)` to confirm `Verdict: PASS`.
4. **Fast, Zero-Waste Re-Renders (`v2`/`v3`) & Content-Addressed TTS Cache**:
   - Never overwrite a previous delivery (name iterations `...-v2.mp4`, `...-v3.mp4` with separate `--work-dir render_build_v2`).
   - Prefer `--tts-cache-dir auto` (resolves to shared `<series_dir>/.tts_cache/`) or `--tts-cache-dir <dir>` to cache TTS audio + `.json` duration metadata by `sha256(provider|voice|speed|pitch|normalized_text)`. On `v2`/`v3` partial copy edits, unchanged lines hit the cache instantaneously with zero manual path discovery (and zero `zsh: no matches found` glob failures). Legacy `--reuse-tts-script <prev_script.json> --reuse-tts-dir <prev_work>/tts_audio` remains supported for backward compatibility.
   - Inspect `render_manifest.json -> telemetry` (`tts_cache_hits`, `tts_cache_misses`, `actual_cps_mean`, `actual_cps_p10`, `ost_ratio_predicted`, `ost_ratio_actual`, `freeze_frame_ids`) and the stderr `[RENDER-SUMMARY]` line after each render to monitor voice speed drift and confirm `freeze_frame_ids == []`.
   - For **subtitle-only or style-only fixes** (font, size, margin) where clips and audio are unchanged, re-burn `narration.ass` directly onto `render_build/merged_raw.mp4` with `-c:a copy` and hardware encoding (~1 min for a 15-min video).

---

## 5. Swarm Stability, Lightweight Sharding & Multi-Round QA Playbook

Distilled from complex multi-timeline episode production (flashbacks + dense cross-cuts + 120+ clips + user-annotated screenshot enrichment):

1. **Multimodal Worker Stalls on Large PNGs + Full Subtitles**:
   - **Symptom**: A single visual worker hangs or times out when asked to read 20–40 raw 2–3 MB PNGs alongside a 3,000-line `combined_subtitles.txt`.
   - **Fix**: `extract-sheets` and `verify-frames` default to compact FFmpeg `--format jpg` (`--rows 6` on `verify-frames`, cutting ~42 PNGs down to ~21 JPEGs). Partition verification across **2–3 parallel shards** (`vf-check-1..3`), giving each worker **`≤ 6–8` compact JPEGs** and its clip JSON slice only—**never** attach full multi-thousand-line subtitles to visual workers.
2. **Plugin `.venv` Pure-FFmpeg Boundary (No `PIL`/`Pillow`)**:
   - **Symptom**: Ad-hoc image-packing scripts executed with `<PLUGIN_DIR>/.venv/bin/python` fail with `ModuleNotFoundError: No module named 'PIL'`.
   - **Fix**: The plugin's `pyproject.toml` intentionally keeps zero Pillow dependency and uses pure FFmpeg (`mjpeg -q:v 4`, `xstack`). Always rely on `film-narration extract-sheets --format jpg` and `verify-frames --format jpg` rather than writing Pillow helpers inside plugin workflows.
3. **Worker `PERMISSION_DENIED (403)` & Killed Roster Name Collision**:
   - **Symptom**: A swarm worker fails at launch with `PERMISSION_DENIED (403)` on a specific model tier, or `swarm(action="add")` errors with `the swarm already has a member named "<name>"` after killing a previous worker.
   - **Fix**: Switch immediately along the cost-safe Gemini 4 fallback chain in `model-routing.md` (e.g., `Gemini 4 Neon (High)` -> `Gemini 4 Neon (Medium)` -> `Gemini 4 Hydrogen (High)` -> `Gemini 4 Hydrogen (Medium)`) and inform the user. If firing 6 parallel `Gemini 4 Neon` visual shards triggers `429` rate limits, reduce visual batch concurrency to `3–4` workers (or temporarily route standard `Gemini 4 Neon (Medium)` shards to `Gemini 4 Hydrogen (High)` while keeping `Gemini 4 Neon (High)` on high-difficulty Stage 4B/4C shards). Never reuse a killed worker's exact name—always append a version or shard suffix (`frame-checker-2`, `copywriter-v2`, `vc-shard-1..3`).
4. **Long-Episode `script-matcher` `EOF` Deadlock & 4-Shard Sandbox Protocol**:
   - **Symptom**: On 3,000+ char scripts (`150+` clips), a single `script-matcher` stalls, OR when `WORK_DIR` is outside the workspace, a sandboxed worker generates a 900-line JSON in `/tmp`, reads the entire JSON back via `read_file`, and tries to re-emit it via `write_file`, triggering repeated upstream `streamGenerateContent: EOF` loops.
   - **Fix**:
     1. Run `stage1-prep` (or `detect-scenes --compact`) for shot-boundary anchors and run `film-narration split-episode --subtitles ... --copy ... --scene-cuts ... --output-dir <work_dir>` (auto-defaults to **4 shards** `sm-part-1..4` when copy `> 3,000` chars, or 2 shards otherwise; each shard gets its own `scene_cuts_part{k}.txt`).
     2. **Never read back >300-line JSON to re-emit via `write_file`**: when `WORK_DIR` is outside the workspace, let each `sm-part-k` write & self-check `script_part{k}.json` inside `/tmp/narratoai_<run_id>/`, report the absolute path on the board, and have the Coordinator run one `BypassSandbox: true` `merge-scripts --inputs /tmp/.../script_part1.json ... --output <work_dir>/script_raw.json --subtitles ... --videos ... --narration-copy ... --exclude-ranges ... --validated-output <work_dir>/script_validated.json`.
5. **Zero-Image Coordinator, `< 90k` Context Budget & One-Round Stage 4C Convergence**:
   - **Symptom**: Reading contact sheets, plugin source code, large external case compilations, or full `vf_part_*.md` in Coordinator bloats context past 300k tokens (slowing every turn from 12s to 40–59s and causing 5-minute timeouts); coarse `1.5s` recheck windows miss 1.5s close-ups; missing locked neighbors cause patch overlaps; `vf-recheck-final` reading 1,800-line full scripts takes 144s instead of 20s; double-quoted `zsh` `python -c "..."` with Markdown backticks corrupts reports.
   - **Fix**:
     1. **Never** call `read_file` on images, plugin `.py` source, 600+ line docs, full `plot_analysis.md`, full `narration_copy.txt`, or full `vf_part_*.md` in Coordinator; pass `--compact` on verbose CLI calls; enforce the **Two-Phase `swarm_wait` Iron Rule** (never mix `read_board`/`swarm(kill)`/`swarm(add)` with `swarm_wait`, never mix `read_board` with `apply-patches`/`merge-scripts`, and never call `swarm_wait` with 0 active workers) and **Strict 2-Turn Worker Barrier** (Turn A: `post_message("[shard-done] ...")` ALONE; Turn B: `read_board(since=<batch_start_seq>, limit=100)` counting `[shard-done]` OR `[blocker]` across `1..K`); retire passive `monitor-*` workers in favor of Coordinator fixed wave deadline (`batch_spawn_ts + 300s`) + `schedule(DurationSeconds=240, TimerCondition="any")` (`re-arm = max(30, deadline - now)`, max 1 re-arm) + disk-first `patch_*.json` harvest; never toggle Plan Mode once execution starts; default to a fresh Phase B session via `<work_dir>/phase_b_handoff.md` (`run-state save`) at Checkpoint 2 whenever expected clips `> 120` or context `> 80k` (keeping peak `< 90k` and Phase B `< 18` turns).
     2. Run `film-narration assemble-vf-report --parts vf_part_*.md --script script_validated.json --output visual_verification.md` (zero shell backtick hazards; never use double-quoted `python -c "..."` with backticks—if ad-hoc Python is ever needed, use single-quoted heredoc `python3 - <<'PY'`).
     3. Run `film-narration plan-recheck --script ... --vf-report visual_verification.md --videos <v1> [v2 ...] --scene-cuts ... --subtitles ... --exclude-ranges ... --output-dir recheck_sheets --extract --compact` to auto-cluster mismatches with adaptive **`0.5s`/`0.75s`/`1.5s`** intervals, locked neighbors, exact `free_gaps`, and balanced `recheck_shard_1..N.json`.
     4. Dispatch parallel `vf-fix-1..N` using each shard's `recommended_model` from `plan-recheck` (`>= 80%` on `Gemini 4 Neon (Medium)`; escalating to `Gemini 4 Neon (High)` ONLY on prior-`Medium` Round 2+ failures or `len(clip_ids) >= 5` + `footage_deficit_sec > 0`) reading only their `recheck_shard_k.json` + JPEGs to output `patch_1..N.json` (proactively splitting dual-beat short close-ups on Round 1 via `replace_with` and self-checking via `_worker_tools.py check-patch`).
     5. Run `film-narration apply-patches ... --exclude-ranges ... --verify-output-dir verify_sheets_recheck --compact` (automatically emits lightweight `verify_sheets_recheck/recheck_slice.json` containing only modified clips + sheet paths AND `verify_sheets_recheck/id_remap.json`), dispatch a fresh `vf-recheck-final` (~20s) reading only `recheck_slice.json` + those JPEGs, and finalize with `assemble-vf-report --id-map <work_dir>/verify_sheets_recheck/id_remap.json --recheck vf_recheck_final.md`.
6. **Copy, Role-Dictionary & First-Hand-Only QA Checklist Before Checkpoint 2**:
   - **Deterministic `audit-copy`**: Always run `film-narration audit-copy --copy <narration_copy.txt> --subtitles <combined_subtitles.txt> --target-chars <N> --forbid ... --require ... --terms ...` before Checkpoint 2; give `copywriter` a `±7%` tolerance band and max 1 localized `edit_file` pass to avoid 6-round full-file rewrite loops.
   - **Role dictionary on ALL visual workers**: Attach lightweight `_演员角色对照.csv` to every Stage 1 visual worker (including intro/outro boundary checkers) so character names are never misspelled.
   - **Anti-spoiler & real-case compliance**: Never import future-episode plots into current narration; if the user supplies local authoritative real-world case compilations, enforce the 3 compliance redlines (separate fiction from reality, official public pseudonyms/outcomes only with zero actionable details, anchor to statutes/public hotlines).
   - **Manual-note cross-check & timeline math**: When manual notes conflict with on-screen subtitle years/durations, subtitles win; avoid `"镜头正对着..."` fourth-wall wording; avoid verbatim-quoting an `OST=1` line right before the `OST=1` clip.

---

## 6. `v1 → v2` Remake Pre-Flight Checklist

Whenever re-running or remaking an episode from existing Stage 1/2 assets (skipping `stage1-prep`), verify these 4 gates before spawning Stage 2.5–5 workers:

1. **Refresh `<work_dir>/_worker_tools.py` version**:
   - Old work directories may contain an outdated `_worker_tools.py` missing newer subcommands (`lint-packaging`, `split-episode --packaging`, dual-CPS `check-shard`). `stage1-prep`, `run-state save`, and `split-episode` automatically version-sync `_worker_tools.py` against `WORKER_TOOLS_VERSION`; if starting mid-pipeline, run `python3 <work_dir>/_worker_tools.py --version` or refresh from `worker_tools_template.py`.
2. **Subtitle offset / FPS-drift / mid-cut pre-gate (`SUBTITLE_OFFSET_UNAPPLIED`)**:
   - Never let Stage 4A workers mentally subtract a known `+5.5s` offset or ignore a `1.001x` (`24→23.976 fps`) linear drift. Before Stage 4A, `split-episode` checks `calibration_report.json` / `stage1_prep_manifest.json`; if unapplied `|offset| > 0.5s`, unapplied `|scale - 1.0| > 0.0004`, or `has_mid_cut: true` is found, re-run with `--apply-offset <sec>` and/or `--apply-scale <float>` (or run `calibrate-subtitles --dir <media_dir> --auto --verify` upstream) to generate calibrated subtitles automatically.
3. **Pass `--packaging <work_dir>/packaging.md` to `split-episode`**:
   - Auto-generates `<work_dir>/shards/hook_brief.md` with the selected title, cover/hook timestamps, opening-15s directives, and `keep_secret` redlines, and attaches it directly to `sm-part-1` so Coordinator does not waste context manually stitching hook windows from 5 files.
4. **Opt-in subtitle mask policy & `series_profile.json` protection**:
   - Always pass `--series-profile <drama>_series_profile.json` and `--tts-cache-dir auto` to `render`. **By default, original video subtitles are NEVER covered/masked**: `--subtitle-mask` is **OFF by default**, even when `visual_verification.md` / `visual_notes.md` reports `Hardcoded Subtitles: yes` or `series_profile.json` exists. Only pass `--subtitle-mask` when the user explicitly requests masking original subtitles (and when enabled, `OST=1` still skips masking by default unless `--subtitle-mask-all` is also explicitly requested; use `--no-subtitle-mask-all` to clear). `series_profile.json` uses tri-state boolean merging so omitted flags never silently overwrite explicit settings.

---

## 7. Stage 4C Cross-Act Cold-Hook Targeted Extraction SOP

Opening cold-hook clips (`_id=1..5`) frequently preview scenes from mid- or late-episode acts. When a Hook clip fails Stage 4B visual verification because it points to the wrong act/location:

1. **Do NOT blindly expand `±15s` around the wrong timestamp**:
   - Expanding around a wrong-act timestamp (e.g. hospital `00:07:24 ± 15s` when the narration describes a beach scene at `00:19:35`) wastes an entire Stage 4C round and forces a costly Round 2.
2. **Anchor the real plot window first**:
   - Look up the target scene's true timestamp in `plot_analysis.md`, `shards/hook_brief.md`, or `combined_subtitles.txt`. Note that `plan-recheck` automatically emits `hook_window_warning` when an early clip (`_id <= 5` or `hook_clip: true`) is scheduled for recheck without a custom window.
3. **Pass `--custom-window <id>:<start>-<end>` to `plan-recheck`**:
   - Example: `film-narration plan-recheck ... --custom-window 3:00:19:20-00:19:50 --extract --compact`.
   - `plan-recheck` uses LPT bin packing (`max_workers=6`, spread `<= 2` sheets) and shrinks `pad <= 10s` whenever `interval <= 1.0`, converging Stage 4C in a single round.

---

## 8. 16 Production Failure Patterns & Standard Fixes (E01–E16)

| ID | Failure Pattern | Root Cause | Standard Fix (SOP) |
| :--- | :--- | :--- | :--- |
| **E01** | `film-narration` fails with `Operation not permitted` in macOS sandbox | `.venv` lives outside the video workspace; full paths / `;` chains break prefix auto-approval | Run pure-stdlib subcommands via `python3 <work_dir>/_worker_tools.py`; invoke media/network CLI strictly with bare `film-narration <subcmd>` |
| **E02** | `audit-copy --forbid a b c` exits with code 2 | Legacy single-string `--forbid`/`--require` rejected space-separated tokens | Both CLI and `_worker_tools.py` now accept `nargs="+"` with comma/Chinese-comma/space splitting |
| **E03** | `ls <prev_work>/*tts*` fails with `zsh: no matches found` | TTS files live inside `render_<hash>/tts_audio/`, not top-level `<work_dir>` | Use `--tts-cache-dir auto` (content-addressed sha256 cache) or read `render_manifest.json` |
| **E04** | Remake work dir lacks new `_worker_tools.py` subcommands | Stale `_worker_tools.py` left over from earlier plugin version | Auto-synced via `WORKER_TOOLS_VERSION` on `stage1-prep` / `run-state save` / `split-episode` |
| **E05** | Corrupted compound shell commands (`;`, placeholder paths) at high context | Manual shell chaining under high turn count | Never chain `;` commands; invoke single dedicated CLI subcommands |
| **E06** | `packager` reads `_worker_tools.py` source or fails strict `drama_name in title` | Unnormalized episode suffix in `drama_name` and missing inline linter rules | `packaging_linter.py` normalizes core drama name; prompt template inlines linter rules and forbids reading `_worker_tools.py` |
| **E07** | `copywriter` first draft overshoots target chars by +40%–50% | Total char target without per-paragraph budget anchors | Enforce `0.95×T` draft budget with per-section caps (`<= 300` chars/section) in `prompt-templates.md` |
| **E08** | Uncalibrated `+5.5s` subtitle offset causes LLM mental math & ~10% visual mismatch | Remake skipped Stage 1 without verifying offset application | `split-episode` enforces `SUBTITLE_OFFSET_UNAPPLIED` gate; pass `--apply-offset <sec>` |
| **E09** | `sm-part-k` rewrites entire 71-clip JSON just to bump OST by 4.7% | Misinterpreting global 30% target as a rigid per-shard rule | Per-shard OST tolerance band is `24%–36%` (`ost_status: OK`); only localized `edit_file` allowed |
| **E10** | 38 Stage 4B sheets split into 7 shards, forcing a 1-worker Batch 2 (+58s) | Fixed `ceil(N / 6)` ignored `max_workers=6` soft cap | `slice-verify` elastic packing (`--max-workers 6 --soft-max-sheets 8`) packs `<= 48` sheets into 1 batch |
| **E11** | Stage 4C `vf-fix` bins skew to `[8,8,8,8,13,15]` (+68s straggler) | Repeatedly merging smallest two bins created oversized tail bins | `plan-recheck` uses LPT packing (spread `<= 2` sheets) and caps `pad <= 10s` for `interval <= 1.0` |
| **E12** | Stage 4C Round 2 triggered by wrong-act Hook search & cameo credit cards | Blind `±15s` expansion on Hook clips; unflagged cameo credit subtitles | Use `--custom-window` + `shards/hook_brief.md`; `split-episode` & `validate-script` flag `CAMEO_CREDIT_OVERLAP` |
| **E13** | Slow-tail TTS sentence triggers `tpad` freeze-frame; 54–73 `heavy_trim` inflates OST +5% | Single mean CPS (`5.52`) missed `p10` slow tail (`4.79–5.00`) | Dual-CPS validation (`p10_safe_cps > 1.50x` Error, `OVERLONG_SOURCE_TRIM` warning, post-trim OST estimate) + `render_manifest.json` telemetry |
| **E14** | Unintended original-subtitle masking or omitted flag clobbering `series_profile.json` | Implicit masking covered original subtitles unasked, or omitted CLI bool defaulted to `false` and overwrote shared profile | `--subtitle-mask` is **opt-in OFF by default** (only pass when user explicitly requests masking; `OST=1` skips mask unless `--subtitle-mask-all` is passed, cleared via `--no-subtitle-mask-all`); `series_profile.json` uses tri-state safe merge |
| **E15** | 30-turn `[plan review due]` & 150k context blowup on parallel worker wakeups | Coordinator mixed `read_board`/`swarm(kill)` with `swarm_wait` or woke on every intermediate `[done]` | Two-Phase `swarm_wait` Iron Rule + Strict 2-Turn Worker Barrier (`[shard-done]` ALONE -> `read_board(limit=100)` -> single `@coordinator [batch-done]`) + fixed wave deadline (`batch_spawn_ts + 300s`) + `schedule(DurationSeconds=240, TimerCondition="any")` (`max 1 re-arm`) + disk-first `patch_*.json` harvest (retiring passive `monitor-*` workers); keep Phase B `< 18` turns and `< 90k` tokens |
| **E16** | Subtitles drift `+2.2s..+2.7s` early by episode end, or UTF-16 `.ass` fails to parse (`0 lines`) on Bilibili/re-encoded series | Fansub `.ass` timed at `24.000 fps` vs platform `23.976 fps` playback (`1.001x` drift invisible in first 10 min), continuous BGM defeats `silencedetect`, or mixed UTF-16 LE encoding | Run `film-narration audit-subtitles --dir <dir> --compact` + `calibrate-subtitles --dir <dir> --auto --verify` (full-episode 300–3000 Hz speech-band FFT, `1.001x` affine calibration, 4-min mid-cut guard, BOM-first UTF-8 normalization & `_sub_backup/`) |

---

## 9. Production Retrospective Playbooks (v2.6–v2.10)

1. **Early `waiting` (`< 90s`) `[blocker]` Fast-Path for Shard Boundary Drift**:
   - **Pattern**: A `sm-part-*` worker detects narrative-vs-timestamp boundary drift during its 30-second sanity check, posts `@coordinator [blocker] ...`, and transitions to `waiting` within `< 90s` of spawn while sibling shards keep working for 2–3 minutes.
   - **Rule**: Do **not** hold the `[blocker]` until the whole batch converges. Whenever any worker enters `waiting` within `< 90s` of spawn, immediately call `read_board` to inspect and resolve `[blocker]` (e.g., adjust `write_range` or re-run `split-episode --cut-points`) without waiting for healthy siblings.
2. **Single-QA (`render-qa` / `vf-recheck-final`) `> 45s` `waiting` Deadlock Recovery**:
   - **Pattern**: A single lightweight QA worker (`render-qa` or `vf-recheck-final`) finishes analyzing its 1–2 contact sheets and writes its answer as plain chat output without calling `post_message`, leaving it silently `waiting` while the Coordinator waits indefinitely.
   - **Rule**: Always arm `schedule(DurationSeconds=60, TimerCondition="any")` before `swarm_wait` on single-worker `vf-recheck-final` / `render-qa` (`360s` on `plot-analyst` / `packager` / `copywriter`) so the Coordinator wakes cleanly if a worker forgets `post_message`. If a single lightweight QA worker stays `waiting` for `> 45s` with no board message, `kill` it and respawn with a new suffix (e.g. `render-qa-2`) and an explicit `post_message(text="@coordinator [done] ...")` instruction.
3. **Short-Window Comma-Split (`replace_with`) Rule When Physical Shot `< min_duration_sec`**:
   - **Pattern**: A mismatched `OST=0` clip's true physical shot lasts only `1.5–2.5s`, which is shorter than `min_duration_sec` (`p10_safe_cps <= 1.50` gate), and shifting `adjustable_neighbors` cannot free enough slack in 1 round.
   - **Rule**: Split the `OST=0` item cleanly at a comma or clause punctuation boundary via `replace_with` into 2 consecutive clips whose concatenated `narration` is character-for-character identical to the original, assigning each sub-clip to its matching shot so Stage 4C converges in 1 pass.
4. **Opt-In Original-Subtitle Masking Policy (Default OFF) + Bilingual 4K `--subtitle-mask-height 0.18`**:
   - **Pattern**: Across a multi-episode series, one master may carry tall 4K bilingual burned-in subtitles while another episode is clean or single-line, and auto-enabling a blur mask without user consent degrades original dialogue presentation.
   - **Rule**: **Default configurations and conventions NEVER cover original video subtitles** — `--subtitle-mask` stays **OFF by default**, even when `visual_notes.md` / `visual_verification.md` detects `Hardcoded Subtitles: yes` or `series_profile.json` exists. Only pass `--subtitle-mask` when the user **explicitly requests** masking original subtitles. When the user explicitly requests masking on 4K (`2160p`) or tall bilingual burned-in subtitles, pass `--subtitle-mask-height 0.18` (or explicit pixel height, and tune `--subtitle-mask-y` / `--subtitle-mask-blur` as needed). Even when `--subtitle-mask` is enabled, `OST=1` clips still skip masking by default so original dialogue remains readable unless `--subtitle-mask-all` is also explicitly requested (use `--no-subtitle-mask-all` to clear).
5. **Long Stylized Outro / Post-Credit Cue Gap Handling (`outro_gap_detected`)**:
   - **Pattern**: Episodes with an extended silent epilogue, stylized closing montage, or post-credit cue gap before ending credits trigger `outro_gap_detected` warnings during subtitle/prep analysis.
   - **Rule**: Cross-check `vc-boundary` contact sheets and `scene_cuts.txt` before locking `--exclude-ranges` so genuine post-dialogue story scenes remain available for closing narration clips while stylized end-credits/teasers are strictly excluded.
6. **Prompt Cache TTL (~3–5 min), Two-Phase `swarm_wait`, Fixed Wave Deadline Watchdog & 30-Turn `[plan review due]` Avoidance**:
   - **Pattern**: Toggling Plan Mode mid-run, mixing `read_board`/`swarm(kill)`/`swarm(add)` with `swarm_wait`, using a `300s` timer that overshoots the `~250s` KV-cache TTL, or letting Phase B drift past 30 turns triggers `[plan review due]` and 3–5 min prompt-cache cold-recomputes.
   - **Rule**: Keep Plan Mode unchanged once execution starts; enforce the **Two-Phase `swarm_wait` Iron Rule** (with 0-worker guard) and **Strict 2-Turn Worker Barrier**; retire passive `monitor-*` workers in favor of Coordinator fixed wave deadline (`batch_spawn_ts + 300s`) + `schedule(DurationSeconds=240, TimerCondition="any")` (`re-arm = max(30, deadline - now)`, max 1 re-arm) + **disk-first `patch_*.json` harvest** (`check-patch`, accept valid patches, kill silent finishers; unconditionally `kill` + retry downgraded on `Gemini 4 Neon (Medium)` at `300s` deadline); keep Phase B `< 18` Coordinator turns and peak context `< 90k` (ideally `< 85k`), and default to a fresh Phase B session via `<work_dir>/phase_b_handoff.md` (`run-state save`) at Checkpoint 2 whenever expected clips `> 120` or context `> 80k`.
