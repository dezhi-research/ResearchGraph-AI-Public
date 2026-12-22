"""Persist a complete ranking against the batch's immutable member bindings."""

import json
import sqlite3

from ..batches import FrozenBatch
from ..ranking import Breakdown, RankedBatch, ScoredPaper, filters, validate_new_scores


def _validate(batch: FrozenBatch, result: RankedBatch) -> None:
    if result.run_id != batch.spec.run_id:
        raise ValueError("ranking belongs to another run")
    if result.top_k != json.loads(batch.config_json)["research"]["top_k"]:
        raise ValueError("top_k differs from frozen configuration")
    if (result.min_score, result.required_topics) != filters(batch, result.ranker_version):
        raise ValueError("selection policy differs from frozen configuration")
    remaining = {(m.paper.source, m.paper.paper_id): m.paper for m in batch.members}
    for position, row in enumerate(result.scores, 1):
        if row.run_id != result.run_id:
            raise ValueError("score belongs to another run")
        if row.position != position:
            raise ValueError("positions must be consecutive from 1")
        key = row.paper.source, row.paper.paper_id
        if remaining.pop(key, None) != row.paper:
            raise ValueError("duplicate, unknown or mismatched version of a member")
    if remaining:
        raise ValueError("incomplete ranking")


def prepare(batch: FrozenBatch, result: RankedBatch) -> RankedBatch:
    """Perform the potentially expensive evidence check without a SQLite write lock."""
    if batch.status in {"ranked", "analyzed", "reported"}:
        return result
    if batch.status != "fetched":
        raise ValueError("batch is not ready for ranking")
    _validate(batch, result)
    return validate_new_scores(batch, result)


def save_prepared(db: sqlite3.Connection, batch: FrozenBatch, result: RankedBatch) -> None:
    """Compare an existing result, or append all scores before advancing status."""
    if batch.status in {"ranked", "analyzed", "reported"}:
        if load(db, batch) != result:
            raise ValueError("ranking is already frozen")
        return
    if (
        batch.status != "fetched"
        or batch.coverage not in {"complete", "partial", "truncated"}
        or batch.ranker_version is not None
    ):
        raise ValueError("batch is not ready for ranking")
    _validate(batch, result)
    run_id = str(batch.spec.run_id)
    db.executemany(
        """INSERT INTO paper_scores(run_id,paper_pk,score_units,position,breakdown_json)
           VALUES (?,(SELECT paper_pk FROM papers WHERE source=? AND paper_id=?),?,?,?)""",
        (
            (
                run_id,
                row.paper.source,
                row.paper.paper_id,
                row.score_units,
                row.position,
                row.breakdown.model_dump_json(),
            )
            for row in result.scores
        ),
    )
    db.execute(
        """UPDATE collection_runs SET status='ranked',ranker_version=?
           WHERE run_id=? AND status='fetched'""",
        (result.ranker_version, run_id),
    )


def load(db: sqlite3.Connection, batch: FrozenBatch) -> RankedBatch:
    """Resolve versions via frozen members. A ranked empty batch has no score rows."""
    if batch.status not in {"ranked", "analyzed", "reported"} or not batch.ranker_version:
        raise ValueError("batch has no frozen ranking")
    papers = {(m.paper.source, m.paper.paper_id): m.paper for m in batch.members}
    rows = db.execute(
        """SELECT p.source,p.paper_id,s.position,s.score_units,s.breakdown_json
           FROM paper_scores s JOIN papers p USING(paper_pk)
           WHERE s.run_id=? ORDER BY s.position""",
        (str(batch.spec.run_id),),
    )
    minimum, required = filters(batch, batch.ranker_version)
    result = RankedBatch(
        min_score=minimum,
        required_topics=required,
        run_id=batch.spec.run_id,
        ranker_version=batch.ranker_version,
        top_k=json.loads(batch.config_json)["research"]["top_k"],
        scores=tuple(
            ScoredPaper(
                run_id=batch.spec.run_id,
                paper=papers[source, key],
                position=pos,
                score_units=units,
                breakdown=Breakdown.model_validate_json(raw),
            )
            for source, key, pos, units, raw in rows
        ),
    )
    _validate(batch, result)
    return result
