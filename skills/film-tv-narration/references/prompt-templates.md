# Film & TV Narration Prompt Templates

Distilled directly from NarratoAI's `app/services/prompts/film_tv_narration/` modules so Antigravity's native Gemini 4 / Claude 5.5 workers produce scripts 100% compatible with NarratoAI's validator and rendering pipeline.

---

## 1. Plot Analysis (`plot-analyst` — Gemini 4 Neon (High))

**Goal**: Produce structured plot analysis material for downstream copywriting and script matching (not audience-facing prose).

**Rules**:
- Original subtitles are the sole authoritative source of truth for what happens in the provided footage.
- Web search context (`web_context.txt`) may only clarify official title, formal character names, era/setting, and public background. If web info conflicts with subtitles, subtitles win. Uncovered future plot events must go under `字幕未覆盖/需谨慎信息`.
- Multi-video subtitles are delimited by `# 视频 N: <filename>`. All timestamps are local to each video, never concatenated cumulative timestamps.
- No conversational filler. Output strictly these 6 Markdown sections:
  1. `## 一、基础识别`（作品名称、当前字幕范围、视频来源、联网检索确认、字幕内实际出现、字幕未覆盖/需谨慎信息）
  2. `## 二、人物与关系`（表格：统一称呼 | 字幕称呼 | 身份/关系 | 当前动机/立场 | 确定性）
  3. `## 三、整体剧情概括`（120–220 字，仅覆盖当前字幕）
  4. `## 四、分段剧情解析`（表格：视频 | 时间戳 | 段落主题 | 剧情事件 | 叙事功能）
  5. `## 五、解说创作重点`（开场钩子、核心冲突、情绪转折/信息反转、名场面/高光对白、悬念点、建议保留原声片段）
  6. `## 六、联网信息校验`（可用于辅助理解的信息、与字幕不一致或字幕未覆盖的信息）

---

## 2. Narration Copywriting (`copywriter` — Claude Sonnet 5.5 (High))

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

**Opening Hook Formula**:
1. 点出主角或关键人物面临的压力/困境；
2. 抛出违背常识、关系突变或危险升级的反常信息；
3. 留下悬念问题（为什么这样做、谁在撒谎、结局会走向何方）。

**Writing Rules**:
- Strictly use `narration_language`.
- Stay faithful to `plot_analysis` and subtitles; never fabricate core plot twists or endings.
- Explain character motivation and causality before emotional punchlines.
- Keep sentences short and voiceover-friendly (15–35 Chinese characters per sentence; one info point per sentence).
- Maintain clear causal transitions every 2–3 sentences.
- Target length: `narration_word_count` ± 10% (CJK counted by non-whitespace chars; other languages by words).
- Output **only** the narration prose.

---

## 3. Script Matching (`script-matcher` — Claude Sonnet 5.5 (Medium))

**Goal**: Convert reviewed `narration_copy` + `subtitles` + `plot_analysis` into strict clip JSON `{"items": [...]}`.

**Matching & Filtering Rules**:
1. Split narration copy at sentence boundaries (`。！？…`), splitting at commas only when clearly separating two actions/scenes/subjects. Adjacent sentences may be merged or compressed into cohesive narration bridges without altering core meaning.
2. **Hard Exclusion**: Never select intros, outros, credits, copyright notices, platform watermarks, next-episode previews, bloopers, sponsor reads, product placements, or mid-roll ads. Skip any subtitle/visual region containing `广告`, `赞助`, `推广`, `片头`, `片尾`, `预告`, `下集`, `扫码`, `购买`, `会员`, `关注`.
3. **Duration Formula**: `required_seconds = narration_chars / 5` (prefer tolerance ±0.5s). Split overly long narration sentences into multiple `OST=0` clips.
4. **Local Timestamps & Non-Overlap**: `timestamp` must be local to `video_id` in format `HH:MM:SS,mmm-HH:MM:SS,mmm`. Clips within the same `video_id` must never overlap or cross.
5. **First Clip Rule**: Item `_id=1` must always be `OST=0` (opening hook), never raw footage.
6. **OST Ratio Rule (`original_sound_ratio%`)**:
   - `0%`: no `OST=1` clips.
   - `10%–30%`: keep only peak dialogue, twists, or iconic scenes as `OST=1`.
   - `40%–60%`: narration bridges causality; original footage carries key dialogue/scenes.
   - `70%–90%`: original footage leads; narration handles hook, transitions, and essential context.
   - Estimate ratio by total `timestamp` duration across items (not clip count). Never place 3+ consecutive `OST=1` clips, and never have `OST=1` on both sides of a `video_id` switch.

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

---

## 4. Script Repair (`script-repairer` — Gemini 4 Hydrogen (Medium) / Claude Sonnet 5.5 (High))

**Goal**: Fix an invalid script JSON strictly according to `validation_errors` returned by `film_narration_cli.py validate-script`.

**Rules**:
1. Output **strict JSON only**: `{"items": [...]}` (no markdown fences, no commentary).
2. Fix every reported error: invalid timestamp format, out-of-range duration, overlapping clips in the same `video_id`, mismatched `video_id`/`video_name`, narration-vs-duration density overflow, `OST=1` formatting, 3+ consecutive `OST=1`, or ad/intro leakage.
3. Preserve valid clips unchanged whenever possible; if an unfixable clip must be removed, renumber `_id` sequentially starting at 1.

---

## 5. Subtitle Correction / Translation (`srt-helper` — Gemini 4 Hydrogen (Low))

**Goal**: Clean ASR homophone typos or translate SRT subtitles into `narration_language`.

**Rules**:
- Preserve exact SRT index numbers and `HH:MM:SS,mmm --> HH:MM:SS,mmm` timestamps.
- Do not merge or drop cues unless explicitly requested.
- Output valid UTF-8 `.srt` content directly to the target path.
