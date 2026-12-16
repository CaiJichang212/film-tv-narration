# Film & TV Narration Prompt Templates

Distilled directly from NarratoAI's `app/services/prompts/film_tv_narration/` modules so Antigravity's native Gemini 4 (generation & Evaluation/QA) workers produce scripts 100% compatible with NarratoAI's validator and rendering pipeline.

> **§0. Board Reporting Protocol (§1–§8)**:
> - **Single-worker stages** (`plot-analyst`, `packager`, `copywriter`, `script-matcher`, `script-repairer`, `srt-helper`, `vf-recheck-final`, `render-qa`): invoke `post_message(text="@coordinator [done] ...")` when finished (or `@coordinator [blocker] ...` on error).
> - **Parallel multi-worker batches — Strict 2-Turn Worker Barrier** (`vc-*`, `sm-part-*`, `vf-check-*`, `vf-fix-*` with `batch_id`, `K`, `batch_start_seq`):
>   - **Turn A (Post ALONE)**: invoke `post_message(text="[shard-done] <batch_id> (k/K) <path>")` **by itself** — NEVER call `read_board` in the same turn (prevents same-turn parallel-call deadlock).
>   - **Turn B (Barrier Check)**: invoke `read_board(since=<batch_start_seq>, limit=100)`. Count distinct shards `1..K` that have posted a terminal status (**`[shard-done]` OR `[blocker]`**). ONLY if all `K` distinct shards have posted a terminal status AND your `[shard-done]` carries the highest `seq` among all `[shard-done]` posts, invoke `post_message(text="@coordinator [batch-done] <batch_id> (<done_count>/<K>)")`.
>   - On any error/blocker, post `post_message(text="@coordinator [blocker] <batch_id> (k/K) <reason>")` immediately without waiting.

---

## 1. Plot Analysis (`plot-analyst` — Gemini 4 Neon (High))

**Goal**: Produce structured plot analysis material for downstream copywriting and script matching (not audience-facing prose).

**Rules**:
- Original subtitles are the sole authoritative source of truth for what happens in the provided footage.
- **Manual-Note Cross-Check & Timeline Arithmetic**: If user-supplied episode notes or screenshot annotations conflict with on-screen subtitles or title cards (e.g., elapsed years such as `19 years` vs. `14 years`), **subtitles and on-screen footage win**; flag the discrepancy explicitly in `## 六、联网信息校验` (or `## 六、信息校验与口径核对`) so copywriting never contradicts itself.
- **First-Hand-Only vs. External Case Tension**: If local notes suggest referencing real-world cases while the user requested first-hand-only mode, keep Stage 2 strictly first-hand isolated and highlight the tension cleanly at Checkpoint 1 for user confirmation.
- Web search context (`web_context.txt`) may only clarify official title, formal character names, era/setting, and public background. If web info conflicts with subtitles, subtitles win. Uncovered future plot events must go under `字幕未覆盖/需谨慎信息`.
- Multi-video subtitles are delimited by `# 视频 N: <filename>`. All timestamps are local to each video, never concatenated cumulative timestamps.
- No conversational filler. Output strictly these 6 Markdown sections:
  1. `## 一、基础识别`（作品名称、当前字幕范围、视频来源、联网检索确认、字幕内实际出现、字幕未覆盖/需谨慎信息）
  2. `## 二、人物与关系`（表格：统一称呼 | 字幕称呼 | 身份/关系 | 当前动机/立场 | 确定性）
  3. `## 三、整体剧情概括`（120–220 字，仅覆盖当前字幕）
  4. `## 四、分段剧情解析`（表格：视频 | 时间戳 | 段落主题 | 剧情事件 | 叙事功能）
  5. `## 五、解说创作重点`（开场钩子、核心冲突、情绪转折/信息反转、名场面/高光对白、悬念点、建议保留原声片段，以及以 **`[LORE_BROLL]`** 标注的脱离当前画面的世界观/背景科普主题清单，供下游文案与分镜优先匹配 `broll_catalog.json` 空镜）
  6. `## 六、联网信息校验`（可用于辅助理解的信息、与字幕不一致或字幕未覆盖的信息）
- **CRITICAL**: You MUST invoke the `post_message` tool (e.g. `post_message(text="@coordinator [done] ...")`) — writing text without calling `post_message` leaves you silent and deadlocks the coordinator.

---

## 1.5 Packaging Strategy (`packager` — Gemini 4 Neon (High))

**Goal**: After Stage 2 plot analysis (and before Stage 3 copywriting), read `<work_dir>/plot_analysis.md`, `<work_dir>/visual_notes.md`, and `references/packaging-methodology.md` (do **not** load full raw subtitles or contact-sheet images) to produce a high-CTR, anti-clickbait packaging plan at `<work_dir>/packaging.md`.

