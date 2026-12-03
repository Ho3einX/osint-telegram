import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx
import yaml

from teleint.discovery.catalog import DiscoveryCatalog
from teleint.discovery.engine import DiscoveryEngine, SpecFetcher
from teleint.discovery.generator import build_config, write_scaffold
from teleint.discovery.generic_adapter import (
    AdapterNotApprovedError,
    GeneratedAdapterConfig,
    OpenApiAdapter,
    load_approved_adapters,
)
from teleint.discovery.report import write_reports
from teleint.discovery.scoring import guardrail_flags, score_resource
from teleint.discovery.spec_parser import find_spec_urls_in_swagger_ui, parse_any
from teleint.integrations.github.client import GitHubClient

FUNSTAT_SPEC = Path("teleint/integrations/funstat/openapi.json").read_text()
SEEDS_TEXT = Path("teleint/discovery/seeds.yaml").read_text()


def test_parse_funstat_spec():
    spec = parse_any(FUNSTAT_SPEC, "https://funstatbot.info/swagger/v1/swagger.json")
    assert spec.format == "openapi3" and spec.base_url == "https://funstatbot.info"
    assert spec.auth_type == "http_bearer" and len(spec.operations) == 20
    ops = {o.path: o for o in spec.operations}
    assert ops["/api/v1/users/{id}/stats"].cost_hint == "1"
    assert ops["/api/v1/users/{id}/stats_min"].cost_hint == "free"
    assert ops["/api/v1/text/search"].parameters[0].required


def test_parse_swagger2_yaml_and_postman():
    sw = parse_any(
        yaml.safe_dump(
            {
                "swagger": "2.0",
                "info": {"title": "S"},
                "host": "api.example.com",
                "basePath": "/v1",
                "securityDefinitions": {"k": {"type": "apiKey", "in": "query", "name": "key"}},
                "paths": {
                    "/items/{id}": {
                        "get": {
                            "parameters": [{"name": "id", "in": "path", "required": True, "type": "string"}],
                            "responses": {"200": {"schema": {"$ref": "#/definitions/Item"}}},
                        }
                    }
                },
            }
        )
    )
    assert sw.base_url == "https://api.example.com/v1" and sw.auth_type == "api_key_query"
    assert sw.operations[0].response_schema == "Item"
    pm = parse_any(
        json.dumps(
            {
                "info": {"name": "P", "schema": "https://schema.getpostman.com/json/collection/v2.1.0/"},
                "item": [
                    {
                        "name": "folder",
                        "item": [
                            {
                                "name": "Get user",
                                "request": {
                                    "method": "GET",
                                    "url": {"raw": "{{baseUrl}}/users?x=1", "path": ["users"], "query": [{"key": "x"}]},
                                },
                            }
                        ],
                    }
                ],
                "variable": [{"key": "baseUrl", "value": "https://api.example.org"}],
            }
        )
    )
    assert pm.format == "postman2" and pm.base_url == "https://api.example.org" and pm.operations[0].path == "/users"


def test_non_spec_documents_raise_parse_error():
    from teleint.discovery.spec_parser import SpecParseError

    for text in ("<html><p>Machine-readable version: /bots/api.md.</p></html>", "a: b: c", "{bad json"):
        with pytest.raises(SpecParseError):
            parse_any(text)


def test_swagger_ui_spec_location():
    idx = 'var configObject = JSON.parse(\'{"urls":[{"url":"/swagger/v1/swagger.json","name":"v1"}]}\');'
    init = 'url: "https://petstore.swagger.io/v2/swagger.json"'
    urls = find_spec_urls_in_swagger_ui(
        "<html>", {"index.js": idx, "init.js": init}, "https://api.example.com/swagger/index.html"
    )
    assert urls == ["https://api.example.com/swagger/v1/swagger.json"]


def test_scoring_and_guardrails():
    now = datetime.now(tz=UTC)
    good, b = score_resource(
        {
            "name": "x/telegram-osint",
            "kind": "repository",
            "description": "Telegram channel analytics and username search api",
            "license": "MIT",
            "stars": 2000,
            "last_push": (now - timedelta(days=5)).isoformat(),
            "language": "Python",
        }
    )
    bad, _ = score_resource(
        {
            "name": "y/thing",
            "kind": "repository",
            "description": "misc",
            "license": "AGPL-3.0",
            "stars": 3,
            "archived": True,
        }
    )
    assert good > 60 > bad and set(b) == {
        "telegram_relevance",
        "feature_coverage",
        "api_availability",
        "documentation_quality",
        "free_tier",
        "reliability",
        "maintenance",
        "performance",
        "integration_complexity",
        "license_compatibility",
    }
    assert guardrail_flags({"name": "phone lookup", "endpoints": [{"path": "/leak"}]}, ["phone", "leak"]) == [
        "leak",
        "phone",
    ]


