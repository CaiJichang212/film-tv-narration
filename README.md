<div align="center">
  <img src="assets/logo.svg" alt="NarratoAI Film & TV Narration Logo" width="108" />
  <h1>NarratoAI Film &amp; TV Narration</h1>
  <p>
    <strong>面向 Antigravity 的全独立端到端影视解说插件 · 零主仓库依赖 · Gemini 4 全链路多模态视觉质检 · 纯 FFmpeg 工业级管线</strong>
  </p>
  <p>
    <em>Standalone End-to-End Film &amp; TV Narration Plugin for Antigravity — Packaging-First, Gemini 4 Visual QA, and Pure FFmpeg Pipelines.</em>
  </p>

  <p>
    <strong>简体中文</strong> | <a href="./README_EN.md">English</a>
  </p>

  <p>
    <a href="https://github.com/CaiJichang212/film-tv-narration/releases"><img src="https://img.shields.io/badge/Version-v2.14.0-blue?style=flat-square" alt="Version v2.14.0" /></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-orange?style=flat-square" alt="License: PolyForm Noncommercial 1.0.0" /></a>
    <a href="https://github.com/CaiJichang212/film-tv-narration/stargazers"><img src="https://img.shields.io/github/stars/CaiJichang212/film-tv-narration?style=flat-square&logo=github" alt="GitHub Stars" /></a>
    <a href="https://github.com/CaiJichang212/film-tv-narration/network/members"><img src="https://img.shields.io/github/forks/CaiJichang212/film-tv-narration?style=flat-square&logo=git" alt="GitHub Forks" /></a>
    <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
    <img src="https://img.shields.io/badge/Engine-Pure%20FFmpeg-007808?style=flat-square&logo=ffmpeg&logoColor=white" alt="Pure FFmpeg" />
    <img src="https://img.shields.io/badge/Routing-Gemini%204%20Only-8A2BE2?style=flat-square" alt="Gemini 4 Task Routing" />
  </p>

  <p>
    <a href="#-核心特性">核心特性</a> •
    <a href="#-端到端架构与工作流">架构与流程</a> •
    <a href="#-跨模型任务路由矩阵">跨模型路由</a> •
    <a href="#-快速开始">快速开始</a> •
    <a href="#-12-种-tts-语音引擎">语音引擎</a> •
    <a href="#-版本演进亮点">版本演进</a> •
    <a href="#推荐">推荐</a>
  </p>
</div>

---

> **一句话定位**：只需丢入本地电影或剧集视频（可选字幕），即可在 Antigravity 内全自动完成**字幕同步体检与帧率漂移校准 → 剧情深度解析 → 爆款标题/封面包装前置 → 解说文案创作 → 多分片精准打点 → 渲染前/后跨模型视觉质检 → 硬件加速成片渲染与剪映草稿导出**。

## ✨ 核心特性