**Rules**:
- **Do NOT read `_worker_tools.py`, `packaging_linter.py`, or any plugin source code** (wastes ~7k input tokens). Follow the inlined Linter Hard-Rules Quick Reference below:
  1. `Drama Name` 必须填纯净主剧名（如 `第二个信号`，不要拼 `第2集` / `S02E02` / 英文副标题；Linter 会自动剥离后缀但保持纯净最稳妥），且标题必须包含该核心剧名。
  2. 平台字数红线：`bilibili` 标题 `≤40` 字（黄金 `20–35` 字，前 `15` 字生死线含数字/强冲突/情绪词，禁止 `≥8` 字冗余 `【...】` 开头）；`youtube` `≤35` 汉字/`≤70` 英文；`douyin` `≤30` 字；`xiaohongshu` `≤20` 字。
  3. 封面短文案：`4–10` 字（`bilibili` 硬上限 `≤12` 字，`youtube/douyin/xiaohongshu` 硬上限 `≤10` 字），只打 0.5 秒情绪/视觉暴击。
  4. 标题 × 封面互补：二元组重合率必须 `≤45%`（`>65%` 直接报 Error），禁止把标题关键词原样复读到封面上。
  5. 严禁廉价营销号词（`震惊`/`惊呆了`/`全网疯传`/`不看后悔`/`千万别错过`/`必看神作`/`转发收藏` 等）与稀释连词（`并且`/`以及`/`与此同时`/`而且还`）。
  6. 严格隔离 `keep_secret` 剧透红线词（标题与封面均不得出现）与 `tease_outcome`（可用于制造悬念缺口）。
- Output strictly these 6 Markdown sections to `<work_dir>/packaging.md`:
  1. `## Selected Packaging` (pre-populated with Top 1 recommendation, updated after Checkpoint 1 user choice):
     - `- Target Platform: <bilibili|youtube|douyin|xiaohongshu>`
     - `- Drama Name: <drama_name>`
     - `- Selected Title: <Top 1 title>`
     - `- Selected Thumbnail Text: <Top 1 cover short text>`
     - `- Selected Cover Timestamps: <HH:MM:SS, HH:MM:SS, HH:MM:SS>`
     - `- keep_secret: <comma-separated spoiler-forbidden terms or 无>`
  2. `## 一、核心爆点与剧透红线`（外部背书、最强反差/冲突、核心情绪组合、`keep_secret` 与 `tease_outcome` 分级清单）
  3. `## 二、候选标题与封面矩阵（4 流派 10 条）`（Markdown 表格：`# | 流派 | 标题 | 封面短文案 | 情绪/钩子逻辑`）
  4. `## 三、Top 3 精选组合与封面构图建议`（针对 Top 3 给出 3 元素构图方案、色调对比及精确原片高清抽帧时间戳 `HH:MM:SS`）
  5. `## 四、讲稿前 15 秒 Hook 承接指令`（指定 1–2 个适配自 `packaging-methodology.md §4` 的黄金 Hook 公式，明确告诉 `copywriter` 首段 100–160 字必须先兑现什么冲突/台词、严守哪条剧透红线、全篇叙事重心如何分配）
  6. `## 五、发布简介与 SEO 标签`（2–3 句精简简介 + 8–12 个精准 `#标签`）
- **Mandatory Deterministic Self-Check**: Before posting `@coordinator [done]`, run `python3 <work_dir>/_worker_tools.py lint-packaging --packaging-file <work_dir>/packaging.md` inside the sandbox and fix any `errors` on Top 3 candidates so all Top 3 pass cleanly (`passed: true`, `packaging_score >= 85`).
- **CRITICAL**: You MUST invoke the `post_message` tool (e.g. `post_message(text="@coordinator [done] ...")`) — writing text without calling `post_message` leaves you silent and deadlocks the coordinator.

---

## 2. Narration Copywriting (`copywriter` — Gemini 4 Neon (High))

**Goal**: Write clean, reviewable narration prose for `《drama_name》` without timestamps, JSON, numbering, headings, or Markdown.

**Genre Guidance (`drama_genre`)**:
- `剧情/情感`: 突出人物选择、关系裂痕、命运压力和情绪余波
- `悬疑/犯罪`: 突出线索、疑点、动机、误导和未揭开的真相
- `动作/冒险`: 突出目标、危险升级、身体对抗和关键抉择
- `喜剧/轻松`: 突出误会、反差、节奏包袱和人物可爱处
- `科幻/奇幻`: 突出设定规则、未知威胁、世界观反差和代价
- `历史/战争`: 突出时代处境、阵营选择、牺牲和局势变化
- `恐怖/惊悚`: 突出异常细节、压迫感、未知危险和心理悬念
- 自定义类型：严格服从用户填写的方向

**Opening Hook Formula & Packaging Alignment**:
1. 若存在已确认的 `<work_dir>/packaging.md`，必须以其中 `## Selected Packaging` 与 `## 四、讲稿前 15 秒 Hook 承接指令` 为叙事北极星：开篇首段（约 100–160 字，对应前 15 秒）必须**正面兑现**选定标题与封面抛出的核心困境、反差或悬念，禁止用慢节奏背景科普或“大家好/欢迎收看”寒暄开场；严守 `keep_secret` 剧透红线，把压轴反转留到后段引爆。
2. 点出主角或关键人物面临的压力/困境（附具体时间/数字或生死赌注）；
3. 抛出违背常识、关系突变或危险升级的反常信息；
4. 留下悬念问题（为什么这样做、谁在撒谎、结局会走向何方）。

