---
name: film-tv-narration
description: >-
  Standalone end-to-end Film & TV Narration (影视解说) workflow with pure FFmpeg media
  pipelines, fixed Gemini 4 swarm routing, native search_web, and 12 pluggable TTS engines.
  Use when: creating, analyzing, packaging, scripting, visually verifying, or rendering a
  Film/TV narration video (影视解说) or Jianying draft from local video/subtitle files, or resuming
  a phase_b_handoff.md / stage5_handoff.md session.
  Do NOT use when: writing a film-deep-explainer analytical essay, running standalone FFmpeg
  transcoding/clipping, or doing standalone ASR/TTS conversion unrelated to narration.
---

# Film & TV Narration (影视解说) — v3.0 Workflow

## Stage 0–6 Decision Tree (MUST Happy Path)

| Stage | Primary CLI (`wt.pyz` Tier-1 / `film-narration` Tier-2) | Worker (`_workers/<role>.md`) | Hard Gate | Checkpoint |
| :--- | :--- | :--- | :--- | :--- |
| **0. Preflight** | `film-narration voice-config-show`, `series-profile show` | *(Coordinator)* | `pwd` matches `drama_name` | Confirm params |
| **1. Prep** | `film-narration stage1-prep --auto-align-srt` | `visual-checker.md` (4–5) | `wt.pyz assemble-visual-notes` | — |
| **2. Plot** | Native `search_web` *(skip if First-Hand-Only)* | `plot-analyst.md` | Lore Sync `§6` → `web_context.txt` | — |
| **2.5 Pack** | `film-narration extract-frames` (Top 3 covers) | `packager.md` | `wt.pyz lint-packaging` passed | **CP1**: Plot+Pack |
| **3. Copy** | `wt.pyz audit-copy --packaging`, `wt.pyz run-state save` | `copywriter.md` | `audit-copy` passed + hook ≥ 70 | **CP2**: Copy+Split |
| **4A. Match** | `wt.pyz split-episode` → `film-narration merge-scripts --verify-output-dir --slice-output-dir` | `script-matcher.md` (2/4) | `valid: true` (`script-repairer.md` if false) | — |
| **4B. VF QA** | `wt.pyz assemble-vf-report` | `visual-checker.md` (≤ 6) | `mismatched_count == 0` (else 4C) | **CP3**: Script+VF |
| **5. Render** | `film-narration render --qa-output-dir` | `render-qa.md` (fresh) | `sync_audit.passed` & `Verdict: PASS` | Deliver+Bundle |

### IF-APPLICABLE Branches
- **Multi-ep / 25fps Bilibili / censored masters**: `film-narration audit-subtitles --dir <dir>` → `calibrate-subtitles --dir <dir> --auto --verify` (`--piecewise-on-cut` if `has_mid_cut`); for missing subs or censored 25fps `.ass`, run `film-narration transcribe --backend mlx --align-ass <sub.ass> --align-output <out.srt>`.
- **Ultrawide `2.37:1` / `576p` drama**: `--aspect 16:9 --quality 576p --video-y 64` (never `--no-upscale` at 720p/1080p).
- **Annotated screenshots (`v2`)**: `film-narration compress-images` → parallel `visual-checker.md` shards → `copywriter-v2`.
- **Stage 4C Mismatch Loop (`mismatched_count > 0`)**: `plan-recheck --extract` → `vf-fix.md` (≤ 6) → `apply-patches --verify-output-dir` → fresh `vf-recheck-final` → `assemble-vf-report`.
- **Standalone QA / Stage 6 Jianying**: `film-narration stage5-qa --video <mp4> --output-dir <dir>` / `film-narration export-jianying --from-manifest <render_manifest.json>`.