- **🎬 100% 独立轻量媒体引擎**：内置纯 Python + `ffmpeg`/`ffprobe` 媒体管线（探针、零漂移高速联系表抽帧、关键帧场景转场检测、字幕合成与校准、MiMo/FunASR/FireRedASR 转写、确定性脚本校验、并发剪辑混音、按需启用的 4K 双语硬字幕遮罩 [默认不覆盖原字幕，开启时 `OST=1` 默认跳过]、单遍并发烧录字幕、剪映草稿导出），自带 `pyproject.toml` 与 `uv.lock`，**零依赖 NarratoAI 主仓库**。
- **🧠 固定高性价比 Gemini 4 全链路路由（默认不使用 Claude 模型）**：原生调用 Antigravity Gemini 4 系列模型与内置 `search_web`（无需外部 LLM Key 或 Tavily Key），默认不调用任何 Claude 模型（`Claude Sonnet 5.5`、`Claude Opus 5.5`）及 `Gemini 4 Carbon`；视觉基线、标注提取、常规视觉质检与首轮复检默认使用 `Gemini 4 Neon (Medium)`，高难度分片与异常复检由 `slice-verify` / `plan-recheck` 自动升级为 `Gemini 4 Neon (High)`，零 Claude 额度消耗。
- **🎯 Packaging-First 包装前置（Stage 2.5）**：在动笔写解说词之前，先锁定高 CTR、反标题党的标题、封面短字与构图底帧、剧透红线及前 15 秒开篇钩子（`lint-packaging` 确定性评分），并在文案阶段通过 `audit-copy --packaging` 校验开篇兑现度，避免返工。
- **⏱️ 全片级字幕同步体检与帧率漂移校准（v2.4）**：基于 300–3000 Hz 语音频段包络 + 纯 stdlib FFT，快速批量检测 `UTF-16/GBK` 编码、全局偏移、`24 ↔ 23.976 fps`（`1.001x`）线性帧率漂移及平台删减跳变（`audit-subtitles` / `calibrate-subtitles --auto --verify`），自动无损备份并完整保留 `.ass/.ssa` 样式特效。
- **👁️ 渲染前 + 渲染后双视觉门禁闭环**：
  - **渲染前（Stage 4B/4C）**：强制全量抽帧核验（`verify-frames` + `slice-verify`）→ 错配片段自适应 `0.5s / 0.75s / 1.5s` 微窗聚类精修（`plan-recheck` + `apply-patches` + `id_remap.json` 防拆分幽灵 ID 漂移）→ 复检达标（`N/N PASS`）方可放行渲染。
  - **渲染后（Stage 5）**：自动执行 `sync_audit` 音画流对齐审计与 `render-qa` 视觉抽检（中文字形清晰度、画幅构图、硬字幕避让/按需遮罩、音画同步）。
- **🎙️ 智能默认 + 12 种 TTS 语音引擎**：检测到 `config/mimo_tts.env` 自动启用 **小米 MiMo 独立语音**（`mimo-v2.5-tts`）；未配置时自动回退为零配置开箱即用的 **Edge TTS**，并支持随时切换豆包、通义千问 Qwen3、Azure Speech、SoulVoice 及本地 IndexTTS / OmniVoice / VoxCPM 语音克隆。
- **⚡ 工程级稳定性与速度优化**：
  - **Zero-Image Coordinator & Silent Batch Convergence**：主控会话不直接读取图片或大体积报告，峰值上下文控制在 `< 90k` tokens；长剧集在 Checkpoint 2 自动持久化 `run_state.json` 与 `phase_b_handoff.md`，支持 Phase A / Phase B 双会话无缝交接。
  - **Tier-1 `_worker_tools.py` 沙盒零审批双层执行**：纯标准库校验与分片工具经 `<work_dir>/_worker_tools.py` 在 macOS 沙盒内免审批执行；重型媒体命令统一通过短前缀 `film-narration <subcmd>` 一次授权全局复用。
  - **多集系列复用与内容寻址 TTS 缓存**：`series_profile.json` 跨集继承画幅/音色/原声比/演员图缓存；修订版默认支持 `--tts-cache-dir auto` 内容寻址缓存（兼容 `--reuse-tts-script`）秒级复用已有配音，节省时间与费用。

---

## 📐 端到端架构与工作流

插件采用 **6 阶段流水线 + 3 个可交互人工检查点（Human Checkpoints）**，确保剧情准确、包装吸睛、画面与解说逐帧吻合后再出片：

```mermaid
flowchart LR
    S1["Stage 1 预处理\n字幕校准 · 视觉基线"] --> S2["Stage 2-2.5 策划\n剧情解析 · 包装前置"]
    S2 -->|检查点 1| S3["Stage 3 创作\n解说文案 · 钩子审计"]
    S3 -->|检查点 2| S4["Stage 4 打点质检\n分片匹配 · 跨模型视觉核验"]
    S4 -.->|错配精修| S4
    S4 -->|检查点 3| S5["Stage 5 渲染交付\n并发成片 · 质检 · 剪映草稿"]
```

---

## 🧩 跨模型任务路由矩阵

通过 Antigravity `swarm` 固定路由，将**编排与生成**与**多模态评估质检**物理隔离，兼顾成片质量、收敛速度与成本：

