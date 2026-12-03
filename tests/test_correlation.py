from datetime import UTC, datetime

from teleint.core.models import Category, Evidence, Finding, Status
from teleint.intelligence.confidence import band, combine, estimate
from teleint.intelligence.correlation import CorrelationEngine
from teleint.intelligence.evidence import enforce_guardrails

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def f(**kw):
    base = {"category": Category.PROFILE, "module": "telegram_user", "confidence": 0.5}
    base.update(kw)
    return Finding(**base)


def test_confidence_helpers():
    assert estimate("telegram_web", Status.UNVERIFIED) <= 0.5
    assert combine([0.5, 0.5]) == 0.75 and combine([0.9, 0.9], ceiling=0.85) == 0.85
    assert band(0.9) == "high" and band(0) == "none"


def test_cross_platform_never_confirmed():
    x = f(
        category=Category.RELATED_ACCOUNT,
        field="cross_platform_username",
        value={},
        source="site_manifest",
        status=Status.CONFIRMED,
        entity="github:someone",
        confidence=0.9,
    )
    assert enforce_guardrails(x).status is Status.UNVERIFIED
    y = x.model_copy(update={"status": Status.PROBABLE, "evidence": [Evidence(description="one", source="s")]})
    assert enforce_guardrails(y).status is Status.UNVERIFIED
    z = y.model_copy(
        update={"evidence": [Evidence(description="a", source="s"), Evidence(description="b", source="t")]}
    )
    assert enforce_guardrails(z).status is Status.PROBABLE


def test_corroboration_contradiction_gaps_entities():
    findings = [
        f(
            field="display_name",
            value="Fixture Person",
            source="telegram_web",
            status=Status.CONFIRMED,
            entity="tg:@fixture_user",
            confidence=0.92,
        ),
        f(
            field="display_name",
            value="fixture  person",
            source="telegram_mtproto",
            status=Status.CONFIRMED,
            entity="tg:100000000001",
            confidence=0.95,
        ),
        f(
            field="numeric_id",
            value=100000000001,
            source="telegram_mtproto",
            status=Status.CONFIRMED,
            entity="tg:100000000001",
        ),
        f(
            field="display_name",
            value="Old Name",
            source="funstat",
            status=Status.OBSERVED,
            qualifier="FunStat",
            entity="tg:100000000001",
        ),
        f(field="funstat.availability", value=None, source="funstat", status=Status.UNAVAILABLE, notes="no creds"),
        f(field="bio", value=None, source="telegram_web", status=Status.CONFIRMED, absent=True),
        f(
            category=Category.PROFILE_CHANGE,
            field="changed.display_name",
            value={"field": "display_name", "before": "a", "after": "b"},
            source="teleint_snapshot",
            status=Status.OBSERVED,
            event_time=T0,
        ),
    ]
    out = CorrelationEngine("fixture_user", {"username": "fixture_user", "id": 100000000001}).run(findings, T0, T0)
    corr = [c for c in out["correlations"] if c["kind"] == "corroboration"]
    assert corr and corr[0]["field"] == "display_name" and corr[0]["confidence"] > 0.95
    assert out["contradictions"][0]["field"] == "display_name" and len(out["contradictions"][0]["values"]) == 2
    assert out["gaps"]["unavailable"][0]["reason"] == "no creds"
    assert out["gaps"]["does_not_exist"][0]["field"] == "bio"
    target = [e for e in out["entities"] if e["is_target"]][0]
    assert "tg:100000000001" in target["keys"] and "tg:@fixture_user" in target["keys"]
    assert any("display_name changed" in e["label"] for e in out["timeline"])
    assert out["status_counts"]["Unavailable"] == 1
