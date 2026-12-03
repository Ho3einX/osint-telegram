"""Helpers shared by the built-in modules for building findings with consistent provenance."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from teleint.core.models import Association, Category, Evidence, Finding, Status
from teleint.intelligence.confidence import estimate


def finding(
    module: str,
    category: Category,
    field: str,
    value: Any,
    source: str,
    status: Status,
    url: str | None = None,
    *,
    qualifier: str | None = None,
    entity: str | None = None,
    method: float = 1.0,
    confidence: float | None = None,
    event_time: datetime | None = None,
    absent: bool = False,
    association: Association | None = None,
    evidence: list[Evidence] | None = None,
    notes: str | None = None,
) -> Finding:
    return Finding(
        module=module,
        category=category,
        field=field,
        value=value,
        source=source,
        url=url,
        status=status,
        qualifier=qualifier,
        entity=entity,
        confidence=confidence if confidence is not None else estimate(source, status, method),
        event_time=event_time,
        absent=absent,
        association=association,
        evidence=evidence or [],
        notes=notes,
    )


def unavailable(module: str, category: Category, source: str, reason: str, field: str | None = None) -> Finding:
    """Record that a source could not be queried. This is not evidence that the data does not exist."""
    return Finding(
        module=module,
        category=category,
        field=field or f"{source}.availability",
        value=None,
        source=source,
        status=Status.UNAVAILABLE,
        confidence=0.0,
        notes=reason,
    )


NO_CREDENTIALS = "Unavailable \u2013 no credentials"


def no_credentials(module: str, category: Category, source: str, detail: str, field: str | None = None) -> Finding:
    """A source skipped because the operator supplied no token, key or session. Nothing is inferred from it."""
    return unavailable(module, category, source, f"{NO_CREDENTIALS} ({detail})", field)


def search_engine_gaps(module: str, category: Category, ctx) -> list[Finding]:
    """Explain, per engine, why web search did not run."""
    out = []
    google = ctx.integrations.google
    if google.sunset_reached():
        out.append(
            unavailable(
                module,
                category,
                "google_cse",
                f"Google Custom Search JSON API discontinued on {google.sunset.isoformat()}",
            )
        )
    elif not google.configured():
        out.append(
            no_credentials(module, category, "google_cse", "TELEINT_GOOGLE_API_KEY and TELEINT_GOOGLE_CX not set")
        )
    if not ctx.integrations.searxng.configured():
        out.append(
            unavailable(
                module, category, "searxng", "Unavailable \u2013 no SearXNG instance configured (TELEINT_SEARXNG_URL)"
            )
        )
    return out


def identity(ctx) -> dict[str, Any]:
    """Identity resolved by the stage-0 module, falling back to the raw validated target."""
    ident = dict(ctx.shared.get("identity") or {})
    ident.setdefault("username", ctx.target.username)
    ident.setdefault("id", ctx.target.numeric_id)
    return ident
