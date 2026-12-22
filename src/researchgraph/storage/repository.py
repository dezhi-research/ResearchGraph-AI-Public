"""Persistence boundary for collection, ranking and replay."""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from ..analysis.contracts import AnalysisBatch, AnalysisRequest, Reply
from ..batches import BatchStats, CollectionResult, FrozenBatch, History
from ..config import Settings
from ..ranking import RankedBatch
from ..schemas import RunSpec


class Repository(Protocol):
    def initialize(self) -> None:
        """Upgrade a local database without discarding previous records."""
        ...

    def begin(self, spec: RunSpec, settings: Settings) -> UUID:
        """Freeze the run inputs and research topics atomically."""
        ...

    def load_settings(self, run_id: UUID) -> Settings:
        """Recover public settings for a previously started run."""
        ...

    def history(self, spec: RunSpec, limit: int) -> History: ...

    def save_batch(self, run_id: UUID, result: CollectionResult) -> BatchStats: ...

    def load_batch(self, run_id: UUID) -> FrozenBatch: ...

    def fail_batch(self, run_id: UUID) -> None: ...

    def save_scores(self, run_id: UUID, result: RankedBatch) -> None: ...

    def load_scores(self, run_id: UUID) -> RankedBatch: ...

    def skip_analysis(self, run_id: UUID, paper: str, state: str) -> None: ...

    def lookup_analysis(self, run_id: UUID, paper: str, request: AnalysisRequest) -> bool: ...

    def reserve_analysis(
        self,
        run_id: UUID,
        paper: str,
        request: AnalysisRequest,
        estimate: int | None,
        retry_failed: bool = False,
    ) -> int | None: ...

    def attach_analysis(
        self,
        run_id: UUID,
        paper: str,
        request: AnalysisRequest,
        attempt: int,
        reply: Reply | None,
        reason: str | None,
        now: datetime,
    ) -> str: ...

    def load_analyses(self, run_id: UUID) -> AnalysisBatch: ...

    def finish_analysis(self, run_id: UUID) -> AnalysisBatch: ...

    def latest(self, config_hash: str, *, ranked: bool) -> UUID | None: ...

    def mark_reported(
        self, run_id: UUID, expected: AnalysisBatch, path: str, digest: str
    ) -> None: ...
