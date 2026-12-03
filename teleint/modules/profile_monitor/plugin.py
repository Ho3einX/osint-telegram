"""Module E: snapshot public profile fields and report newly observed changes.

Only targets enrolled with ``teleint monitor add`` (or the workflow's ``monitor`` input) are snapshotted, and
snapshots expire after the monitor TTL. Changes TELEINT observed between its own snapshots are reported as
``Observed (TELEINT snapshot)``. Earlier history that TELEINT did not witness can only come from a third party
(FunStat name and username history) and is labelled as historical and not independently recoverable.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from teleint.core.models import Category, Finding, Status
from teleint.core.registry import BasePlugin, PluginMeta
from teleint.integrations.funstat.client import BudgetExceededError
from teleint.integrations.http import ApiError, NotConfiguredError
from teleint.modules._common import finding, identity, unavailable

NAME = "profile_monitor"
TRACKED_FIELDS = (
    "display_name",
    "username",
    "bio",
    "photo_digest",
    "kind",
    "subscribers",
    "members",
    "active_usernames",
    "verified",
    "premium",
)


def snapshot_digest(data: dict[str, Any]) -> str:
    payload = {k: data.get(k) for k in TRACKED_FIELDS if k not in {"subscribers", "members"}}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def diff_snapshots(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    changes = []
    for key in TRACKED_FIELDS:
        if old.get(key) != new.get(key):
            changes.append({"field": key, "before": old.get(key), "after": new.get(key)})
    return changes


class ProfileMonitorPlugin(BasePlugin):
    meta = PluginMeta(
        name=NAME,
        version="1.0.0",
        description="Records public profile snapshots for explicitly enrolled targets and reports changes, "
        "separating newly observed changes from third-party historical records.",
        config_schema={
            "type": "object",
            "properties": {
                "hash_photo": {"type": "boolean", "default": True},
            },
        },
    )

    async def run(self, ctx) -> list[Finding]:
        out: list[Finding] = []
        ident = identity(ctx)
        key = ident.get("username") or (str(ident["id"]) if ident.get("id") else None)
        if ctx.db is None or key is None:
            out.append(
                unavailable(
                    NAME,
                    Category.PROFILE_CHANGE,
                    "teleint_snapshot",
                    "No database or no resolvable target",
                    "monitor.state",
                )
            )
            return out
        monitor = ctx.db.get_monitor(key)
        if monitor is None and ctx.request.monitor:
            monitor = ctx.db.add_monitor(
                key,
                ctx.request.operator,
                "enrolled with the investigation's monitor flag",
                ctx.settings.monitor_ttl_days,
            )
            ctx.db.audit(
                ctx.request.operator,
                "monitor.enroll",
                key,
                ctx.investigation_id,
                {"ttl_days": ctx.settings.monitor_ttl_days},
            )
        if monitor is None:
            out.append(
                finding(
                    NAME,
                    Category.PROFILE_CHANGE,
                    "monitoring",
                    "not enrolled",
                    "teleint",
                    Status.UNAVAILABLE,
                    confidence=0.0,
                    notes="Profile monitoring runs only for explicitly submitted targets "
                    "(teleint monitor add, or the workflow 'monitor' input)",
                )
            )
        else:
            await self._snapshot(ctx, key, ident, out)
        await self._funstat_history(ctx, ident, out)
        return out

    async def _snapshot(self, ctx, key: str, ident: dict[str, Any], out: list[Finding]) -> None:
        if ident.get("username"):
            try:
                page = await ctx.integrations.tme.entity(ident["username"], fresh=True)
                if page["exists"]:
                    ident = {
                        **ident,
                        "display_name": page["title"],
                        "bio": page["description"],
                        "photo_url": page["photo_url"],
                        "kind": page["kind"],
                    }
            except ApiError as exc:
                ctx.log(f"fresh snapshot fetch failed: {exc}", "WARNING", NAME)
        data = {
            "display_name": ident.get("display_name"),
            "username": ident.get("username"),
            "bio": ident.get("bio"),
            "kind": ident.get("kind"),
            "photo_url": ident.get("photo_url"),
            "photo_digest": None,
        }
        if ident.get("photo_url") and self.config.get("hash_photo", True):
            try:
                resp = await ctx.integrations.tme.client.get(ident["photo_url"], timeout=15.0)
                if resp.status_code == 200:
                    data["photo_digest"] = hashlib.sha256(resp.content).hexdigest()[:20]
            except Exception as exc:
                ctx.log(f"photo hash failed: {type(exc).__name__}", "WARNING", NAME)
        if data["photo_url"] and data["photo_digest"] is None:
            data["photo_digest"] = "present"
        previous = ctx.db.snapshots(key)
        digest = snapshot_digest(data)
        ctx.db.add_snapshot(key, "telegram_web", data, digest, ctx.settings.monitor_ttl_days)
        ctx.db.touch_monitor(key)
        now = datetime.now(tz=UTC)
        if not previous:
            out.append(
                finding(
                    NAME,
                    Category.PROFILE_CHANGE,
                    "baseline",
                    data,
                    "teleint_snapshot",
                    Status.OBSERVED,
                    f"https://t.me/{ident['username']}" if ident.get("username") else None,
                    qualifier="TELEINT snapshot",
                    event_time=now,
                    notes="First snapshot; earlier changes cannot be recovered by TELEINT",
                )
            )
            return
        for snap in previous:
            observed = snap.observed_at if snap.observed_at.tzinfo else snap.observed_at.replace(tzinfo=UTC)
            out.append(
                finding(
                    NAME,
                    Category.PROFILE_CHANGE,
                    "snapshot",
                    {
                        "digest": snap.digest[:12],
                        "display_name": snap.data.get("display_name"),
                        "username": snap.data.get("username"),
                    },
                    "teleint_snapshot",
                    Status.OBSERVED,
                    qualifier="TELEINT snapshot",
                    event_time=observed,
                )
            )
        last = previous[-1]
        changes = diff_snapshots(last.data, data)
        last_at = last.observed_at if last.observed_at.tzinfo else last.observed_at.replace(tzinfo=UTC)
        for change in changes:
            if change["field"] == "photo_digest":
                change = {**change, "before": "previous photo", "after": "new photo"}
            out.append(
                finding(
                    NAME,
                    Category.PROFILE_CHANGE,
                    f"changed.{change['field']}",
                    change,
                    "teleint_snapshot",
                    Status.OBSERVED,
                    f"https://t.me/{ident['username']}" if ident.get("username") else None,
                    qualifier="TELEINT snapshot",
                    event_time=now,
                    notes=f"Newly observed between {last_at.isoformat()} and {now.isoformat()}",
                )
            )
        if not changes:
            out.append(
                finding(
                    NAME,
                    Category.PROFILE_CHANGE,
                    "no_change_since_last_snapshot",
                    last_at.isoformat(),
                    "teleint_snapshot",
                    Status.OBSERVED,
                    qualifier="TELEINT snapshot",
                    event_time=now,
                )
            )

    async def _funstat_history(self, ctx, ident: dict[str, Any], out: list[Finding]) -> None:
        fs = ctx.integrations.funstat
        uid = ident.get("id")
        if (
            not fs.configured()
            or not uid
            or ctx.depth.value == "quick"
            or ident.get("kind") not in (None, "user", "bot")
        ):
            return
        for label, call in (("display_name", fs.names), ("username", fs.usernames)):
            try:
                entries = await call(uid)
            except (ApiError, NotConfiguredError, BudgetExceededError) as exc:
                out.append(unavailable(NAME, Category.PROFILE_CHANGE, "funstat", str(exc), f"funstat.{label}_history"))
                continue
            for entry in entries:
                when = None
                if entry.get("date_time"):
                    try:
                        when = datetime.fromisoformat(str(entry["date_time"]).replace("Z", "+00:00"))
                    except ValueError:
                        when = None
                out.append(
                    finding(
                        NAME,
                        Category.PROFILE_CHANGE,
                        f"historical.{label}",
                        entry["value"],
                        "funstat",
                        Status.OBSERVED,
                        qualifier="FunStat history",
                        event_time=when,
                        entity=f"tg:{uid}",
                        notes="Historical value reported by FunStat; not independently recoverable",
                    )
                )
