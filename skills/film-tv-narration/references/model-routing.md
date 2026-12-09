# Fixed Task-to-Model Routing Matrix

This plugin enforces fixed, cost-effective task-level model assignment across Antigravity's **Gemini 4 Hydrogen**, **Gemini 4 Neon**, **Orchestrator Gemini 4 Neon**, and **Claude Sonnet 5.5** models with explicit **Low / Medium / High** thinking levels. Expensive tiers (`Claude Opus 5.5` and `Gemini 4 Carbon`) are intentionally excluded from default routing.

## Model & Thinking Level Assignment Table

| Workflow Stage | Worker Roster Name | Fixed Target Model | Thinking Level | Why This Model & Level |
| :--- | :--- | :--- | :--- | :--- |
| Coordinator / Orchestration | `coordinator` (current turn) | `Orchestrator Gemini 4 Neon` | `High` | Global workflow orchestration, CLI coordination, and checkpoint decisions |
| Subtitle Correction & Translation | `srt-helper` | `Gemini 4 Hydrogen` | `Low` | Fast, low-cost high-throughput batch SRT cleanup and translation |
| Keyframe Multimodal Inspection | `frame-checker` | `Gemini 4 Neon` | `Low` | Fast native multimodal vision for verifying sampled frames and ad/intro boundaries |
| Plot Analysis & Web Synthesis | `plot-analyst` | `Gemini 4 Neon` | `High` | Deep long-context reasoning over multi-episode subtitles + Antigravity `search_web` context |
| Narration Copywriting | `copywriter` | `Claude Sonnet 5.5` | `High` | High-quality narrative hooks, pacing, and literary expression without Opus cost |
| Segment Planning & Script Matching | `script-matcher` | `Claude Sonnet 5.5` | `Medium` | Strong structured JSON compliance, timestamp alignment, and OST ratio accuracy |
| Script Validation Repair (Round 1) | `script-repairer` | `Gemini 4 Hydrogen` | `Medium` | Fast targeted JSON/timestamp fixes from deterministic validation errors |
| Script Validation Repair (Round 2–3) | `script-matcher` | `Claude Sonnet 5.5` | `High` | Escalation for complex multi-clip overlap or pacing re-splits |

## Discovery & Exact Name Matching

Before spawning the first worker in a conversation:
1. Call `swarm(action="models", all=true)`.
2. Match each fixed target model and thinking level above against the returned model identifiers / display names (e.g. `Gemini 4 Hydrogen (Low)`, `Gemini 4 Hydrogen (Medium)`, `Gemini 4 Neon (Low)`, `Gemini 4 Neon (High)`, `Claude Sonnet 5.5 (Medium)`, `Claude Sonnet 5.5 (High)`).
3. Pass that exact model name to `swarm(action="add", name=..., model=..., workspace="inherit", brief=...)`.
4. Do **not** upgrade to `Claude Opus 5.5` or `Gemini 4 Carbon` unless the user explicitly requests it. If a designated model hits quota/capacity limits or account-tier `PERMISSION_DENIED (403)`, follow this cost-safe fallback order and inform the user:
   - `Claude Sonnet 5.5 (High)` -> `Gemini 4 Neon (High)`
   - `Claude Sonnet 5.5 (Medium)` -> `Gemini 4 Neon (Medium)`
   - `Gemini 4 Neon (High)` -> `Claude Sonnet 5.5 (Medium)` -> `Gemini 4 Neon (Medium)`
   - `Gemini 4 Neon (Low)` -> `Gemini 4 Hydrogen (Medium)`
   - `Gemini 4 Hydrogen (Medium)` -> `Gemini 4 Neon (Low)`
   - `Gemini 4 Hydrogen (Low)` -> `Gemini 4 Hydrogen (Medium)`

## Worker Lifecycle Hygiene & Sharding Rules

- Keep briefs self-contained: include input file paths, exact output file path, and the relevant prompt template section from `prompt-templates.md`.
- Always specify `workspace="inherit"` so workers read and write files directly in the current workspace/task folder without creating extra repo clones.
- **Never reuse a killed worker's exact roster name**: killed roster names stay reserved within a swarm session. Always append a version or shard suffix when respawning (e.g. `frame-checker-2`, `copywriter-v2`, `vc-shard-1..3`, `vf-check-1..3`, `sm-part-1..2`).
- **Lightweight Visual Sharding**: Never pass dozens of raw 2–3 MB PNGs or multi-thousand-line subtitle files to a single visual worker (causes context/timeout stalls). Cap each visual worker at **`≤ 6–8` compact JPEG sheets** (`--format jpg --rows 6`, ~150–400 KB each) plus only its clip JSON slice or short annotation notes.
- **Half-Episode Script-Matching Sharding**: For long episodes (`> 2,500` copy chars or `> 80` expected clips), partition copy, subtitles, and visual notes strictly at the midpoint timestamp into `sm-part-1` and `sm-part-2` (`Claude Sonnet 5.5 (Medium)`) to prevent single-pass EOF drops, then merge and renumber `_id` deterministically before `validate-script`.
- After a worker finishes and its output file is verified, call `swarm(action="kill", name=...)` to keep the roster clean.
