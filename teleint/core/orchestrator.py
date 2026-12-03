"""Orchestrator: validation, authorization, audit, plugin execution, correlation, persistence and reporting."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from teleint import __version__
from teleint.core.config import Settings
from teleint.core.context import RunContext
from teleint.core.engine import Engine
from teleint.core.events import INVESTIGATION_FINISHED, INVESTIGATION_STARTED, EventBus
from teleint.core.models import Finding, InvestigationRequest
from teleint.core.registry import PluginRegistry, builtin_registry
from teleint.integrations.factory import Integrations, build_integrations
from teleint.intelligence.correlation import CorrelationEngine
from teleint.security.redaction import global_redactor
from teleint.security.validation import parse_modules, require_authorization, validate_target
from teleint.storage.cache import build_cache
from teleint.storage.database import Database
from teleint.utils.logging import get_logger

log = get_logger("orchestrator")

SCOPE_NOTICE = (
    "Public data only. No phone-number lookups, leaked or breach data, private chats or access-control bypass. "
    "Cross-platform matches are never treated as proof of identity."
)


@dataclass
class InvestigationOutcome:
    report: dict[str, Any]
    html_path: Path | None
    json_path: Path | None
    investigation_id: str


class Orchestrator:
    def __init__(
        self,
        settings: Settings | None = None,
        registry: PluginRegistry | None = None,
        database: Database | None = None,
        integrations: Integrations | None = None,
    ) -> None:
        self.settings = settings or Settings.from_env()
        self.registry = registry or builtin_registry()
        self.db = database
        self._integrations = integrations
        self.events = EventBus()

    def default_modules(self) -> list[str]:
        return self.registry.names(include_optional=False)

    async def investigate(self, request: InvestigationRequest, write_files: bool = True) -> InvestigationOutcome:
        require_authorization(request.authorized)
        target = validate_target(request.target)
        request = request.model_copy(update={"target": target.value})
        modules = parse_modules(request.modules or None, self.registry.names())
        if not request.modules:
            modules = self.default_modules()
        request = request.model_copy(update={"modules": modules})
        self.settings.secrets.emit_github_masks()

        db = self.db
        if db is None:
            db = Database(self.settings.database_url)
            db.upgrade()
            self.db = db
        inv_id = db.start_investigation(request, target.kind.value, self.settings.retention_days)
        db.audit(
            request.operator,
            "investigation.start",
            target.value,
            inv_id,
            {
                "authorization_acknowledged": True,
                "modules": modules,
                "depth": request.depth.value,
                "funstat_sensitive": request.funstat_sensitive,
                "monitor": request.monitor,
                "channels": request.channels,
                "keywords_count": len(request.keywords),
                "github_run": os.environ.get("GITHUB_RUN_ID"),
            },
        )
        integrations = self._integrations or build_integrations(
            self.settings, cache=build_cache(self.settings.cache_backend, db, self.settings.redis_url)
        )
        if request.funstat_sensitive and not self.settings.funstat_sensitive:
            integrations.funstat.sensitive = True
        ctx = RunContext(
            request=request,
            target=target,
            settings=self.settings,
            integrations=integrations,
            events=self.events,
            db=db,
            investigation_id=inv_id,
        )
        started = datetime.now(tz=UTC)
        await self.events.emit(INVESTIGATION_STARTED, id=inv_id, target=target.value)
        engine = Engine(max_parallel_modules=6, module_timeout=self.settings.module_timeout)
        plugins = [self.registry.get(name)() for name in modules]
        try:
            results = await engine.run(plugins, ctx)
            health = await integrations.health()
        finally:
            if self._integrations is None:
                await integrations.aclose()
        finished = datetime.now(tz=UTC)
        findings: list[Finding] = [f for r in results for f in r.findings]
        identity = ctx.shared.get("identity") or {"username": target.username, "id": target.numeric_id}
        correlated = CorrelationEngine(target.value, identity).run(findings, started, finished)
        report = self._assemble(
            request,
            target,
            inv_id,
            started,
            finished,
            identity,
            correlated,
            results,
            health,
            ctx,
            engine.resources,
            integrations,
        )
        summary = {
            "findings": len(correlated["findings"]),
            "status_counts": correlated["status_counts"],
            "modules_failed": [r.module for r in results if not r.ok and r.error],
        }
        db.finish_investigation(inv_id, correlated["findings"], summary)
        db.audit(request.operator, "investigation.finish", target.value, inv_id, summary)
        report["audit"] = [
            {"at": a.at.isoformat(), "actor": a.actor, "action": a.action, "target": a.target, "details": a.details}
            for a in reversed(db.audit_entries(limit=50))
            if a.investigation_id == inv_id
        ]
        report = global_redactor().redact_obj(report)
        await self.events.emit(INVESTIGATION_FINISHED, id=inv_id, findings=len(findings))
        html_path = json_path = None
        if write_files:
            html_path, json_path = write_report(report, Path(self.settings.output_dir))
        return InvestigationOutcome(report=report, html_path=html_path, json_path=json_path, investigation_id=inv_id)

    def _assemble(
        self,
        request,
        target,
        inv_id,
        started,
        finished,
        identity,
        correlated,
        results,
        health,
        ctx,
        resources,
        integrations,
    ) -> dict[str, Any]:
        return {
            "meta": {
                "tool": "TELEINT",
                "version": __version__,
                "investigation_id": inv_id,
                "target": target.value,
                "target_kind": target.kind.value,
                "depth": request.depth.value,
                "modules": request.modules,
                "operator": request.operator,
                "started_at": started.isoformat(),
                "finished_at": finished.isoformat(),
                "duration_seconds": round((finished - started).total_seconds(), 2),
                "generated_at": datetime.now(tz=UTC).isoformat(),
                "synthetic": False,
                "scope_notice": SCOPE_NOTICE,
                "funstat_sensitive": request.funstat_sensitive,
                "retention_days": self.settings.retention_days,
            },
            "identity": {k: v for k, v in identity.items() if not k.startswith("_")},
            "findings": [f.to_public_dict() for f in correlated["findings"]],
            "entities": correlated["entities"],
            "correlations": correlated["correlations"],
            "contradictions": correlated["contradictions"],
            "timeline": correlated["timeline"],
            "gaps": correlated["gaps"],
            "sources": correlated["sources"],
            "status_counts": correlated["status_counts"],
            "confidence_histogram": correlated["confidence_histogram"],
            "modules": [
                {
                    "module": r.module,
                    "version": r.version,
                    "ok": r.ok,
                    "error": r.error,
                    "skipped_reason": r.skipped_reason,
                    "duration_ms": r.duration_ms,
                    "findings": len(r.findings),
                    "calls": len(r.calls),
                }
                for r in results
            ],
            "calls": [c.model_dump(mode="json") for c in integrations.call_log.calls],
            "health": health,
            "funstat_usage": {
                "spent": round(integrations.funstat.usage.spent, 3),
                "balance": integrations.funstat.usage.balance,
                "requests": integrations.funstat.usage.requests,
            },
            "logs": [entry.model_dump(mode="json") for entry in ctx.logs],
            "resources": resources,
        }


def write_report(report: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    from teleint.reporting.html_generator import render_html

    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"teleint-{report['meta']['target']}-{report['meta']['investigation_id'][:8]}"
    html_path = output_dir / f"{stem}.html"
    json_path = output_dir / f"{stem}.json"
    html_path.write_text(render_html(report), encoding="utf-8")
    json_path.write_text(json.dumps(report, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    return html_path, json_path
