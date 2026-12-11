# Fixed Task-to-Model Routing Matrix

This plugin enforces a **hybrid cross-model task-level routing** architecture across Antigravity's native models with explicit **Low / Medium / High** thinking levels:
- **Orchestration & Generation** run on cost-effective **Gemini 4** models (**Orchestrator Gemini 4 Neon**, **Gemini 4 Neon**, **Gemini 4 Hydrogen**).
- **Evaluation & QA (Multimodal Visual Verification & Patching)** run independently on **Claude Sonnet 5.5** with **difficulty-adaptive thinking levels (`Low` / `Medium` / `High`)**, forming a **Cross-Model Judge** that eliminates single-model blind spots and improves Stage 4B/4C accuracy and convergence.
- Expensive or non-default tiers (**`Gemini 4 Carbon`**, **`Claude Opus 5.5`**) remain intentionally excluded from default routing.

## Model & Thinking Level Assignment Table

| Workflow Stage | Task Category | Worker Roster Name | Fixed Target Model | Thinking Level | Why This Model & Level |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Coordinator / Orchestration | Orchestration | `coordinator` (current turn) | `Orchestrator Gemini 4 Neon` | `High` | Global workflow orchestration, CLI coordination, and checkpoint decisions |
| Subtitle Correction & Translation | Generation | `srt-helper` | `Gemini 4 Hydrogen` | `Low` | Fast, low-cost high-throughput batch SRT cleanup and translation |
| Plot Analysis & Web Synthesis | Generation | `plot-analyst` | `Gemini 4 Neon` | `High` | Deep long-context reasoning over multi-episode subtitles + Antigravity `search_web` context |
| Packaging Strategy (Title, Cover & Hook Anchor) | Generation | `packager` | `Gemini 4 Neon` | `High` | High-CTR title/thumbnail psychology, spoiler redline design, and opening-hook alignment (reads compact `plot_analysis.md` + `visual_notes.md` only) |
| Narration Copywriting | Generation | `copywriter` | `Gemini 4 Neon` | `High` | High-quality narrative hooks, pacing, factual fidelity, and literary expression across long episodes |
| Segment Planning & Script Matching | Generation | `script-matcher` / `sm-part-*` | `Gemini 4 Neon` | `Medium` | Strong structured JSON compliance, timestamp alignment, and OST ratio accuracy with fast throughput |
| Script Validation Repair (Round 1) | Generation | `script-repairer` | `Gemini 4 Hydrogen` | `Medium` | Fast targeted JSON/timestamp fixes from deterministic validation errors |
| Script Validation Repair (Round 2–3) | Generation | `script-matcher` | `Gemini 4 Neon` | `High` | Escalation for complex multi-clip overlap or pacing re-splits |
| Stage 1 Visual Baseline (Boundary & Overview) | **Evaluation & QA** | `frame-checker` / `vc-boundary` / `vc-overview-*` | `Claude Sonnet 5.5` | `Low` | Fast multimodal detection of intro/outro/ad boundaries, hardcoded subtitle status/offset, and 25s overview visual baselines |
| Stage 1 / 3 Annotated Screenshot Extraction | **Evaluation & QA** | `vc-annotate-*` | `Claude Sonnet 5.5` | `Medium` | Accurate fine-grained extraction of props, on-screen text, actions, and annotated visual details feeding Stage 2–3 |
| Stage 4B Pre-Render Scene Verification | **Evaluation & QA** | `vf-check-*` | `Claude Sonnet 5.5` | `Medium` (auto-`High`) | Independent cross-model visual-semantic gate (character ID, `[1/2]` opening-frame priority, non-plot leakage); auto-escalates to `High` on dense cross-cut/flashback shards flagged by `slice-verify` |
| Stage 4C Mismatch Micro-Window Patching | **Evaluation & QA** | `vf-fix-*` | `Claude Sonnet 5.5` | `Medium` (auto-`High`) | Multi-constraint micro-window interval solving (`free_gaps`, `locked_neighbors`, `adjustable_neighbors`, `min_duration_sec`) into strict `patch_*.json`; auto-escalates to `High` on hard shards flagged by `plan-recheck` or Round 2+ |
| Stage 4C Post-Patch Final Recheck | **Evaluation & QA** | `vf-recheck-final` | `Claude Sonnet 5.5` | `Low` (`Medium` if `>15` clips / Round 2+) | Fresh zero-history fast pass/mismatch confirmation over modified clips only (`recheck_slice.json`) |
| Stage 5 Post-Render Visual QA | **Evaluation & QA** | `render-qa` | `Claude Sonnet 5.5` | `Low` (`Medium` on re-QA after `FAIL`) | Fresh zero-history 4-point visual QA over `verify_render/sheet_*.jpg` (CJK glyphs, framing, hardcoded-sub clearance, subtitle-scene sync) |

