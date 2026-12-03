"""Plugin contract and registry.

A plugin is a subclass of :class:`BasePlugin` with a :class:`PluginMeta`. Third-party plugins register through
the ``teleint.plugins`` entry-point group, so the core engine never needs to be modified to add a source.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import BaseModel, Field

from teleint.core.models import Depth, Finding

if TYPE_CHECKING:
    from teleint.core.context import RunContext

ENTRY_POINT_GROUP = "teleint.plugins"

FINDING_OUTPUT_SCHEMA: dict[str, Any] = Finding.model_json_schema()

_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


class PluginConfigError(ValueError):
    pass


class PluginMeta(BaseModel):
    name: str
    version: str
    description: str
    dependencies: list[str] = Field(default_factory=list)
    config_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    investigation_types: list[str] = Field(default_factory=lambda: ["username", "numeric_id"])
    output_schema: dict[str, Any] = Field(default_factory=lambda: FINDING_OUTPUT_SCHEMA)
    min_depth: Depth = Depth.QUICK
    default_enabled: bool = True
    stage: int = 1
    requires: list[str] = Field(default_factory=list)


def validate_config(schema: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """Validate a flat JSON-Schema subset (type, required, enum, minimum, maximum, default)."""
    props: dict[str, Any] = schema.get("properties", {})
    out = dict(config)
    for name, spec in props.items():
        if name not in out and "default" in spec:
            out[name] = spec["default"]
    for name in schema.get("required", []):
        if name not in out:
            raise PluginConfigError(f"missing required config '{name}'")
    for name, value in out.items():
        spec = props.get(name)
        if spec is None:
            if schema.get("additionalProperties", True) is False:
                raise PluginConfigError(f"unknown config '{name}'")
            continue
        expected = spec.get("type")
        if expected:
            wrong_type = not isinstance(value, _JSON_TYPES[expected])
            bool_as_number = expected in {"integer", "number"} and isinstance(value, bool)
            if wrong_type or bool_as_number:
                raise PluginConfigError(f"config '{name}' must be {expected}")
        if "enum" in spec and value not in spec["enum"]:
            raise PluginConfigError(f"config '{name}' must be one of {spec['enum']}")
        if "minimum" in spec and value < spec["minimum"]:
            raise PluginConfigError(f"config '{name}' must be >= {spec['minimum']}")
        if "maximum" in spec and value > spec["maximum"]:
            raise PluginConfigError(f"config '{name}' must be <= {spec['maximum']}")
    return out


class BasePlugin(ABC):
    meta: ClassVar[PluginMeta]

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = validate_config(self.meta.config_schema, config or {})

    @classmethod
    def missing_dependencies(cls) -> list[str]:
        return [dep for dep in cls.meta.dependencies if importlib.util.find_spec(dep) is None]

    def supports(self, target_kind: str) -> bool:
        return target_kind in self.meta.investigation_types

    @abstractmethod
    async def run(self, ctx: RunContext) -> list[Finding]:
        """Collect findings for ``ctx.target``. Must only touch public sources."""


class PluginRegistry:
    def __init__(self) -> None:
        self._plugins: dict[str, type[BasePlugin]] = {}
        self.load_errors: dict[str, str] = {}

    def register(self, plugin: type[BasePlugin]) -> type[BasePlugin]:
        meta = getattr(plugin, "meta", None)
        if not isinstance(meta, PluginMeta):
            raise TypeError(f"{plugin!r} has no PluginMeta")
        if not issubclass(plugin, BasePlugin):
            raise TypeError(f"{plugin!r} must subclass BasePlugin")
        self._plugins[meta.name] = plugin
        return plugin

    def unregister(self, name: str) -> None:
        self._plugins.pop(name, None)

    def get(self, name: str) -> type[BasePlugin]:
        return self._plugins[name]

    def names(self, include_optional: bool = True) -> list[str]:
        return [n for n, p in self._plugins.items() if include_optional or p.meta.default_enabled]

    def all(self) -> list[type[BasePlugin]]:
        return list(self._plugins.values())

    def load_entry_points(self) -> int:
        count = 0
        for ep in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP):
            try:
                plugin = ep.load()
                self.register(plugin)
                count += 1
            except Exception as exc:
                self.load_errors[ep.name] = f"{type(exc).__name__}: {exc}"
        return count

    def describe(self) -> list[dict[str, Any]]:
        out = []
        for plugin in self._plugins.values():
            m = plugin.meta
            out.append(
                {
                    "name": m.name,
                    "version": m.version,
                    "description": m.description,
                    "dependencies": m.dependencies,
                    "missing_dependencies": plugin.missing_dependencies(),
                    "investigation_types": m.investigation_types,
                    "min_depth": m.min_depth.value,
                    "stage": m.stage,
                    "default_enabled": m.default_enabled,
                    "config_schema": m.config_schema,
                }
            )
        return out


def builtin_registry(load_entry_points: bool = True) -> PluginRegistry:
    from teleint.modules import BUILTIN_PLUGINS

    registry = PluginRegistry()
    for plugin in BUILTIN_PLUGINS:
        registry.register(plugin)
    if load_entry_points:
        registry.load_entry_points()
    return registry
