# Custom Voice Model (TTS) Configuration Reference

The plugin auto-selects the best default TTS engine:
1. If `<PLUGIN_DIR>/config/mimo_tts.env` (or `~/.config/video-recap/config.env`, `MIMO_ENV_FILE`, or `MIMO_TTS_API_KEY`) has a valid key, **`mimo_tts`** (`mimo-v2.5-tts`, default voice `冰糖`) activates automatically.
2. Otherwise, zero-config **`edge_tts`** (`zh-CN-YunxiNeural`) is used out-of-the-box.

Custom overrides persist outside the plugin repo in `~/.gemini/config/narratoai-film-narration/voice_config.toml` (`chmod 0600`).

## Optional MiMo Setup
Copy `config/mimo_tts.env.example` to `config/mimo_tts.env` (`chmod 600`, gitignored) and set `MIMO_SPEECH_API_KEY`. Never print or echo raw keys.

## CLI Commands

```bash
# Inspect active config (secrets automatically redacted)
film-narration voice-config show
# Or inside macOS sandbox (zero approval):
python3 <work_dir>/.narratoai/wt.pyz voice-config-show

# List all 12 supported engines & their full --option schemas
film-narration voice-config list-engines

# Import MiMo config from config/mimo_tts.env (or --source-env)
film-narration voice-config import-from-mimo-env

# Set active engine & options
film-narration voice-config set \
  --engine <engine_id> \
  --voice-name <voice_id_or_ref_audio> \
  --rate 1.0 --pitch 1.0 \
  --option key=value

# Preview voice quality before full render
film-narration test-tts --text "他以为自己终于逃出了那间房，可真正的危险才刚刚醒来。" --output /tmp/voice_preview.mp3
```

## Supported TTS Engines (12 Total)

Run `film-narration voice-config list-engines` for full `--option` schemas.

| Category | Engine ID | Notes |
| :--- | :--- | :--- |
| **Cloud** | `mimo_tts` | Xiaomi MiMo (`mimo-v2.5-tts`, auto-loaded from `config/mimo_tts.env`) |
| **Cloud** | `edge_tts` | Microsoft Edge TTS (zero-config default; e.g. `zh-CN-YunxiNeural`, `en-US-AndrewNeural`) |
| **Cloud** | `doubaotts` | Volcengine Doubao TTS (`api_key` or legacy `appid`/`token`/`cluster`) |
| **Cloud** | `qwen3_tts` | Alibaba Qwen3 TTS (`qwen3-tts-flash`) |
| **Cloud** | `azure_speech` | Azure Speech Services (direct REST API) |
| **Cloud** | `soulvoice` | SoulVoice / CosyVoice2 (`voice_uri`) |
| **Local** | `indextts` / `indextts_macos` / `indextts2` | IndexTTS-1.5 / macOS MLX / IndexTTS-2 (zero-shot cloning & emotion) |
| **Local** | `omnivoice` | OmniVoice (`auto` / `voice_design` / `voice_clone`) |
| **Local** | `voxcpm_05b` / `voxcpm_2b` | VoxCPM-0.5B / 2B local services (`design` / `clone`, 48kHz) |

## Per-Run Temporary Override

Override the saved voice profile for a single `render`, `test-tts`, or `export-jianying` run without editing `voice_config.toml`:

```bash
film-narration render --script script_validated.json --videos movie.mp4 \
  --tts-engine edge_tts --voice-name zh-CN-YunjianNeural --voice-rate 1.05 \
  --voice-option style_instruction="语速紧凑、悬疑低沉"
```
