"""Short SQLite transactions and ordered, packaged migrations."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path
from uuid import UUID

from .. import __version__
from ..analysis.contracts import AnalysisBatch, AnalysisRequest, Reply
from ..batches import BatchStats, CollectionResult, FrozenBatch, History
from ..config import Settings, normalize
from ..ranking import RankedBatch
from ..schemas import RunSpec
from . import analyses, batches, scores
from .batches import stamp as _timestamp


def _migrate(db: sqlite3.Connection, scripts: list[tuple[int, str]]) -> None:
    """Apply trusted SQL in the caller's transaction, including trigger bodies."""
    current = db.execute("PRAGMA user_version").fetchone()[0]
    if current > len(scripts):
        raise RuntimeError(f"database schema {current} is newer than this package")
    for expected, (number, sql) in enumerate(scripts, start=1):
        if number != expected:
            raise RuntimeError(f"expected migration {expected}, found {number}")
        if number <= current:
            continue
        # executescript can implicitly commit an open transaction.
        statement = ""
        for line in sql.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                db.execute(statement)
                statement = ""
        if statement.strip():
            raise RuntimeError(f"incomplete SQL in migration {number}")
        # SQLite PRAGMA does not accept parameters. This is a local integer counter.
        db.execute(f"PRAGMA user_version = {expected}")


