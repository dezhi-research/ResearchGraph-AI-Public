"""Atomic per-paper reservations, immutable successes and version-bound replay."""

import json
import sqlite3
from datetime import datetime
from uuid import UUID

from ..analysis.compact import safe_issues
from ..analysis.contracts import (
    SCOPE,
    AnalysisBatch,
    AnalysisRequest,
    Outcome,
    Reply,
    canonical,
    prepare_version,
    response_metadata,
)
from ..analysis.evidence import (
    Analysis,
    InvalidJSON,
    check_fact_sources,
    has_facts,
    validate_analysis,
)
from ..config import Settings
from . import batches, scores
from .batches import stamp


def _member(db: sqlite3.Connection, run: str, paper: str, request: AnalysisRequest):
    """Resolve only a frozen recommendation and recheck its exact request identity."""
    db.row_factory = sqlite3.Row
    row = db.execute(
        """SELECT r.status,r.source,r.config_json,r.app_version,r.diagnostics_json,
            m.analysis_id,m.reason_code,m.version_id,m.paper_pk,
            v.snapshot_key,v.title,v.abstract
        FROM collection_runs r JOIN run_papers m USING(run_id)
        JOIN papers p USING(paper_pk) JOIN paper_versions v ON v.version_id=m.version_id
        WHERE r.run_id=? AND p.paper_id=? AND p.source=r.source""",
        (run, paper),
    ).fetchone()
    if not row or row["status"] not in {"ranked", "analyzed"}:
        raise ValueError("analysis needs a ranked member")
    cfg = Settings.from_snapshot(row["config_json"], row["app_version"])
    if request != prepare_version(
        row["source"], paper, row["snapshot_key"], row["title"], row["abstract"], cfg
    ):
        raise ValueError("analysis request differs from frozen version")
    ranking = scores.load(db, batches.load(db, UUID(run)))
    if not any(hit.paper.paper_id == paper for hit in ranking.recommendations):
        raise ValueError("analysis needs a recommended member")
    return (
        cfg.llm,
        json.loads(row["diagnostics_json"]),
        row["analysis_id"],
        row["reason_code"],
        row["version_id"],
        row["abstract"],
    )


def _mark(
    db: sqlite3.Connection,
    run: str,
    version: int,
    state: str,
    reason: str | None = None,
    analysis_id: int | None = None,
) -> None:
    db.execute(
        """UPDATE run_papers SET analysis_state=?,reason_code=?,analysis_id=?
                  WHERE run_id=? AND version_id=? AND analysis_id IS NULL""",
        (state, reason, analysis_id, run, version),
    )


def _record(db: sqlite3.Connection, run: str, diagnostics: dict) -> None:
    db.execute(
        "UPDATE collection_runs SET diagnostics_json=? WHERE run_id=?",
        (canonical(diagnostics), run),
    )


def _cached(
    db: sqlite3.Connection, run: str, version: int, request: AnalysisRequest
) -> str | None:
    """Return cached, invalid_cache or None. A bad entry blocks paid replacement."""
    row = db.execute(
        """SELECT a.version_id,a.analysis_id,a.result_json,v.abstract,
                  a.prompt_version,a.schema_version
           FROM paper_analyses a JOIN paper_versions v USING(version_id)
           WHERE a.cache_key=?""",
        (request.cache_key,),
    ).fetchone()
    if not row:
        return None
    if row[0] != version:
        raise ValueError("cache version conflict")
    # Do not spend another request on a conflicting immutable cache row.
    try:
        if (row[4], row[5]) != (request.prompt_version, request.schema_version):
            raise ValueError("wrong cache format")
        saved = Analysis.model_validate_json(row[2])
        # Stored citations have compacted list indices. The rejection list still
        # refers to original model indices, so it must not filter those again.
        if (
            request.schema_version == "analysis-v8"
            and "fact_sources" not in saved.model_fields_set
        ):
            raise ValueError("missing provenance")
        check_fact_sources(saved, row[3])
        payload = saved.model_dump(exclude={"source_excerpts", "fact_sources"})
        payload["unverified_fields"] = []
        checked = validate_analysis(canonical(payload), row[3])
        valid = has_facts(checked) and checked == saved.model_copy(
            update={"unverified_fields": [], "fact_sources": None}
        )
    except (ValueError, TypeError, RecursionError):
        valid = False
    if not valid:
        _mark(db, run, version, "failed", "invalid_cache")
        return "invalid_cache"
    _mark(db, run, version, "cached", analysis_id=row[1])
    return "cached"


