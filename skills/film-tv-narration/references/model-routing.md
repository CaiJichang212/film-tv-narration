# Fixed Task-to-Model Routing Matrix

This plugin enforces a **Gemini 4-only task-level routing** architecture across Antigravity's native Gemini 4 models with explicit **Low / Medium / High** thinking levels:
- **Orchestration & Generation** run on cost-effective **Gemini 4** models (**Orchestrator Gemini 4 Neon**, **Gemini 4 Neon**, **Gemini 4 Hydrogen**).
- **Evaluation & QA (Multimodal Visual Verification & Patching)** run natively on **`Gemini 4 Neon`** with **difficulty-adaptive thinking levels (`Medium` / `High`)**: baseline checks, annotated screenshot extraction, standard scene verification/patching, and Round-1 confirmation checks run on **`Gemini 4 Neon (Medium)`**, while high-difficulty Stage 4B/4C shards flagged by `slice-verify` / `plan-recheck` and escalated re-QA run on **`Gemini 4 Neon (High)`**.
- All **Claude** models (**`Claude Sonnet 5.5`**, **`Claude Opus 5.5`**) and **`Gemini 4 Carbon`** remain intentionally excluded from default routing (zero Claude quota consumed unless the user explicitly requests Claude).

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
| Script Validation Repair (Round 2–3) | Generation | `script-repairer-2` / `script-repairer-3` | `Gemini 4 Neon` | `High` | Escalation for complex multi-clip overlap or pacing re-splits (never reuse killed `script-matcher` / `script-repairer`) |
| Parallel Batch Stall Monitor | Governance | `monitor-s1` / `monitor-s4a` / `monitor-s4b` / `monitor-s4c` | `Gemini 4 Hydrogen` | `Low` | Batch-scoped stall detection via `swarm_monitor` skill; killed immediately before CP1/CP2/CP3 and `render` |
| Stage 1 Visual Baseline (Boundary & Overview) | **Evaluation & QA** | `frame-checker` / `vc-boundary` / `vc-overview-*` | `Gemini 4 Neon` | `Medium` | Fast multimodal detection of intro/outro/ad boundaries, hardcoded subtitle status/offset, and 25s overview visual baselines |
| Stage 1 / 3 Annotated Screenshot Extraction | **Evaluation & QA** | `vc-annotate-*` | `Gemini 4 Neon` | `Medium` | Accurate, token-efficient extraction of props, on-screen text, actions, and annotated visual details feeding Stage 2–3 |
| Stage 4B Pre-Render Scene Verification | **Evaluation & QA** | `vf-check-*` | `Gemini 4 Neon` | `Medium` (auto-`High`) | Fresh zero-history visual-semantic gate (character ID, `[1/2]` opening-frame priority, non-plot leakage); auto-escalates to `High` on dense cross-cut/flashback shards flagged by `slice-verify` |
| Stage 4C Mismatch Micro-Window Patching | **Evaluation & QA** | `vf-fix-*` | `Gemini 4 Neon` | `Medium` (auto-`High`) | Multi-constraint micro-window interval solving (`free_gaps`, `locked_neighbors`, `adjustable_neighbors`, `min_duration_sec`) into strict `patch_*.json`; auto-escalates to `High` on hard shards flagged by `plan-recheck` or Round 2+ |
| Stage 4C Post-Patch Final Recheck | **Evaluation & QA** | `vf-recheck-final` | `Gemini 4 Neon` | `Medium` (`High` if `>15` clips / Round 2+) | Fresh zero-history fast pass/mismatch confirmation over modified clips only (`recheck_slice.json`), escalating to `Gemini 4 Neon (High)` on large/multi-round rechecks |
| Stage 5 Post-Render Visual QA | **Evaluation & QA** | `render-qa` | `Gemini 4 Neon` | `Medium` (`High` on re-QA after `FAIL`) | Fresh zero-history 4-point visual QA over `verify_render/sheet_*.jpg` (CJK glyphs, framing, hardcoded-sub clearance, subtitle-scene sync), escalating to `Gemini 4 Neon (High)` after `FAIL` |

## Difficulty-Adaptive Thinking Levels for Evaluation & QA (`Gemini 4 Neon (Medium / High)`)

To balance visual precision, convergence speed, and token/RPM budget without forcing the Coordinator to inspect images or large shard JSONs (and with zero Claude quota usage):
1. **Default Multimodal QA Tier (`Gemini 4 Neon (Medium)`)** — Baseline checks, annotated extraction, standard visual-semantic verification/patching, and Round-1 confirmation:
   - `vc-boundary`, `vc-overview-*`, `vc-annotate-*`, standard Stage 4B `vf-check-*` shards, standard Stage 4C `vf-fix-*` shards, `vf-recheck-final` (`<= 15` clips, Round 1), and `render-qa` (Round 1).
