"""Secret handling: loading from the environment, registering for redaction, GitHub log masking."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from typing import TextIO

from teleint.security.redaction import Redactor, global_redactor

SECRET_ENV_VARS: tuple[str, ...] = (
    "TELEINT_FUNSTAT_TOKEN",
    "TELEINT_GOOGLE_API_KEY",
    "TELEINT_GOOGLE_CX",
    "TELEINT_GITHUB_TOKEN",
    "TELEINT_TELEGRAM_API_ID",
    "TELEINT_TELEGRAM_API_HASH",
    "TELEINT_TELEGRAM_SESSION",
    "TELEINT_TELEGRAM_BOT_TOKEN",
    "TELEINT_SEARXNG_URL",
    "TELEINT_DATABASE_URL",
    "TELEINT_REDIS_URL",
)


@dataclass
class SecretStore:
    """Holds secret values and never prints them. ``repr`` shows names only."""

    values: dict[str, str] = field(default_factory=dict)

    def __repr__(self) -> str:
        return f"SecretStore(names={sorted(self.values)})"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> SecretStore:
        env = dict(os.environ) if env is None else env
        found = {name: env[name].strip() for name in SECRET_ENV_VARS if env.get(name, "").strip()}
        store = cls(found)
        store.register(global_redactor())
        return store

    def get(self, name: str) -> str | None:
        return self.values.get(name)

    def has(self, name: str) -> bool:
        return bool(self.values.get(name))

    def register(self, redactor: Redactor) -> None:
        for value in self.values.values():
            redactor.add(value)
            if "://" in value and "@" in value:
                redactor.add(value.split("://", 1)[1].split("@", 1)[0])

    def emit_github_masks(self, stream: TextIO | None = None, force: bool = False) -> int:
        """Write ``::add-mask::`` workflow commands so GitHub hides the values in every later log line."""
        if not force and os.environ.get("GITHUB_ACTIONS") != "true":
            return 0
        out = stream or sys.stdout
        count = 0
        for value in self.values.values():
            for line in value.splitlines():
                if line.strip():
                    out.write(f"::add-mask::{line.strip()}\n")
                    count += 1
        out.flush()
        return count


def mask_value(value: str | None, keep: int = 2) -> str:
    """Return a display form such as ``ab******`` that never reveals the full value."""
    if not value:
        return ""
    if len(value) <= keep * 2:
        return "*" * len(value)
    return value[:keep] + "*" * 6
