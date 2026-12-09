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

- Keep briefs self-contained: include input file paths, exact output file path, and the relevant prompt template section from `prompt-templates.md`.
- Always specify `workspace="inherit"` so workers read and write files directly in the current workspace/task folder without creating extra repo clones.
- **Never reuse a killed worker's exact roster name**: killed roster names stay reserved within a swarm session. Always append a version or shard suffix when respawning (e.g. `frame-checker-2`, `copywriter-v2`, `vc-shard-1..3`, `vf-check-1..3`, `sm-part-1..2`).
- **Zero-Image Coordinator & Cache Hygiene**: **Never** call `read_file` on JPEG/PNG contact sheets directly in the main Coordinator context. Reading dozens of sheets into Coordinator history bloats context past 300k tokens and causes 5-minute `stream idle timeout` failures in Stage 4C and Stage 5. Always spawn fresh, zero-history `Gemini 4 Neon (Low)` workers (`vf-check-*`, `vf-fix-*`, `vf-recheck-final`, `render-qa`) and kill them immediately after collecting their concise text/JSON output. Avoid toggling Plan Mode between Checkpoints once execution has started so the Coordinator prompt cache stays warm.
- **Lightweight Visual Sharding**: Never pass dozens of raw 2–3 MB PNGs or multi-thousand-line subtitle files to a single visual worker (causes context/timeout stalls). Cap each visual worker at **`≤ 6–8` compact JPEG sheets** (`--format jpg --rows 6`, ~150–400 KB each) plus only its clip JSON slice (generated by `slice-verify`) or short annotation notes.
- **Half-Episode Script-Matching Sharding**: For long episodes (`> 2,500` copy chars or `> 80` expected clips), run `split-episode` to partition copy and subtitles cleanly at the midpoint timestamp into `sm-part-1` and `sm-part-2` (`Gemini 4 Neon (Medium)`), then combine and validate in one command via `merge-scripts --subtitles ... --narration-copy ... --validated-output ...`.
- After a worker finishes and its output file is verified, call `swarm(action="kill", name=...)` to keep the roster clean.
