"""Database access: SQLite by default, PostgreSQL via ``TELEINT_DATABASE_URL``. Schema managed by Alembic."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine, delete, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from teleint.core.models import Finding, InvestigationRequest
from teleint.storage.models import (
    AuditLog,
    CacheEntry,
    FindingRow,
    Investigation,
    MonitoredTarget,
    ProfileSnapshot,
)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def _now() -> datetime:
    return datetime.now(tz=UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def normalize_url(url: str) -> str:
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


class Database:
    def __init__(self, url: str = "sqlite:///teleint.sqlite", echo: bool = False) -> None:
        self.url = normalize_url(url)
        kwargs: dict = {"echo": echo, "future": True}
        if self.url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False}
        self.engine: Engine = create_engine(self.url, **kwargs)
        if self.url.startswith("sqlite"):
            event.listen(self.engine, "connect", self._sqlite_pragmas)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    @staticmethod
    def _sqlite_pragmas(dbapi_conn, _record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    def upgrade(self, revision: str = "head") -> None:
        """Apply Alembic migrations up to ``revision``."""
        from alembic import command
        from alembic.config import Config

        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
        cfg.set_main_option("sqlalchemy.url", self.url.replace("%", "%%"))
        with self.engine.begin() as connection:
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, revision)

    def current_revision(self) -> str | None:
        from alembic.runtime.migration import MigrationContext

        with self.engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()

    @contextmanager
    def session(self) -> Iterator[Session]:
        session = self._sessions()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def audit(
        self,
        actor: str,
        action: str,
        target: str | None = None,
        investigation_id: str | None = None,
        details: dict | None = None,
    ) -> None:
        with self.session() as s:
            s.add(
                AuditLog(
                    at=_now(),
                    actor=actor,
                    action=action,
                    target=target,
                    investigation_id=investigation_id,
                    details=details or {},
                )
            )

    def audit_entries(self, limit: int = 200) -> list[AuditLog]:
        with self.session() as s:
            return list(s.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)))

    def start_investigation(self, request: InvestigationRequest, target_kind: str, retention_days: int) -> str:
        inv_id = str(uuid.uuid4())
        now = _now()
        with self.session() as s:
            s.add(
                Investigation(
                    id=inv_id,
                    target=request.target,
                    target_kind=target_kind,
                    depth=request.depth.value,
                    modules=request.modules,
                    operator=request.operator,
                    status="running",
                    started_at=now,
                    expires_at=now + timedelta(days=retention_days),
                )
            )
        return inv_id

    def finish_investigation(self, inv_id: str, findings: list[Finding], summary: dict, status: str = "done") -> None:
        with self.session() as s:
            inv = s.get(Investigation, inv_id)
            if inv is None:
                raise KeyError(inv_id)
            inv.status = status
            inv.finished_at = _now()
            inv.summary = summary
            for f in findings:
                s.add(
                    FindingRow(
                        investigation_id=inv_id,
                        module=f.module,
                        category=f.category.value,
                        field=f.field,
                        value=f.to_public_dict()["value"],
                        source=f.source,
                        url=f.url,
                        collected_at=f.collected_at,
                        confidence=f.confidence,
                        status=f.status.value,
                        qualifier=f.qualifier,
                        fingerprint=f.fingerprint(),
                        payload=f.to_public_dict(),
                    )
                )

    def investigations(self, target: str | None = None) -> list[Investigation]:
        with self.session() as s:
            q = select(Investigation).order_by(Investigation.started_at.desc())
            if target:
                q = q.where(Investigation.target == target)
            return list(s.scalars(q))

    def findings_for(self, inv_id: str) -> list[FindingRow]:
        with self.session() as s:
            return list(s.scalars(select(FindingRow).where(FindingRow.investigation_id == inv_id)))

    def add_monitor(self, target: str, submitted_by: str, reason: str, ttl_days: int) -> MonitoredTarget:
        now = _now()
        with self.session() as s:
            existing = s.scalar(select(MonitoredTarget).where(MonitoredTarget.target == target))
            if existing:
                existing.expires_at = now + timedelta(days=ttl_days)
                existing.reason = reason
                return existing
            row = MonitoredTarget(
                target=target,
                submitted_by=submitted_by,
                reason=reason,
                created_at=now,
                expires_at=now + timedelta(days=ttl_days),
            )
            s.add(row)
            return row

    def get_monitor(self, target: str) -> MonitoredTarget | None:
        with self.session() as s:
            row = s.scalar(select(MonitoredTarget).where(MonitoredTarget.target == target))
            if row and _aware(row.expires_at) <= _now():
                return None
            return row

    def monitors(self) -> list[MonitoredTarget]:
        with self.session() as s:
            return list(s.scalars(select(MonitoredTarget).order_by(MonitoredTarget.target)))

    def touch_monitor(self, target: str) -> None:
        with self.session() as s:
            row = s.scalar(select(MonitoredTarget).where(MonitoredTarget.target == target))
            if row:
                row.last_checked_at = _now()

    def add_snapshot(self, target: str, source: str, data: dict, digest: str, ttl_days: int) -> ProfileSnapshot:
        now = _now()
        with self.session() as s:
            row = ProfileSnapshot(
                target=target,
                observed_at=now,
                source=source,
                data=data,
                digest=digest,
                expires_at=now + timedelta(days=ttl_days),
            )
            s.add(row)
            return row

    def snapshots(self, target: str) -> list[ProfileSnapshot]:
        with self.session() as s:
            q = (
                select(ProfileSnapshot)
                .where(ProfileSnapshot.target == target)
                .order_by(ProfileSnapshot.observed_at, ProfileSnapshot.id)
            )
            return list(s.scalars(q))

    def delete_target(self, target: str) -> dict[str, int]:
        """Delete every stored record about ``target``: investigations, findings, snapshots, monitor entry."""
        counts: dict[str, int] = {}
        with self.session() as s:
            inv_ids = list(s.scalars(select(Investigation.id).where(Investigation.target == target)))
            counts["findings"] = s.execute(delete(FindingRow).where(FindingRow.investigation_id.in_(inv_ids))).rowcount
            counts["investigations"] = s.execute(delete(Investigation).where(Investigation.target == target)).rowcount
            counts["snapshots"] = s.execute(delete(ProfileSnapshot).where(ProfileSnapshot.target == target)).rowcount
            counts["monitors"] = s.execute(delete(MonitoredTarget).where(MonitoredTarget.target == target)).rowcount
            for row in s.scalars(select(AuditLog).where(AuditLog.target == target)):
                row.target = "[deleted]"
                row.details = {"redacted": True}
        return counts

    def purge_expired(self) -> dict[str, int]:
        """Apply retention TTLs: expired investigations, snapshots, monitors and cache rows are removed."""
        now = _now()
        counts: dict[str, int] = {}
        with self.session() as s:
            inv_ids = list(s.scalars(select(Investigation.id).where(Investigation.expires_at <= now)))
            counts["findings"] = s.execute(delete(FindingRow).where(FindingRow.investigation_id.in_(inv_ids))).rowcount
            counts["investigations"] = s.execute(delete(Investigation).where(Investigation.id.in_(inv_ids))).rowcount
            counts["snapshots"] = s.execute(delete(ProfileSnapshot).where(ProfileSnapshot.expires_at <= now)).rowcount
            expired = list(s.scalars(select(MonitoredTarget.target).where(MonitoredTarget.expires_at <= now)))
            if expired:
                s.execute(delete(ProfileSnapshot).where(ProfileSnapshot.target.in_(expired)))
            counts["monitors"] = s.execute(delete(MonitoredTarget).where(MonitoredTarget.expires_at <= now)).rowcount
            counts["cache"] = s.execute(delete(CacheEntry).where(CacheEntry.expires_at <= now.timestamp())).rowcount
        return counts


def open_database(url: str) -> Database:
    db = Database(url)
    db.upgrade()
    return db