### Core Invariants
- **Zero-Image Coordinator & `< 90k` Budget**: Never `read_file` images, plugin `.py` source, 600+ line docs, full `plot_analysis.md`, `narration_copy.txt`, `vf_part_*.md`, or `patch_*.json` in Coordinator. Keep Phase B `< 18` turns; never toggle Plan Mode mid-run.
- **macOS Sandbox Tiering**: Run pure-stdlib tools via `python3 <W>/.narratoai/wt.pyz <subcmd>` (Tier-1, zero approval). Invoke media/network tools strictly as bare `film-narration <subcmd>` (Tier-2, never full paths or `;`/`&&`); after `Operation not permitted`, pass `BypassSandbox: true` on subsequent Tier-2 calls ([references/troubleshooting-and-best-practices.md](./references/troubleshooting-and-best-practices.md)).
- **Fixed Gemini 4 Swarm Routing**: Call `swarm(action="models", all=true)` and `swarm(action="title", title="Film TV Narration: <drama_name>")` once; pin every worker per [references/model-routing.md](./references/model-routing.md) (`workspace="inherit"`, Claude & `Gemini 4 Carbon` excluded).

---

## Coordinator Watchdog, Two-Phase `swarm_wait` & Worker Briefs

- **Worker Briefs (≤ 150 words)**: `stage1-prep` stages `<W>/.narratoai/wt.pyz` & `<W>/_workers/{_worker_base.md,<role>.md}`. Start every brief with: `Read <W>/_workers/_worker_base.md and <W>/_workers/<role>.md before anything else.` Never pass `~/.gemini/config/plugins/` symlinks.
- **Two-Phase `swarm_wait` & 0-Worker Guard**: Never mix `read_board`/`swarm(kill)`/`swarm(add)` with `swarm_wait`, or `read_board` with `apply-patches`/`merge-scripts`. Turn 1: `read_board` + `swarm(kill)`; Turn 2: CLI / spawn; Turn 3: `schedule` + `swarm_wait(since=<last_seen_seq>)` alone. Never call `swarm_wait` with 0 active workers.
- **Parallel Wave Deadline (≤ 6 workers)**: Inject `<batch_id>`, `K`, `<batch_start_seq>`, record `deadline = batch_spawn_ts + 300s`, arm `schedule(DurationSeconds=240, TimerCondition="any")` before `swarm_wait`. On wake: `read_board` + **disk-first harvest** (`ls <W>/patch_*.json` + `wt.pyz check-patch`). Re-arm once (`max(30, deadline - now)`); at `300s`, `kill` stragglers without valid output and retry on `Gemini 4 Neon (Medium)` with a narrower/custom window.
- **Single-Worker & Blocker Watchdog**: Arm `schedule(DurationSeconds=360, TimerCondition="any")` for `plot-analyst`/`packager`/`copywriter` and `60s` for `vf-recheck-final`/`render-qa` (`waiting > 45s` → `kill` + respawn). On `[blocker]` or `waiting < 90s`, `read_board` immediately.

---

## Stage Execution (`W=<work_dir>`, `WT="python3 <W>/.narratoai/wt.pyz"`)

### Stage 0: Preflight, Parameters & Voice
1. **Preflight Guard**: Verify `pwd` / Active Workspaces matches `drama_name` and media folder; if mismatched, stop and ask the user to add it. Never scan sibling plugins (`film-deep-explainer`). Prefix CJK `ls` with `LC_ALL=en_US.UTF-8`.
2. Confirm videos, optional subs, `drama_name`, `drama_genre`, `narration_language` (`简体中文（中国）`), `target_platform` (`bilibili`), `narration_word_count` (`100–5000`, default `500`), `original_sound_ratio` (`0–90`, default `30`), aspect/quality, and First-Hand-Only mode.
3. Run `film-narration series-profile show --path <profile.json>` and `film-narration voice-config-show` ([references/voice-config.md](./references/voice-config.md)). Store outputs in `<output_dir>/work_<ts>/`.