@respx.mock
async def test_discovery_engine_run_and_change_detection(db, tmp_path):
    item = {
        "full_name": "acme/telegram-osint-kit",
        "html_url": "https://github.com/acme/telegram-osint-kit",
        "description": "Telegram OSINT toolkit with username and channel analytics",
        "stargazers_count": 900,
        "pushed_at": "2026-11-30T00:00:00Z",
        "archived": False,
        "language": "Python",
        "license": {"spdx_id": "MIT"},
        "topics": ["telegram", "osint"],
    }
    blocked = {
        **item,
        "full_name": "evil/tg-phone-leak",
        "html_url": "https://github.com/evil/tg-phone-leak",
        "description": "Telegram phone number leak lookup",
    }
    respx.get(url__regex=r"https://api\.github\.com/search/repositories.*").mock(
        return_value=httpx.Response(200, json={"items": [item, blocked]})
    )
    respx.get(url__regex=r"https://api\.github\.com/repos/.*/readme").mock(return_value=httpx.Response(404))
    spec_v1 = json.loads(FUNSTAT_SPEC)
    spec_route = respx.get("https://funstatbot.info/swagger/v1/swagger.json").mock(
        return_value=httpx.Response(200, json=spec_v1)
    )
    respx.get(url__regex=r"https://(core\.telegram\.org|developers\.google\.com|docs\.searxng\.org).*").mock(
        return_value=httpx.Response(404)
    )
    client = httpx.AsyncClient()
    catalog = DiscoveryCatalog(db)
    seeds = yaml.safe_load(SEEDS_TEXT)
    seeds["github_queries"] = seeds["github_queries"][:2]
    eng = DiscoveryEngine(catalog, GitHubClient(client), SpecFetcher(client), [], seeds)
    for svc in (eng.github, eng.fetcher):
        svc.retry.attempts = 1
    stats = await eng.run(per_page=50)
    assert stats.repositories_seen == 2 and stats.specs_found >= 1 and stats.blocked >= 1
    assert catalog.get("repo:evil/tg-phone-leak").integration_status == "blocked"
    assert catalog.get("repo:acme/telegram-osint-kit").integration_status == "candidate"
    fs = catalog.get("api:funstat")
    assert fs.integration_status == "active" and len(fs.endpoints) == 20

    spec_v2 = json.loads(FUNSTAT_SPEC)
    spec_v2["paths"].pop("/api/v1/text/search")
    spec_route.mock(return_value=httpx.Response(200, json=spec_v2))
    eng2 = DiscoveryEngine(catalog, GitHubClient(httpx.AsyncClient()), SpecFetcher(httpx.AsyncClient()), [], seeds)
    await eng2.run(per_page=50)
    changes = [c for e in catalog.get("api:funstat").changes for c in e["changes"]]
    assert any("deprecated or removed endpoints: GET /api/v1/text/search" in c for c in changes)
    assert any("documentation updated" in c for c in changes)
    md, js = write_reports(catalog, tmp_path / "rep", stats.as_dict())
    text = md.read_text()
    assert "Ranked resources" in text and "Blocked by guardrails" in text and "Detected changes" in text


@respx.mock
async def test_generated_adapter_is_disabled_until_reviewed(tmp_path):
    spec = parse_any(FUNSTAT_SPEC, "https://funstatbot.info/swagger/v1/swagger.json")
    cfg = build_config(spec, "FunStat API", ["members", "gifts"], "https://funstatbot.info/swagger/v1/swagger.json")
    assert cfg["enabled"] is False and cfg["reviewed"] is False and cfg["auth"]["type"] == "http_bearer"
    assert any("members" in b for b in cfg["blocked_operations"])
    path = write_scaffold(cfg, tmp_path)
    assert (path / "adapter.yaml").exists() and (path / "client.py").exists() and (path / "README.md").exists()
    assert load_approved_adapters(tmp_path) == []
    conf = GeneratedAdapterConfig.load(path / "adapter.yaml")
    op = next(o for o in conf.operations.values() if o["path"] == "/api/v1/users/{id}/stats_min")
    adapter = OpenApiAdapter(httpx.AsyncClient(), conf, credential="tok-gen-1")
    with pytest.raises(AdapterNotApprovedError):
        await adapter.call(op["operation_id"], id=1)

    data = yaml.safe_load((path / "adapter.yaml").read_text())
    data.update(enabled=True, reviewed=True)
    (path / "adapter.yaml").write_text(yaml.safe_dump(data))
    assert len(load_approved_adapters(tmp_path)) == 1
    route = respx.get("https://funstatbot.info/api/v1/users/1/stats_min").mock(
        return_value=httpx.Response(200, json={"success": True, "tech": {}, "data": {"id": 1}})
    )
    adapter = OpenApiAdapter(
        httpx.AsyncClient(), GeneratedAdapterConfig.load(path / "adapter.yaml"), credential="tok-gen-1"
    )
    result = await adapter.call(op["operation_id"], id=1)
    assert result["items"] == {"id": 1} and route.calls.last.request.headers["authorization"] == "Bearer tok-gen-1"
    with pytest.raises(ValueError):
        await adapter.call(op["operation_id"])
    blocked_id = data["blocked_operations"][0]
    with pytest.raises(AdapterNotApprovedError):
        await adapter.call(blocked_id, id=1)