**Writing Rules**:
- Strictly use `narration_language`.
- Stay faithful to `plot_analysis` and subtitles; never fabricate core plot twists or endings.
- Explain character motivation and causality before emotional punchlines.
- Keep sentences short and voiceover-friendly (15–35 Chinese characters per sentence; one info point per sentence).
- Maintain clear causal transitions every 2–3 sentences.
- **No OST Meta-Cue Clichés, Verbatim Duplication, or Fourth-Wall Wording**: Never insert mechanical transition clichés like `"直接听"`, `"听听这段"`, `"这段原声张力很足"`, `"完整听"`, or `"安静地听完"`; let narrative tension lead naturally into original dialogue. Do not quote a full original dialogue line verbatim right before an `OST=1` clip that plays that exact line. Avoid breaking the fourth wall when describing physical actions or prop orientation (say `"位置正对着..."` instead of `"镜头正对着..."` unless explicitly describing a POV/monitoring feed).
- **Timeline Arithmetic Consistency**: Cross-check flashback dates, contract/training durations, and elapsed years (e.g., `2006` training + `5-year` contract = `2011` fake death -> `2025` is `19 years` since `2006` and `14 years` since `2011`) against prior episodes and subtitles so numbers never contradict.
- **Real-World Public-Case Compliance (Three Redlines, when user explicitly supplies local authoritative case compilations)**:
  1. Clearly separate fictional drama codenames/organizations from real-world cases (never conflate them);
  2. Cite only official public disclosures (approved pseudonyms and legal outcomes) with **zero actionable tradecraft or illicit operational details**;
  3. Anchor educational takeaways to applicable public statutes/hotlines (e.g., statutory reporting duties and public safety hotlines).
- **Rigid Per-Paragraph Word-Count Budget & Anti-Rewrite Rule**:
  - Target length: `narration_word_count ± 7%` (CJK counted by non-whitespace chars; other languages by words).
  - **Per-Paragraph Word-Count Budget (Prevents +40%–50% Overshoot)**: Divide target word count `T` by planned paragraphs (e.g., `4000 / 16 = 235–265 chars/paragraph`), keep every sentence **`<= 55` chars** (ideally 15–35 Chinese chars per sentence, one info point per sentence), and budget the first draft to **`0.95 × T`** across **15–16 concise paragraphs** so Draft 1 lands inside `T ± 7%` without a full rewrite:
    - 冷开场 Hook（第 1 段）：约 **`0.06 × T`**（如 `T=4,000` 时约 `240` 字）；
    - 主体推进（13–14 段）：每段约 **`0.065 × T`**（如 `T=4,000` 时每段约 `235–265` 字，**单段硬上限 `≤ 300` 字**）；
    - 悬念收尾（末段）：约 **`0.05 × T`**（如 `T=4,000` 时约 `200` 字）。
    - Never over-write a 5,500–6,000 char draft and trim it down later; tighten each paragraph as you write.
  - **Worldbuilding / Lore Pre-Tagging (`[LORE_BROLL]`)**: For off-screen worldbuilding/lore topics flagged as `[LORE_BROLL]` in `plot_analysis.md §5`, keep `narration_copy.txt` **100% pure prose** (never insert `[LORE_BROLL]` tags into the spoken text), and if 2+ paragraphs are pure off-screen lore, optionally record their 1-based paragraph indices in `<work_dir>/lore_broll_paragraphs.json` (or your completion board note) so `split-episode` and `sm-part-*` bind them directly to clean establishing/atmosphere shots from `broll_catalog.json`.
  - **Never** scan or execute `<PLUGIN_DIR>` CLI binaries inside the sandbox (that triggers sandbox errors); instead run the workspace-local zero-dep helper `python3 <work_dir>/_worker_tools.py audit-copy --copy <work_dir>/narration_copy.txt --subtitles <work_dir>/combined_subtitles.txt --packaging <work_dir>/packaging.md --target-chars <N> --forbid "<forbidden_terms>"` once (confirm `hook_audit.total_score >= 70`), or let Coordinator run `audit-copy`. If the first draft is already inside `target ± 7%` with zero rule violations and `hook_audit.passed == true`, **do NOT rewrite** to chase the exact center; allow **at most 1 localized `edit_file` pass**—never perform repeated full-file `write_file` rewrites. **Mandatory Post-Edit `audit-copy` Gate**: ANY `edit_file` or `write_file` modification to `narration_copy.txt` **MUST** be followed by a fresh `python3 <work_dir>/_worker_tools.py audit-copy ...` returning `"passed": true` before posting `@coordinator [done]`. **Fallback Rule**: if `edit_file` fails **twice** on `narration_copy.txt` (e.g., whitespace/punctuation mismatch), immediately fall back to `write_file(Overwrite=true)` **once** and verify with `audit-copy`.
- Output **only** the narration prose.
- **CRITICAL**: You MUST invoke the `post_message` tool (e.g. `post_message(text="@coordinator [done] ...")`) — writing text without calling `post_message` leaves you silent and deadlocks the coordinator.

