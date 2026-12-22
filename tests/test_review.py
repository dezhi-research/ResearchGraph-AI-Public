"""Offline regressions from independent Stage 1 review."""

import io
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from pathlib import Path

import pytest

from researchgraph.config import load_settings
from researchgraph.log import configure_logging
from researchgraph.schemas import RunSpec
from researchgraph.storage import SQLiteRepository
from researchgraph.storage.sqlite import _migrate


@pytest.mark.parametrize(
    "message",
    [
        "Cookie: first=FAKE1; session=FAKE2",
        "Authorization: Token FAKE2",
        'Authorization: Digest username="demo", response="FAKE2"',
        "Proxy-Authorization: Custom FAKE2",
        "API Key: FAKE2",
        "X-API-Key: FAKE1, FAKE2",
        "Set-Cookie: session=FAKE1; other=FAKE2",
    ],
)
def test_full_header(message: str) -> None:
    buf = io.StringIO()
    logger = configure_logging(stream=buf)
    logger.info("request %s", message)
    try:
        raise ValueError(message)
    except ValueError:
        logger.exception("failed")
    assert "request" in buf.getvalue() and "failed" in buf.getvalue()
    assert "FAKE" not in buf.getvalue()


def test_broken_log_format_never_dumps_arguments(monkeypatch, capsys) -> None:
    monkeypatch.setattr(logging, "raiseExceptions", True)
    buf = io.StringIO()
    logger = configure_logging(stream=buf, secrets=["FAKEVALUE"])
    logger.warning("status %d", "FAKEVALUE")
    assert "FAKEVALUE" not in capsys.readouterr().err + buf.getvalue()


def test_weights_cannot_collapse(tmp_path: Path) -> None:
    path = tmp_path / "duplicate.yaml"
    path.write_text(
        "research: {topics: [{name: astro, keywords: [galaxy]}]}\n"
        "ranking: {keyword_weights: {galaxy: 2, ' galaxy ': 4}}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="keyword_weights"):
        load_settings(path)


def test_bad_yaml_timestamp_is_located(tmp_path: Path) -> None:
    path = tmp_path / "invalid.yaml"
    path.write_text(
        "research:\n  lookback_days: 2026-02-30\n  topics: [{name: astro, keywords: [star]}]",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"research\.lookback_days") as error:
        load_settings(path)
    assert str(path) in str(error.value)


@pytest.fixture
def historical(tmp_path: Path) -> SQLiteRepository:
    repo = SQLiteRepository(tmp_path / "v2.db")
    scripts = files("researchgraph.storage").joinpath("migrations")
    with repo.transaction() as db:
        _migrate(
            db,
            [
                (i, scripts.joinpath(n).read_text(encoding="utf-8"))
                for i, n in enumerate(("001_initial.sql", "002_freeze.sql"), 1)
            ],
        )
    now = datetime(2026, 1, 2, tzinfo=UTC)
    stamp = now.isoformat(timespec="microseconds")
    spec = RunSpec(
        source="demo",
        started_at=now,
        window_start=now - timedelta(days=1),
        window_end=now,
        query_hash="test",
    )
    key = str(repo.begin(spec, load_settings()))
    with repo.transaction() as db:
        db.execute("INSERT INTO papers VALUES (1,'demo','A',?,?)", (stamp, stamp))
        db.execute(
            """INSERT INTO paper_versions
            (version_id,paper_pk,snapshot_key,title,content_hash,authors_json,
             categories_json,fetched_at)
            VALUES (1,1,'v1','original','h','[]','[]',?)""",
            (stamp,),
        )
        db.execute(
            """INSERT INTO run_papers
            (run_id,paper_pk,version_id,observed_at,discovery_kind,matched_by_json)
            VALUES (?,1,1,?,'new','[]')""",
            (key, stamp),
        )
        db.execute("UPDATE collection_runs SET status='fetched'")
    repo.initialize()
    return repo


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM research_topics",
        "UPDATE collection_runs SET status='collecting'",
        "UPDATE papers SET paper_id='B'",
        """INSERT INTO research_topics
           SELECT run_id,'late','Late',1,'core','["test"]','[]' FROM collection_runs""",
        """INSERT OR REPLACE INTO collection_runs
           SELECT * FROM collection_runs""",
        """INSERT OR REPLACE INTO paper_versions
           SELECT version_id,paper_pk,snapshot_key,version_no,content_hash,'changed',
                  authors_json,abstract,published_at,updated_at,categories_json,doi,
                  paper_url,pdf_url,fetched_at FROM paper_versions""",
    ],
)
def test_history_guards(historical: SQLiteRepository, sql: str) -> None:
    with pytest.raises(sqlite3.IntegrityError), historical.transaction() as db:
        db.execute(sql)
    with historical.transaction() as db:
        assert db.execute("SELECT title FROM paper_versions").fetchone() == ("original",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_upgrade_v2_and_progress(historical: SQLiteRepository) -> None:
    historical.initialize()
    (backup,) = historical.path.parent.glob("v2.db.v2.*.sqlite3")
    with SQLiteRepository(backup).transaction() as db:
        assert db.execute("PRAGMA user_version").fetchone() == (2,)
        assert db.execute("SELECT COUNT(*) FROM run_papers").fetchone() == (1,)
    with historical.transaction() as db:
        assert db.execute("PRAGMA user_version").fetchone() == (3,)
        db.execute("UPDATE collection_runs SET status='ranked'")
        db.execute("UPDATE run_papers SET analysis_state='disabled'")
        db.execute("UPDATE papers SET last_seen_at='2026-01-03T00:00:00.000000+00:00'")
        assert db.execute("SELECT COUNT(*) FROM research_topics").fetchone() == (4,)


def test_existing_v3_cannot_replace_paper_identity(historical: SQLiteRepository) -> None:
    with historical.transaction() as db:
        # Simulate a v3 file created before the parent-row guard was added.
        db.execute("DROP TRIGGER IF EXISTS keep_paper")
    historical.initialize()
    with (
        pytest.raises(sqlite3.IntegrityError, match="immutable"),
        historical.transaction() as db,
    ):
        db.execute(
            """INSERT OR REPLACE INTO papers
               SELECT paper_pk, source, 'B', first_seen_at, last_seen_at FROM papers"""
        )
    with historical.transaction() as db:
        assert db.execute("PRAGMA recursive_triggers").fetchone() == (1,)
        assert db.execute("PRAGMA user_version").fetchone() == (3,)
        assert db.execute(
            "SELECT paper_id, title FROM papers JOIN paper_versions USING (paper_pk)"
        ).fetchall() == [("A", "original")]
