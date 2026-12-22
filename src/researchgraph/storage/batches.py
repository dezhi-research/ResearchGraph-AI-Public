"""SQLite batch operations. All writes use the transaction supplied by the repository."""

import json
import sqlite3
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from uuid import UUID

from pydantic import HttpUrl

from ..batches import (
    BatchStats,
    Candidate,
    CollectionResult,
    FrozenBatch,
    History,
    Member,
    Revisit,
    snapshot_key,
)
from ..schemas import PaperSnapshot, RunSpec


def stamp(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("a timezone is required")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _date(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def history(db: sqlite3.Connection, spec: RunSpec, limit: int) -> History:
    """Subtract complete intervals and rotate old papers by least recent attempt."""
    params = (spec.source, spec.query_hash, stamp(spec.started_at))
    attempts: dict[str, tuple[datetime, int]] = {}
    successes: dict[str, datetime] = {}
    gaps = []
    cursor = None
    end = spec.window_start
    runs = db.execute(
        """SELECT rowid,window_start,window_end,coverage,diagnostics_json FROM collection_runs
           WHERE source=? AND query_hash=? AND started_at<=? AND status<>'collecting'
             AND (finished_at IS NULL OR finished_at<=?)
           ORDER BY window_start,window_end""",
        (*params, stamp(spec.started_at)),
    )
    for sequence, start, stop, coverage, raw in runs:
        for key, check in json.loads(raw).get("checks", {}).items():
            # Stage 2 stored only at/status. Replay each outcome without rewriting it.
            at = datetime.fromisoformat(check["at"])
            if at > spec.started_at:
                continue
            # Break equal clock readings by batch insertion order, even across failures.
            attempt = (at, sequence)
            attempts[key] = max(attempts.get(key, attempt), attempt)
            if check["status"] == "ok":
                successes[key] = max(successes.get(key, at), at)
        start, stop = datetime.fromisoformat(start), datetime.fromisoformat(stop)
        if start >= end:
            continue
        if cursor is None:
            cursor = start
        if coverage != "complete":
            continue
        if cursor < start:
            gaps.append((stamp(cursor), stamp(start)))
        cursor = max(cursor, stop)
    if cursor and cursor < end:
        gaps.append((stamp(cursor), stamp(end)))
    rows = db.execute(
        """SELECT DISTINCT p.paper_id FROM collection_runs r
           JOIN run_papers m USING(run_id) JOIN papers p USING(paper_pk)
           JOIN paper_versions v ON v.version_id=m.version_id
           WHERE r.source=? AND r.query_hash=? AND r.started_at<=?
             AND r.status NOT IN ('collecting','failed')
             AND (r.finished_at IS NULL OR r.finished_at<=?)
             AND m.observed_at<=? AND v.published_at<?""",
        (*params, stamp(spec.started_at), stamp(spec.started_at), stamp(spec.window_start)),
    )
    floor = datetime.min.replace(tzinfo=UTC)
    ids = sorted((r[0] for r in rows), key=lambda k: (attempts.get(k, (floor, 0)), k))
    targets = []
    for key in ids[:limit]:
        keys = db.execute(
            """SELECT snapshot_key FROM paper_versions JOIN papers USING(paper_pk)
               WHERE source=? AND paper_id=? AND fetched_at<=?""",
            (spec.source, key, stamp(spec.started_at)),
        )
        targets.append(
            Revisit(
                key,
                frozenset(row[0] for row in keys),
                last_attempt_at=attempts[key][0] if key in attempts else None,
                last_success_at=successes.get(key),
            )
        )
    return History(tuple(targets), len(ids) - len(targets), tuple(gaps))


def _insert_version(db: sqlite3.Connection, pk: int, key: str, p: PaperSnapshot) -> int:
    db.execute(
        """INSERT INTO paper_versions
           (paper_pk,snapshot_key,version_no,content_hash,title,authors_json,abstract,
            published_at,updated_at,categories_json,doi,paper_url,pdf_url,fetched_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(paper_pk,snapshot_key) DO NOTHING""",
        (
            pk,
            key,
            p.version_no,
            key.split(":", 1)[1],
            p.title,
            json.dumps(p.authors),
            p.abstract,
            stamp(p.published_at) if p.published_at else None,
            stamp(p.updated_at) if p.updated_at else None,
            json.dumps(p.categories),
            p.doi,
            str(p.paper_url) if p.paper_url else None,
            str(p.pdf_url) if p.pdf_url else None,
            stamp(p.fetched_at),
        ),
    )
    return db.execute(
        "SELECT version_id FROM paper_versions WHERE paper_pk=? AND snapshot_key=?", (pk, key)
    ).fetchone()[0]


def _save_identity(
    db: sqlite3.Connection, observations: list[Candidate], started: datetime
) -> str:
    """Classify against history before adding any of this run's versions."""
    first = min(c.first_observed_at or c.observed_at for c in observations)
    last = max(c.observed_at for c in observations)
    floor = datetime.min.replace(tzinfo=UTC)
    keyed = [(snapshot_key(c.paper), c) for c in observations]
    key, chosen = max(
        keyed,
        key=lambda pair: (
            pair[1].paper.version_no or 0,
            pair[1].paper.updated_at or floor,
            pair[1].observed_at,
            pair[0],
        ),
    )
    p = chosen.paper
    row = db.execute(
        "SELECT paper_pk,last_seen_at FROM papers WHERE source=? AND paper_id=?",
        (p.source, p.paper_id),
    ).fetchone()
    if row is None:
        if chosen.via == "revisit":
            raise ValueError("unknown revisit")
        pk = db.execute(
            "INSERT INTO papers(source,paper_id,first_seen_at,last_seen_at) VALUES(?,?,?,?)",
            (p.source, p.paper_id, stamp(first), stamp(last)),
        ).lastrowid
        kind = "new"
    else:
        pk, previous = row
        if datetime.fromisoformat(previous) > started:
            raise ValueError("cannot backdate an observation")
        highest, seen = db.execute(
            "SELECT max(version_no),max(snapshot_key=?) FROM paper_versions WHERE paper_pk=?",
            (key, pk),
        ).fetchone()
        if highest is not None and p.version_no is not None and p.version_no != highest:
            kind = "revised" if p.version_no > highest else "older"
        else:
            kind = "seen" if seen else "metadata_changed"
        db.execute("UPDATE papers SET last_seen_at=? WHERE paper_pk=?", (stamp(last), pk))
    versions = {}
    for token, c in sorted(keyed, key=lambda pair: pair[1].paper.fetched_at):
        if token not in versions:
            versions[token] = _insert_version(db, pk, token, c.paper)
    db.execute(
        """INSERT INTO run_papers
           (run_id,paper_pk,version_id,observed_at,discovery_kind,matched_by_json)
           VALUES(?,?,?,?,?,?)""",
        (
            str(chosen.run_id),
            pk,
            versions[key],
            stamp(chosen.observed_at),
            kind,
            json.dumps([chosen.via]),
        ),
    )
    return kind


def save(db: sqlite3.Connection, run_id: UUID, result: CollectionResult) -> BatchStats:
    row = db.execute(
        """SELECT source,status,started_at,config_json FROM collection_runs WHERE run_id=?""",
        (str(run_id),),
    ).fetchone()
    if not row:
        raise KeyError(run_id)
    source, status, started, config = row
    if status != "collecting":
        raise ValueError("batch is closed")
    if result.coverage not in {"complete", "truncated", "partial", "failed"}:
        raise ValueError("invalid coverage")
    if stamp(result.finished_at) < started:
        raise ValueError("batch finished before start")
    groups = defaultdict(list)
    for c in result.observations:
        if c.run_id != run_id or c.paper.source != source or result.coverage == "failed":
            raise ValueError("invalid batch membership")
        if not (
            started <= stamp(c.first_observed_at or c.observed_at)
            and stamp(c.observed_at) <= stamp(result.finished_at)
            and c.paper.fetched_at <= (c.first_observed_at or c.observed_at) <= c.observed_at
        ):
            raise ValueError("invalid observation time")
        groups[c.paper.paper_id].append(c)
    if len(groups) > json.loads(config)["research"]["max_results"]:
        raise ValueError("candidate cap exceeded")
    as_of = datetime.fromisoformat(started)
    counts = Counter(_save_identity(db, groups[key], as_of) for key in sorted(groups))
    diagnostic = asdict(result.diagnostics)
    if result.coverage != "failed":
        diagnostic["counts"] = dict(counts)
    db.execute(
        """UPDATE collection_runs SET status=?,coverage=?,finished_at=?,diagnostics_json=?
           WHERE run_id=? AND status='collecting'""",
        (
            "failed" if result.coverage == "failed" else "fetched",
            result.coverage,
            stamp(result.finished_at),
            json.dumps(diagnostic, sort_keys=True),
            str(run_id),
        ),
    )
    return BatchStats(run_id, result.coverage, diagnostic.get("counts"))


def load(db: sqlite3.Connection, run_id: UUID) -> FrozenBatch:
    """Resolve only the version FK captured on the selected run."""
    db.row_factory = sqlite3.Row
    row = db.execute("SELECT * FROM collection_runs WHERE run_id=?", (str(run_id),)).fetchone()
    if not row:
        raise KeyError(run_id)
    spec = RunSpec(
        run_id=run_id,
        source=row["source"],
        query_hash=row["query_hash"],
        started_at=_date(row["started_at"]),
        window_start=_date(row["window_start"]),
        window_end=_date(row["window_end"]),
    )
    members = []
    for v in db.execute(
        """SELECT p.paper_id,v.*,m.observed_at,m.discovery_kind,m.matched_by_json
           FROM run_papers m JOIN paper_versions v ON m.version_id=v.version_id
           JOIN papers p ON p.paper_pk=m.paper_pk WHERE m.run_id=? ORDER BY p.paper_id""",
        (str(run_id),),
    ):
        paper = PaperSnapshot(
            source=spec.source,
            paper_id=v["paper_id"],
            version_no=v["version_no"],
            title=v["title"],
            abstract=v["abstract"],
            authors=tuple(json.loads(v["authors_json"])),
            categories=tuple(json.loads(v["categories_json"])),
            doi=v["doi"],
            paper_url=HttpUrl(v["paper_url"]) if v["paper_url"] else None,
            pdf_url=HttpUrl(v["pdf_url"]) if v["pdf_url"] else None,
            published_at=_date(v["published_at"]),
            updated_at=_date(v["updated_at"]),
            fetched_at=_date(v["fetched_at"]),
        )
        members.append(
            Member(
                run_id=run_id,
                paper=paper,
                observed_at=_date(v["observed_at"]),
                discovery_kind=v["discovery_kind"],
                via="revisit" if "revisit" in json.loads(v["matched_by_json"]) else "window",
            )
        )
    return FrozenBatch(
        spec,
        row["status"],
        row["coverage"],
        tuple(members),
        json.loads(row["diagnostics_json"]),
        row["config_hash"],
        row["config_json"],
        _date(row["finished_at"]),
        row["ranker_version"],
        row["report_path"],
    )
