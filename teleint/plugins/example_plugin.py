"""Example third-party plugin: flags operator-supplied keywords found in the target's public bio.

Registered through the ``teleint.plugins`` entry point in ``pyproject.toml``. Copy this file as a starting point
for a new intelligence source; the core engine does not need to change.
"""

from __future__ import annotations

from teleint.core.models import Category, Finding, Status
from teleint.core.registry import BasePlugin, PluginMeta
from teleint.modules._common import finding, identity


class ExampleKeywordPlugin(BasePlugin):
    meta = PluginMeta(
        name="example_keywords",
        version="0.1.0",
        description="Example plugin: reports which operator keywords appear in the public bio or description.",
        dependencies=[],
        config_schema={
            "type": "object",
            "properties": {"case_sensitive": {"type": "boolean", "default": False}},
            "additionalProperties": False,
        },
        investigation_types=["username"],
        default_enabled=False,
    )

    async def run(self, ctx) -> list[Finding]:
        ident = identity(ctx)
        bio = ident.get("bio") or ""
        if not self.config["case_sensitive"]:
            bio = bio.lower()
        hits = [k for k in ctx.request.keywords if (k if self.config["case_sensitive"] else k.lower()) in bio]
        return [
            finding(
                "example_keywords",
                Category.PROFILE,
                "bio_keywords",
                hits,
                "teleint",
                Status.CONFIRMED,
                f"https://t.me/{ident['username']}" if ident.get("username") else None,
                absent=not hits,
                notes="Derived from the public bio collected by telegram_user",
            )
        ]