2. **Auto-Escalated Hard Shards & Re-QA Tier (`Gemini 4 Neon (High)`)** — Read `recommended_model` / `recommended_thinking` directly from CLI compact stdout (`slice-verify` / `plan-recheck`):
   - **Stage 4B (`slice-verify`)**: auto-tags a hard shard (`difficulty: "high"`) with `recommended_thinking: "High"` (`Gemini 4 Neon (High)`) when `non_monotonic_jumps >= 3` (cold-open hooks / frequent flashbacks) OR `short_ost0_ratio >= 0.35` (with `>= 5` `OST=0` clips `< 2.5s`).
   - **Stage 4C (`plan-recheck`)**: auto-tags a hard shard (`difficulty: "high"`) with `recommended_thinking: "High"` (`Gemini 4 Neon (High)`) when ANY window has `custom_window: true` or Hook clip `_id <= 5` (`hook_or_custom_window`), `len(clip_ids) >= 3` (`multi_clip_cluster>=3`), or `footage_deficit_sec > 0` (`footage_deficit`). Also escalate **all** Round 2+ `vf-fix-*` workers, `vf-recheck-final` (`> 15` clips or Round 2+), and `render-qa` re-verification after a `FAIL` to `Gemini 4 Neon (High)`.

3. **Host vs. Plugin Scheduling Boundary & `vf-fix-*` Distribution**:
   - The **Antigravity host** schedules the main Coordinator session's Plan/Exec model automatically, while **this plugin controls all `swarm(action="add")` worker model assignments**.
   - In Stage 4C, **80%+ of standard `vf-fix-*` shards run on `Gemini 4 Neon (Medium)`**, reserving `Gemini 4 Neon (High)` strictly for high-difficulty shards flagged by `plan-recheck` (`recommended_model`) or Round 2+ retries.

## Discovery & Exact Name Matching

Before spawning the first worker in a conversation:
1. Call `swarm(action="models", all=true)`.
2. Match each fixed target model and thinking level above against the returned Gemini 4 model identifiers / display names (e.g. `Gemini 4 Hydrogen (Low)`, `Gemini 4 Hydrogen (Medium)`, `Gemini 4 Hydrogen (High)`, `Gemini 4 Neon (Low)`, `Gemini 4 Neon (Medium)`, `Gemini 4 Neon (High)`).
3. Pass that exact model name to `swarm(action="add", name=..., model=..., workspace="inherit", brief=...)`.
4. Do **not** route to any Claude models (`Claude Sonnet 5.5`, `Claude Opus 5.5`) or `Gemini 4 Carbon` unless the user explicitly requests it. If a designated Gemini 4 model hits quota/capacity limits, `429` rate limits, or account-tier `PERMISSION_DENIED (403)`, follow this cost-safe Gemini 4 fallback order and inform the user:
   - `Gemini 4 Neon (High)` -> `Gemini 4 Neon (Medium)` -> `Gemini 4 Hydrogen (High)`
   - `Gemini 4 Neon (Medium)` -> `Gemini 4 Hydrogen (High)` -> `Gemini 4 Hydrogen (Medium)`
   - `Gemini 4 Neon (Low)` -> `Gemini 4 Hydrogen (Medium)`
   - `Gemini 4 Hydrogen (High)` -> `Gemini 4 Hydrogen (Medium)`
   - `Gemini 4 Hydrogen (Medium)` -> `Gemini 4 Neon (Low)`
   - `Gemini 4 Hydrogen (Low)` -> `Gemini 4 Hydrogen (Medium)`
   - *429 Concurrency Throttling*: If firing 6 parallel `Gemini 4 Neon` visual shards triggers `429` rate limits, reduce concurrent visual batch size to `3–4` workers (or temporarily downgrade standard `Gemini 4 Neon (Medium)` shards to `Gemini 4 Hydrogen (High)` while keeping `Gemini 4 Neon (High)` on high-difficulty Stage 4B/4C shards).

## Worker Lifecycle Hygiene & Sharding Rules

