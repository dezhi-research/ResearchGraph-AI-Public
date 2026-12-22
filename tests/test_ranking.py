"""A08 deterministic ranking from synthetic, frozen input only."""

import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from itertools import permutations
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest

from researchgraph.batches import Candidate, CollectionResult, FrozenBatch, Member
from researchgraph.collectors import ArxivCollector, collect_batch
from researchgraph.config import Settings, load_settings
from researchgraph.ranking import KeywordRanker, RankedBatch, Ranker
from researchgraph.schemas import PaperSnapshot, RunSpec
from researchgraph.storage import SQLiteRepository

NOW = datetime(2026, 1, 10, tzinfo=UTC)
DAY = timedelta(days=1)
TERM = "graph domain adaptation"


def config() -> Settings:
    return Settings.model_validate(
        {
            "research": {
                "topics": [
                    {"name": "Alpha", "keywords": [TERM]},
                    {"name": "Beta", "keywords": [TERM], "role": "auxiliary"},
                ],
                "top_k": 2,
            },
            "ranking": {"keyword_weights": {TERM: 1.5}},
        }
    )


def paper(
    key: str,
    title: str | None = TERM,
    abstract: str | None = None,
    published: datetime | None = NOW - DAY,
    source: str = "demo",
) -> PaperSnapshot:
    return PaperSnapshot(
        source=source,
        paper_id=key,
        version_no=1,
        title=title,
        abstract=abstract,
        published_at=published,
        fetched_at=NOW,
    )


def freeze(*papers: PaperSnapshot, settings: Settings | None = None) -> FrozenBatch:
    spec = RunSpec(
        source="demo",
        started_at=NOW,
        window_start=NOW - 2 * DAY,
        window_end=NOW,
        query_hash="fictional",
    )
    data, digest = (settings or config()).snapshot()
    members = tuple(
        Member(run_id=spec.run_id, paper=p, observed_at=NOW, discovery_kind="new")
        for p in papers
    )
    return FrozenBatch(spec, "fetched", "complete", members, {}, digest, data, NOW)


def test_hand_calculation_10_0000() -> None:
    ranker: Ranker = KeywordRanker()
    result = ranker.rank(freeze(paper("A")))
    (row,) = result.scores
    detail = row.breakdown
    (hit,) = detail.keywords
    assert (hit.term, hit.weight, hit.T, hit.A, hit.P) == (TERM, Decimal("1.5"), 1, 0, 1)
    c = detail.coefficients
    assert (c.title, c.abstract, c.phrase, c.topic, c.freshness) == (3, 1, 2, 1, 1)
    assert hit.points == Decimal("1.5") * (3 + 2)
    assert hit.topics == ("Alpha", "Beta")
    assert detail.M == detail.topic_points == 2
    assert detail.age_seconds * 2 == detail.window_seconds == 172800
    assert detail.F == detail.freshness_points == Decimal("0.5")
    assert hit.points + detail.topic_points + detail.freshness_points == Decimal("10.0000")
    assert row.score_units == 100000 and str(row.score) == "10.0000"
    assert row.position == 1 and result.recommendations == (row,)
    assert all(word in detail.reason for word in ("标题", TERM, "Alpha", "Beta"))


@pytest.mark.parametrize(
    ("title", "abstract", "flags"),
    [
        ("ＧＲＡＰＨ‑Domain \t ADAPTATION", None, (1, 0, 1)),
        ("domain other graph adaptation", None, None),
        ("graph domain", "adaptation", None),
        ("graphs domain adaptation", "graph domain adaptations", None),
        (None, None, None),
        (None, "adaptation domain graph", None),
        (TERM + " " + TERM, TERM.upper(), (1, 1, 1)),
    ],
)
def test_fields_and_repetition(title, abstract, flags) -> None:
    batch = freeze(paper("a", title, abstract))
    result = KeywordRanker().rank(batch)
    (row,) = result.scores
    assert row.paper.title == title and row.paper.abstract == abstract
    if flags is None:
        assert not row.breakdown.keywords and not result.recommendations
        assert row.score_units == row.breakdown.F == row.breakdown.M == 0
        assert "不推荐" in row.breakdown.reason
    else:
        (hit,) = row.breakdown.keywords
        assert flags == (hit.T, hit.A, hit.P)
        assert hit.points == Decimal("1.5") * (3 * hit.T + hit.A + 2 * hit.P)


