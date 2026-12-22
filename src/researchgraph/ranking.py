"""Deterministic scoring on frozen evidence. No acquisition, clock or storage access."""

import json
import re
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from typing import Protocol
from uuid import UUID

from pydantic import Field, PositiveInt

from .batches import FrozenBatch
from .config import Ranking, Settings, Text, Topic
from .keywords import normalize, token_pattern
from .schemas import PaperSnapshot, Record


class Coefficients(Record):
    title: Decimal
    abstract: Decimal
    phrase: Decimal
    topic: Decimal
    freshness: Decimal


class KeywordHit(Record):
    term: str
    weight: Decimal
    T: int
    A: int
    P: int
    topics: tuple[str, ...]
    points: Decimal


class TopicHit(Record):
    name: str
    weight: Decimal


class Breakdown(Record):
    coefficients: Coefficients
    keywords: tuple[KeywordHit, ...]
    topics: tuple[TopicHit, ...]
    M: Decimal
    F: Decimal
    age_seconds: Decimal | None
    window_seconds: Decimal
    future_publication: bool
    topic_points: Decimal
    freshness_points: Decimal
    reason: Text


class ScoredPaper(Record):
    run_id: UUID
    paper: PaperSnapshot
    position: PositiveInt
    score_units: int = Field(ge=0, le=2**63 - 1)
    breakdown: Breakdown

    @property
    def score(self) -> Decimal:
        return Decimal(f"{self.score_units}e-4")


class RankedBatch(Record):
    run_id: UUID
    ranker_version: Text
    top_k: PositiveInt
    scores: tuple[ScoredPaper, ...]

    min_score: Decimal = Decimal(0)
    required_topics: tuple[str, ...] = ()

    @property
    def recommendations(self) -> tuple[ScoredPaper, ...]:
        """Filter before taking K, even when all coefficients are zero."""
        return tuple(
            row
            for row in self.scores
            if row.breakdown.keywords
            and row.score >= self.min_score
            and (
                not self.required_topics
                or any(t.name in self.required_topics for t in row.breakdown.topics)
            )
        )[: self.top_k]


def filters(batch: FrozenBatch, version: str) -> tuple[Decimal, tuple[str, ...]]:
    """Reconstruct selection policy without changing historical score rows."""
    if version != "keyword-v3":
        return Decimal(0), ()
    cfg = json.loads(batch.config_json)["research"]
    required = ()
    if cfg.get("require_core"):
        required = tuple(t["name"] for t in cfg["topics"] if t.get("role", "core") == "core")
    return Decimal(str(cfg.get("min_score", 0))), required


class Ranker(Protocol):
    def rank(self, batch: FrozenBatch) -> RankedBatch:
        """Return one position and a reproducible explanation for every member."""
        ...


