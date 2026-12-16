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
    <strong>简体中文</strong> | <a href="./README_EN.md">English</a> | <a href="./CHANGELOG.md">Changelog</a>
  </p>

  <p>
    <a href="https://github.com/CaiJichang212/film-tv-narration/releases"><img src="https://img.shields.io/badge/Version-v3.0.0-blue?style=flat-square" alt="Version v3.0.0" /></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/License-PolyForm%20Noncommercial%201.0.0-orange?style=flat-square" alt="License: PolyForm Noncommercial 1.0.0" /></a>
    <a href="https://github.com/CaiJichang212/film-tv-narration/stargazers"><img src="https://img.shields.io/github/stars/CaiJichang212/film-tv-narration?style=flat-square&logo=github" alt="GitHub Stars" /></a>
    <a href="https://github.com/CaiJichang212/film-tv-narration/network/members"><img src="https://img.shields.io/github/forks/CaiJichang212/film-tv-narration?style=flat-square&logo=git" alt="GitHub Forks" /></a>
    <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
    <img src="https://img.shields.io/badge/Engine-Pure%20FFmpeg-007808?style=flat-square&logo=ffmpeg&logoColor=white" alt="Pure FFmpeg" />
    <img src="https://img.shields.io/badge/Routing-Gemini%204%20Only-8A2BE2?style=flat-square&logo=google&logoColor=white" alt="Gemini 4 Task Routing" />
  </p>

  <p>
    <a href="#-核心特性">核心特性</a> •
    <a href="#-端到端架构与工作流">架构与流程</a> •
    <a href="#-快速开始">快速开始</a> •
    <a href="#-文档与参考">文档与参考</a> •
    <a href="#-参与贡献与测试">测试与贡献</a> •
    <a href="#-开源协议">开源协议</a>
  </p>
</div>

---

> **一句话定位**：只需丢入本地电影或剧集视频（可选字幕），即可在 Antigravity 内全自动完成**字幕同步体检与帧率漂移校准 → 剧情深度解析 → 爆款标题/封面包装前置 → 解说文案创作 → 多分片精准打点 → 渲染前/后跨模型视觉质检 → 硬件加速成片渲染与剪映草稿导出**。

## ✨ 核心特性

- **🎬 100% 独立纯 FFmpeg 媒体引擎**：内置纯 Python + `ffmpeg`/`ffprobe` 管线（探针、高速联系表抽帧、关键帧转场检测、字幕校准与 MLX Whisper + `transcribe --align-ass` 删减版双语 `.ass` DP 对齐、双 CPS 防定格脚本校验、并发剪辑混音、默认不覆盖原字幕的 `--auto-bottom-bar` / 按需 `--subtitle-mask`、剪映草稿导出），**零依赖 NarratoAI 主仓库**。
- **🧠 固定 Gemini 4 全链路路由（默认排除 Claude / Carbon）**：原生使用 Antigravity Gemini 4 系列模型与内置 `search_web`，视觉质检由 `slice-verify` / `plan-recheck` 自动在 `Medium` / `High` 思考等级间弹性升级。完整路由与降级阶梯见 [`references/model-routing.md`](./skills/film-tv-narration/references/model-routing.md)。
- **🎯 Packaging-First 包装前置（Stage 2.5）**：动笔写文案前先锁死标题、封面短字与底帧、剧透红线及开篇 15s 钩子（`lint-packaging`），文案阶段由 `audit-copy --packaging` 校验兑现度。详见 [`references/packaging-methodology.md`](./skills/film-tv-narration/references/packaging-methodology.md)。
- **👁️ 渲染前 + 渲染后双视觉门禁闭环**：Stage 4B/4C 全量抽帧核验 + 自适应微窗补丁（`plan-recheck` → `apply-patches` + `id_remap.json`）达标 `N/N PASS` 后放行渲染；Stage 5 自动执行 `sync_audit` 与独立 `render-qa`（`FAIL` 硬阻断重渲）。
- **🎙️ 智能默认 + 12 种 TTS 语音引擎**：存在 `config/mimo_tts.env` 自动启用小米 MiMo 语音，否则回退零配置 Edge TTS；支持豆包、Qwen3、Azure、SoulVoice 及本地 IndexTTS / OmniVoice / VoxCPM 克隆。配置命令见 [`references/voice-config.md`](./skills/film-tv-narration/references/voice-config.md)。
- **⚡ v3.0 单一事实源架构与沙盒零审批**：
  - **`narration_core/` + `.narratoai/wt.pyz`**：纯标准库确定性内核打包为单文件 zipapp，在 macOS 沙盒内免审批直跑；重型媒体命令经惰性加载路由器 `film-narration <subcmd>` 冷启动仅 ~54 ms。
  - **模块化 Worker 契约 (`references/workers/*.md`)**：统一 `_worker_base.md` 与 9 个角色契约，配合 Zero-Image Coordinator（`< 90k` 上下文）与 CP2/CP3 `run_state.json` 双会话无缝交接。

---

## 📐 端到端架构与工作流

6 阶段流水线 + 3 个可交互人工检查点（Human Checkpoints）：

```mermaid
flowchart LR
    S1["Stage 1 预处理\n字幕校准 · 视觉基线"] --> S2["Stage 2-2.5 策划\n剧情解析 · 包装前置"]
    S2 -->|检查点 1| S3["Stage 3 创作\n解说文案 · 钩子审计"]
    S3 -->|检查点 2| S4["Stage 4 打点质检\n分片匹配 · 跨模型视觉核验"]
    S4 -.->|错配精修| S4
    S4 -->|检查点 3| S5["Stage 5-6 交付\n并发成片 · QA · 剪映草稿"]
```

