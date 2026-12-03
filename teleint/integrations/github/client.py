"""GitHub REST adapter (https://docs.github.com/en/rest). A token is optional for public data.

Search limits: 10 requests/minute unauthenticated, 30/minute authenticated; code search needs a token.
"""

from __future__ import annotations

import base64
from typing import Any

from teleint.integrations.http import ApiError, HttpService, NotConfiguredError

API = "https://api.github.com"


class GitHubClient(HttpService):
    name = "github"

    def __init__(self, *args: Any, token: str | None = None, **kwargs: Any) -> None:
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        super().__init__(*args, base_url=API, headers=headers, **kwargs)
        self.token = token

    def configured(self) -> bool:
        return True

    async def search_users(self, query: str, per_page: int = 10) -> list[dict[str, Any]]:
        resp = await self.request(
            "GET", "/search/users", params={"q": query, "per_page": per_page}, operation="search.users"
        )
        return [
            {"login": u.get("login"), "id": u.get("id"), "url": u.get("html_url"), "type": u.get("type")}
            for u in resp.data.get("items") or []
        ]

    async def user(self, login: str) -> dict[str, Any] | None:
        try:
            resp = await self.request("GET", f"/users/{login}", operation="users.get")
        except ApiError as exc:
            if exc.status == 404:
                return None
            raise
        u = resp.data
        return {
            "login": u.get("login"),
            "id": u.get("id"),
            "name": u.get("name"),
            "bio": u.get("bio"),
            "blog": u.get("blog"),
            "twitter_username": u.get("twitter_username"),
            "public_repos": u.get("public_repos"),
            "created_at": u.get("created_at"),
            "url": u.get("html_url"),
            "type": u.get("type"),
        }

    async def search_repos(self, query: str, per_page: int = 30, page: int = 1, sort: str = "stars") -> dict[str, Any]:
        resp = await self.request(
            "GET",
            "/search/repositories",
            params={"q": query, "per_page": per_page, "page": page, "sort": sort},
            operation="search.repositories",
        )
        return resp.data

    async def search_issues(self, query: str, per_page: int = 10) -> list[dict[str, Any]]:
        """Search issues and pull requests. GitHub requires an explicit ``is:issue`` or ``is:pull-request``."""
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for kind in ("is:issue", "is:pull-request"):
            resp = await self.request(
                "GET",
                "/search/issues",
                params={"q": f"{query} {kind}", "per_page": per_page},
                operation="search.issues",
            )
            for i in resp.data.get("items") or []:
                if i.get("html_url") in seen:
                    continue
                seen.add(i.get("html_url"))
                repo_url = i.get("repository_url") or ""
                out.append(
                    {
                        "title": i.get("title"),
                        "url": i.get("html_url"),
                        "repository": "/".join(repo_url.split("/")[-2:]) if repo_url else None,
                        "created_at": i.get("created_at"),
                        "kind": "issue" if kind == "is:issue" else "pull_request",
                    }
                )
        return out

    async def search_code(self, query: str, per_page: int = 20) -> list[dict[str, Any]]:
        if not self.token:
            raise NotConfiguredError("GitHub code search requires TELEINT_GITHUB_TOKEN")
        resp = await self.request(
            "GET", "/search/code", params={"q": query, "per_page": per_page}, operation="search.code"
        )
        return [
            {"path": i.get("path"), "repo": (i.get("repository") or {}).get("full_name"), "url": i.get("html_url")}
            for i in resp.data.get("items") or []
        ]

    async def repo(self, full_name: str) -> dict[str, Any] | None:
        try:
            resp = await self.request("GET", f"/repos/{full_name}", operation="repos.get")
        except ApiError as exc:
            if exc.status == 404:
                return None
            raise
        return resp.data

    async def readme(self, full_name: str) -> str | None:
        try:
            resp = await self.request("GET", f"/repos/{full_name}/readme", operation="repos.readme")
        except ApiError as exc:
            if exc.status == 404:
                return None
            raise
        content = resp.data.get("content")
        if not content:
            return None
        return base64.b64decode(content).decode("utf-8", errors="replace")

    async def graphql(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.token:
            raise NotConfiguredError("GitHub GraphQL requires TELEINT_GITHUB_TOKEN")
        resp = await self.request(
            "POST",
            "/graphql",
            json_body={"query": query, "variables": variables or {}},
            operation="graphql",
            use_cache=False,
        )
        if resp.data.get("errors"):
            raise ApiError(self.name, str(resp.data["errors"])[:300])
        return resp.data.get("data") or {}

    async def rate_limit(self) -> dict[str, Any]:
        resp = await self.request("GET", "/rate_limit", operation="rate_limit", use_cache=False)
        return resp.data.get("resources", {})

    async def healthcheck(self) -> dict[str, Any]:
        info = await super().healthcheck()
        try:
            limits = await self.rate_limit()
            info["search_remaining"] = (limits.get("search") or {}).get("remaining")
            info["core_remaining"] = (limits.get("core") or {}).get("remaining")
            info["reachable"] = True
        except ApiError as exc:
            info["reachable"] = False
            info["error"] = str(exc)
        return info
