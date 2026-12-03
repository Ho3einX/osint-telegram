"""Generates integration scaffolds from parsed API specs. Output is disabled until a human review flag is set."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from teleint.discovery.spec_parser import ApiSpec

AUTH_MAP = {"http_bearer": "http_bearer", "api_key_header": "api_key_header", "api_key_query": "api_key_query"}


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:48] or "api"


def build_config(spec: ApiSpec, name: str, blocked_terms: list[str], spec_url: str | None = None) -> dict[str, Any]:
    env = f"TELEINT_{slug(name).upper()}_TOKEN"
    blocked = []
    operations = []
    for op in spec.operations:
        if op.method != "GET":
            continue
        text = f"{op.path} {op.summary or ''}".lower()
        hits = [t for t in blocked_terms if t in text]
        if hits:
            blocked.append(op.operation_id)
        operations.append(
            {
                "operation_id": slug(op.operation_id),
                "method": op.method,
                "path": op.path,
                "summary": op.summary,
                "cost_hint": op.cost_hint,
                "response_schema": op.response_schema,
                "parameters": [
                    {"name": p.name, "location": p.location, "required": p.required, "type": p.type}
                    for p in op.parameters
                    if p.location in {"path", "query", "header"}
                ],
            }
        )
    return {
        "name": slug(name),
        "title": spec.title,
        "generated_at": datetime.now(tz=UTC).isoformat(),
        "generator": "teleint.discovery.generator",
        "spec_url": spec_url,
        "spec_digest": spec.digest,
        "base_url": spec.base_url,
        "auth": {
            "type": AUTH_MAP.get(spec.auth_type, "none" if spec.auth_type == "none" else spec.auth_type),
            "name": (spec.auth[0].get("name") if spec.auth and spec.auth[0].get("type") == "apiKey" else None),
            "env": env,
        },
        "rate_per_sec": 1.0,
        "enabled": False,
        "reviewed": False,
        "review_checklist": [
            "Terms of service allow automated access",
            "Only public data is returned; no phone, leak, breach or private-chat data",
            "License and pricing understood; free-tier limits recorded",
            "Blocked operations reviewed",
        ],
        "blocked_operations": sorted({slug(b) for b in blocked}),
        "operations": [o for o in operations if o["operation_id"] not in {slug(b) for b in blocked}]
        + [o for o in operations if o["operation_id"] in {slug(b) for b in blocked}],
    }


CLIENT_TEMPLATE = '''"""Generated adapter for {title}. Created by TELEINT discovery; disabled until reviewed.

Review adapter.yaml, then set ``reviewed: true`` and ``enabled: true`` to activate.
"""

from __future__ import annotations

from pathlib import Path

from teleint.discovery.generic_adapter import GeneratedAdapterConfig, OpenApiAdapter

CONFIG_PATH = Path(__file__).with_name("adapter.yaml")


def build(client, credential=None, **kwargs) -> OpenApiAdapter:
    return OpenApiAdapter(client, GeneratedAdapterConfig.load(CONFIG_PATH), credential=credential, **kwargs)
'''

TEST_TEMPLATE = '''"""Generated contract test for {name}: the adapter must refuse to run before review."""

import asyncio
from pathlib import Path

import httpx
import pytest

from teleint.discovery.generic_adapter import AdapterNotApprovedError, GeneratedAdapterConfig, OpenApiAdapter


def test_{name}_disabled_until_reviewed():
    cfg = GeneratedAdapterConfig.load(Path(__file__).with_name("adapter.yaml"))
    adapter = OpenApiAdapter(httpx.AsyncClient(), cfg)
    if cfg.enabled and cfg.reviewed:
        pytest.skip("adapter approved")
    with pytest.raises(AdapterNotApprovedError):
        asyncio.run(adapter.call(next(iter(cfg.operations))))
'''


def write_scaffold(config: dict[str, Any], out_dir: Path) -> Path:
    target = out_dir / config["name"]
    target.mkdir(parents=True, exist_ok=True)
    (target / "adapter.yaml").write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True), encoding="utf-8")
    (target / "client.py").write_text(CLIENT_TEMPLATE.format(title=config["title"]), encoding="utf-8")
    (target / f"test_{config['name']}.py").write_text(TEST_TEMPLATE.format(name=config["name"]), encoding="utf-8")
    ops = "\n".join(
        f"| `{o['operation_id']}` | {o['method']} `{o['path']}` | {o.get('cost_hint') or ''} | "
        f"{'blocked' if o['operation_id'] in config['blocked_operations'] else ''} |"
        for o in config["operations"]
    )
    (target / "README.md").write_text(
        f"# Generated adapter: {config['title']}\n\nStatus: **disabled, not reviewed**.\n\n"
        f"Spec: {config.get('spec_url') or 'n/a'}\n\nBase URL: {config.get('base_url') or 'n/a'}\n\n"
        f"Auth: `{config['auth']['type']}` via `{config['auth']['env']}`\n\n"
        "| Operation | Request | Cost hint | Review |\n|---|---|---|---|\n" + ops + "\n",
        encoding="utf-8",
    )
    return target
