from types import SimpleNamespace

import httpx
import pytest
import respx

from teleint.integrations.http import ApiError, NotConfiguredError
from teleint.integrations.telegram.botapi import BotApiClient
from teleint.integrations.telegram.telethon_client import TelethonAdapter, entity_to_dict
from teleint.integrations.telegram.tme import TmeClient, parse_channel_preview, parse_count, parse_entity_page
from tests.fixtures.pages import CHANNEL_PAGE, GROUP_PAGE, MISSING_PAGE, USER_PAGE, channel_preview, post


def test_parse_count():
    assert parse_count("9 011 310") == 9011310
    assert parse_count("9.01M") == 9010000
    assert parse_count("12.5K") == 12500
    assert parse_count("") is None


def test_parse_entity_pages():
    u = parse_entity_page(USER_PAGE, "fixture_user")
    assert u["exists"] and u["kind"] == "user" and u["title"] == "Fixture Person"
    assert u["description"].startswith("Synthetic bio line one\n") and u["photo_url"].endswith("fixture.jpg")
    c = parse_entity_page(CHANNEL_PAGE, "fixture_channel")
    assert c["kind"] == "channel" and c["subscribers"] == 12345 and c["has_public_preview"]
    g = parse_entity_page(GROUP_PAGE, "fixture_group")
    assert g["kind"] == "group" and g["members"] == 1024 and g["online"] == 12
    m = parse_entity_page(MISSING_PAGE, "nobody_here")
    assert not m["exists"] and m["kind"] is None
    assert parse_entity_page(USER_PAGE.replace("@fixture_user", "@helper_bot"), "helper_bot")["kind"] == "bot"


def test_parse_channel_preview():
    page = channel_preview(
        "fixture_channel",
        [
            post(
                "fixture_channel",
                10,
                'Hello <a href="https://news.example.com/a">link</a> #tag @someone',
                "2026-11-01T10:00:00+00:00",
                media='<a class="tgme_widget_message_photo_wrap"></a>',
            ),
            post("fixture_channel", 11, "Second", "2026-11-02T10:00:00+00:00", views="15"),
        ],
        before=10,
    )
    data = parse_channel_preview(page, "fixture_channel")
    assert data["counters"]["subscribers"] == 12300 and data["next_before"] == 10
    p0 = data["posts"][0]
    assert p0["id"] == 10 and p0["links"] == ["https://news.example.com/a"] and p0["views"] == 1200
    assert "photo" in p0["media"] and p0["date"].startswith("2026-11-01")


@respx.mock
async def test_tme_client_paginates():
    respx.get("https://t.me/s/fixture_channel", params={"before": "11"}).mock(
        return_value=httpx.Response(
            200,
            text=channel_preview("fixture_channel", [post("fixture_channel", 9, "older", "2026-10-01T00:00:00+00:00")]),
        )
    )
    respx.get("https://t.me/s/fixture_channel").mock(
        return_value=httpx.Response(
            200,
            text=channel_preview(
                "fixture_channel", [post("fixture_channel", 11, "newest", "2026-11-01T00:00:00+00:00")], before=11
            ),
        )
    )
    data = await TmeClient(httpx.AsyncClient()).channel_posts("fixture_channel", pages=3)
    assert [p["id"] for p in data["posts"]] == [9, 11]


@respx.mock
async def test_bot_api_get_chat_and_token_redaction():
    token = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsawQ"
    respx.get(f"https://api.telegram.org/bot{token}/getChat").mock(
        return_value=httpx.Response(
            200,
            json={
                "ok": True,
                "result": {
                    "id": -1001,
                    "type": "channel",
                    "title": "Fixture",
                    "username": "fixture_channel",
                    "linked_chat_id": -1002,
                },
            },
        )
    )
    respx.get(f"https://api.telegram.org/bot{token}/getChatMemberCount").mock(
        return_value=httpx.Response(400, json={"ok": False, "error_code": 400, "description": "Bad Request"})
    )
    c = BotApiClient(httpx.AsyncClient(), token=token)
    chat = await c.get_chat("@fixture_channel")
    assert chat["id"] == -1001 and chat["linked_chat_id"] == -1002
    assert await c.member_count("fixture_channel") is None
    assert all(token not in (call.operation or "") for call in c.call_log.calls)
    with pytest.raises(NotConfiguredError):
        await BotApiClient(httpx.AsyncClient(), token=None).get_chat("x")


class FakeUser(SimpleNamespace):
    pass


FakeUser.__name__ = "User"


class FakeTelethon:
    def __init__(self):
        self.entity = type("User", (), {})()
        for k, v in dict(
            id=100000000001,
            username="fixture_user",
            usernames=None,
            first_name="Fix",
            last_name="Ture",
            bot=False,
            verified=False,
            scam=False,
            fake=False,
            premium=True,
            photo=None,
            status=type("UserStatusRecently", (), {})(),
        ).items():
            setattr(self.entity, k, v)
        self.channel = type(
            "Channel",
            (),
            {
                "id": 5,
                "username": "fixture_channel",
                "broadcast": True,
                "megagroup": False,
                "title": "Fixture Channel",
                "photo": None,
            },
        )()

    async def get_entity(self, target):
        if target in ("fixture_user", 100000000001):
            return self.entity
        if target == "fixture_channel":
            return self.channel
        raise ValueError("No user has that username")

    async def __call__(self, request):
        return SimpleNamespace(full_user=SimpleNamespace(about="Synthetic bio", personal_channel_id=None))

    async def iter_messages(self, entity, limit=None, search=None, offset_date=None):
        for i in range(3):
            yield SimpleNamespace(
                id=i + 1, date=None, message=f"post {i} {search or ''}", views=i, forwards=0, media=None
            )

    async def disconnect(self):
        return None


async def test_telethon_adapter_with_fake_client():
    adapter = TelethonAdapter(None, None, None, client=FakeTelethon())
    info = await adapter.resolve("fixture_user")
    assert info["kind"] == "user" and info["id"] == 100000000001 and info["status"] == "UserStatusRecently"
    assert info["about"]["bio"] == "Synthetic bio"
    msgs = await adapter.channel_messages("fixture_channel", limit=3)
    assert len(msgs) == 3 and msgs[0]["url"] == "https://t.me/fixture_channel/1"
    with pytest.raises(ApiError):
        await adapter.resolve("unknown_name")
    with pytest.raises(NotConfiguredError):
        await TelethonAdapter(None, None, None).resolve("x")


def test_entity_to_dict_channel():
    ch = type(
        "Channel", (), {"id": 1, "broadcast": True, "megagroup": False, "username": "c", "title": "C", "photo": None}
    )()
    assert entity_to_dict(ch)["kind"] == "channel"
