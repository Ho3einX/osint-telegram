"""Builds every integration from :class:`Settings` with a shared HTTP client, cache and call log."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from teleint.core.config import Settings
from teleint.integrations.funstat.client import FunStatClient
from teleint.integrations.github.client import GitHubClient
from teleint.integrations.google.cse import GoogleCseClient
from teleint.integrations.http import CallLog, HttpService, build_client
from teleint.integrations.sites.manifest import SiteChecker
from teleint.integrations.telegram.botapi import BotApiClient
from teleint.integrations.telegram.telethon_client import TelethonAdapter
from teleint.integrations.telegram.tme import TmeClient
from teleint.integrations.websearch.searxng import SearxngClient
from teleint.storage.cache import Cache, MemoryCache
from teleint.utils.rate_limiter import RateLimiter
from teleint.utils.retry import RetryableError, RetryPolicy


@dataclass
class Integrations:
    tme: TmeClient
    funstat: FunStatClient
    google: GoogleCseClient
    searxng: SearxngClient
    github: GitHubClient
    botapi: BotApiClient
    telethon: TelethonAdapter
    sites: SiteChecker
    call_log: CallLog
    client: httpx.AsyncClient

    def http_services(self) -> list[HttpService]:
        return [self.tme, self.funstat, self.google, self.searxng, self.github, self.botapi, self.sites]

    def web_search_engines(self) -> list[Any]:
        return [e for e in (self.google, self.searxng) if e.configured()]

    async def health(self, live: bool = False) -> list[dict[str, Any]]:
        out = []
        for svc in self.http_services():
            if live and svc.name in {"funstat", "github"}:
                out.append(await svc.healthcheck())
            else:
                out.append({"source": svc.name, "configured": svc.configured(), **svc.health.as_dict()})
        out.append(
            {
                "source": self.telethon.name,
                "configured": self.telethon.configured(),
                "state": "idle" if not self.telethon.calls else ("degraded" if self.telethon.errors else "healthy"),
                "ok": self.telethon.calls - self.telethon.errors,
                "failed": self.telethon.errors,
            }
        )
        return out

    async def aclose(self) -> None:
        await self.telethon.close()
        await self.client.aclose()


def build_integrations(
    settings: Settings, cache: Cache | None = None, client: httpx.AsyncClient | None = None, telethon_client: Any = None
) -> Integrations:
    s = settings.secrets
    client = client or build_client(
        settings.http.user_agent,
        settings.http.timeout,
        max_connections=max(settings.http.max_concurrency, settings.site_check_concurrency),
    )
    cache = cache or MemoryCache()
    log = CallLog()
    retry = RetryPolicy(attempts=settings.http.retries, retry_on=(RetryableError, httpx.TransportError))
    common = {"cache": cache, "call_log": log, "retry": retry, "cache_ttl": settings.cache_ttl}
    return Integrations(
        tme=TmeClient(client, limiter=RateLimiter(3, 1.0, burst=3), **common),
        funstat=FunStatClient(
            client,
            base_url=settings.funstat_base_url,
            token=s.get("TELEINT_FUNSTAT_TOKEN"),
            sensitive=settings.funstat_sensitive,
            max_cost=settings.funstat_max_cost,
            limiter=RateLimiter(settings.funstat_rate_per_sec, 1.0, burst=2),
            **common,
        ),
        google=GoogleCseClient(
            client,
            api_key=s.get("TELEINT_GOOGLE_API_KEY"),
            cx=s.get("TELEINT_GOOGLE_CX"),
            sunset=settings.google_cse_sunset,
            limiter=RateLimiter(1, 1.0, burst=1),
            **common,
        ),
        searxng=SearxngClient(
            client, instance_url=s.get("TELEINT_SEARXNG_URL"), limiter=RateLimiter(1, 1.0, burst=2), **common
        ),
        github=GitHubClient(
            client,
            token=s.get("TELEINT_GITHUB_TOKEN"),
            limiter=RateLimiter(25 if s.has("TELEINT_GITHUB_TOKEN") else 9, 60.0, burst=5),
            **common,
        ),
        botapi=BotApiClient(
            client, token=s.get("TELEINT_TELEGRAM_BOT_TOKEN"), limiter=RateLimiter(20, 1.0, burst=5), **common
        ),
        telethon=TelethonAdapter(
            s.get("TELEINT_TELEGRAM_API_ID"),
            s.get("TELEINT_TELEGRAM_API_HASH"),
            s.get("TELEINT_TELEGRAM_SESSION"),
            client=telethon_client,
        ),
        sites=SiteChecker(
            client,
            sherlock_url=settings.sherlock_manifest_url,
            wmn_url=settings.wmn_manifest_url,
            concurrency=settings.site_check_concurrency,
            limiter=RateLimiter(30, 1.0, burst=30),
            timeout=12.0,
            **common,
        ),
        call_log=log,
        client=client,
    )