| 阶段 / 任务 | 角色分工 | 固定目标模型 | 思考等级 | 核心职责 |
| :--- | :--- | :--- | :--- | :--- |
| **全局编排协调** | `coordinator` | `Orchestrator Gemini 4 Neon` | `High` | 流程调度、CLI 协同、检查点汇总（Zero-Image） |
| **字幕清洗与翻译** | `srt-helper` | `Gemini 4 Hydrogen` | `Low` | ASR 错别字清理、多语言字幕翻译（保留时间轴） |
| **剧情深度解析** | `plot-analyst` | `Gemini 4 Neon` | `High` | 单/多集长字幕剧情拆解 + `search_web` 事实核验 |
| **爆款包装策略** | `packager` | `Gemini 4 Neon` | `High` | 标题/封面短字/防剧透红线/开篇 15s Hook 锚定 |
| **解说文案创作** | `copywriter` | `Gemini 4 Neon` | `High` | 高完播率叙事节奏、钩子兑现与文学表达 |
| **分片打点与匹配** | `sm-part-1..4` | `Gemini 4 Neon` | `Medium` | 场景切点对齐、时间戳精准匹配、原声比控制 |
| **脚本校验修复** | `script-repairer` | `Gemini 4 Hydrogen` / `Neon` | `Medium` → `High` | Round 1 快速修复 JSON/节奏；Round 2–3 升级重排 |
| **Stage 1 视觉基线** | `vc-boundary` / `vc-overview-*` | `Gemini 4 Neon` | `Medium` | 片头片尾/广告边界、硬字幕状态与偏移、全片概览 |
| **标注截图细节提取** | `vc-annotate-*` | `Gemini 4 Neon` | `Medium` | 道具、屏幕文字、关键动作与人物对应关系提取 |
| **Stage 4B 全量核验** | `vf-check-*` | `Gemini 4 Neon` | `Medium`（自动升 `High`） | 零历史独立画面-解说语义核验、首帧优先级、非剧情泄漏检测 |
| **Stage 4C 错配精修** | `vf-fix-*` | `Gemini 4 Neon` | `Medium`（自动升 `High`） | `0.5s/0.75s/1.5s` 微窗多约束求解与 `replace_with` 拆分 |
| **补丁复检 / 成片质检** | `vf-recheck-final` / `render-qa` | `Gemini 4 Neon` | `Medium`（异常升 `High`） | 零历史独立复核修改片段与最终渲染成片 4 项视觉指标 |

<details>
<summary><strong>点击查看：Gemini 4 Neon 难度自适应升级规则（slice-verify / plan-recheck）</strong></summary>

- **Stage 4B (`slice-verify`) 自动升级为 `High`**（标准分片默认 `Medium`）：分片内存在高频闪回/非线性跳转（`non_monotonic_jumps >= 3`）或短镜头密集（`short_ost0_ratio >= 0.35` 且 `< 2.5s` 片段 `>= 5`）。
- **Stage 4C (`plan-recheck`) 自动升级为 `High`**（`>= 80%` 标准分片默认 `Medium`）：仅当分片曾在 `Medium` 失败进入 Round 2+ 复修，或包含 `>= 5` 连续错配且可用画面时长不足（`footage_deficit_sec > 0`）的密集交叉剪辑/闪回场景时升级。
- **限流与成本保护**：若触发 `429` 或配额限制，遵循 Gemini 4 预设阶梯安全降级（`Gemini 4 Neon (High)` → `Gemini 4 Neon (Medium)` → `Gemini 4 Hydrogen (High/Medium)`），绝不静默切换至 Claude 模型或昂贵档位。

</details>

---

## 🚀 快速开始

### 1. 环境准备

确保系统已安装：
- **`ffmpeg`**（含 `ffprobe`，建议通过 Homebrew `brew install ffmpeg` 或系统包管理器安装）
- **`uv`**（推荐）或 **Python 3.11+**

### 2. 安装插件

将本仓库克隆至 Antigravity 全局插件目录（推荐，所有工作区生效）或当前项目的 `.agents/plugins/` 目录：

