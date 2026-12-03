import json
import re

import httpx
import pytest
import respx

from teleint.core.models import Depth, InvestigationRequest
from teleint.core.orchestrator import Orchestrator
from teleint.integrations.factory import build_integrations
from teleint.security.validation import ValidationError
from tests.conftest import make_settings
from tests.fixtures.pages import CHANNEL_PAGE, MISSING_PAGE, USER_PAGE, channel_preview, post

FAKE_ID = "100000000001"


def mock_public_web():
    respx.get("https://t.me/fixture_user").mock(return_value=httpx.Response(200, text=USER_PAGE))
    respx.get("https://t.me/fixture_channel").mock(return_value=httpx.Response(200, text=CHANNEL_PAGE))
    respx.get(url__regex=r"https://t\.me/s/fixture_channel.*").mock(
        return_value=httpx.Response(
            200,
            text=channel_preview(
                "fixture_channel",
                [
                    post(
                        "fixture_channel",
                        5,
                        "hello @fixture_user #tag https://x.example.com/p",
                        "2026-11-20T10:00:00+00:00",
                    ),
                    post("fixture_channel", 6, "unrelated post", "2026-11-21T10:00:00+00:00"),
                ],
            ),
        )
    )
    respx.get(url__regex=r"https://t\.me/[a-z_0-9]+$").mock(return_value=httpx.Response(200, text=MISSING_PAGE))
    respx.get("https://api.github.com/users/fixture_user").mock(
        return_value=httpx.Response(
            200,
            json={
                "login": "fixture_user",
                "id": 1,
                "html_url": "https://github.com/fixture_user",
                "bio": "t.me/fixture_user",
                "created_at": "2020-01-01T00:00:00Z",
            },
        )
    )
    respx.get(url__regex=r"https://api\.github\.com/search/issues.*").mock(
        return_value=httpx.Response(200, json={"items": []})
    )
    respx.get(url__regex=r"https://raw\.githubusercontent\.com/.*").mock(
        return_value=httpx.Response(200, json={"GitHub": {"url": "https://github.com/{}", "errorType": "status_code"}})
    )
    respx.get("https://github.com/fixture_user").mock(return_value=httpx.Response(200))


def orchestrator(tmp_path, env=None):
    settings = make_settings(tmp_path, env)
    integ = build_integrations(settings, client=httpx.AsyncClient())
    for svc in integ.http_services():
        svc.retry.base_delay = 0.01
    return Orchestrator(settings, integrations=integ), integ


async def test_requires_authorization(tmp_path):
    orch, _ = orchestrator(tmp_path)
    with pytest.raises(ValidationError):
        await orch.investigate(InvestigationRequest(target="fixture_user", authorized=False))
    with pytest.raises(ValidationError):
        await orch.investigate(InvestigationRequest(target="+15550100000", authorized=True))


@respx.mock
async def test_username_investigation_end_to_end(tmp_path):
    mock_public_web()
    orch, integ = orchestrator(tmp_path, {"TELEINT_FUNSTAT_TOKEN": "fs-secret-token-xyz"})
    respx.get(url__regex=r"https://funstatbot\.info/api/v1/.*").mock(return_value=httpx.Response(401))
    out = await orch.investigate(
        InvestigationRequest(
            target="@fixture_user",
            authorized=True,
            operator="tester",
            depth=Depth.STANDARD,
            channels=["fixture_channel"],
        )
    )
    await integ.aclose()
    r = out.report
    by_field = {}
    for f in r["findings"]:
        by_field.setdefault((f["module"], f["field"]), []).append(f)
    assert by_field[("telegram_user", "display_name")][0]["status"] == "Confirmed"
    assert by_field[("telegram_user", "bio")][0]["value"].startswith("Synthetic bio")
    posts = by_field[("public_messages", "post")]
    assert len(posts) == 1 and posts[0]["value"]["mentions"] == ["fixture_user"]
    gh = by_field[("digital_footprint", "github_account")][0]
    assert gh["status"] == "Probable"
    cross = by_field[("username_intel", "cross_platform_username")][0]
    assert cross["status"] in {"Unverified", "Probable"} and cross["status"] != "Confirmed"
    assert any(f["source"] == "funstat" and f["status"] == "Unavailable" for f in r["findings"])
    text = out.html_path.read_text()
    assert "fs-secret-token-xyz" not in text and "fs-secret-token-xyz" not in out.json_path.read_text()
    assert len(re.findall(r"<script", text)) == 2 and "src=" not in re.findall(r"<script[^>]*>", text)[1]
    assert r["audit"][0]["action"] == "investigation.start" and r["audit"][0]["details"]["authorization_acknowledged"]
    assert orch.db.investigations("fixture_user")[0].status == "done"


@respx.mock
async def test_numeric_id_without_credentials_is_unavailable_not_fabricated(tmp_path):
    respx.get(url__regex=r"https://api\.github\.com/search/issues.*").mock(
        return_value=httpx.Response(200, json={"items": []})
    )
    orch, integ = orchestrator(tmp_path)
    out = await orch.investigate(InvestigationRequest(target=FAKE_ID, authorized=True, depth=Depth.DEEP))
    await integ.aclose()
    findings = out.report["findings"]
    confirmed = [f for f in findings if f["status"] == "Confirmed" and not f["absent"]]
    assert [f["field"] for f in confirmed] == ["numeric_id"]
    notes = " ".join(f["notes"] or "" for f in findings)
    for source in ("funstat", "telegram_mtproto", "google_cse"):
        rows = [f for f in findings if f["source"] == source]
        assert rows and all(f["status"] == "Unavailable" and f["value"] is None for f in rows), source
    assert notes.count("Unavailable \u2013 no credentials") >= 4
    assert out.report["identity"]["display_name"] is None


@respx.mock
async def test_profile_monitor_detects_new_change(tmp_path):
    respx.get(url__regex=r"https://cdn\.example\.org/.*").mock(return_value=httpx.Response(200, content=b"img"))
    route = respx.get("https://t.me/fixture_user").mock(return_value=httpx.Response(200, text=USER_PAGE))
    settings = make_settings(tmp_path)
    orch = Orchestrator(settings)
    orch.db = None
    req = InvestigationRequest(
        target="fixture_user",
        authorized=True,
        modules=["telegram_user", "profile_monitor"],
        depth=Depth.QUICK,
        monitor=True,
    )
    first = await orch.investigate(req, write_files=False)
    assert any(f["field"] == "baseline" for f in first.report["findings"])
    route.mock(return_value=httpx.Response(200, text=USER_PAGE.replace("Fixture Person", "Renamed Person")))
    orch2 = Orchestrator(settings, database=orch.db)
    second = await orch2.investigate(req.model_copy(update={"monitor": False}), write_files=False)
    change = [f for f in second.report["findings"] if f["field"] == "changed.display_name"][0]
    assert change["value"]["before"] == "Fixture Person" and change["value"]["after"] == "Renamed Person"
    assert change["status_label"] == "Observed (TELEINT snapshot)"
    assert json.dumps(second.report).count("Renamed Person") >= 1
