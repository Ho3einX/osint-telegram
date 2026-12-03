"""In-memory inverted index, entity extraction, near-duplicate detection and ranking for public posts."""

from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.I)
HASHTAG_RE = re.compile(r"(?<![\w&])#([\w\u0400-\u04FF\u0600-\u06FF]{2,64})")
MENTION_RE = re.compile(r"(?<![\w@])@([A-Za-z][A-Za-z0-9_]{3,31})\b")
TOKEN_RE = re.compile(r"[\w\u0400-\u04FF\u0600-\u06FF]{2,}", re.U)


def extract_entities(text: str, links: list[str] | None = None) -> dict[str, list[str]]:
    urls = list(dict.fromkeys([u.rstrip(".,;:!?") for u in URL_RE.findall(text or "")] + list(links or [])))
    hashtags = list(dict.fromkeys(h.lower() for h in HASHTAG_RE.findall(text or "")))
    mentions = list(dict.fromkeys(m.lower() for m in MENTION_RE.findall(text or "")))
    return {"urls": urls, "hashtags": hashtags, "mentions": mentions}


def tokens(text: str) -> list[str]:
    return [t.lower() for t in TOKEN_RE.findall(text or "")]


def shingles(text: str, k: int = 3) -> set[str]:
    words = tokens(text)
    if len(words) < k:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i : i + k]) for i in range(len(words) - k + 1)}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass
class IndexedMessage:
    key: str
    channel: str
    text: str
    url: str
    date: datetime | None
    views: int | None
    media: list[str]
    source: str
    entities: dict[str, list[str]]
    digest: str
    duplicate_of: str | None = None
    score: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)


class MessageIndex:
    def __init__(self, near_duplicate_threshold: float = 0.85) -> None:
        self.messages: dict[str, IndexedMessage] = {}
        self.postings: dict[str, set[str]] = defaultdict(set)
        self._shingles: dict[str, set[str]] = {}
        self._by_digest: dict[str, str] = {}
        self.threshold = near_duplicate_threshold

    def add(self, channel: str, msg: dict[str, Any], source: str) -> IndexedMessage:
        key = f"{channel.lower()}/{msg.get('id') or msg.get('post')}"
        text = msg.get("text") or ""
        date = None
        if msg.get("date"):
            try:
                date = datetime.fromisoformat(str(msg["date"]).replace("Z", "+00:00"))
                if date.tzinfo is None:
                    date = date.replace(tzinfo=UTC)
            except ValueError:
                date = None
        normalized = " ".join(tokens(text))
        digest = hashlib.sha256(normalized.encode()).hexdigest()[:16] if normalized else ""
        media = msg.get("media") or []
        item = IndexedMessage(
            key=key,
            channel=channel,
            text=text,
            url=msg.get("url") or "",
            date=date,
            views=msg.get("views"),
            media=media if isinstance(media, list) else [str(media)],
            source=source,
            entities=extract_entities(text, msg.get("links")),
            digest=digest,
            extra={k: msg.get(k) for k in ("forwarded_from", "author_signature", "forwards") if msg.get(k) is not None},
        )
        if key in self.messages:
            return self.messages[key]
        if digest and digest in self._by_digest:
            item.duplicate_of = self._by_digest[digest]
        elif digest:
            sh = shingles(text)
            for other_key, other in self._shingles.items():
                if jaccard(sh, other) >= self.threshold:
                    item.duplicate_of = other_key
                    break
            self._shingles[key] = sh
            self._by_digest[digest] = key
        self.messages[key] = item
        for tok in (
            set(tokens(text))
            | {f"#{h}" for h in item.entities["hashtags"]}
            | {f"@{m}" for m in item.entities["mentions"]}
        ):
            self.postings[tok].add(key)
        return item

    def search(self, query: str) -> list[str]:
        terms = [t if t.startswith(("#", "@")) else t.lower() for t in query.split()]
        terms = [t.lower() for t in terms if t]
        if not terms:
            return list(self.messages)
        sets = [self.postings.get(t, set()) for t in terms]
        return sorted(set.intersection(*sets)) if sets else []

    def filter_dates(self, keys: list[str], start: datetime | None, end: datetime | None) -> list[str]:
        out = []
        for key in keys:
            date = self.messages[key].date
            if date is None:
                if start is None and end is None:
                    out.append(key)
                continue
            if start and date < start:
                continue
            if end and date > end:
                continue
            out.append(key)
        return out

    def rank(self, keys: list[str], terms: list[str], now: datetime | None = None) -> list[IndexedMessage]:
        now = now or datetime.now(tz=UTC)
        n = max(1, len(self.messages))
        ranked = []
        for key in keys:
            msg = self.messages[key]
            toks = (
                tokens(msg.text)
                + [f"@{m}" for m in msg.entities["mentions"]]
                + [f"#{h}" for h in msg.entities["hashtags"]]
            )
            tf_idf = 0.0
            for term in terms:
                t = term.lower()
                tf = toks.count(t)
                if tf:
                    df = len(self.postings.get(t, ())) or 1
                    tf_idf += (1 + math.log(tf)) * math.log(1 + n / df)
            age_days = (now - msg.date).total_seconds() / 86400 if msg.date else 365
            recency = 1 / (1 + max(0.0, age_days) / 30)
            popularity = math.log10(1 + (msg.views or 0)) / 7
            msg.score = round(tf_idf + 0.5 * recency + 0.3 * popularity - (0.5 if msg.duplicate_of else 0), 4)
            ranked.append(msg)
        ranked.sort(key=lambda m: -m.score)
        return ranked
