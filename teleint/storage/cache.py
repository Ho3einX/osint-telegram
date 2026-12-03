"""Response caches: in-memory, SQL-backed (default) and Redis (optional)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from typing import Any, Protocol

from sqlalchemy import delete, select

from teleint.storage.models import CacheEntry


def cache_key(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


class Cache(Protocol):
    async def get(self, key: str) -> Any | None: ...

    async def set(self, key: str, value: Any, ttl: float) -> None: ...

    async def delete(self, key: str) -> None: ...


class MemoryCache:
    def __init__(self, max_items: int = 5000) -> None:
        self._data: dict[str, tuple[float, Any]] = {}
        self.max_items = max_items
        self.hits = 0
        self.misses = 0

    async def get(self, key: str) -> Any | None:
        item = self._data.get(key)
        if item is None or item[0] < time.time():
            self._data.pop(key, None)
            self.misses += 1
            return None
        self.hits += 1
        return item[1]

    async def set(self, key: str, value: Any, ttl: float) -> None:
        if len(self._data) >= self.max_items:
            oldest = min(self._data, key=lambda k: self._data[k][0])
            self._data.pop(oldest, None)
        self._data[key] = (time.time() + ttl, value)

    async def delete(self, key: str) -> None:
        self._data.pop(key, None)


class SqlCache:
    """Persists cache entries in the ``cache_entries`` table of the main database."""

    def __init__(self, database) -> None:
        self.db = database
        self.hits = 0
        self.misses = 0

    def _get(self, key: str) -> Any | None:
        with self.db.session() as s:
            row = s.get(CacheEntry, key)
            if row is None or row.expires_at < time.time():
                return None
            return json.loads(row.value)

    async def get(self, key: str) -> Any | None:
        value = await asyncio.to_thread(self._get, key)
        if value is None:
            self.misses += 1
        else:
            self.hits += 1
        return value

    def _set(self, key: str, value: Any, ttl: float) -> None:
        with self.db.session() as s:
            row = s.get(CacheEntry, key)
            payload = json.dumps(value, default=str)
            if row is None:
                s.add(CacheEntry(key=key, value=payload, expires_at=time.time() + ttl))
            else:
                row.value = payload
                row.expires_at = time.time() + ttl

    async def set(self, key: str, value: Any, ttl: float) -> None:
        await asyncio.to_thread(self._set, key, value, ttl)

    async def delete(self, key: str) -> None:
        def _delete() -> None:
            with self.db.session() as s:
                s.execute(delete(CacheEntry).where(CacheEntry.key == key))

        await asyncio.to_thread(_delete)

    def size(self) -> int:
        with self.db.session() as s:
            return len(list(s.scalars(select(CacheEntry.key))))


class RedisCache:
    """Redis-backed cache for distributed deployments. Requires the ``redis`` extra."""

    def __init__(self, client: Any, prefix: str = "teleint:") -> None:
        self.client = client
        self.prefix = prefix
        self.hits = 0
        self.misses = 0

    @classmethod
    def from_url(cls, url: str) -> RedisCache:
        try:
            import redis.asyncio as redis_asyncio
        except ImportError as exc:
            raise RuntimeError("Install the redis extra: pip install 'teleint[redis]'") from exc
        return cls(redis_asyncio.from_url(url))

    async def get(self, key: str) -> Any | None:
        raw = await self.client.get(self.prefix + key)
        if raw is None:
            self.misses += 1
            return None
        self.hits += 1
        return json.loads(raw)

    async def set(self, key: str, value: Any, ttl: float) -> None:
        await self.client.set(self.prefix + key, json.dumps(value, default=str), ex=max(1, int(ttl)))

    async def delete(self, key: str) -> None:
        await self.client.delete(self.prefix + key)


def build_cache(backend: str, database=None, redis_url: str | None = None) -> Cache:
    if backend == "redis" and redis_url:
        return RedisCache.from_url(redis_url)
    if backend == "sqlite" and database is not None:
        return SqlCache(database)
    return MemoryCache()
