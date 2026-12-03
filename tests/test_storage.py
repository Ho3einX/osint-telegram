from datetime import UTC, datetime, timedelta

from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, update

from teleint.core.models import Category, Finding, InvestigationRequest, Status
from teleint.storage.cache import MemoryCache, RedisCache, SqlCache, cache_key
from teleint.storage.database import normalize_url
from teleint.storage.models import Base, Investigation, MonitoredTarget, ProfileSnapshot


def test_migration_matches_models(db):
    assert db.current_revision() == "0001"
    tables = set(inspect(db.engine).get_table_names())
    assert {
        "investigations",
        "findings",
        "audit_log",
        "monitored_targets",
        "profile_snapshots",
        "cache_entries",
        "discovered_resources",
        "discovery_runs",
    } <= tables
    with db.engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == []


def test_investigation_roundtrip_delete_and_purge(db):
    req = InvestigationRequest(target="fixture_user", modules=["m"], authorized=True, operator="op")
    inv = db.start_investigation(req, "username", retention_days=30)
    f = Finding(
        category=Category.PROFILE,
        field="display_name",
        value="X",
        source="telegram_web",
        status=Status.CONFIRMED,
        module="m",
    )
    db.finish_investigation(inv, [f], {"findings": 1})
    assert len(db.findings_for(inv)) == 1
    db.add_monitor("fixture_user", "op", "test", ttl_days=1)
    db.add_snapshot("fixture_user", "telegram_web", {"display_name": "X"}, "d1", ttl_days=1)
    db.audit("op", "investigation.start", "fixture_user", inv)
    counts = db.delete_target("fixture_user")
    assert counts == {"findings": 1, "investigations": 1, "snapshots": 1, "monitors": 1}
    assert all(a.target != "fixture_user" for a in db.audit_entries())

    inv2 = db.start_investigation(req, "username", retention_days=30)
    db.add_monitor("old_target", "op", "t", ttl_days=1)
    db.add_snapshot("old_target", "telegram_web", {}, "d", ttl_days=1)
    past = datetime.now(tz=UTC) - timedelta(days=2)
    with db.session() as s:
        s.execute(update(Investigation).where(Investigation.id == inv2).values(expires_at=past))
        s.execute(update(MonitoredTarget).values(expires_at=past))
        s.execute(update(ProfileSnapshot).values(expires_at=past))
    counts = db.purge_expired()
    assert counts["investigations"] == 1 and counts["monitors"] == 1 and counts["snapshots"] >= 1
    assert db.get_monitor("old_target") is None


def test_normalize_url():
    assert normalize_url("postgres://u:p@h/db").startswith("postgresql+psycopg://")
    assert normalize_url("sqlite:///x") == "sqlite:///x"


async def test_caches(db):
    for cache in (MemoryCache(), SqlCache(db)):
        await cache.set("k", {"a": 1}, ttl=60)
        assert await cache.get("k") == {"a": 1}
        await cache.set("e", 1, ttl=-1)
        assert await cache.get("e") is None
        await cache.delete("k")
        assert await cache.get("k") is None
    assert cache_key("a", 1) == cache_key("a", 1) != cache_key("a", 2)


async def test_redis_cache_with_stub_client():
    class Stub:
        def __init__(self):
            self.d = {}

        async def get(self, k):
            return self.d.get(k)

        async def set(self, k, v, ex=None):
            self.d[k] = v
            self.ex = ex

        async def delete(self, k):
            self.d.pop(k, None)

    stub = Stub()
    cache = RedisCache(stub)
    await cache.set("k", [1, 2], ttl=30)
    assert await cache.get("k") == [1, 2] and stub.ex == 30 and "teleint:k" in stub.d