- **Compact Template-Referenced Briefs (`≤ 150` words per worker) & Authoritative `prompt-templates.md` Line-Range Index**: Do not paste full multi-hundred-line sections of `prompt-templates.md` into `swarm(action="add")` briefs. Pass concise task parameters, input/output absolute paths, exact `write_range`, and instruct the worker to `read_file` its exact `prompt-templates.md` section + line range from the table below (and for `vc-*`, `vf-check-*`, and `packager`, explicitly state `"Do NOT read _worker_tools.py"`):

  | Section | Worker Role(s) | Exact Line Range (`prompt-templates.md`) |
  | :--- | :--- | :--- |
  | `§0` | Board Reporting Protocol (reference for all workers) | `L5–L10` |
  | `§1` | `plot-analyst` | `L14–L31` |
  | `§1.5` | `packager` | `L35–L61` |
  | `§2` | `copywriter` | `L65–L106` |
  | `§3` | `script-matcher` / `sm-part-*` | `L110–L150` |
  | `§4` | `script-repairer` / `script-repairer-2..3` | `L154–L162` |
  | `§5` | `srt-helper` | `L166–L174` |
  | `§6` | `frame-checker` / `vc-*` / `vf-check-*` / `vf-recheck-final` | `L178–L199` |
  | `§7` | `vf-fix-*` | `L203–L256` |
  | `§8` | `render-qa` | `L260–L276` |
- Always specify `workspace="inherit"` so workers read and write files directly in the current workspace/task folder without creating extra repo clones.
- **Never reuse a killed worker's exact roster name**: killed roster names stay reserved within a swarm session. Always append a version or shard suffix when respawning (e.g. `frame-checker-2`, `copywriter-v2`, `vc-shard-1..3`, `vf-check-1..6`, `sm-part-1..4`).
- **Sandbox Delivery Protocol (Prevents `EOF` Deadlocks on Large JSON)**: Workers (`sm-part-*`, `copywriter`) must **never** generate a `>300`-line JSON/text file in `/tmp` or `scratch/`, read it back into LLM context via `read_file`, and re-emit it via `write_file` to an external `WORK_DIR` outside the workspace. When `WORK_DIR` is outside the workspace, instruct `sm-part-*` to write and Python-validate `script_part{k}.json` directly in a sandbox-writable path (e.g., `/tmp/narratoai_<run_id>/script_part{k}.json`) and report that absolute path on the board; the Coordinator then runs one `BypassSandbox: true` `merge-scripts` command to copy, merge, renumber, and validate directly into `<WORK_DIR>`.
- **Zero-Image Coordinator, `< 90k` Context Budget & Redundancy Hygiene**: **Never** call `read_file` on JPEG/PNG contact sheets, plugin Python source files, large external reference docs, full `plot_analysis.md`, full `narration_copy.txt`, full `vf_part_*.md`, or full `patch_*.json` files in the main Coordinator context (read only headers/summaries or rely on structured CLI metrics; keep peak context **`< 90k`**, ideally **`< 85k`**). Do not re-run `lint-packaging` or `audit-copy` if the worker already ran the exact command with the same inputs and reported `passed: true` / `100/100`. Always spawn fresh, zero-history visual workers (`Gemini 4 Neon (Medium)` by default, auto-escalating to `Gemini 4 Neon (High)` on hard shards/re-QA: `vc-*`, `vf-check-*`, `vf-fix-*`, `vf-recheck-final`, `render-qa`), consume concise CLI summaries (`slice-verify`, `plan-recheck`, `assemble-vf-report`, default compact CLI stdout), and never toggle Plan Mode once execution starts. At Checkpoint 2, whenever expected clips `> 120` or Coordinator context `> 80k`, save `<work_dir>/run_state.json` and prominently emit the `<work_dir>/phase_b_handoff.md` session-split prompt so Phase B stays `< 90k` tokens and `< 18` Coordinator turns.
- **Silent Batch Convergence (Two-Phase `swarm_wait`, Last-Sibling Monotonic `seq` Barrier & Batch-Scoped Monitor — Anti-30-Turn Plan-Review)**: Cap parallel worker batches at **`≤ 6` workers** (Stage 1 visual baseline: consolidate to **4–5 workers**, e.g. `vc-boundary`, `vc-overview-1..2`, `vc-annotate-1..2`; Stage 4B `slice-verify`: `--max-workers 6 --soft-max-sheets 8`; Stage 4C `plan-recheck`: `--max-workers 6` via LPT bin-packing):
  - **Two-Phase `swarm_wait` Iron Rule & 0-Worker Guard**: Never mix `read_board`, `swarm(kill)`, or `swarm(add)` with `swarm_wait` in the same turn, and never mix `read_board` with downstream `apply-patches` / `merge-scripts` in the same turn. Keep harvest (`read_board` + `swarm(kill)`), downstream CLI / next-batch spawn, and `schedule` + `swarm_wait(since=<last_seen_seq>)` in separate turns. **Never** call `swarm_wait` if all `swarm(add)` calls failed (0 active workers).
  - **Strict 2-Turn Worker Barrier**: In parallel batches (`vc-*`, `sm-part-*`, `vf-check-*`, `vf-fix-*`), the Coordinator injects `<batch_id>`, `K`, and `<batch_start_seq>` into every worker brief and arms `schedule(DurationSeconds=300, TimerCondition="any")` before `swarm_wait`. Each worker executes **Turn A**: `post_message("[shard-done] <batch_id> (k/K) <path>")` **ALONE** (never with `read_board` in the same turn); **Turn B**: `read_board(since=<batch_start_seq>, limit=100)` — counting terminal shard events as **`[shard-done]` OR `[blocker]`** across `1..K`, and ONLY the worker whose `[shard-done]` carries the highest `seq` once all `K` shards have terminated posts the single `@coordinator [batch-done] <batch_id> (<done_count>/<K>)` wakeup (errors still post `@coordinator [blocker]` immediately; single-worker stages post `@coordinator [done]`).
  - **Numbered Batch `monitor-<id>` & `schedule`-Backed Watchdogs**: Spawn a fresh numbered monitor (`monitor-s1`, `monitor-s4a`, `monitor-s4b`, `monitor-s4c` — never reuse killed `"monitor"`) on `Gemini 4 Hydrogen (Low)` with brief `"You are this swarm's stall monitor. Load the swarm_monitor skill and follow it. Post only to break a stall."` **only** during parallel multi-worker batches; `swarm(action="kill", name="monitor-<id>")` immediately before CP1/CP2/CP3 user waits and before single-process `render`. Before `swarm_wait` on single-worker stages, arm `schedule(DurationSeconds=60, TimerCondition="any")` for `vf-recheck-final` / `render-qa` (`180s` for `plot-analyst` / `packager` / `copywriter`). If any worker posts `[blocker]` or enters `waiting` within `< 90s` of spawn, immediately `read_board` to resolve it; if a single lightweight QA worker (`render-qa`, `vf-recheck-final`) stays `waiting` for `> 45s` with no board message, `kill` and respawn with explicit `post_message` instruction; if a `vf-fix-*` worker stays silent in `waiting` for `> 60s` with no post/patch OR exceeds `> 300s` active wall-clock time, `kill` and retry downgraded on `Gemini 4 Neon (Medium)`. Harvest all outputs and kill the completed batch + active `monitor-<id>` in 1 pass, keeping per-batch Coordinator turns to **1–2 turns**, total Phase B turns **`< 18`** (avoiding the 30-turn `[plan review due]` cache cold-recompute), and peak context **`< 90k` tokens**.
