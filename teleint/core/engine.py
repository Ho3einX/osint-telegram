"""Execution engine: runs plugins by stage, concurrently, with timeouts and failure isolation."""

from __future__ import annotations

import asyncio
import resource
import time
from collections import defaultdict
from typing import Any

from teleint.core.events import MODULE_FINISHED, MODULE_STARTED
from teleint.core.models import ModuleResult
from teleint.core.registry import BasePlugin
from teleint.integrations.http import current_module
from teleint.security.redaction import redact
from teleint.utils.logging import get_logger

log = get_logger("engine")


class Engine:
    def __init__(self, max_parallel_modules: int = 6, module_timeout: float = 180.0) -> None:
        self.max_parallel_modules = max_parallel_modules
        self.module_timeout = module_timeout
        self.resources: dict[str, Any] = {}

    async def _run_one(self, plugin: BasePlugin, ctx, sem: asyncio.Semaphore) -> ModuleResult:
        name = plugin.meta.name
        result = ModuleResult(module=name, version=plugin.meta.version)
        missing = plugin.missing_dependencies()
        if missing:
            result.ok = False
            result.skipped_reason = f"missing dependencies: {', '.join(missing)}"
            ctx.log(result.skipped_reason, "WARNING", name)
            return result
        if not plugin.supports(ctx.target.kind.value):
            result.skipped_reason = f"does not support target type {ctx.target.kind.value}"
            ctx.log(result.skipped_reason, "INFO", name)
            return result
        async with sem:
            token = current_module.set(name)
            started = time.perf_counter()
            await ctx.events.emit(MODULE_STARTED, module=name)
            ctx.log("module started", "INFO", name)
            try:
                async with asyncio.timeout(self.module_timeout):
                    findings = await plugin.run(ctx)
                for f in findings:
                    if not f.module:
                        f.module = name
                result.findings = findings
            except TimeoutError:
                result.ok = False
                result.error = f"timed out after {self.module_timeout:.0f}s"
            except Exception as exc:
                result.ok = False
                result.error = redact(f"{type(exc).__name__}: {exc}")
                log.exception("module failed", extra={"plugin": name})
            finally:
                current_module.reset(token)
            result.duration_ms = round((time.perf_counter() - started) * 1000, 1)
            ctx.log(
                f"module finished: {len(result.findings)} findings"
                + (f", error: {result.error}" if result.error else ""),
                "ERROR" if result.error else "INFO",
                name,
            )
            await ctx.events.emit(MODULE_FINISHED, module=name, ok=result.ok, findings=len(result.findings))
        return result

    async def run(self, plugins: list[BasePlugin], ctx) -> list[ModuleResult]:
        started = time.perf_counter()
        cpu_before = resource.getrusage(resource.RUSAGE_SELF)
        stages: dict[int, list[BasePlugin]] = defaultdict(list)
        for plugin in plugins:
            stages[plugin.meta.stage].append(plugin)
        sem = asyncio.Semaphore(self.max_parallel_modules)
        results: list[ModuleResult] = []
        for stage in sorted(stages):
            results += await asyncio.gather(*(self._run_one(p, ctx, sem) for p in stages[stage]))
        by_module = ctx.integrations.call_log.by_module
        for r in results:
            r.calls = list(by_module.get(r.module, []))
        cpu_after = resource.getrusage(resource.RUSAGE_SELF)
        self.resources = {
            "wall_seconds": round(time.perf_counter() - started, 3),
            "cpu_user_seconds": round(cpu_after.ru_utime - cpu_before.ru_utime, 3),
            "cpu_system_seconds": round(cpu_after.ru_stime - cpu_before.ru_stime, 3),
            "max_rss_mb": round(cpu_after.ru_maxrss / 1024, 1),
            "http_calls": len(ctx.integrations.call_log.calls),
            "cached_calls": sum(1 for c in ctx.integrations.call_log.calls if c.cached),
        }
        return results
