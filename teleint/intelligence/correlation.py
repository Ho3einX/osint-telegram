"""Correlation engine: merges module output into one evidence-tracked intelligence report."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from teleint.core.models import Category, Finding, Status
from teleint.intelligence.confidence import SOURCE_RELIABILITY, STATUS_CEILING, band, combine, reliability
from teleint.intelligence.entity_resolution import resolve_entities
from teleint.intelligence.evidence import STATUS_RANK, best_status, enforce_guardrails
from teleint.intelligence.timeline import build_timeline

SCALAR_PROFILE_FIELDS = {"display_name", "bio", "description", "numeric_id", "username", "entity_type"}


def _norm(value: Any) -> str:
    if isinstance(value, str):
        return " ".join(value.lower().split())
    return json.dumps(value, sort_keys=True, default=str)


class CorrelationEngine:
    def __init__(self, target: str, identity: dict[str, Any]) -> None:
        self.target = target
        self.identity = identity

    def run(self, findings: list[Finding], started: datetime, finished: datetime) -> dict[str, Any]:
        findings = [enforce_guardrails(f) for f in findings]
        resolution = resolve_entities(findings, self.target, self.identity)
        uf = resolution["resolver"]
        target_root = resolution["target_root"]

        def cluster(f: Finding) -> str | None:
            return uf.find(f.entity) if f.entity else None

        corroborations = self._corroborate(findings, cluster)
        contradictions = self._contradictions(findings, cluster, target_root)
        correlations = corroborations + self._username_correlation(findings) + self._url_correlation(findings)
        gaps = self._gaps(findings)
        sources = self._sources(findings)
        status_counts: dict[str, int] = defaultdict(int)
        for f in findings:
            status_counts[f.status.value] += 1
        return {
            "findings": findings,
            "entities": resolution["entities"],
            "correlations": correlations,
            "contradictions": contradictions,
            "timeline": build_timeline(findings, started, finished),
            "gaps": gaps,
            "sources": sources,
            "status_counts": dict(status_counts),
            "confidence_histogram": self._histogram(findings),
        }

    def _corroborate(self, findings: list[Finding], cluster) -> list[dict[str, Any]]:
        groups: dict[tuple, list[Finding]] = defaultdict(list)
        for f in findings:
            if f.status is Status.UNAVAILABLE or f.absent or f.value in (None, "", [], {}):
                continue
            if f.field in {"post", "web_reference", "summary", "search_summary", "site_checks"}:
                continue
            groups[(f.category.value, f.field, _norm(f.value), cluster(f))].append(f)
        out = []
        for (category, field, _value, entity), items in groups.items():
            sources = sorted({i.source for i in items})
            if len(sources) < 2:
                continue
            status = best_status([i.status for i in items])
            per_source = {}
            for i in items:
                per_source[i.source] = max(per_source.get(i.source, 0.0), i.confidence)
            conf = combine(per_source.values(), STATUS_CEILING[status])
            for i in items:
                i.confidence = max(i.confidence, conf if STATUS_RANK[i.status] >= STATUS_RANK[status] else i.confidence)
            out.append(
                {
                    "kind": "corroboration",
                    "description": f"{field} agrees across {len(sources)} independent sources",
                    "field": field,
                    "category": category,
                    "entity": entity,
                    "value": items[0].value,
                    "sources": sources,
                    "status": status.value,
                    "confidence": conf,
                    "evidence": [{"source": i.source, "url": i.url, "status": i.status_label} for i in items],
                }
            )
        return out

    def _contradictions(self, findings: list[Finding], cluster, target_root: str) -> list[dict[str, Any]]:
        by_field: dict[str, list[Finding]] = defaultdict(list)
        for f in findings:
            if (
                f.category is Category.PROFILE
                and f.field in SCALAR_PROFILE_FIELDS
                and not f.absent
                and f.value not in (None, "")
                and f.entity
                and cluster(f) == target_root
            ):
                by_field[f.field].append(f)
        out = []
        for field, items in by_field.items():
            values: dict[str, list[Finding]] = defaultdict(list)
            for f in items:
                values[_norm(f.value)].append(f)
            if len(values) < 2:
                continue
            out.append(
                {
                    "field": field,
                    "values": [
                        {
                            "value": fs[0].value,
                            "sources": sorted({x.source for x in fs}),
                            "status": best_status([x.status for x in fs]).value,
                            "collected_at": max(x.collected_at for x in fs).isoformat(),
                        }
                        for fs in values.values()
                    ],
                    "note": "Sources disagree. Third-party datasets may hold an older value; the platform's own answer "
                    "(Confirmed) reflects the current public state.",
                }
            )
        return out

    def _username_correlation(self, findings: list[Finding]) -> list[dict[str, Any]]:
        platforms = [
            f
            for f in findings
            if f.field in {"cross_platform_username", "github_account"}
            and not f.absent
            and f.status is not Status.UNAVAILABLE
        ]
        if not platforms:
            return []
        probable = [f for f in platforms if f.status is Status.PROBABLE]
        status = Status.PROBABLE if probable else Status.UNVERIFIED
        conf = (
            combine([f.confidence for f in probable], STATUS_CEILING[status])
            if probable
            else min(0.5, 0.1 + 0.02 * len(platforms))
        )
        names = sorted({(f.value or {}).get("site") or f.entity or "?" for f in platforms if isinstance(f.value, dict)})
        return [
            {
                "kind": "username_correlation",
                "description": f"The username exists on {len(platforms)} external platform profile(s). Shared usernames "
                "alone never establish common ownership.",
                "platforms": names,
                "status": status.value,
                "confidence": round(conf, 3),
                "evidence": [
                    {
                        "source": f.source,
                        "url": f.url,
                        "status": f.status_label,
                        "detail": [e.description for e in f.evidence],
                    }
                    for f in platforms[:50]
                ],
            }
        ]

    def _url_correlation(self, findings: list[Finding]) -> list[dict[str, Any]]:
        seen: dict[str, set[tuple[str, str]]] = defaultdict(set)
        for f in findings:
            urls: list[str] = []
            if isinstance(f.value, dict):
                urls += [u for u in f.value.get("urls") or [] if isinstance(u, str)]
            if isinstance(f.value, str) and f.field in {"bio", "description"}:
                urls += [w for w in f.value.split() if w.startswith(("http://", "https://"))]
            for u in urls:
                host = urlsplit(u).netloc.lower().removeprefix("www.")
                if host:
                    seen[host].add((f.module, f.field))
        out = []
        for host, places in seen.items():
            modules = {m for m, _ in places}
            if len(places) >= 2 and len(modules) >= 1:
                out.append(
                    {
                        "kind": "url_correlation",
                        "description": f"Domain {host} recurs in {len(places)} places",
                        "domain": host,
                        "places": sorted(f"{m}.{fld}" for m, fld in places),
                        "status": Status.OBSERVED.value,
                        "confidence": 0.6,
                        "evidence": [],
                    }
                )
        out.sort(key=lambda c: -len(c["places"]))
        return out[:30]

    @staticmethod
    def _gaps(findings: list[Finding]) -> dict[str, list[dict[str, Any]]]:
        unavailable = [
            {"field": f.field, "source": f.source, "module": f.module, "reason": f.notes}
            for f in findings
            if f.status is Status.UNAVAILABLE
        ]
        absent = [
            {"field": f.field, "source": f.source, "module": f.module, "url": f.url, "note": f.notes}
            for f in findings
            if f.absent and f.status is not Status.UNAVAILABLE
        ]
        return {"unavailable": unavailable, "does_not_exist": absent}

    @staticmethod
    def _sources(findings: list[Finding]) -> list[dict[str, Any]]:
        agg: dict[str, dict[str, Any]] = {}
        for f in findings:
            a = agg.setdefault(
                f.source,
                {
                    "source": f.source,
                    "reliability": reliability(f.source),
                    "findings": 0,
                    "urls": set(),
                    "statuses": defaultdict(int),
                },
            )
            a["findings"] += 1
            a["statuses"][f.status.value] += 1
            if f.url:
                a["urls"].add(f.url)
        out = []
        for a in agg.values():
            out.append(
                {
                    **a,
                    "urls": sorted(a["urls"])[:200],
                    "statuses": dict(a["statuses"]),
                    "reliability_band": band(a["reliability"]),
                    "known": a["source"] in SOURCE_RELIABILITY,
                }
            )
        out.sort(key=lambda x: -x["findings"])
        return out

    @staticmethod
    def _histogram(findings: list[Finding]) -> list[int]:
        bins = [0] * 10
        for f in findings:
            if f.status is Status.UNAVAILABLE:
                continue
            bins[min(9, int(f.confidence * 10))] += 1
        return bins
