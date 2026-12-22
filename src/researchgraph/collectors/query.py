"""Deterministic arXiv searches, with window-independent query identity."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from ..batches import History
from ..config import Settings
from ..keywords import normalize, token_pattern
from ..schemas import RunSpec


def _literal(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _clause(keyword: str) -> str:
    literal = _literal(keyword)
    return f"(ti:{literal} OR abs:{literal})"


def _split(
    keywords: tuple[str, ...], categories: tuple[str, ...], spec: RunSpec, limit: int
) -> tuple[str, ...]:
    start = spec.window_start.replace(second=0, microsecond=0)
    end = spec.window_end.replace(second=0, microsecond=0)
    if end < spec.window_end:
        end += timedelta(minutes=1)
    suffix = f" AND submittedDate:[{start:%Y%m%d%H%M} TO {end:%Y%m%d%H%M}]"
    if categories:
        suffix = " AND (" + " OR ".join("cat:" + c for c in categories) + ")" + suffix
    groups = []
    current = ""
    for word in keywords:
        part = _clause(word)
        trial = current + " OR " + part if current else part
        if len(urlencode({"search_query": "(" + trial + ")" + suffix})) > limit:
            if (
                not current
                or len(urlencode({"search_query": "(" + part + ")" + suffix})) > limit
            ):
                raise ValueError("single keyword or categories exceed query byte limit")
            groups.append("(" + current + ")" + suffix)
            trial = part
        current = trial
    return (*groups, "(" + current + ")" + suffix)


@dataclass(frozen=True)
class QueryPlan:
    spec: RunSpec
    queries: tuple[str, ...]
    terms: tuple[str, ...]
    categories: tuple[str, ...]
    max_results: int
    page_size: int
    revisit_limit: int
    interval: float
    timeout: float
    retries: int
    history: History = History()

    def matches(self, title: str | None, abstract: str | None) -> bool:
        """Check the contiguous phrase locally, with literal, unweighted terms."""
        for field in (title, abstract):
            if not field:
                continue
            text = normalize(field)
            for term in self.terms:
                if re.search(token_pattern(term), text):
                    return True
        return False

    @classmethod
    def build(
        cls,
        settings: Settings,
        now: datetime,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        query_bytes: int = 6000,
    ) -> "QueryPlan":
        """Freeze search conditions independently of paging, ranking and observation time."""
        if (start is None) != (end is None):
            raise ValueError("supply both start and end")
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        now = now.astimezone(UTC)
        settings = Settings.model_validate(settings.model_dump(mode="json"))
        research, options = settings.research, settings.collection
        words = tuple(
            sorted({normalize(k) for topic in research.topics for k in topic.keywords})
        )
        categories = tuple(sorted(set(research.categories)))
        identity = json.dumps(["arxiv:ti-abs:v3", words, categories], ensure_ascii=False)
        spec = RunSpec(
            source="arxiv",
            started_at=now,
            window_end=end or now,
            window_start=start or now - timedelta(days=research.lookback_days),
            query_hash=hashlib.sha256(identity.encode()).hexdigest(),
        )
        return cls(
            spec,
            _split(words, categories, spec, query_bytes),
            words,
            categories,
            research.max_results,
            options.page_size,
            min(options.revisit_limit, research.max_results - 1),
            options.min_interval_seconds,
            options.timeout_seconds,
            options.max_retries,
        )