### Stage 1: Subtitle Calibration & Visual Baseline
1. *(IF multi-ep / re-encode)* `film-narration audit-subtitles --dir <dir>` → `calibrate-subtitles --dir <dir> --auto --verify [--piecewise-on-cut]`.
2. *(IF missing subs / censored 25fps)* `film-narration transcribe --videos <v...> --backend <mimo|local|firered|mlx> [--align-ass <sub.ass> --align-output <out.srt>] --output-dir <W>/subtitles` (`srt-helper.md` if cleanup needed).
3. One-shot parallel prep (sync, probe, cuts, sheets, `broll_catalog.json`, `.narratoai/wt.pyz`, `_workers/*.md`): `film-narration stage1-prep --videos <v...> [--raw-subtitles <s...> | --subtitles <W>/combined_subtitles.txt] [--auto-align-srt] --output-dir <W> [--annotate-dir <dir>] [--actors-dir <dir> --shared-actors-cache <cache>]`.
4. Dispatch 4–5 `visual-checker.md` workers (`vc-boundary`, `vc-overview-1..2`, `vc-annotate-1..2`; ≤ 6–8 JPEGs each, no full subs, attach actor CSV) → `<WT> assemble-visual-notes`.

### Stage 2 & 2.5: Plot & Packaging First → Checkpoint 1
1. *(Non-First-Hand-Only)* Native `search_web` → `<W>/web_context.txt`. Dispatch `plot-analyst.md` → `<W>/plot_analysis.md`. **Lore Sync**: write `§6` factual conflicts back to `<W>/web_context.txt`.
2. *(Skip only if opted out)* Optional 1 `search_web` query → `<W>/packaging_refs.txt`. Dispatch `packager.md` (+ [references/packaging-methodology.md](./references/packaging-methodology.md)) → `<W>/packaging.md` (`wt.pyz lint-packaging`). Extract Top 3 covers: `film-narration extract-frames --video <v1> --timestamps "<ts1>,<ts2>,<ts3>" --output-dir <W>/cover_candidates`.
3. **Checkpoint 1**: Present `plot_analysis.md` summary + Top 3 title/cover pairs & `cover_candidates/`. Record choice under `## Selected Packaging` in `<W>/packaging.md`.

### Stage 3: Copywriting → Checkpoint 2 & Default Phase B Split
1. Dispatch `copywriter.md` (`±7%` tolerance, max 1 localized `edit_file` + fresh `wt.pyz audit-copy`) → `<W>/narration_copy.txt`. If unaudited on final copy, run `<WT> audit-copy --copy <W>/narration_copy.txt --subtitles <W>/combined_subtitles.txt --packaging <W>/packaging.md --target-chars <N>`.
2. **Checkpoint 2**: Present `narration_copy.txt` link + `audit-copy`/`hook_audit` summary. Save state (emits `phase_b_handoff.md`): `<WT> run-state save --path <W>/run_state.json --phase phase_a_complete --work-dir <W> --videos <v...> --subtitles <W>/combined_subtitles.txt --plot-analysis <W>/plot_analysis.md --packaging <W>/packaging.md --narration-copy <W>/narration_copy.txt --visual-notes <W>/visual_notes.md --scene-cuts <W>/scene_cuts.txt --exclude-ranges "<ranges>"`. Default to a fresh Phase B session via `phase_b_handoff.md` when expected clips `> 120` or context `> 80k`.

### Stage 4: Matching, Validation & Visual QA → Checkpoint 3
1. **Stage 4A**: `<WT> split-episode --subtitles <W>/combined_subtitles.txt --copy <W>/narration_copy.txt --plot-analysis <W>/plot_analysis.md --packaging <W>/packaging.md --scene-cuts <W>/scene_cuts.txt --output-dir <W>` (obeys `SUBTITLE_OFFSET_UNAPPLIED`; `--apply-offset`/`--apply-scale` if blocked; 4 shards if `>3000` chars else 2). Dispatch `sm-part-1..N` (`script-matcher.md`; pre-allocate hook windows if `opening_hook_hint`). Compound merge+validate+verify+slice:
   `film-narration merge-scripts --inputs <part...> --output <W>/script_raw.json --subtitles <W>/combined_subtitles.txt --videos <v...> --narration-copy <W>/narration_copy.txt --exclude-ranges "<ranges>" --validated-output <W>/script_validated.json --verify-output-dir <W>/verify_sheets --slice-output-dir <W> --max-sheets-per-shard 6`
   *(Short single-pass: `script-matcher` → `validate-script` → `verify-frames` + `slice-verify`.)* If `valid: false`, dispatch `script-repairer.md` until `valid: true`.
