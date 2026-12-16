#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Backward-compatible re-export shim delegating 100% to `narration_core.packaging`."""

from __future__ import annotations

from narration_core.packaging import (
    CHEAP_CLICKBAIT_WORDS,
    CONTRAST_MARKERS,
    DILUTING_CONJUNCTIONS,
    GREETING_OPENERS,
    PLATFORM_RULES,
    QUESTION_MARKERS,
    STAKES_KEYWORDS,
    TENSION_KEYWORDS,
    _GENERIC_STOPGRAMS,
    _extract_tokens,
    _is_cjk_heavy,
    _match_keywords_non_overlapping,
    _normalize_match_text,
    audit_packaging_markdown,
    extract_opening_excerpt,
    lint_packaging,
    normalize_core_drama_name,
    parse_packaging_markdown,
    score_opening_hook,
)

__all__ = [
    "PLATFORM_RULES",
    "CHEAP_CLICKBAIT_WORDS",
    "DILUTING_CONJUNCTIONS",
    "GREETING_OPENERS",
    "TENSION_KEYWORDS",
    "STAKES_KEYWORDS",
    "CONTRAST_MARKERS",
    "QUESTION_MARKERS",
    "_GENERIC_STOPGRAMS",
    "_is_cjk_heavy",
    "_normalize_match_text",
    "_match_keywords_non_overlapping",
    "_extract_tokens",
    "normalize_core_drama_name",
    "extract_opening_excerpt",
    "score_opening_hook",
    "lint_packaging",
    "parse_packaging_markdown",
    "audit_packaging_markdown",
]
