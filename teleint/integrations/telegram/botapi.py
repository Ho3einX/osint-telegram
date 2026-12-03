"""Telegram Bot API adapter, used only for ``getChat`` on public channels and supergroups (``@username``)."""

from __future__ import annotations

from typing import Any

from teleint.integrations.http import ApiError, HttpService, NotConfiguredError


class BotApiClient(HttpService):
    name = "telegram_bot_api"

    def __init__(self, *args: Any, token: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, base_url="https://api.telegram.org", **kwargs)
        self.token = token

    def configured(self) -> bool:
        return bool(self.token)

    async def _method(self, method: str, params: dict[str, Any]) -> Any:
        if not self.token:
            raise NotConfiguredError("TELEINT_TELEGRAM_BOT_TOKEN is not set")
        try:
            resp = await self.request(
                "GET", f"/bot{self.token}/{method}", params=params, operation=method, ok_statuses=(200, 400, 403)
            )
        except ApiError:
            raise
        body = resp.data or {}
        if not body.get("ok"):
            raise ApiError(self.name, body.get("description") or "request failed", status=body.get("error_code"))
        return body["result"]

    async def get_chat(self, username: str) -> dict[str, Any]:
        result = await self._method("getChat", {"chat_id": "@" + username.lstrip("@")})
        return normalize_chat(result)

    async def member_count(self, username: str) -> int | None:
        try:
            return int(await self._method("getChatMemberCount", {"chat_id": "@" + username.lstrip("@")}))
        except ApiError:
            return None


def normalize_chat(chat: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": chat.get("id"),
        "type": chat.get("type"),
        "title": chat.get("title"),
        "username": chat.get("username"),
        "active_usernames": chat.get("active_usernames") or [],
        "description": chat.get("description"),
        "linked_chat_id": chat.get("linked_chat_id"),
        "has_protected_content": chat.get("has_protected_content"),
        "has_visible_history": chat.get("has_visible_history"),
        "photo": bool(chat.get("photo")),
    }
