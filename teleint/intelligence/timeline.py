"""Timeline generation from timestamped findings."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from teleint.core.models import Finding


def _parse(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _label(f: Finding) -> str:
    v = f.value
    if f.field == "post" and isinstance(v, dict):
        return f"Post in @{v.get('channel')}: {(v.get('text') or '')[:80]}"
    if f.field.startswith("changed.") and isinstance(v, dict):
        return f"{v.get('field')} changed: {v.get('before')!s:.40} -> {v.get('after')!s:.40}"
    if f.field.startswith("historical."):
        return f"Historical {f.field.split('.', 1)[1]}: {v}"
    if f.field == "baseline":
        return "First TELEINT snapshot recorded"
    if f.field == "snapshot":
        return "TELEINT snapshot"
    return f"{f.field}: {str(v)[:80]}"


def build_timeline(findings: list[Finding], started: datetime, finished: datetime) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for f in findings:
        if f.event_time:
            events.append(
                {
                    "at": f.event_time.isoformat(),
                    "label": _label(f),
                    "category": f.category.value,
                    "source": f.source,
                    "status": f.status_label,
                    "url": f.url,
                    "kind": f.field,
                }
            )
        if f.field == "funstat.stats" and isinstance(f.value, dict):
            for key, label in (
                ("first_msg_date", "First public-group message indexed by FunStat"),
                ("last_msg_date", "Latest public-group message indexed by FunStat"),
            ):
                when = _parse(f.value.get(key))
                if when:
                    events.append(
                        {
                            "at": when.isoformat(),
                            "label": label,
                            "category": f.category.value,
                            "source": f.source,
                            "status": f.status_label,
                            "url": f.url,
                            "kind": key,
                        }
                    )
        if f.field == "github_account" and isinstance(f.value, dict):
            when = _parse(f.value.get("created_at"))
            if when:
                events.append(
                    {
                        "at": when.isoformat(),
                        "label": "GitHub account with the same login created",
                        "category": f.category.value,
                        "source": f.source,
                        "status": f.status_label,
                        "url": f.url,
                        "kind": "github_created",
                    }
                )
    events.append(
        {
            "at": started.isoformat(),
            "label": "Investigation started",
            "category": "system",
            "source": "teleint",
            "status": "Confirmed",
            "url": None,
            "kind": "investigation",
        }
    )
    events.append(
        {
            "at": finished.isoformat(),
            "label": "Investigation finished",
            "category": "system",
            "source": "teleint",
            "status": "Confirmed",
            "url": None,
            "kind": "investigation",
        }
    )
    events.sort(key=lambda e: e["at"])
    return events