```bash
# 全局安装（推荐）
git clone https://github.com/CaiJichang212/film-tv-narration.git ~/.gemini/config/plugins/narratoai-film-narration

# 初始化独立虚拟环境
cd ~/.gemini/config/plugins/narratoai-film-narration
uv sync

# （推荐）创建短命令软链接，支持在 Antigravity 中一次授权全局复用
mkdir -p ~/.local/bin
ln -sf ~/.gemini/config/plugins/narratoai-film-narration/bin/film-narration ~/.local/bin/film-narration
```

### 3. （可选）配置小米 MiMo 语音

如需使用 **小米 MiMo 独立语音（`mimo-v2.5-tts` / `mimo-v2.5-asr`）**，复制模板并填入密钥（`config/mimo_tts.env` 已被 `.gitignore` 忽略，分享插件时不会泄露密钥）：

```bash
cp config/mimo_tts.env.example config/mimo_tts.env
chmod 600 config/mimo_tts.env
# 编辑 config/mimo_tts.env 填入 MIMO_SPEECH_API_KEY
```

> 未配置 MiMo 密钥时，插件会自动使用零配置的 **Microsoft Edge TTS**（`zh-CN-YunxiNeural`），开箱即用。

### 4. 在 Antigravity 中直接对话启动

打开 Antigravity 对话框，直接输入自然语言指令即可：

- **一键全流程制作**：
  > 「帮我用影视解说模式制作 `/path/to/movie.mp4` 的 800 字中文解说视频，B 站风格，原声占比 30%」
- **多集/平台重编码字幕体检与校准**：
  > 「先对 `/path/to/series_dir` 批量做字幕同步体检和帧率漂移校准，再开始第一集解说」
- **分步可控 + 导出剪映草稿**：
  > 「先对 `/path/to/ep1.mp4` 转写字幕并做剧情理解与包装策划，我确认文案后再剪辑成片并导出剪映草稿」
- **自定义语音与试听**：
  > 「查看当前语音配置，切换到豆包 TTS 或本地 IndexTTS 语音克隆并生成一段试听音频」

---

## 🎤 12 种 TTS 语音引擎

用户自定义音色配置独立持久化在 `~/.gemini/config/narratoai-film-narration/voice_config.toml`（权限 `0600`），与插件代码完全解耦：

| 类型 | 引擎 ID | 说明 |
| :--- | :--- | :--- |
| **云端语音** | `mimo_tts` | 小米 MiMo 独立语音（`mimo-v2.5-tts`，存在 `config/mimo_tts.env` 时自动启用） |
| **云端语音** | `edge_tts` | Microsoft Edge TTS（**零配置默认回退**，如 `zh-CN-YunxiNeural`） |
| **云端语音** | `doubaotts` | 火山引擎豆包语音 TTS（支持新版 API Key 及传统 AppID/Token） |
| **云端语音** | `qwen3_tts` | 阿里云通义千问 Qwen3 TTS（`qwen3-tts-flash`） |
| **云端语音** | `azure_speech` | Azure Speech Services（直连 REST API，无需重型 C++ SDK） |
| **云端语音** | `soulvoice` | SoulVoice（CosyVoice2 自定义音色 URI） |
| **本地克隆** | `indextts` / `indextts_macos` / `indextts2` | IndexTTS-1.5 / macOS MLX / IndexTTS-2（支持参考音频零样本克隆与情感混合） |
| **本地克隆** | `omnivoice` | OmniVoice（支持 `auto` / `voice_design` / `voice_clone`） |
| **本地克隆** | `voxcpm_05b` / `voxcpm_2b` | VoxCPM-0.5B / 2B 本地服务（支持 `design` / `clone` 及 48kHz 输出） |

常用语音管理命令（详见 [`skills/film-tv-narration/references/voice-config.md`](./skills/film-tv-narration/references/voice-config.md)）：

```bash
film-narration voice-config show              # 查看当前配置（自动脱敏密钥）
film-narration voice-config list-engines      # 列出全部 12 种引擎
film-narration test-tts --text "试听测试" --output /tmp/preview.mp3
```

