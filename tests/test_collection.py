"""A04–A06: fictional Atom and a fully simulated request lane."""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from researchgraph.batches import CollectionResult, Diagnostics
from researchgraph.collectors import ArxivCollector, QueryPlan, collect_batch
from researchgraph.collectors.atom import FeedError, parse_atom
from researchgraph.config import Settings
from researchgraph.storage import SQLiteRepository

NOW = datetime(2026, 1, 8, 12, 0, 15, tzinfo=UTC)
DAY = timedelta(days=1)
A, B, C, D = (f"2512.0000{i}" for i in range(1, 5))


def entry(
    key: str,
    version: str = "v1",
    when: datetime | None = NOW - DAY,
    category: str = "cs.LG",
    title: str = "synthetic",
) -> str:
    published = f"<published>{when.isoformat()}</published>" if when else ""
    return (
        f"<entry><id>https://arxiv.org/abs/{key}{version}</id><title>{title}</title>"
        f'<category term="{category}"/>{published}</entry>'
    )


def feed(*entries: str, total: int | None = None) -> bytes:
    count = len(entries) if total is None else total
    return (
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:o="http://a9.com/-/spec/opensearch/1.1/">'
        f"<o:totalResults>{count}</o:totalResults>{''.join(entries)}</feed>"
    ).encode()


def settings(*words: str, cap: int = 5, page: int = 2, revisit: int = 1) -> Settings:
    return Settings.model_validate(
        {
            "research": {
                "topics": [{"name": "lab", "keywords": list(words) or ["synthetic"]}],
                "categories": ["cs.LG"],
                "max_results": cap,
                "top_k": 1,
            },
            "collection": {"page_size": page, "max_retries": 2, "revisit_limit": revisit},
        }
    )


class Simulation:
    """Pass all requests through a scripted transport with an advancing virtual clock."""

    def __init__(self, *responses: object, now: datetime = NOW, limit: int = 100000):
        self.elapsed = 0.0
        self.requests: list[httpx.Request] = []
        self.times: list[float] = []
        self.responses = iter(responses)
        self.collector = ArxivCollector(
            transport=httpx.MockTransport(self.handle),
            clock=lambda: now + timedelta(seconds=self.elapsed),
            monotonic=lambda: self.elapsed,
            wait=self.wait,
            jitter=lambda: 0,
            max_bytes=limit,
        )

    def wait(self, seconds: float) -> None:
        self.elapsed += seconds

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.times.append(self.elapsed)
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        if isinstance(response, httpx.Response):
            return response
        return httpx.Response(200, content=response)

    def run(self, plan: QueryPlan):
        with self.collector as collector:
            return collector.collect(plan)


def test_fixture() -> None:
    page = parse_atom((Path(__file__).parent / "fixtures/synthetic.xml").read_bytes(), NOW)
    assert page.raw_count == page.total == 3
    old, unknown, invalid = page.papers
    assert (old.paper_id, old.version_no, old.doi) == ("hep-th/9901001", 3, None)
    assert old.title == "Synthetic history"
    assert old.authors == ("A. Example", "乙")
    assert old.categories == ("hep-th", "cs.LG")
    assert old.abstract == " Evidence & details.\nLeave this line intact. "
    assert old.published_at == datetime(1999, 1, 1, tzinfo=UTC)
    assert old.updated_at.year == 2001 and old.fetched_at == NOW
    assert str(old.pdf_url) == "https://arxiv.org/pdf/hep-th/9901001v3"
    assert unknown.doi == "10.0000/example"
    assert unknown.abstract is unknown.version_no is unknown.published_at is None
    assert invalid.paper_id == "0901.0123" and page.invalid_dates == 2
    assert invalid.updated_at is invalid.published_at is None