---

## 🚀 快速开始

### 1. 环境准备
- **`ffmpeg`**（含 `ffprobe`，如 `brew install ffmpeg`）
- **`uv`**（推荐）或 **Python 3.11+**

### 2. 安装插件

```bash
# 全局安装（推荐）
git clone https://github.com/CaiJichang212/film-tv-narration.git ~/.gemini/config/plugins/narratoai-film-narration

# 初始化独立虚拟环境
cd ~/.gemini/config/plugins/narratoai-film-narration
uv sync

# （推荐）创建短命令软链接，支持一次授权全局复用
mkdir -p ~/.local/bin
ln -sf ~/.gemini/config/plugins/narratoai-film-narration/bin/film-narration ~/.local/bin/film-narration
```

### 3. （可选）配置小米 MiMo 语音

```bash
cp config/mimo_tts.env.example config/mimo_tts.env
chmod 600 config/mimo_tts.env
# 编辑 config/mimo_tts.env 填入 MIMO_SPEECH_API_KEY（已 gitignore，绝不提交）
```

> 未配置 MiMo 密钥时，自动使用零配置 **Microsoft Edge TTS**（`zh-CN-YunxiNeural`）。

### 4. 在 Antigravity 中直接对话启动

- *「帮我用影视解说模式制作 `/path/to/movie.mp4` 的 800 字中文解说视频，B 站风格，原声占比 30%」*
- *「先对 `/path/to/series_dir` 批量做字幕同步体检和帧率漂移校准，再开始第一集解说」*
- *「查看当前语音配置，切换到豆包 TTS 或本地 IndexTTS 语音克隆并试听」*

---

## 📚 文档与参考

| 文档 | 内容 |
| :--- | :--- |
| [`skills/film-tv-narration/SKILL.md`](./skills/film-tv-narration/SKILL.md) | 6 阶段端到端 SOP 与决策树 |
| [`references/model-routing.md`](./skills/film-tv-narration/references/model-routing.md) | 固定 Gemini 4 角色路由矩阵、自适应升级与降级阶梯 |
| [`references/packaging-methodology.md`](./skills/film-tv-narration/references/packaging-methodology.md) | 标题 4 大流派、封面 3 要素与 12 种开篇钩子公式 |
| [`references/voice-config.md`](./skills/film-tv-narration/references/voice-config.md) | 12 种 TTS 语音引擎配置与临时覆盖命令 |
| [`references/troubleshooting-and-best-practices.md`](./skills/film-tv-narration/references/troubleshooting-and-best-practices.md) | macOS 沙盒分层、字体/画幅排障与跨幕 Hook 精修技巧 |
| [`CHANGELOG.md`](./CHANGELOG.md) | `v1.0.0–v3.0.0` 完整版本演进记录 |

<details>
<summary><strong>点击展开：v3.0 仓库目录结构</strong></summary>

```text
narratoai-film-narration/
├── plugin.json                         # Antigravity 插件清单（v3.0.0）
├── pyproject.toml & uv.lock            # 独立 Python 3.11+ 依赖定义
├── LICENSE                             # PolyForm Noncommercial License 1.0.0
├── CHANGELOG.md                        # 版本演进记录
├── bin/
│   ├── film-narration                  # 短前缀 CLI 启动器
│   └── pytest                          # macOS 沙盒安全测试入口
├── config/mimo_tts.env.example         # MiMo 语音配置模板（真实密钥已 gitignore）
├── rules/AGENTS.md                     # 极简 L1 强约束（密钥卫生 / 路由 / 入口指针）
├── skills/film-tv-narration/
│   ├── SKILL.md                        # 6 阶段端到端 SOP
│   ├── references/
│   │   ├── workers/                    # _worker_base.md + 9 个模块化角色契约
│   │   └── *.md                        # 模型路由、包装方法论、语音配置、排障手册
│   └── scripts/
│       ├── film_narration_cli.py       # 惰性加载 CLI 路由入口
│       ├── cli_commands/               # 模块化 CLI 子命令包
│       ├── narration_core/             # 纯 stdlib 核心包（编译为 .narratoai/wt.pyz）
│       └── *.py                        # 纯 FFmpeg 媒体引擎、TTS/ASR、剪映导出
└── tests/                              # 回归、架构与治理门禁测试套件（pytest）
```

</details>

---

## 🤝 参与贡献与测试

运行本地测试套件（支持 macOS 沙盒内免审批直跑）：

```bash
./bin/pytest
```

如果这个项目对你的影视解说创作有帮助，欢迎点一颗 **Star ⭐**！

[![Star History Chart](https://api.star-history.com/svg?repos=CaiJichang212/film-tv-narration&type=Date)](https://star-history.com/#CaiJichang212/film-tv-narration&Date)

---

## 📄 开源协议

本项目基于 [**PolyForm Noncommercial License 1.0.0**](./LICENSE)（`PolyForm-Noncommercial-1.0.0`）协议开源：

- ✅ **允许**：个人学习、学术研究、非商业性项目中的免费使用、修改与分发。
- 🚫 **限制**：禁止用于任何直接或间接的商业用途（Commercial Use）。如需商业授权，请通过 GitHub Issue 联系作者。
