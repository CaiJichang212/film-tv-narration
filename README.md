# NarratoAI Film & TV Narration Plugin for Antigravity

一个**完全独立、零主仓库依赖、可直接打包发布共享**的 Antigravity 影视解说（Film TV Narration）插件。

## 核心特性

- **100% 独立轻量引擎**：内置纯 Python + `ffmpeg`/`ffprobe` 媒体处理管线（视频探针、抽帧、字幕合并、MiMo/FunASR/FireRedASR 转写、确定性脚本校验、剪辑混音、原片字幕遮罩、成片字幕烧录、剪映草稿导出），自带 `pyproject.toml`，不依赖 NarratoAI 主仓库。
- **固定高性价比跨模型分级路由（Gemini 4 生成 + Claude Sonnet 5.5 异构视觉评审）**：直接使用 Antigravity 原生模型与内置 `search_web`（无需外部 LLM Key 或 Tavily Key），默认不调用昂贵的 `Gemini 4 Carbon` 与 `Claude Opus 5.5`：
  - **编排与生成（Gemini 4 系列）**：
    - `Orchestrator Gemini 4 Neon (High)`：全局编排协调
    - `Gemini 4 Hydrogen (Low)`：字幕校准与多语言翻译
    - `Gemini 4 Neon (High)`：多集字幕深度剧情理解 + 原生 `search_web` 背景整合、Stage 2.5 爆款包装策略、影视解说文案创作
    - `Gemini 4 Neon (Medium)`：分镜规划与时间戳精准匹配
    - `Gemini 4 Hydrogen (Medium)` / `Gemini 4 Neon (High)`：脚本校验修复闭环（Round 1 快速修复 / Round 2–3 升级重排）
  - **评估与质检（Claude Sonnet 5.5 自适应思考等级）**：
    - `Claude Sonnet 5.5 (Low)`：Stage 1 片头片尾/广告边界与全片概览抽检、Stage 4C 补丁复检（`vf-recheck-final`）、Stage 5 成片视觉质检（`render-qa`）
    - `Claude Sonnet 5.5 (Medium)`：Stage 1/3 标注截图细节提取、Stage 4B 全量画面-解说匹配核验（`vf-check-*`）、Stage 4C 常规错配微窗修补（`vf-fix-*`）
    - `Claude Sonnet 5.5 (High)`：由 `slice-verify` / `plan-recheck` 自动识别高难分片并升级（高频闪回/交叉剪辑、0.5s 快切特写、跨幕 Hook、`>=3` 片段聚类与 Round 2+ 复修）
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
