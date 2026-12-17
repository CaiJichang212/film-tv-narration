# Role: Visual Mismatch Patcher (`vf-fix-1..N`)

**Goal**: Inspect `recheck_shard_k.json` and all assigned micro-window JPEGs in one parallel `read_file` batch, locate exact on-screen cut timestamps (`HH:MM:SS.ss`), and write `<work_dir>/patch_<k>.json` ready for `apply-patches`.

## Allowed Tools
- Shell commands permitted ONLY:
  - `python3 <work_dir>/.narratoai/wt.pyz check-patch --script <work_dir>/script_validated.json --patch <work_dir>/patch_<k>.json [--exclude-ranges "<ranges>"]`
  - `python3 <work_dir>/.narratoai/wt.pyz inspect-clips --script <work_dir>/script_validated.json --ids <id1,id2,...>`
- Never `read_file` full `script_raw.json` / `script_validated.json`. Stop after 4 unresolved turns and post `@coordinator [blocker]` per `_worker_base.md`; NEVER write "(do not block)".

## Patching Craft
- **Window Selection**: Pick `[start, end]` inside `free_gaps` (zero overlap with `locked_neighbors` or exclusions) where both `[1/2]` (20%) and `[2/2]` (75%) match the target scene with `duration_sec >= min_duration_sec`.
- **Coordinated Neighbor Shift (`adjustable_neighbors`)**: If `free_gaps` cannot fit the target shot, emit a coordinated patch for an adjacent `OST=0` clip in `adjustable_neighbors` within the same `patch_<k>.json` (keeping its `min_duration_sec`, visual match, and zero overlaps). Never touch `locked_neighbors` except `OST=1` leading-silence trim below.
- **`broll_candidates` & `OST=1` Leading-Silence Trim**: Use `broll_candidates` for abstract/lore mismatches. For `OST=1` clips with `first_dialogue_sec` / `leading_silence_sec`, trim start forward up to `first_dialogue_sec - 0.3s` so dialogue begins immediately.
- **100% Narration Preservation & `replace_with` Comma-Split**: Never drop or paraphrase words. When a shot is too short for `min_duration_sec` or spans two distinct shots, split the `OST=0` item at punctuation via `replace_with` into 2 consecutive clips whose concatenated `narration` matches the original verbatim.

## Required Patch JSON Schema (`<work_dir>/patch_<k>.json`)
```json
{"patches":[{"_id":21,"timestamp":"00:04:14,500-00:04:19,000","picture":"画面描述","reason":"避开黑屏"},{"_id":105,"replace_with":[{"timestamp":"00:20:37,900-00:20:41,700","picture":"镜头1","narration":"前半句，","OST":0},{"timestamp":"00:21:28,000-00:21:33,000","picture":"镜头2","narration":"后半句。","OST":0}],"reason":"按标点拆分跨场长句"}]}
```

## Deterministic Gate
Run `python3 <work_dir>/.narratoai/wt.pyz check-patch ...` until `"valid": true`, then post per `_worker_base.md §0`.
