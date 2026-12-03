"""Telethon (MTProto) adapter for public entity resolution and public channel posts.

Requires the ``telethon`` extra and an operator-supplied ``StringSession`` plus ``api_id``/``api_hash`` from
https://my.telegram.org. Only public usernames and public channels are resolved; private chats, dialogs and
contacts are never read.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from teleint.integrations.http import ApiError, NotConfiguredError


class TelethonAdapter:
    name = "telegram_mtproto"

    def __init__(self, api_id: str | None, api_hash: str | None, session: str | None, client: Any = None) -> None:
        self.api_id = api_id
        self.api_hash = api_hash
        self.session = session
        self._client = client
        self.calls = 0
        self.errors = 0

    def configured(self) -> bool:
        return self._client is not None or bool(self.api_id and self.api_hash and self.session)

    async def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.configured():
            raise NotConfiguredError("Telethon needs TELEINT_TELEGRAM_API_ID, _API_HASH and _SESSION")
        try:
            from telethon import TelegramClient
            from telethon.sessions import StringSession
        except ImportError as exc:
            raise NotConfiguredError("Install the telethon extra: pip install 'teleint[telethon]'") from exc
        client = TelegramClient(StringSession(self.session), int(self.api_id), self.api_hash, receive_updates=False)
        await client.connect()
        if not await client.is_user_authorized():
            await client.disconnect()
            raise NotConfiguredError("The supplied Telethon session is not authorized")
        self._client = client
        return client

    async def close(self) -> None:
        if self._client is not None and hasattr(self._client, "disconnect"):
            result = self._client.disconnect()
            if hasattr(result, "__await__"):
                await result

    async def resolve(self, target: str | int) -> dict[str, Any]:
        """Resolve a public username (or an ID already known to the session) to entity metadata."""
        client = await self._get_client()
        self.calls += 1
        try:
            entity = await client.get_entity(target)
        except (ValueError, TypeError) as exc:
            self.errors += 1
            raise ApiError(self.name, f"cannot resolve {target!r}: {exc}") from exc
        info = entity_to_dict(entity)
        info["about"] = await self._about(client, entity, info["kind"])
        return info

    async def _about(self, client: Any, entity: Any, kind: str) -> dict[str, Any]:
        try:
            if kind in {"user", "bot"}:
                from telethon.tl.functions.users import GetFullUserRequest

                full = await client(GetFullUserRequest(entity))
                fu = full.full_user
                return {
                    "bio": getattr(fu, "about", None),
                    "common_chats_count": None,
                    "personal_channel_id": getattr(fu, "personal_channel_id", None),
                }
            from telethon.tl.functions.channels import GetFullChannelRequest

            full = await client(GetFullChannelRequest(entity))
            fc = full.full_chat
            return {
                "description": getattr(fc, "about", None),
                "participants_count": getattr(fc, "participants_count", None),
                "admins_count": getattr(fc, "admins_count", None),
                "linked_chat_id": getattr(fc, "linked_chat_id", None),
            }
        except ImportError:
            return {}
        except Exception as exc:
            self.errors += 1
            return {"error": type(exc).__name__}

    async def channel_messages(
        self, channel: str, limit: int = 100, search: str | None = None, offset_date: datetime | None = None
    ) -> list[dict[str, Any]]:
        client = await self._get_client()
        self.calls += 1
        entity = await client.get_entity(channel)
        if not getattr(entity, "broadcast", False) and not getattr(entity, "megagroup", False):
            raise ApiError(self.name, f"{channel} is not a public channel or supergroup")
        if not getattr(entity, "username", None):
            raise ApiError(self.name, f"{channel} has no public username; only public chats are read")
        out = []
        async for msg in client.iter_messages(entity, limit=limit, search=search, offset_date=offset_date):
            out.append(
                {
                    "id": msg.id,
                    "date": msg.date.isoformat() if getattr(msg, "date", None) else None,
                    "text": getattr(msg, "message", "") or "",
                    "views": getattr(msg, "views", None),
                    "forwards": getattr(msg, "forwards", None),
                    "media": type(msg.media).__name__ if getattr(msg, "media", None) else None,
                    "url": f"https://t.me/{entity.username}/{msg.id}",
                }
            )
        return out


def entity_to_dict(entity: Any) -> dict[str, Any]:
    cls = type(entity).__name__
    if cls == "User":
        kind = "bot" if getattr(entity, "bot", False) else "user"
    elif getattr(entity, "broadcast", False):
        kind = "channel"
    elif getattr(entity, "megagroup", False) or cls in {"Chat", "Channel"}:
        kind = "group"
    else:
        kind = "unknown"
    usernames = []
    if getattr(entity, "username", None):
        usernames.append(entity.username)
    for item in getattr(entity, "usernames", None) or []:
        value = getattr(item, "username", None)
        if value and value not in usernames:
            usernames.append(value)
    first = getattr(entity, "first_name", None)
    last = getattr(entity, "last_name", None)
    title = getattr(entity, "title", None) or " ".join(p for p in (first, last) if p) or None
    return {
        "id": getattr(entity, "id", None),
        "kind": kind,
        "username": getattr(entity, "username", None),
        "usernames": usernames,
        "title": title,
        "first_name": first,
        "last_name": last,
        "verified": getattr(entity, "verified", None),
        "scam": getattr(entity, "scam", None),
        "fake": getattr(entity, "fake", None),
        "premium": getattr(entity, "premium", None),
        "has_photo": getattr(entity, "photo", None) is not None
        and type(entity.photo).__name__ != "UserProfilePhotoEmpty",
        "status": type(getattr(entity, "status", None)).__name__ if getattr(entity, "status", None) else None,
        "participants_count": getattr(entity, "participants_count", None),
    }