---

## 🔧 CLI 工具链与目录结构

<details>
<summary><strong>点击展开：核心 CLI 子命令速览（35+ 个确定性工具）</strong></summary>

| 阶段 | 子命令 | 功能说明 |
| :--- | :--- | :--- |
| **Stage 1 准备与校准** | `audit-subtitles`, `calibrate-subtitles`, `detect-srt-offset`, `stage1-prep`, `probe`, `transcribe`, `prepare-subtitles`, `detect-scenes`, `extract-frames`, `extract-sheets`, `compress-images`, `assemble-visual-notes` | 批量字幕编码/偏移/帧率漂移/删减体检与分段校准（`--piecewise`）、一键并行预处理、硬件转场检测、抽帧压缩与视觉基线合并 |
| **Stage 2.5–3 包装与文案** | `lint-packaging`, `audit-copy` | 标题/封面/防剧透/开篇钩子确定性评分与文案红线审计 |
| **Stage 4 分片与视觉闭环** | `split-episode`, `check-shard`, `query-cuts`, `slice-ids`, `merge-scripts`, `validate-script`, `verify-frames`, `slice-verify`, `plan-recheck`, `batch-recheck-sheets`, `check-patch`, `inspect-clips`, `apply-patches`, `assemble-vf-report` | 2/4 分片对齐、沙箱单分片/补丁校验与片段检索、合并重编号、双 CPS 防定格校验、全量抽帧分片、微窗聚类精修、防幽灵 ID 补丁合入 |
| **Stage 5 渲染与交付** | `render`, `stage5-qa`, `export-jianying` | 并发 TTS + 硬件加速渲染、按需原片字幕遮罩（默认不覆盖，`OST=1` 默认跳过）、`--auto-bottom-bar`、`--tts-cache-dir auto`、`sync_audit`、成片视觉抽检、剪映草稿导出（支持 `--from-manifest`） |
| **状态与配置管理** | `voice-config`, `voice-config-show`, `test-tts`, `series-profile`, `run-state`, `emit-worker-tools` | 语音配置与脱敏查看、试听、多集系列参数复用、双会话交接状态持久化、沙盒无依赖辅助脚本同步 |

</details>

<details>
<summary><strong>点击展开：仓库目录结构</strong></summary>

```text
narratoai-film-narration/
├── plugin.json                         # Antigravity 插件清单（v2.14.0）
├── pyproject.toml & uv.lock            # 独立 Python 3.11+ 依赖定义
├── bin/film-narration                  # 短前缀 CLI 启动器
├── assets/logo.svg                     # 插件矢量图标
├── config/mimo_tts.env.example         # MiMo 语音配置模板（真实密钥已 gitignore）
├── rules/AGENTS.md                     # Antigravity 强约束规则（模型路由 / 质检门禁 / 安全卫生）
├── agents/                             # 专用子代理定义
│   ├── film-plot-analyst.md            #   剧情分析师
│   ├── film-packager.md                #   视频包装策略师（Stage 2.5）
│   ├── film-copywriter.md              #   影视解说文案师
│   └── film-script-matcher.md          #   分镜打点与修复专家
├── skills/film-tv-narration/
│   ├── SKILL.md                        # 6 阶段端到端标准作业程序（SOP）
│   ├── references/                     # 模型路由、包装方法论、提示词模板、语音配置与排障手册
│   └── scripts/                        # 纯 Python + FFmpeg 核心引擎与 CLI 工具集
└── tests/                              # 分批次回归与质量门禁测试套件（pytest）
```

</details>

---

## 📈 版本演进亮点

