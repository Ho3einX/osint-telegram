"""Shared HTTP service layer: retries, backoff, rate limits, caching, health and call accounting."""

from __future__ import annotations

import contextvars
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from teleint.core.models import SourceCall
from teleint.security.redaction import redact
from teleint.storage.cache import Cache, MemoryCache, cache_key
from teleint.utils.logging import get_logger
from teleint.utils.rate_limiter import RateLimiter
from teleint.utils.retry import RetryableError, RetryPolicy, retry_async

log = get_logger("http")
current_module: contextvars.ContextVar[str] = contextvars.ContextVar("teleint_module", default="core")

RETRY_STATUSES = {429, 500, 502, 503, 504}


class NotConfiguredError(RuntimeError):
    """The integration lacks credentials or configuration, so it cannot be called."""


class ApiError(RuntimeError):
    def __init__(self, source: str, message: str, status: int | None = None, body: Any = None) -> None:
        super().__init__(f"{source}: {message}")
        self.source = source
        self.status = status
        self.body = body


@dataclass
class Health:
    ok: int = 0
    failed: int = 0
    cached: int = 0
    last_error: str | None = None
    last_status: int | None = None
    last_latency_ms: float | None = None
    total_latency_ms: float = 0.0

    @property
    def state(self) -> str:
        if self.ok == 0 and self.failed == 0:
            return "idle"
        if self.failed and not self.ok:
            return "down"
        return "degraded" if self.failed else "healthy"

    def as_dict(self) -> dict[str, Any]:
        avg = self.total_latency_ms / self.ok if self.ok else None
        return {
            "state": self.state,
            "ok": self.ok,
            "failed": self.failed,
            "cached": self.cached,
            "last_status": self.last_status,
            "last_error": self.last_error,
            "avg_latency_ms": round(avg, 1) if avg else None,
        }


@dataclass
class CallLog:
    calls: list[SourceCall] = field(default_factory=list)
    by_module: dict[str, list[SourceCall]] = field(default_factory=dict)

    def add(self, call: SourceCall) -> None:
        self.calls.append(call)
        self.by_module.setdefault(current_module.get(), []).append(call)


@dataclass
class Response:
    status: int
    data: Any
    url: str
    headers: dict[str, str]
    cached: bool = False


class HttpService:
    """Base class for every integration. Subclasses set ``name`` and call :meth:`request`."""

    name = "http"

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str = "",
        cache: Cache | None = None,
        cache_ttl: float = 3600.0,
        limiter: RateLimiter | None = None,
        retry: RetryPolicy | None = None,
        call_log: CallLog | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> None:
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.cache = cache or MemoryCache()
        self.cache_ttl = cache_ttl
        self.limiter = limiter or RateLimiter(5, 1.0, burst=5)
        self.retry = retry or RetryPolicy(attempts=4, retry_on=(RetryableError, httpx.TransportError))
        self.call_log = call_log or CallLog()
        self.headers = headers or {}
        self.timeout = timeout
        self.health = Health()

    def _url(self, path: str) -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        return f"{self.base_url}/{path.lstrip('/')}"

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | list[tuple[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
        json_body: Any = None,
        expect: str = "json",
        use_cache: bool = True,
        cache_ttl: float | None = None,
        operation: str | None = None,
        ok_statuses: tuple[int, ...] = (200,),
        follow_redirects: bool = True,
        cost: float | None = None,
    ) -> Response:
        url = self._url(path)
        operation = operation or path
        merged_headers = {**self.headers, **(headers or {})}
        key = cache_key(self.name, method, url, params, json_body, expect, sorted(merged_headers.items()))
        if use_cache and method.upper() == "GET":
            hit = await self.cache.get(key)
            if hit is not None:
                self.health.cached += 1
                self.call_log.add(
                    SourceCall(
                        source=self.name,
                        operation=operation,
                        ok=True,
                        status_code=hit.get("status"),
                        cached=True,
                        duration_ms=0.0,
                    )
                )
                return Response(status=hit["status"], data=hit["data"], url=hit["url"], headers={}, cached=True)

        started = time.perf_counter()

        async def attempt() -> httpx.Response:
            await self.limiter.acquire()
            resp = await self.client.request(
                method,
                url,
                params=params,
                headers=merged_headers,
                json=json_body,
                timeout=self.timeout,
                follow_redirects=follow_redirects,
            )
            if resp.status_code in RETRY_STATUSES and resp.status_code not in ok_statuses:
                retry_after = _retry_after(resp)
                if resp.status_code == 429 and retry_after:
                    self.limiter.penalize(min(retry_after, 60))
                raise RetryableError(f"HTTP {resp.status_code}", retry_after=retry_after)
            return resp

        def on_retry(n: int, exc: BaseException, delay: float) -> None:
            log.info(
                "retrying",
                extra={"source": self.name, "attempt": n, "delay": round(delay, 2), "error": redact(str(exc))},
            )

        try:
            resp = await retry_async(attempt, self.retry, on_retry=on_retry)
        except (RetryableError, httpx.HTTPError) as exc:
            self._fail(operation, None, started, str(exc))
            raise ApiError(self.name, redact(str(exc)) or exc.__class__.__name__) from exc

        elapsed = (time.perf_counter() - started) * 1000
        if resp.status_code not in ok_statuses:
            body = _safe_body(resp)
            self._fail(operation, resp.status_code, started, f"HTTP {resp.status_code}")
            detail = body.get("message") or body.get("detail") or body.get("title") if isinstance(body, dict) else None
            message = f"HTTP {resp.status_code}" + (f": {redact(str(detail))[:200]}" if detail else "")
            raise ApiError(self.name, message, status=resp.status_code, body=body)

        data: Any
        if expect == "json":
            try:
                data = resp.json()
            except ValueError as exc:
                self._fail(operation, resp.status_code, started, "invalid JSON")
                raise ApiError(self.name, "invalid JSON response", status=resp.status_code) from exc
        elif expect == "text":
            data = resp.text
        else:
            data = None
        self.health.ok += 1
        self.health.last_status = resp.status_code
        self.health.last_latency_ms = elapsed
        self.health.total_latency_ms += elapsed
        self.call_log.add(
            SourceCall(
                source=self.name,
                operation=operation,
                ok=True,
                status_code=resp.status_code,
                duration_ms=round(elapsed, 1),
                cost=cost,
            )
        )
        final_url = str(resp.url)
        if use_cache and method.upper() == "GET":
            await self.cache.set(
                key,
                {"status": resp.status_code, "data": data, "url": final_url},
                cache_ttl if cache_ttl is not None else self.cache_ttl,
            )
        return Response(status=resp.status_code, data=data, url=final_url, headers=dict(resp.headers))

    def _fail(self, operation: str, status: int | None, started: float, error: str) -> None:
        self.health.failed += 1
        self.health.last_status = status
        self.health.last_error = redact(error)
        self.call_log.add(
            SourceCall(
                source=self.name,
                operation=operation,
                ok=False,
                status_code=status,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
                error=redact(error),
            )
        )

    def configured(self) -> bool:
        return True

    async def healthcheck(self) -> dict[str, Any]:
        return {"source": self.name, "configured": self.configured(), **self.health.as_dict()}


def _retry_after(resp: httpx.Response) -> float | None:
    value = resp.headers.get("retry-after")
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _safe_body(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return resp.text[:500]


def build_client(user_agent: str, timeout: float, max_connections: int = 20) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": user_agent, "Accept-Language": "en"},
        timeout=httpx.Timeout(timeout),
        limits=httpx.Limits(max_connections=max_connections, max_keepalive_connections=max_connections),
    )