class SQLiteRepository:
    """Use a dedicated file connection per operation, never a global session."""

    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def _connect(self, path: Path | None = None) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(path or self.path, timeout=5, isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            # SQLite REPLACE fires delete guards only with recursive triggers enabled.
            db.execute("PRAGMA recursive_triggers = ON")
            yield db

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Serialize writers and roll back the entire unit on exceptions."""
        with self._connect() as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def initialize(self) -> None:
        """Create a missing database or apply all pending migrations atomically."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        directory = files("researchgraph.storage").joinpath("migrations")
        scripts = sorted(
            (int(p.name.split("_", 1)[0]), p.read_text(encoding="utf-8"))
            for p in directory.iterdir()
            if p.name.endswith(".sql")
        )
        if not scripts:
            raise RuntimeError("missing packaged migrations")
        with self.transaction() as db:
            current = db.execute("PRAGMA user_version").fetchone()[0]
            if 0 < current < len(scripts):
                stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
                backup = self.path.with_name(f"{self.path.name}.v{current}.{stamp}.sqlite3")
                # Keep the writer reservation, but copy via a separate read connection.
                with self._connect() as reader, self._connect(backup) as target:
                    reader.backup(target)
            _migrate(db, scripts)
            # Earlier v3 databases guard UPDATE but REPLACE can delete a parent
            # and reuse its primary key without breaking any foreign keys.
            db.execute(
                """CREATE TRIGGER IF NOT EXISTS keep_paper BEFORE DELETE ON papers
                   BEGIN SELECT RAISE(ABORT, 'immutable paper identity'); END"""
            )

    def begin(self, spec: RunSpec, settings: Settings) -> UUID:
        """Persist the exact validated settings and the topic lookup rows together."""
        frozen = Settings.model_validate(settings.model_dump(mode="json"))
        data, digest = frozen.snapshot()
        run_id = str(spec.run_id)
        with self.transaction() as db:
            if db.execute(
                "SELECT 1 FROM collection_runs WHERE status='collecting' LIMIT 1"
            ).fetchone():
                raise RuntimeError("another collection is still open")
            db.execute(
                """INSERT INTO collection_runs
                   (run_id, source, started_at, window_start, window_end, query_hash,
                    config_json, config_hash, app_version) VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    run_id,
                    spec.source,
                    _timestamp(spec.started_at),
                    _timestamp(spec.window_start),
                    _timestamp(spec.window_end),
                    spec.query_hash,
                    data,
                    digest,
                    __version__,
                ),
            )
            db.executemany(
                """INSERT INTO research_topics
                   (run_id, topic_key, name, weight, role, keywords_json, match_all_json)
                   VALUES (?,?,?,?,?,?,?)""",
                [
                    (
                        run_id,
                        normalize(t.name),
                        t.name,
                        t.weight,
                        t.role,
                        json.dumps(t.keywords, ensure_ascii=False),
                        json.dumps(t.match_all, ensure_ascii=False),
                    )
                    for t in frozen.research.topics
                ],
            )
        return spec.run_id

    def load_settings(self, run_id: UUID) -> Settings:
        """Read the frozen configuration without consulting the current YAML."""
        with self._connect() as db:
            row = db.execute(
                "SELECT config_json,app_version FROM collection_runs WHERE run_id = ?",
                (str(run_id),),
            ).fetchone()
        if row is None:
            raise KeyError(run_id)
        return Settings.from_snapshot(*row)

    def latest(self, config_hash: str, *, ranked: bool) -> UUID | None:
        """Prefer usable runs, breaking identical UTC timestamps by insertion order."""
        with self._connect() as db:
            row = db.execute(
                """SELECT run_id FROM collection_runs WHERE config_hash=?
                   AND (status IN ('ranked','analyzed','reported')
                        OR (status='fetched' AND ?=0))
                   ORDER BY started_at DESC,rowid DESC LIMIT 1""",
                (config_hash, ranked),
            ).fetchone()
        return UUID(row[0]) if row else None

    def mark_reported(
        self, run_id: UUID, expected: AnalysisBatch, path: str, digest: str
    ) -> None:
        """Commit only the verified pair for the same frozen analysis snapshot."""
        with self.transaction() as db:
            if analyses.load(db, run_id) != expected:
                raise ValueError("analysis changed during publication")
            updated = db.execute(
                """UPDATE collection_runs SET status='reported', report_path=?,
                       diagnostics_json=json_set(diagnostics_json,'$.report_sha256',?)
                   WHERE run_id=? AND status IN ('ranked','analyzed')
                   AND report_path IS NULL""",
                (path, digest, str(run_id)),
            )
            if updated.rowcount != 1:
                raise ValueError("report already closed")

    def history(self, spec: RunSpec, limit: int) -> History:
        """Read complete coverage and the next rotation without holding a network lock."""
        with self._connect() as db:
            db.execute("BEGIN")
            return batches.history(db, spec, limit)

    def save_batch(self, run_id: UUID, result: CollectionResult) -> BatchStats:
        """Roll back the entire write before recording failure in a new transaction."""
        try:
            with self.transaction() as db:
                return batches.save(db, run_id, result)
        except BaseException:
            self.fail_batch(run_id)
            raise

    def fail_batch(self, run_id: UUID) -> None:
        """Never copy SQL exceptions or remote payloads into persistent diagnostics."""
        with self.transaction() as db:
            db.execute(
                """UPDATE collection_runs SET status='failed',coverage='failed',
                   diagnostics_json=? WHERE run_id=? AND status='collecting'""",
                (json.dumps({"errors": ["batch_interrupted"]}), str(run_id)),
            )

    def load_batch(self, run_id: UUID) -> FrozenBatch:
        with self._connect() as db:
            db.execute("BEGIN")
            return batches.load(db, run_id)

    def save_scores(self, run_id: UUID, result: RankedBatch) -> None:
        """Freeze all positions and close ranking in one transaction."""
        checked = scores.prepare(self.load_batch(run_id), result)
        with self.transaction() as db:
            scores.save_prepared(db, batches.load(db, run_id), checked)

    def load_scores(self, run_id: UUID) -> RankedBatch:
        """Read the existing ranking without invoking a ranker."""
        with self._connect() as db:
            db.execute("BEGIN")
            return scores.load(db, batches.load(db, run_id))

    def skip_analysis(self, run_id: UUID, paper: str, state: str) -> None:
        with self.transaction() as db:
            analyses.skip(db, run_id, paper, state)

    def lookup_analysis(self, run_id: UUID, paper: str, request: AnalysisRequest) -> bool:
        with self.transaction() as db:
            return analyses.lookup(db, run_id, paper, request)

    def reserve_analysis(
        self,
        run_id: UUID,
        paper: str,
        request: AnalysisRequest,
        estimate: int | None,
        retry_failed: bool = False,
    ) -> int | None:
        with self.transaction() as db:
            return analyses.reserve(db, run_id, paper, request, estimate, retry_failed)

    def attach_analysis(
        self,
        run_id: UUID,
        paper: str,
        request: AnalysisRequest,
        attempt: int,
        reply: Reply | None,
        reason: str | None,
        now: datetime,
    ) -> str:
        if reply is not None:
            with self.transaction() as db:
                analyses.record_usage(db, run_id, paper, request, attempt, reply)
        with self.transaction() as db:
            return analyses.attach(db, run_id, paper, request, attempt, reply, reason, now)

    def load_analyses(self, run_id: UUID) -> AnalysisBatch:
        with self._connect() as db:
            db.execute("BEGIN")
            return analyses.load(db, run_id)

    def finish_analysis(self, run_id: UUID) -> AnalysisBatch:
        with self.transaction() as db:
            result = analyses.load(db, run_id)
            if any(item.state == "pending" for item in result.items.values()):
                raise ValueError("incomplete analysis")
            db.execute(
                """UPDATE collection_runs SET status='analyzed'
                         WHERE run_id=? AND status='ranked'""",
                (str(run_id),),
            )
            return result
