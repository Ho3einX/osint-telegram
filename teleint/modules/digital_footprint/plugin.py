"""Module F: public references to the username or ID on the web (official search APIs) and GitHub."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from teleint.core.models import Category, Evidence, Finding, Status
from teleint.core.registry import BasePlugin, PluginMeta
from teleint.integrations.http import ApiError
from teleint.modules._common import finding, identity, search_engine_gaps, unavailable
from teleint.modules.search_engine.service import shared_sweep

NAME = "digital_footprint"


class DigitalFootprintPlugin(BasePlugin):
    meta = PluginMeta(
        name=NAME,
        version="1.0.0",
        description="Searches public web indexes (Google CSE, SearXNG) and GitHub for references to the "
        "username or numeric ID; every result keeps its source URL and collection time.",
        config_schema={
            "type": "object",
            "properties": {
                "min_score": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.1},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 300, "default": 80},
            },
        },
    )

    async def run(self, ctx) -> list[Finding]:
        ident = identity(ctx)
        out: list[Finding] = []
        username = ident.get("username")
        sweep = await shared_sweep(ctx)
        if not sweep["engines"]:
            out.extend(search_engine_gaps(NAME, Category.FOOTPRINT, ctx))
        else:
            min_score = self.config.get("min_score", 0.1)
            kept = [h for h in sweep["hits"] if h.score >= min_score][: self.config.get("max_results", 80)]
            for hit in kept:
                domain = urlsplit(hit.url).netloc.lower()
                out.append(
                    finding(
                        NAME,
                        Category.FOOTPRINT,
                        "web_reference",
                        {
                            "title": hit.title,
                            "snippet": hit.snippet,
                            "domain": domain,
                            "score": hit.score,
                            "engines": hit.engines,
                            "queries": hit.queries,
                        },
                        hit.engines[0].split(":")[0],
                        Status.UNVERIFIED,
                        hit.url,
                        method=0.5 + 0.5 * hit.score,
                        evidence=[
                            Evidence(description=f"Matched query {q}", source=hit.engines[0], url=hit.url)
                            for q in hit.queries[:3]
                        ],
                        notes="Search index reference; relevance is not identity",
                    )
                )
            out.append(
                finding(
                    NAME,
                    Category.FOOTPRINT,
                    "search_summary",
                    {
                        "engines": sweep["engines"],
                        "queries": sweep["queries"],
                        "results": len(sweep["hits"]),
                        "kept": len(kept),
                        "errors": sweep["errors"][:10],
                    },
                    "teleint",
                    Status.CONFIRMED,
                )
            )
        if sweep["engines"]:
            out.extend(search_engine_gaps(NAME, Category.FOOTPRINT, ctx))
        if username:
            await self._github(ctx, username, out)
        numeric_id = ident.get("id")
        if numeric_id:
            await self._github_id_mentions(ctx, str(numeric_id), out)
        return out

    async def _github_id_mentions(self, ctx, numeric_id: str, out: list[Finding]) -> None:
        """Keyless GitHub issue and pull request search for the exact numeric ID."""
        try:
            hits = await ctx.integrations.github.search_issues(f'"{numeric_id}"', per_page=ctx.by_depth(5, 10, 30))
        except ApiError as exc:
            out.append(unavailable(NAME, Category.FOOTPRINT, "github", str(exc), "github.search_issues"))
            return
        if not hits:
            out.append(
                finding(
                    NAME,
                    Category.FOOTPRINT,
                    "github_id_mentions",
                    None,
                    "github",
                    Status.CONFIRMED,
                    absent=True,
                    notes="GitHub issue and pull request search returned no match for the numeric ID",
                )
            )
            return
        for hit in hits:
            out.append(
                finding(
                    NAME,
                    Category.FOOTPRINT,
                    "github_id_mention",
                    {"title": hit["title"], "repository": hit["repository"], "created_at": hit["created_at"]},
                    "github",
                    Status.UNVERIFIED,
                    hit["url"],
                    method=0.5,
                    evidence=[
                        Evidence(
                            description="Issue or pull request text contains the numeric ID",
                            source="github",
                            url=hit["url"],
                        )
                    ],
                    notes="The number appears in public text; it may be unrelated to this Telegram account",
                )
            )

    async def _github(self, ctx, username: str, out: list[Finding]) -> None:
        gh = ctx.integrations.github
        try:
            user = await gh.user(username)
        except ApiError as exc:
            out.append(unavailable(NAME, Category.FOOTPRINT, "github", str(exc), "github.user"))
            return
        if user is None:
            out.append(
                finding(
                    NAME,
                    Category.FOOTPRINT,
                    "github_account",
                    None,
                    "github",
                    Status.CONFIRMED,
                    f"https://github.com/{username}",
                    absent=True,
                    notes="No GitHub account with this login",
                )
            )
            return
        text = " ".join(str(user.get(k) or "") for k in ("bio", "blog", "name"))
        backlink = re.search(rf"(?:t\.me|telegram\.me)/{re.escape(username)}\b", text, re.I)
        evidence = [Evidence(description="GitHub account with the same login", source="github", url=user["url"])]
        if backlink:
            evidence.append(
                Evidence(description="Profile text links to the t.me address", source="github", url=user["url"])
            )
        out.append(
            finding(
                NAME,
                Category.FOOTPRINT,
                "github_account",
                user,
                "github",
                Status.PROBABLE if backlink else Status.UNVERIFIED,
                user["url"],
                entity=f"github:{username}",
                method=0.9 if backlink else 0.5,
                evidence=evidence,
                notes="Login match"
                + (" with a backlink to the Telegram username" if backlink else "; ownership not established"),
            )
        )