def test_symbols_boundaries_and_continuous_text() -> None:
    settings = Settings.model_validate(
        {"research": {"topics": [{"name": "Language", "keywords": ["C++", "星系", "café"]}]}}
    )
    result = KeywordRanker().rank(
        freeze(
            paper("1", "C++ in 星系团, CAFÉ"),
            paper("2", "XC++ caféine C++17"),
            settings=settings,
        )
    )
    assert [k.term for k in result.scores[0].breakdown.keywords] == ["c++", "café", "星系"]
    assert not any(k.P for k in result.scores[0].breakdown.keywords)
    assert result.scores[1].score_units == 0


def test_combination_gates_only_its_topic_and_shared_term_counts_once() -> None:
    settings = Settings.model_validate(
        {
            "research": {
                "topics": [
                    {
                        "name": "A",
                        "keywords": ["star-map", "dust", "moon", "sky"],
                        "weight": 2.5,
                        "role": "auxiliary",
                        "match_all": [["Star Map", "dust"], ["sky", "moon"]],
                    },
                    {"name": "B", "keywords": ["STAR MAP"], "weight": 1.25},
                ]
            },
            "ranking": {
                "keyword_weights": {"STAR-map": 1.2},
                "title": 2,
                "abstract": 4,
                "phrase": 3,
                "topic": 0.4,
                "freshness": 0.2,
            },
        }
    )
    result = KeywordRanker().rank(
        freeze(
            paper("a", "star map star-map", "dust"),
            paper("b", "star map moon"),
            paper("c", "sky moon"),
            paper("d", "dust"),
            settings=settings,
        )
    )
    rows = {r.paper.paper_id: r for r in result.scores}
    a = rows["a"].breakdown
    assert [(k.term, k.topics, k.points) for k in a.keywords] == [
        ("dust", ("A",), 4),
        ("star map", ("A", "B"), 6),
    ]
    assert Decimal("3.75") == a.M and a.topic_points == Decimal("1.5")
    assert rows["a"].score == Decimal("11.6000")
    (shared,) = rows["b"].breakdown.keywords
    assert shared.topics == ("B",) and rows["b"].score == Decimal("6.6")
    assert Decimal("2.5") == rows["c"].breakdown.M
    assert rows["d"].score_units == 0


@pytest.mark.parametrize(
    ("published", "expected", "future"),
    [
        (None, 0, False),
        (NOW + DAY, 0, True),
        (NOW, 1, False),
        (NOW - 2 * DAY, 0, False),
        (NOW - 3 * DAY, 0, False),
        (NOW - DAY / 2, Decimal("0.75"), False),
    ],
)
def test_freshness_uses_started_at_and_actual_window(published, expected, future) -> None:
    batch = freeze(paper("a", published=published))
    spec = batch.spec.model_copy(
        update={"window_start": NOW - 5 * DAY, "window_end": NOW - 3 * DAY}
    )
    (row,) = KeywordRanker().rank(replace(batch, spec=spec, finished_at=NOW + DAY)).scores
    assert expected == row.breakdown.F
    assert row.breakdown.future_publication == future
    assert ("晚于" in row.breakdown.reason) == future


def test_half_up_only_once_and_caller_precision_cannot_change_score() -> None:
    settings = config()
    settings.ranking.keyword_weights = {TERM: 1.000005}
    settings.ranking.topic = 0.0000125
    settings.ranking.freshness = 0
    with localcontext() as ctx:
        ctx.prec = 4
        (row,) = KeywordRanker().rank(freeze(paper("a"), settings=settings)).scores
    assert row.breakdown.keywords[0].points == Decimal("5.000025")
    assert row.breakdown.topic_points == Decimal("0.000025")
    assert row.score_units == 50001