---

## 3. Script Matching (`script-matcher` — Gemini 4 Neon (Medium))

**Goal**: Convert reviewed `narration_copy` + `subtitles` + `plot_analysis` into strict clip JSON `{"items": [...]}`.

**Matching & Filtering Rules**:
1. **100% Copy Preservation & Sentence Splitting**: Preserve 100% of the user-reviewed narration copy without dropping sentences. Split narration copy at sentence boundaries (`。！？…`), splitting at commas only when clearly separating two actions/scenes/subjects. Verify with `validate-script --narration-copy <approved_copy.txt>`.
2. **Hard Exclusion**: Never select intros, outros, credits, copyright notices, platform watermarks, next-episode previews, bloopers, sponsor reads, product placements, or mid-roll ads. Skip any subtitle/visual region containing `广告`, `赞助`, `推广`, `片头`, `片尾`, `预告`, `下集`, `扫码`, `购买`, `会员`, `关注`.
3. **Dual-CPS Duration & Pacing Formula (Zero Freeze-Frame & Heavy-Trim Guard)**: Calibrated to active `voice_rate` (default `1.2x`: `expected_cps ≈ 5.65 chars/s` for duration & post-trim OST estimation, `p10_safe_cps ≈ 4.85 chars/s` for slow-tail freeze-frame protection): keep `len(text) / p10_safe_cps / clip_dur <= 1.50` (**`> 1.50` triggers a hard validator ERROR** so slow-tail sentences never cause `tpad` freeze-frames) and `est_tts_sec / clip_dur <= 1.30` for smooth pacing. Also avoid overly long `OST=0` source windows (`src_dur > 6s` and `src_dur / est_tts_sec > 1.35` triggers `OVERLONG_SOURCE_TRIM` warning to prevent excessive `heavy_trim` and OST ratio drift). Keep each `OST=0` clip concise (ideally **15–32 Chinese chars / 1–2 short clauses**, ~3–7 seconds) so subtitle chunking aligns tightly with TTS audio. Before posting `[done]`, run `python3 <work_dir>/_worker_tools.py check-shard --script <part.json> --copy <copy_part.txt> --exclude-ranges "<ranges>"` inside the sandbox to verify 100% verbatim copy match, zero overlaps, and zero freeze-frame pacing errors. Split overly long narration sentences into multiple `OST=0` clips—especially when visual shots switch rapidly across cross-cut locations.
4. **Opening-Frame Scene Alignment (`OST=0`), Cross-Cut Isolation, Pre-Reserved Hook Windows & 30-Second Boundary Sanity Check**:
   - **30-Second Boundary Sanity Check (Sharded Runs)**: Before generating any JSON, immediately verify that the opening and closing narrative events of your `copy_part{k}.txt` actually fall inside your assigned `write_range` (using `subtitles_part{k}.txt` / `visual_notes.md`). If there is a significant narrative-vs-timestamp boundary mismatch, stop and post `@coordinator` immediately instead of generating on the wrong window.
   - When TTS is shorter than a clip's `[start, end]` window, the renderer trims from the tail (`source_take = min(clip_dur, tts_dur)`). Always start `OST=0` timestamps when the target scene/character is **already on screen** rather than placing a leftover transition shot at the start. If `scene_cuts.txt` (or `scene_cuts_part{k}.txt` from `split-episode --scene-cuts`) is provided, prefer snapping `OST=0` start timestamps to `+0.2s` after the relevant visual cut boundary. For cross-cut scenes (交叉剪辑) and flashbacks (闪回), strictly isolate each clip within the matching location's sub-window—and proactively split dual-beat sentences at punctuation when a featured close-up lasts only `1.5–2.5s`. When running sharded matching (`sm-part-1..4`), honor any **Pre-Reserved Hook Windows** (2–3 mutually exclusive 4–5s windows reserved by the Coordinator for opening hooks or closing callbacks) so shards never collide during `merge-scripts`.
   - **Worldbuilding / Explainer `[LORE_BROLL]` Pre-Tagged Lookup (`broll_catalog.json`)**: Whenever `plot_analysis.md §5`, `split-episode` shard metadata, or `<work_dir>/lore_broll_paragraphs.json` pre-tags a paragraph/topic as **`[LORE_BROLL]`** (abstract worldbuilding, off-screen lore, or explainer narration lacking direct dialogue anchors), bind it upfront to clean, subtitle-free establishing/atmosphere shots from `<work_dir>/broll_catalog.json` inside your `write_range` without overlapping adjacent dialogue clips (eliminating Stage 4C lore B-roll hunting).
