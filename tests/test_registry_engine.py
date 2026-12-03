import asyncio

import pytest

from teleint.core.context import RunContext
from teleint.core.engine import Engine
from teleint.core.events import EventBus
from teleint.core.models import Category, Depth, InvestigationRequest, Status
from teleint.core.registry import BasePlugin, PluginConfigError, PluginMeta, PluginRegistry, builtin_registry
from teleint.modules._common import finding
from teleint.plugins.example_plugin import ExampleKeywordPlugin
from teleint.security.validation import validate_target


def test_builtin_registry_and_entry_point():
    reg = builtin_registry()
    names = reg.names()
    assert names[:6] == [
        "telegram_user",
        "username_intel",
        "public_groups",
        "public_messages",
        "profile_monitor",
        "digital_footprint",
    ]
    assert "example_keywords" in names and "example_keywords" not in reg.names(include_optional=False)
    desc = {d["name"]: d for d in reg.describe()}
    assert desc["telegram_user"]["stage"] == 0 and desc["example_keywords"]["config_schema"]


def test_plugin_config_validation():
    assert ExampleKeywordPlugin().config == {"case_sensitive": False}
    with pytest.raises(PluginConfigError):
        ExampleKeywordPlugin({"case_sensitive": "yes"})
    with pytest.raises(PluginConfigError):
        ExampleKeywordPlugin({"unknown": 1})


class Ok(BasePlugin):
    meta = PluginMeta(name="ok", version="1", description="d")

    async def run(self, ctx):
        ctx.shared["seen"] = True
        return [finding("ok", Category.PROFILE, "f", 1, "teleint", Status.CONFIRMED)]


class Boom(BasePlugin):
    meta = PluginMeta(name="boom", version="1", description="d")

    async def run(self, ctx):
        raise RuntimeError("explode with token=abcdefsecret")


class Slow(BasePlugin):
    meta = PluginMeta(name="slow", version="1", description="d")

    async def run(self, ctx):
        await asyncio.sleep(5)
        return []


class Missing(BasePlugin):
    meta = PluginMeta(name="missing", version="1", description="d", dependencies=["module_that_does_not_exist_x"])

    async def run(self, ctx):
        return []


async def test_engine_isolates_failures(settings, integrations):
    req = InvestigationRequest(target="fixture_user", authorized=True, depth=Depth.QUICK)
    ctx = RunContext(
        request=req,
        target=validate_target("fixture_user"),
        settings=settings,
        integrations=integrations,
        events=EventBus(),
    )
    results = {r.module: r for r in await Engine(module_timeout=0.2).run([Ok(), Boom(), Slow(), Missing()], ctx)}
    assert results["ok"].ok and len(results["ok"].findings) == 1 and results["ok"].findings[0].module == "ok"
    assert not results["boom"].ok and "abcdefsecret" not in results["boom"].error
    assert "timed out" in results["slow"].error
    assert "missing dependencies" in results["missing"].skipped_reason


def test_registry_rejects_non_plugins():
    reg = PluginRegistry()
    with pytest.raises(TypeError):
        reg.register(object)