def test_ties_and_permutations() -> None:
    settings = config()
    settings.ranking.freshness = 0
    batch = freeze(
        paper("z", source="a"),
        paper("a", source="b"),
        paper("a", source="a"),
        paper("d", published=None),
        paper("e", published=NOW - DAY + timedelta(microseconds=1)),
        settings=settings,
    )
    ranker = KeywordRanker()
    expected = ranker.rank(batch)
    assert [(r.paper.source, r.paper.paper_id) for r in expected.scores] == [
        ("demo", "e"),
        ("a", "a"),
        ("a", "z"),
        ("b", "a"),
        ("demo", "d"),
    ]
    for order in permutations(batch.members):
        assert ranker.rank(replace(batch, members=order)) == expected


def test_top_k_filters_hits_before_limiting_even_at_zero_weight() -> None:
    settings = config()
    for field in ("title", "abstract", "phrase", "topic", "freshness"):
        setattr(settings.ranking, field, 0)
    batch = freeze(paper("a", "noise"), paper("b"), paper("c", None), settings=settings)
    result = KeywordRanker().rank(batch)
    assert [row.score_units for row in result.scores] == [0, 0, 0]
    assert [row.paper.paper_id for row in result.recommendations] == ["b"]


@pytest.fixture
def repo(tmp_path: Path) -> SQLiteRepository:
    store = SQLiteRepository(tmp_path / "rank.db")
    store.initialize()
    return store


def collect(
    repo: SQLiteRepository,
    *papers: PaperSnapshot,
    settings: Settings | None = None,
    coverage: str = "complete",
    now: datetime = NOW,
) -> UUID:
    spec = RunSpec(
        source="demo",
        started_at=now,
        window_start=now - 2 * DAY,
        window_end=now,
        query_hash="fictional",
    )
    run_id = repo.begin(spec, settings or config())
    observations = tuple(Candidate(run_id=run_id, paper=p, observed_at=now) for p in papers)
    repo.save_batch(run_id, CollectionResult(observations, coverage, now))
    return run_id


def test_atom_to_ranked_batch_and_history(repo: SQLiteRepository) -> None:
    body = (Path(__file__).parent / "fixtures/synthetic.xml").read_bytes()
    settings = Settings.model_validate(
        {"research": {"topics": [{"name": "History", "keywords": ["synthetic history"]}]}}
    )
    now = datetime(1999, 1, 2, tzinfo=UTC)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body))
    with ArxivCollector(
        transport=transport,
        clock=lambda: now,
        monotonic=lambda: 0,
        wait=lambda _: pytest.fail("unexpected wait"),
    ) as collector:
        stats = collect_batch(repo, collector, settings, now)
    batch = repo.load_batch(stats.run_id)
    result = KeywordRanker().rank(batch)
    repo.save_scores(stats.run_id, result)
    (row,) = repo.load_scores(stats.run_id).recommendations
    assert (row.paper.paper_id, row.paper.version_no) == ("hep-th/9901001", 3)
    assert row.score_units == 68571
    assert repo.load_batch(stats.run_id).diagnostics == batch.diagnostics
    after = batch.spec.model_copy(
        update={
            "started_at": now + 10 * DAY,
            "window_start": now + 3 * DAY,
            "window_end": now + 10 * DAY,
        }
    )
    assert repo.history(after, 1).targets[0].paper_id == row.paper.paper_id