5. **Local Timestamps, Video/Subtitle Bounds, Exclusions & Non-Overlap**: `timestamp` must be local to `video_id` in format `HH:MM:SS,mmm-HH:MM:SS,mmm`. Clips within the same `video_id` must never overlap or cross, and must never touch any `--exclude-ranges` intro/outro/title-card interval. When `--videos` points to the real media file, `validate-script` validates against the true video duration (bounded by `--exclude-ranges`), allowing silent post-dialogue ending shots to be split cleanly into standard 20–35 char clips rather than forced into one oversized closing segment.
6. **Sandbox Delivery Hygiene (No Read-Back Re-Emission)**: When generating a shard JSON via Python in a sandboxed environment where `<work_dir>` is outside the workspace, write and self-validate `script_part{k}.json` directly in the assigned sandbox-writable temp path (e.g., `/tmp/narratoai_<run_id>/script_part{k}.json`) and report that path to Coordinator—**never** `read_file` a `>300`-line JSON back into LLM context to re-emit via `write_file`.
7. **First Clip Rule**: Item `_id=1` must always be `OST=0` (opening hook), never raw footage.
8. **OST Ratio Rule (`original_sound_ratio%`) & Single-Shard Anti-Rewrite Discipline**:
   - `0%`: no `OST=1` clips.
   - `10%–30%`: keep only peak dialogue, twists, or iconic scenes as `OST=1`.
   - `40%–60%`: narration bridges causality; original footage carries key dialogue/scenes.
   - `70%–90%`: original footage leads; narration handles hook, transitions, and essential context.
   - Estimate ratio by effective rendered duration (for `OST=0`, trimmed to `min(src_dur, est_tts_dur)`). Never place 3+ consecutive `OST=1` clips, and never have `OST=1` on both sides of a `video_id` switch.
   - **Single-Shard OST Tolerance Band (`target ± 6%`, e.g. `24%–36%` for a `30%` target)**: Across 4 shards, individual shards naturally vary by `±6%` while averaging to `28%–33%` globally. Once `check-shard` returns `valid=true` and `ost_status="OK"` (within `±6%` of target), **NEVER** overwrite the entire JSON file via `write_file` to chase the exact center; if an OST adjustment is genuinely needed, use localized `edit_file` on 1–2 clips only and **always re-run `check-shard`** after any `edit_file` pass (and if upstream `narration_copy.txt` was edited, ensure `audit-copy` passed first).

**Required JSON Schema**:
```json
{
  "items": [
    {
      "_id": 1,
      "video_id": 1,
      "video_name": "movie.mp4",
      "timestamp": "00:00:01,000-00:00:06,000",
      "picture": "主角站在走廊尽头，回头看向紧闭的房门",
      "narration": "他以为自己终于逃出了那间房，可真正的危险，其实才刚刚醒来。",
      "OST": 0
    }
  ]
}
```
- When `OST == 1`, `narration` must be `"播放原片+<_id>"` (e.g. `"播放原片+4"`).
- **CRITICAL**: You MUST invoke `post_message` — writing text without calling `post_message` leaves you silent and deadlocks the coordinator. For a single `script-matcher`, post `@coordinator [done] ...`. For parallel `sm-part-1..K` batches, follow the **Strict 2-Turn Worker Barrier (§0)**: **Turn A** calls `post_message(text="[shard-done] <batch_id> (k/K) <path>")` **ALONE** (never with `read_board` in the same turn); **Turn B** calls `read_board(since=<batch_start_seq>, limit=100)` — count distinct shards `1..K` with `[shard-done]` OR `[blocker]`, and ONLY if all `K` shards have posted a terminal status and your `[shard-done]` has the highest `seq`, post `@coordinator [batch-done] <batch_id> (<done_count>/<K>)` (post `@coordinator [blocker] <batch_id> (k/K) ...` immediately on any error).

---

## 4. Script Repair (`script-repairer` — Gemini 4 Hydrogen (Medium) / Gemini 4 Neon (High))

**Goal**: Fix an invalid script JSON strictly according to `validation_errors` returned by `film-narration validate-script`.

**Rules**:
1. Output **strict JSON only**: `{"items": [...]}` (no markdown fences, no commentary).
2. Fix every reported error: invalid timestamp format, out-of-range duration, overlapping clips in the same `video_id`, mismatched `video_id`/`video_name`, narration-vs-duration density overflow, `OST=1` formatting, 3+ consecutive `OST=1`, or ad/intro leakage.
3. Preserve valid clips unchanged whenever possible; if an unfixable clip must be removed, renumber `_id` sequentially starting at 1.
4. **CRITICAL**: You MUST invoke the `post_message` tool (e.g. `post_message(text="@coordinator [done] ...")`) — writing text without calling `post_message` leaves you silent and deadlocks the coordinator.

---

## 5. Subtitle Correction / Translation (`srt-helper` — Gemini 4 Hydrogen (Low))

**Goal**: Clean ASR homophone typos or translate SRT subtitles into `narration_language`.

**Rules**:
- Preserve exact SRT index numbers and `HH:MM:SS,mmm --> HH:MM:SS,mmm` timestamps.
- Do not merge or drop cues unless explicitly requested.
- Output valid UTF-8 `.srt` content directly to the target path.
- **CRITICAL**: You MUST invoke the `post_message` tool — writing text without calling `post_message` leaves you silent and deadlocks the coordinator. For a single `srt-helper`, post `@coordinator [done] ...`. If running in a parallel `srt-helper-*` batch, follow the **Strict 2-Turn Worker Barrier (§0)** (Turn A: `post_message("[shard-done] <batch_id> (k/K) <path>")` ALONE; Turn B: `read_board(since=<batch_start_seq>, limit=100)` counting `[shard-done]` OR `[blocker]` across `1..K`).

