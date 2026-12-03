"""Generic OpenAPI-driven adapter used by generated integrations.

A generated integration is configuration (``adapter.yaml``) describing operations parsed from a spec. This class
performs the calls with TELEINT's HTTP layer (retry, backoff, rate limit, cache), validates required parameters
and normalizes responses. It refuses to run unless the configuration is both ``enabled`` and ``reviewed``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import yaml

from teleint.integrations.http import HttpService, NotConfiguredError


class AdapterNotApprovedError(PermissionError):
    pass


class GeneratedAdapterConfig:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.name: str = data["name"]
        self.base_url: str = data.get("base_url") or ""
        self.auth: dict[str, Any] = data.get("auth") or {"type": "none"}
        self.operations: dict[str, dict[str, Any]] = {op["operation_id"]: op for op in data.get("operations", [])}
        self.enabled: bool = bool(data.get("enabled"))
        self.reviewed: bool = bool(data.get("reviewed"))
        self.rate_per_sec: float = float(data.get("rate_per_sec", 1.0))
        self.blocked_operations: set[str] = set(data.get("blocked_operations") or [])

    @classmethod
    def load(cls, path: Path) -> GeneratedAdapterConfig:
        return cls(yaml.safe_load(path.read_text(encoding="utf-8")))


class OpenApiAdapter(HttpService):
    def __init__(
        self, client: Any, config: GeneratedAdapterConfig, credential: str | None = None, **kwargs: Any
    ) -> None:
        super().__init__(client, base_url=config.base_url, **kwargs)
        self.config = config
        self.name = f"generated:{config.name}"
        self.credential = credential

    def ensure_approved(self) -> None:
        if not (self.config.enabled and self.config.reviewed):
            raise AdapterNotApprovedError(
                f"Adapter {self.config.name} is disabled until a human sets reviewed: true and enabled: true"
            )

    def _auth(self, headers: dict[str, str], params: dict[str, Any]) -> None:
        kind = self.config.auth.get("type", "none")
        if kind == "none":
            return
        if not self.credential:
            raise NotConfiguredError(f"{self.config.name} requires {self.config.auth.get('env', 'a credential')}")
        if kind == "http_bearer":
            headers["Authorization"] = f"Bearer {self.credential}"
        elif kind == "api_key_header":
            headers[self.config.auth.get("name") or "X-API-Key"] = self.credential
        elif kind == "api_key_query":
            params[self.config.auth.get("name") or "api_key"] = self.credential
        else:
            raise NotConfiguredError(f"unsupported auth type {kind}")

    async def call(self, operation_id: str, **arguments: Any) -> Any:
        self.ensure_approved()
        if operation_id in self.config.blocked_operations:
            raise AdapterNotApprovedError(f"operation {operation_id} is blocked by review")
        op = self.config.operations.get(operation_id)
        if op is None:
            raise KeyError(f"unknown operation {operation_id}")
        path = op["path"]
        params: dict[str, Any] = {}
        headers: dict[str, str] = {}
        for p in op.get("parameters", []):
            name = p["name"]
            if name not in arguments:
                if p.get("required"):
                    raise ValueError(f"{operation_id}: missing required parameter '{name}'")
                continue
            value = arguments[name]
            if p["location"] == "path":
                path = path.replace("{" + name + "}", quote(str(value), safe=""))
            elif p["location"] == "query":
                params[name] = value
            elif p["location"] == "header":
                headers[name] = str(value)
        unknown = set(arguments) - {p["name"] for p in op.get("parameters", [])}
        if unknown:
            raise ValueError(f"{operation_id}: unknown parameters {sorted(unknown)}")
        self._auth(headers, params)
        resp = await self.request(
            op["method"],
            path,
            params=params or None,
            headers=headers or None,
            operation=operation_id,
            use_cache=op["method"] == "GET",
        )
        return normalize_response(resp.data)


def normalize_response(data: Any) -> Any:
    """Unwrap common envelopes ({data: ...}, {result: ...}, {items: [...]}) while keeping metadata."""
    if isinstance(data, dict):
        for key in ("data", "result", "items", "results"):
            if key in data and len(data) <= 6:
                return {"items": data[key], "meta": {k: v for k, v in data.items() if k != key}}
    return {"items": data, "meta": {}}


def load_approved_adapters(directory: Path) -> list[GeneratedAdapterConfig]:
    """Load configurations only; adapters not reviewed and enabled are skipped."""
    out = []
    for path in sorted(directory.glob("*/adapter.yaml")):
        cfg = GeneratedAdapterConfig.load(path)
        if cfg.enabled and cfg.reviewed:
            out.append(cfg)
    return out
