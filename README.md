# NarratoAI Film & TV Narration Plugin for Antigravity

一个**完全独立、零主仓库依赖、可直接打包发布共享**的 Antigravity 影视解说（Film TV Narration）插件。

## 核心特性

- **100% 独立轻量引擎**：内置纯 Python + `ffmpeg`/`ffprobe` 媒体处理管线（视频探针、抽帧、字幕合并、MiMo/FunASR/FireRedASR 转写、确定性脚本校验、剪辑混音、原片字幕遮罩、成片字幕烧录、剪映草稿导出），自带 `pyproject.toml`，不依赖 NarratoAI 主仓库。
- **固定高性价比 Gemini 4 分级路由（含思考等级）**：直接使用 Antigravity 原生 Gemini 4 系列模型与内置 `search_web`（无需外部 LLM Key 或 Tavily Key），默认不调用昂贵的 `Gemini 4 Carbon` 与 `Claude` 系列：
  - `Orchestrator Gemini 4 Neon (High)`：全局编排协调
  - `Gemini 4 Hydrogen (Low)`：字幕校准与多语言翻译
  - `Gemini 4 Neon (Low)`：关键帧多模态抽检、Stage 4B/4C 视觉核验修复与 Stage 5 成片质检
  - `Gemini 4 Neon (High)`：多集字幕深度剧情理解 + 原生 `search_web` 背景整合、影视解说文案创作
  - `Gemini 4 Neon (Medium)`：分镜规划与时间戳精准匹配
  - `Gemini 4 Hydrogen (Medium)` / `Gemini 4 Neon (High)`：脚本校验修复闭环（Round 1 快速修复 / Round 2–3 升级重排）
- **智能默认语音 + 自由切换 12 种引擎**：
  - 若插件目录存在 `config/mimo_tts.env`（或 `~/.config/video-recap/config.env` / `MIMO_TTS_API_KEY`），自动启用 **小米 MiMo 独立语音**（`mimo_tts` / `mimo-v2.5-tts`）。
  - 其他用户未配置 MiMo 时自动回退为零配置开箱即用的 **Edge TTS**，并支持随时切换豆包语音、通义千问 Qwen3、Azure Speech、SoulVoice 及本地 IndexTTS / OmniVoice / VoxCPM 语音克隆。

## 安装与共享给其他用户

1. 确保系统已安装 `ffmpeg`（含 `ffprobe`）与 `uv`（或 Python 3.11+）。
2. 将本插件目录打包或发布（注意：`.gitignore` 已排除本机私钥文件 `config/mimo_tts.env`，仅分发 `config/mimo_tts.env.example` 模板）。
3. 其他用户将插件目录复制到 `~/.gemini/config/plugins/narratoai-film-narration/`（全局生效）或项目 `.agents/plugins/narratoai-film-narration/`（工作区生效）即可在 Antigravity 中自动加载。
4. （可选）如需使用 MiMo 独立语音，复制 `config/mimo_tts.env.example` 为 `config/mimo_tts.env` 并填入 API Key。

## 快速开始

在 Antigravity 对话中直接输入：
- 「帮我用影视解说模式制作 `/path/to/movie.mp4` 的 800 字中文解说视频」
- 「查看当前语音配置并试听效果，或切换自定义 TTS 模型」
- 「先对 `/path/to/ep1.mp4` 转写字幕并做剧情理解，确认后再剪辑成片并导出剪映草稿」
