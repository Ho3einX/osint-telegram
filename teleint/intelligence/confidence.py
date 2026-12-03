"""Source reliability and confidence estimation."""

from __future__ import annotations

from collections.abc import Iterable

from teleint.core.models import Status

SOURCE_RELIABILITY: dict[str, float] = {
    "telegram_mtproto": 0.95,
    "telegram_bot_api": 0.95,
    "telegram_web": 0.92,
    "teleint_snapshot": 0.9,
    "github": 0.85,
    "funstat": 0.7,
    "site_manifest": 0.55,
    "google_cse": 0.45,
    "searxng": 0.4,
    "operator_input": 1.0,
    "teleint": 0.9,
}

STATUS_CEILING: dict[Status, float] = {
    Status.CONFIRMED: 1.0,
    Status.OBSERVED: 0.85,
    Status.PROBABLE: 0.75,
    Status.UNVERIFIED: 0.5,
    Status.UNAVAILABLE: 0.0,
}


def reliability(source: str) -> float:
    return SOURCE_RELIABILITY.get(source.split(":", 1)[0], 0.4)


def estimate(source: str, status: Status, method_factor: float = 1.0) -> float:
    """Base confidence = source reliability x method factor, capped by the status ceiling."""
    return round(min(STATUS_CEILING[status], reliability(source) * max(0.0, min(1.0, method_factor))), 3)


def combine(confidences: Iterable[float], ceiling: float = 1.0) -> float:
    """Noisy-OR combination of independent corroborating evidence, capped by ``ceiling``."""
    remaining = 1.0
    for value in confidences:
        remaining *= 1.0 - max(0.0, min(1.0, value))
    return round(min(ceiling, 1.0 - remaining), 3)


def band(confidence: float) -> str:
    if confidence >= 0.85:
        return "high"
    if confidence >= 0.6:
        return "medium"
    if confidence > 0.0:
        return "low"
    return "none"
