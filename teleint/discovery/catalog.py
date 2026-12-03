"""Discovery database: upserts resources, records change history and integration status."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from teleint.storage.database import Database
from teleint.storage.models import DiscoveredResource, DiscoveryRun

STATUSES = (
    "discovered",
    "evaluated",
    "candidate",
    "scaffold_generated",
    "approved",
    "active",
    "rejected",
    "blocked",
    "deprecated",
)
TRACKED = ("documentation_url", "spec_url", "api_base_url", "license", "archived", "auth_type")


def _now() -> datetime:
    return datetime.now(tz=UTC)


class DiscoveryCatalog:
    def __init__(self, db: Database) -> None:
        self.db = db

    def upsert(self, data: dict[str, Any]) -> tuple[DiscoveredResource, list[str]]:
        now = _now()
        data = dict(data)
        if isinstance(data.get("last_push"), str):
            try:
                data["last_push"] = datetime.fromisoformat(data["last_push"].replace("Z", "+00:00"))
            except ValueError:
                data["last_push"] = None
        changes: list[str] = []
        with self.db.session() as s:
            row = s.scalar(select(DiscoveredResource).where(DiscoveredResource.key == data["key"]))
            if row is None:
                row = DiscoveredResource(
                    key=data["key"],
                    name=data.get("name") or data["key"],
                    kind=data.get("kind", "repository"),
                    first_seen_at=now,
                    last_checked_at=now,
                    integration_status=data.get("integration_status", "discovered"),
                    features=[],
                    endpoints=[],
                    changes=[],
                    found_by=[],
                    score_breakdown={},
                )
                s.add(row)
                changes.append("new")
            for key in TRACKED:
                if key in data and data[key] is not None and getattr(row, key) != data[key] and "new" not in changes:
                    changes.append(f"{key} changed: {getattr(row, key)!r} -> {data[key]!r}")
            if data.get("spec_digest") and row.spec_digest and row.spec_digest != data["spec_digest"]:
                changes.append("documentation updated (spec digest changed)")
            old_paths = {f"{e['method']} {e['path']}" for e in row.endpoints or []}
            new_paths = {f"{e['method']} {e['path']}" for e in data.get("endpoints") or []}
            if old_paths and new_paths:
                removed = sorted(old_paths - new_paths)
                added = sorted(new_paths - old_paths)
                if removed:
                    changes.append(f"deprecated or removed endpoints: {', '.join(removed[:10])}")
                if added:
                    changes.append(f"new endpoints: {', '.join(added[:10])}")
            if data.get("archived") and not row.archived and "new" not in changes:
                changes.append("repository archived")
            for key in (
                "name",
                "kind",
                "repository_url",
                "website",
                "documentation_url",
                "spec_url",
                "api_base_url",
                "auth_type",
                "free_tier",
                "rate_limits",
                "license",
                "stars",
                "last_push",
                "spec_digest",
                "compatibility_score",
            ):
                if key in data and data[key] is not None:
                    setattr(row, key, data[key])
            if "archived" in data:
                row.archived = int(bool(data["archived"]))
            if data.get("features"):
                row.features = sorted(set(row.features or []) | set(data["features"]))
            if data.get("endpoints") is not None and data.get("endpoints"):
                row.endpoints = data["endpoints"]
            if data.get("score_breakdown"):
                row.score_breakdown = data["score_breakdown"]
            if data.get("found_by"):
                row.found_by = sorted(set(row.found_by or []) | set(data["found_by"]))[:50]
            protected = {"active", "approved", "rejected"}
            if data.get("integration_status") and (row.integration_status not in protected or data.get("force_status")):
                row.integration_status = data["integration_status"]
            row.last_checked_at = now
            if changes:
                history = list(row.changes or [])
                history.append({"at": now.isoformat(), "changes": changes})
                row.changes = history[-25:]
            s.flush()
            s.expunge(row)
        return row, changes

    def get(self, key: str) -> DiscoveredResource | None:
        with self.db.session() as s:
            row = s.scalar(select(DiscoveredResource).where(DiscoveredResource.key == key))
            if row is not None:
                s.expunge(row)
            return row

    def all(self) -> list[DiscoveredResource]:
        with self.db.session() as s:
            rows = list(s.scalars(select(DiscoveredResource).order_by(DiscoveredResource.compatibility_score.desc())))
            for r in rows:
                s.expunge(r)
            return rows

    def set_status(self, key: str, status: str) -> None:
        if status not in STATUSES:
            raise ValueError(f"unknown status {status}")
        with self.db.session() as s:
            row = s.scalar(select(DiscoveredResource).where(DiscoveredResource.key == key))
            if row is None:
                raise KeyError(key)
            row.integration_status = status
            history = list(row.changes or [])
            history.append({"at": _now().isoformat(), "changes": [f"status -> {status}"]})
            row.changes = history[-25:]

    def start_run(self, queries: list[str]) -> int:
        with self.db.session() as s:
            run = DiscoveryRun(started_at=_now(), queries=queries, stats={})
            s.add(run)
            s.flush()
            return run.id

    def finish_run(self, run_id: int, stats: dict[str, Any]) -> None:
        with self.db.session() as s:
            run = s.get(DiscoveryRun, run_id)
            run.finished_at = _now()
            run.stats = stats

    def runs(self) -> list[DiscoveryRun]:
        with self.db.session() as s:
            rows = list(s.scalars(select(DiscoveryRun).order_by(DiscoveryRun.id.desc())))
            for r in rows:
                s.expunge(r)
            return rows
