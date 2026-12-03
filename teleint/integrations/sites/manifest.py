"""Username presence checks driven by public site manifests (data only, no third-party code is executed).

Supported formats:
* Sherlock ``data.json`` (MIT): https://github.com/sherlock-project/sherlock
* WhatsMyName ``wmn-data.json`` (CC BY-SA 4.0, archived 2026-11-09): https://github.com/WebBreacher/WhatsMyName
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from teleint.integrations.http import ApiError, HttpService


@dataclass
class SiteRule:
    name: str
    url: str
    main_url: str | None
    method: str
    error_type: str
    error_strings: list[str] = field(default_factory=list)
    exists_string: str | None = None
    exists_code: int | None = None
    missing_code: int | None = None
    regex: str | None = None
    nsfw: bool = False
    category: str | None = None
    source: str = "sherlock"

    def profile_url(self, username: str) -> str:
        return self.url.replace("{}", username).replace("{account}", username)

    def accepts(self, username: str) -> bool:
        if not self.regex:
            return True
        try:
            return re.search(self.regex, username) is not None
        except re.error:
            return True


def parse_sherlock(data: dict[str, Any]) -> list[SiteRule]:
    rules = []
    for name, site in data.items():
        if name.startswith("$") or not isinstance(site, dict) or "url" not in site:
            continue
        if site.get("urlProbe") or site.get("request_payload"):
            continue
        error_type = site.get("errorType", "status_code")
        if isinstance(error_type, list):
            error_type = error_type[0]
        msgs = site.get("errorMsg") or []
        rules.append(
            SiteRule(
                name=name,
                url=site["url"],
                main_url=site.get("urlMain"),
                method=(site.get("request_method") or "GET").upper(),
                error_type=error_type,
                error_strings=[msgs] if isinstance(msgs, str) else list(msgs),
                regex=site.get("regexCheck"),
                nsfw=bool(site.get("isNSFW")),
                source="sherlock",
            )
        )
    return rules


def parse_wmn(data: dict[str, Any]) -> list[SiteRule]:
    rules = []
    for site in data.get("sites", []):
        if site.get("post_body") or not site.get("uri_check"):
            continue
        rules.append(
            SiteRule(
                name=site["name"],
                url=site["uri_check"],
                main_url=site.get("uri_pretty"),
                method="GET",
                error_type="wmn",
                exists_string=site.get("e_string"),
                exists_code=site.get("e_code"),
                missing_code=site.get("m_code"),
                error_strings=[site["m_string"]] if site.get("m_string") else [],
                nsfw=site.get("cat") == "xx NSFW xx",
                category=site.get("cat"),
                source="whatsmyname",
            )
        )
    return rules


def evaluate(rule: SiteRule, status: int, body: str, final_url: str, requested_url: str) -> bool | None:
    """True when the profile appears to exist, False when absent, None when inconclusive."""
    if status >= 500 or status in (403, 429):
        return None
    if rule.error_type == "status_code":
        return 200 <= status < 300
    if rule.error_type == "message":
        if not 200 <= status < 400:
            return False
        return not any(msg and msg in body for msg in rule.error_strings)
    if rule.error_type == "response_url":
        return 200 <= status < 300 and final_url.rstrip("/") == requested_url.rstrip("/")
    if rule.error_type == "wmn":
        if rule.exists_code == status and rule.exists_string and rule.exists_string in body:
            return True
        if rule.missing_code == status or any(m and m in body for m in rule.error_strings):
            return False
        return None
    return None


class SiteChecker(HttpService):
    name = "site_manifest"

    def __init__(self, *args: Any, sherlock_url: str, wmn_url: str, concurrency: int = 16, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.sherlock_url = sherlock_url
        self.wmn_url = wmn_url
        self.concurrency = concurrency

    async def load_rules(self, fmt: str = "sherlock") -> list[SiteRule]:
        url = self.sherlock_url if fmt == "sherlock" else self.wmn_url
        resp = await self.request("GET", url, operation=f"manifest.{fmt}", cache_ttl=24 * 3600)
        return parse_sherlock(resp.data) if fmt == "sherlock" else parse_wmn(resp.data)

    async def check(
        self, username: str, rules: list[SiteRule], include_nsfw: bool = False, skip: set[str] | None = None
    ) -> list[dict[str, Any]]:
        sem = asyncio.Semaphore(self.concurrency)
        skip = {s.lower() for s in (skip or set())}

        async def one(rule: SiteRule) -> dict[str, Any] | None:
            if (rule.nsfw and not include_nsfw) or rule.name.lower() in skip or not rule.accepts(username):
                return None
            url = rule.profile_url(username)
            async with sem:
                try:
                    await self.limiter.acquire()
                    resp = await self.client.request(
                        rule.method if rule.method in {"GET", "HEAD"} else "GET",
                        url,
                        follow_redirects=rule.error_type != "response_url",
                        timeout=self.timeout or 12.0,
                    )
                    body = resp.text if rule.error_type in {"message", "wmn"} else ""
                    verdict = evaluate(rule, resp.status_code, body, str(resp.url), url)
                    status = resp.status_code
                    error = None
                except httpx.HTTPError as exc:
                    verdict, status, error = None, None, type(exc).__name__
            if verdict is True:
                self.health.ok += 1
            elif verdict is None:
                self.health.failed += 1 if error else 0
            return {
                "site": rule.name,
                "url": url,
                "exists": verdict,
                "status": status,
                "error": error,
                "manifest": rule.source,
                "category": rule.category,
            }

        results = await asyncio.gather(*(one(r) for r in rules))
        return [r for r in results if r is not None]


__all__ = ["ApiError", "SiteChecker", "SiteRule", "evaluate", "parse_sherlock", "parse_wmn"]
