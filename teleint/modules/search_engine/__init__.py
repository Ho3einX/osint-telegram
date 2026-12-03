"""Search integration layer: query templates, pagination, deduplication and relevance scoring.

Backed by official APIs only (Google Custom Search JSON API, SearXNG JSON API). No result page is scraped.
"""

from teleint.modules.search_engine.service import (
    QUERY_TEMPLATES,
    SearchHit,
    SearchService,
    build_queries,
    canonical_url,
    extract_tme_links,
    score_hit,
)

__all__ = [
    "QUERY_TEMPLATES",
    "SearchHit",
    "SearchService",
    "build_queries",
    "canonical_url",
    "extract_tme_links",
    "score_hit",
]
