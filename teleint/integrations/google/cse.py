"""Google Custom Search JSON API adapter.

Status checked 2026-12-03 at https://developers.google.com/custom-search/v1/overview: closed to new customers,
existing customers must migrate by 2027-01-01; 100 free queries/day, then $5 per 1000 up to 10k/day.
Results: at most 10 per request (``num``), ``start`` + ``num`` cannot pass 100.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from teleint.integrations.http import ApiError, HttpService, NotConfiguredError

ENDPOINT = "https://customsearch.googleapis.com/customsearch/v1"


class GoogleCseClient(HttpService):
    name = "google_cse"

    def __init__(
        self,
        *args: Any,
        api_key: str | None = None,
        cx: str | None = None,
        sunset: date = date(2027, 1, 1),
        today: date | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.api_key = api_key
        self.cx = cx
        self.sunset = sunset
        self._today = today
        self.queries_used = 0

    def today(self) -> date:
        return self._today or datetime.now(tz=UTC).date()

    def sunset_reached(self) -> bool:
        return self.today() >= self.sunset

    def configured(self) -> bool:
        return bool(self.api_key and self.cx) and not self.sunset_reached()

    async def search(self, query: str, pages: int = 1, num: int = 10, **extra: Any) -> list[dict[str, Any]]:
        if self.sunset_reached():
            raise NotConfiguredError(f"Google Custom Search JSON API discontinued on {self.sunset.isoformat()}")
        if not (self.api_key and self.cx):
            raise NotConfiguredError("TELEINT_GOOGLE_API_KEY and TELEINT_GOOGLE_CX are not set")
        num = max(1, min(10, num))
        results: list[dict[str, Any]] = []
        for page in range(max(1, pages)):
            start = 1 + page * num
            if start + num - 1 > 100:
                break
            params = {"key": self.api_key, "cx": self.cx, "q": query, "num": num, "start": start, **extra}
            try:
                resp = await self.request("GET", ENDPOINT, params=params, operation="cse.list")
            except ApiError as exc:
                if exc.status in (400, 403) and isinstance(exc.body, dict):
                    reason = (exc.body.get("error") or {}).get("message", "")
                    raise ApiError(self.name, f"HTTP {exc.status}: {reason}", status=exc.status) from exc
                raise
            if not resp.cached:
                self.queries_used += 1
            items = resp.data.get("items") or []
            for rank, item in enumerate(items, start=start):
                results.append(
                    {
                        "title": item.get("title"),
                        "url": item.get("link"),
                        "snippet": item.get("snippet"),
                        "display_url": item.get("displayLink"),
                        "rank": rank,
                        "engine": "google_cse",
                        "query": query,
                    }
                )
            if len(items) < num or not (resp.data.get("queries") or {}).get("nextPage"):
                break
        return results
