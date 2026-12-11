# Fixed Task-to-Model Routing Matrix

This plugin enforces fixed, cost-effective task-level model assignment across Antigravity's **Gemini 4 Hydrogen**, **Gemini 4 Neon**, and **Orchestrator Gemini 4 Neon** models with explicit **Low / Medium / High** thinking levels. Expensive or non-default tiers (`Gemini 4 Carbon`, `Claude Opus 5.5`, `Claude Sonnet 5.5`) are intentionally excluded from default routing.

## Model & Thinking Level Assignment Table

| Workflow Stage | Worker Roster Name | Fixed Target Model | Thinking Level | Why This Model & Level |
| :--- | :--- | :--- | :--- | :--- |
| Coordinator / Orchestration | `coordinator` (current turn) | `Orchestrator Gemini 4 Neon` | `High` | Global workflow orchestration, CLI coordination, and checkpoint decisions |
| Subtitle Correction & Translation | `srt-helper` | `Gemini 4 Hydrogen` | `Low` | Fast, low-cost high-throughput batch SRT cleanup and translation |
| Keyframe Multimodal Inspection & Verification | `frame-checker` / `vf-check-*` | `Gemini 4 Neon` | `Low` | Fast native multimodal vision for verifying sampled frames, ad/intro boundaries, and Round-1 clip verification |
| Visual Mismatch Micro-Window Patching & Recheck | `vf-fix-*` / `vf-recheck-final` | `Gemini 4 Neon` | `Low` | Fresh zero-history multimodal workers that inspect Stage 4C micro-windows and output structured JSON patches for `apply-patches` |
| Post-Render Visual QA | `render-qa` | `Gemini 4 Neon` | `Low` | Fresh zero-history visual worker that inspects Stage 5 `verify_render/sheet_*.jpg` for CJK glyphs, framing, and subtitle sync in ~20s |
| Plot Analysis & Web Synthesis | `plot-analyst` | `Gemini 4 Neon` | `High` | Deep long-context reasoning over multi-episode subtitles + Antigravity `search_web` context |
| Packaging Strategy (Title, Cover & Hook Anchor) | `packager` | `Gemini 4 Neon` | `High` | High-CTR title/thumbnail psychology, spoiler redline design, and opening-hook alignment (reads compact `plot_analysis.md` + `visual_notes.md` only) |
| Narration Copywriting | `copywriter` | `Gemini 4 Neon` | `High` | High-quality narrative hooks, pacing, factual fidelity, and literary expression across long episodes |
| Segment Planning & Script Matching | `script-matcher` / `sm-part-*` | `Gemini 4 Neon` | `Medium` | Strong structured JSON compliance, timestamp alignment, and OST ratio accuracy with fast throughput |
| Script Validation Repair (Round 1) | `script-repairer` | `Gemini 4 Hydrogen` | `Medium` | Fast targeted JSON/timestamp fixes from deterministic validation errors |
| Script Validation Repair (Round 2–3) | `script-matcher` | `Gemini 4 Neon` | `High` | Escalation for complex multi-clip overlap or pacing re-splits |

## Discovery & Exact Name Matching

Before spawning the first worker in a conversation:
1. Call `swarm(action="models", all=true)`.
2. Match each fixed target model and thinking level above against the returned model identifiers / display names (e.g. `Gemini 4 Hydrogen (Low)`, `Gemini 4 Hydrogen (Medium)`, `Gemini 4 Hydrogen (High)`, `Gemini 4 Neon (Low)`, `Gemini 4 Neon (Medium)`, `Gemini 4 Neon (High)`).
3. Pass that exact model name to `swarm(action="add", name=..., model=..., workspace="inherit", brief=...)`.
4. Do **not** upgrade to `Gemini 4 Carbon` or `Claude` models unless the user explicitly requests it. If a designated model hits quota/capacity limits or account-tier `PERMISSION_DENIED (403)`, follow this cost-safe Gemini 4 fallback order and inform the user:
   - `Gemini 4 Neon (High)` -> `Gemini 4 Neon (Medium)` -> `Gemini 4 Hydrogen (High)`
   - `Gemini 4 Neon (Medium)` -> `Gemini 4 Hydrogen (High)` -> `Gemini 4 Hydrogen (Medium)`
   - `Gemini 4 Neon (Low)` -> `Gemini 4 Hydrogen (Medium)`
   - `Gemini 4 Hydrogen (High)` -> `Gemini 4 Hydrogen (Medium)`
   - `Gemini 4 Hydrogen (Medium)` -> `Gemini 4 Neon (Low)`
   - `Gemini 4 Hydrogen (Low)` -> `Gemini 4 Hydrogen (Medium)`

## Worker Lifecycle Hygiene & Sharding Rules

