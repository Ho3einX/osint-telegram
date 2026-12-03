"""Per-investigation runtime context handed to every plugin."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from teleint.core.models import Depth, InvestigationRequest, LogEntry
from teleint.security.redaction import redact
from teleint.security.validation import ValidatedTarget

if TYPE_CHECKING:
    from teleint.core.config import Settings
    from teleint.core.events import EventBus
    from teleint.integrations.factory import Integrations
    from teleint.storage.database import Database


@dataclass
class RunContext:
    request: InvestigationRequest
    target: ValidatedTarget
    settings: Settings
    integrations: Integrations
    events: EventBus
    db: Database | None = None
    investigation_id: str | None = None
    logs: list[LogEntry] = field(default_factory=list)
    shared: dict[str, Any] = field(default_factory=dict)

    @property
    def depth(self) -> Depth:
        return self.request.depth

    def by_depth(self, quick: Any, standard: Any, deep: Any) -> Any:
        return {Depth.QUICK: quick, Depth.STANDARD: standard, Depth.DEEP: deep}[self.depth]

    def log(self, message: str, level: str = "INFO", module: str = "core") -> None:
        self.logs.append(LogEntry(level=level, module=module, message=redact(message)))
