"""Username normalization and variation generation."""

from __future__ import annotations

import re
import unicodedata

from teleint.security.validation import USERNAME_RE

_LEET = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
AFFIXES = ("real", "the", "official", "its", "iam", "im")
SUFFIXES = ("official", "real", "tg", "telegram", "channel", "chat", "news", "bot")


def normalize(username: str) -> str:
    value = unicodedata.normalize("NFKC", username).strip().lstrip("@").lower()
    value = re.sub(r"^(?:https?://)?(?:t\.me|telegram\.me)/(?:s/)?", "", value).strip("/")
    return value


def skeleton(username: str) -> str:
    """Comparison key that ignores separators, digits suffixes and leetspeak."""
    value = normalize(username).translate(_LEET)
    value = re.sub(r"[_.\-]", "", value)
    return re.sub(r"\d+$", "", value) or value


def generate_variations(username: str, limit: int = 20) -> list[str]:
    base = normalize(username)
    core = re.sub(r"\d+$", "", base).strip("_") or base
    parts = [p for p in re.split(r"[_.\-]+", core) if p]
    candidates: list[str] = []

    def add(value: str) -> None:
        value = value.strip("_")
        if value and value != base and value not in candidates and USERNAME_RE.match(value):
            candidates.append(value)

    add(core)
    if len(parts) > 1:
        add("".join(parts))
        add("_".join(parts))
        add("_".join(reversed(parts)))
    add(base.replace("_", ""))
    add(base.translate(_LEET))
    for affix in AFFIXES:
        add(f"{affix}{core}")
        add(f"{affix}_{core}")
    for suffix in SUFFIXES:
        add(f"{core}{suffix}")
        add(f"{core}_{suffix}")
    for n in ("1", "01", "2024", "2025", "2026"):
        add(f"{core}{n}")
    return candidates[:limit]