## Difficulty-Adaptive Thinking Levels for Evaluation & QA (`Claude Sonnet 5.5`)

To balance visual precision, convergence speed, and token/RPM budget without forcing the Coordinator to inspect images or large shard JSONs:
1. **`Low` Tier** — Deterministic visual feature checks & fast binary acceptance:
   - `vc-boundary`, `vc-overview-*`, `vf-recheck-final` (`<= 15` clips, Round 1), and `render-qa` (Round 1).
2. **`Medium` Tier (Core QA Default)** — Cross-modal semantic grounding & standard micro-window solving:
   - `vc-annotate-*`, standard Stage 4B `vf-check-*` shards, standard Stage 4C `vf-fix-*` shards, `vf-recheck-final` (`> 15` clips or Round 2+), and `render-qa` re-verification after a `FAIL`.
3. **`High` Tier (Auto-Escalated Hard Shards)** — Read `recommended_model` / `recommended_thinking` directly from CLI compact stdout (`slice-verify` / `plan-recheck`):
   - **Stage 4B (`slice-verify`)**: auto-tags a shard `High` when `non_monotonic_jumps >= 3` (cold-open hooks / frequent flashbacks) OR `short_ost0_ratio >= 0.35` (with `>= 5` `OST=0` clips `< 2.5s`).
   - **Stage 4C (`plan-recheck`)**: auto-tags a shard `High` when ANY window has `interval <= 0.5` (`dense_0.5s_window`), `custom_window: true` or Hook clip `_id <= 5` (`hook_or_custom_window`), `len(clip_ids) >= 3` (`multi_clip_cluster>=3`), or `len(adjustable_neighbors) >= 2` (`coordinated_neighbor_shift`). Also escalate **all** Round 2+ `vf-fix-*` workers to `Claude Sonnet 5.5 (High)`.

## Discovery & Exact Name Matching

Before spawning the first worker in a conversation:
1. Call `swarm(action="models", all=true)`.
2. Match each fixed target model and thinking level above against the returned model identifiers / display names (e.g. `Gemini 4 Hydrogen (Low)`, `Gemini 4 Hydrogen (Medium)`, `Gemini 4 Hydrogen (High)`, `Gemini 4 Neon (Low)`, `Gemini 4 Neon (Medium)`, `Gemini 4 Neon (High)`, `Claude Sonnet 5.5 (Low)`, `Claude Sonnet 5.5 (Medium)`, `Claude Sonnet 5.5 (High)`).
   - *Variant compatibility*: If the current session only exposes two `Claude Sonnet 5.5` variants (e.g. standard `Claude Sonnet 5.5` and `Claude Sonnet 5.5 (Thinking)`), map `Low` -> standard `Claude Sonnet 5.5`, and `Medium` / `High` -> `Claude Sonnet 5.5 (Thinking)`.
