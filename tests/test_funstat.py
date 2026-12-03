import httpx
import pytest
import respx

from teleint.integrations.funstat.client import (
    DEFAULT_OPERATIONS,
    EXCLUDED_OPERATIONS,
    SENSITIVE_OPERATIONS,
    BudgetExceededError,
    FunStatClient,
    SensitiveOperationError,
    documented_paths,
)
from teleint.integrations.http import ApiError, NotConfiguredError
from teleint.utils.retry import RetryableError, RetryPolicy

BASE = "https://funstatbot.info"


def tech(cost=0.1, balance=10.0):
    return {"request_cost": cost, "current_ballance": balance, "request_duration": "00:00:00.1"}


def client(**kw):
    return FunStatClient(
        httpx.AsyncClient(),
        base_url=BASE,
        token="tkn-test-123",
        retry=RetryPolicy(attempts=3, base_delay=0.01, retry_on=(RetryableError, httpx.TransportError)),
        **kw,
    )


def test_only_documented_paths_are_used():
    paths = documented_paths()
    for p in [*DEFAULT_OPERATIONS.values(), *SENSITIVE_OPERATIONS.values(), *EXCLUDED_OPERATIONS]:
        assert p in paths, p
    assert not set(EXCLUDED_OPERATIONS) & (set(DEFAULT_OPERATIONS.values()) | set(SENSITIVE_OPERATIONS.values()))


@respx.mock
async def test_resolve_username_normalizes_and_tracks_cost():
    route = respx.get(f"{BASE}/api/v1/users/resolve_username").mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "tech": tech(0.1, 9.9),
                "data": [
                    {
                        "id": 100000000001,
                        "username": "fixture_user",
                        "first_name": "Fix",
                        "last_name": "Ture",
                        "is_active": True,
                        "is_bot": False,
                        "has_premium": None,
                    }
                ],
            },
        )
    )
    c = client()
    users = await c.resolve_username(["@fixture_user"])
    assert users[0]["display_name"] == "Fix Ture" and users[0]["id"] == 100000000001
    req = route.calls.last.request
    assert req.headers["authorization"] == "Bearer tkn-test-123"
    assert req.url.params.get_list("name") == ["fixture_user"]
    assert c.usage.spent == pytest.approx(0.1) and c.usage.balance == pytest.approx(9.9)


@respx.mock
async def test_stats_drops_birth_fields():
    respx.get(f"{BASE}/api/v1/users/5/stats").mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "tech": tech(1),
                "data": {
                    "id": 5,
                    "birth_day": 1,
                    "birth_month": 2,
                    "birth_year": 2000,
                    "total_msg_count": 3,
                    "favorite_chat": {"id": 9, "title": "t", "isPrivate": False},
                },
            },
        )
    )
    stats = await client().stats(5)
    assert "birth_day" not in stats and "birth_year" not in stats and stats["total_msg_count"] == 3
    assert stats["favorite_chat"]["title"] == "t"


@respx.mock
async def test_401_not_retried_and_5xx_retried():
    r401 = respx.get(f"{BASE}/api/v1/users/7/stats_min").mock(return_value=httpx.Response(401))
    with pytest.raises(ApiError) as err:
        await client().stats_min(7)
    assert err.value.status == 401 and r401.call_count == 1
    r500 = respx.get(f"{BASE}/api/v1/users/8/stats_min").mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(200, json={"success": True, "tech": tech(0), "data": {"id": 8}}),
        ]
    )
    assert (await client().stats_min(8))["id"] == 8
    assert r500.call_count == 2


@respx.mock
async def test_cache_avoids_second_request():
    route = respx.get(f"{BASE}/api/v1/users/9/messages_count").mock(
        return_value=httpx.Response(200, json={"success": True, "tech": tech(0), "data": 42})
    )
    c = client()
    assert await c.messages_count(9) == 42
    assert await c.messages_count(9) == 42
    assert route.call_count == 1 and c.health.cached == 1


async def test_not_configured_and_sensitive_gate_and_budget():
    c = FunStatClient(httpx.AsyncClient(), base_url=BASE, token=None)
    with pytest.raises(NotConfiguredError):
        await c.stats_min(1)
    with pytest.raises(SensitiveOperationError):
        await client().user_groups(1)
    with pytest.raises(BudgetExceededError):
        await client(max_cost=2).names(1)


@respx.mock
async def test_sensitive_messages_drop_private_groups():
    respx.get(f"{BASE}/api/v1/users/3/messages").mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "tech": tech(10),
                "paging": {"total": 2},
                "data": [
                    {
                        "date": "2026-01-01T00:00:00Z",
                        "messageId": 1,
                        "text": "public hello",
                        "group": {"id": 11, "title": "Pub", "isPrivate": False, "username": "pub_group"},
                    },
                    {
                        "date": "2026-01-02T00:00:00Z",
                        "messageId": 2,
                        "text": "private text",
                        "group": {"id": 12, "title": "Priv", "isPrivate": True},
                    },
                ],
            },
        )
    )
    data = await client(sensitive=True).user_messages(3)
    assert [m["text"] for m in data["messages"]] == ["public hello"]


@respx.mock
async def test_success_false_raises_and_healthcheck_detects_spec_drift():
    respx.get(f"{BASE}/api/v1/users/reputation").mock(return_value=httpx.Response(200, json={"success": False}))
    with pytest.raises(ApiError):
        await client().reputation(1)
    spec = {"openapi": "3.0.4", "info": {"title": "x"}, "paths": {"/api/v1/new": {}}}
    respx.get(f"{BASE}/swagger/v1/swagger.json").mock(return_value=httpx.Response(200, json=spec))
    info = await client().healthcheck()
    assert info["spec_reachable"] and "/api/v1/new" in info["paths_added"] and info["paths_removed"]
