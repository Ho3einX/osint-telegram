"""Module A: resolve the target and collect its public profile from Telegram and FunStat."""

from __future__ import annotations

from typing import Any

from teleint.core.models import Category, Finding, Status
from teleint.core.registry import BasePlugin, PluginMeta
from teleint.integrations.funstat.client import BudgetExceededError
from teleint.integrations.http import ApiError, NotConfiguredError
from teleint.modules._common import finding, no_credentials, unavailable

NAME = "telegram_user"
FS = "FunStat"


class TelegramUserPlugin(BasePlugin):
    meta = PluginMeta(
        name=NAME,
        version="1.0.0",
        description="Resolves a username or numeric ID and collects public profile metadata (t.me preview, "
        "Telethon, Bot API getChat, FunStat identity and statistics).",
        dependencies=[],
        config_schema={
            "type": "object",
            "properties": {
                "funstat_full_stats": {
                    "type": "boolean",
                    "default": False,
                    "description": "Use the paid /stats endpoint (cost 1) instead of /stats_min",
                },
            },
        },
        stage=0,
    )

    async def run(self, ctx) -> list[Finding]:
        out: list[Finding] = []
        ident: dict[str, Any] = {
            "username": ctx.target.username,
            "id": ctx.target.numeric_id,
            "kind": None,
            "display_name": None,
            "bio": None,
            "photo_url": None,
        }
        integ = ctx.integrations

        if ctx.target.numeric_id is not None:
            await self._resolve_id(ctx, ident, out)

        if ident["username"]:
            await self._tme(ctx, ident, out)
        else:
            out.append(
                unavailable(
                    NAME,
                    Category.PROFILE,
                    "telegram_web",
                    "t.me public previews resolve usernames only; no username is known for this numeric ID",
                    "tme.entity",
                )
            )

        if integ.telethon.configured():
            await self._telethon(ctx, ident, out)
        else:
            out.append(
                no_credentials(
                    NAME,
                    Category.PROFILE,
                    "telegram_mtproto",
                    "TELEINT_TELEGRAM_API_ID, _API_HASH and _SESSION not set",
                )
            )

        if ident.get("kind") in {"channel", "group"} and ident["username"]:
            if integ.botapi.configured():
                await self._botapi(ctx, ident, out)
            else:
                out.append(
                    no_credentials(
                        NAME, Category.GROUP_CHANNEL, "telegram_bot_api", "TELEINT_TELEGRAM_BOT_TOKEN not set"
                    )
                )

        if integ.funstat.configured():
            await self._funstat(ctx, ident, out)
        else:
            out.append(no_credentials(NAME, Category.EXTERNAL_API, "funstat", "TELEINT_FUNSTAT_TOKEN not set"))

        ctx.shared["identity"] = ident
        return out

    async def _resolve_id(self, ctx, ident: dict[str, Any], out: list[Finding]) -> None:
        integ = ctx.integrations
        uid = ctx.target.numeric_id
        out.append(
            finding(
                NAME,
                Category.PROFILE,
                "numeric_id",
                uid,
                "operator_input",
                Status.CONFIRMED,
                notes="Supplied by the operator",
            )
        )
        if integ.funstat.configured():
            try:
                users = await integ.funstat.basic_info_by_id([uid])
                if users:
                    u = users[0]
                    if u.get("username") and not ident["username"]:
                        ident["username"] = u["username"].lower()
                        out.append(
                            finding(
                                NAME,
                                Category.PROFILE,
                                "username",
                                u["username"],
                                "funstat",
                                Status.OBSERVED,
                                f"https://t.me/{u['username']}",
                                qualifier=FS,
                                entity=f"tg:{uid}",
                                notes="Username FunStat associates with this ID",
                            )
                        )
                else:
                    out.append(
                        finding(
                            NAME,
                            Category.PROFILE,
                            "numeric_id.known_to_funstat",
                            False,
                            "funstat",
                            Status.OBSERVED,
                            qualifier=FS,
                            absent=True,
                        )
                    )
            except (ApiError, NotConfiguredError, BudgetExceededError) as exc:
                out.append(unavailable(NAME, Category.PROFILE, "funstat", str(exc), "funstat.basic_info_by_id"))

    async def _tme(self, ctx, ident: dict[str, Any], out: list[Finding]) -> None:
        uname = ident["username"]
        try:
            page = await ctx.integrations.tme.entity(uname)
        except ApiError as exc:
            out.append(unavailable(NAME, Category.PROFILE, "telegram_web", str(exc), "tme.entity"))
            return
        url = page["url"]
        ent = f"tg:@{uname}"
        if not page["exists"]:
            out.append(
                finding(
                    NAME,
                    Category.PROFILE,
                    "public_entity_exists",
                    False,
                    "telegram_web",
                    Status.CONFIRMED,
                    url,
                    entity=ent,
                    absent=True,
                    notes="t.me shows Telegram's generic contact page: no public entity with this "
                    "username, or it is hidden from web previews",
                )
            )
            return
        ident.update(
            kind=page["kind"], display_name=page["title"], bio=page["description"], photo_url=page["photo_url"]
        )
        out.append(
            finding(
                NAME, Category.PROFILE, "public_entity_exists", True, "telegram_web", Status.CONFIRMED, url, entity=ent
            )
        )
        out.append(
            finding(NAME, Category.PROFILE, "username", uname, "telegram_web", Status.CONFIRMED, url, entity=ent)
        )
        out.append(
            finding(
                NAME,
                Category.PROFILE,
                "entity_type",
                page["kind"],
                "telegram_web",
                Status.CONFIRMED,
                url,
                entity=ent,
                method=0.95,
            )
        )
        out.append(
            finding(
                NAME, Category.PROFILE, "display_name", page["title"], "telegram_web", Status.CONFIRMED, url, entity=ent
            )
        )
        if page["description"]:
            field = "bio" if page["kind"] in {"user", "bot"} else "description"
            out.append(
                finding(
                    NAME,
                    Category.PROFILE,
                    field,
                    page["description"],
                    "telegram_web",
                    Status.CONFIRMED,
                    url,
                    entity=ent,
                )
            )
        else:
            out.append(
                finding(
                    NAME,
                    Category.PROFILE,
                    "bio",
                    None,
                    "telegram_web",
                    Status.CONFIRMED,
                    url,
                    entity=ent,
                    absent=True,
                    notes="No public bio or description shown",
                )
            )
        out.append(
            finding(
                NAME,
                Category.PROFILE,
                "profile_photo",
                page["photo_url"],
                "telegram_web",
                Status.CONFIRMED,
                url,
                entity=ent,
                absent=page["photo_url"] is None,
            )
        )
        for key in ("subscribers", "members", "online", "monthly_users"):
            if page.get(key) is not None:
                out.append(
                    finding(NAME, Category.PROFILE, key, page[key], "telegram_web", Status.CONFIRMED, url, entity=ent)
                )
        out.append(
            finding(
                NAME,
                Category.PROFILE,
                "public_links",
                [url] + ([f"https://t.me/s/{uname}"] if page["has_public_preview"] else []),
                "telegram_web",
                Status.CONFIRMED,
                url,
                entity=ent,
            )
        )

    async def _telethon(self, ctx, ident: dict[str, Any], out: list[Finding]) -> None:
        target = ident["username"] or ident["id"]
        if target is None:
            return
        try:
            info = await ctx.integrations.telethon.resolve(target)
        except (ApiError, NotConfiguredError) as exc:
            out.append(unavailable(NAME, Category.PROFILE, "telegram_mtproto", str(exc), "mtproto.resolve"))
            return
        ent = f"tg:{info['id']}"
        url = f"https://t.me/{info['username']}" if info.get("username") else None
        ident["id"] = ident["id"] or info["id"]
        ident["kind"] = ident["kind"] or info["kind"]
        if info.get("username") and not ident["username"]:
            ident["username"] = info["username"].lower()
        src = "telegram_mtproto"
        out.append(finding(NAME, Category.PROFILE, "numeric_id", info["id"], src, Status.CONFIRMED, url, entity=ent))
        if info.get("usernames"):
            out.append(
                finding(
                    NAME,
                    Category.PROFILE,
                    "active_usernames",
                    info["usernames"],
                    src,
                    Status.CONFIRMED,
                    url,
                    entity=ent,
                )
            )
        if info.get("title"):
            out.append(
                finding(NAME, Category.PROFILE, "display_name", info["title"], src, Status.CONFIRMED, url, entity=ent)
            )
        for key in ("verified", "scam", "fake", "premium"):
            if info.get(key) is not None:
                out.append(
                    finding(NAME, Category.PROFILE, f"flag.{key}", info[key], src, Status.CONFIRMED, url, entity=ent)
                )
        if info.get("status"):
            out.append(
                finding(
                    NAME,
                    Category.PROFILE,
                    "visible_status",
                    info["status"],
                    src,
                    Status.CONFIRMED,
                    url,
                    entity=ent,
                    notes="Coarse last-seen class as exposed by the user's privacy settings",
                )
            )
        about = info.get("about") or {}
        if about.get("bio"):
            out.append(finding(NAME, Category.PROFILE, "bio", about["bio"], src, Status.CONFIRMED, url, entity=ent))
        if about.get("description"):
            out.append(
                finding(
                    NAME, Category.PROFILE, "description", about["description"], src, Status.CONFIRMED, url, entity=ent
                )
            )
        if about.get("participants_count") is not None:
            out.append(
                finding(
                    NAME,
                    Category.PROFILE,
                    "participants_count",
                    about["participants_count"],
                    src,
                    Status.CONFIRMED,
                    url,
                    entity=ent,
                )
            )
        if about.get("personal_channel_id"):
            out.append(
                finding(
                    NAME,
                    Category.RELATED_ACCOUNT,
                    "personal_channel_id",
                    about["personal_channel_id"],
                    src,
                    Status.CONFIRMED,
                    url,
                    entity=ent,
                    notes="Channel the user chose to display on their own profile",
                )
            )
        if about.get("linked_chat_id"):
            ctx.shared["linked_chat_id"] = about["linked_chat_id"]

    async def _botapi(self, ctx, ident: dict[str, Any], out: list[Finding]) -> None:
        try:
            chat = await ctx.integrations.botapi.get_chat(ident["username"])
        except (ApiError, NotConfiguredError) as exc:
            out.append(unavailable(NAME, Category.GROUP_CHANNEL, "telegram_bot_api", str(exc), "botapi.getChat"))
            return
        src = "telegram_bot_api"
        url = f"https://t.me/{ident['username']}"
        ent = f"tg:{chat['id']}"
        ident["id"] = ident["id"] or chat["id"]
        out.append(finding(NAME, Category.PROFILE, "numeric_id", chat["id"], src, Status.CONFIRMED, url, entity=ent))
        out.append(finding(NAME, Category.PROFILE, "chat_type", chat["type"], src, Status.CONFIRMED, url, entity=ent))
        if chat.get("active_usernames"):
            out.append(
                finding(
                    NAME,
                    Category.PROFILE,
                    "active_usernames",
                    chat["active_usernames"],
                    src,
                    Status.CONFIRMED,
                    url,
                    entity=ent,
                )
            )
        if chat.get("linked_chat_id"):
            ctx.shared["linked_chat_id"] = chat["linked_chat_id"]
            out.append(
                finding(
                    NAME,
                    Category.GROUP_CHANNEL,
                    "linked_chat_id",
                    chat["linked_chat_id"],
                    src,
                    Status.CONFIRMED,
                    url,
                    entity=ent,
                    notes="Linked discussion group or channel",
                )
            )
        count = await ctx.integrations.botapi.member_count(ident["username"])
        if count is not None:
            out.append(finding(NAME, Category.PROFILE, "member_count", count, src, Status.CONFIRMED, url, entity=ent))

    async def _funstat(self, ctx, ident: dict[str, Any], out: list[Finding]) -> None:
        fs = ctx.integrations.funstat
        src = "funstat"
        try:
            if ident["username"] and ident.get("kind") in (None, "user", "bot"):
                users = await fs.resolve_username([ident["username"]])
                if users:
                    u = users[0]
                    ident["id"] = ident["id"] or u["id"]
                    ent = f"tg:{u['id']}"
                    out.append(
                        finding(
                            NAME,
                            Category.PROFILE,
                            "numeric_id",
                            u["id"],
                            src,
                            Status.OBSERVED,
                            qualifier=FS,
                            entity=ent,
                            notes="ID FunStat links to this username",
                        )
                    )
                    if u.get("display_name"):
                        out.append(
                            finding(
                                NAME,
                                Category.PROFILE,
                                "display_name",
                                u["display_name"],
                                src,
                                Status.OBSERVED,
                                qualifier=FS,
                                entity=ent,
                            )
                        )
                    for key in ("is_bot", "has_premium", "is_active"):
                        if u.get(key) is not None:
                            out.append(
                                finding(
                                    NAME,
                                    Category.PROFILE,
                                    f"flag.{key}",
                                    u[key],
                                    src,
                                    Status.OBSERVED,
                                    qualifier=FS,
                                    entity=ent,
                                )
                            )
                else:
                    out.append(
                        finding(
                            NAME,
                            Category.EXTERNAL_API,
                            "funstat.resolve_username",
                            None,
                            src,
                            Status.OBSERVED,
                            qualifier=FS,
                            absent=True,
                            notes="FunStat has no user record for this username",
                        )
                    )
            uid = ident.get("id")
            if uid and ident.get("kind") in (None, "user", "bot"):
                full = self.config.get("funstat_full_stats") or ctx.depth.value == "deep"
                stats = await (fs.stats(uid) if full else fs.stats_min(uid))
                if stats:
                    out.append(
                        finding(
                            NAME,
                            Category.EXTERNAL_API,
                            "funstat.stats",
                            stats,
                            src,
                            Status.OBSERVED,
                            qualifier=FS,
                            entity=f"tg:{uid}",
                            notes="Aggregate activity statistics from FunStat's index of public groups",
                        )
                    )
                for op_name, call in (
                    ("groups_count", fs.groups_count),
                    ("messages_count", fs.messages_count),
                    ("reputation", fs.reputation),
                ):
                    value = await call(uid)
                    if value is not None:
                        out.append(
                            finding(
                                NAME,
                                Category.EXTERNAL_API,
                                f"funstat.{op_name}",
                                value,
                                src,
                                Status.OBSERVED,
                                qualifier=FS,
                                entity=f"tg:{uid}",
                            )
                        )
        except (ApiError, NotConfiguredError, BudgetExceededError) as exc:
            out.append(unavailable(NAME, Category.EXTERNAL_API, src, str(exc), "funstat.profile"))
