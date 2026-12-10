# Film & TV Narration Packaging Methodology (标题、封面与开篇钩子实战手册)

Distilled from high-CTR video packaging frameworks—combining `Jakeschincariol/youtube-agent-skill` (`yt-package` Title×Thumbnail joint linting, `yt-script` 21 hook formulas + `hookscore` objective scoring, `yt-viral` outlier analysis), Paddy Galloway's Packaging First principles, Jake Thomas's *Creator Hooks* psychology, and Chinese video platform (Bilibili / Douyin / Xiaohongshu) localization rules.

---

## 1. Core Philosophy: Packaging First (包装前置原则)

- **Success Weighting**: Idea/Angle (`40%`) + Title & Thumbnail Packaging (`30%`) + Retention (`20%`) + Polish (`10%`).
- **Title + Thumbnail = One Cooperative Promise (联合承诺，绝不重复)**:
  - **Thumbnail (封面)** creates the **instant emotional spike and visual curiosity gap** within 0.5 seconds on a phone screen. Follow the **3-Element Rule**:
    1. One primary focal point / expressive face or iconic contrast object;
    2. One ultra-short text hook (**4–10 Chinese chars**, hard cap ≤ 12 chars);
    3. One clean, high-contrast background (avoid cluttered poster layouts or multi-line small text).
  - **Title (标题)** supplies **logical context, dramatic contrast/mechanism, and SEO search keywords** (`《剧名》`, rating/IP endorsement, episode tag).
  - **Anti-Redundancy Rule**: Never repeat the exact same phrase on both cover and title. Keep CJK bigram overlap between thumbnail text and title **`≤ 45%`**.
- **Opening Hook Promise Fulfillment (前 15 秒兑现承诺)**:
  - Viewers click because of the Title + Thumbnail promise. The first **8–15 seconds (~100–160 Chinese chars)** of `narration_copy.txt` must immediately pay off or escalate the exact conflict/mystery raised in the title—never open with slow background recaps or greetings ("大家好，欢迎收看...").

---

## 2. Platform Length & Mobile Truncation Rules

| Platform | Max Title Length | Recommended Sweet Spot | Golden Front Window | Mobile Truncation Preview | Thumbnail Text Sweet Spot |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`bilibili`** (default) | ≤ 40 chars (80 bytes) | 22–34 chars | **First 15 chars** | ~30 chars (2 mobile lines) | 4–10 chars (max 12) |
| **`youtube`** | ≤ 70 ASCII / ≤ 35 CJK | 20–32 CJK chars | **First 18 CJK / 45 ASCII** | ~55 ASCII / ~28 CJK | 3–8 chars (max 10) |
| **`douyin`** | ≤ 30 chars | 14–24 chars | **First 10 chars** | ~20 chars | 4–8 chars (max 10) |
| **`xiaohongshu`** | ≤ 20 chars | 14–20 chars | **First 10 chars** | ~18 chars | 4–8 chars (max 10) |

**Front-15-Char Lifeline Rule (前 15 字生死线)**:
- Never waste the opening 6–10 characters on generic channel prefixes like `【XX深度影视解说】` or `【一口气看完】`.
- Put the **strongest conflict, IP/rating endorsement, or counter-intuitive twist** right at the front; put `《剧名》EP01` / `第1集` cleanly at the tail (or seamlessly integrated without blocking the hook).

---

## 3. Four High-CTR Title Archetypes (爆款流派矩阵)

Grounded in *Creator Hooks*' three click-driving emotions—**Curiosity (~60%)**, **Desire (~46%)**, and **Fear / Negativity (~40%)** (strongest combinations: **Curiosity + Fear/Twist** or **Curiosity + Desire**):

1. **Archetype A — Balanced Flagship (均衡王牌流 · 首推)**
   - *Formula*: `[IP情怀/高分背书] + [开局高能冲突/刀片] + [反常识钩子] + 《剧名》EP/集数`
   - *Best for*: Maximizing both core fan nostalgia and homepage recommendation CTR without spoiling the episode finale.
   - *Example*: `苦等10年回归！刚重逢就刀疯，他打通1989求杀掉自己《第二个信号》01`
2. **Archetype B — Absurd Contrast / Viral Breakout (极致反差破圈流)**
   - *Formula*: `[悲壮/极端情境] + [意想不到的荒诞转折/信息差] + 《剧名》EP/集数`
   - *Best for*: Capturing non-fan cold traffic in homepage feeds via irresistible curiosity gap.
   - *Example*: `濒死刑警接通1989求杀掉自己，结果对面竟是个假检察官！《第二个信号》01`
