---
name: film-tv-narration
description: >-
  End-to-end Film & TV Narration (影视解说) workflow from local videos and subtitles to
  rendered narration videos or Jianying drafts.
  Use when: creating, analyzing, packaging, scripting, visually verifying, or rendering a
  Film/TV narration video (影视解说) or Jianying draft, or resuming a phase_b_handoff.md /
  stage5_handoff.md session.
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
| **3. Copy** | `wt.pyz audit-copy --packaging`, `wt.pyz run-state save` | `copywriter.md` | `audit-copy` passed:true | **CP2**: Copy+Split |
| **4A. Match** | `wt.pyz split-episode` → `film-narration merge-scripts --verify-output-dir --slice-output-dir` | `script-matcher.md` (2/4) | `valid: true` (`script-repairer.md` if false) | — |
| **4B. VF QA** | `wt.pyz assemble-vf-report` | `visual-checker.md` (≤ 6) | `mismatched_count == 0` (else 4C) | **CP3**: Script+VF |
| **5. Render** | `film-narration render --qa-output-dir` | `render-qa.md` (fresh) | `render_gates.all_passed` & `Verdict: PASS` | Deliver+Bundle |

### IF-APPLICABLE Branches
- **Multi-ep/25fps**: `film-narration audit-subtitles --dir <d>` → `film-narration calibrate-subtitles --dir <d> --auto --verify`; censored: `film-narration transcribe --backend mlx --align-ass <s.ass> --align-output <o.srt>`.
- **Ultrawide `2.37:1` / `576p` drama**: `--aspect 16:9 --quality 576p --video-y 64` (never `--no-upscale` at 720p/1080p).
- **Annotated screenshots (`v2`)**: `film-narration compress-images` → parallel `visual-checker.md` shards → `copywriter-v2`.
- **Stage 4C Mismatch Loop (`mismatched_count > 0`)**: `plan-recheck --extract` → `vf-fix.md` (≤ 6) → `apply-patches --verify-output-dir` → fresh `vf-recheck-final` → `assemble-vf-report`.
- **Standalone QA / Stage 6 Jianying**: `film-narration stage5-qa --video <mp4> --output-dir <dir>` / `film-narration export-jianying --from-manifest <render_manifest.json>`.

### Core Invariants
- **Zero-Image Coordinator**: Never `read_file` images, plugin `.py` source, 600+ line docs, full `plot_analysis.md`, `narration_copy.txt`, `vf_part_*.md`, or `patch_*.json` in Coordinator.
- **Sandbox Tiering**: Pure-stdlib via `python3 <W>/.narratoai/wt.pyz <subcmd>` (Tier-1); media/net as bare `film-narration <subcmd>` (Tier-2, no `;`/`&&` or full paths; `BypassSandbox: true` after `Operation not permitted`).
- **Gemini 4 Routing**: Call `swarm(action="models", all=true)` & `swarm(action="title", title="<drama>")` once; pin per [references/model-routing.md](./references/model-routing.md) (`workspace="inherit"`, no Claude/Carbon).

## Coordinator Watchdog, Two-Phase `swarm_wait` & Worker Briefs
- **Worker Briefs (≤ 150w)**: `stage1-prep` stages `<W>/.narratoai/wt.pyz` & `<W>/_workers/*.md`. Start briefs: `Read <W>/_workers/_worker_base.md and <W>/_workers/<role>.md first.` Never pass `~/.gemini/config/plugins/` symlinks.
- **Two-Phase `swarm_wait`**: Never mix `read_board`/`kill`/`add` with `swarm_wait`, or `read_board` with `apply-patches`/`merge-scripts`. T1: `read_board`+`kill`; T2: CLI/spawn; T3: `schedule`+`swarm_wait`. Never wait with 0 workers.
- **Wave Deadline & Harvest**: Inject `<batch_id>`, `K`, `<batch_start_seq>` for `[shard-done]`/`[batch-done]`/`[blocker]`. Arm `240s` timer before `swarm_wait`; on wake run **disk-first harvest** (`wt.pyz check-patch`); kill at `300s`.
- **Timings, Budget & CLI Defaults**: See [references/troubleshooting-and-best-practices.md](./references/troubleshooting-and-best-practices.md).

