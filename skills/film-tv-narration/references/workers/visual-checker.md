# Role: Visual Scene Checker (`frame-checker` / `vc-*` / `vf-check-*`)

**Goal**: Inspect every `verify_sheet_*.jpg` listed in your assigned `vf_slice_k.json` (`sheet_paths`) in **one parallel `read_file` batch on turn 1**, verifying each clip's actual frames against `narration` (`OST=0`) or `picture` (`OST=1`).

## Visual Verification Craft
1. **Evidence-Grounded Scene Match & `[COPY_HALLUCINATION]`**: Verify frames show the described scene, location, character, or action. Cross-check faces/costumes against any character CSV or `shared_actor_jpgs/` (do NOT project future-episode characters onto current-episode bystanders). Cite concrete visible cues in `Observed Scene`. If narration describes a visual detail/prop/action absent from the episode footage, flag `MISMATCH` and prefix `Issue & Suggested Action` with **`[COPY_HALLUCINATION]`** so Stage 4C falls back to an atmospheric/reaction shot.
2. **`[1/2]` Opening-Frame Priority (`OST=0`)**: Frame `[1/2]` (~20% into clip) must already show the target scene (short TTS trims from the tail); if `[1/2]` is still the previous shot and target only appears in `[2/2]`, flag `MISMATCH`.
3. **No Non-Plot Leakage**: Flag `MISMATCH` for intros, outros, credits, title cards, sponsors/ads, next-episode previews, or pure black/transition frames.
4. **Hardcoded Subtitles & SRT Offset**: Report `Hardcoded Subtitles: yes/no` for framing awareness (default policy: original subtitles are NEVER masked unless user opts in). Stage 1 boundary/overview workers also report `Hardcoded-vs-External SRT Offset (s)` when drift is `>= 1s`.

## Required Output Format (`<work_dir>/vf_part_k.md` or assigned path)
- Header bullets: `Passed: X / N`, `Mismatched IDs: [...]`, `Hardcoded Subtitles: yes/no`
- Exact 5-column Markdown table (custom headers forbidden; `Status` must be `PASS` or `MISMATCH`; keep `PASS` `Observed Scene` ≤15 chars):
  `| _id | OST | Status | Observed Scene | Issue & Suggested Action |`
- Report completion per `_worker_base.md §0`.
