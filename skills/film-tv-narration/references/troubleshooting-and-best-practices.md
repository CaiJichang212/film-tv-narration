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
3. **Mandatory Post-Render Gate (`sync_audit` + Visual Smoke Check)**:
   - Inspect `sync_audit` in `render` / `export-jianying` JSON output:
     - `sync_audit.passed` must be `true` (`av_delta_seconds <= 0.25` and `ost0_tail_gap_over_500ms_count == 0`).
     - `ost0_max_tail_gap_ms` should be near `0` (typically `< 100 ms`).
   - Run `extract-sheets --video <final.mp4> --timestamps <t1,t2,...> --subtitles <work_dir>/render_build/narration.srt --output-dir <work_dir>/verify_render` covering representative `OST=0` and `OST=1` timestamps and inspect via `read_file` to verify CJK glyph rendering, framing/black bars, and subtitle-to-scene alignment.
4. **Fast, Zero-Waste Re-Renders (`v2`/`v3`)**:
   - Never overwrite a previous delivery (name iterations `...-v2.mp4`, `...-v3.mp4` with separate `--work-dir render_build_v2`).
   - Pass `--reuse-tts-script <prev_script.json> --reuse-tts-dir <prev_work>/tts_audio` to reuse unchanged TTS audio files with zero extra API calls.
   - For **subtitle-only or style-only fixes** (font, size, margin) where clips and audio are unchanged, re-burn `narration.ass` directly onto `render_build/merged_raw.mp4` with `-c:a copy` and hardware encoding (~1 min for a 15-min video).