## Stage Execution (`W=<work_dir>`, `WT="python3 <W>/.narratoai/wt.pyz"`)

### Stage 0: Preflight, Parameters & Voice
1. **Preflight Guard**: Verify `pwd` / Active Workspaces matches `drama_name` and media folder; stop if mismatched. Never scan sibling plugins (`film-deep-explainer`). Prefix CJK `ls` with `LC_ALL=en_US.UTF-8`.
2. Confirm videos, subs, `drama_name`, `drama_genre`, `narration_language` (`简体中文`), `target_platform` (`bilibili`), `narration_word_count` (`100–5000`, def `500`), `original_sound_ratio` (`0–90`, def `30`), aspect/quality, First-Hand-Only.
3. Run `film-narration series-profile show --path <profile.json>` and `film-narration voice-config-show` ([references/voice-config.md](./references/voice-config.md)). Store outputs in `<output_dir>/work_<ts>/`.

### Stage 1: Subtitle Calibration & Visual Baseline
1. *(IF multi-ep / re-encode)* `film-narration audit-subtitles --dir <dir>` → `film-narration calibrate-subtitles --dir <dir> --auto --verify [--piecewise-on-cut]`.
2. *(IF missing subs / censored 25fps)* `film-narration transcribe --videos <v...> --backend <mimo|local|firered|mlx> [--align-ass <sub.ass> --align-output <out.srt>] --output-dir <W>/subtitles` (`srt-helper.md` if cleanup needed).
3. One-shot parallel prep (`broll_catalog.json`, `.narratoai/wt.pyz`, `_workers/*.md`): `film-narration stage1-prep --videos <v...> [--raw-subtitles <s...> | --subtitles <W>/combined_subtitles.txt] [--auto-align-srt] --output-dir <W>`.
4. Dispatch 4–5 `visual-checker.md` workers (`vc-boundary`, `vc-overview-1..2`, `vc-annotate-1..2`; ≤ 6–8 JPEGs each, no full subs, attach actor CSV) → `<WT> assemble-visual-notes`.

### Stage 2 & 2.5: Plot & Packaging First → Checkpoint 1
1. *(Non-First-Hand-Only)* Native `search_web` → `<W>/web_context.txt`. Dispatch `plot-analyst.md` → `<W>/plot_analysis.md`. **Lore Sync**: write `§6` factual conflicts back to `<W>/web_context.txt`.
2. *(Unless opted out)* Dispatch `packager.md` ([references/packaging-methodology.md](./references/packaging-methodology.md), staged in `<W>/_workers/`) → `<W>/packaging.md` (`wt.pyz lint-packaging`).
   Extract Top 3 covers: `film-narration extract-frames --video <v1> --timestamps "<ts1>,<ts2>,<ts3>" --output-dir <W>/cover_candidates`.
3. **Checkpoint 1**: Present `plot_analysis.md` summary + Top 3 title/cover pairs & `cover_candidates/`. Record choice under `## Selected Packaging` in `<W>/packaging.md`.

### Stage 3: Copywriting → Checkpoint 2 & Default Phase B Split
1. Dispatch `copywriter.md` (`±7%`, max 1 `edit_file`) → `<W>/narration_copy.txt`; verify if needed: `<WT> audit-copy --copy <W>/narration_copy.txt --subtitles <W>/combined_subtitles.txt --packaging <W>/packaging.md --target-chars <N>`.
2. **Checkpoint 2**: Present `narration_copy.txt` link + `audit-copy`/`hook_audit` summary; default to fresh Phase B session via `phase_b_handoff.md` on large runs. Save state:
   `<WT> run-state save --path <W>/run_state.json --phase phase_a_complete --work-dir <W> --videos <v...> --subtitles <W>/combined_subtitles.txt --narration-copy <W>/narration_copy.txt --visual-notes <W>/visual_notes.md`

