"""Autonomous discovery engine: GitHub and web search, documentation analysis, scoring and cataloguing."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from teleint.discovery.catalog import DiscoveryCatalog
from teleint.discovery.scoring import detect_features, guardrail_flags, score_resource
from teleint.discovery.spec_parser import (
    COMMON_SPEC_PATHS,
    ApiSpec,
    SpecParseError,
    find_spec_urls_in_swagger_ui,
    parse_any,
    script_srcs,
)
from teleint.integrations.http import ApiError, HttpService, NotConfiguredError
from teleint.utils.logging import get_logger

log = get_logger("discovery")
SEEDS_PATH = Path(__file__).with_name("seeds.yaml")
CANDIDATE_THRESHOLD = 55.0


def load_seeds(path: Path | None = None) -> dict[str, Any]:
    return yaml.safe_load((path or SEEDS_PATH).read_text(encoding="utf-8"))


@dataclass
class DiscoveryStats:
    github_queries: int = 0
    web_queries: int = 0
    repositories_seen: int = 0
    web_results_seen: int = 0
    specs_found: int = 0
    new_resources: int = 0
    changed_resources: int = 0
    blocked: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


class SpecFetcher(HttpService):
    name = "doc_fetcher"

    async def text(self, url: str) -> str:
        resp = await self.request("GET", url, expect="text", operation="fetch_doc", cache_ttl=6 * 3600)
        return resp.data

    async def discover_spec(self, url: str) -> tuple[str, ApiSpec] | None:
        """Given a doc page or a spec URL, return the first parseable spec found."""
        try:
            body = await self.text(url)
        except ApiError:
            body = ""
        if body:
            try:
                return url, parse_any(body, url)
            except (SpecParseError, ValueError):
                pass
            scripts: dict[str, str] = {}
            for src in script_srcs(body, url)[:6]:
                try:
                    scripts[src] = await self.text(src)
                except ApiError:
                    continue
            for candidate in find_spec_urls_in_swagger_ui(body, scripts, url):
                found = await self._try(candidate)
                if found:
                    return found
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        for path in COMMON_SPEC_PATHS:
            found = await self._try(origin + path)
            if found:
                return found
        return None

    async def _try(self, url: str) -> tuple[str, ApiSpec] | None:
        try:
            text = await self.text(url)
            return url, parse_any(text, url)
        except (ApiError, SpecParseError, ValueError):
            return None


class DiscoveryEngine:
    def __init__(
        self,
        catalog: DiscoveryCatalog,
        github,
        fetcher: SpecFetcher,
        web_engines: list[Any] | None = None,
        seeds: dict[str, Any] | None = None,
    ) -> None:
        self.catalog = catalog
        self.github = github
        self.fetcher = fetcher
        self.web_engines = web_engines or []
        self.seeds = seeds or load_seeds()
        self.stats = DiscoveryStats()

    async def run(
        self,
        max_github_queries: int | None = None,
        github_pages: int = 1,
        per_page: int = 50,
        max_web_queries: int | None = None,
        analyze_docs: bool = True,
        readme_limit: int = 15,
    ) -> DiscoveryStats:
        queries = self.seeds.get("github_queries", [])[: max_github_queries or None]
        web_queries = self.seeds.get("web_queries", [])[: max_web_queries or None]
        run_id = self.catalog.start_run(queries + web_queries)
        await self._seed()
        repos = await self._github(queries, github_pages, per_page)
        await self._readmes(repos, readme_limit)
        await self._web(web_queries)
        if analyze_docs:
            await self._analyze_docs()
        self.catalog.finish_run(run_id, self.stats.as_dict())
        return self.stats

    async def _seed(self) -> None:
        for res in self.seeds.get("seed_resources", []):
            self._store({**res, "found_by": ["seed"]})

    async def _github(self, queries: list[str], pages: int, per_page: int) -> dict[str, dict[str, Any]]:
        repos: dict[str, dict[str, Any]] = {}
        for q in queries:
            for page in range(1, pages + 1):
                try:
                    data = await self.github.search_repos(q, per_page=per_page, page=page)
                except (ApiError, NotConfiguredError) as exc:
                    self.stats.errors.append(f"github '{q}' p{page}: {exc}")
                    break
                self.stats.github_queries += 1
                items = data.get("items") or []
                for it in items:
                    entry = repos.setdefault(it["full_name"], {"item": it, "queries": []})
                    entry["queries"].append(q)
                if len(items) < per_page:
                    break
        self.stats.repositories_seen = len(repos)
        for full_name, entry in repos.items():
            it = entry["item"]
            self._store(
                {
                    "key": f"repo:{full_name}",
                    "name": full_name,
                    "kind": "repository",
                    "repository_url": it.get("html_url"),
                    "website": it.get("homepage") or None,
                    "description": it.get("description"),
                    "license": (it.get("license") or {}).get("spdx_id"),
                    "stars": it.get("stargazers_count"),
                    "last_push": it.get("pushed_at"),
                    "archived": it.get("archived"),
                    "language": it.get("language"),
                    "topics_text": " ".join(it.get("topics") or []),
                    "found_by": [f"github:{q}" for q in entry["queries"]],
                }
            )
        return repos

    async def _readmes(self, repos: dict[str, dict[str, Any]], limit: int) -> None:
        ranked = sorted(repos.values(), key=lambda e: -(e["item"].get("stargazers_count") or 0))
        telegram = [
            e for e in ranked if "telegram" in (str(e["item"].get("description")) + e["item"]["full_name"]).lower()
        ][:limit]

        async def one(entry: dict[str, Any]) -> None:
            it = entry["item"]
            try:
                text = await self.github.readme(it["full_name"])
            except ApiError as exc:
                self.stats.errors.append(f"readme {it['full_name']}: {exc}")
                return
            if not text:
                return
            self._store(
                {
                    "key": f"repo:{it['full_name']}",
                    "name": it["full_name"],
                    "kind": "repository",
                    "description": it.get("description"),
                    "readme_excerpt": text[:4000],
                    "license": (it.get("license") or {}).get("spdx_id"),
                    "stars": it.get("stargazers_count"),
                    "last_push": it.get("pushed_at"),
                    "archived": it.get("archived"),
                    "language": it.get("language"),
                    "found_by": ["readme"],
                }
            )

        await asyncio.gather(*(one(e) for e in telegram))

    async def _web(self, queries: list[str]) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        if not self.web_engines:
            self.stats.errors.append("web discovery skipped: no search engine configured")
            return results
        for q in queries:
            for engine in self.web_engines:
                try:
                    hits = await engine.search(q, pages=2)
                except (ApiError, NotConfiguredError) as exc:
                    self.stats.errors.append(f"{engine.name} '{q}': {exc}")
                    continue
                self.stats.web_queries += 1
                results.extend(hits)
        seen = set()
        for hit in results:
            url = hit.get("url") or ""
            host = urlsplit(url).netloc.lower()
            if not host or url in seen:
                continue
            seen.add(url)
            if host.endswith("github.com"):
                parts = urlsplit(url).path.strip("/").split("/")
                if len(parts) >= 2:
                    self._store(
                        {
                            "key": f"repo:{parts[0]}/{parts[1]}",
                            "name": f"{parts[0]}/{parts[1]}",
                            "kind": "repository",
                            "repository_url": f"https://github.com/{parts[0]}/{parts[1]}",
                            "description": hit.get("snippet"),
                            "found_by": [f"web:{hit.get('query')}"],
                        }
                    )
                continue
            looks_like_api = any(k in url.lower() for k in ("api", "swagger", "openapi", "docs", "developer"))
            if looks_like_api:
                self._store(
                    {
                        "key": f"web:{host}",
                        "name": hit.get("title") or host,
                        "kind": "api",
                        "website": f"https://{host}",
                        "documentation_url": url,
                        "description": hit.get("snippet"),
                        "found_by": [f"web:{hit.get('query')}"],
                    }
                )
        self.stats.web_results_seen = len(seen)
        return results

    async def _analyze_docs(self) -> None:
        targets = [
            r
            for r in self.catalog.all()
            if r.kind == "api"
            and (r.spec_url or r.documentation_url)
            and r.integration_status not in {"rejected", "blocked"}
        ]

        async def one(row) -> None:
            url = row.spec_url or row.documentation_url
            found = await self.fetcher.discover_spec(url)
            if not found:
                return
            spec_url, spec = found
            self.stats.specs_found += 1
            self._store(
                {
                    "key": row.key,
                    "name": row.name,
                    "kind": "api",
                    "spec_url": spec_url,
                    "api_base_url": spec.base_url or row.api_base_url,
                    "auth_type": spec.auth_type,
                    "spec_digest": spec.digest,
                    "description": (spec.description or "")[:500] + " " + spec.title,
                    "endpoints": [
                        {"method": o.method, "path": o.path, "summary": o.summary, "cost": o.cost_hint}
                        for o in spec.operations
                    ],
                    "rate_limits": None,
                    "found_by": ["doc_analysis"],
                }
            )

        await asyncio.gather(*(one(r) for r in targets[:30]))

    def _store(self, data: dict[str, Any]) -> None:
        existing = self.catalog.get(data["key"])
        merged = dict(data)
        if existing is not None:
            for key in ("spec_url", "documentation_url", "api_base_url", "license", "stars", "auth_type", "free_tier"):
                if merged.get(key) is None and getattr(existing, key) is not None:
                    merged[key] = getattr(existing, key)
            if not merged.get("endpoints"):
                merged["endpoints"] = existing.endpoints
        text = " ".join(str(merged.get(k) or "") for k in ("name", "description", "readme_excerpt", "topics_text"))
        merged["features"] = detect_features(text)
        score, breakdown = score_resource(merged)
        merged["compatibility_score"] = score
        merged["score_breakdown"] = breakdown
        flags = guardrail_flags(merged, self.seeds.get("blocked_terms", []))
        if flags:
            merged["integration_status"] = "blocked"
            merged["score_breakdown"] = {**breakdown, "guardrail_flags": flags}
            self.stats.blocked += 1
        elif existing is None or existing.integration_status in {"discovered", "evaluated", "candidate"}:
            license_ok = breakdown["license_compatibility"] >= 0.6
            if merged.get("kind") == "api" and merged.get("endpoints") and score >= CANDIDATE_THRESHOLD:
                merged["integration_status"] = "candidate"
            elif score >= CANDIDATE_THRESHOLD and license_ok and breakdown["telegram_relevance"] > 0:
                merged["integration_status"] = "candidate"
            else:
                merged.setdefault("integration_status", "evaluated")
                if merged["integration_status"] == "discovered":
                    merged["integration_status"] = "evaluated"
        if merged.get("archived") and merged.get("integration_status") not in {"active", "blocked"}:
            merged["integration_status"] = "deprecated"
        for k in ("description", "readme_excerpt", "topics_text", "language"):
            merged.pop(k, None)
        _, changes = self.catalog.upsert(merged)
        if "new" in changes:
            self.stats.new_resources += 1
        elif changes:
            self.stats.changed_resources += 1
