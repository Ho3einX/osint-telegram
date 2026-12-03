"""Renders the single-file offline HTML dashboard. CSS, JavaScript and data are inlined; no CDN is used."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
SECTION_TITLES = [
    "Investigation Overview",
    "Telegram User Profile",
    "Username Intelligence",
    "Public Groups and Channels",
    "Public Message Discoveries",
    "Profile Change Timeline",
    "Public Digital Footprint",
    "External API Results",
    "Related Public Accounts",
    "Intelligence Correlations",
    "Source References",
    "Investigation Logs",
]


def _json_for_script(data: Any) -> str:
    text = json.dumps(data, default=str, ensure_ascii=False)
    return (
        text.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def render_html(report: dict[str, Any]) -> str:
    template = (HERE / "templates" / "dashboard.html").read_text(encoding="utf-8")
    css = (HERE / "assets" / "dashboard.css").read_text(encoding="utf-8")
    js = (HERE / "assets" / "dashboard.js").read_text(encoding="utf-8")
    meta = report.get("meta", {})
    target = str(meta.get("target", ""))
    title = ("@" if meta.get("target_kind") == "username" else "") + target
    banner = ""
    if meta.get("synthetic"):
        banner = (
            '<div class="banner synthetic">SYNTHETIC DEMO DATA. Every name, ID, message and URL in this report '
            "is fictional and was generated to illustrate the dashboard. It describes no real person.</div>"
        )
    replacements = {
        "{{TITLE}}": html.escape(title),
        "{{SUBTITLE}}": html.escape(f"{title} | depth {meta.get('depth', '')} | {meta.get('started_at', '')[:19]} UTC"),
        "{{BANNER}}": banner,
        "{{SCOPE}}": html.escape(meta.get("scope_notice", "")),
        "{{VERSION}}": html.escape(str(meta.get("version", ""))),
        "{{GENERATED}}": html.escape(str(meta.get("generated_at", ""))),
        "{{CSS}}": css,
        "{{DATA}}": _json_for_script(report),
        "{{JS}}": js.replace("</script", "<\\/script"),
    }
    out = template
    for key in ("{{TITLE}}", "{{SUBTITLE}}", "{{BANNER}}", "{{SCOPE}}", "{{VERSION}}", "{{GENERATED}}", "{{CSS}}"):
        out = out.replace(key, replacements[key])
    out = out.replace("{{JS}}", replacements["{{JS}}"])
    return out.replace("{{DATA}}", replacements["{{DATA}}"])
