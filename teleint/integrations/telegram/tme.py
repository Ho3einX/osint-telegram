"""Parser for Telegram's public web previews: ``https://t.me/<name>`` and ``https://t.me/s/<channel>``.

These pages are served by Telegram to anyone without authentication. They expose only what the entity
publishes: name, public bio or description, photo, subscriber or member counts, and for public channels
the most recent posts.
"""

from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Any

from teleint.integrations.http import HttpService

BASE = "https://t.me"
_TAG_RE = re.compile(r"<[^>]+>")
_BR_RE = re.compile(r"<br\s*/?>", re.I)


def _text(fragment: str | None) -> str | None:
    if fragment is None:
        return None
    value = html.unescape(_TAG_RE.sub("", _BR_RE.sub("\n", fragment))).strip()
    return value or None


def _div(page: str, cls: str) -> str | None:
    match = re.search(rf'<div class="{re.escape(cls)}[^"]*"[^>]*>(.*?)</div>', page, re.S)
    return match.group(1) if match else None


def _meta(page: str, prop: str) -> str | None:
    match = re.search(rf'<meta (?:property|name)="{re.escape(prop)}" content="([^"]*)"', page)
    return html.unescape(match.group(1)) if match else None


def parse_count(text: str | None) -> int | None:
    """Convert '9 011 310', '9.01M' or '12.5K' into an integer."""
    if not text:
        return None
    raw = text.strip().replace("\u00a0", " ").replace(",", "")
    match = re.match(r"^([\d.]+)\s*([KMB])$", raw, re.I)
    if match:
        mult = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[match.group(2).upper()]
        return int(float(match.group(1)) * mult)
    digits = raw.replace(" ", "")
    return int(digits) if digits.isdigit() else None


def parse_entity_page(page: str, username: str) -> dict[str, Any]:
    """Parse ``https://t.me/<username>``. ``exists`` is False when Telegram shows its generic contact page."""
    title = _text(_div(page, "tgme_page_title"))
    extra = _text(_div(page, "tgme_page_extra"))
    description = _text(_div(page, "tgme_page_description"))
    photo = None
    match = re.search(r'<img class="tgme_page_photo_image" src="([^"]+)"', page)
    if match:
        photo = html.unescape(match.group(1))
    if photo is None:
        og_image = _meta(page, "og:image")
        if og_image and "telegram.org/img/t_logo" not in og_image:
            photo = og_image
    exists = title is not None
    kind = "unknown"
    members = subscribers = online = monthly_users = None
    if extra:
        low = extra.lower()
        if "subscriber" in low:
            kind = "channel"
            subscribers = parse_count(low.split("subscriber")[0])
        elif "member" in low:
            kind = "group"
            members = parse_count(low.split("member")[0].strip())
            m_online = re.search(r"([\d\s]+)\s+online", low)
            online = parse_count(m_online.group(1)) if m_online else None
        elif "monthly user" in low:
            kind = "bot"
            monthly_users = parse_count(low.split("monthly")[0])
        elif low.startswith("@"):
            kind = "user"
    if exists and kind in {"unknown", "user"}:
        kind = "bot" if username.lower().endswith("bot") else "user"
    has_preview = 'href="/s/' in page or "tgme_action_web_button" in page
    return {
        "username": username,
        "exists": exists,
        "kind": kind if exists else None,
        "title": title,
        "description": description,
        "photo_url": photo,
        "subscribers": subscribers,
        "members": members,
        "online": online,
        "monthly_users": monthly_users,
        "extra": extra,
        "has_public_preview": has_preview,
        "url": f"{BASE}/{username}",
    }


_POST_SPLIT = re.compile(r'<div class="tgme_widget_message_wrap')
_URL_RE = re.compile(r'href="(https?://[^"]+)"')


