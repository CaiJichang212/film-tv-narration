# NarratoAI Film & TV Narration Rules

1. **Secrets Hygiene**: Never read, print, or echo raw TTS/ASR keys (`config/mimo_tts.env`, `config.env`). Inspect via `film-narration voice-config show` or `wt.pyz voice-config-show`.
2. **Distribution Safety**: Keep `config/mimo_tts.env` gitignored (`chmod 600`); store custom voice overrides in `~/.gemini/config/narratoai-film-narration/voice_config.toml`.
3. **Fixed Gemini 4 Policy**: Route all narration workers via `swarm` using Gemini 4 models per `skills/film-tv-narration/references/model-routing.md` (Claude & `Gemini 4 Carbon` excluded by default).
4. **Workflow Entry**: For Film & TV narration tasks or fresh `phase_b_handoff.md` / `stage5_handoff.md` sessions, load `skills/film-tv-narration/SKILL.md`.
5. **Rule–Enforcement**: Deterministic gates (CPS, sync, lint, masks, VF/render) live in `narration_core/`, CLI subcommands, and `tests/test_governance_lints.py`; do not duplicate CLI rules in prose.