@pytest.mark.parametrize(
    "body",
    [
        b"<error>bad</error>",
        b"<feed",
        b"\xff",
        b"<!DOCTYPE feed>" + feed(),
        b'<!ENTITY x "unsafe">' + feed(),
        ("<!DOCTYPE feed>" + feed().decode()).encode("utf-16"),
        feed("<entry><id>http://arxiv.org/api/errors#bad</id></entry>"),
        feed("<entry><title>Error</title></entry>"),
        feed().replace(b"<o:", b"<title>Error</title><o:"),
        feed(entry(A), "<entry><id>not-a-paper</id><title>eRrOr</title></entry>"),
        feed(entry(A), entry(B, title="Error").replace("<id>", '<id xmlns="urn:foreign">')),
        feed(
            entry(A).replace(
                "</entry>", '<error xmlns="http://arxiv.org/schemas/atom"/></entry>'
            )
        ),
        feed().replace(b"<o:", b"<id>https://arxiv.org/api/errors#bad</id><o:"),
    ],
)
def test_invalid_feed_is_not_empty_success(body: bytes) -> None:
    with pytest.raises(FeedError):
        parse_atom(body, NOW)
    result = Simulation(body).run(QueryPlan.build(settings(), NOW))
    assert result.coverage == "failed" and result.diagnostics.pages == 0


@pytest.mark.parametrize("title", ["Error", "ERROR", "eRrOr", "error"])
def test_error_title_is_a_paper(title: str) -> None:
    old = "hep-th/9901001"
    body = feed(entry(A, title=title), entry(B), entry(old, "", title=title))
    result = Simulation(body).run(QueryPlan.build(settings("error", "synthetic", page=3), NOW))
    assert result.coverage == "complete" and not result.diagnostics.errors
    assert {m.paper.paper_id: m.paper.title for m in result.observations} == {
        A: title,
        B: "synthetic",
        old: title,
    }


def test_body_limit() -> None:
    result = Simulation(feed(entry(A)), limit=100).run(QueryPlan.build(settings(), NOW))
    assert result.diagnostics.errors == ["body_limit"]


def test_same_field_matching_and_unicode() -> None:
    plan = QueryPlan.build(settings("temporal graph", "星系", "C++"), NOW)
    assert plan.matches("Temporal-graph", None)
    assert not plan.matches(None, "A graph with temporal information")
    assert plan.matches("星系团", None)
    assert plan.matches("C++", None)
    assert not plan.matches("temporal", "graph")
    assert not plan.matches("temporal biography", None)
    response = feed(
        entry(A, title="Temporal"),
        entry(B, title="unrelated").replace(
            "</entry>", "<summary>temporal graph</summary></entry>"
        ),
    )
    result = Simulation(response).run(plan)
    assert [m.paper.paper_id for m in result.observations] == [B]
    assert result.diagnostics.unmatched == 1


@pytest.mark.parametrize(
    "body",
    [
        feed(total=1),
        feed(entry("not-an-id")),
        feed('<entry xmlns="urn:other"/>'),
        feed().replace(b"<o:", b'<error xmlns="urn:other"/><o:'),
    ],
)
def test_unusable_page_cannot_advance_coverage(body: bytes) -> None:
    result = Simulation(body).run(QueryPlan.build(settings(), NOW))
    assert result.coverage == "failed" and not result.observations
    assert result.diagnostics.groups[0]["status"] == "failed"


def test_long_retry_after_stops_remaining_groups() -> None:
    plan = QueryPlan.build(settings("alpha", "beta"), NOW, query_bytes=140)
    sim = Simulation(httpx.Response(429, headers={"Retry-After": "86400"}))
    result = sim.run(plan)
    assert sim.times == [0] and result.coverage == "failed"
    assert set(result.diagnostics.errors) == {"retry_after_exceeds_budget"}


def test_query_identity_and_literal_encoding() -> None:
    data = settings('a" OR cat:* & 100% + b', "temporal graph")
    plan = QueryPlan.build(data, NOW)
    sim = Simulation(feed())
    sim.run(plan)
    url = sim.requests[0].url
    assert url.host == "export.arxiv.org" and url.path == "/api/query"
    query = parse_qs(url.query.decode())["search_query"][0]
    assert query == plan.queries[0]
    # The canonical v3 query casefolds the literal while retaining escaping.
    assert 'ti:"a\\" or cat:* & 100% + b"' in query
    assert 'abs:"a\\" or cat:* & 100% + b"' in query
    assert 'abs:"temporal graph"' in query
    assert 'abs:"temporal" AND abs:"graph"' not in query
    assert "cat:cs.LG" in query and "[202601011200 TO 202601081201]" in query
    assert url.params["sortBy"] == "submittedDate" and url.params["sortOrder"] == "descending"
    data.research.topics[0].weight = 99
    data.research.lookback_days = 2
    assert QueryPlan.build(data, NOW + DAY).spec.query_hash == plan.spec.query_hash
    data.research.categories = []
    assert QueryPlan.build(data, NOW).spec.query_hash != plan.spec.query_hash
    with pytest.raises(ValueError):
        QueryPlan.build(data, NOW, start=NOW - DAY)