| 版本 | 核心里程碑 |
| :--- | :--- |
| **`v2.14`** | **全链路提速、Stage 4C 智能路由与零摩擦工作区守卫**：退役低 ROI 被动 `monitor-*` 进程，改由主控固定波次截止线（`batch_spawn_ts + 300s`）+ `240s` 缓存对齐定时唤醒 + 磁盘优先 `patch_*.json` 收割接管；重平衡 `plan-recheck` 与 `vf-fix-*` 路由至 `>=80%` `Gemini 4 Neon (Medium)` 并修复 `WRONG_SCENE`/`LORE` 窗口扩展与按时间戳切片；新增 Stage 0 工作区预检守卫、`<work_dir>/_prompt_templates.md` 沙盒安全分发、硬字幕默认开启 `--auto-bottom-bar`（`--no-auto-bottom-bar` 可覆盖）、缓存 MLX Whisper（`whisper-base.en-mlx`/`whisper-large-v3-turbo`）+ 删减版 `.ass` DP 对齐、CP2 默认双会话拆分与 CP3 `run-state save`，以及分段停顿权重 CPS 防定格校验、TTS 缓存键去敏与云端 DNS 预检快速失败。 |
| **`v2.13`** | **全链路可靠性加固、Swarm 防死锁与多集一致性修复**：升级为严格两轮 Worker 屏障（`[shard-done]` 单独一轮 → `read_board(limit=100)` 统计 `[shard-done]`/`[blocker]`）、编号批次监控（`monitor-s1/s4a/s4b/s4c`）与 `schedule` 兜底看门狗；统一 `spoken_equivalent_chars` 与 `voice_rate` 跨 CLI/`_worker_tools.py`/`media_engine.py` 口径；加固 TTS 密钥脱敏/原子写盘/多引擎后端（SoulVoice/Qwen3/Doubao/Azure/本地克隆）及缓存防投毒；补齐多集 `stage1-prep` / `plan-recheck --videos` / 模糊字幕配对 / `mlx` 转写 / `check-patch` `replace_with` 校验，并同步 `packaging_linter.py` 与权威 `prompt-templates.md` 行号索引。 |
| **`v2.12`** | **Swarm 零抖动收敛与渲染硬门禁**：引入两阶段 `swarm_wait` 铁律、末位单调 `seq` 屏障（`[shard-done]` → 单次 `@coordinator [batch-done]`）与批次级 `monitor` 生命周期（Phase B `< 18` 轮，CP2 `>120` 片段/`>80k` 上下文自动强提示 `phase_b_handoff.md`）；确立 `render-qa: FAIL` 硬重渲门禁（自动切换 `--auto-bottom-bar` 92% 顶对齐 + 等比例 `8%` 黑底条 [`86px@1080p`]，复用 `.tts_cache` ~30s 极速重渲）；放开片尾无对白高潮镜头时间戳、`broll_catalog.json` 世界观画面检索、`[COPY_HALLUCINATION]` 防无限寻窗标签，以及 `vf-fix` 看门狗与严格沙盒工具白名单。 |
| **`v2.11`** | **Claude 跨模型路由全线降档省额**：将全线 `Claude Sonnet 5.5` 思考等级统一退化 1 档（`High → Medium`、`Medium → Low`、原 `Low` 轻度基线/首轮复检退化为 `Gemini 4 Neon (Medium)`），`slice-verify` / `plan-recheck` 默认推荐 `Low` 并按需升级至 `Medium`，保留核心异构视觉评审能力的同时显著降低 Claude Token 额度开销。 |
| **`v2.10`** | **默认原字幕保护与全链路对齐**：确立**默认不覆盖视频原字幕**策略（`--subtitle-mask` 默认关闭，仅在用户明确要求时开启，并新增 `--no-subtitle-mask-all` 清除项）；`split-episode` 只读字幕缓冲升级至 `±45s`、`plan-recheck` 支持超限波次建议（`recommended_waves`），并完成全线 CLI/文档同步。 |
| **`v2.6`–`v2.9`** | **全链路提速与零审批工具体系**：Stage 1 关键帧级高速转场检测与片尾留白锚点（`v2.6`）；Stage 4 确定性门禁、`p10` 最短时长对齐与 VF 防误报解析（`v2.7`）；Stage 4B/4C/5 零漂移高速联系表抽帧、4K 双语字幕遮罩（`OST=1` 默认跳过）与 `--tts-cache-dir auto` 内容寻址容错缓存（`v2.8`）；Tier-1 `_worker_tools.py` 沙盒零审批工具集、Phase B 交接覆盖与 Swarm 防死锁协议（`v2.9`）。 |
| **`v2.5`** | **异构视觉评审升级**：全线 Evaluation & QA 视觉节点升级为 **Claude Sonnet 5.5 自适应思考等级（`Low`/`Medium`/`High`）**，由 `slice-verify` / `plan-recheck` 自动识别高难分片并按需升级。 |
| **`v2.4`** | **全片级字幕同步体检与帧率漂移校准**：新增 `audit-subtitles` / `calibrate-subtitles` / `detect-srt-offset`（300–3000 Hz 语音频段 + FFT），解决 `24 ↔ 23.976 fps`（`1.001x`）线性漂移、平台删减跳变与 `UTF-16/GBK` 编码问题。 |
| **`v2.1`–`v2.3`** | **工程提速与质量门禁三连包（P0/P1/P2）**：`Silent Batch Convergence`、`<work_dir>/_worker_tools.py` 沙盒零审批双层执行、单遍并发烧录、硬字幕遮罩与 `series_profile.json` 跨集复用、双 CPS 防定格门禁、`id_remap.json` 补丁防偏移。 |
| **`v2.0`** | **Packaging-First（Stage 2.5）**：新增 `film-packager` 子代理、包装方法论、`lint-packaging` 确定性评分与封面底帧抽取，与 Checkpoint 1 合并锁死标题与开篇钩子。 |
| **`v1.3`–`v1.5`** | **长剧集稳定与智能对齐**：防卡死机制、Phase A → Phase B 双会话无缝交接（`run_state.json`）、IDF 语义锚点分片（2/4 分片自适应）、LPT 视觉任务均衡打包。 |
| **`v1.0`–`v1.2`** | **独立插件奠基**：纯 FFmpeg 媒体管线、Stage 4 全量视觉核验与微窗精修闭环、Stage 5 渲染后 `sync_audit` 与 `render-qa` 视觉质检。 |

