"""Command-line interface: ``teleint <command>``."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from teleint import __version__
from teleint.core.config import Settings
from teleint.core.models import Depth, InvestigationRequest
from teleint.security.validation import ValidationError, validate_target
from teleint.utils.logging import configure_logging


def _split(value: str | None) -> list[str]:
    if not value:
        return []
    return [p.strip() for p in value.replace(";", ",").replace("\n", ",").split(",") if p.strip()]


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on", "i_am_authorized", "acknowledged"}


def _db(settings: Settings):
    from teleint.storage.database import Database

    db = Database(settings.database_url)
    db.upgrade()
    return db


def cmd_investigate(args: argparse.Namespace, settings: Settings) -> int:
    from teleint.core.orchestrator import Orchestrator

    if args.output:
        settings.output_dir = args.output
    if args.funstat_sensitive:
        settings.funstat_sensitive = True
    request = InvestigationRequest(
        target=args.target,
        modules=_split(args.modules) if args.modules and args.modules != "all" else [],
        depth=Depth(args.depth),
        authorized=_truthy(args.authorized),
        operator=args.operator or os.environ.get("GITHUB_ACTOR") or os.environ.get("USER") or "operator",
        channels=_split(args.channels),
        keywords=_split(args.keywords),
        date_from=_date(args.date_from),
        date_to=_date(args.date_to),
        funstat_sensitive=bool(args.funstat_sensitive),
        monitor=bool(args.monitor),
    )
    orch = Orchestrator(settings)
    if args.modules == "all":
        request = request.model_copy(update={"modules": orch.registry.names()})
    outcome = asyncio.run(orch.investigate(request))
    print(
        json.dumps(
            {
                "investigation_id": outcome.investigation_id,
                "html": str(outcome.html_path),
                "json": str(outcome.json_path),
                "findings": len(outcome.report["findings"]),
                "status_counts": outcome.report["status_counts"],
            },
            indent=2,
        )
    )
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### TELEINT investigation\n\n* Findings: {len(outcome.report['findings'])}\n")
            for k, v in sorted(outcome.report["status_counts"].items()):
                fh.write(f"* {k}: {v}\n")
            fh.write(f"* Modules: {', '.join(outcome.report['meta']['modules'])}\n")
    return 0


def cmd_monitor(args: argparse.Namespace, settings: Settings) -> int:
    db = _db(settings)
    if args.action == "add":
        if not _truthy(args.authorized):
            raise ValidationError("Monitoring requires --authorized yes (operator authorization acknowledgement)")
        target = validate_target(args.target)
        row = db.add_monitor(
            target.value,
            args.operator or "operator",
            args.reason or "explicitly submitted",
            args.ttl_days or settings.monitor_ttl_days,
        )
        db.audit(
            args.operator or "operator",
            "monitor.add",
            target.value,
            details={"ttl_days": args.ttl_days or settings.monitor_ttl_days},
        )
        print(json.dumps({"target": row.target, "expires_at": row.expires_at.isoformat()}))
        return 0
    if args.action == "list":
        rows = [
            {
                "target": m.target,
                "submitted_by": m.submitted_by,
                "expires_at": m.expires_at.isoformat(),
                "last_checked_at": m.last_checked_at.isoformat() if m.last_checked_at else None,
            }
            for m in db.monitors()
        ]
        print(json.dumps(rows, indent=2))
        return 0
    if args.action == "remove":
        target = validate_target(args.target).value
        counts = db.delete_target(target)
        db.audit(args.operator or "operator", "monitor.remove", "[deleted]", details=counts)
        print(json.dumps(counts))
        return 0
    if args.action == "run":
        from teleint.core.orchestrator import Orchestrator

        counts = db.purge_expired()
        targets = [m.target for m in db.monitors()]
        results = []
        for target in targets:
            orch = Orchestrator(settings, database=db)
            req = InvestigationRequest(
                target=target,
                modules=["telegram_user", "profile_monitor"],
                depth=Depth.QUICK,
                authorized=True,
                operator="monitor-scheduler",
            )
            outcome = asyncio.run(orch.investigate(req, write_files=bool(args.reports)))
            changes = [f for f in outcome.report["findings"] if f["field"].startswith("changed.")]
            results.append({"target": target, "changes": len(changes)})
        print(json.dumps({"purged": counts, "checked": results}, indent=2))
        return 0
    return 2


def cmd_delete(args: argparse.Namespace, settings: Settings) -> int:
    db = _db(settings)
    target = validate_target(args.target).value
    counts = db.delete_target(target)
    db.audit(args.operator or "operator", "data.delete", "[deleted]", details=counts)
    if args.reports_dir:
        removed = 0
        for path in Path(args.reports_dir).glob(f"teleint-{target}-*"):
            path.unlink()
            removed += 1
        counts["report_files"] = removed
    print(json.dumps(counts))
    return 0


def cmd_purge(args: argparse.Namespace, settings: Settings) -> int:
    db = _db(settings)
    counts = db.purge_expired()
    db.audit("system", "retention.purge", details=counts)
    print(json.dumps(counts))
    return 0


def cmd_db(args: argparse.Namespace, settings: Settings) -> int:
    from teleint.storage.database import Database

    db = Database(settings.database_url)
    if args.action == "upgrade":
        db.upgrade()
    print(json.dumps({"url": db.url.split("@")[-1], "revision": db.current_revision()}))
    return 0


def cmd_plugins(args: argparse.Namespace, settings: Settings) -> int:
    from teleint.core.registry import builtin_registry

    reg = builtin_registry()
    print(json.dumps({"plugins": reg.describe(), "load_errors": reg.load_errors}, indent=2))
    return 0


def cmd_health(args: argparse.Namespace, settings: Settings) -> int:
    from teleint.integrations.factory import build_integrations

    async def run() -> list[dict]:
        integ = build_integrations(settings)
        try:
            return await integ.health(live=args.live)
        finally:
            await integ.aclose()

    print(json.dumps(asyncio.run(run()), indent=2, default=str))
    return 0


def cmd_demo(args: argparse.Namespace, settings: Settings) -> int:
    from teleint.core.orchestrator import write_report
    from teleint.reporting.demo import build_demo_report

    html_path, json_path = write_report(build_demo_report(), Path(args.output))
    print(json.dumps({"html": str(html_path), "json": str(json_path), "synthetic": True}))
    return 0


def cmd_audit(args: argparse.Namespace, settings: Settings) -> int:
    db = _db(settings)
    rows = [
        {
            "at": a.at.isoformat(),
            "actor": a.actor,
            "action": a.action,
            "target": a.target,
            "investigation_id": a.investigation_id,
            "details": a.details,
        }
        for a in db.audit_entries(args.limit)
    ]
    print(json.dumps(rows, indent=2, default=str))
    return 0


def cmd_discovery(args: argparse.Namespace, settings: Settings) -> int:
    from teleint.discovery.cli import run_discovery_command

    return run_discovery_command(args, settings)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="teleint", description="TELEINT: public-data Telegram OSINT framework")
    p.add_argument("--version", action="version", version=f"teleint {__version__}")
    p.add_argument("--log-level", default=os.environ.get("TELEINT_LOG_LEVEL", "INFO"))
    p.add_argument("--text-logs", action="store_true", help="human-readable logs instead of JSON")
    sub = p.add_subparsers(dest="command", required=True)

    inv = sub.add_parser("investigate", help="run an investigation and write the HTML/JSON report")
    inv.add_argument("target", help="public username, t.me link or numeric Telegram ID")
    inv.add_argument("--modules", default="", help="comma separated, 'all', or empty for the default set")
    inv.add_argument("--depth", choices=[d.value for d in Depth], default="standard")
    inv.add_argument(
        "--authorized",
        default=os.environ.get("TELEINT_AUTHORIZED", ""),
        help="operator authorization acknowledgement: 'yes' confirms you may investigate the target",
    )
    inv.add_argument("--operator", default=None)
    inv.add_argument("--channels", default="", help="public channels to search for messages")
    inv.add_argument("--keywords", default="", help="keywords for message and web search")
    inv.add_argument("--date-from", dest="date_from", default=None)
    inv.add_argument("--date-to", dest="date_to", default=None)
    inv.add_argument(
        "--funstat-sensitive", action="store_true", help="opt in to FunStat group-membership and message endpoints"
    )
    inv.add_argument("--monitor", action="store_true", help="enroll this target in profile monitoring")
    inv.add_argument("--output", default=None)
    inv.set_defaults(func=cmd_investigate)

    mon = sub.add_parser("monitor", help="manage explicitly submitted monitoring targets")
    mon.add_argument("action", choices=["add", "list", "remove", "run"])
    mon.add_argument("target", nargs="?")
    mon.add_argument("--reason", default=None)
    mon.add_argument("--ttl-days", type=int, default=None)
    mon.add_argument("--operator", default=None)
    mon.add_argument("--authorized", default="")
    mon.add_argument("--reports", action="store_true")
    mon.set_defaults(func=cmd_monitor)

    de = sub.add_parser("delete", help="delete every stored record about a target")
    de.add_argument("target")
    de.add_argument("--operator", default=None)
    de.add_argument("--reports-dir", default=None)
    de.set_defaults(func=cmd_delete)

    pu = sub.add_parser("purge", help="apply retention TTLs")
    pu.set_defaults(func=cmd_purge)

    dbp = sub.add_parser("db", help="database migrations")
    dbp.add_argument("action", choices=["upgrade", "current"])
    dbp.set_defaults(func=cmd_db)

    pl = sub.add_parser("plugins", help="list registered plugins")
    pl.set_defaults(func=cmd_plugins)

    he = sub.add_parser("health", help="integration configuration and health")
    he.add_argument("--live", action="store_true", help="probe FunStat spec and GitHub rate limit")
    he.set_defaults(func=cmd_health)

    dm = sub.add_parser("demo-report", help="render a dashboard from synthetic demo data")
    dm.add_argument("--output", default="reports/demo")
    dm.set_defaults(func=cmd_demo)

    au = sub.add_parser("audit", help="show the audit log")
    au.add_argument("--limit", type=int, default=100)
    au.set_defaults(func=cmd_audit)

    from teleint.discovery.cli import add_discovery_parser

    add_discovery_parser(sub, cmd_discovery)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.log_level, json_format=not args.text_logs)
    settings = Settings.from_env()
    try:
        return args.func(args, settings)
    except ValidationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
