"""Model-free local collection and read-only progress for the existing report archive."""

import hashlib
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from uuid import UUID

from . import reporting
from .collectors.query import QueryPlan
from .config import Settings
from .pipeline import Pipeline
from .storage import SQLiteRepository

VALID_INTENTS = {"rolling", "daily", "backfill", "custom"}


class CollectionInputError(ValueError):
    """A local command input problem that is safe to classify as usage error."""


class ReportIntegrityError(Exception):
    """An existing publication could not be verified; no retry was attempted."""

    def __init__(self, run_id: UUID | None = None):
        super().__init__()
        self.run_id = run_id


def archive_day(query: dict, started: datetime, *, allow_boundary: bool = False) -> str | None:
    """Recognize a completed UTC calendar-day query, never backdate its run."""
    try:
        start, end = (datetime.fromisoformat(query[k]) for k in ("window_start", "window_end"))
        if start.tzinfo is None or end.tzinfo is None:
            return None
        start, end = start.astimezone(UTC), end.astimezone(UTC)
        complete = end <= started if allow_boundary else end < started
        if start.time() == time.min and end - start == timedelta(days=1) and complete:
            return start.date().isoformat()
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    return None


def _rolling_shape(query: dict, started: datetime) -> bool:
    try:
        start, end = (datetime.fromisoformat(query[k]) for k in ("window_start", "window_end"))
        if start.tzinfo is None or end.tzinfo is None:
            return False
        start, end = start.astimezone(UTC), end.astimezone(UTC)
        return start < end and end == started
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def is_rolling(query: dict, started: datetime) -> bool:
    try:
        start, end = (datetime.fromisoformat(query[k]) for k in ("window_start", "window_end"))
        if start.tzinfo is None or end.tzinfo is None:
            return False
        start, end = start.astimezone(UTC), end.astimezone(UTC)
        if not start < end or end != started:
            return False
        # At midnight, a one-day lookback is both a normal rolling window and
        # a completed calendar-day backfill. Only recorded intent can tell them
        # apart; old records without that evidence remain unattributed.
        ambiguous = start.time() == time.min and end - start == timedelta(days=1)
        return not ambiguous
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def ambiguous_boundary(query: dict, started: datetime) -> bool:
    try:
        start, end = (datetime.fromisoformat(query[k]) for k in ("window_start", "window_end"))
        if start.tzinfo is None or end.tzinfo is None:
            return False
        start, end = start.astimezone(UTC), end.astimezone(UTC)
        return (
            start < end == started
            and start.time() == time.min
            and end - start == timedelta(days=1)
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def _utc(value: object) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
        return parsed.astimezone(UTC) if parsed.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def _issue(issues: list[dict], day: str, code: str, run_id: str) -> None:
    issues.append({"date": day, "code": code, "run_id": run_id})


def _supersession_groups(batches: list[dict], metadata: dict[str, dict]) -> None:
    groups: dict[str, list[dict]] = defaultdict(list)
    timestamps: dict[str, datetime] = {}
    for batch in batches:
        meta = metadata.get(batch["id"])
        if not batch.get("rolling") or not meta or not meta["valid"]:
            continue
        scope = batch.get("scope") or {}
        start = _utc(scope.get("window_start"))
        end = _utc(scope.get("window_end"))
        if (
            start is None
            or end is None
            or end <= start
            or not scope.get("source")
            or not scope.get("query_hash")
            or not scope.get("ranker_version")
            or not meta.get("config_hash")
        ):
            continue
        identity = json.dumps(
            [
                batch["time"][:10],
                scope["source"],
                scope["query_hash"],
                scope["ranker_version"],
                int((end - start).total_seconds()),
                meta["config_hash"],
            ],
            separators=(",", ":"),
        )
        group = hashlib.sha256(identity.encode()).hexdigest()
        groups[group].append(batch)
        timestamps[batch["id"]] = _utc(batch["time"])
    for members in groups.values():
        ordered = [(timestamps[item["id"]], item) for item in members]
        latest_at = max(at for at, _ in ordered)
        latest = [item for at, item in ordered if at == latest_at]
        if len(latest) != 1 or metadata[latest[0]["id"]]["coverage"] != "complete":
            continue
        older = [(at, item) for at, item in ordered if at < latest_at]
        if not all(
            metadata[item["id"]]["coverage"] in {"partial", "truncated", "complete"}
            for _, item in older
        ):
            continue
        for _, item in older:
            if metadata[item["id"]]["coverage"] in {"partial", "truncated"}:
                item["coverage_superseded"] = True


def audit_published_reports(
    root: Path,
    batches: list[dict],
    issues: list[dict],
    skipped: int = 0,
    *,
    strict: bool = True,
) -> int:
    """Verify reported pairs against the archive database without writing."""
    from .dashboard import _linked

    root = root.resolve()
    reports = root / "reports"
    database = root / "data" / "researchgraph.sqlite3"
    if not database.is_file() or _linked(database) or _linked(reports):
        return skipped
    by_id = {batch["id"]: batch for batch in batches}
    metadata: dict[str, dict] = {}
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("BEGIN")
        rows = db.execute(
            """SELECT run_id,started_at,source,window_start,window_end,query_hash,
                      config_hash,report_path,coverage,diagnostics_json
               FROM collection_runs WHERE status='reported'"""
        ).fetchall()
    for row in rows:
        run_id = row["run_id"]
        batch = by_id.get(run_id)
        started = _utc(row["started_at"])
        try:
            parsed_run = str(UUID(run_id))
        except (TypeError, ValueError):
            parsed_run = ""
        if started is None or parsed_run != run_id:
            day = batch["time"][:10] if batch else str(row["started_at"] or "")[:10]
            _issue(issues, day, "published_report_invalid", run_id)
            if batch is not None:
                batch["report_integrity"] = "invalid"
            if strict:
                skipped += 1
            continue
        day = started.date().isoformat()
        expected = root / "reports" / day / run_id
        expected_relative = f"reports/{day}/{run_id}"
        if batch is None:
            # A present-but-invalid pair was already counted by _read. Only a
            # wholly missing published directory is new evidence here.
            if not expected.exists() and not expected.is_symlink():
                _issue(issues, day, "published_report_missing", run_id)
                if strict:
                    skipped += 1
            continue
        valid = True
        contents = {}
        try:
            if (
                _linked(expected)
                or _linked(expected.parent)
                or row["report_path"] != expected_relative
            ):
                valid = False
            else:
                names = {entry.name for entry in expected.iterdir()}
                if names != {"report.md", "report.json"}:
                    valid = False
                for name in ("report.md", "report.json"):
                    path = expected / name
                    if _linked(path) or not path.is_file():
                        valid = False
                        break
                    contents[name] = path.read_bytes()
            if valid:
                diagnostics = json.loads(row["diagnostics_json"])
                stored_digest = (
                    diagnostics.get("report_sha256") if isinstance(diagnostics, dict) else None
                )
                if not isinstance(stored_digest, str) or (
                    reporting.pair_digest(contents) != stored_digest
                ):
                    valid = False
            if valid:
                document = json.loads(contents["report.json"])
                query = document["query"]
                if (
                    document["run_id"] != run_id
                    or _utc(document["started_at"]) != started
                    or query["source"] != row["source"]
                    or query["query_hash"] != row["query_hash"]
                    or _utc(query["window_start"]) != _utc(row["window_start"])
                    or _utc(query["window_end"]) != _utc(row["window_end"])
                    or document["coverage"] != row["coverage"]
                ):
                    valid = False
        except (KeyError, OSError, TypeError, ValueError, RecursionError):
            valid = False
        if not valid:
            _issue(issues, batch["time"][:10], "published_report_invalid", run_id)
            batch["report_integrity"] = "invalid"
            if strict:
                skipped += 1
            continue
        batch["report_integrity"] = "valid"
        recorded_intent = diagnostics.get("collection_intent")
        intent = recorded_intent if recorded_intent in VALID_INTENTS else None
        batch["collection_intent"] = intent
        metadata[run_id] = {
            "valid": True,
            "config_hash": row["config_hash"],
            "coverage": row["coverage"],
        }
        if intent in {"rolling", "daily"}:
            if _rolling_shape(query, started):
                batch["rolling"], batch["archive_day"] = True, None
                batch["ambiguous_intent"] = False
            else:
                batch["rolling"], batch["ambiguous_intent"] = False, True
        elif intent == "backfill":
            target = archive_day(query, started, allow_boundary=True)
            if target is not None:
                batch["rolling"], batch["archive_day"] = False, target
                batch["ambiguous_intent"] = False
            else:
                batch["rolling"], batch["ambiguous_intent"] = False, True
        elif intent == "custom":
            batch["rolling"], batch["ambiguous_intent"] = False, False
        elif recorded_intent is not None:
            batch["rolling"], batch["ambiguous_intent"] = False, True
    _supersession_groups(batches, metadata)
    return skipped


def snapshot(root: Path, now: datetime) -> dict:
    """Read real local history without creating a config, database or dashboard."""
    from .dashboard import _linked, _read

    root = root.resolve()
    reports = root / "reports"
    database = root / "data/researchgraph.sqlite3"
    if _linked(reports) or _linked(database):
        raise ValueError("Linked archive")
    issues: list[dict] = []
    batches, skipped = _read(reports, issues)
    skipped = audit_published_reports(root, batches, issues, skipped)
    regular = [b for b in batches if b["rolling"]]
    bad = {i["date"] for i in issues}
    other = [b for b in batches if not b["rolling"] and not b["archive_day"]]
    bad.update(b["time"][:10] for b in other)
    by_day: dict[str, list] = {}
    for b in regular:
        by_day.setdefault(b["time"][:10], []).append(b)
    complete = {
        d
        for d, runs in by_day.items()
        if d not in bad
        and all(
            b["collection_status"] == "complete"
            and b.get("report_integrity") != "invalid"
            and not b.get("coverage_superseded")
            for b in runs
            if not b.get("coverage_superseded")
        )
        and any(not b.get("coverage_superseded") for b in runs)
    }
    today = now.astimezone(UTC).date()
    dates = [(today - timedelta(days=i)).isoformat() for i in range(60)]
    result = dict(
        as_of_utc=dates[0],
        latest_rolling=regular[0]["time"] if regular else None,
        rolling_reports=len(regular),
        backfill_reports=sum(bool(b["archive_day"]) for b in batches),
        other_reports=len(other),
        complete_days_14=len(complete.intersection(dates[:14])),
        complete_days_60=len(complete.intersection(dates)),
        missing_14=[d for d in dates[:14] if d not in by_day and d not in bad],
        uncertain_14=[d for d in dates[:14] if (d in by_day or d in bad) and d not in complete],
        skipped=skipped,
        issues=issues,
        unique_papers=None,
        paper_versions=None,
        latest_attempt=None,
    )
    if database.is_file():
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            result["unique_papers"] = db.execute("SELECT count(*) FROM papers").fetchone()[0]
            result["paper_versions"] = db.execute(
                "SELECT count(*) FROM paper_versions"
            ).fetchone()[0]
            latest = db.execute(
                "SELECT started_at,status,coverage FROM collection_runs "
                "ORDER BY started_at DESC,rowid DESC LIMIT 1"
            ).fetchone()
            if latest:
                result["latest_attempt"] = dict(
                    zip(("started_at", "status", "coverage"), latest, strict=True)
                )
    return result


def collect(root: Path, settings: Settings, day: date | None, *, collector, clock) -> tuple:
    """Serialize check and acquisition; never hold a SQLite lock across HTTP."""
    cfg = settings.model_copy(deep=True)
    cfg.llm.enabled = False
    if day is not None:
        cfg.collection.revisit_limit = 0
    collection_intent = "daily" if day is None else "backfill"
    now = clock()
    if now.tzinfo is None:
        raise CollectionInputError("Timezone required")
    now = now.astimezone(UTC)
    start = end = None
    if day is not None:
        try:
            start = datetime.combine(day, time.min, UTC)
            end = start + timedelta(days=1)
        except (TypeError, ValueError, OverflowError):
            raise CollectionInputError from None
        if end > now:
            raise CollectionInputError("Backfill must not end in the future")
    try:
        plan = QueryPlan.build(cfg, now, start=start, end=end)
    except (ValueError, OverflowError):
        raise CollectionInputError from None
    repo = SQLiteRepository(root / "data/researchgraph.sqlite3")
    repo.initialize()
    with reporting.guard(root, collection=True):
        existing = repo.completed_window(
            plan.spec,
            cfg.snapshot()[1],
            daily=day is None,
            intent=collection_intent,
        )
        # Freeze the first clock read for both the idempotency key and the query.
        ticks = [now]
        seen: list[UUID] = []
        pipe = Pipeline(
            root,
            repo,
            cfg,
            collector=collector,
            clock=lambda: ticks.pop() if ticks else clock(),
            intent=collection_intent,
            collection_locked=True,
            selected=seen.append,
        )
        if existing is not None:
            try:
                batch = repo.load_batch(existing)
                if batch.status == "fetched":
                    pipe.rank(batch)
                _, report = pipe.report(existing)
            except (KeyError, OSError, TypeError, ValueError):
                raise ReportIntegrityError(existing) from None
            return existing, "reused", report.incomplete
        try:
            run = pipe.run(start, end)
        except (KeyError, OSError, TypeError, ValueError):
            if pipe.step == "report":
                raise ReportIntegrityError(seen[-1] if seen else None) from None
            raise
        if run.report is None:
            return run.batch.spec.run_id, "failed", True
        return run.batch.spec.run_id, "collected", run.report[1].incomplete
