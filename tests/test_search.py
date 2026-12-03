from datetime import date

import httpx
import pytest
import respx

from teleint.integrations.github.client import GitHubClient
from teleint.integrations.google.cse import ENDPOINT, GoogleCseClient
from teleint.integrations.http import NotConfiguredError
from teleint.integrations.sites.manifest import SiteChecker, evaluate, parse_sherlock, parse_wmn
from teleint.integrations.websearch.searxng import SearxngClient
from teleint.modules.search_engine import SearchService, build_queries, canonical_url, extract_tme_links


def cse(today=date(2026, 12, 3), **kw):
    return GoogleCseClient(httpx.AsyncClient(), api_key="AIzaFAKE", cx="cx1", today=today, **kw)


@respx.mock
async def test_google_cse_paginates_and_stops():
    route = respx.get(ENDPOINT).mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "items": [{"title": f"r{i}", "link": f"https://a.example.com/{i}"} for i in range(10)],
                    "queries": {"nextPage": [{}]},
                },
            ),
            httpx.Response(200, json={"items": [{"title": "last", "link": "https://b.example.com/x"}], "queries": {}}),
        ]
    )
    results = await cse().search('"fixture_user"', pages=3)
    assert len(results) == 11 and results[-1]["rank"] == 11
    assert route.calls[1].request.url.params["start"] == "11"


async def test_google_cse_sunset_and_unconfigured():
    with pytest.raises(NotConfiguredError, match="discontinued"):
        await cse(today=date(2027, 1, 1)).search("x")
    assert not cse(today=date(2027, 1, 2)).configured()
    with pytest.raises(NotConfiguredError):
        await GoogleCseClient(httpx.AsyncClient()).search("x")


@respx.mock
async def test_searxng_json_and_403():
    respx.get("https://searx.example.org/search").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "results": [
                        {"title": "t", "url": "https://t.me/fixture_chat", "content": "c", "engines": ["brave"]}
                    ]
                },
            ),
            httpx.Response(200, json={"results": []}),
        ]
    )
    res = await SearxngClient(httpx.AsyncClient(), instance_url="https://searx.example.org").search("q", pages=2)
    assert res[0]["engine"] == "searxng:brave"
    respx.get("https://searx2.example.org/search").mock(return_value=httpx.Response(403))
    with pytest.raises(NotConfiguredError):
        await SearxngClient(httpx.AsyncClient(), instance_url="https://searx2.example.org").search("q")


@respx.mock
async def test_github_search_issues_uses_required_qualifier():
    route = respx.get("https://api.github.com/search/issues").mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    {
                        "title": "T",
                        "html_url": "https://github.com/o/r/issues/1",
                        "repository_url": "https://api.github.com/repos/o/r",
                        "created_at": "2026-01-01T00:00:00Z",
                    }
                ]
            },
        )
    )
    hits = await GitHubClient(httpx.AsyncClient()).search_issues('"123"')
    qs = [c.request.url.params["q"] for c in route.calls]
    assert qs == ['"123" is:issue', '"123" is:pull-request']
    assert len(hits) == 1 and hits[0]["repository"] == "o/r"
    respx.get("https://api.github.com/users/nobody_zz").mock(return_value=httpx.Response(404, json={}))
    assert await GitHubClient(httpx.AsyncClient()).user("nobody_zz") is None


def test_query_building_and_link_extraction():
    qs = build_queries("standard", "fixture_user", 100000000001, ["exact phrase"])
    assert ("tme_link", '"t.me/fixture_user"') in qs and ("numeric_id", '"100000000001" telegram') in qs
    assert qs[-1] == ("phrase", '"exact phrase"')
    links = extract_tme_links("see https://t.me/fixture_chat/42 and t.me/+AbCdEf and t.me/share/url t.me/joinchat/XYZ1")
    names = [x["name"] for x in links]
    assert "fixture_chat" in names and "+AbCdEf" in names and "share" not in names
    assert links[0]["post"] == 42
    assert canonical_url("http://www.Example.com/a/?utm_source=x&b=1") == "https://example.com/a?b=1"


async def test_search_service_dedupes_and_scores():
    class Engine:
        def __init__(self, name, items):
            self.name, self.items = name, items

        async def search(self, q, pages=1):
            return [{**i, "query": q, "engine": self.name} for i in self.items]

    e1 = Engine("google_cse", [{"url": "https://example.com/u/fixture_user", "title": "fixture_user", "rank": 1}])
    e2 = Engine(
        "searxng",
        [
            {"url": "https://www.example.com/u/fixture_user/", "title": "x", "rank": 3},
            {"url": "https://other.example.org/page", "title": "unrelated", "rank": 2},
        ],
    )
    hits = await SearchService([e1, e2]).run([("t", "q")], username="fixture_user")
    assert len(hits) == 2 and sorted(hits[0].engines) == ["google_cse", "searxng"]
    assert hits[0].score > hits[1].score


def test_manifest_rules_and_evaluation():
    rules = parse_sherlock(
        {
            "$schema": "x",
            "Site": {
                "url": "https://s.example.com/{}",
                "errorType": "message",
                "errorMsg": "Not found",
                "regexCheck": "^[a-z_]+$",
            },
            "Probe": {"url": "x/{}", "urlProbe": "y", "errorType": "status_code"},
        }
    )
    assert [r.name for r in rules] == ["Site"] and rules[0].accepts("abc") and not rules[0].accepts("ABC")
    r = rules[0]
    assert evaluate(r, 200, "hello", "u", "u") is True
    assert evaluate(r, 200, "Not found here", "u", "u") is False
    assert evaluate(r, 429, "", "u", "u") is None
    w = parse_wmn(
        {
            "sites": [
                {
                    "name": "W",
                    "uri_check": "https://w.example.com/{account}",
                    "e_code": 200,
                    "e_string": "profile",
                    "m_code": 404,
                    "m_string": "missing",
                }
            ]
        }
    )[0]
    assert evaluate(w, 200, "the profile", "", "") is True and evaluate(w, 404, "", "", "") is False


@respx.mock
async def test_site_checker():
    respx.get("https://manifest.example.com/data.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "A": {"url": "https://a.example.com/{}", "errorType": "status_code"},
                "B": {"url": "https://b.example.com/{}", "errorType": "status_code"},
                "N": {"url": "https://n.example.com/{}", "errorType": "status_code", "isNSFW": True},
            },
        )
    )
    respx.get("https://a.example.com/fixture_user").mock(return_value=httpx.Response(200))
    respx.get("https://b.example.com/fixture_user").mock(return_value=httpx.Response(404))
    checker = SiteChecker(httpx.AsyncClient(), sherlock_url="https://manifest.example.com/data.json", wmn_url="")
    rules = await checker.load_rules()
    res = {r["site"]: r["exists"] for r in await checker.check("fixture_user", rules)}
    assert res == {"A": True, "B": False}