def skip(db: sqlite3.Connection, run_id: UUID, paper: str, state: str) -> None:
    if state not in {"not_selected", "disabled", "no_abstract"}:
        raise ValueError("unknown skip reason")
    db.execute(
        """UPDATE run_papers SET analysis_state=?,reason_code=?
        WHERE run_id=? AND analysis_state='pending'
        AND paper_pk IN (SELECT paper_pk FROM papers WHERE paper_id=?)
        AND run_id IN (SELECT run_id FROM collection_runs
                       WHERE status IN ('ranked','analyzed'))""",
        (state, state, str(run_id), paper),
    )


def lookup(db: sqlite3.Connection, run_id: UUID, paper: str, request: AnalysisRequest) -> bool:
    """Attach an existing success without invoking a provider, even for estimation."""
    run = str(run_id)
    _, _, bound, _, version, _ = _member(db, run, paper, request)
    return bool(bound) or _cached(db, run, version, request) == "cached"


def reserve(
    db: sqlite3.Connection,
    run_id: UUID,
    paper: str,
    request: AnalysisRequest,
    estimate: int | None,
    retry_failed: bool,
) -> int | None:
    """Claim a cache hit or durably debit an attempt before any remote side effect."""
    run = str(run_id)
    cfg, diag, bound, reason, version, _ = _member(db, run, paper, request)
    if bound or _cached(db, run, version, request):
        return None
    ledger = diag.setdefault("analysis_attempts", {})
    history = ledger.setdefault(paper, [])
    if history and (
        reason == "outcome_unknown"
        or len(history) >= cfg.max_retries + 1
        or (reason != "retryable" and not retry_failed)
    ):
        return None
    cost = sum(
        max(
            a["reserved"],
            a["actual"] or 0,
            sum(
                a.get("response", {}).get(k, 0) for k in ("prompt_tokens", "completion_tokens")
            ),
        )
        for rows in ledger.values()
        for a in rows
    )
    blocked = None
    if type(estimate) is not int or estimate <= 0:
        blocked = "unknown_estimate"
    elif estimate > cfg.max_input_tokens:
        blocked = "input_limit"
    elif not history and sum(bool(v) for v in ledger.values()) >= cfg.max_papers:
        blocked = "paper_limit"
    elif cost + estimate + cfg.max_output_tokens > cfg.run_token_budget:
        blocked = "run_budget"
    if blocked:
        # A denied manual retry must not erase the previous definitive failure.
        if not history or reason == "retryable":
            _mark(db, run, version, "budget_exhausted", blocked)
        return None
    history.append(
        {
            "reserved": estimate + cfg.max_output_tokens,
            "actual": None,
            "key": request.cache_key,
            "reason": "outcome_unknown",
        }
    )
    _record(db, run, diag)
    _mark(db, run, version, "failed", "outcome_unknown")
    return len(history)


def _pending(history: list[dict], request: AnalysisRequest, attempt: int) -> dict:
    if (
        not history
        or attempt != len(history)
        or history[-1]["key"] != request.cache_key
        or history[-1]["reason"] != "outcome_unknown"
    ):
        raise ValueError("unreserved attempt")
    return history[-1]


def record_usage(
    db: sqlite3.Connection,
    run_id: UUID,
    paper: str,
    request: AnalysisRequest,
    attempt: int,
    reply: Reply,
) -> None:
    """Persist known consumption independently of any later result rollback."""
    run = str(run_id)
    _, diag, bound, _, _, _ = _member(db, run, paper, request)
    history = diag.get("analysis_attempts", {}).get(paper, [])
    if bound and (not history or history[-1]["reason"] != "outcome_unknown"):
        return
    entry = _pending(history, request, attempt)
    total = reply.total_tokens
    metadata = response_metadata(vars(reply))
    if "response" in entry and entry["response"] != metadata:
        raise ValueError("conflicting response metadata")
    if metadata:
        entry["response"] = metadata
    if entry["actual"] is not None and entry["actual"] != total:
        raise ValueError("conflicting usage")
    entry["actual"] = total
    _record(db, run, diag)