- **Lightweight Visual Sharding & Role Dictionary**: Never pass dozens of raw 2–9 MB PNGs or multi-thousand-line subtitle files to a single visual worker. Compress large PNGs first via `compress-images`, cap each visual worker at **`≤ 6–8` compact JPEG sheets** (`--format jpg --rows 6`, ~50–400 KB each) plus only its clip slice JSON (`vf_slice_k.json` with embedded `sheet_paths`, or `recheck_slice.json`), and attach lightweight character/actor lookup CSVs to **all** Stage 1 visual workers (including intro/outro boundary checkers) to prevent character-name typos.
- **Adaptive Script-Matching Sharding (Default 4 Shards for Long Episodes)**:
  - For episodes with **`> 3,000` narration chars or `> 150` expected clips**, `split-episode` defaults to **4 shards** (`sm-part-1..4`, ~50 clips each, keeping output compact and ~2–2.5 min per worker).
  - For medium episodes (`2,500–3,000` chars or `80–150` clips), use **2 shards** (`sm-part-1..2` via `--shards 2` or `--midpoint`).
  - Pass `--scene-cuts <work_dir>/scene_cuts.txt` to `split-episode` so each shard receives only its own `scene_cuts_part{k}.txt`, and pre-allocate 2–3 mutually exclusive 4–5s hook windows if Part 1 previews later scenes.
- **Copywriter Anti-Rewrite Discipline**: Give `copywriter` a `±7%` target word-count tolerance band; verify once via `audit-copy` and allow at most 1 localized `edit_file` pass rather than repeated full-file `write_file` rewrites.
- After a batch of workers finishes and their outputs are verified, call `swarm(action="kill", name=...)` to keep the roster clean.
