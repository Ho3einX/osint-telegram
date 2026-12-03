"""Minimal asynchronous event bus used for progress reporting and extension hooks."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

Handler = Callable[[str, dict[str, Any]], Awaitable[None] | None]

INVESTIGATION_STARTED = "investigation.started"
INVESTIGATION_FINISHED = "investigation.finished"
MODULE_STARTED = "module.started"
MODULE_FINISHED = "module.finished"
FINDING_ADDED = "finding.added"


class EventBus:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = defaultdict(list)
        self.history: list[tuple[str, dict[str, Any]]] = []

    def subscribe(self, event: str, handler: Handler) -> None:
        self._handlers[event].append(handler)

    async def emit(self, event: str, **payload: Any) -> None:
        self.history.append((event, payload))
        for handler in [*self._handlers.get(event, []), *self._handlers.get("*", [])]:
            with contextlib.suppress(Exception):
                result = handler(event, payload)
                if inspect.isawaitable(result):
                    await result

    async def emit_soon(self, event: str, **payload: Any) -> None:
        await asyncio.sleep(0)
        await self.emit(event, **payload)