def test_fictional_example_saves_all_and_replays_after_settings_and_version_change(
    repo: SQLiteRepository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "current.yaml"
    path.write_text(config().model_dump_json(), encoding="utf-8")
    run = collect(
        repo,
        paper("A"),
        paper("B", None, "adaptation domain graph"),
        paper("C", "unrelated"),
        paper("D", published=None),
        settings=load_settings(path),
    )
    path.write_text(
        "research: {topics: [{name: Other, keywords: [unrelated]}]}", encoding="utf-8"
    )
    assert load_settings(path) != config()
    with pytest.raises(ValueError):
        repo.load_scores(run)
    result = KeywordRanker().rank(repo.load_batch(run))
    assert [(r.paper.paper_id, str(r.score)) for r in result.scores] == [
        ("A", "10.0000"),
        ("D", "9.5000"),
        ("B", "0.0000"),
        ("C", "0.0000"),
    ]
    assert result.recommendations == result.scores[:2]
    repo.save_scores(run, result)
    later = paper("A", "unrelated").model_copy(
        update={"version_no": 2, "fetched_at": NOW + DAY}
    )
    collect(repo, later, settings=load_settings(path), now=NOW + DAY)
    reopened = SQLiteRepository(repo.path)
    batch = reopened.load_batch(run)
    assert batch.status == "ranked" and batch.ranker_version == "keyword-v3"
    assert batch.members[0].paper.version_no == 1
    assert KeywordRanker().rank(batch) == result
    monkeypatch.setattr(KeywordRanker, "rank", lambda *_: pytest.fail("unexpected recompute"))
    assert reopened.load_scores(run) == result
    with reopened.transaction() as db:
        rows = db.execute(
            "SELECT position,score_units,typeof(score_units) FROM paper_scores "
            "WHERE run_id=? ORDER BY position",
            (str(run),),
        ).fetchall()
        assert rows == [(r.position, r.score_units, "integer") for r in result.scores]
        db.execute("""CREATE TRIGGER no_repeat BEFORE UPDATE ON collection_runs
                      BEGIN SELECT RAISE(ABORT,'write on replay'); END""")
    reopened.save_scores(run, result)
    with pytest.raises(ValueError, match="frozen"):
        reopened.save_scores(run, result.model_copy(update={"ranker_version": "v2"}))
    with pytest.raises(ValueError, match="frozen"):
        changed = result.scores[0].model_copy(update={"score_units": 10})
        reopened.save_scores(
            run, result.model_copy(update={"scores": (changed, *result.scores[1:])})
        )
    assert reopened.load_scores(run) == result


@pytest.mark.parametrize("coverage", ["complete", "partial", "truncated"])
def test_empty_fetched_is_rankable_and_coverage_preserved(
    repo: SQLiteRepository, coverage: str
) -> None:
    run = collect(repo, coverage=coverage)
    result = KeywordRanker().rank(repo.load_batch(run))
    assert result.scores == result.recommendations == ()
    repo.save_scores(run, result)
    repo.save_scores(run, result)
    assert repo.load_batch(run).coverage == coverage
    assert repo.load_scores(run) == result


def test_open_failed_and_unknown_run_cannot_be_ranked(repo: SQLiteRepository) -> None:
    run = repo.begin(freeze().spec, config())
    empty = RankedBatch(run_id=run, ranker_version="keyword-v1", top_k=2, scores=())
    for status in ("collecting", "failed"):
        batch = repo.load_batch(run)
        assert batch.status == status
        with pytest.raises(ValueError):
            KeywordRanker().rank(batch)
        with pytest.raises(ValueError):
            repo.save_scores(run, empty)
        with pytest.raises(ValueError):
            repo.load_scores(run)
        if status == "collecting":
            repo.fail_batch(run)
    with pytest.raises(KeyError):
        repo.save_scores(uuid4(), empty)
    with pytest.raises(KeyError):
        repo.load_scores(uuid4())


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "duplicate",
        "gap",
        "tie",
        "version",
        "content",
        "source",
        "run",
        "row_run",
        "top_k",
    ],
)
def test_refuse_invalid_bindings(repo: SQLiteRepository, fault: str) -> None:
    run = collect(repo, paper("A"), paper("B"))
    other = collect(repo, paper("A"), paper("B"))
    result = KeywordRanker().rank(repo.load_batch(run))
    first, second = result.scores
    wrong_paper = {
        "version": {"version_no": 2},
        "content": {"title": "correction"},
        "source": {"source": "another"},
    }
    if fault in wrong_paper:
        second = second.model_copy(
            update={"paper": second.paper.model_copy(update=wrong_paper[fault])}
        )
    elif fault == "duplicate":
        second = second.model_copy(update={"paper": first.paper})
    elif fault in {"gap", "tie"}:
        second = second.model_copy(update={"position": 3 if fault == "gap" else 1})
    elif fault == "row_run":
        second = KeywordRanker().rank(repo.load_batch(other)).scores[1]
    elif fault == "run":
        result = KeywordRanker().rank(repo.load_batch(other))
    elif fault == "top_k":
        result = result.model_copy(update={"top_k": 3})
    rows = (first,) if fault == "missing" else (first, second)
    with pytest.raises(ValueError):
        repo.save_scores(run, result.model_copy(update={"scores": rows}))
    batch = repo.load_batch(run)
    assert batch.status == "fetched" and batch.ranker_version is None
    with repo.transaction() as db:
        assert db.execute("SELECT count(*) FROM paper_scores").fetchone() == (0,)