3. **Archetype C — Shock Twist / Debate Trigger (震撼反转争议流)**
   - *Formula*: `[颠覆性结果/全员失忆/身份对立] + [高能悬念反问？] + 《剧名》EP/集数`
   - *Best for*: Driving high CTR, bullet comments (弹幕), and comment-section debate.
   - *Example*: `时间线洗牌全员失忆！昔日女警竟成篡改证据的黑化检察官？《第二个信号》01`
4. **Archetype D — Hardcore Anti-Spoiler / Deep-Dive (硬核防剧透/考据流)**
   - *Formula*: `[高分/神剧背书] + [宿命感/细思极恐/隐线提问] + 《剧名》EP/集数`
   - *Best for*: Retaining mystery/suspense purists, maximizing completion rate (完播率) and triple-likes (三连).
   - *Example*: `9.2分悬疑天花板回归！一通改命来电，是救赎还是更大的深渊？《第二个信号》第1集`

---

## 4. Twelve Film-Narration Opening Hook Formulas (黄金开篇钩子库)

Adapted from `youtube-agent-skill/hooks.json` for Chinese film & TV narration (first 100–160 chars):

1. **高潮惨剧倒叙式 (In-Media-Res Crisis)**: Open directly on the episode's most intense life-or-death flash-forward before cutting back to causality.
2. **反常识抉择式 (Contrarian Action)**: Highlight a character doing the exact opposite of human instinct (e.g., begging the caller to kill him instead of asking for rescue).
3. **荒诞蝴蝶效应式 (Absurd Domino)**: Contrast a solemn/high-stakes act with a ridiculously trivial or crooked trigger that derails the entire timeline.
4. **时间线错位孤岛式 (Lone Memory Trap)**: Everyone forgets or reality resets—only the protagonist remembers the truth.
5. **身份剧烈反差式 (Identity Inversion)**: Juxtapose who a character used to be vs. the chilling opposite role they now occupy.
6. **致命细节盲区式 (Forensic Blindspot)**: Zoom in on one tiny physical clue (e.g., zero fingerprints on a balcony rail) that shatters the official verdict.
7. **时间跨度/数字压迫式 (Time/Number Stakes)**: Anchor immediately with concrete elapsed years, countdowns, or casualty counts ("苦等整整十五年……").
8. **道德两难拷问式 (Moral Dilemma)**: Put two righteous values in head-on collision and end the opening paragraph with a sharp question.
9. **权势碾压悬殊式 (David vs. Goliath)**: Establish overwhelming institutional/power asymmetry right away to trigger viewer empathy.
10. **温情瞬碎反差式 (Whip-Lash Contrast)**: Build 1 sentence of hard-won relief/reunion, then shatter it in the very next sentence.
11. **双重身份暗线式 (Hidden Mask)**: Hint that the person everyone trusts—or blames—is hiding a deeper agenda.
12. **未解悬念倒推式 (Outcome-First Mystery)**: State the shocking end-state of the episode in 2 short sentences and ask "这一切究竟是怎么失控的？"

---

## 5. Spoiler Redlines & Anti-Slop Blacklist

### Spoiler Redline Classification
Every episode's `packaging.md` must explicitly separate twists into two tiers:
- **`keep_secret` (绝对压轴保留)**: Finale twists that MUST NOT be spoiled in the title or thumbnail (enforced via `--spoiler-forbid` in `lint-packaging`).
- **`tease_outcome` (可抛异常结果、藏住原因)**: High-impact premises that may appear in the title/cover as a curiosity gap, while keeping the *how/why* for the narration body.

### Anti-Slop / Clickbait Blacklist
Avoid cheap marketing-account clichés and curiosity-diluting conjunctions:
- **Cheap Clickbait Words**: `震惊`, `惊呆了`, `全网疯传`, `不看后悔`, `千万别错过`, `必看神作`, `居然发生这种事`, `看到最后我哭了`, `太震撼了`
- **Curiosity-Diluting Conjunctions**: `并且`, `以及`, `与此同时` (avoid stuffing two unrelated clauses into one title)
- **Zero-Value Greeting Openers (in Hook)**: `大家好`, `欢迎来到`, `今天给大家带来`, `本期视频我们来聊聊`, `废话不多说`
