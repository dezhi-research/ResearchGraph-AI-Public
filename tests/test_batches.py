"""A07 historical identity and transaction boundaries, using disposable files."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from researchgraph.batches import Candidate, CollectionResult, content_hash
from researchgraph.collectors import QueryPlan
from researchgraph.config import load_settings
from researchgraph.schemas import PaperSnapshot
from researchgraph.storage import SQLiteRepository

NOW = datetime(2026, 1, 8, tzinfo=UTC)
DAY = timedelta(days=1)


@pytest.fixture
def repo(tmp_path: Path) -> SQLiteRepository:
    store = SQLiteRepository(tmp_path / "demo.db")
    store.initialize()
    return store


def paper(key: str, version: int | None, title: str = "example") -> PaperSnapshot:
    return PaperSnapshot(
        source="arxiv",
        paper_id=key,
        version_no=version,
        title=title,
        authors=("First", "Second"),
        categories=("cs.AI", "cs.LG"),
        published_at=NOW - 4 * DAY,
        updated_at=NOW - 2 * DAY,
        fetched_at=NOW,
    )


def prepare(repo: SQLiteRepository, day: int, *items: PaperSnapshot):
    now = NOW + day * DAY
    config = load_settings()
    spec = QueryPlan.build(config, now).spec
    run_id = repo.begin(spec, config)
    candidates = tuple(
        Candidate(
            run_id=run_id,
            paper=p.model_copy(update={"fetched_at": now}),
            observed_at=now + timedelta(seconds=1),
        )
        for p in items
    )
    return run_id, CollectionResult(candidates, "complete", now + timedelta(seconds=2))


def test_r1_to_r4(repo: SQLiteRepository) -> None:
    a1, a2, b = paper("A", 1), paper("A", 2), paper("B", 1)
    r1 = repo.save_batch(*prepare(repo, 0, a1, a1, b))
    before = repo.load_batch(r1.run_id)
    r2 = repo.save_batch(*prepare(repo, 1, a2, b))
    r3 = repo.save_batch(*prepare(repo, 2, a2, b))
    assert r1.counts == {"new": 2}
    assert r2.counts == {"revised": 1, "seen": 1} and r2.counts.get("new", 0) == 0
    assert r3.counts == {"seen": 2}
    with repo.transaction() as db:
        assert db.execute("SELECT count(*) FROM papers").fetchone() == (2,)
        assert db.execute("SELECT count(*) FROM paper_versions").fetchone() == (3,)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    r4 = repo.save_batch(*prepare(repo, 3, a1))
    assert r4.counts == {"older": 1}
    assert repo.load_batch(r1.run_id) == before
    assert before.members[0].paper.version_no == 1
    old = SQLiteRepository(repo.path).load_batch(r4.run_id).members[0]
    assert old.paper == a1
    assert old.observed_at == NOW + 3 * DAY + timedelta(seconds=1)
    assert (
        old.paper.published_at < old.paper.updated_at < old.paper.fetched_at < old.observed_at
    )


@pytest.mark.parametrize("number", [1, None])
def test_correction_is_not_a_revision(repo: SQLiteRepository, number: int | None) -> None:
    a = paper("A", number)
    changed = paper("A", number, "corrected")
    r1 = repo.save_batch(*prepare(repo, 0, a))
    r2 = repo.save_batch(*prepare(repo, 1, changed))
    assert r2.counts == {"metadata_changed": 1}
    assert repo.load_batch(r1.run_id).members[0].paper.title == "example"
    assert repo.load_batch(r2.run_id).members[0].paper.version_no == number
    assert repo.save_batch(*prepare(repo, 2, changed)).counts == {"seen": 1}


def test_hash_excludes_clock_and_order_preserves_authorship() -> None:
    a = paper("A", 1)
    same = a.model_copy(
        update={
            "published_at": None,
            "updated_at": NOW,
            "fetched_at": NOW + DAY,
            "categories": tuple(reversed(a.categories)),
            "title": "  example  ",
        }
    )
    assert content_hash(a) == content_hash(same)
    assert content_hash(a) != content_hash(
        a.model_copy(update={"authors": ("Second", "First")})
    )


def test_selection_and_closed_batch(repo: SQLiteRepository) -> None:
    old, new = paper("A", 1), paper("A", 2)
    run_id, result = prepare(repo, 0, new, old, paper("A", None))
    repo.save_batch(run_id, result)
    batch = repo.load_batch(run_id)
    assert len(batch.members) == 1 and batch.members[0].paper.version_no == 2
    with repo.transaction() as db:
        assert db.execute("SELECT count(*) FROM paper_versions").fetchone() == (3,)
    with pytest.raises(ValueError, match="closed"):
        repo.save_batch(run_id, result)
    assert repo.load_batch(run_id) == batch
    with pytest.raises(ValueError, match="backdate"):
        repo.save_batch(*prepare(repo, -1, old))


def test_failed_write_rollback_and_new_run(repo: SQLiteRepository) -> None:
    run_id, result = prepare(repo, 0, paper("A", 1), paper("B", 1))
    with repo.transaction() as db:
        db.execute("""CREATE TRIGGER interrupt BEFORE INSERT ON run_papers
                   WHEN NEW.paper_pk=2 BEGIN SELECT RAISE(ABORT,'token=not-for-log'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        repo.save_batch(run_id, result)
    batch = repo.load_batch(run_id)
    assert batch.status == batch.coverage == "failed" and not batch.members
    assert "not-for-log" not in str(batch.diagnostics)
    with repo.transaction() as db:
        assert db.execute("SELECT count(*) FROM papers").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM paper_versions").fetchone() == (0,)
        db.execute("DROP TRIGGER interrupt")
    retry = repo.save_batch(*prepare(repo, 1, paper("A", 1), paper("B", 1)))
    assert retry.counts == {"new": 2}
    assert repo.load_batch(run_id) == batch


def test_single_writer_and_foreign_batch_rejected(repo: SQLiteRepository) -> None:
    from dataclasses import replace
    from uuid import uuid4

    key, result = prepare(repo, 0, paper("A", 1))
    with pytest.raises(RuntimeError, match="open"):
        prepare(repo, 1, paper("B", 1))
    other = result.observations[0].model_copy(update={"run_id": uuid4()})
    with pytest.raises(ValueError, match="membership"):
        repo.save_batch(key, replace(result, observations=(other,)))
    assert repo.load_batch(key).status == "failed"
    assert repo.save_batch(*prepare(repo, 1, paper("A", 1))).counts == {"new": 1}


def test_same_number_tie_is_independent_of_order(repo: SQLiteRepository) -> None:
    from researchgraph.batches import snapshot_key

    a, b = paper("A", 1, "first"), paper("A", 1, "second")
    expected = max((a, b), key=snapshot_key).title
    for n, pair in enumerate(((a, b), (b, a))):
        result = repo.save_batch(*prepare(repo, n, *pair))
        assert repo.load_batch(result.run_id).members[0].paper.title == expected
    corrected = a.model_copy(update={"updated_at": NOW, "title": "latest correction"})
    run = repo.save_batch(*prepare(repo, 2, corrected, b))
    assert repo.load_batch(run.run_id).members[0].paper.title == "latest correction"