def _seconds(delta: timedelta) -> Decimal:
    return Decimal(delta // timedelta(microseconds=1)) / 1_000_000


_SCORE_CONTEXT = Context(prec=60, rounding=ROUND_HALF_UP)


def _units(detail: Breakdown) -> int:
    """Round once, using the same decimal context for scoring and verification."""
    total = detail.topic_points + detail.freshness_points
    total += sum(hit.points for hit in detail.keywords)
    return int((total * 10000).to_integral_value(rounding=ROUND_HALF_UP))


class _Pattern:
    def __init__(self, term: str):
        self.pattern = re.compile(token_pattern(term))
        self.multi = " " in term

    def match(self, title: str, abstract: str) -> tuple[int, int, int]:
        t = int(bool(self.pattern.search(title)))
        a = int(bool(self.pattern.search(abstract)))
        return t, a, int(self.multi and (t or a))


def _reason(
    hits: tuple[KeywordHit, ...], topic: Decimal, freshness: Decimal, future: bool
) -> str:
    parts = []
    for hit in hits:
        fields = "、".join(
            name for name, yes in (("标题", hit.T), ("摘要", hit.A), ("连续短语", hit.P)) if yes
        )

        parts.append(f"{fields}命中「{hit.term}」+{hit.points:f}（{'、'.join(hit.topics)}）")
    if hits:
        parts.append(f"主题 +{topic:f}，新近度 +{freshness:.4f}")
    else:
        parts.append("没有符合主题条件的关键词命中，不推荐")
    if future:
        parts.append("首版时间晚于批次启动时间，新近度为零")
    return "。".join(parts)


class _Rules:
    """Compile the frozen vocabulary once per batch, independently of paper order."""

    def __init__(self, topics: list[Topic], ranking: Ranking):
        self.coefficients = Coefficients(
            **{
                key: Decimal(str(value))
                for key, value in ranking.model_dump(exclude={"keyword_weights"}).items()
            }
        )
        self.weights = {
            normalize(k): Decimal(str(v)) for k, v in ranking.keyword_weights.items()
        }
        self.topics = [
            (
                TopicHit(name=t.name, weight=Decimal(str(t.weight))),
                {normalize(k) for k in t.keywords},
                [{normalize(k) for k in group} for group in t.match_all],
            )
            for t in sorted(topics, key=lambda t: normalize(t.name))
        ]
        terms = {term for _, keys, _ in self.topics for term in keys}
        self.patterns = {term: _Pattern(term) for term in sorted(terms) if term}

    def explain(self, paper: PaperSnapshot, as_of: datetime, window: Decimal) -> Breakdown:
        """Gate each topic separately, then count the union of eligible terms once."""
        title, abstract = normalize(paper.title or ""), normalize(paper.abstract or "")
        matches = {
            k: flags
            for k, pattern in self.patterns.items()
            if any(flags := pattern.match(title, abstract))
        }
        owners: dict[str, list[str]] = defaultdict(list)
        topics = []
        for topic, terms, groups in self.topics:
            found = terms & matches.keys()
            if not found or (groups and not any(group <= found for group in groups)):
                continue
            topics.append(topic)
            for key in found:
                owners[key].append(topic.name)

        # Gate topics before deduplicating nested phrases and their topic bonuses.
        nested = {
            key
            for key in owners
            if any(key != other and f" {key} " in f" {other} " for other in owners)
        }
        for key in nested:
            del owners[key]
        active = {name for names in owners.values() for name in names}
        topics = [topic for topic in topics if topic.name in active]
        c = self.coefficients
        keywords = []
        for key in sorted(owners):
            t, a, p = matches[key]
            weight = self.weights.get(key, Decimal(1))
            points = weight * (c.title * t + c.abstract * a + c.phrase * p)
            keywords.append(
                KeywordHit(
                    term=key,
                    weight=weight,
                    T=t,
                    A=a,
                    P=p,
                    topics=tuple(owners[key]),
                    points=points,
                )
            )

        age = _seconds(as_of - paper.published_at) if paper.published_at else None
        remaining = (
            window - age if keywords and age is not None and 0 <= age < window else Decimal(0)
        )
        m = sum((topic.weight for topic in topics), Decimal(0))
        future = age is not None and age < 0
        topic_points = c.topic * m
        freshness_points = c.freshness * remaining / window
        hits = tuple(keywords)
        return Breakdown(
            coefficients=c,
            keywords=hits,
            topics=tuple(topics),
            M=m,
            F=remaining / window,
            age_seconds=age,
            window_seconds=window,
            future_publication=future,
            topic_points=topic_points,
            freshness_points=freshness_points,
            reason=_reason(hits, topic_points, freshness_points, future),
        )


def _order(paper: PaperSnapshot, units: int) -> tuple[int, bool, timedelta, str, str]:
    date = paper.published_at
    reverse_date = datetime.max.replace(tzinfo=UTC) - date if date else timedelta()
    return -units, date is None, reverse_date, paper.source, paper.paper_id


class KeywordRanker:
    version = "keyword-v3"

    def rank(self, batch: FrozenBatch) -> RankedBatch:
        """Use the actual frozen window and clock, rounding only the final total."""
        if batch.status not in {"fetched", "ranked"} or batch.coverage in {"pending", "failed"}:
            raise ValueError("batch has no usable collection")
        spec = batch.spec
        settings = Settings.model_validate_json(batch.config_json)
        rules = _Rules(settings.research.topics, settings.ranking)
        rows = []
        with localcontext(_SCORE_CONTEXT):
            window = _seconds(spec.window_end - spec.window_start)
            for member in batch.members:
                if member.run_id != spec.run_id:
                    raise ValueError("member belongs to another run")
                detail = rules.explain(member.paper, spec.started_at, window)
                rows.append((member.paper, _units(detail), detail))
        rows.sort(key=lambda row: _order(row[0], row[1]))
        minimum, required = filters(batch, self.version)
        return RankedBatch(
            min_score=minimum,
            required_topics=required,
            run_id=spec.run_id,
            ranker_version=self.version,
            top_k=settings.research.top_k,
            scores=tuple(
                ScoredPaper(
                    run_id=spec.run_id,
                    paper=paper,
                    position=i,
                    score_units=units,
                    breakdown=detail,
                )
                for i, (paper, units, detail) in enumerate(rows, 1)
            ),
        )


def _verify_keyword_v3(batch: FrozenBatch, result: RankedBatch) -> None:
    """Compare every field with evidence, including compensating edits to subtotals."""
    settings = Settings.model_validate_json(batch.config_json)
    rules = _Rules(settings.research.topics, settings.ranking)
    spec = batch.spec
    window = _seconds(spec.window_end - spec.window_start)
    for row in result.scores:
        expected = rules.explain(row.paper, spec.started_at, window)
        if row.breakdown != expected:
            raise ValueError("keyword breakdown disagrees with frozen evidence")


ScoreValidator = Callable[[FrozenBatch, RankedBatch], None]
SCORE_VALIDATORS: dict[str, ScoreValidator] = {KeywordRanker.version: _verify_keyword_v3}


def validate_new_scores(batch: FrozenBatch, result: RankedBatch) -> RankedBatch:
    """Check a first write only. Historical replay never calls an algorithm validator."""
    # model_copy(update=...) bypasses Pydantic validation, including nested types.
    checked = RankedBatch.model_validate(result.model_dump(warnings=False))
    if checked != result:
        raise ValueError("ranking contains noncanonical data")
    verify = SCORE_VALIDATORS.get(checked.ranker_version)
    if verify is None:
        raise ValueError("unregistered ranker version")
    with localcontext(_SCORE_CONTEXT):
        verify(batch, checked)
        previous = None
        for row in checked.scores:
            if row.score_units != _units(row.breakdown):
                raise ValueError("score_units disagrees with breakdown")
            key = _order(row.paper, row.score_units)
            if previous is not None and key < previous:
                raise ValueError("incorrect score or tie-break order")
            previous = key
    return checked
