"""Asynchronous adapter for the FunStat API, limited to operations documented in its OpenAPI spec.

Spec: https://funstatbot.info/swagger/v1/swagger.json (copy stored as ``openapi.json`` beside this file).
Authentication is a bearer token supplied by the operator. Each answer carries ``tech.request_cost`` and
``tech.current_ballance`` which are tracked to enforce a per-run credit budget.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from teleint.integrations.http import ApiError, HttpService, NotConfiguredError

SPEC_PATH = Path(__file__).with_name("openapi.json")
SPEC_URL = "https://funstatbot.info/swagger/v1/swagger.json"

DEFAULT_OPERATIONS: dict[str, str] = {
    "resolve_username": "/api/v1/users/resolve_username",
    "basic_info_by_id": "/api/v1/users/basic_info_by_id",
    "stats_min": "/api/v1/users/{id}/stats_min",
    "stats": "/api/v1/users/{id}/stats",
    "reputation": "/api/v1/users/reputation",
    "groups_count": "/api/v1/users/{id}/groups_count",
    "messages_count": "/api/v1/users/{id}/messages_count",
    "names": "/api/v1/users/{id}/names",
    "usernames": "/api/v1/users/{id}/usernames",
    "username_usage": "/api/v1/users/username_usage",
    "group_info": "/api/v1/groups/{id}",
}
SENSITIVE_OPERATIONS: dict[str, str] = {
    "user_groups": "/api/v1/users/{id}/groups",
    "user_messages": "/api/v1/users/{id}/messages",
}
EXCLUDED_OPERATIONS: dict[str, str] = {
    "/api/v1/groups/{id}/members": "bulk harvesting of third-party members",
    "/api/v1/groups/common_groups": "social-graph mapping of third parties",
    "/api/v1/users/{id}/common_groups_stat": "social-graph mapping of third parties",
    "/api/v1/users/{id}/gifts_relation": "social-graph mapping of third parties",
    "/api/v1/users/{id}/stickers": "used elsewhere for deanonymisation of channel owners",
    "/api/v1/users/name_usage": "display-name search across all users invites mass targeting",
}
DROPPED_FIELDS = {"birth_day", "birth_month", "birth_year"}


def load_spec() -> dict[str, Any]:
    return json.loads(SPEC_PATH.read_text(encoding="utf-8"))


def documented_paths(spec: dict[str, Any] | None = None) -> set[str]:
    return set((spec or load_spec())["paths"].keys())


class SensitiveOperationError(PermissionError):
    """Raised when an opt-in FunStat operation is called without the opt-in flag."""


class BudgetExceededError(RuntimeError):
    """Raised when the per-run FunStat credit budget would be exceeded."""


@dataclass
class FunStatUsage:
    spent: float = 0.0
    balance: float | None = None
    requests: int = 0
    costs: list[tuple[str, float]] = field(default_factory=list)


class FunStatClient(HttpService):
    name = "funstat"

    def __init__(
        self, *args: Any, token: str | None = None, sensitive: bool = False, max_cost: float = 25.0, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self.token = token
        self.sensitive = sensitive
        self.max_cost = max_cost
        self.usage = FunStatUsage()

    def configured(self) -> bool:
        return bool(self.token)

    async def _call(self, op: str, path: str, params: Any = None, expected_cost: float = 0.0) -> Any:
        if not self.token:
            raise NotConfiguredError("TELEINT_FUNSTAT_TOKEN is not set")
        if op in SENSITIVE_OPERATIONS and not self.sensitive:
            raise SensitiveOperationError(f"FunStat operation '{op}' is opt-in (TELEINT_FUNSTAT_SENSITIVE=1)")
        if self.usage.spent + expected_cost > self.max_cost:
            raise BudgetExceededError(f"FunStat budget {self.max_cost} would be exceeded by '{op}'")
        resp = await self.request(
            "GET",
            path,
            params=params,
            headers={"Authorization": f"Bearer {self.token}"},
            operation=op,
            ok_statuses=(200,),
        )
        body = resp.data or {}
        tech = body.get("tech") or {}
        if not resp.cached:
            cost = float(tech.get("request_cost") or 0.0)
            self.usage.spent += cost
            self.usage.requests += 1
            self.usage.costs.append((op, cost))
            if tech.get("current_ballance") is not None:
                self.usage.balance = float(tech["current_ballance"])
            if self.call_log.calls:
                self.call_log.calls[-1].cost = cost
        if body.get("success") is False:
            raise ApiError(self.name, f"{op} returned success=false", status=resp.status, body=body)
        return body

    async def resolve_username(self, usernames: list[str]) -> list[dict[str, Any]]:
        params = [("name", u.lstrip("@")) for u in usernames]
        body = await self._call(
            "resolve_username", DEFAULT_OPERATIONS["resolve_username"], params, 0.1 * len(usernames)
        )
        return [normalize_resolved_user(x) for x in body.get("data") or []]

    async def basic_info_by_id(self, ids: list[int]) -> list[dict[str, Any]]:
        params = [("id", int(i)) for i in ids]
        body = await self._call("basic_info_by_id", DEFAULT_OPERATIONS["basic_info_by_id"], params, 0.1 * len(ids))
        return [normalize_resolved_user(x) for x in body.get("data") or []]

    async def stats_min(self, user_id: int) -> dict[str, Any] | None:
        body = await self._call("stats_min", DEFAULT_OPERATIONS["stats_min"].format(id=int(user_id)))
        return normalize_stats(body.get("data"))

    async def stats(self, user_id: int) -> dict[str, Any] | None:
        body = await self._call("stats", DEFAULT_OPERATIONS["stats"].format(id=int(user_id)), expected_cost=1)
        return normalize_stats(body.get("data"))

    async def reputation(self, user_id: int) -> Any:
        body = await self._call("reputation", DEFAULT_OPERATIONS["reputation"], {"id": int(user_id)})
        return body.get("data")

    async def groups_count(self, user_id: int, only_msg: bool | None = None) -> Any:
        params = {"onlyMsg": str(only_msg).lower()} if only_msg is not None else None
        body = await self._call("groups_count", DEFAULT_OPERATIONS["groups_count"].format(id=int(user_id)), params)
        return body.get("data")

    async def messages_count(self, user_id: int) -> Any:
        body = await self._call("messages_count", DEFAULT_OPERATIONS["messages_count"].format(id=int(user_id)))
        return body.get("data")

    async def names(self, user_id: int) -> list[dict[str, Any]]:
        body = await self._call("names", DEFAULT_OPERATIONS["names"].format(id=int(user_id)), expected_cost=3)
        return [normalize_name_entry(x) for x in body.get("data") or []]

    async def usernames(self, user_id: int) -> list[dict[str, Any]]:
        body = await self._call("usernames", DEFAULT_OPERATIONS["usernames"].format(id=int(user_id)), expected_cost=3)
        return [normalize_name_entry(x) for x in body.get("data") or []]

    async def username_usage(self, username: str) -> dict[str, list[dict[str, Any]]]:
        body = await self._call(
            "username_usage", DEFAULT_OPERATIONS["username_usage"], {"username": username.lstrip("@")}, 0.1
        )
        data = body.get("data") or {}
        return {
            "actual_users": [normalize_resolved_user(x) for x in data.get("actualUsers") or []],
            "past_users": [normalize_resolved_user(x) for x in data.get("usageByUsersInThePast") or []],
            "groups_or_channels": [normalize_chat(x) for x in data.get("actualGroupsOrChannels") or []],
            "mentioned_in_descriptions": [normalize_chat(x) for x in data.get("mentionByChannelOrGroupDesc") or []],
        }

    async def group_info(self, group_id: int) -> list[dict[str, Any]]:
        body = await self._call("group_info", DEFAULT_OPERATIONS["group_info"].format(id=int(group_id)), None, 0.01)
        data = body.get("data")
        items = data if isinstance(data, list) else ([data] if data else [])
        return [normalize_chat(x) for x in items]

    async def user_groups(self, user_id: int) -> list[dict[str, Any]]:
        body = await self._call("user_groups", SENSITIVE_OPERATIONS["user_groups"].format(id=int(user_id)), None, 5)
        return [normalize_user_chat(x) for x in body.get("data") or []]

    async def user_messages(
        self,
        user_id: int,
        page: int = 1,
        page_size: int = 50,
        group_id: int | None = None,
        text_contains: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"page": page, "pageSize": page_size}
        if group_id is not None:
            params["group_id"] = group_id
        if text_contains:
            params["text_contains"] = text_contains
        body = await self._call(
            "user_messages", SENSITIVE_OPERATIONS["user_messages"].format(id=int(user_id)), params, 10
        )
        messages = []
        for x in body.get("data") or []:
            group = normalize_chat(x.get("group") or {})
            if group.get("is_private"):
                continue
            messages.append(
                {
                    "date": x.get("date"),
                    "message_id": x.get("messageId"),
                    "reply_to": x.get("replyToMessageId"),
                    "media": x.get("mediaName"),
                    "text": x.get("text"),
                    "group": group,
                }
            )
        return {"messages": messages, "paging": body.get("paging") or {}}

    async def fetch_spec(self) -> dict[str, Any]:
        resp = await self.request("GET", SPEC_URL, operation="openapi_spec", cache_ttl=6 * 3600)
        return resp.data

    async def healthcheck(self) -> dict[str, Any]:
        info: dict[str, Any] = {"source": self.name, "configured": self.configured()}
        try:
            spec = await self.fetch_spec()
            live_paths = documented_paths(spec)
            stored_paths = documented_paths()
            info["spec_reachable"] = True
            info["spec_title"] = spec.get("info", {}).get("title")
            info["spec_digest"] = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:16]
            info["paths_added"] = sorted(live_paths - stored_paths)
            info["paths_removed"] = sorted(stored_paths - live_paths)
        except ApiError as exc:
            info["spec_reachable"] = False
            info["error"] = str(exc)
        info.update(self.health.as_dict())
        info["credits_spent"] = round(self.usage.spent, 3)
        info["balance"] = self.usage.balance
        return info


def _name(first: str | None, last: str | None) -> str | None:
    full = " ".join(p for p in (first, last) if p)
    return full or None


def normalize_resolved_user(x: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": x.get("id"),
        "username": x.get("username") or x.get("userName"),
        "first_name": x.get("first_name"),
        "last_name": x.get("last_name"),
        "display_name": x.get("name") or _name(x.get("first_name"), x.get("last_name")),
        "is_active": x.get("is_active"),
        "is_bot": x.get("is_bot"),
        "has_premium": x.get("has_premium"),
    }


def normalize_stats(x: dict[str, Any] | None) -> dict[str, Any] | None:
    if not x:
        return None
    out = {k: v for k, v in x.items() if k not in DROPPED_FIELDS}
    fav = out.get("favorite_chat")
    if isinstance(fav, dict):
        out["favorite_chat"] = normalize_chat(fav)
    return out


def normalize_chat(x: dict[str, Any]) -> dict[str, Any]:
    username = x.get("username")
    link = x.get("link") or (f"https://t.me/{username}" if username else None)
    return {
        "id": x.get("id"),
        "title": x.get("title"),
        "username": username,
        "is_private": x.get("isPrivate"),
        "is_channel": x.get("isChannel"),
        "link": link,
    }


def normalize_user_chat(x: dict[str, Any]) -> dict[str, Any]:
    return {
        "chat": normalize_chat(x.get("chat") or {}),
        "messages_count": x.get("messagesCount"),
        "first_message": x.get("firstMessage"),
        "last_message": x.get("lastMessage"),
        "is_admin": x.get("isAdmin"),
        "is_left": x.get("isLeft"),
    }


def normalize_name_entry(x: dict[str, Any]) -> dict[str, Any]:
    return {"value": x.get("name"), "date_time": x.get("date_time")}
