"""A03 checks against real, disposable SQLite files and packaged SQL."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest

from researchgraph.config import load_settings
from researchgraph.schemas import RunSpec
from researchgraph.storage import SQLiteRepository
from researchgraph.storage.sqlite import _migrate

NOW = datetime(2026, 12, 20, tzinfo=UTC)
STAMP = NOW.isoformat(timespec="microseconds")


@pytest.fixture
def repo(tmp_path: Path) -> SQLiteRepository:
    storage = SQLiteRepository(tmp_path / "研究" / "papers.sqlite3")
    storage.initialize()
    return storage


@pytest.fixture
def run() -> RunSpec:
    return RunSpec(
        source="example",
        started_at=NOW,
        window_start=NOW - timedelta(days=7),
        window_end=NOW,
        query_hash="example-query",
    )


def test_repeated_init_preserves_settings(repo: SQLiteRepository, run: RunSpec) -> None:
    settings = load_settings()
    run_id = repo.begin(run, settings)
    before = settings.snapshot()
    settings.research.topics[0].weight = 8
    repo.initialize()
    assert SQLiteRepository(repo.path).load_settings(run_id).snapshot() == before
    with repo.transaction() as db:
        assert db.execute("PRAGMA user_version").fetchone() == (3,)
        assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("SELECT config_hash FROM collection_runs").fetchone() == (before[1],)
        assert db.execute(
            "SELECT weight, role FROM research_topics ORDER BY weight DESC"
        ).fetchall() == [(3, "core"), (2, "auxiliary"), (1.5, "auxiliary"), (1, "auxiliary")]
        tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        assert {row[0] for row in tables} == {
            "papers",
            "paper_versions",
            "collection_runs",
            "research_topics",
            "run_papers",
            "paper_scores",
            "paper_analyses",
        }
    with pytest.raises(KeyError):
        repo.load_settings(uuid4())


def test_failed_batch_rolls_back(repo: SQLiteRepository, run: RunSpec) -> None:
    with repo.transaction() as db:
        db.execute("""CREATE TRIGGER fail_topic BEFORE INSERT ON research_topics
                      WHEN NEW.weight = 2 BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="test failure"):
        repo.begin(run, load_settings())
    with repo.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM collection_runs").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM research_topics").fetchone() == (0,)


def test_migration_failure_and_newer_schema(tmp_path: Path) -> None:
    store = SQLiteRepository(tmp_path / "migration.db")
    with pytest.raises(sqlite3.OperationalError), store.transaction() as db:
        _migrate(db, [(1, "CREATE TABLE sample(id INTEGER);"), (2, "INVALID SQL;")])
    with store.transaction() as db:
        assert db.execute("PRAGMA user_version").fetchone() == (0,)
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == []
        db.execute("PRAGMA user_version = 999")
    with pytest.raises(RuntimeError, match="newer"):
        store.initialize()


def test_upgrade_keeps_existing_rows(tmp_path: Path) -> None:
    from importlib.resources import files

    store = SQLiteRepository(tmp_path / "upgrade.db")
    initial = files("researchgraph.storage").joinpath("migrations", "001_initial.sql")
    with store.transaction() as db:
        _migrate(db, [(1, initial.read_text(encoding="utf-8"))])
        db.execute("INSERT INTO papers VALUES (1, 'example', 'A', ?, ?)", (STAMP, STAMP))
    store.initialize()
    (backup,) = tmp_path.glob("upgrade.db.v1.*.sqlite3")
    with SQLiteRepository(backup).transaction() as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
        assert db.execute("SELECT paper_id FROM papers").fetchone() == ("A",)
    with store.transaction() as db:
        assert db.execute("SELECT paper_id FROM papers").fetchone() == ("A",)
        assert db.execute("PRAGMA user_version").fetchone() == (3,)


def test_foreign_keys_and_frozen_history(repo: SQLiteRepository, run: RunSpec) -> None:
    key = str(repo.begin(run, load_settings()))
    member = """INSERT INTO run_papers
        (run_id,paper_pk,version_id,observed_at,discovery_kind,matched_by_json)
        VALUES (?,?,?,?,'new','[]')"""
    with repo.transaction() as db:
        db.executemany(
            "INSERT INTO papers VALUES (?, 'example', ?, ?, ?)",
            [(1, "A", STAMP, STAMP), (2, "B", STAMP, STAMP)],
        )
        db.executemany(
            """INSERT INTO paper_versions
            (version_id,paper_pk,snapshot_key,version_no,content_hash,
             authors_json,categories_json,fetched_at)
            VALUES (?,?,?,?,'example','[]','[]',?)""",
            [(1, 1, "v1", 1, STAMP), (2, 1, "v2", 2, STAMP), (3, 2, "v1", 1, STAMP)],
        )
        db.execute(member, (key, 1, 1, STAMP))
        db.execute(
            """INSERT INTO paper_analyses VALUES
            (1,2,'cache','p','url','m','en','1','1','abstract_only','{}',NULL,?)""",
            (STAMP,),
        )
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"), repo.transaction() as db:
        db.execute(member, (key, 2, 1, STAMP))
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"), repo.transaction() as db:
        db.execute("UPDATE run_papers SET analysis_id=1, analysis_state='success'")
    for sql in (
        "UPDATE paper_versions SET title='changed'",
        "UPDATE run_papers SET version_id=2",
        "UPDATE collection_runs SET config_json='{}'",
        "UPDATE research_topics SET weight=99",
        "DELETE FROM run_papers",
    ):
        with pytest.raises(sqlite3.IntegrityError, match="immutable"), repo.transaction() as db:
            db.execute(sql)
    with repo.transaction() as db:
        db.execute("UPDATE collection_runs SET status='fetched'")
        assert db.execute("SELECT version_id FROM run_papers").fetchone() == (1,)
    with pytest.raises(sqlite3.IntegrityError, match="frozen"), repo.transaction() as db:
        db.execute(member, (key, 2, 3, STAMP))