3. Pass that exact model name to `swarm(action="add", name=..., model=..., workspace="inherit", brief=...)`.
4. Do **not** upgrade to `Gemini 4 Carbon` or `Claude Opus 5.5` unless the user explicitly requests it. If a designated model hits quota/capacity limits, `429` rate limits, or account-tier `PERMISSION_DENIED (403)`, follow this cost-safe fallback order and inform the user:
   - `Claude Sonnet 5.5 (High)` -> `Claude Sonnet 5.5 (Medium)` -> `Gemini 4 Neon (Medium)` -> `Gemini 4 Neon (Low)`
   - `Claude Sonnet 5.5 (Medium)` -> `Claude Sonnet 5.5 (Low)` -> `Gemini 4 Neon (Low)` -> `Gemini 4 Hydrogen (Medium)`
   - `Claude Sonnet 5.5 (Low)` -> `Gemini 4 Neon (Low)` -> `Gemini 4 Hydrogen (Medium)`
   - `Gemini 4 Neon (High)` -> `Gemini 4 Neon (Medium)` -> `Gemini 4 Hydrogen (High)`
   - `Gemini 4 Neon (Medium)` -> `Gemini 4 Hydrogen (High)` -> `Gemini 4 Hydrogen (Medium)`
   - `Gemini 4 Neon (Low)` -> `Gemini 4 Hydrogen (Medium)`
   - `Gemini 4 Hydrogen (High)` -> `Gemini 4 Hydrogen (Medium)`
   - `Gemini 4 Hydrogen (Medium)` -> `Gemini 4 Neon (Low)`
   - `Gemini 4 Hydrogen (Low)` -> `Gemini 4 Hydrogen (Medium)`
   - *429 Concurrency Throttling*: If firing 6 parallel `Claude Sonnet 5.5` visual shards triggers `429` rate limits, reduce concurrent visual batch size to `3–4` workers (or temporarily downgrade `Low`-tier shards like `vc-boundary`/`vc-overview-*`/`vf-recheck-final`/`render-qa` to `Gemini 4 Neon (Low)` while keeping `Claude Sonnet 5.5 (Medium/High)` on high-leverage Stage 4B/4C shards).

## Worker Lifecycle Hygiene & Sharding Rules

