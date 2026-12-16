# Film & TV Narration Packaging Methodology (标题、封面与开篇钩子实战手册)

## 1. Core Philosophy: Packaging First (包装前置原则)
- **Success Weighting**: Idea/Angle (`40%`) + Title & Thumbnail (`30%`) + Retention (`20%`) + Polish (`10%`).
- **Title + Thumbnail = One Cooperative Promise (联合承诺，绝不重复)**:
  - **Thumbnail (封面)** triggers an instant 0.5s emotional spike & visual curiosity gap on mobile via the **3-Element Rule**:
    1. One primary focal point (expressive face or iconic contrast object);
    2. One ultra-short text hook (**4–10 Chinese chars**, max 12);
    3. One clean, high-contrast background (no cluttered multi-line poster layouts).
  - **Title (标题)** supplies logical context, dramatic contrast/mechanism, and SEO keywords (`《剧名》`, rating/IP endorsement, episode tag). Never repeat the same phrase on both cover and title (CJK bigram overlap `≤ 45%`).
- **Opening 15s Promise Fulfillment**: The first **8–15s (~100–160 Chinese chars)** of `narration_copy.txt` must immediately pay off or escalate the exact conflict raised in the title—no slow recaps or greetings.

## 2. Platform Length & Mobile Truncation Rules

| Platform | Max Title | Sweet Spot | Golden Front Window | Mobile Preview | Cover Text |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`bilibili`** *(default)* | ≤ 40 chars | 22–34 chars | First 15 chars | ~30 chars | 4–10 chars (≤ 12) |
| **`youtube`** | ≤ 70 ASCII / ≤ 35 CJK | 20–32 CJK | First 18 CJK / 45 ASCII | ~28 CJK | 3–8 chars (≤ 10) |
| **`douyin`** | ≤ 30 chars | 14–24 chars | First 10 chars | ~20 chars | 4–8 chars (≤ 10) |
| **`xiaohongshu`** | ≤ 20 chars | 14–20 chars | First 10 chars | ~18 chars | 4–8 chars (≤ 10) |

**Front-15-Char Lifeline**: Put the strongest conflict, IP/rating endorsement, or twist up front; never waste leading chars on generic channel tags (`【XX影视解说】`). Place `《剧名》EP01` cleanly at the tail.

## 3. Four High-CTR Title Archetypes (爆款流派矩阵)
Combine **Curiosity (~60%)**, **Desire (~46%)**, and **Fear/Negativity (~40%)**:
1. **Archetype A — Balanced Flagship (均衡王牌流 · 首推)**: `[IP情怀/高分背书] + [开局高能冲突] + [反常识钩子] + 《剧名》EP`
   - *Ex*: `苦等10年回归！刚重逢就刀疯，他打通1989求杀掉自己《第二个信号》01`
2. **Archetype B — Absurd Contrast / Viral Breakout (极致反差破圈流)**: `[悲壮/极端情境] + [意想不到的荒诞转折/信息差] + 《剧名》EP`
   - *Ex*: `濒死刑警接通1989求杀掉自己，结果对面竟是个假检察官！《第二个信号》01`
3. **Archetype C — Shock Twist / Debate Trigger (震撼反转争议流)**: `[颠覆性结果/全员失忆/身份对立] + [高能悬念反问？] + 《剧名》EP`
   - *Ex*: `时间线洗牌全员失忆！昔日女警竟成篡改证据的黑化检察官？《第二个信号》01`
4. **Archetype D — Hardcore Anti-Spoiler / Deep-Dive (硬核防剧透/考据流)**: `[高分/神剧背书] + [宿命感/细思极恐/隐线提问] + 《剧名》EP`
   - *Ex*: `9.2分悬疑天花板回归！一通改命来电，是救赎还是更大的深渊？《第二个信号》第1集`

## 4. Twelve Opening Hook Formulas (黄金开篇钩子库 · 前 100–160 字)
1. **高潮惨剧倒叙式 (In-Media-Res Crisis)**: Open directly on the episode's peak life-or-death flash-forward before cutting back to causality.
2. **反常识抉择式 (Contrarian Action)**: Highlight a character acting against human instinct (e.g., begging the caller to kill him instead of rescue).
3. **荒诞蝴蝶效应式 (Absurd Domino)**: Contrast a solemn high-stakes act with a trivial/crooked trigger derailing the timeline.
4. **时间线错位孤岛式 (Lone Memory Trap)**: Reality resets or everyone forgets—only the protagonist remembers.
5. **身份剧烈反差式 (Identity Inversion)**: Juxtapose who a character used to be vs. the chilling opposite role they now occupy.
6. **致命细节盲区式 (Forensic Blindspot)**: Zoom in on one tiny physical clue that shatters the official verdict.
7. **时间跨度/数字压迫式 (Time/Number Stakes)**: Anchor immediately with concrete elapsed years, countdowns, or casualties.
8. **道德两难拷问式 (Moral Dilemma)**: Put two righteous values in head-on collision and end the opening with a sharp question.
9. **权势碾压悬殊式 (David vs. Goliath)**: Establish overwhelming institutional asymmetry immediately to trigger empathy.
10. **温情瞬碎反差式 (Whip-Lash Contrast)**: Build 1 sentence of hard-won relief/reunion, then shatter it in the next sentence.
11. **双重身份暗线式 (Hidden Mask)**: Hint that the person everyone trusts—or blames—hides a deeper agenda.
12. **未解悬念倒推式 (Outcome-First Mystery)**: State the shocking end-state in 2 short sentences and ask how it spiraled out of control.

## 5. Spoiler Redline Classification
Every `packaging.md` must explicitly separate twists into two tiers (validated deterministically by `wt.pyz lint-packaging`):
- **`keep_secret` (绝对压轴保留)**: Finale twists forbidden in title/thumbnail (passed via `--spoiler-forbid`).
- **`tease_outcome` (可抛异常结果、藏住原因)**: High-impact premises used as curiosity gaps while keeping the *how/why* for the narration body.
