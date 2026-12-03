"""Entity resolution: links entity keys (``tg:<id>``, ``tg:@name``, ``github:<login>`` ...) into clusters."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from teleint.core.models import Finding, Status


class UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def target_keys(target: str, identity: dict[str, Any]) -> set[str]:
    keys = set()
    if identity.get("username"):
        keys.add(f"tg:@{identity['username'].lower()}")
    if identity.get("id"):
        keys.add(f"tg:{identity['id']}")
    if target.isdigit():
        keys.add(f"tg:{target}")
    else:
        keys.add(f"tg:@{target.lower()}")
    return keys


def resolve_entities(findings: list[Finding], target: str, identity: dict[str, Any]) -> dict[str, Any]:
    """Only Telegram-native links (same platform, Confirmed or Observed identity fields) merge entities."""
    uf = UnionFind()
    tkeys = target_keys(target, identity)
    anchor = sorted(tkeys)[0]
    for key in tkeys:
        uf.union(anchor, key)
    for f in findings:
        if not f.entity:
            continue
        uf.find(f.entity)
        if f.entity.startswith("tg:") and f.status in (Status.CONFIRMED, Status.OBSERVED):
            if f.field == "username" and isinstance(f.value, str):
                uf.union(f.entity, f"tg:@{f.value.lower()}")
            if f.field == "numeric_id" and f.value is not None and f.module == "telegram_user":
                uf.union(f.entity, f"tg:{f.value}")
    clusters: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"keys": set(), "sources": set(), "findings": 0, "statuses": set()}
    )
    for f in findings:
        if not f.entity:
            continue
        root = uf.find(f.entity)
        c = clusters[root]
        c["keys"].add(f.entity)
        c["sources"].add(f.source)
        c["findings"] += 1
        c["statuses"].add(f.status.value)
    target_root = uf.find(anchor)
    entities = []
    for root, c in clusters.items():
        platform = sorted(c["keys"])[0].split(":", 1)[0]
        entities.append(
            {
                "id": root,
                "keys": sorted(c["keys"]),
                "platform": platform,
                "is_target": root == target_root,
                "sources": sorted(c["sources"]),
                "findings": c["findings"],
                "statuses": sorted(c["statuses"]),
            }
        )
    entities.sort(key=lambda e: (not e["is_target"], -e["findings"]))
    return {"entities": entities, "target_root": target_root, "resolver": uf}