def test_raw_offsets_boundaries_categories_and_duplicates() -> None:
    start = NOW - 7 * DAY
    sim = Simulation(
        feed(entry(A, when=start), entry(C, when=NOW), total=6),
        feed(entry(A, when=start), entry(B, when=None), total=6),
        feed(entry(B, category="cs.IR"), entry(D), total=6),
    )
    result = sim.run(QueryPlan.build(settings(), NOW))
    assert [r.url.params["start"] for r in sim.requests] == ["0", "2", "4"]
    assert [c.paper.paper_id for c in result.observations] == [D, A]
    assert result.coverage == "complete"
    d = result.diagnostics
    assert d.missing_published == d.outside_window == d.wrong_category == d.duplicates == 1
    assert sim.times == [0, 3, 6]


def test_bad_identity_is_quarantined_and_counted() -> None:
    sim = Simulation(feed(entry("not-an-id"), entry(A), total=3), feed(entry(B), total=3))
    result = sim.run(QueryPlan.build(settings(), NOW))
    assert sim.requests[1].url.params["start"] == "2"
    assert result.diagnostics.invalid_ids == 1 and result.coverage == "partial"
    assert {x.paper.paper_id for x in result.observations} == {A, B}


def test_split_search_stable_merge() -> None:
    plan = QueryPlan.build(settings("alpha", "beta", cap=2), NOW, query_bytes=140)
    assert len(plan.queries) == 2
    a = feed(entry(C, title="alpha beta"), entry(A, title="alpha"))
    b = feed(entry(B, title="beta"), entry(C, title="alpha beta"))
    for responses in ((a, b), (b, a)):
        result = Simulation(*responses).run(plan)
        assert [c.paper.paper_id for c in result.observations] == [A, B]
        assert result.coverage == "truncated" and len(result.diagnostics.groups) == 2
    with pytest.raises(ValueError, match="limit"):
        QueryPlan.build(settings("x" * 300), NOW, query_bytes=120)


def test_truncation_and_exact_limit() -> None:
    plan = QueryPlan.build(settings(cap=1, page=1), NOW)
    assert Simulation(feed(entry(A))).run(plan).coverage == "complete"
    assert Simulation(feed(entry(A), total=2)).run(plan).coverage == "truncated"


def test_source_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("researchgraph.collectors.arxiv.SOURCE_LIMIT", 2)
    result = Simulation(feed(entry(A), entry(B), total=4)).run(QueryPlan.build(settings(), NOW))
    assert (
        result.coverage == "truncated"
        and result.diagnostics.groups[0]["reason"] == "source_limit"
    )


@pytest.mark.parametrize(
    "retry", ["8", format_datetime(NOW + timedelta(seconds=8), usegmt=True)]
)
def test_shared_retry_lane(retry: str) -> None:
    sim = Simulation(
        httpx.Response(429, headers={"Retry-After": retry}),
        httpx.ReadTimeout("test"),
        feed(entry(A), total=2),
        httpx.Response(503),
        feed(entry(B), total=2),
    )
    result = sim.run(QueryPlan.build(settings(page=1), NOW))
    assert result.coverage == "complete" and result.diagnostics.retries == 3
    assert sim.times == [0, 8, 11, 14, 17]


@pytest.mark.parametrize("failure", [httpx.ConnectError("test"), httpx.Response(500)])
def test_bounded_failure(failure: object) -> None:
    sim = Simulation(failure, failure, failure)
    result = sim.run(QueryPlan.build(settings(), NOW))
    assert result.coverage == "failed" and sim.times == [0, 3, 6]


def test_partial_400_and_repeat() -> None:
    plan = QueryPlan.build(settings(page=1), NOW)
    page = feed(entry(A), total=2)
    for second, reason in [(httpx.Response(400), "http_400"), (page, "repeated_page")]:
        sim = Simulation(page, second)
        result = sim.run(plan)
        assert result.coverage == "partial" and result.diagnostics.errors == [reason]
        assert len(result.observations) == 1 and sim.times == [0, 3]
    assert Simulation(feed()).run(plan).coverage == "complete"


