"""Implementation of the search integration layer."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from teleint.integrations.http import ApiError, NotConfiguredError

QUERY_TEMPLATES: dict[str, str] = {
    "username_exact": '"{username}"',
    "username_at": '"@{username}"',
    "tme_link": '"t.me/{username}"',
    "telegram_site": 'site:t.me "{username}"',
    "group_links": '"t.me/" "{username}" (group OR chat OR channel)',
    "channel_index": '"{username}" (site:tgstat.com OR site:telemetr.io OR site:tlgrm.eu)',
    "profile_refs": '"{username}" (telegram OR tg) -site:t.me',
    "numeric_id": '"{numeric_id}" telegram',
    "phrase": '"{phrase}"',
}

DEPTH_TEMPLATES: dict[str, list[str]] = {
    "quick": ["tme_link", "username_at"],
    "standard": ["tme_link", "username_at", "telegram_site", "username_exact", "channel_index"],
    "deep": [
        "tme_link",
        "username_at",
        "telegram_site",
        "username_exact",
        "channel_index",
        "group_links",
        "profile_refs",
    ],
}

_TRACKING = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "fbclid", "gclid", "ref"}
TME_RE = re.compile(
    r"(?:https?://)?(?:t\.me|telegram\.me)/(?:s/)?(joinchat/[A-Za-z0-9_-]+|\+[A-Za-z0-9_-]+|"
    r"[A-Za-z][A-Za-z0-9_]{3,31})(?:/(\d+))?",
    re.I,
)
_RESERVED_TME = {
    "share",
    "addstickers",
    "addemoji",
    "proxy",
    "socks",
    "iv",
    "login",
    "setlanguage",
    "confirmphone",
    "contact",
    "addlist",
    "boost",
    "invoice",
    "s",
}


def canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.").removeprefix("m.")
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if k.lower() not in _TRACKING))
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, query, ""))


def extract_tme_links(text: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for match in TME_RE.finditer(text or ""):
        name, post = match.group(1), match.group(2)
        if name.lower() in _RESERVED_TME:
            continue
        invite = name.startswith("+") or name.lower().startswith("joinchat/")
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "name": name,
                "invite": invite,
                "post": int(post) if post else None,
                "url": f"https://t.me/{name}" + (f"/{post}" if post else ""),
            }
        )
    return out


@dataclass
class SearchHit:
    url: str
    title: str | None
    snippet: str | None
    engines: list[str]
    queries: list[str]
    rank: int
    score: float = 0.0
    collected_at: datetime = field(default_factory=lambda: datetime.now(tz=UTC))

    def as_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "title": self.title,
            "snippet": self.snippet,
            "engines": self.engines,
            "queries": self.queries,
            "rank": self.rank,
            "score": self.score,
            "collected_at": self.collected_at.isoformat(),
        }


def score_hit(hit: SearchHit, username: str | None, numeric_id: int | None = None) -> float:
    """Relevance in [0, 1]: where the indicator appears (URL path, title, snippet) and engine agreement."""
    score = 0.0
    path = urlsplit(hit.url).path.lower()
    title = (hit.title or "").lower()
    snippet = (hit.snippet or "").lower()
    if username:
        u = username.lower()
        if re.search(rf"(^|[/@=]){re.escape(u)}($|[/?#])", path):
            score += 0.4
        elif u in path:
            score += 0.2
        if u in title:
            score += 0.2
        if f"@{u}" in snippet or f"@{u}" in title:
            score += 0.15
        elif re.search(rf"\b{re.escape(u)}\b", snippet):
            score += 0.1
    if numeric_id is not None and str(numeric_id) in f"{path} {title} {snippet}":
        score += 0.3
    score += min(0.15, 0.05 * (len(set(hit.engines)) - 1) + 0.03 * (len(set(hit.queries)) - 1))
    score += max(0.0, 0.1 - 0.01 * (hit.rank - 1))
    return round(min(1.0, score), 3)


def build_queries(
    depth: str, username: str | None, numeric_id: int | None = None, phrases: list[str] | None = None
) -> list[tuple[str, str]]:
    queries: list[tuple[str, str]] = []
    if username:
        for key in DEPTH_TEMPLATES[depth]:
            queries.append((key, QUERY_TEMPLATES[key].format(username=username)))
    if numeric_id is not None:
        queries.append(("numeric_id", QUERY_TEMPLATES["numeric_id"].format(numeric_id=numeric_id)))
    for phrase in phrases or []:
        clean = phrase.replace('"', "").strip()
        if clean:
            queries.append(("phrase", QUERY_TEMPLATES["phrase"].format(phrase=clean)))
    return queries


class SearchService:
    """Runs templated queries across every configured engine and merges the results."""

    def __init__(self, engines: list[Any]) -> None:
        self.engines = engines
        self.errors: list[str] = []

    async def run(
        self, queries: list[tuple[str, str]], pages: int = 1, username: str | None = None, numeric_id: int | None = None
    ) -> list[SearchHit]:
        merged: dict[str, SearchHit] = {}

        async def one(engine: Any, template: str, query: str) -> list[dict[str, Any]]:
            try:
                return await engine.search(query, pages=pages)
            except (ApiError, NotConfiguredError) as exc:
                self.errors.append(f"{engine.name}:{template}: {exc}")
                return []

        tasks = [one(e, t, q) for e in self.engines for t, q in queries]
        for batch in await asyncio.gather(*tasks):
            for item in batch:
                if not item.get("url"):
                    continue
                key = canonical_url(item["url"])
                engine = item.get("engine", "?")
                if key in merged:
                    hit = merged[key]
                    hit.engines = sorted(set(hit.engines) | {engine})
                    hit.queries = sorted(set(hit.queries) | {item.get("query", "")})
                    hit.rank = min(hit.rank, item.get("rank") or hit.rank)
                else:
                    merged[key] = SearchHit(
                        url=item["url"],
                        title=item.get("title"),
                        snippet=item.get("snippet"),
                        engines=[engine],
                        queries=[item.get("query", "")],
                        rank=item.get("rank") or 99,
                    )
        hits = list(merged.values())
        for hit in hits:
            hit.score = score_hit(hit, username, numeric_id)
        hits.sort(key=lambda h: (-h.score, h.rank))
        return hits


async def shared_sweep(ctx) -> dict[str, Any]:
    """One templated sweep per investigation, shared by the modules that need web search results."""
    lock = ctx.shared.setdefault("_sweep_lock", asyncio.Lock())
    async with lock:
        if "sweep" in ctx.shared:
            return ctx.shared["sweep"]
        engines = ctx.integrations.web_search_engines()
        ident = ctx.shared.get("identity") or {}
        username = ident.get("username") or ctx.target.username
        numeric_id = ident.get("id") or ctx.target.numeric_id
        if not engines:
            ctx.shared["sweep"] = {
                "hits": [],
                "engines": [],
                "errors": ["no web search engine configured"],
                "queries": [],
            }
            return ctx.shared["sweep"]
        queries = build_queries(ctx.depth.value, username, numeric_id, ctx.request.keywords[:3])
        service = SearchService(engines)
        hits = await service.run(queries, pages=ctx.by_depth(1, 1, 3), username=username, numeric_id=numeric_id)
        ctx.shared["sweep"] = {
            "hits": hits,
            "engines": [e.name for e in engines],
            "errors": service.errors,
            "queries": [q for _, q in queries],
        }
        return ctx.shared["sweep"]