def attach(
    db: sqlite3.Connection,
    run_id: UUID,
    paper: str,
    request: AnalysisRequest,
    attempt: int,
    reply: Reply | None,
    reason: str | None,
    now: datetime,
) -> str:
    """Write the validated response and member binding together or neither."""
    run = str(run_id)
    _, diag, bound, _, version, abstract = _member(db, run, paper, request)
    if bound:
        return "bound"
    history = diag.get("analysis_attempts", {}).get(paper, [])
    entry = _pending(history, request, attempt)
    if reply is not None:
        reason = reply.failure
    if reply is not None and reason is None and reply.content is not None:
        issues = []
        try:
            quality = {}
            result = validate_analysis(
                reply.content,
                abstract,
                diagnostics=quality,
                compact=request.provider == "deepseek",
                field_issues=issues,
            )
            entry["quality"] = quality
            if not has_facts(result):
                reason = "no_verified_facts"
        except (ValueError, TypeError, RecursionError) as exc:
            entry.setdefault("response", {})["error"] = (
                "invalid_json" if isinstance(exc, InvalidJSON) else "invalid_fields"
            )
            reason = "invalid_response"
        if issues:
            entry.setdefault("response", {})["field_issues"] = safe_issues(issues)
    elif reason not in {"invalid_response", "retryable", "refused", "outcome_unknown"}:
        raise ValueError("invalid failure code")
    if reason:
        _mark(db, run, version, "failed", reason)
    else:
        tokens = {k: v for k, v in entry.get("response", {}).items() if k.endswith("_tokens")}
        usage = canonical(tokens) if tokens else None
        inserted = db.execute(
            """INSERT INTO paper_analyses
            (version_id,cache_key,provider,endpoint_id,model,language,prompt_version,
             schema_version,scope,result_json,usage_json,created_at)
             VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(cache_key) DO NOTHING""",
            (
                version,
                request.cache_key,
                request.provider,
                request.endpoint_id,
                request.model,
                request.language,
                request.prompt_version,
                request.schema_version,
                SCOPE,
                result.model_dump_json(exclude_unset=True),
                usage,
                stamp(now),
            ),
        )
        if inserted.rowcount:
            _mark(db, run, version, "success", analysis_id=inserted.lastrowid)
        else:
            winner = _cached(db, run, version, request)
            if not winner:
                raise ValueError("missing cache winner")
            if winner == "invalid_cache":
                reason = winner
    entry["reason"] = reason or "success"
    _record(db, run, diag)
    return reason or "success"


def load(db: sqlite3.Connection, run_id: UUID) -> AnalysisBatch:
    """Replay saved results and cumulative reservations, never treating unknown as zero."""
    run = str(run_id)
    row = db.execute(
        "SELECT status,diagnostics_json FROM collection_runs WHERE run_id=?", (run,)
    ).fetchone()
    if not row:
        raise KeyError(run_id)
    if row[0] not in {"ranked", "analyzed", "reported"}:
        raise ValueError("batch is not ranked")
    ledger = json.loads(row[1]).get("analysis_attempts", {})
    attempts = [a for entries in ledger.values() for a in entries]
    items = {}
    for paper, state, reason, raw in db.execute(
        """SELECT p.paper_id,m.analysis_state,
            m.reason_code,a.result_json FROM run_papers m JOIN papers p USING(paper_pk)
            JOIN paper_scores s USING(run_id,paper_pk)
            LEFT JOIN paper_analyses a ON a.analysis_id=m.analysis_id
                AND a.version_id=m.version_id
            WHERE m.run_id=? ORDER BY s.position""",
        (run,),
    ):
        history = ledger.get(paper, [])
        meta = response_metadata(history[-1].get("response", {})) if history else {}
        items[paper] = Outcome(
            state,
            reason,
            Analysis.model_validate_json(raw) if raw else None,
            meta.get("error") if state == "failed" else None,
            tuple(meta.get("field_issues", [])),
        )
    actual = (
        None
        if any(a["actual"] is None for a in attempts)
        else sum(a["actual"] for a in attempts)
    )

    def component(name: str) -> int | None:
        values = [a.get("response", {}).get(name) for a in attempts]
        return sum(values) if all(type(v) is int and v >= 0 for v in values) else None

    return AnalysisBatch(
        run_id,
        items,
        len(attempts),
        sum(a["reserved"] for a in attempts),
        actual,
        component("prompt_tokens"),
        component("completion_tokens"),
    )
