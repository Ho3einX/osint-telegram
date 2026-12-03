"""Discovery report: ranked Markdown and JSON views of the discovery database."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from teleint.discovery.catalog import DiscoveryCatalog


def rows(catalog: DiscoveryCatalog) -> list[dict[str, Any]]:
    out = []
    for r in catalog.all():
        out.append(
            {
                "key": r.key,
                "name": r.name,
                "kind": r.kind,
                "repository_url": r.repository_url,
                "website": r.website,
                "documentation_url": r.documentation_url,
                "spec_url": r.spec_url,
                "api_base_url": r.api_base_url,
                "features": r.features,
                "auth_type": r.auth_type,
                "free_tier": r.free_tier,
                "rate_limits": r.rate_limits,
                "license": r.license,
                "stars": r.stars,
                "archived": bool(r.archived),
                "last_push": r.last_push.isoformat() if r.last_push else None,
                "last_checked_at": r.last_checked_at.isoformat() if r.last_checked_at else None,
                "integration_status": r.integration_status,
                "compatibility_score": r.compatibility_score,
                "score_breakdown": r.score_breakdown,
                "endpoints": len(r.endpoints or []),
                "recent_changes": (r.changes or [])[-3:],
            }
        )
    return out


def write_reports(
    catalog: DiscoveryCatalog, out_dir: Path, stats: dict[str, Any] | None = None, top: int = 60
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    data = rows(catalog)
    now = datetime.now(tz=UTC).isoformat()
    json_path = out_dir / "discovery-report.json"
    json_path.write_text(
        json.dumps({"generated_at": now, "stats": stats or {}, "resources": data}, indent=2, default=str),
        encoding="utf-8",
    )
    by_status: dict[str, int] = {}
    for r in data:
        by_status[r["integration_status"]] = by_status.get(r["integration_status"], 0) + 1
    lines = [
        "# TELEINT discovery report",
        "",
        f"Generated: {now}",
        "",
        f"Resources in catalog: {len(data)}",
        "",
        "Status counts: " + ", ".join(f"{k}={v}" for k, v in sorted(by_status.items())),
        "",
    ]
    if stats:
        lines += ["## Run statistics", "", "```", json.dumps(stats, indent=2, default=str), "```", ""]
    lines += [
        "## Ranked resources",
        "",
        "| # | Score | Status | Name | Kind | License | Stars | Last push | Endpoints |",
        "|---|------:|--------|------|------|---------|------:|-----------|----------:|",
    ]
    for i, r in enumerate(data[:top], 1):
        url = r["repository_url"] or r["documentation_url"] or r["website"] or ""
        name = f"[{r['name']}]({url})" if url else r["name"]
        lines.append(
            f"| {i} | {r['compatibility_score']:.1f} | {r['integration_status']} | {name} | {r['kind']} | "
            f"{r['license'] or ''} | {r['stars'] or ''} | {(r['last_push'] or '')[:10]} | {r['endpoints']} |"
        )
    changed = [
        r
        for r in data
        if r["recent_changes"] and any(c for entry in r["recent_changes"] for c in entry["changes"] if c != "new")
    ]
    if changed:
        lines += ["", "## Detected changes", ""]
        for r in changed[:40]:
            last = r["recent_changes"][-1]
            lines.append(f"* **{r['name']}** ({last['at'][:10]}): " + "; ".join(last["changes"]))
    blocked = [r for r in data if r["integration_status"] == "blocked"]
    if blocked:
        lines += ["", "## Blocked by guardrails", ""]
        for r in blocked[:40]:
            lines.append(f"* {r['name']}: {', '.join(r['score_breakdown'].get('guardrail_flags', []))}")
    md_path = out_dir / "discovery-report.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path, json_path
