"""Input validation and scope guardrails."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,31}$")
NUMERIC_ID_RE = re.compile(r"^-?\d{5,20}$")
PHONE_LIKE_RE = re.compile(r"^\+?[\d\s().-]{7,20}$")
TME_LINK_RE = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/(?:s/)?([A-Za-z0-9_]{4,32})/?$", re.I)


class TargetKind(StrEnum):
    USERNAME = "username"
    NUMERIC_ID = "numeric_id"


class ValidationError(ValueError):
    """Raised when an input is outside TELEINT's permitted scope or malformed."""


@dataclass(frozen=True)
class ValidatedTarget:
    raw: str
    kind: TargetKind
    value: str

    @property
    def username(self) -> str | None:
        return self.value if self.kind is TargetKind.USERNAME else None

    @property
    def numeric_id(self) -> int | None:
        return int(self.value) if self.kind is TargetKind.NUMERIC_ID else None


def normalize_username(raw: str) -> str:
    value = raw.strip()
    match = TME_LINK_RE.match(value)
    if match:
        value = match.group(1)
    return value.lstrip("@").strip().lower()


def validate_target(raw: str) -> ValidatedTarget:
    """Accept a public username, a t.me link or a numeric Telegram ID. Phone numbers are refused."""
    if raw is None or not str(raw).strip():
        raise ValidationError("A target username or numeric ID is required.")
    text = str(raw).strip()
    if text.startswith("+") or (PHONE_LIKE_RE.match(text) and not NUMERIC_ID_RE.match(text)):
        raise ValidationError("Phone-number lookups are outside TELEINT's scope and are refused.")
    if NUMERIC_ID_RE.match(text):
        return ValidatedTarget(raw=text, kind=TargetKind.NUMERIC_ID, value=text)
    username = normalize_username(text)
    if not USERNAME_RE.match(username):
        raise ValidationError(
            "Invalid Telegram username: 5-32 characters, letters, digits and underscores, starting with a letter."
        )
    return ValidatedTarget(raw=text, kind=TargetKind.USERNAME, value=username)


AUTH_ACK_VALUES = {"true", "yes", "1", "i_am_authorized", "acknowledged"}


def require_authorization(ack: str | bool | None) -> None:
    """Every investigation must carry an explicit operator authorization acknowledgement."""
    if isinstance(ack, bool):
        ok = ack
    else:
        ok = str(ack or "").strip().lower() in AUTH_ACK_VALUES
    if not ok:
        raise ValidationError(
            "Operator authorization acknowledgement missing. Confirm you are authorized to investigate "
            "this target and that only public data will be collected."
        )


def parse_modules(raw: str | list[str] | None, available: list[str]) -> list[str]:
    if raw is None or raw == "" or raw == "all" or raw == ["all"]:
        return list(available)
    items = raw if isinstance(raw, list) else [p.strip() for p in raw.replace(";", ",").split(",")]
    chosen = [p for p in items if p]
    unknown = [p for p in chosen if p not in available]
    if unknown:
        raise ValidationError(f"Unknown modules: {', '.join(unknown)}. Available: {', '.join(available)}")
    return chosen
