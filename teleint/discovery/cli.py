"""``teleint discovery`` sub-commands."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from teleint.core.config import Settings


def add_discovery_parser(sub, handler) -> None:
    p = sub.add_parser("discovery", help="autonomous tool and API discovery")
    p.add_argument("action", choices=["run", "report", "list", "review", "generate"])
    p.add_argument("key", nargs="?", help="resource key for review/generate")
    p.add_argument("--max-github-queries", type=int, default=None)
    p.add_argument("--github-pages", type=int, default=1)
    p.add_argument("--per-page", type=int, default=50)
    p.add_argument("--max-web-queries", type=int, default=None)
    p.add_argument("--readmes", type=int, default=15)
    p.add_argument("--no-docs", action="store_true")
    p.add_argument("--output", default="reports/discovery")
    p.add_argument("--approve", action="store_true")
    p.add_argument("--reject", action="store_true")
    p.add_argument("--adapters-dir", default="generated_adapters")
    p.set_defaults(func=handler)


def run_discovery_command(args: argparse.Namespace, settings: Settings) -> int:
    from teleint.discovery.catalog import DiscoveryCatalog
    from teleint.discovery.engine import DiscoveryEngine, SpecFetcher, load_seeds
    from teleint.discovery.report import write_reports
    from teleint.integrations.factory import build_integrations
    from teleint.storage.database import Database

    db = Database(settings.database_url)
    db.upgrade()
    catalog = DiscoveryCatalog(db)

    if args.action == "run":

        async def go():
            integ = build_integrations(settings)
            fetcher = SpecFetcher(integ.client, call_log=integ.call_log)
            engine = DiscoveryEngine(catalog, integ.github, fetcher, integ.web_search_engines())
            try:
                return await engine.run(
                    max_github_queries=args.max_github_queries,
                    github_pages=args.github_pages,
                    per_page=args.per_page,
                    max_web_queries=args.max_web_queries,
                    analyze_docs=not args.no_docs,
                    readme_limit=args.readmes,
                )
            finally:
                await integ.aclose()

        stats = asyncio.run(go())
        md, js = write_reports(catalog, Path(args.output), stats.as_dict())
        db.audit("discovery", "discovery.run", details=stats.as_dict())
        print(json.dumps({"stats": stats.as_dict(), "markdown": str(md), "json": str(js)}, indent=2))
        return 0
    if args.action == "report":
        md, js = write_reports(catalog, Path(args.output))
        print(json.dumps({"markdown": str(md), "json": str(js)}))
        return 0
    if args.action == "list":
        from teleint.discovery.report import rows

        print(json.dumps(rows(catalog)[:100], indent=2, default=str))
        return 0
    if args.action == "review":
        if not args.key or args.approve == args.reject:
            print("usage: teleint discovery review KEY --approve|--reject")
            return 2
        status = "approved" if args.approve else "rejected"
        catalog.set_status(args.key, status)
        db.audit("reviewer", f"discovery.{status}", details={"key": args.key})
        print(json.dumps({"key": args.key, "status": status}))
        return 0
    if args.action == "generate":
        from teleint.discovery.generator import build_config, write_scaffold
        from teleint.discovery.spec_parser import parse_any
        from teleint.integrations.factory import build_integrations

        row = catalog.get(args.key or "")
        if row is None or not row.spec_url:
            print("resource not found or has no spec_url")
            return 2
        if row.integration_status in {"blocked", "rejected"}:
            print(f"refused: resource status is {row.integration_status}")
            return 2

        async def fetch() -> str:
            integ = build_integrations(settings)
            fetcher = SpecFetcher(integ.client)
            try:
                return await fetcher.text(row.spec_url)
            finally:
                await integ.aclose()

        spec = parse_any(asyncio.run(fetch()), row.spec_url)
        config = build_config(spec, row.name, load_seeds().get("blocked_terms", []), row.spec_url)
        path = write_scaffold(config, Path(args.adapters_dir))
        if row.integration_status not in {"active", "approved"}:
            catalog.set_status(row.key, "scaffold_generated")
        db.audit("discovery", "discovery.generate", details={"key": row.key, "path": str(path)})
        print(
            json.dumps(
                {
                    "scaffold": str(path),
                    "operations": len(config["operations"]),
                    "blocked_operations": config["blocked_operations"],
                    "enabled": False,
                    "reviewed": False,
                }
            )
        )
        return 0
    return 2