@pytest.mark.parametrize(
    "event",
    [
        "BEFORE INSERT ON paper_scores WHEN NEW.position=2",
        "BEFORE UPDATE OF status ON collection_runs WHEN NEW.status='ranked'",
    ],
)
def test_interrupted_ranking_is_atomic_and_retryable(
    repo: SQLiteRepository, event: str
) -> None:
    run = collect(repo, paper("A"), paper("B"))
    batch = repo.load_batch(run)
    result = KeywordRanker().rank(batch)
    with repo.transaction() as db:
        db.execute(f"""CREATE TRIGGER stop_score {event}
                     BEGIN SELECT RAISE(ABORT, 'test interruption'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="test interruption"):
        repo.save_scores(run, result)
    assert repo.load_batch(run) == batch
    with repo.transaction() as db:
        assert db.execute("SELECT count(*) FROM paper_scores").fetchone() == (0,)
        db.execute("DROP TRIGGER stop_score")
    repo.save_scores(run, result)
    assert repo.load_scores(run) == result


def test_core_gate_and_nested_phrases_roundtrip(repo: SQLiteRepository) -> None:
    cfg = load_settings()
    cfg.research.top_k = 1
    run = collect(
        repo,
        paper("heat", "Heat risk", "A graph for hidden dynamic analysis and transfer."),
        paper("aux", "Temporal graph learning and negative transfer", "Graph recommendation"),
        paper("core", "Dynamic-graph link prediction"),
        settings=cfg,
    )
    result = KeywordRanker().rank(repo.load_batch(run))
    assert result.scores[0].paper.paper_id == "aux"
    assert result.scores[-1].score_units == 0
    (chosen,) = result.recommendations
    assert chosen.paper.paper_id == "core"
    assert [h.term for h in chosen.breakdown.keywords] == ["dynamic graph link prediction"]
    assert chosen.breakdown.M == 3
    with pytest.raises(ValueError, match="selection policy"):
        repo.save_scores(run, result.model_copy(update={"required_topics": ()}))
    repo.save_scores(run, result)
    assert repo.load_scores(run) == result


@pytest.mark.parametrize(("minimum", "count"), [(6.0, 1), (6.0001, 0)])
def test_min_score_inclusive_and_no_padding(minimum, count):
    settings = load_settings()
    settings.research.min_score = minimum
    result = KeywordRanker().rank(
        freeze(paper("a", None, "Temporal link prediction", None), settings=settings)
    )
    assert result.scores[0].score == 6
    assert len(result.recommendations) == count


def test_invalid_selection_policy():
    data = config().model_dump(mode="json")
    data["research"]["min_score"] = -1
    with pytest.raises(ValueError):
        Settings.model_validate(data)
    data["research"].update(min_score=0, require_core=True)
    data["research"]["topics"][0]["role"] = "auxiliary"
    with pytest.raises(ValueError, match="core"):
        Settings.model_validate(data)
