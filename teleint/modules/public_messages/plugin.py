"""Module D: search public channel posts (t.me/s previews, Telethon for public channels, FunStat opt-in)."""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import Any

from teleint.core.models import Category, Finding, Status
from teleint.core.registry import BasePlugin, PluginMeta
from teleint.integrations.funstat.client import BudgetExceededError, SensitiveOperationError
from teleint.integrations.http import ApiError, NotConfiguredError
from teleint.modules._common import finding, identity, unavailable
from teleint.modules.public_messages.indexer import MessageIndex
from teleint.security.validation import ValidationError, normalize_username, validate_target

NAME = "public_messages"


class PublicMessagesPlugin(BasePlugin):
    meta = PluginMeta(
        name=NAME,
        version="1.0.0",
        description="Collects posts from public channels (the target's own and operator-listed ones), indexes "
        "them, extracts URLs, hashtags and mentions, detects duplicates and ranks matches.",
        config_schema={
            "type": "object",
            "properties": {
                "max_results": {"type": "integer", "minimum": 1, "maximum": 500, "default": 60},
            },
        },
    )

    async def run(self, ctx) -> list[Finding]:
        ident = identity(ctx)
        out: list[Finding] = []
        index = MessageIndex()
        channels: list[str] = []
        if ident.get("kind") in {"channel", "group"} and ident.get("username"):
            channels.append(ident["username"])
        for raw in ctx.request.channels:
            try:
                name = validate_target(raw).username
            except ValidationError:
                name = None
            if name and name not in channels:
                channels.append(normalize_username(name))
        terms = list(ctx.request.keywords)
        target_is_person = ident.get("kind") in (None, "user", "bot")
        if target_is_person and ident.get("username"):
            terms.append(f"@{ident['username']}")

        if not channels and not (ctx.request.funstat_sensitive and ctx.integrations.funstat.sensitive):
            out.append(
                unavailable(
                    NAME,
                    Category.MESSAGE,
                    "telegram_web",
                    "No public channel to search: the target is not a channel and no channels "
                    "were supplied (use --channels)",
                    "public_messages.scope",
                )
            )
            return out

        pages = ctx.by_depth(1, 3, 10)
        await asyncio.gather(*(self._collect(ctx, ch, pages, terms, index, out) for ch in channels[:20]))
        await self._funstat(ctx, ident, index, out)

        keys = list(index.messages)
        own_channel = ident.get("username") if not target_is_person else None
        if terms:
            matched: set[str] = set()
            for term in terms:
                matched |= set(index.search(term))
            matched |= {k for k, m in index.messages.items() if m.source == "funstat"}
            if own_channel:
                matched |= {k for k, m in index.messages.items() if m.channel.lower() == own_channel.lower()}
            keys = sorted(matched)
        keys = index.filter_dates(keys, ctx.request.date_from, ctx.request.date_to)
        ranked = index.rank(keys, terms)[: self.config.get("max_results", 60)]

        hashtags: Counter[str] = Counter()
        mentions: Counter[str] = Counter()
        domains: Counter[str] = Counter()
        for msg in index.messages.values():
            hashtags.update(msg.entities["hashtags"])
            mentions.update(msg.entities["mentions"])
            for url in msg.entities["urls"]:
                domains.update([url.split("/")[2].lower() if url.count("/") >= 2 else url])
        for msg in ranked:
            qualifier = "FunStat" if msg.source == "funstat" else None
            status = Status.OBSERVED if msg.source == "funstat" else Status.CONFIRMED
            out.append(
                finding(
                    NAME,
                    Category.MESSAGE,
                    "post",
                    {
                        "channel": msg.channel,
                        "text": msg.text[:1000],
                        "date": msg.date.isoformat() if msg.date else None,
                        "views": msg.views,
                        "media": msg.media,
                        "urls": msg.entities["urls"],
                        "hashtags": msg.entities["hashtags"],
                        "mentions": msg.entities["mentions"],
                        "duplicate_of": msg.duplicate_of,
                        "rank_score": msg.score,
                        **msg.extra,
                    },
                    msg.source,
                    status,
                    msg.url or None,
                    qualifier=qualifier,
                    entity=f"tg:@{msg.channel}",
                    event_time=msg.date,
                )
            )
        out.append(
            finding(
                NAME,
                Category.MESSAGE,
                "summary",
                {
                    "channels": channels,
                    "indexed": len(index.messages),
                    "matched": len(keys),
                    "returned": len(ranked),
                    "duplicates": sum(1 for m in index.messages.values() if m.duplicate_of),
                    "terms": terms,
                    "top_hashtags": hashtags.most_common(15),
                    "top_mentions": mentions.most_common(15),
                    "top_domains": domains.most_common(15),
                },
                "teleint",
                Status.CONFIRMED,
            )
        )
        return out

    async def _collect(
        self, ctx, channel: str, pages: int, terms: list[str], index: MessageIndex, out: list[Finding]
    ) -> None:
        tme = ctx.integrations.tme
        try:
            data = await tme.channel_posts(channel, pages=pages)
            for post in data["posts"]:
                index.add(channel, post, "telegram_web")
            for term in terms[:3]:
                found = await tme.channel_posts(channel, pages=1, query=term)
                for post in found["posts"]:
                    index.add(channel, post, "telegram_web")
        except ApiError as exc:
            out.append(unavailable(NAME, Category.MESSAGE, "telegram_web", str(exc), f"preview.{channel}"))
        tele = ctx.integrations.telethon
        if tele.configured() and ctx.depth.value != "quick":
            try:
                limit = ctx.by_depth(0, 200, 1000)
                for msg in await tele.channel_messages(channel, limit=limit):
                    index.add(channel, msg, "telegram_mtproto")
                for term in terms[:3]:
                    for msg in await tele.channel_messages(channel, limit=100, search=term):
                        index.add(channel, msg, "telegram_mtproto")
            except (ApiError, NotConfiguredError) as exc:
                out.append(unavailable(NAME, Category.MESSAGE, "telegram_mtproto", str(exc), f"mtproto.{channel}"))

    async def _funstat(self, ctx, ident: dict[str, Any], index: MessageIndex, out: list[Finding]) -> None:
        fs = ctx.integrations.funstat
        if not (ctx.request.funstat_sensitive and fs.sensitive and fs.configured()):
            return
        uid = ident.get("id")
        if not uid or ident.get("kind") not in (None, "user", "bot"):
            return
        try:
            data = await fs.user_messages(
                uid, page=1, page_size=ctx.by_depth(20, 50, 100), text_contains=(ctx.request.keywords or [None])[0]
            )
        except (ApiError, NotConfiguredError, BudgetExceededError, SensitiveOperationError) as exc:
            out.append(unavailable(NAME, Category.MESSAGE, "funstat", str(exc), "funstat.user_messages"))
            return
        for msg in data["messages"]:
            group = msg["group"]
            channel = group.get("username") or str(group.get("id"))
            url = f"https://t.me/{group['username']}/{msg['message_id']}" if group.get("username") else None
            index.add(
                channel,
                {
                    "id": msg["message_id"],
                    "text": msg["text"],
                    "date": msg["date"],
                    "url": url,
                    "media": [msg["media"]] if msg.get("media") else [],
                },
                "funstat",
            )
