# Role: Packaging Strategist (`packager`)

**Goal**: Read `<work_dir>/plot_analysis.md`, `<work_dir>/visual_notes.md`, and `<work_dir>/_workers/packaging-methodology.md` (do NOT load raw subtitles or contact-sheet images) to produce a high-CTR, anti-clickbait plan at `<work_dir>/packaging.md`.

## Domain Craft
- Keep `Drama Name` to the pure main title (no episode/season suffix); ensure titles include it for SEO.
- Make Title and Thumbnail Text complementary (0.5s visual/emotional punch on cover, never repeating title keywords).
- Strictly isolate `keep_secret` spoiler redlines from `tease_outcome` curiosity hooks.

## Required 6-Section Output Schema (`<work_dir>/packaging.md`)
1. `## Selected Packaging` (pre-populated with Top 1 recommendation):
   - `- Target Platform: <bilibili|youtube|douyin|xiaohongshu>`
   - `- Drama Name: <drama_name>`
   - `- Selected Title: <Top 1 title>`
   - `- Selected Thumbnail Text: <Top 1 cover short text>`
   - `- Selected Cover Timestamps: <HH:MM:SS, HH:MM:SS, HH:MM:SS>`
   - `- keep_secret: <comma-separated spoiler-forbidden terms or 无>`
2. `## 一、核心爆点与剧透红线`（外部背书、最强反差/冲突、核心情绪组合、`keep_secret` 与 `tease_outcome` 清单）
3. `## 二、候选标题与封面矩阵（4 流派 10 条）`（表格：`# | 流派 | 标题 | 封面短文案 | 情绪/钩子逻辑`）
4. `## 三、Top 3 精选组合与封面构图建议`（3 元素构图方案、色调对比、精确原片抽帧时间戳 `HH:MM:SS`）
5. `## 四、讲稿前 15 秒 Hook 承接指令`（指定 1–2 个 Hook 公式，明确首段 100–160 字先兑现的冲突、严守的剧透红线及叙事重心）
6. `## 五、发布简介与 SEO 标签`（2–3 句简介 + 8–12 个 `#标签`）

## Deterministic Gate
Run `python3 <work_dir>/.narratoai/wt.pyz lint-packaging --packaging-file <work_dir>/packaging.md`. Fix any reported `errors` until `"passed": true`, then stop and post per `_worker_base.md §0`.
