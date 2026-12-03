"""Shared data contracts. Every collected fact is a :class:`Finding`."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utcnow() -> datetime:
    return datetime.now(tz=UTC)


class Status(StrEnum):
    """Verification status of a finding.

    CONFIRMED   the platform itself returned the value (t.me page, MTProto, Bot API).
    OBSERVED    a third-party dataset or a TELEINT snapshot recorded it; not re-verified at the source.
    PROBABLE    several independent pieces of evidence point the same way, without platform confirmation.
    UNVERIFIED  a search hit or name match only; no supporting evidence.
    UNAVAILABLE the source could not be queried (not configured, failed, rate-limited, sunset).
    """

    CONFIRMED = "Confirmed"
    OBSERVED = "Observed"
    PROBABLE = "Probable"
    UNVERIFIED = "Unverified"
    UNAVAILABLE = "Unavailable"


class Depth(StrEnum):
    QUICK = "quick"
    STANDARD = "standard"
    DEEP = "deep"


class Category(StrEnum):
    PROFILE = "profile"
    USERNAME = "username"
    GROUP_CHANNEL = "group_channel"
    MESSAGE = "message"
    PROFILE_CHANGE = "profile_change"
    FOOTPRINT = "footprint"
    EXTERNAL_API = "external_api"
    RELATED_ACCOUNT = "related_account"
    SYSTEM = "system"


class Association(StrEnum):
    """How a group or channel relates to the target. Never upgraded to membership without proof."""

    IS_TARGET = "is_target"
    CONFIRMED_MEMBERSHIP = "confirmed_membership"
    OBSERVED_MEMBERSHIP = "observed_membership"
    PUBLIC_ASSOCIATION = "public_association"
    SEARCH_MATCH = "search_match"


class Evidence(BaseModel):
    model_config = ConfigDict(frozen=True)

    description: str
    source: str
    url: str | None = None
    observed_at: datetime = Field(default_factory=utcnow)


class Finding(BaseModel):
    """A single collected value with full provenance."""

    category: Category
    field: str
    value: Any = None
    source: str
    url: str | None = None
    collected_at: datetime = Field(default_factory=utcnow)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    status: Status = Status.UNVERIFIED
    qualifier: str | None = None
    module: str = ""
    entity: str | None = None
    event_time: datetime | None = None
    absent: bool = False
    association: Association | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    notes: str | None = None
    raw: dict[str, Any] | None = None

    @field_validator("collected_at", "event_time")
    @classmethod
    def _tz(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value

    @property
    def status_label(self) -> str:
        return f"{self.status.value} ({self.qualifier})" if self.qualifier else self.status.value

    def fingerprint(self) -> str:
        payload = json.dumps([self.category, self.field, self.value, self.entity], default=str, sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def to_public_dict(self) -> dict[str, Any]:
        data = self.model_dump(mode="json", exclude={"raw"})
        data["status_label"] = self.status_label
        data["fingerprint"] = self.fingerprint()
        return data


class SourceCall(BaseModel):
    """One request made to an external source, for the External API Results section."""

    source: str
    operation: str
    ok: bool
    status_code: int | None = None
    duration_ms: float | None = None
    cached: bool = False
    error: str | None = None
    cost: float | None = None
    at: datetime = Field(default_factory=utcnow)


class LogEntry(BaseModel):
    at: datetime = Field(default_factory=utcnow)
    level: str = "INFO"
    module: str = "core"
    message: str


class ModuleResult(BaseModel):
    module: str
    version: str
    ok: bool = True
    error: str | None = None
    duration_ms: float = 0.0
    findings: list[Finding] = Field(default_factory=list)
    calls: list[SourceCall] = Field(default_factory=list)
    skipped_reason: str | None = None


class InvestigationRequest(BaseModel):
    target: str
    modules: list[str] = Field(default_factory=list)
    depth: Depth = Depth.STANDARD
    authorized: bool = False
    operator: str = "unknown"
    channels: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    date_from: datetime | None = None
    date_to: datetime | None = None
    funstat_sensitive: bool = False
    monitor: bool = False