2. **Stage 4B**: Dispatch `vf-check-1..K` (`visual-checker.md`) per `recommended_model` (`vf_slice_k.json` + `sheet_paths`, no full subs) → `vf_part_1..K.md`. Merge via `<WT> assemble-vf-report --parts <W>/vf_part_*.md --script <W>/script_validated.json --exclude-ranges "<ranges>" --output <W>/visual_verification.md`.
3. **Stage 4C (IF `mismatched_count > 0`)**:
   - Cluster & extract (`--custom-window <id>:<start>-<end>` for cross-act hooks): `film-narration plan-recheck --script <W>/script_validated.json --vf-report <W>/visual_verification.md --videos <v...> --scene-cuts <W>/scene_cuts.txt --subtitles <W>/combined_subtitles.txt --exclude-ranges "<ranges>" --max-workers 6 --output-dir <W>/recheck_sheets --extract`.
   - Dispatch `vf-fix-1..N` (`vf-fix.md`) per `recommended_model` → `patch_*.json`. Apply, validate, and extract recheck sheets (`id_remap.json` + `recheck_slice.json`): `film-narration apply-patches --script <W>/script_validated.json --patches <W>/patch_*.json --output <W>/script_raw.json --subtitles <W>/combined_subtitles.txt --videos <v...> --narration-copy <W>/narration_copy.txt --exclude-ranges "<ranges>" --validated-output <W>/script_validated.json --verify-output-dir <W>/verify_sheets_recheck`.
   - Dispatch fresh `vf-recheck-final` (`visual-checker.md` on `recheck_slice.json`) → `vf_recheck_final.md`, then `<WT> assemble-vf-report --parts <W>/vf_part_*.md --recheck <W>/vf_recheck_final.md --script <W>/script_validated.json --output <W>/visual_verification.md` (auto-discovers `id_remap.json`) until `N/N PASS`.
4. **Checkpoint 3**: `<WT> run-state save --path <W>/run_state.json --phase phase_b_stage4_complete --work-dir <W> --videos <v...> --script-validated <W>/script_validated.json --visual-verification <W>/visual_verification.md` (emits `stage5_handoff.md`); present metrics, links, and active voice.

### Stage 5 & 6: Render, Hard `render-qa` Gate & Jianying Export
1. **Opt-In Subtitle Mask**: Original subtitles are **NEVER** masked by default (`--subtitle-mask` OFF; `--auto-bottom-bar` auto-on for hardsubs unless `--no-auto-bottom-bar`). Only pass `--subtitle-mask` if explicitly requested (`OST=1` skips masking unless `--subtitle-mask-all`).
2. Cloud TTS with cold `.tts_cache`: run `film-narration render` with `BypassSandbox: true`. Never overwrite prior outputs (`--tts-cache-dir auto` default): `film-narration render --script <W>/script_validated.json --videos <v...> --output <W>/final_narration.mp4 --aspect <16:9|9:16|1:1> --quality <480p..2160p> [--video-y <px>] [--bgm-file <path>] [--series-profile <p.json>] [--save-series-profile <p.json>] --qa-output-dir <W>/verify_render`.
3. **Hard Post-Render Gate**: Confirm `sync_audit.passed == true`, then dispatch fresh `render-qa` (`render-qa.md`) on `verify_render/sheet_*.jpg`. On `FAIL`, **never deliver** — re-render to a new file (`--auto-bottom-bar` / `--video-y`, reusing `.tts_cache`) and re-verify with `render-qa-2` on `Gemini 4 Neon (High)` until `PASS`.
4. Deliver `file://` video link, metrics, `sync_audit` + `render-qa` summary, and Publishing Bundle (title, cover text, `cover_candidates/*.jpg`, description, tags).
5. *(Stage 6 Optional)* `film-narration export-jianying --from-manifest <W>/render_build/render_manifest.json --draft-dir <dir> --draft-name <name>`.
