# Custom Voice Model (TTS) Configuration Reference

This plugin is **100% standalone** and automatically picks the best available default TTS engine:

1. If `<PLUGIN_DIR>/config/mimo_tts.env` (or `~/.config/video-recap/config.env`, or `MIMO_ENV_FILE`, or `MIMO_TTS_API_KEY`) contains a valid MiMo API key, **`mimo_tts`** (`mimo-v2.5-tts`, default voice `冰糖`) is activated automatically.
2. Otherwise (for any shared user without a MiMo key), zero-config **`edge_tts`** (`zh-CN-YunxiNeural`) is used out-of-the-box.

Users can customize or switch TTS engines at any time. Custom settings are persisted independently in:

`~/.gemini/config/narratoai-film-narration/voice_config.toml` (mode `0600`)

## Setting Up MiMo Voice (Optional)

Copy `config/mimo_tts.env.example` to `config/mimo_tts.env` inside the plugin directory and fill in `MIMO_SPEECH_API_KEY` (the file is gitignored and never published).

## CLI Commands

```bash
# 1. Inspect current voice configuration (secrets are automatically masked)
film-narration voice-config show

# 2. List all supported TTS engines
film-narration voice-config list-engines

# 3. Import MiMo speech config from config/mimo_tts.env (or custom --source-env)
film-narration voice-config import-from-mimo-env

# 4. Configure active engine and parameters
film-narration voice-config set \
  --engine <engine_id> \
  --voice-name <voice_id_or_ref_audio> \
  --rate 1.0 \
  --pitch 1.0 \
  --option key=value

# 5. Synthesize a short preview clip to verify voice quality before full render
film-narration test-tts \
  --text "他以为自己终于逃出了那间房，可真正的危险才刚刚醒来。" \
  --output /tmp/voice_preview.mp3
```

## Supported Standalone TTS Engines (12 Total)

### Cloud Services

| Engine ID | Display Name | Key `--option` Parameters | Notes |
| :--- | :--- | :--- | :--- |
| `mimo_tts` | 小米 MiMo 独立语音 (`mimo-v2.5-tts`) | `api_key=...`, `api_url=https://api.xiaomimimo.com/v1`, `model=mimo-v2.5-tts`, `style_instruction=...`, `audio_format=mp3`, `timeout=90`, `retries=2` | Auto-loaded from `config/mimo_tts.env` if present (default voice `冰糖`). |
| `edge_tts` | Microsoft Edge TTS | *(none required)* | Zero-config default when no MiMo key is present. Examples: `zh-CN-YunxiNeural`, `zh-CN-YunjianNeural`, `zh-CN-XiaoxiaoNeural`, `en-US-AndrewNeural` |
| `doubaotts` | 豆包语音 TTS (Volcengine) | `api_key=...`, `volume=1.0`, `pitch=1.0` (legacy `appid`, `token`, `cluster` also supported) | Voice examples: `BV700_V2_streaming`, `BV700_streaming` |
| `qwen3_tts` | 通义千问 Qwen3 TTS | `api_key=...`, `model_name=qwen3-tts-flash` | Voice examples: `Cherry`, `Ethan`, `Chelsie`, `Serena` |
| `azure_speech` | Azure Speech Services | `speech_key=...`, `speech_region=...` | Direct REST API (no heavy C++ SDK required) |
| `soulvoice` | SoulVoice (CosyVoice2) | `api_key=...`, `api_url=...`, `voice_uri=...` | Custom voice URI |

### Local Deployment & Zero-Shot Voice Cloning

| Engine ID | Display Name | Key `--option` Parameters | Notes |
| :--- | :--- | :--- | :--- |
| `indextts` | IndexTTS-1.5 | `api_url=http://127.0.0.1:8081/tts`, `reference_audio=/abs/path.wav` | Local HTTP service |
| `indextts_macos` | IndexTTS-1.5 macOS MLX | `api_url=http://127.0.0.1:7866`, `reference_audio=/abs/path.wav`, `speed=1.0` | Apple Silicon MLX Pack |
| `indextts2` | IndexTTS-2 MLX | `api_url=http://127.0.0.1:7860`, `reference_audio=/abs/path.wav`, `emotion=happy:0.7,calm:0.3` | Emotion blending support |
| `omnivoice` | OmniVoice | `api_url=http://127.0.0.1:7866/tts`, `mode=auto\|voice_design\|voice_clone`, `instruct=...`, `reference_audio=...` | Auto / design / clone |
| `voxcpm_05b` | VoxCPM-0.5B | `api_url=http://127.0.0.1:7864`, `reference_audio=...`, `prompt_text=...` | Local VoxCPM-0.5B-Pack |
| `voxcpm_2b` | VoxCPM-2B | `api_url=http://127.0.0.1:7863`, `mode=design\|clone`, `control=...`, `reference_audio=...`, `output_48k=true` | Local VoxCPM-2B-Pack |

## Per-Task Temporary Override

During `render`, `test-tts`, or `export-jianying`, override the saved voice profile (including engine-specific options via repeatable `--voice-option key=value`) for a single run without modifying `voice_config.toml`:

```bash
film-narration render \
  --script script_validated.json \
  --videos movie.mp4 \
  --tts-engine edge_tts \
  --voice-name zh-CN-YunjianNeural \
  --voice-rate 1.05 \
  --voice-option style_instruction="语速紧凑、悬疑低沉"
```
