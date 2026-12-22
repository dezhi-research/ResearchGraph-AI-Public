"""Review regressions for canonical terms and the ranking write boundary."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from uuid import UUID

import pytest

from researchgraph.batches import Candidate, CollectionResult, FrozenBatch
from researchgraph.collectors import QueryPlan
from researchgraph.config import Settings, normalize
from researchgraph.ranking import SCORE_VALIDATORS, KeywordRanker, RankedBatch
from researchgraph.schemas import PaperSnapshot
from researchgraph.storage import SQLiteRepository

NOW = datetime(2026, 1, 10, tzinfo=UTC)
TERM = "dynamic graph"
DASH = "dynamic‑graph"


def settings(*words: str, weights=None, groups=None) -> Settings:
    return Settings.model_validate(
        {
            "research": {
                "topics": [{"name": "Lab", "keywords": list(words), "match_all": groups or []}]
            },
            "ranking": {"keyword_weights": weights or {}},
        }
    )


@pytest.fixture
def repo(tmp_path: Path) -> SQLiteRepository:
    db = SQLiteRepository(tmp_path / "contract.db")
    db.initialize()
    return db


def fetched(repo: SQLiteRepository, config: Settings, titles: list[str]) -> FrozenBatch:
    plan = QueryPlan.build(config, NOW)
    run = repo.begin(plan.spec, config)
    members = tuple(
        Candidate(
            run_id=run,
            observed_at=NOW,
            paper=PaperSnapshot(
                source="arxiv",
                paper_id=str(i),
                title=title,
                published_at=NOW - timedelta(days=3.5),
                fetched_at=NOW,
            ),
        )
        for i, title in enumerate(titles)
    )
    repo.save_batch(run, CollectionResult(members, "complete", NOW))
    return repo.load_batch(run)


@pytest.mark.parametrize("dash", list("-‐‑‒–—―−﹣－"))
def test_normalization_and_query_fingerprint(repo: SQLiteRepository, dash: str) -> None:
    word = f"ＤＹＮＡＭＩＣ{dash}Graph"
    assert normalize(word) == TERM
    cfg = settings(word, weights={"Dynamic\tGRAPH": 2})
    plan = QueryPlan.build(cfg, NOW)
    plain = QueryPlan.build(settings(TERM), NOW)
    assert plan.spec.query_hash == plain.spec.query_hash and plan.queries == plain.queries
    assert 'ti:"dynamic graph"' in plan.queries[0]
    old = json.dumps(["arxiv:ti-abs:v1", [TERM], []], ensure_ascii=False)
    assert plain.spec.query_hash != hashlib.sha256(old.encode()).hexdigest()
    titles = [TERM, word, "dynamic   graph", "dynamic graphs"]
    result = KeywordRanker().rank(fetched(repo, cfg, titles))
    hits = {r.paper.title for r in result.recommendations}
    assert hits == {t for t in titles if plan.matches(t, None)} == set(titles[:3])
    assert all(r.breakdown.keywords[0].weight == 2 for r in result.recommendations)


@pytest.mark.parametrize("variant", [DASH, "dynamic‐graph", "ＤＹＮＡＭＩＣ　graph"])
def test_collision_rejected_before_overwrite(variant: str) -> None:
    with pytest.raises(ValueError, match="unique"):
        settings("dynamic-graph", variant)
    with pytest.raises(ValueError, match="unique"):
        settings(TERM, weights={"dynamic-graph": 1, variant: 9})
    with pytest.raises(ValueError, match="unique"):
        settings(TERM, "stars", groups=[[TERM, variant]])


def test_single_nonbreaking_hyphen_and_mixed_group_references(repo: SQLiteRepository) -> None:
    cfg = settings(DASH)
    assert QueryPlan.build(cfg, NOW).matches(TERM, None)
    assert KeywordRanker().rank(fetched(repo, cfg, [TERM])).recommendations
    cfg = settings(DASH, "dust", groups=[["Dynamic-Graph", "ＤＵＳＴ"]], weights={TERM: 3})
    result = KeywordRanker().rank(fetched(repo, cfg, [TERM, TERM + " DUST"]))
    (row,) = result.recommendations
    assert row.paper.paper_id == "1"
    assert {k.term: k.weight for k in row.breakdown.keywords} == {TERM: 3, "dust": 1}


@pytest.mark.parametrize(
    ("word", "hit", "miss"),
    [
        ("C++", "Ｃ＋＋ guide", "C++17"),
        ("C#", "using C#", "XC#"),
        ("星系", "本地星系团", "本地星云"),
        ("graph", "(Graph)", "autograph"),
        ("café", "CAFÉ", "caféine"),
        ("Straße", "STRASSE", "Strassen"),
    ],
)
def test_query_and_rank_boundaries(
    repo: SQLiteRepository, word: str, hit: str, miss: str
) -> None:
    cfg = settings(word)
    plan = QueryPlan.build(cfg, NOW)
    assert plan.matches(None, hit) and not plan.matches(None, miss)
    result = KeywordRanker().rank(fetched(repo, cfg, [miss, hit]))
    assert [r.paper.title for r in result.recommendations] == [hit]


def test_legacy_snapshot_and_ranking_are_read_only(repo: SQLiteRepository, monkeypatch) -> None:
    sql = (Path(__file__).parent / "fixtures/keyword_v1.sql").read_text(encoding="utf-8")
    with repo.transaction() as db:
        db.executescript(sql)
    run = UUID(int=1)
    batch = repo.load_batch(run)
    assert batch.ranker_version == "keyword-v1" and batch.status == "ranked"
    cfg = repo.load_settings(run)
    assert cfg.snapshot() == (batch.config_json, batch.config_hash)
    assert cfg.ranking.keyword_weights == {"dynamic-graph": 1, DASH: 9}
    monkeypatch.setattr(KeywordRanker, "rank", lambda *_: pytest.fail("recomputed old ranking"))
    old = repo.load_scores(run)
    assert old.ranker_version == "keyword-v1" and old.scores[0].score_units == 470000
    repo.save_scores(run, old)
    assert repo.load_batch(run) == batch and repo.load_scores(run) == old
    with pytest.raises(ValueError, match="unique"):
        repo.begin(QueryPlan.build(settings(TERM), NOW).spec, cfg)
    with pytest.raises(ValueError, match="unique"):
        QueryPlan.build(cfg, NOW)
    new = QueryPlan.build(settings(TERM), NOW + timedelta(days=10))
    assert not repo.history(new.spec, 1).targets


def valid(repo: SQLiteRepository, titles: list[str]) -> RankedBatch:
    cfg = Settings.model_validate(
        {
            "research": {
                "topics": [
                    {"name": "Alpha", "keywords": [TERM]},
                    {"name": "Beta", "keywords": [TERM]},
                ]
            },
            "ranking": {"keyword_weights": {TERM: 1.5}},
        }
    )
    return KeywordRanker().rank(fetched(repo, cfg, titles))


def reject_then_retry(repo: SQLiteRepository, valid: RankedBatch, invalid: RankedBatch) -> None:
    run = valid.run_id
    before = repo.load_batch(run)
    with pytest.raises(ValueError):
        repo.save_scores(run, invalid)
    assert repo.load_batch(run) == before
    with repo.transaction() as db:
        assert db.execute(
            "SELECT count(*) FROM paper_scores WHERE run_id=?", (str(run),)
        ).fetchone() == (0,)
    with localcontext() as ctx:
        ctx.prec = 3
        repo.save_scores(run, valid)
    repo.save_scores(run, valid)
    assert repo.load_scores(run) == valid


@pytest.mark.parametrize(
    "units", [1, -1, 2**63, 1.0, True, Decimal("NaN"), Decimal("Infinity")]
)
def test_bad_score_units(repo: SQLiteRepository, units) -> None:
    result = valid(repo, [TERM, TERM])
    a, b = result.scores
    assert b.score_units == 100000
    altered = b.model_copy(update={"score_units": units})
    reject_then_retry(repo, result, result.model_copy(update={"scores": (a, altered)}))


@pytest.mark.parametrize(
    ("part", "value"),
    [
        ("keyword", "1"),
        ("keyword", "NaN"),
        ("keyword", "-1"),
        ("keyword", "Infinity"),
        ("topic_points", "1"),
        ("freshness_points", "0.4"),
        ("M", "1"),
        ("F", "1"),
        ("age_seconds", "0"),
        ("window_seconds", "-1"),
        ("offset", "1"),
    ],
)
def test_broken_breakdown(repo: SQLiteRepository, part: str, value: str) -> None:
    result = valid(repo, [TERM, TERM])
    a, b = result.scores
    detail = b.breakdown
    if part == "keyword":
        hit = detail.keywords[0].model_copy(update={"points": Decimal(value)})
        changes = {"keywords": (hit,)}
    elif part == "offset":
        changes = {"topic_points": Decimal("1"), "freshness_points": Decimal("1.5")}
    else:
        changes = {part: Decimal(value)}
    bad = b.model_copy(update={"breakdown": detail.model_copy(update=changes)})
    reject_then_retry(repo, result, result.model_copy(update={"scores": (a, bad)}))


@pytest.mark.parametrize("second", ["noise", TERM])
def test_swapped_positions_even_if_contiguous(repo: SQLiteRepository, second: str) -> None:
    result = valid(repo, [TERM, second])
    a, b = result.scores
    swapped = (b.model_copy(update={"position": 1}), a.model_copy(update={"position": 2}))
    reject_then_retry(repo, result, result.model_copy(update={"scores": swapped}))


def test_persist_half_up_despite_ambient_precision(repo: SQLiteRepository) -> None:
    cfg = settings(TERM, weights={TERM: 1.00001})
    batch = fetched(repo, cfg, [TERM])
    result = KeywordRanker().rank(batch)
    with localcontext() as ctx:
        ctx.prec = 3
        repo.save_scores(result.run_id, result)
    assert repo.load_scores(result.run_id).scores[0].score_units == 65001


def test_version_dispatch_is_only_for_first_write(repo: SQLiteRepository, monkeypatch) -> None:
    result = valid(repo, [TERM])
    custom = result.model_copy(update={"ranker_version": "example-v1"})
    with pytest.raises(ValueError, match="unregistered"):
        repo.save_scores(result.run_id, custom)
    calls = []
    monkeypatch.setitem(
        SCORE_VALIDATORS, "example-v1", lambda batch, _: calls.append(batch.spec.run_id)
    )
    repo.save_scores(result.run_id, custom)
    assert calls == [result.run_id]
    monkeypatch.delitem(SCORE_VALIDATORS, "example-v1")
    assert repo.load_scores(result.run_id) == custom
    repo.save_scores(result.run_id, custom)


def test_reject_self_consistent_but_invented_weight(repo: SQLiteRepository) -> None:
    result = valid(repo, [TERM])
    row = result.scores[0]
    hit = row.breakdown.keywords[0].model_copy(
        update={"weight": Decimal(2), "points": Decimal(10)}
    )
    detail = row.breakdown.model_copy(update={"keywords": (hit,)})
    forged = row.model_copy(update={"breakdown": detail, "score_units": 125000})
    reject_then_retry(repo, result, result.model_copy(update={"scores": (forged,)}))
