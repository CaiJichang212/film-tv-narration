# Fixed Gemini 4 Task-to-Model Routing

All orchestration, generation, and multimodal visual QA run on **Gemini 4** models only. **Claude** (`Claude Sonnet 5.5`, `Claude Opus 5.5`) and **`Gemini 4 Carbon`** are excluded by default unless explicitly requested by the user.

## Role-to-Model Table (1:1 with `references/workers/*.md`)

| Worker Template | Roster Name(s) | Target Model | Thinking Level |
| :--- | :--- | :--- | :--- |
| *(Coordinator)* | `coordinator` | `Orchestrator Gemini 4 Neon` | `High` |
| `srt-helper.md` | `srt-helper` | `Gemini 4 Hydrogen` | `Low` |
| `plot-analyst.md` | `plot-analyst` | `Gemini 4 Neon` | `High` |
| `packager.md` | `packager` | `Gemini 4 Neon` | `High` |
| `copywriter.md` | `copywriter` / `copywriter-v2` | `Gemini 4 Neon` | `High` |
| `script-matcher.md` | `script-matcher` / `sm-part-1..4` | `Gemini 4 Neon` | `Medium` |
| `script-repairer.md` | `script-repairer` (R1) / `-2..-3` (R2–3) | `Gemini 4 Hydrogen` → `Neon` | `Medium` → `High` |
| `visual-checker.md` | `vc-*`, `vf-check-*`, `vf-recheck-final` | `Gemini 4 Neon` | `Medium` (auto-`High` via `recommended_model` or `>15` clips / R2+) |
| `vf-fix.md` | `vf-fix-1..6` | `Gemini 4 Neon` | `Medium` (`>=80%`; `High` via `plan-recheck` `recommended_model`) |
| `render-qa.md` | `render-qa` / `render-qa-2` | `Gemini 4 Neon` | `Medium` (`High` on re-QA after `FAIL`) |

## Adaptive Escalation Rules
- Read `recommended_model` directly from `slice-verify` (Stage 4B) and `plan-recheck` (Stage 4C) JSON output.
- Stage 4C escalates `vf-fix-*` to `Gemini 4 Neon (High)` ONLY on prior-`Medium` Round 2+ failures or dense shards (`len(clip_ids) >= 5` + `footage_deficit_sec > 0`).
- Always spawn workers with `workspace="inherit"` and never reuse a killed worker's exact roster name (append `-2`, `-v2`, etc.).

## Model Discovery & Cost-Safe Fallback Ladder
Before spawning the first worker, call `swarm(action="models", all=true)` and match exact display names/IDs. On quota/capacity limits, `429`, or `PERMISSION_DENIED (403)`, fall back along this Gemini 4 ladder and inform the user:
- `Gemini 4 Neon (High)` → `Gemini 4 Neon (Medium)` → `Gemini 4 Hydrogen (High)`
- `Gemini 4 Neon (Medium)` → `Gemini 4 Hydrogen (High)` → `Gemini 4 Hydrogen (Medium)`
- `Gemini 4 Neon (Low)` → `Gemini 4 Hydrogen (Medium)`
- `Gemini 4 Hydrogen (High)` → `Gemini 4 Hydrogen (Medium)`
- `Gemini 4 Hydrogen (Medium)` → `Gemini 4 Neon (Low)`
- `Gemini 4 Hydrogen (Low)` → `Gemini 4 Hydrogen (Medium)`
- **429 Throttling**: If 6 parallel `Gemini 4 Neon` visual workers hit `429`, lower batch concurrency to `3–4` (or route standard `Medium` shards to `Gemini 4 Hydrogen (High)` while keeping `Gemini 4 Neon (High)` on hard shards).
