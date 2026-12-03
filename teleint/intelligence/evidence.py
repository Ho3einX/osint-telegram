"""Evidence bookkeeping: status precedence and guardrails on what a finding may claim."""

from __future__ import annotations

from teleint.core.models import Category, Finding, Status

STATUS_RANK: dict[Status, int] = {
    Status.CONFIRMED: 4,
    Status.OBSERVED: 3,
    Status.PROBABLE: 2,
    Status.UNVERIFIED: 1,
    Status.UNAVAILABLE: 0,
}

CROSS_PLATFORM_CATEGORIES = {Category.RELATED_ACCOUNT, Category.FOOTPRINT}


def best_status(statuses: list[Status]) -> Status:
    return max(statuses, key=lambda s: STATUS_RANK[s]) if statuses else Status.UNAVAILABLE


def enforce_guardrails(finding: Finding) -> Finding:
    """Cross-platform identity claims can never be Confirmed; at most Probable with evidence, else Unverified."""
    entity = finding.entity or ""
    off_platform = not entity.startswith("tg:")
    if finding.category in CROSS_PLATFORM_CATEGORIES and off_platform and finding.status is Status.CONFIRMED:
        if finding.absent or finding.field.endswith(("_checks", "_summary", "summary")):
            return finding
        downgraded = Status.PROBABLE if len(finding.evidence) >= 2 else Status.UNVERIFIED
        return finding.model_copy(
            update={
                "status": downgraded,
                "confidence": min(finding.confidence, 0.75 if downgraded is Status.PROBABLE else 0.5),
            }
        )
    if finding.category in CROSS_PLATFORM_CATEGORIES and off_platform and finding.status is Status.PROBABLE:
        if len(finding.evidence) < 2:
            return finding.model_copy(update={"status": Status.UNVERIFIED, "confidence": min(finding.confidence, 0.5)})
    return finding
