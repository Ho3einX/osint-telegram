"""Builds a report from clearly labelled SYNTHETIC demo data, for screenshots and documentation.

Every value here is fictional. Domains use the reserved ``example.com``/``example.org`` names (RFC 2606); the
Telegram usernames carry a ``teleint_demo_`` prefix. The real correlation engine processes the synthetic findings,
so the dashboard shows genuine engine output for fake input.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from teleint import __version__
from teleint.core.models import Association, Category, Evidence, Finding, SourceCall, Status
from teleint.core.orchestrator import SCOPE_NOTICE
from teleint.intelligence.correlation import CorrelationEngine
from teleint.modules._common import finding, unavailable

DEMO_USER = "teleint_demo_subject"
DEMO_ID = 100000000001
BASE = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)


def _f(**kw: Any) -> Finding:
    return finding(**kw)


def demo_findings() -> list[Finding]:
    ent = f"tg:@{DEMO_USER}"
    url = f"https://t.me/{DEMO_USER}"
    out: list[Finding] = [
        _f(
            module="telegram_user",
            category=Category.PROFILE,
            field="public_entity_exists",
            value=True,
            source="telegram_web",
            status=Status.CONFIRMED,
            url=url,
            entity=ent,
        ),
        _f(
            module="telegram_user",
            category=Category.PROFILE,
            field="username",
            value=DEMO_USER,
            source="telegram_web",
            status=Status.CONFIRMED,
            url=url,
            entity=ent,
        ),
        _f(
            module="telegram_user",
            category=Category.PROFILE,
            field="display_name",
            value="Demo Subject (fictional)",
            source="telegram_web",
            status=Status.CONFIRMED,
            url=url,
            entity=ent,
        ),
        _f(
            module="telegram_user",
            category=Category.PROFILE,
            field="display_name",
            value="Demo Subject (fictional)",
            source="telegram_mtproto",
            status=Status.CONFIRMED,
            url=url,
            entity=f"tg:{DEMO_ID}",
        ),
        _f(
            module="telegram_user",
            category=Category.PROFILE,
            field="display_name",
            value="D. Subject (older name)",
            source="funstat",
            status=Status.OBSERVED,
            qualifier="FunStat",
            entity=f"tg:{DEMO_ID}",
        ),
        _f(
            module="telegram_user",
            category=Category.PROFILE,
            field="numeric_id",
            value=DEMO_ID,
            source="telegram_mtproto",
            status=Status.CONFIRMED,
            url=url,
            entity=f"tg:{DEMO_ID}",
        ),
        _f(
            module="telegram_user",
            category=Category.PROFILE,
            field="numeric_id",
            value=DEMO_ID,
            source="funstat",
            status=Status.OBSERVED,
            qualifier="FunStat",
            entity=f"tg:{DEMO_ID}",
        ),
        _f(
            module="telegram_user",
            category=Category.PROFILE,
            field="bio",
            value="Synthetic profile used to demonstrate TELEINT. Blog: https://blog.example.com/demo",
            source="telegram_web",
            status=Status.CONFIRMED,
            url=url,
            entity=ent,
        ),
        _f(
            module="telegram_user",
            category=Category.PROFILE,
            field="entity_type",
            value="user",
            source="telegram_web",
            status=Status.CONFIRMED,
            url=url,
            entity=ent,
        ),
        _f(
            module="telegram_user",
            category=Category.PROFILE,
            field="profile_photo",
            value=None,
            source="telegram_web",
            status=Status.CONFIRMED,
            url=url,
            entity=ent,
            absent=True,
            notes="No public profile photo",
        ),
        _f(
            module="telegram_user",
            category=Category.PROFILE,
            field="visible_status",
            value="UserStatusRecently",
            source="telegram_mtproto",
            status=Status.CONFIRMED,
            url=url,
            entity=f"tg:{DEMO_ID}",
        ),
        unavailable(
            "telegram_user",
            Category.GROUP_CHANNEL,
            "telegram_bot_api",
            "Bot API token not configured (TELEINT_TELEGRAM_BOT_TOKEN)",
        ),
        _f(
            module="telegram_user",
            category=Category.EXTERNAL_API,
            field="funstat.stats",
            value={
                "total_msg_count": 412,
                "msg_in_groups_count": 398,
                "total_groups": 7,
                "usernames_count": 2,
                "names_count": 3,
                "first_msg_date": "2023-04-02T10:00:00Z",
                "last_msg_date": "2026-11-18T19:42:00Z",
            },
            source="funstat",
            status=Status.OBSERVED,
            qualifier="FunStat",
            entity=f"tg:{DEMO_ID}",
        ),
        _f(
            module="telegram_user",
            category=Category.EXTERNAL_API,
            field="funstat.reputation",
            value={"score": 0},
            source="funstat",
            status=Status.OBSERVED,
            qualifier="FunStat",
            entity=f"tg:{DEMO_ID}",
        ),
        _f(
            module="username_intel",
            category=Category.USERNAME,
            field="normalized",
            value=DEMO_USER,
            source="teleint",
            status=Status.CONFIRMED,
        ),
        _f(
            module="username_intel",
            category=Category.USERNAME,
            field="variations",
            value=["teleintdemosubject", "teleint_demo_subject_official", "real_teleint_demo_subject"],
            source="teleint",
            status=Status.CONFIRMED,
        ),
        _f(
            module="username_intel",
            category=Category.USERNAME,
            field="past_holder",
            value={"id": 100000000777, "username": DEMO_USER, "display_name": "Previous holder (fictional)"},
            source="funstat",
            status=Status.OBSERVED,
            qualifier="FunStat",
            entity="tg:100000000777",
            notes="FunStat reports this account used the username in the past",
        ),
        _f(
            module="username_intel",
            category=Category.USERNAME,
            field="site_checks",
            value={"checked": 56, "found": 3, "inconclusive": 4, "manifest": "sherlock"},
            source="site_manifest",
            status=Status.CONFIRMED,
        ),
        _f(
            module="username_intel",
            category=Category.RELATED_ACCOUNT,
            field="cross_platform_username",
            value={"site": "GitHub", "username": DEMO_USER, "http_status": 200},
            source="site_manifest",
            status=Status.PROBABLE,
            url=f"https://github.example.com/{DEMO_USER}",
            entity=f"github:{DEMO_USER}",
            method=1.0,
            evidence=[
                Evidence(
                    description="Profile URL answered as existing (sherlock rule)",
                    source="site_manifest",
                    url=f"https://github.example.com/{DEMO_USER}",
                ),
                Evidence(
                    description="GitHub profile bio/blog contains the t.me link",
                    source="github",
                    url=f"https://github.example.com/{DEMO_USER}",
                ),
            ],
            notes="GitHub profile links back to the target's t.me address",
        ),
        _f(
            module="username_intel",
            category=Category.RELATED_ACCOUNT,
            field="cross_platform_username",
            value={"site": "Reddit", "username": DEMO_USER, "http_status": 200},
            source="site_manifest",
            status=Status.UNVERIFIED,
            url=f"https://reddit.example.com/user/{DEMO_USER}",
            entity=f"reddit:{DEMO_USER}",
            method=0.45,
            evidence=[
                Evidence(
                    description="Profile URL answered as existing (sherlock rule)",
                    source="site_manifest",
                    url=f"https://reddit.example.com/user/{DEMO_USER}",
                )
            ],
            notes="Same username on another platform; ownership is not established",
        ),
        _f(
            module="username_intel",
            category=Category.RELATED_ACCOUNT,
            field="telegram_variation",
            value={"username": "teleint_demo_subject_official", "title": "Unrelated demo channel", "kind": "channel"},
            source="telegram_web",
            status=Status.UNVERIFIED,
            url="https://t.me/teleint_demo_subject_official",
            entity="tg:@teleint_demo_subject_official",
            method=0.3,
            notes="Similar username only; not evidence that the same person controls it",
        ),
        _f(
            module="public_groups",
            category=Category.GROUP_CHANNEL,
            field="chat",
            value={
                "title": "Demo Public Chat",
                "username": "teleint_demo_chat",
                "kind": "group",
                "members": 1520,
                "link": "https://t.me/teleint_demo_chat",
                "messages_count": 61,
                "is_admin": False,
            },
            source="funstat",
            status=Status.OBSERVED,
            qualifier="FunStat",
            url="https://t.me/teleint_demo_chat",
            entity="tg:-100000000042",
            association=Association.OBSERVED_MEMBERSHIP,
            evidence=[Evidence(description="Listed by FunStat /users/{id}/groups", source="funstat")],
            notes="Membership reported by FunStat's index; not confirmed by Telegram",
        ),
        _f(
            module="public_groups",
            category=Category.GROUP_CHANNEL,
            field="chat",
            value={
                "title": "Demo Announcements",
                "username": "teleint_demo_news",
                "kind": "channel",
                "subscribers": 8800,
                "description": f"Run by the community. Contact @{DEMO_USER}",
            },
            source="telegram_web",
            status=Status.CONFIRMED,
            url="https://t.me/teleint_demo_news",
            entity="tg:@teleint_demo_news",
            association=Association.PUBLIC_ASSOCIATION,
            notes="Public description names the username; membership not implied",
        ),
        _f(
            module="public_groups",
            category=Category.GROUP_CHANNEL,
            field="chat",
            value={
                "title": "Demo Directory Listing",
                "username": "teleint_demo_dir",
                "kind": "channel",
                "found_in": "https://directory.example.org/list",
            },
            source="searxng",
            status=Status.UNVERIFIED,
            url="https://t.me/teleint_demo_dir",
            entity="tg:@teleint_demo_dir",
            association=Association.SEARCH_MATCH,
            method=0.7,
            notes="Co-occurs with the username in a search result; does not imply membership",
        ),
        _f(
            module="digital_footprint",
            category=Category.FOOTPRINT,
            field="web_reference",
            value={
                "title": "Demo blog post mentioning @teleint_demo_subject",
                "domain": "blog.example.com",
                "score": 0.72,
                "engines": ["google_cse"],
                "snippet": "Follow @teleint_demo_subject on Telegram",
            },
            source="google_cse",
            status=Status.UNVERIFIED,
            url="https://blog.example.com/demo",
            method=0.86,
        ),
        _f(
            module="digital_footprint",
            category=Category.FOOTPRINT,
            field="web_reference",
            value={
                "title": "Forum thread (fictional)",
                "domain": "forum.example.org",
                "score": 0.31,
                "engines": ["searxng:duckduckgo,brave"],
            },
            source="searxng",
            status=Status.UNVERIFIED,
            url="https://forum.example.org/t/123",
            method=0.65,
        ),
        _f(
            module="digital_footprint",
            category=Category.FOOTPRINT,
            field="github_account",
            value={"login": DEMO_USER, "created_at": "2021-06-01T12:00:00Z", "blog": f"https://t.me/{DEMO_USER}"},
            source="github",
            status=Status.PROBABLE,
            url=f"https://github.example.com/{DEMO_USER}",
            entity=f"github:{DEMO_USER}",
            method=0.9,
            evidence=[
                Evidence(description="GitHub account with the same login", source="github"),
                Evidence(description="Profile text links to the t.me address", source="github"),
            ],
        ),
        _f(
            module="profile_monitor",
            category=Category.PROFILE_CHANGE,
            field="baseline",
            value={"display_name": "D. Subject (older name)", "username": DEMO_USER},
            source="teleint_snapshot",
            status=Status.OBSERVED,
            qualifier="TELEINT snapshot",
            event_time=BASE - timedelta(days=10),
        ),
        _f(
            module="profile_monitor",
            category=Category.PROFILE_CHANGE,
            field="changed.display_name",
            value={"field": "display_name", "before": "D. Subject (older name)", "after": "Demo Subject (fictional)"},
            source="teleint_snapshot",
            status=Status.OBSERVED,
            qualifier="TELEINT snapshot",
            event_time=BASE + timedelta(days=12),
            notes="Newly observed between two TELEINT snapshots",
        ),
        _f(
            module="profile_monitor",
            category=Category.PROFILE_CHANGE,
            field="historical.username",
            value="teleint_demo_old",
            source="funstat",
            status=Status.OBSERVED,
            qualifier="FunStat history",
            event_time=datetime(2024, 2, 1, tzinfo=UTC),
            entity=f"tg:{DEMO_ID}",
            notes="Historical value reported by FunStat; not independently recoverable",
        ),
    ]
    for i, text in enumerate(
        [
            f"Weekly digest from @{DEMO_USER}: #release notes at https://blog.example.com/demo",
            f"Thanks @{DEMO_USER} for the #release write-up",
            f"Thanks @{DEMO_USER} for the #release write-up!",
        ]
    ):
        out.append(
            _f(
                module="public_messages",
                category=Category.MESSAGE,
                field="post",
                value={
                    "channel": "teleint_demo_news",
                    "text": text,
                    "date": (BASE + timedelta(days=i * 3)).isoformat(),
                    "views": 1200 - i * 300,
                    "media": [],
                    "urls": ["https://blog.example.com/demo"] if i == 0 else [],
                    "hashtags": ["release"],
                    "mentions": [DEMO_USER],
                    "duplicate_of": "teleint_demo_news/101" if i == 2 else None,
                    "rank_score": round(2.4 - i * 0.6, 2),
                },
                source="telegram_web",
                status=Status.CONFIRMED,
                url=f"https://t.me/teleint_demo_news/{101 + i}",
                entity="tg:@teleint_demo_news",
                event_time=BASE + timedelta(days=i * 3),
            )
        )
    out.append(
        _f(
            module="public_messages",
            category=Category.MESSAGE,
            field="summary",
            value={
                "channels": ["teleint_demo_news"],
                "indexed": 60,
                "matched": 3,
                "returned": 3,
                "duplicates": 1,
                "terms": [f"@{DEMO_USER}"],
                "top_hashtags": [["release", 3]],
            },
            source="teleint",
            status=Status.CONFIRMED,
        )
    )
    return out


def build_demo_report() -> dict[str, Any]:
    started = BASE + timedelta(days=13)
    finished = started + timedelta(seconds=41)
    identity = {
        "username": DEMO_USER,
        "id": DEMO_ID,
        "kind": "user",
        "display_name": "Demo Subject (fictional)",
        "bio": "Synthetic profile used to demonstrate TELEINT. Blog: https://blog.example.com/demo",
        "photo_url": None,
    }
    findings = demo_findings()
    for f in findings:
        f.collected_at = started + timedelta(seconds=5)
    correlated = CorrelationEngine(DEMO_USER, identity).run(findings, started, finished)
    modules = [
        "telegram_user",
        "username_intel",
        "public_groups",
        "public_messages",
        "profile_monitor",
        "digital_footprint",
    ]
    calls = [
        SourceCall(source=s, operation=o, ok=ok, status_code=c, duration_ms=d, cached=ca, cost=co, at=started)
        for s, o, ok, c, d, ca, co in [
            ("telegram_web", "entity_page", True, 200, 182.4, False, None),
            ("telegram_web", "channel_preview", True, 200, 240.1, False, None),
            ("funstat", "resolve_username", True, 200, 311.0, False, 0.1),
            ("funstat", "stats_min", True, 200, 280.7, False, 0.0),
            ("funstat", "user_groups", True, 200, 402.3, False, 5.0),
            ("google_cse", "cse.list", True, 200, 350.2, False, None),
            ("searxng", "search", True, 200, 820.9, False, None),
            ("site_manifest", "manifest.sherlock", True, 200, 95.0, True, None),
            ("github", "users.get", True, 200, 120.5, False, None),
            ("telegram_bot_api", "getChat", False, None, 0.0, False, None),
        ]
    ]
    return {
        "meta": {
            "tool": "TELEINT",
            "version": __version__,
            "investigation_id": "00000000-demo-0000-0000-000000000000",
            "target": DEMO_USER,
            "target_kind": "username",
            "depth": "standard",
            "modules": modules,
            "operator": "demo-operator",
            "started_at": started.isoformat(),
            "finished_at": finished.isoformat(),
            "duration_seconds": 41.0,
            "generated_at": finished.isoformat(),
            "synthetic": True,
            "scope_notice": SCOPE_NOTICE,
            "funstat_sensitive": True,
            "retention_days": 30,
        },
        "identity": identity,
        "findings": [f.to_public_dict() for f in correlated["findings"]],
        "entities": correlated["entities"],
        "correlations": correlated["correlations"],
        "contradictions": correlated["contradictions"],
        "timeline": correlated["timeline"],
        "gaps": correlated["gaps"],
        "sources": correlated["sources"],
        "status_counts": correlated["status_counts"],
        "confidence_histogram": correlated["confidence_histogram"],
        "modules": [
            {
                "module": m,
                "version": "1.0.0",
                "ok": True,
                "error": None,
                "skipped_reason": None,
                "duration_ms": 900.0 + i * 410,
                "findings": sum(1 for f in findings if f.module == m),
                "calls": 2 + i,
            }
            for i, m in enumerate(modules)
        ],
        "calls": [c.model_dump(mode="json") for c in calls],
        "health": [
            {"source": "telegram_web", "configured": True, "state": "healthy", "ok": 9, "failed": 0, "cached": 2},
            {"source": "funstat", "configured": True, "state": "healthy", "ok": 6, "failed": 0, "cached": 0},
            {"source": "google_cse", "configured": True, "state": "healthy", "ok": 5, "failed": 0, "cached": 0},
            {"source": "searxng", "configured": True, "state": "healthy", "ok": 5, "failed": 0, "cached": 0},
            {"source": "telegram_bot_api", "configured": False, "state": "idle", "ok": 0, "failed": 0, "cached": 0},
        ],
        "funstat_usage": {"spent": 5.1, "balance": 94.9, "requests": 6},
        "logs": [
            {"at": started.isoformat(), "level": "INFO", "module": m, "message": "module finished (synthetic)"}
            for m in modules
        ],
        "audit": [
            {
                "at": started.isoformat(),
                "actor": "demo-operator",
                "action": "investigation.start",
                "target": DEMO_USER,
                "details": {"authorization_acknowledged": True, "synthetic": True},
            }
        ],
        "resources": {"wall_seconds": 41.0, "http_calls": 48, "cached_calls": 6, "max_rss_mb": 88.2},
    }