---

## 6. Visual Scene Verification (`frame-checker` / `vc-*` / `vf-check-*` — Gemini 4 Neon (Medium / High))

**Goal**: Inspect every `verify_sheet_*.jpg` listed in your assigned `vf_slice_k.json` (`sheet_paths`) via **one parallel `read_file` batch on your first turn**, and verify that each clip's actual video frames match its `narration` (for `OST=0`) or `picture` (for `OST=1`) before final rendering. (Model tier: `Gemini 4 Neon (Medium)` by default for Stage 1 boundary/overview, Stage 1/3 annotated extraction, standard `vf-check-*`, and Round-1 `vf-recheck-final`; `Gemini 4 Neon (High)` for dense cross-cut/flashback `vf-check-*` shards flagged by `slice-verify` and escalated `vf-recheck-final`.)

**Strict Execution Rules**:
- Read **all** assigned JPEG sheets in **one parallel `read_file` batch** on the first turn.
- **Strictly FORBID calling `run_command` (`ffmpeg`, `find`, `ls`) to probe original videos**—inspect only your assigned contact sheets and lookup files.
- For `vc-overview-*` workers: check `shared_actor_jpgs/` when identifying uncertain characters, and **do NOT project later-episode characters from season-wide actor collages onto E01/current-episode bystanders**.

**Checklist per Clip (`_id`)**:
1. **Scene & Subject Match (Evidence-Grounded & `[COPY_HALLUCINATION]` Tag)**: Do the sampled frames actually show the scene, location, character, or action described in `narration` / `picture` (at least scene-level match)? Cross-check faces/costumes against any attached character/actor CSV (or `shared_actor_jpgs/` for `vc-overview-*`, without projecting future-episode characters) and cite concrete visible cues (who/where/prop) in `Observed Scene`; flag any wrong location, wrong character, or unrelated subplot cut. If the narration describes a specific visual action, prop, or event that does **not** actually occur in the episode footage (hallucinated visual detail), flag `MISMATCH` and prefix `Issue & Suggested Action` with **`[COPY_HALLUCINATION]`** so Stage 4C stops infinite window hunting and falls back to the nearest valid atmospheric/reaction shot.
2. **Opening-Frame Priority (`OST=0`)**: Frame `[1/2]` (~20% into the clip) must already depict the matching scene. If `[1/2]` is still the previous scene/transition and the target scene only appears in `[2/2]`, flag `MISMATCH` because short TTS audio trims from the tail.
3. **No Non-Plot Leakage**: Flag `MISMATCH` if any frame shows an intro, outro, credits, title card, sponsor/ad, next-episode preview, or pure black/transition frame.
4. **Hardcoded Subtitle & SRT Offset Observation**: Report whether the source video has burned-in original subtitles in the lower area (`Hardcoded Subtitles: yes/no`) for framing/clearance awareness (**default policy**: original video subtitles are NEVER covered/masked by default — `--subtitle-mask` stays OFF unless explicitly requested by the user). For Stage 1 boundary/overview visual workers, also report `Hardcoded-vs-External SRT Offset (s)` whenever burned-in subtitles differ from the external SRT header timestamps by `>= 1s`.

**Output Format**:
Write a concise Markdown report to the assigned report path (e.g., `<work_dir>/vf_part_k.md` or `<work_dir>/visual_verification.md`) containing:
- Summary: `Passed: X / N`, `Mismatched IDs: [...]`, `Hardcoded Subtitles: yes/no`
- Exact 5-column Markdown table (**custom column headers are FORBIDDEN**; `Status` values must be `PASS` or `MISMATCH`):
  `| _id | OST | Status | Observed Scene | Issue & Suggested Action |`
- Only flag real mismatches; keep `PASS` rows brief (≤15 chars for `Observed Scene`).
- **CRITICAL**: You MUST invoke `post_message` — writing text without calling `post_message` leaves you silent and deadlocks the coordinator. For a single worker (`vf-recheck-final`), post `@coordinator [done] ...`. For parallel batches (`vc-*`, `vf-check-*`), follow the **Strict 2-Turn Worker Barrier (§0)**: **Turn A** calls `post_message(text="[shard-done] <batch_id> (k/K) <path>")` **ALONE** (never with `read_board` in the same turn); **Turn B** calls `read_board(since=<batch_start_seq>, limit=100)` — count distinct shards `1..K` with `[shard-done]` OR `[blocker]`, and ONLY if all `K` shards have posted a terminal status and your `[shard-done]` has the highest `seq`, post `@coordinator [batch-done] <batch_id> (<done_count>/<K>)` (post `@coordinator [blocker] <batch_id> (k/K) ...` immediately on any error).

---

## 7. Visual Mismatch Micro-Window Patching (`vf-fix-1..N` — Gemini 4 Neon (Medium / High))

