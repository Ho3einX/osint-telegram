"""Module C: public groups and channels associated with the target, labelled by association strength.

Association levels, from strongest to weakest:
* ``is_target``           the target itself is this channel or group;
* ``confirmed_membership`` only when Telegram itself shows it (not produced by public web sources);
* ``observed_membership`` FunStat's index lists the user in the group (opt-in, labelled Observed (FunStat));
* ``public_association``  a public description, linked chat or channel record names the username;
* ``search_match``        a search result mentions both; this never implies membership.
"""

from __future__ import annotations

import asyncio
from typing import Any

from teleint.core.models import Association, Category, Evidence, Finding, Status
from teleint.core.registry import BasePlugin, PluginMeta
from teleint.integrations.funstat.client import BudgetExceededError, SensitiveOperationError
from teleint.integrations.http import ApiError, NotConfiguredError
from teleint.modules._common import finding, identity, no_credentials, search_engine_gaps, unavailable
from teleint.modules.search_engine.service import extract_tme_links, shared_sweep

NAME = "public_groups"


class PublicGroupsPlugin(BasePlugin):
    meta = PluginMeta(
        name=NAME,
        version="1.0.0",
        description="Discovers public groups and channels linked to the target and separates confirmed, "
        "observed, public-association and search-match relationships.",
        config_schema={
            "type": "object",
            "properties": {
                "max_enrich": {"type": "integer", "minimum": 0, "maximum": 100, "default": 15},
            },
        },
    )

    async def run(self, ctx) -> list[Finding]:
        ident = identity(ctx)
        out: list[Finding] = []
        seen: set[str] = set()
        if ident.get("kind") in {"channel", "group"} and ident.get("username"):
            out.append(self._entity_finding(ident, Association.IS_TARGET))
            seen.add(ident["username"].lower())
        await self._funstat(ctx, ident, out, seen)
        await self._search(ctx, ident, out, seen)
        return out

    def _entity_finding(self, ident: dict[str, Any], association: Association) -> Finding:
        url = f"https://t.me/{ident['username']}"
        return finding(
            NAME,
            Category.GROUP_CHANNEL,
            "chat",
            {
                "title": ident.get("display_name"),
                "username": ident["username"],
                "kind": ident.get("kind"),
                "description": ident.get("bio"),
                "link": url,
            },
            "telegram_web",
            Status.CONFIRMED,
            url,
            entity=f"tg:@{ident['username']}",
            association=association,
        )

    async def _funstat(self, ctx, ident: dict[str, Any], out: list[Finding], seen: set[str]) -> None:
        fs = ctx.integrations.funstat
        if not fs.configured():
            out.append(no_credentials(NAME, Category.GROUP_CHANNEL, "funstat", "TELEINT_FUNSTAT_TOKEN not set"))
            return
        usage = ctx.shared.get("funstat_username_usage")
        try:
            if usage is None and ident.get("username"):
                usage = await fs.username_usage(ident["username"])
            if usage:
                for chat in usage["groups_or_channels"]:
                    self._add_chat(out, seen, chat, Association.IS_TARGET, "Chat currently holds this username")
                for chat in usage["mentioned_in_descriptions"]:
                    self._add_chat(
                        out,
                        seen,
                        chat,
                        Association.PUBLIC_ASSOCIATION,
                        "The username appears in this chat's public description (FunStat)",
                    )
        except (ApiError, NotConfiguredError, BudgetExceededError) as exc:
            out.append(unavailable(NAME, Category.GROUP_CHANNEL, "funstat", str(exc), "funstat.username_usage"))

        if not (ctx.request.funstat_sensitive and fs.sensitive):
            out.append(
                finding(
                    NAME,
                    Category.GROUP_CHANNEL,
                    "funstat.memberships",
                    None,
                    "funstat",
                    Status.UNAVAILABLE,
                    confidence=0.0,
                    notes="FunStat group-membership lookup is opt-in and was not enabled for this run",
                )
            )
            return
        uid = ident.get("id")
        if not uid or ident.get("kind") not in (None, "user", "bot"):
            return
        try:
            groups = await fs.user_groups(uid)
        except (ApiError, NotConfiguredError, BudgetExceededError, SensitiveOperationError) as exc:
            out.append(unavailable(NAME, Category.GROUP_CHANNEL, "funstat", str(exc), "funstat.user_groups"))
            return
        private = 0
        for entry in groups:
            chat = entry["chat"]
            if chat.get("is_private"):
                private += 1
                continue
            value = {
                **chat,
                "messages_count": entry["messages_count"],
                "first_message": entry["first_message"],
                "last_message": entry["last_message"],
                "is_admin": entry["is_admin"],
                "is_left": entry["is_left"],
            }
            out.append(
                finding(
                    NAME,
                    Category.GROUP_CHANNEL,
                    "chat",
                    value,
                    "funstat",
                    Status.OBSERVED,
                    chat.get("link"),
                    qualifier="FunStat",
                    entity=f"tg:{chat.get('id')}",
                    association=Association.OBSERVED_MEMBERSHIP,
                    evidence=[Evidence(description="Listed by FunStat /users/{id}/groups", source="funstat")],
                    notes="Membership reported by FunStat's index; not confirmed by Telegram",
                )
            )
        if private:
            out.append(
                finding(
                    NAME,
                    Category.GROUP_CHANNEL,
                    "funstat.private_groups_omitted",
                    private,
                    "funstat",
                    Status.OBSERVED,
                    qualifier="FunStat",
                    notes="Groups flagged private were counted but not listed",
                )
            )

    def _add_chat(
        self, out: list[Finding], seen: set[str], chat: dict[str, Any], assoc: Association, note: str
    ) -> None:
        key = (chat.get("username") or str(chat.get("id"))).lower()
        if key in seen or chat.get("is_private"):
            return
        seen.add(key)
        out.append(
            finding(
                NAME,
                Category.GROUP_CHANNEL,
                "chat",
                chat,
                "funstat",
                Status.OBSERVED,
                chat.get("link"),
                qualifier="FunStat",
                entity=f"tg:{chat.get('id')}",
                association=assoc,
                notes=note,
            )
        )

    async def _search(self, ctx, ident: dict[str, Any], out: list[Finding], seen: set[str]) -> None:
        sweep = await shared_sweep(ctx)
        if not sweep["engines"]:
            out.extend(search_engine_gaps(NAME, Category.GROUP_CHANNEL, ctx))
            return
        target_name = (ident.get("username") or "").lower()
        candidates: dict[str, dict[str, Any]] = {}
        for hit in sweep["hits"]:
            for link in extract_tme_links(f"{hit.url} {hit.snippet or ''} {hit.title or ''}"):
                key = link["name"].lower()
                if key == target_name or key in seen or key in candidates:
                    continue
                candidates[key] = {"link": link, "hit": hit}
        limit = min(self.config.get("max_enrich", 15), ctx.by_depth(5, 15, 40))
        selected = list(candidates.items())[:limit]

        async def enrich(key: str, item: dict[str, Any]) -> None:
            link, hit = item["link"], item["hit"]
            evidence = [
                Evidence(
                    description=f"Search result for {', '.join(hit.queries)[:120]}", source=hit.engines[0], url=hit.url
                )
            ]
            value: dict[str, Any] = {
                "username": None if link["invite"] else link["name"],
                "link": link["url"],
                "invite_link": link["invite"],
                "found_in": hit.url,
            }
            if not link["invite"]:
                try:
                    page = await ctx.integrations.tme.entity(link["name"])
                    if not page["exists"] or page["kind"] not in {"channel", "group"}:
                        return
                    value.update(
                        title=page["title"],
                        kind=page["kind"],
                        description=page["description"],
                        members=page["members"],
                        subscribers=page["subscribers"],
                    )
                    evidence.append(
                        Evidence(
                            description="Entity metadata from its t.me page", source="telegram_web", url=page["url"]
                        )
                    )
                    mentions = target_name and target_name in (page["description"] or "").lower()
                    if mentions:
                        evidence.append(
                            Evidence(
                                description="Chat description mentions the username",
                                source="telegram_web",
                                url=page["url"],
                            )
                        )
                        out.append(
                            finding(
                                NAME,
                                Category.GROUP_CHANNEL,
                                "chat",
                                value,
                                "telegram_web",
                                Status.CONFIRMED,
                                page["url"],
                                entity=f"tg:@{key}",
                                association=Association.PUBLIC_ASSOCIATION,
                                evidence=evidence,
                                notes="Public description names the username; membership not implied",
                            )
                        )
                        return
                except ApiError:
                    pass
            out.append(
                finding(
                    NAME,
                    Category.GROUP_CHANNEL,
                    "chat",
                    value,
                    hit.engines[0],
                    Status.UNVERIFIED,
                    link["url"],
                    entity=f"tg:@{key}",
                    association=Association.SEARCH_MATCH,
                    method=0.6 + 0.4 * hit.score,
                    evidence=evidence,
                    notes="Co-occurs with the username in a search result; does not imply membership",
                )
            )

        await asyncio.gather(*(enrich(k, v) for k, v in selected))
        if len(candidates) > limit:
            out.append(
                finding(
                    NAME,
                    Category.GROUP_CHANNEL,
                    "search_candidates_not_enriched",
                    len(candidates) - limit,
                    "teleint",
                    Status.CONFIRMED,
                    notes="Raise depth to enrich more search-derived chats",
                )
            )
