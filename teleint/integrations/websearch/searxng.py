"""SearXNG JSON API adapter (https://docs.searxng.org/dev/search_api.html).

The operator supplies an instance URL whose ``search.formats`` setting enables ``json``. Public instances often
disable it and answer 403, which is reported as unavailable.
"""

from __future__ import annotations

from typing import Any

from teleint.integrations.http import ApiError, HttpService, NotConfiguredError


class SearxngClient(HttpService):
    name = "searxng"

    def __init__(self, *args: Any, instance_url: str | None = None, **kwargs: Any) -> None:
        super().__init__(*args, base_url=instance_url or "", **kwargs)
        self.instance_url = instance_url

    def configured(self) -> bool:
        return bool(self.instance_url)

    async def search(
        self, query: str, pages: int = 1, categories: str = "general", time_range: str | None = None
    ) -> list[dict[str, Any]]:
        if not self.instance_url:
            raise NotConfiguredError("TELEINT_SEARXNG_URL is not set")
        results: list[dict[str, Any]] = []
        rank = 0
        for page in range(1, max(1, pages) + 1):
            params: dict[str, Any] = {"q": query, "format": "json", "pageno": page, "categories": categories}
            if time_range:
                params["time_range"] = time_range
            try:
                resp = await self.request("GET", "/search", params=params, operation="search")
            except ApiError as exc:
                if exc.status == 403:
                    raise NotConfiguredError("SearXNG instance does not allow format=json") from exc
                raise
            items = resp.data.get("results") or []
            for item in items:
                rank += 1
                results.append(
                    {
                        "title": item.get("title"),
                        "url": item.get("url"),
                        "snippet": item.get("content"),
                        "rank": rank,
                        "engine": "searxng:" + ",".join(item.get("engines") or [item.get("engine") or "?"]),
                        "query": query,
                        "published": item.get("publishedDate"),
                    }
                )
            if not items:
                break
        return results