- **Compact Template-Referenced Briefs (`≤ 150` words per worker)**: Do not paste full multi-hundred-line sections of `prompt-templates.md` into `swarm(action="add")` briefs. Pass concise task parameters, input/output absolute paths, exact `write_range`, and instruct the worker to `read_file` its specific section in `prompt-templates.md`.
- Always specify `workspace="inherit"` so workers read and write files directly in the current workspace/task folder without creating extra repo clones.
- **Never reuse a killed worker's exact roster name**: killed roster names stay reserved within a swarm session. Always append a version or shard suffix when respawning (e.g. `frame-checker-2`, `copywriter-v2`, `vc-shard-1..3`, `vf-check-1..6`, `sm-part-1..4`).
- **Sandbox Delivery Protocol (Prevents `EOF` Deadlocks on Large JSON)**: Workers (`sm-part-*`, `copywriter`) must **never** generate a `>300`-line JSON/text file in `/tmp` or `scratch/`, read it back into LLM context via `read_file`, and re-emit it via `write_file` to an external `WORK_DIR` outside the workspace. When `WORK_DIR` is outside the workspace, instruct `sm-part-*` to write and Python-validate `script_part{k}.json` directly in a sandbox-writable path (e.g., `/tmp/narratoai_<run_id>/script_part{k}.json`) and report that absolute path on the board; the Coordinator then runs one `BypassSandbox: true` `merge-scripts` command to copy, merge, renumber, and validate directly into `<WORK_DIR>`.
- **Zero-Image Coordinator, `< 120k` Context Budget & Cache Hygiene**: **Never** call `read_file` on JPEG/PNG contact sheets, plugin Python source files, large external reference docs, full `vf_part_*.md`, or full `patch_*.json` files in the main Coordinator context. Always spawn fresh, zero-history `Gemini 4 Neon (Low)` workers (`vf-check-*`, `vf-fix-*`, `vf-recheck-final`, `render-qa`), consume concise CLI summaries (`assemble-vf-report`, default compact CLI stdout), and never toggle Plan Mode once execution starts. If Coordinator context approaches `120k` tokens after Checkpoint 2, hand off cleanly from Phase A (Stage 0–3) to Phase B (Stage 4–5) via `<work_dir>/run_state.json`.
- **Silent Batch Convergence & Concurrency Cap (Anti-30-Turn Plan-Review & Zero Per-Worker Churn)**: Cap parallel worker batches at **`≤ 6` workers** (Stage 1 visual baseline: consolidate to **4–5 workers**, e.g. `vc-boundary`, `vc-overview-1..2`, `vc-annotate-1..2`; Stage 4B `slice-verify`: `--max-workers 6 --soft-max-sheets 8`; Stage 4C `plan-recheck`: `--max-workers 6` via LPT bin-packing). Instruct workers to post **only 1 final `@coordinator [done]` message** (or a genuine blocker)—no intermediate progress heartbeats. When woken by an individual `[done]` message, check message headers / minimal `swarm(status)`: **as long as any sibling in the batch is still `working`, do NOT call `read_board`, do NOT call `update_steps`, and do NOT output intermediate status prose**—end the turn immediately and wait for the next wakeup. Only when the last sibling finishes do you harvest all results and kill the completed batch in 1 pass, keeping per-batch Coordinator turns to **1–2 turns**, total Phase B turns **< 20** (avoiding the 30-turn `[plan review due]` cache cold-recompute), and peak context **< 90k tokens**.
- **Lightweight Visual Sharding & Role Dictionary**: Never pass dozens of raw 2–9 MB PNGs or multi-thousand-line subtitle files to a single visual worker. Compress large PNGs first via `compress-images`, cap each visual worker at **`≤ 6–8` compact JPEG sheets** (`--format jpg --rows 6`, ~50–400 KB each) plus only its clip slice JSON (`vf_slice_k.json` with embedded `sheet_paths`, or `recheck_slice.json`), and attach lightweight character/actor lookup CSVs to **all** Stage 1 visual workers (including intro/outro boundary checkers) to prevent character-name typos.
- **Adaptive Script-Matching Sharding (Default 4 Shards for Long Episodes)**:
  - For episodes with **`> 3,000` narration chars or `> 150` expected clips**, `split-episode` defaults to **4 shards** (`sm-part-1..4`, ~50 clips each, keeping output compact and ~2–2.5 min per worker).
  - For medium episodes (`2,500–3,000` chars or `80–150` clips), use **2 shards** (`sm-part-1..2` via `--shards 2` or `--midpoint`).
  - Pass `--scene-cuts <work_dir>/scene_cuts.txt` to `split-episode` so each shard receives only its own `scene_cuts_part{k}.txt`, and pre-allocate 2–3 mutually exclusive 4–5s hook windows if Part 1 previews later scenes.
- **Copywriter Anti-Rewrite Discipline**: Give `copywriter` a `±7%` target word-count tolerance band; verify once via `audit-copy` and allow at most 1 localized `edit_file` pass rather than repeated full-file `write_file` rewrites.
- After a batch of workers finishes and their outputs are verified, call `swarm(action="kill", name=...)` to keep the roster clean.
