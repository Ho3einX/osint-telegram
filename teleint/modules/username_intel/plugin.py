"""Module B: username normalization, variations, public Telegram lookups and cross-platform presence."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from teleint.core.models import Category, Evidence, Finding, Status
from teleint.core.registry import BasePlugin, PluginMeta
from teleint.integrations.funstat.client import BudgetExceededError
from teleint.integrations.http import ApiError, NotConfiguredError
from teleint.modules._common import finding, identity, unavailable
from teleint.modules.username_intel.variations import generate_variations, normalize, skeleton

NAME = "username_intel"
POPULAR_SITES = [
    "GitHub",
    "GitLab",
    "Reddit",
    "Instagram",
    "Twitter",
    "TikTok",
    "YouTube",
    "Twitch",
    "Medium",
    "Keybase",
    "HackerNews",
    "Pinterest",
    "SoundCloud",
    "Steam",
    "Spotify",
    "Patreon",
    "DEV Community",
    "Codeberg",
    "Docker Hub",
    "PyPi",
    "npm",
    "Bitbucket",
    "Kaggle",
    "Replit",
    "Linktree",
    "Mastodon",
    "Telegram",
    "VK",
    "Habr",
    "Behance",
    "Dribbble",
    "Flickr",
    "Vimeo",
    "Tumblr",
    "Quora",
    "Wikipedia",
    "Gravatar",
    "About.me",
    "Chess",
    "Lichess",
    "LeetCode",
    "HackerOne",
    "Bugcrowd",
    "Product Hunt",
    "Disqus",
    "Imgur",
    "last.fm",
    "Letterboxd",
    "Duolingo",
    "Snapchat",
    "Threads",
    "Bluesky",
    "Codewars",
    "Hashnode",
    "Itch.io",
    "Trello",
]


class UsernameIntelPlugin(BasePlugin):
    meta = PluginMeta(
        name=NAME,
        version="1.0.0",
        description="Username normalization, variation generation, public t.me lookups of variations, "
        "Sherlock-manifest presence checks and evidence-based cross-platform correlation.",
        config_schema={
            "type": "object",
            "properties": {
                "manifest": {"type": "string", "enum": ["sherlock", "whatsmyname"], "default": "sherlock"},
                "include_nsfw": {"type": "boolean", "default": False},
            },
        },
        investigation_types=["username", "numeric_id"],
    )

    async def run(self, ctx) -> list[Finding]:
        ident = identity(ctx)
        username = ident.get("username")
        out: list[Finding] = []
        if not username:
            out.append(
                unavailable(
                    NAME, Category.USERNAME, "teleint", "No username known for this numeric ID", "username.normalized"
                )
            )
            return out
        norm = normalize(username)
        out.append(
            finding(
                NAME,
                Category.USERNAME,
                "normalized",
                norm,
                "teleint",
                Status.CONFIRMED,
                notes="NFKC, lowercase, without @ or t.me prefix",
            )
        )
        out.append(
            finding(
                NAME,
                Category.USERNAME,
                "skeleton",
                skeleton(norm),
                "teleint",
                Status.CONFIRMED,
                notes="Comparison key ignoring separators, numeric suffixes and leetspeak",
            )
        )

        variations = generate_variations(norm, limit=ctx.by_depth(0, 8, 20))
        if variations:
            out.append(
                finding(
                    NAME,
                    Category.USERNAME,
                    "variations",
                    variations,
                    "teleint",
                    Status.CONFIRMED,
                    notes="Generated candidates; existence is checked below and never implies identity",
                )
            )
            out.extend(await self._check_variations(ctx, variations, ident))

        await self._funstat_history(ctx, norm, out)

        if ctx.depth.value != "quick":
            out.extend(await self._sites(ctx, norm, ident))
        return out

    async def _check_variations(self, ctx, variations: list[str], ident: dict[str, Any]) -> list[Finding]:
        out: list[Finding] = []

        async def one(name: str) -> None:
            try:
                page = await ctx.integrations.tme.entity(name)
            except ApiError as exc:
                out.append(unavailable(NAME, Category.RELATED_ACCOUNT, "telegram_web", str(exc), f"variation.{name}"))
                return
            if not page["exists"]:
                return
            evidence = [
                Evidence(
                    description="Public t.me entity exists for a generated variation",
                    source="telegram_web",
                    url=page["url"],
                )
            ]
            same_name = bool(
                ident.get("display_name")
                and page["title"]
                and page["title"].strip().lower() == ident["display_name"].strip().lower()
            )
            if same_name:
                evidence.append(
                    Evidence(
                        description="Display name identical to the target's", source="telegram_web", url=page["url"]
                    )
                )
            out.append(
                finding(
                    NAME,
                    Category.RELATED_ACCOUNT,
                    "telegram_variation",
                    {
                        "username": name,
                        "title": page["title"],
                        "kind": page["kind"],
                        "description": page["description"],
                    },
                    "telegram_web",
                    Status.UNVERIFIED,
                    page["url"],
                    entity=f"tg:@{name}",
                    method=0.45 if same_name else 0.3,
                    evidence=evidence,
                    notes="Similar username only; not evidence that the same person controls it",
                )
            )

        await asyncio.gather(*(one(v) for v in variations))
        return out

    async def _funstat_history(self, ctx, norm: str, out: list[Finding]) -> None:
        fs = ctx.integrations.funstat
        if not fs.configured() or ctx.depth.value == "quick":
            return
        try:
            usage = await fs.username_usage(norm)
        except (ApiError, NotConfiguredError, BudgetExceededError) as exc:
            out.append(unavailable(NAME, Category.USERNAME, "funstat", str(exc), "funstat.username_usage"))
            return
        ctx.shared["funstat_username_usage"] = usage
        for user in usage["actual_users"]:
            out.append(
                finding(
                    NAME,
                    Category.USERNAME,
                    "current_holder",
                    user,
                    "funstat",
                    Status.OBSERVED,
                    qualifier="FunStat",
                    entity=f"tg:{user['id']}",
                )
            )
        for user in usage["past_users"]:
            out.append(
                finding(
                    NAME,
                    Category.USERNAME,
                    "past_holder",
                    user,
                    "funstat",
                    Status.OBSERVED,
                    qualifier="FunStat",
                    entity=f"tg:{user['id']}",
                    notes="FunStat reports this account used the username in the past",
                )
            )

    async def _sites(self, ctx, norm: str, ident: dict[str, Any]) -> list[Finding]:
        checker = ctx.integrations.sites
        out: list[Finding] = []
        fmt = self.config.get("manifest", "sherlock")
        try:
            rules = await checker.load_rules("sherlock" if fmt == "sherlock" else "wmn")
        except ApiError as exc:
            return [unavailable(NAME, Category.RELATED_ACCOUNT, "site_manifest", str(exc), "manifest.load")]
        if ctx.depth.value == "standard":
            wanted = {s.lower() for s in POPULAR_SITES}
            rules = [r for r in rules if r.name.lower() in wanted]
        rules = [r for r in rules if r.name.lower() != "telegram"]
        results = await checker.check(norm, rules, include_nsfw=self.config.get("include_nsfw", False))
        hits = [r for r in results if r["exists"] is True]
        inconclusive = [r for r in results if r["exists"] is None]
        out.append(
            finding(
                NAME,
                Category.USERNAME,
                "site_checks",
                {"checked": len(results), "found": len(hits), "inconclusive": len(inconclusive), "manifest": fmt},
                "site_manifest",
                Status.CONFIRMED,
                notes="Counts of manifest-driven presence checks",
            )
        )
        github_hit = next((h for h in hits if h["site"].lower() == "github"), None)
        backlinks = await self._github_backlink(ctx, norm) if github_hit else None
        for hit in hits:
            evidence = [
                Evidence(
                    description=f"Profile URL answered as existing ({hit['manifest']} rule)",
                    source="site_manifest",
                    url=hit["url"],
                )
            ]
            status = Status.UNVERIFIED
            method = 0.45
            notes = "Same username on another platform; ownership is not established"
            if hit is github_hit and backlinks:
                evidence.extend(backlinks)
                status = Status.PROBABLE
                method = 1.0
                notes = "GitHub profile links back to the target's t.me address"
            out.append(
                finding(
                    NAME,
                    Category.RELATED_ACCOUNT,
                    "cross_platform_username",
                    {"site": hit["site"], "username": norm, "http_status": hit["status"]},
                    "site_manifest",
                    status,
                    hit["url"],
                    entity=f"{hit['site'].lower()}:{norm}",
                    method=method,
                    evidence=evidence,
                    notes=notes,
                )
            )
        return out

    async def _github_backlink(self, ctx, norm: str) -> list[Evidence] | None:
        try:
            user = await ctx.integrations.github.user(norm)
        except ApiError:
            return None
        if not user:
            return None
        text = " ".join(str(user.get(k) or "") for k in ("bio", "blog", "name"))
        if re.search(rf"(?:t\.me|telegram\.me)/{re.escape(norm)}\b", text, re.I):
            return [
                Evidence(description="GitHub profile bio/blog contains the t.me link", source="github", url=user["url"])
            ]
        return None