### Stage 4: Matching, Validation & Visual QA → Checkpoint 3
1. **Stage 4A**: `<WT> split-episode --subtitles <W>/combined_subtitles.txt --copy <W>/narration_copy.txt --plot-analysis <W>/plot_analysis.md --packaging <W>/packaging.md --scene-cuts <W>/scene_cuts.txt --output-dir <W>`.
   Dispatch `sm-part-1..N` (`script-matcher.md`; 4 shards if `>3000` chars; `--apply-offset`/`--apply-scale` on `SUBTITLE_OFFSET_UNAPPLIED`), then merge+validate+verify+slice (or `script-repairer.md` until `valid: true`):
   `film-narration merge-scripts --inputs <parts> --output <raw> --subtitles <subs> --videos <v...> --narration-copy <copy> --validated-output <script> --verify-output-dir <W>/verify_sheets --slice-output-dir <W>`
2. **Stage 4B**: Dispatch `vf-check-1..K` (`visual-checker.md`) per `recommended_model` (`vf_slice_k.json` + `sheet_paths`, no full subs) → `vf_part_1..K.md`.
   Merge: `<WT> assemble-vf-report --parts <W>/vf_part_*.md --script <W>/script_validated.json --exclude-ranges "<ranges>" --output <W>/visual_verification.md`.
3. **Stage 4C (IF `mismatched_count > 0`)**:
   - Plan & extract: `film-narration plan-recheck --script <script> --vf-report <vf> --videos <v...> --scene-cuts <cuts> --subtitles <subs> --max-workers 6 --output-dir <W>/recheck --extract` (`--custom-window` for hooks).
   - Dispatch `vf-fix-1..N` (`vf-fix.md`) → `patch_*.json`. Apply, validate & extract recheck (`id_remap.json` + `recheck_slice.json`):
     `film-narration apply-patches --script <script> --patches <W>/patch_*.json --output <raw> --subtitles <subs> --videos <v...> --narration-copy <copy> --validated-output <script> --verify-output-dir <W>/verify_recheck`
   - Dispatch `vf-recheck-final` (`visual-checker.md`) → `vf_recheck.md`, then `<WT> assemble-vf-report --parts <W>/vf_part_*.md --recheck <W>/vf_recheck.md --script <script> --output <W>/visual_verification.md` until `N/N PASS`.
4. **Checkpoint 3**: `<WT> run-state save --path <W>/run_state.json --phase phase_b_stage4_complete --work-dir <W> --videos <v...> --script-validated <script> --visual-verification <vf>`; present metrics, links, active voice.

### Stage 5 & 6: Render, Hard `render-qa` Gate & Jianying Export
1. **Opt-In Subtitle Mask**: Original subtitles are **NEVER** masked by default (`--subtitle-mask` OFF; `--auto-bottom-bar` auto-on for hardsubs unless `--no-auto-bottom-bar`; `OST=1` skips masking unless `--subtitle-mask-all`).
2. Cloud TTS with cold `.tts_cache`: run with `BypassSandbox: true`. Never overwrite prior outputs (`--tts-cache-dir auto` default):
   `film-narration render --script <W>/script_validated.json --videos <v...> --output <W>/final_narration.mp4 --aspect <16:9|9:16|1:1> --quality <480p..2160p> --qa-output-dir <W>/verify_render`
3. **Hard Post-Render Gate**: Confirm `render_gates.all_passed == true`, then dispatch fresh `render-qa` (`render-qa.md`) on `verify_render/*.jpg`. On `FAIL`, **never deliver** — re-render and re-verify (`render-qa-2`, High) until `PASS`.
4. Deliver `file://` video link, metrics, `render_gates` + `render-qa` summary, and Publishing Bundle (title, cover text, `cover_candidates/*.jpg`, description, tags).
5. *(Stage 6 Optional)* `film-narration export-jianying --from-manifest <W>/render_build/render_manifest.json --draft-dir <dir> --draft-name <name>`.