def run_sim(repo: SQLiteRepository, sim: Simulation, config: Settings):
    with sim.collector as collector:
        stats = collect_batch(repo, collector, config, collector.clock())
    return repo.load_batch(stats.run_id)


def test_rotation_and_capacity_return(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "test.db")
    repo.initialize()
    config = settings(cap=2)
    run_sim(repo, Simulation(feed(entry(A), entry(B))), config)
    later = NOW + 9 * DAY
    window = feed(entry(C, when=later - DAY), entry(D, when=later - DAY))
    sim = Simulation(feed(entry(A)), window, now=later)
    batch = run_sim(repo, sim, config)
    assert sim.requests[0].url.params["id_list"] == A
    assert len(batch.members) == 2 and batch.diagnostics["pending"] == 1
    assert batch.coverage == "complete" and batch.diagnostics["counts"] == {"new": 2}
    assert len(batch.diagnostics["gaps"]) == 1
    sim = Simulation(
        httpx.Response(429, headers={"Retry-After": "6"}),
        feed(entry(B, "v2")),
        window,
        now=later + DAY,
    )
    batch = run_sim(repo, sim, config)
    assert sim.requests[0].url.params["id_list"] == B
    assert sim.times == [0, 6, 9] and batch.coverage == "truncated"
    assert batch.diagnostics["counts"] == {"revised": 1, "seen": 1}
    assert [(m.paper.paper_id, m.via) for m in batch.members] == [(B, "revisit"), (C, "window")]
    assert batch.diagnostics["checks"][B]["status"] == "ok"
    assert config.collection.revisit_limit == 1
    assert QueryPlan.build(settings(cap=1), later).revisit_limit == 0


def test_coverage_gap_and_recovery(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "test.db")
    repo.initialize()
    config = settings(page=1, revisit=0)
    empty = run_sim(repo, Simulation(feed()), config)
    assert (empty.status, empty.coverage) == ("fetched", "complete")
    bad = run_sim(repo, Simulation(httpx.Response(400), now=NOW + 7 * DAY), config)
    assert (bad.status, bad.coverage) == ("failed", "failed")
    assert "counts" not in bad.diagnostics
    next_plan = QueryPlan.build(config, NOW + 14 * DAY)
    gap = repo.history(next_plan.spec, 0).gaps
    assert gap == (
        (
            NOW.isoformat(timespec="microseconds"),
            (NOW + 7 * DAY).isoformat(timespec="microseconds"),
        ),
    )
    broken = Simulation(
        feed(entry(A, when=NOW), total=2), httpx.Response(400), now=NOW + 7 * DAY
    )
    partial = run_sim(repo, broken, config)
    assert (partial.status, partial.coverage) == ("fetched", "partial")
    assert repo.history(next_plan.spec, 0).gaps == gap
    limited = Simulation(feed(entry(A, when=NOW), total=2), now=NOW + 7 * DAY)
    truncated = run_sim(repo, limited, settings(cap=1, page=1, revisit=0))
    assert truncated.coverage == "truncated"
    assert repo.history(next_plan.spec, 0).gaps == gap
    sim = Simulation(feed(entry(A, when=NOW)), now=NOW + 10 * DAY)
    with sim.collector as collector:
        retry = collect_batch(
            repo, collector, config, collector.clock(), start=NOW, end=NOW + 7 * DAY
        )
    assert retry.coverage == "complete" and retry.counts == {"seen": 1}
    assert repo.history(next_plan.spec, 0).gaps == ()
    assert repo.load_batch(bad.spec.run_id) == bad


