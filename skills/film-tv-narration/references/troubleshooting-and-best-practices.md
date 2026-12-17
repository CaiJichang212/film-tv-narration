# Troubleshooting & Non-Obvious Production Craft

## 1. macOS Sandbox Tiering & Environment Traps
- **Tier-1 Zero-Approval Pure-Stdlib Runtime (`python3 <work_dir>/.narratoai/wt.pyz <subcmd>`)**: Runs inside the macOS sandbox with zero approval prompts. Supported 16 subcommands:
  `audit-copy`, `lint-packaging`, `check-shard`, `validate-script`, `merge-scripts`, `query-cuts`, `slice-ids`, `check-patch`, `inspect-clips`, `run-state`, `series-profile`, `split-episode`, `slice-verify`, `assemble-vf-report`, `assemble-visual-notes`, `voice-config-show`.
- **Tier-2 Media / Network / `.venv` Commands (bare `film-narration <subcmd>`)**: `probe`, `extract-frames`, `extract-sheets`, `verify-frames`, `prepare-subtitles`, `detect-srt-offset`, `audit-subtitles`, `calibrate-subtitles`, `transcribe`, `detect-scenes`, `compress-images`, `stage1-prep`, `emit-worker-tools`, `batch-recheck-sheets`, `plan-recheck`, `apply-patches`, `voice-config`, `test-tts`, `render`, `export-jianying`, `stage5-qa`. Never chain with `;`/`&&` or full paths; once any Tier-2 call hits `Operation not permitted`, pass `BypassSandbox: true` directly on subsequent Tier-2 calls.
- **`uv run` macOS Sandbox Panic (`exit 101`)**: `uv run` panics in `system-configuration/dynamic_store.rs` inside the macOS sandbox. Always invoke `film-narration` (which probes `.venv/bin/python` directly) or `./bin/pytest` instead of `uv run`.
- **Hardware Encoding & Network**: Inside the sandbox, `h264_videotoolbox` returns exit `187` and falls back to CPU `libx264`; running `render` with `BypassSandbox: true` unlocks 10–15× VideoToolbox acceleration and cloud TTS/ASR network access.
- **CJK Filenames & Zero-Pillow `.venv`**: Prefix `ls` on CJK directories with `LC_ALL=en_US.UTF-8` to avoid `?` placeholders. The plugin `.venv` intentionally omits `PIL`/`Pillow` (pure FFmpeg `mjpeg` / `xstack`); never write ad-hoc Pillow scripts.

## 2. Fonts, Framing & Subtitle Sync Traps
- **Never Use `PingFang SC` with FFmpeg `libass` on macOS**: All Chinese subtitles silently render as tofu boxes (`□□□`) with zero FFmpeg errors. Default font is `Hiragino Sans GB` with explicit ASS `PlayResX`/`PlayResY` and proportional `--font-size 0`.
- **Ultrawide (`2.37:1`) / `576p` TV Dramas**: Combining `--quality 720p`/`1080p` with `--no-upscale` on `864×364` masters produces 4-sided black bars. Use `--aspect 16:9 --quality 576p --video-y 64` (without `--no-upscale`) to fill `1024×432` full width with an `80 px` bottom subtitle strip.
- **25fps Platform Re-Encodes & Censored Masters**: Streaming `23.976 fps` masters re-encoded to `25 fps` paired with `24.000 fps` fansub `.ass` files drift `1.001x` (`+2.2s..+2.7s` by episode end). Run `audit-subtitles` + `calibrate-subtitles --auto --verify` (`--piecewise-on-cut` if `has_mid_cut: true`); for censored 25fps masters, run `transcribe --backend mlx --align-ass <sub.ass> --align-output <aligned.srt>`.

## 3. Stage 4C Cross-Act Cold-Hook Extraction Craft
Opening cold-hook clips (`_id=1..5`) often preview mid/late-episode scenes. When a Hook clip fails Stage 4B because it points to the wrong act:
1. Do **not** blindly expand `±15s` around the wrong-act timestamp (wastes a full Stage 4C round).
2. Anchor the real plot timestamp from `plot_analysis.md`, `shards/hook_brief.md`, or `combined_subtitles.txt`.
3. Pass `--custom-window <id>:<start>-<end>` directly to `film-narration plan-recheck ... --extract` (e.g. `--custom-window 3:00:19:20-00:19:50`).

## 4. Fast Subtitle Re-Burn & Acoustic Debug
- **Subtitle/Style-Only Re-Burn**: If clips and audio are unchanged and `--two-pass` preserved `render_build/merged_raw.mp4`, re-burn `narration.ass` with `-c:a copy` instead of re-rendering all clips.
- **Pause-Snapping Waveform Debug**: Inspect TTS pauses directly via:
  ```bash
  ffmpeg -i <work_dir>/render_build/tts_audio/tts_0002.mp3 -af silencedetect=noise=-35dB:d=0.12 -f null -
  ```
- **Killed Roster Names**: Killed swarm worker names remain reserved in the session; always append a version suffix (`render-qa-2`, `vf-fix-1-r2`) on respawn.

## 5. Coordinator Budget, Watchdog Timings & CLI Defaults
- **Context & Turn Hygiene**: Keep Coordinator peak context `< 90k`, Phase B `< 18` turns, and never toggle Plan Mode mid-run (preserves prompt cache). Default to a fresh Phase B session via `phase_b_handoff.md` when expected clips `> 120` or context `> 80k`.
- **Watchdog Timings**:
  - *Parallel wave (`≤ 6` workers)*: Record `deadline = batch_spawn_ts + 300s`, arm `schedule(DurationSeconds=240, TimerCondition="any")` before `swarm_wait`. On wake, `read_board` + disk-first harvest (`ls <W>/patch_*.json` + `wt.pyz check-patch`); re-arm at most once (`max(30, deadline - now)`). At `300s`, `kill` stragglers without valid output and retry on `Gemini 4 Neon (Medium)` with a narrower/custom window.
  - *Single-worker & blockers*: Arm `schedule(DurationSeconds=360, TimerCondition="any")` for `plot-analyst`/`packager`/`copywriter` and `60s` for `vf-recheck-final`/`render-qa` (`waiting > 45s` → `kill` + respawn). On `[blocker]` or `waiting < 90s`, `read_board` immediately.
- **CLI Output & Validation Defaults**: CLI JSON defaults to `--compact` (pass `--verbose` for full output). `render` and `export-jianying` validate scripts by default (`--skip-validate` to bypass; `--dry-run` reports without blocking).
