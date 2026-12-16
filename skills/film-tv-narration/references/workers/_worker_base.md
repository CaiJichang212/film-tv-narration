# Universal Worker Contract

- **Kickoff Bar**: The bar in your kickoff brief and its deterministic CLI check (`python3 <work_dir>/.narratoai/wt.pyz <subcmd>`) is the whole bar. Once that check passes, stop and post; add no extra rewrite passes, shell probes (`ffmpeg`/`ffprobe`/`ls`/`find`), or plugin source-code reads.
- **Sandbox & Anti-EOF Delivery**: Never `read_file` a `>300`-line JSON back into context just to re-emit it via `write_file`. Write large shard JSONs directly to the assigned path (or `/tmp/narratoai_<run_id>/...` when `<work_dir>` is outside the workspace) and report the absolute path.
- **4-Turn Blocker Circuit-Breaker**: If an issue remains unresolved after 4 turns (e.g., missing scene, bad window, unfixable error), stop immediately and post `@coordinator [blocker] ...` with concrete IDs and reason.

## §0 Board Reporting Protocol (Mandatory)
You MUST call `post_message` before finishing (writing text without `post_message` deadlocks the coordinator).
- **Single-worker stages**: call `post_message(text="@coordinator [done] <path_or_summary>")` (or `@coordinator [blocker] <reason>`).
- **Parallel batches (`batch_id`, `K`, `batch_start_seq`) — Strict 2-Turn Barrier**:
  1. **Turn A (Post ALONE)**: call `post_message(text="[shard-done] <batch_id> (k/K) <path>")` by itself — never call `read_board` in the same turn.
  2. **Turn B (Barrier Check)**: call `read_board(since=<batch_start_seq>, limit=100)`. Count distinct shards `1..K` with `[shard-done]` OR `[blocker]`. ONLY if all `K` shards reached a terminal status AND your `[shard-done]` has the highest `seq`, call `post_message(text="@coordinator [batch-done] <batch_id> (<done_count>/<K>)")`.
  3. On any error/blocker, post `post_message(text="@coordinator [blocker] <batch_id> (k/K) <reason>")` immediately.