def parse_channel_preview(page: str, channel: str) -> dict[str, Any]:
    """Parse ``https://t.me/s/<channel>`` into channel info and the posts on the page."""
    info: dict[str, Any] = {
        "channel": channel,
        "title": _text(_div(page, "tgme_channel_info_header_title")),
        "description": _text(_div(page, "tgme_channel_info_description")),
        "counters": {},
    }
    for value, label in re.findall(
        r'<span class="counter_value">([^<]+)</span>\s*<span class="counter_type">([^<]+)</span>', page
    ):
        info["counters"][label.strip()] = parse_count(value)
    posts: list[dict[str, Any]] = []
    for chunk in _POST_SPLIT.split(page)[1:]:
        post_match = re.search(r'data-post="([^"]+)"', chunk)
        if not post_match:
            continue
        post_ref = post_match.group(1)
        text_match = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', chunk, re.S)
        raw_text = text_match.group(1) if text_match else ""
        date_match = re.search(r'<time datetime="([^"]+)"', chunk)
        views_match = re.search(r'<span class="tgme_widget_message_views">([^<]+)</span>', chunk)
        author_match = re.search(r'<span class="tgme_widget_message_from_author"[^>]*>(.*?)</span>', chunk, re.S)
        fwd_match = re.search(r'class="tgme_widget_message_forwarded_from_name"[^>]*href="([^"]+)"', chunk)
        media = []
        for media_type in ("photo", "video", "document", "voice", "sticker", "poll", "roundvideo"):
            if f"tgme_widget_message_{media_type}" in chunk:
                media.append(media_type)
        posted_at = None
        if date_match:
            try:
                posted_at = datetime.fromisoformat(date_match.group(1))
            except ValueError:
                posted_at = None
        links = [html.unescape(u) for u in _URL_RE.findall(raw_text)]
        posts.append(
            {
                "post": post_ref,
                "url": f"{BASE}/{post_ref}",
                "id": int(post_ref.rsplit("/", 1)[-1]) if post_ref.rsplit("/", 1)[-1].isdigit() else None,
                "date": posted_at.isoformat() if posted_at else None,
                "text": _text(raw_text) or "",
                "links": links,
                "views": parse_count(views_match.group(1)) if views_match else None,
                "author_signature": _text(author_match.group(1)) if author_match else None,
                "forwarded_from": html.unescape(fwd_match.group(1)) if fwd_match else None,
                "media": media,
            }
        )
    before = re.search(r'<link rel="prev" href="/s/[^?"]+\?before=(\d+)"', page)
    info["next_before"] = int(before.group(1)) if before else None
    info["posts"] = posts
    return info


class TmeClient(HttpService):
    """Keyless client for t.me public previews."""

    name = "telegram_web"

    async def entity(self, username: str, fresh: bool = False) -> dict[str, Any]:
        """``fresh=True`` bypasses the cache, as profile monitoring must observe the current state."""
        uname = username.lstrip("@")
        resp = await self.request("GET", f"{BASE}/{uname}", expect="text", operation="entity_page", use_cache=not fresh)
        data = parse_entity_page(resp.data, uname)
        data["collected_url"] = resp.url
        return data

    async def channel_posts(
        self, channel: str, pages: int = 1, before: int | None = None, query: str | None = None
    ) -> dict[str, Any]:
        """Fetch up to ``pages`` preview pages (about 20 posts each). ``query`` uses t.me/s search (q=)."""
        name = channel.lstrip("@")
        merged: dict[str, Any] | None = None
        cursor = before
        for _ in range(max(1, pages)):
            params: dict[str, Any] = {}
            if cursor:
                params["before"] = cursor
            if query:
                params["q"] = query
            resp = await self.request(
                "GET", f"{BASE}/s/{name}", params=params or None, expect="text", operation="channel_preview"
            )
            parsed = parse_channel_preview(resp.data, name)
            if merged is None:
                merged = parsed
            else:
                merged["posts"] = parsed["posts"] + merged["posts"]
                merged["next_before"] = parsed["next_before"]
            cursor = parsed["next_before"]
            if not cursor or not parsed["posts"]:
                break
        assert merged is not None
        seen: set[str] = set()
        unique = []
        for post in merged["posts"]:
            if post["post"] not in seen:
                seen.add(post["post"])
                unique.append(post)
        merged["posts"] = unique
        return merged
