"""Collection-only entry point. HTTP takes place between two short transactions."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Protocol
from uuid import UUID

from ..batches import BatchStats, CollectionResult
from ..config import Settings
from ..storage.repository import Repository
from .arxiv import ArxivCollector
from .query import QueryPlan

__all__ = ["ArxivCollector", "Collector", "QueryPlan", "collect_batch"]


class Collector(Protocol):
    def collect(self, plan: QueryPlan) -> CollectionResult: ...


def collect_batch(
    repo: Repository,
    collector: Collector,
    settings: Settings,
    now: datetime,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    started: Callable[[UUID], None] | None = None,
    intent: str | None = None,
) -> BatchStats:
    """Freeze inputs, perform acquisition without a DB lock, then commit its outcome."""
    plan = QueryPlan.build(settings, now, start=start, end=end)
    if intent is None:
        intent = "rolling" if start is None and end is None else "custom"
    history = repo.history(plan.spec, plan.revisit_limit)
    run_id = repo.begin(plan.spec, settings)
    try:
        if started is not None:
            started(run_id)
        result = collector.collect(replace(plan, history=history))
        result = replace(
            result, diagnostics=replace(result.diagnostics, collection_intent=intent)
        )
    except BaseException:
        repo.fail_batch(run_id)
        raise
    return repo.save_batch(run_id, result)