- **Compact Template-Referenced Briefs (`≤ 150` words per worker)**: Do not paste full multi-hundred-line sections of `prompt-templates.md` into `swarm(action="add")` briefs. Pass concise task parameters, input/output absolute paths, exact `write_range`, and instruct the worker to `read_file` its exact `prompt-templates.md` section + line range (and for `vc-*`, `vf-check-*`, and `packager`, explicitly state `"Do NOT read _worker_tools.py"`).
- Always specify `workspace="inherit"` so workers read and write files directly in the current workspace/task folder without creating extra repo clones.
- **Never reuse a killed worker's exact roster name**: killed roster names stay reserved within a swarm session. Always append a version or shard suffix when respawning (e.g. `frame-checker-2`, `copywriter-v2`, `vc-shard-1..3`, `vf-check-1..6`, `sm-part-1..4`).
- **Sandbox Delivery Protocol (Prevents `EOF` Deadlocks on Large JSON)**: Workers (`sm-part-*`, `copywriter`) must **never** generate a `>300`-line JSON/text file in `/tmp` or `scratch/`, read it back into LLM context via `read_file`, and re-emit it via `write_file` to an external `WORK_DIR` outside the workspace. When `WORK_DIR` is outside the workspace, instruct `sm-part-*` to write and Python-validate `script_part{k}.json` directly in a sandbox-writable path (e.g., `/tmp/narratoai_<run_id>/script_part{k}.json`) and report that absolute path on the board; the Coordinator then runs one `BypassSandbox: true` `merge-scripts` command to copy, merge, renumber, and validate directly into `<WORK_DIR>`.
- **Zero-Image Coordinator, `< 90k` Context Budget & Redundancy Hygiene**: **Never** call `read_file` on JPEG/PNG contact sheets, plugin Python source files, large external reference docs, full `plot_analysis.md`, full `narration_copy.txt`, full `vf_part_*.md`, or full `patch_*.json` files in the main Coordinator context (read only headers/summaries or rely on structured CLI metrics; keep peak context **`< 90k`**, ideally **`< 85k`**). Do not re-run `lint-packaging` or `audit-copy` if the worker already ran the exact command with the same inputs and reported `passed: true` / `100/100`. Always spawn fresh, zero-history `Claude Sonnet 5.5` (`Low`/`Medium`/`High` per difficulty) visual workers (`vc-*`, `vf-check-*`, `vf-fix-*`, `vf-recheck-final`, `render-qa`), consume concise CLI summaries (`slice-verify`, `plan-recheck`, `assemble-vf-report`, default compact CLI stdout), and never toggle Plan Mode once execution starts. If Coordinator context exceeds `80k` (approaching `90k`) after Checkpoint 2, hand off cleanly from Phase A (Stage 0–3) to Phase B (Stage 4–5) via `<work_dir>/run_state.json`.
- **Silent Batch Convergence + Blocker/Deadlock Fast-Path (Anti-30-Turn Plan-Review)**: Cap parallel worker batches at **`≤ 6` workers** (Stage 1 visual baseline: consolidate to **4–5 workers**, e.g. `vc-boundary`, `vc-overview-1..2`, `vc-annotate-1..2`; Stage 4B `slice-verify`: `--max-workers 6 --soft-max-sheets 8`; Stage 4C `plan-recheck`: `--max-workers 6` via LPT bin-packing). Instruct workers to post **only 1 final `@coordinator [done]` message** via `post_message` (or `[blocker]`)—no intermediate progress heartbeats:
  - **Early Blocker Fast-Path**: If any worker enters `waiting` within `< 90s` of spawn, immediately `read_board` to resolve `[blocker]` (e.g., shard boundary drift) without waiting for siblings.
  - **Single-QA Deadlock Watchdog**: If a single lightweight QA worker (`render-qa`, `vf-recheck-final`) stays `waiting` for `> 45s` with no board message, `kill` and respawn with explicit `post_message` instruction.
  - **Anti-Ping-Pong**: When woken by a healthy intermediate `[done]` while any sibling in the batch is still `working`, do NOT call `read_board`, do NOT call `update_steps`, do NOT spend 2 turns (`swarm(status)` + `swarm_wait`) per wakeup, and do NOT output intermediate status prose—end the turn immediately until the last sibling finishes. Harvest all outputs and kill the completed batch in 1 pass, keeping per-batch Coordinator turns to **1–2 turns**, total Phase B turns **`< 22`** (avoiding the 30-turn `[plan review due]` cache cold-recompute), and peak context **`< 90k` tokens**.
- **Lightweight Visual Sharding & Role Dictionary**: Never pass dozens of raw 2–9 MB PNGs or multi-thousand-line subtitle files to a single visual worker. Compress large PNGs first via `compress-images`, cap each visual worker at **`≤ 6–8` compact JPEG sheets** (`--format jpg --rows 6`, ~50–400 KB each) plus only its clip slice JSON (`vf_slice_k.json` with embedded `sheet_paths`, or `recheck_slice.json`), and attach lightweight character/actor lookup CSVs to **all** Stage 1 visual workers (including intro/outro boundary checkers) to prevent character-name typos.
- **Adaptive Script-Matching Sharding (Default 4 Shards for Long Episodes)**:
  - For episodes with **`> 3,000` narration chars or `> 150` expected clips**, `split-episode` defaults to **4 shards** (`sm-part-1..4`, ~50 clips each, keeping output compact and ~2–2.5 min per worker).
  - For medium episodes (`2,500–3,000` chars or `80–150` clips), use **2 shards** (`sm-part-1..2` via `--shards 2` or `--midpoint`).
  - Pass `--scene-cuts <work_dir>/scene_cuts.txt` to `split-episode` so each shard receives only its own `scene_cuts_part{k}.txt`, and pre-allocate 2–3 mutually exclusive 4–5s hook windows if Part 1 previews later scenes.
- **Copywriter Anti-Rewrite Discipline**: Give `copywriter` a `±7%` target word-count tolerance band; verify once via `audit-copy` and allow at most 1 localized `edit_file` pass rather than repeated full-file `write_file` rewrites.
- After a batch of workers finishes and their outputs are verified, call `swarm(action="kill", name=...)` to keep the roster clean.
