"""
Outbound scrubber. Everything headed for a model provider passes through here.

Catches the things that leak by accident: keys pasted into chat, absolute paths
that carry a username, emails, and the contents of the data directory.
"""

from __future__ import annotations

import re
from pathlib import Path

import config

PATTERNS = [
    (re.compile(r"sk-ant-[A-Za-z0-9\-_]{20,}"), "[redacted-anthropic-key]"),
    (re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"), "[redacted-api-key]"),
    (re.compile(r"\bghp_[A-Za-z0-9]{30,}\b"), "[redacted-github-token]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[redacted-aws-key]"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b"), "[redacted-google-key]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
     "[redacted-token]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]{2,}"), "[redacted-email]"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[redacted-ip]"),
]


def _home_patterns() -> list[tuple[re.Pattern, str]]:
    out = []
    for base in {str(Path.home()), str(config.ROOT.parent), str(config.HOME)}:
        if len(base) > 3:
            out.append((re.compile(re.escape(base)), "~"))
    return out


def scrub(text: str, share_paths: bool = False) -> str:
    if not text:
        return text
    for pattern, replacement in PATTERNS:
        text = pattern.sub(replacement, text)
    if not share_paths:
        for pattern, replacement in _home_patterns():
            text = pattern.sub(replacement, text)
        text = re.sub(r"[A-Za-z]:\\Users\\[^\\\s\"']+", r"~", text)
    return text


def scrub_payload(obj, share_paths: bool = False):
    if isinstance(obj, str):
        return scrub(obj, share_paths)
    if isinstance(obj, list):
        return [scrub_payload(v, share_paths) for v in obj]
    if isinstance(obj, dict):
        return {k: scrub_payload(v, share_paths) for k, v in obj.items()}
    return obj