**Goal**: Inspect micro-window contact sheets and `recheck_shard_k.json` / `window_context.json` generated by `film-narration plan-recheck --extract` (or `batch-recheck-sheets --script`) for a shard of Round-1 `MISMATCH` clips (`≤ 6–8` compact JPEGs per worker), locate the exact on-screen cut timestamps, and write a strict JSON patch file ready for `film-narration apply-patches`. (Thinking level: `Gemini 4 Neon (Medium)` for `>= 80%` of shards by default; escalate to `Gemini 4 Neon (High)` ONLY when a shard previously failed on `Medium` in Round 2+ OR has `len(clip_ids) >= 5` with `footage_deficit_sec > 0` in a dense cross-cut/flashback scene.)

**Hard-Inlined `§7` Non-Negotiable Bans (Coordinator MUST also inline these 3 lines verbatim in EVERY `vf-fix-*` brief, including ad-hoc Round 2/3 briefs)**:
- **BAN 1 — NO bare `run_command`**: `ffmpeg`, `ffprobe`, `ls`, `find`, and ad-hoc `python3 -c` scripts are strictly BANNED. The **ONLY** permitted shell commands are `python3 <work_dir>/_worker_tools.py check-patch ...` and `python3 <work_dir>/_worker_tools.py inspect-clips ...`.
- **BAN 2 — Max 4 Turns -> `@coordinator [blocker]`**: If any clip remains unresolved after **4 turns** (e.g. target scene absent from all assigned sheets or `[COPY_HALLUCINATION]`), stop searching immediately and post `@coordinator [blocker] <batch_id> (k/K) <clip_ids> <reason>`.
- **BAN 3 — NEVER write `"(do not block)"`**: Coordinators must **NEVER** write `"(do not block)"` or instruct a `vf-fix-*` worker to override the 4-turn blocker circuit-breaker.