def test_revisit_failed_and_query_isolation(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "test.db")
    repo.initialize()
    config = settings()
    run_sim(repo, Simulation(feed(entry(A), entry(B))), config)
    later = NOW + 10 * DAY
    assert not repo.history(QueryPlan.build(settings("other"), later).spec, 1).targets
    result = run_sim(repo, Simulation(feed(), feed(), now=later), config)
    assert result.coverage == "partial" and result.diagnostics["pending"] == 2
    # A failed. Re-queue it behind untouched B, then let it recover on the next turn.
    assert repo.history(QueryPlan.build(config, later + DAY).spec, 1).targets[0].paper_id == B
    other = run_sim(repo, Simulation(feed(entry(B)), feed(), now=later + DAY), config)
    assert other.coverage == "complete" and other.diagnostics["pending"] == 1
    retry = Simulation(feed(entry(A, "v2")), feed(), now=later + 2 * DAY)
    recovered = run_sim(repo, retry, config)
    assert retry.requests[0].url.params["id_list"] == A
    assert recovered.coverage == "complete" and recovered.diagnostics["counts"] == {
        "revised": 1
    }
    assert repo.load_batch(result.spec.run_id) == result


def test_persistent_failure_does_not_starve_another_paper(tmp_path: Path) -> None:
    path = tmp_path / "rotation.db"
    repo = SQLiteRepository(path)
    repo.initialize()
    config = settings()
    original = run_sim(repo, Simulation(feed(entry(B), entry(A))), config)
    order = []
    for i in range(4):
        now = NOW + (10 + i) * DAY
        repo = SQLiteRepository(path)
        # A is never available. B always returns its unchanged snapshot.
        key = repo.history(QueryPlan.build(config, now).spec, 1).targets[0].paper_id
        sim = Simulation(feed() if key == A else feed(entry(B)), feed(), now=now)
        batch = run_sim(repo, sim, config)
        order.append(sim.requests[0].url.params["id_list"])
        assert not batch.members
        if key == A:
            assert batch.coverage == "partial" and batch.diagnostics["pending"] == 2
            assert "revisit_unavailable" in batch.diagnostics["errors"]
        else:
            assert batch.coverage == "complete" and batch.diagnostics["pending"] == 1
    assert order == [A, B, A, B]
    assert repo.load_batch(original.spec.run_id) == original


def test_failed_batches_rotate_groups_without_advancing_coverage(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "groups.db")
    repo.initialize()
    config = settings(page=4, revisit=2)
    run_sim(repo, Simulation(feed(*(entry(key) for key in (D, C, B, A)))), config)
    for i, pair in enumerate([(A, B), (C, D)] * 2):
        now = NOW + (i + 1) * 7 * DAY
        sim = Simulation(httpx.Response(400), httpx.Response(400), now=now)
        batch = run_sim(repo, sim, config)
        assert sim.requests[0].url.params["id_list"] == ",".join(pair)
        assert batch.status == batch.coverage == "failed"
        assert "counts" not in batch.diagnostics and "http_400" in batch.diagnostics["errors"]
        assert batch.diagnostics["pending"] == 4
        assert all(c["status"] != "ok" for c in batch.diagnostics["checks"].values())
    history = repo.history(QueryPlan.build(config, NOW + 35 * DAY).spec, 2)
    assert history.gaps == (
        (
            NOW.isoformat(timespec="microseconds"),
            (NOW + 28 * DAY).isoformat(timespec="microseconds"),
        ),
    )


def test_revisit_attempt_and_success_are_independent(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "times.db")
    repo.initialize()
    config = settings()
    run_sim(repo, Simulation(feed(entry(A))), config)
    last_success = None
    for i, available in enumerate([False, False, True, False, True]):
        now = NOW + (10 + i) * DAY
        sim = Simulation(feed(entry(A)) if available else feed(), feed(), now=now)
        batch = run_sim(repo, sim, config)
        if available:
            last_success = now
        check = batch.diagnostics["checks"][A]
        assert check["last_attempt_at"] == check["at"] == now.isoformat()
        assert check["last_success_at"] == (last_success.isoformat() if last_success else None)
        assert check["status"] == ("ok" if available else "missing")
        assert batch.diagnostics["pending"] == int(not available)
        assert batch.coverage == ("complete" if available else "partial")


def test_disabled_revisit_preserves_pending(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "disabled.db")
    repo.initialize()
    config = settings(revisit=0)
    run_sim(repo, Simulation(feed(entry(A), entry(B))), config)
    sim = Simulation(feed(), now=NOW + 10 * DAY)
    batch = run_sim(repo, sim, config)
    assert len(sim.requests) == 1 and "id_list" not in sim.requests[0].url.params
    assert batch.diagnostics["pending"] == 2 and not batch.diagnostics["checks"]
    assert batch.coverage == "complete"


