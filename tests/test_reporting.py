import json
import re

from teleint.reporting.demo import build_demo_report
from teleint.reporting.html_generator import SECTION_TITLES, render_html


def test_demo_report_is_labelled_synthetic_and_offline():
    report = build_demo_report()
    html = render_html(report)
    assert "SYNTHETIC DEMO DATA" in html
    assert not re.search(r'<(script|link)[^>]+(src|href)="https?://', html)
    assert "cdn.jsdelivr" not in html and "googleapis" not in html
    js = html.split('<script id="teleint-data" type="application/json">')[1].split("</script>")[0]
    data = json.loads(js)
    assert data["meta"]["synthetic"] is True
    assert {"Confirmed", "Observed", "Probable", "Unverified", "Unavailable"} <= set(data["status_counts"])
    for title in SECTION_TITLES:
        assert title in (html + open("teleint/reporting/assets/dashboard.js").read())


def test_script_injection_is_escaped():
    report = build_demo_report()
    report["findings"][0]["value"] = "</script><script>alert(1)</script>"
    html = render_html(report)
    assert "</script><script>alert(1)" not in html
