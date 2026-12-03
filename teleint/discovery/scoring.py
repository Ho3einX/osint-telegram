"""Compatibility scoring of discovered tools and APIs (0-100, with a per-criterion breakdown)."""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from typing import Any

WEIGHTS: dict[str, float] = {
    "telegram_relevance": 0.18,
    "feature_coverage": 0.12,
    "api_availability": 0.12,
    "documentation_quality": 0.08,
    "free_tier": 0.08,
    "reliability": 0.08,
    "maintenance": 0.12,
    "performance": 0.04,
    "integration_complexity": 0.08,
    "license_compatibility": 0.10,
}

LICENSE_SCORES: dict[str, float] = {
    "MIT": 1.0,
    "Apache-2.0": 1.0,
    "BSD-2-Clause": 1.0,
    "BSD-3-Clause": 1.0,
    "ISC": 1.0,
    "Unlicense": 1.0,
    "0BSD": 1.0,
    "MPL-2.0": 0.8,
    "LGPL-3.0": 0.7,
    "LGPL-2.1": 0.7,
    "BSL-1.0": 1.0,
    "CC-BY-4.0": 0.9,
    "CC-BY-SA-4.0": 0.7,
    "GPL-3.0": 0.3,
    "GPL-2.0": 0.3,
    "AGPL-3.0": 0.1,
    "NOASSERTION": 0.2,
}
FEATURE_TERMS = {
    "username": ["username", "user lookup", "resolve"],
    "channels": ["channel", "supergroup"],
    "groups": ["group", "chat"],
    "messages": ["message", "post", "search"],
    "history": ["history", "changes", "tracking", "monitor"],
    "analytics": ["analytics", "statistic", "stats", "metrics"],
    "api": ["api", "rest", "openapi", "swagger", "sdk"],
}


def license_score(spdx: str | None, kind: str) -> float:
    if kind == "api":
        return 0.6
    if not spdx:
        return 0.15
    return LICENSE_SCORES.get(spdx, 0.4)


def detect_features(text: str) -> list[str]:
    low = text.lower()
    return [name for name, terms in FEATURE_TERMS.items() if any(t in low for t in terms)]


def score_resource(res: dict[str, Any], now: datetime | None = None) -> tuple[float, dict[str, float]]:
    now = now or datetime.now(tz=UTC)
    text = " ".join(str(res.get(k) or "") for k in ("name", "description", "readme_excerpt", "topics_text"))
    low = text.lower()
    kind = res.get("kind", "repository")
    b: dict[str, float] = {}
    tg_hits = len(re.findall(r"telegram|t\.me|telethon|pyrogram|mtproto|tdlib", low))
    b["telegram_relevance"] = min(1.0, 0.35 * tg_hits) if tg_hits else 0.0
    feats = res.get("features") or detect_features(text)
    b["feature_coverage"] = min(1.0, len(feats) / 5)
    endpoints = len(res.get("endpoints") or [])
    if res.get("spec_url") or endpoints:
        b["api_availability"] = 1.0 if endpoints else 0.8
    elif re.search(r"\bapi\b|python library|pip install|sdk", low):
        b["api_availability"] = 0.5
    else:
        b["api_availability"] = 0.2
    doc = 0.0
    if res.get("documentation_url"):
        doc += 0.4
    if res.get("spec_url"):
        doc += 0.4
    if len(res.get("readme_excerpt") or "") > 400:
        doc += 0.3
    b["documentation_quality"] = min(1.0, doc or 0.1)
    free = str(res.get("free_tier") or "").lower()
    b["free_tier"] = 1.0 if kind == "repository" or "free" in free or "self-hosted" in free else (0.5 if free else 0.4)
    stars = res.get("stars") or 0
    b["reliability"] = min(1.0, math.log10(1 + stars) / 4) if kind == "repository" else 0.6
    last = res.get("last_push")
    if isinstance(last, str):
        try:
            last = datetime.fromisoformat(last.replace("Z", "+00:00"))
        except ValueError:
            last = None
    if res.get("archived"):
        b["maintenance"] = 0.05
    elif isinstance(last, datetime):
        age = (now - (last if last.tzinfo else last.replace(tzinfo=UTC))).days
        b["maintenance"] = 1.0 if age <= 90 else 0.7 if age <= 365 else 0.35 if age <= 730 else 0.1
    else:
        b["maintenance"] = 0.5 if kind == "api" else 0.3
    lang = str(res.get("language") or "").lower()
    b["performance"] = 0.8 if lang in {"go", "rust", "c++", "c"} else 0.6 if lang in {"python", "typescript"} else 0.5
    if kind == "api":
        b["integration_complexity"] = 0.9 if endpoints else 0.6
    else:
        b["integration_complexity"] = 0.8 if lang == "python" else 0.5
    b["license_compatibility"] = license_score(res.get("license"), kind)
    total = round(100 * sum(WEIGHTS[k] * v for k, v in b.items()), 1)
    return total, {k: round(v, 3) for k, v in b.items()}


def guardrail_flags(res: dict[str, Any], blocked_terms: list[str]) -> list[str]:
    """Terms that put a resource outside TELEINT's public-data scope."""
    text = " ".join(str(res.get(k) or "") for k in ("name", "description", "readme_excerpt"))
    text += " " + " ".join(f"{e.get('path', '')} {e.get('summary', '')}" for e in res.get("endpoints") or [])
    low = text.lower()
    return sorted({t for t in blocked_terms if t in low})