def test_legacy_checks_and_equal_timestamps_rotate(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "legacy.db")
    repo.initialize()
    config = settings()
    run_sim(repo, Simulation(feed(entry(A), entry(B))), config)
    now = NOW + 10 * DAY
    for key, status in [(A, "ok"), (B, "missing"), (A, "missing")]:
        spec = QueryPlan.build(config, now).spec
        assert repo.history(spec, 1).targets[0].paper_id == key
        checks = Diagnostics(checks={key: {"at": now.isoformat(), "status": status}})
        coverage = "complete" if status == "ok" else "partial"
        repo.save_batch(repo.begin(spec, config), CollectionResult((), coverage, now, checks))
    history = repo.history(QueryPlan.build(config, now + DAY).spec, 2)
    assert [target.paper_id for target in history.targets] == [B, A]
    b, a = history.targets
    assert b.last_success_at is None and a.last_success_at == now
    assert a.last_attempt_at == b.last_attempt_at == now


def test_interruption_does_not_hold_database_lock(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "test.db")
    repo.initialize()

    class Broken:
        def collect(self, plan: QueryPlan):
            self.run_id = plan.spec.run_id
            with repo.transaction() as db:
                assert db.execute("SELECT status FROM collection_runs").fetchone() == (
                    "collecting",
                )
            raise RuntimeError("Authorization: Bearer fake-leak")

    broken = Broken()
    with pytest.raises(RuntimeError):
        collect_batch(repo, broken, settings(), NOW)
    batch = repo.load_batch(broken.run_id)
    assert batch.status == batch.coverage == "failed"
    assert "fake-leak" not in str(batch.diagnostics)


def test_versions_and_duplicates_across_pages(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "versions.db")
    repo.initialize()
    sim = Simulation(
        feed(entry(A, "v2"), entry(B), total=4), feed(entry(A, "v1"), entry(B), total=4)
    )
    batch = run_sim(repo, sim, settings())
    assert batch.members[0].paper.version_no == 2
    assert batch.members[1].paper.fetched_at == NOW
    assert batch.members[1].observed_at == NOW + timedelta(seconds=3)
    assert batch.diagnostics["counts"] == {"new": 2}
    with repo.transaction() as db:
        assert db.execute("SELECT count(*) FROM paper_versions").fetchone() == (3,)
        first, last = db.execute(
            "SELECT first_seen_at,last_seen_at FROM papers WHERE paper_id=?", (B,)
        ).fetchone()
        assert datetime.fromisoformat(first) == NOW
        assert datetime.fromisoformat(last) == NOW + timedelta(seconds=3)


def test_total_must_not_silently_disappear() -> None:
    last = feed().replace(b"<o:totalResults>0</o:totalResults>", b"")
    sim = Simulation(feed(entry(A), total=3), last)
    result = sim.run(QueryPlan.build(settings(page=1), NOW))
    assert result.coverage == "partial"
    assert result.diagnostics.errors == ["premature_empty"]


def test_shared_limiter_across_runs_and_failed_count(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "empty.db")
    repo.initialize()
    sim = Simulation(httpx.Response(400, text="api_key=never-save"), feed())
    with sim.collector as client:
        failed = collect_batch(repo, client, settings(), NOW)
        empty = collect_batch(repo, client, settings(), NOW)
    assert failed.counts is None and empty.counts == {}
    assert "never-save" not in str(repo.load_batch(failed.run_id).diagnostics)
    assert sim.times == [0, 3]


def test_explicit_window_utc_minute_and_subsecond_boundaries() -> None:
    start = datetime.fromisoformat("2026-01-01T08:00:01.500000+08:00")
    end = datetime.fromisoformat("2026-01-01T08:01:00+08:00")
    plan = QueryPlan.build(settings(page=4), NOW, start=start, end=end)
    assert "[202601010000 TO 202601010001]" in plan.queries[0]
    tick = timedelta(microseconds=1)
    result = Simulation(
        feed(
            entry(A, when=start - tick),
            entry(B, when=start),
            entry(C, when=end - tick),
            entry(D, when=end),
        )
    ).run(plan)
    assert [c.paper.paper_id for c in result.observations] == [C, B]