**Rules**:
1. Read your assigned `recheck_shard_k.json` (which already contains exact `sheet_paths`, `locked_neighbors`, `adjustable_neighbors`, `free_gaps`, `scene_cuts`, optional `broll_candidates`, and each target clip's `min_duration_sec` / `OST=1` `first_dialogue_sec` & `leading_silence_sec`) and inspect every assigned micro-window JPEG via `read_file` in one parallel batch, checking the exact burned-in timestamps (`HH:MM:SS.ss`).
   - **Strict Tool & Read Bans**:
     - **NO bare `run_command`** (`ffmpeg`, `ffprobe`, `ls`, `find`, or ad-hoc `python3 -c` scripts) — the **ONLY** permitted shell commands are:
       - `python3 <work_dir>/_worker_tools.py check-patch --script <work_dir>/script_validated.json --patch <work_dir>/patch_<k>.json [--exclude-ranges "<ranges>"]`
       - `python3 <work_dir>/_worker_tools.py inspect-clips --script <work_dir>/script_validated.json --ids <id1,id2,...>`
     - **Strictly BAN calling `read_file` on full script JSON** (`script_raw.json`, `script_validated.json` — pass its path ONLY to the CLI flags above) or reading/`grep`ping plugin source code (`film_narration_cli.py`, `_worker_tools.py`). The validator does **NOT** enforce global monotonic timestamps (opening cold-hook clips and localized adjustments are allowed).
   - **4-Turn Blocker Circuit-Breaker**: If any clip remains unresolved after **4 turns** (e.g. target scene absent from all assigned sheets or `[COPY_HALLUCINATION]`), stop searching immediately and post `@coordinator [blocker] <batch_id> (k/K) <clip_ids> <reason>` so the Coordinator can supply a `--custom-window` or fallback shot (NEVER override this with `"(do not block)"`).
2. For each assigned mismatched `_id`:
   - Choose a clean `[start, end]` window strictly inside one of the listed **`free_gaps`** (zero overlap with `locked_neighbors` and zero intrusion into hard-exclusion ranges) where **both** `20%` (`[1/2]`) and `75%` (`[2/2]`) clearly show the target scene/character/prop with zero intro/title-card/black-frame leakage.
   - **Coordinated Neighbor Shift (`adjustable_neighbors`), `broll_candidates` & `OST=1` Leading-Silence Trimming**:
     - If strict `free_gaps` cannot fit the target scene because an adjacent `OST=0` clip in `adjustable_neighbors` occupies the needed 2–4s window, emit a coordinated timestamp patch for that `adjustable_neighbor` in the **same** `patch_<k>.json`—provided the neighbor still meets its `min_duration_sec`, matches its own visual scene on the sheet, and has zero overlap with all other clips. Never touch `locked_neighbors` except when trimming excess leading silence on an `OST=1` neighbor as explicitly flagged below.
     - For abstract/worldbuilding/lore mismatches lacking direct dialogue anchors, consult `broll_candidates` (when provided in `recheck_shard_k.json`) to pick a clean, non-overlapping establishing/atmosphere shot.
     - For `OST=1` clips reporting `first_dialogue_sec` / `leading_silence_sec` (e.g. `OST1_EXCESS_LEAD_SILENCE`), trim the clip's start forward up to `first_dialogue_sec - 0.3s` so the clip opens directly on spoken dialogue instead of dead air or a preceding scene.
   - Respect the validator's dual-CPS pacing ceiling (**`p10_safe_cps <= 1.50`**, i.e., **`duration_sec >= min_duration_sec` from `recheck_shard_k.json`** to guarantee zero `tpad` freeze-frames; aim for `<= 1.30` for smooth pacing).
   - **Preserve 100% of `narration` text & Short-Window Comma Splitting (`replace_with`)**: Never delete, paraphrase, or add words. When a physical shot is too short for `min_duration_sec` and shifting fails in 1 round (or a sentence spans two distinct visual shots/close-ups lasting `1.5–2.5s`), **split the `OST=0` item cleanly at a comma/clause punctuation boundary via `replace_with` into 2 consecutive clips** so the concatenation of `narration` across sub-clips is character-for-character identical to the original and converges in 1 round.
3. Output **strict JSON only** to the assigned patch file (`<work_dir>/patch_<k>.json`), matching `apply-patches` schema:
```json
{
  "patches": [
    {
      "_id": 21,
      "timestamp": "00:04:14,500-00:04:19,000",
      "picture": "国安办公室里梅鹤笙与宋从文复盘技侦报告",
      "reason": "避开00:03:26-00:03:28黑屏标题卡"
    },
    {
      "_id": 105,
      "replace_with": [
        {
          "timestamp": "00:20:37,900-00:20:41,700",
          "picture": "未来研究所玻璃大厅",
          "narration": "前半句原文，",
          "OST": 0
        },
        {
          "timestamp": "00:21:28,000-00:21:33,000",
          "picture": "研究所涉密办公区",
          "narration": "后半句原文。",
          "OST": 0
        }
      ],
      "reason": "按标点拆分跨场长句以匹配两个独立镜头"
    }
  ]
}
```
4. **Mandatory `check-patch` Self-Check & Strict 2-Turn Worker Barrier (§0)**:
   - Before posting `[shard-done]`, you **MUST** run `python3 <work_dir>/_worker_tools.py check-patch --script <work_dir>/script_validated.json --patch <work_dir>/patch_<k>.json` (with `--exclude-ranges` if provided) and fix any reported errors until `"valid": true`.
   - **CRITICAL**: You MUST invoke `post_message` — writing text without calling `post_message` leaves you silent and deadlocks the coordinator. Follow the **Strict 2-Turn Worker Barrier (§0)**: **Turn A** calls `post_message(text="[shard-done] <batch_id> (k/K) <patch_path> (<count> patched)")` **ALONE** (never with `read_board` in the same turn); **Turn B** calls `read_board(since=<batch_start_seq>, limit=100)` — count distinct shards `1..K` with `[shard-done]` OR `[blocker]`, and ONLY if all `K` shards have posted a terminal status and your `[shard-done]` has the highest `seq`, post `@coordinator [batch-done] <batch_id> (<done_count>/<K>)` (post `@coordinator [blocker] <batch_id> (k/K) ...` immediately on any error or after 4 unresolved turns).

---

## 8. Post-Render Visual QA (`render-qa` — Gemini 4 Neon (Medium); Gemini 4 Neon (High) on re-QA after FAIL)

**Goal**: Inspect the compact `verify_render/sheet_*.jpg` contact sheets generated by `film-narration render --qa-output-dir` or `stage5-qa` via `read_file` and return a concise 5-line pass/fail verdict without bloating Coordinator context.

**Checklist**:
1. **CJK Subtitle Glyphs**: Confirm burned-in narration subtitles render cleanly in Chinese with zero tofu boxes (`□`), clipping, or garbled characters.
2. **Framing & Hardcoded-Subtitle Clearance**: Confirm aspect ratio, black-bar layout (`--video-y`), and zero overlap between narration subtitles and source hardcoded subtitles (note: original video subtitles are intentionally left uncovered by default unless the user explicitly requested `--subtitle-mask`).
3. **Subtitle-to-Scene Sync**: Confirm the header timestamp/subtitle snippet matches the on-screen burned-in subtitle and visual scene. Note that QA contact sheet tiles carry `[OST=0]` or `[OST=1 原声]` labels: `[OST=0]` tiles show narration subtitles, while **`[OST=1 原声]` tiles intentionally preserve original subtitles without narration mask or burned narration subtitles (do NOT flag as FAIL)**.
4. **No Artifacts or Leakage**: Confirm no intro/outro/credits/title-card leakage, stretched aspect ratio, or unexpected solid black frames.

**Output Format** (post directly via `post_message` in ≤ 6 lines; single-worker protocol per §0):
- **CRITICAL**: You MUST invoke the `post_message` tool (`post_message(text="@coordinator [done] ...")`) — writing text without calling `post_message` leaves you silent and deadlocks the coordinator.
- `Verdict`: `PASS` or `FAIL`
- `CJK Glyphs`: `<pass/issue>`
- `Framing & Sub Clearance`: `<pass/issue>`
- `Subtitle-Scene Sync`: `<pass/issue>`
- `Issues (if any)`: `None` or exact timestamps/frames needing a fix