---

## 🤝 参与贡献与支持

欢迎提交 Issue 反馈问题、分享你的爆款解说提示词模板，或通过 Pull Request 贡献新的 TTS 引擎与平台包装规则。

运行本地测试套件（支持沙箱内免审批直跑）：

```bash
# 推荐（macOS 沙箱安全封装）
./bin/pytest

# 或在沙箱外使用 uv
uv run pytest
```

如果这个项目对你的影视解说创作有帮助，欢迎点一颗 **Star ⭐** 支持持续迭代！

[![Star History Chart](https://api.star-history.com/svg?repos=CaiJichang212/film-tv-narration&type=Date)](https://star-history.com/#CaiJichang212/film-tv-narration&Date)

---

## 📄 开源协议

本项目基于 [**PolyForm Noncommercial License 1.0.0**](./LICENSE)（`PolyForm-Noncommercial-1.0.0`）协议开源：

- ✅ **允许**：个人学习、学术研究、非商业性项目中的免费使用、修改与分发。
- 🚫 **限制**：禁止用于任何直接或间接的商业用途（Commercial Use）。如需商业授权，请通过 GitHub Issue 或仓库联系方式联系作者。

---

# 推荐
## 1. 亲测用了5年的高性价、稳定可靠机场

BigME网络特性
中国移动入口以及搭配AWSHK以其卓越的网络特性，获得广大用户欢迎，高达2000Mbps快速的连接，最具有性价比的传输速度。

https://1s.bigmeok.me/user#/register?code=oSULdqK5

新用户九折！（复制后到平台兑换）：happy90%
使用该优惠券，用户首次九折优惠！

<img width="1137" height="786" alt="image" src="https://github.com/user-attachments/assets/8ff48962-0196-4d98-a6b4-53174697a697" />

## 美国高质量静态住宅 ISP 代理
年底促销，优惠力度很大，部分低至2.8折。

IPIPGO - 全球代理IP服务商，9000W+纯净IP。业务包含：动态/静态IP、SERP API，爬虫，注册立享7×24小时专业技术支持。

注册地址：https://www.ipipgo.com?inviteLink=RHaxbPfk
