"""Shared operations for the single-command and step-by-step workflows."""

from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID

from . import reporting
from .analysis import LLMProvider, analyze_batch
from .analysis.contracts import AnalysisBatch
from .batches import FrozenBatch
from .collectors import ArxivCollector, Collector, collect_batch
from .collectors.http import utc_now
from .config import Settings
from .ranking import KeywordRanker, RankedBatch, Ranker
from .storage.repository import Repository


class Unavailable(Exception):
    """A fixed diagnostic and next local operation safe for the CLI."""

    def __init__(self, message: str, next_command: str):
        self.message = message
        self.next_command = next_command


@dataclass(frozen=True)
class RunSummary:
    batch: FrozenBatch
    ranking: RankedBatch | None = None
    analysis: AnalysisBatch | None = None
    report: tuple[Path, reporting.ReportData] | None = None


class Pipeline:
    def __init__(
        self,
        root: Path,
        repo: Repository,
        settings: Settings,
        *,
        collector: Collector | None = None,
        provider: LLMProvider | None = None,
        clock: Callable[[], datetime] = utc_now,
        ranker: Ranker | None = None,
        selected: Callable[[UUID], None] | None = None,
        intent: str | None = None,
        collection_locked: bool = False,
    ):
        self.root = root.resolve()
        self.repo = repo
        self.settings = settings
        self.collector = collector
        self.provider = provider
        self.clock = clock
        self.ranker = ranker or KeywordRanker()
        self.selected = selected
        self.intent = intent
        self.collection_locked = collection_locked
        self.step = "fetch"

    def run(self, start: datetime | None = None, end: datetime | None = None) -> RunSummary:
        """Advance one new run, retaining the failed step for an explicit local retry."""
        self.step = "fetch"
        batch = self.fetch(start, end)
        if batch.status == "failed":
            return RunSummary(batch)
        self.step = "rank"
        ranking = self.rank(batch)
        analysis = None
        if self.settings.llm.enabled:
            self.step = "analyze"
            analysis = self.analyze(batch.spec.run_id)
        self.step = "report"
        report = self.report(batch.spec.run_id)
        final_batch = self.repo.load_batch(batch.spec.run_id)
        return RunSummary(final_batch, ranking, analysis, report)

    def fetch(self, start: datetime | None, end: datetime | None) -> FrozenBatch:
        lane = (
            nullcontext(self.collector)
            if self.collector is not None
            else ArxivCollector(clock=self.clock)
        )
        lock = (
            nullcontext()
            if self.collection_locked
            else reporting.guard(self.root, collection=True)
        )
        with lock, lane as collector:
            stats = collect_batch(
                self.repo,
                collector,
                self.settings,
                self.clock(),
                start=start,
                end=end,
                started=self.selected,
                intent=self.intent,
            )
        return self.repo.load_batch(stats.run_id)

    def select(self, command: str, run_id: UUID | None) -> FrozenBatch:
        """An explicit UUID can cross config hashes. Implicit selection never can."""
        if run_id is None:
            digest = self.settings.snapshot()[1]
            run_id = self.repo.latest(digest, ranked=command != "rank")
            if run_id is None:
                run_id = self.repo.latest(digest, ranked=False)
            if run_id is None:
                raise Unavailable("No usable batch for this configuration.", "fetch")
        if self.selected:
            self.selected(run_id)
        try:
            batch = self.repo.load_batch(run_id)
        except KeyError:
            raise Unavailable(
                "Unknown run ID. Check the configuration directory.", "fetch"
            ) from None
        if batch.status == "collecting":
            raise Unavailable("Collection is still open. Wait for it to finish.", "rank")
        if batch.status == "failed":
            raise Unavailable("Collection failed. Start a new batch.", "fetch")
        if command != "rank" and batch.status == "fetched":
            raise Unavailable("Ranking is required.", "rank")
        return batch

    def rank(self, batch: FrozenBatch) -> RankedBatch:
        run_id = batch.spec.run_id
        if batch.status == "fetched":
            self.repo.save_scores(run_id, self.ranker.rank(batch))
        return self.repo.load_scores(run_id)

    def analyze(self, run_id: UUID) -> AnalysisBatch:
        with reporting.guard(self.root):
            batch = self.repo.load_batch(run_id)
            if batch.status == "reported":
                return self.repo.load_analyses(run_id)
            folder = reporting.directory(self.root, batch)
            if folder.exists() or folder.is_symlink():
                raise Unavailable(
                    "Report directory exists. Verify publication first.", "report"
                )
            frozen = self.repo.load_settings(run_id).llm
            current = self.settings.llm
            if (
                current.enabled
                and frozen.enabled
                and (
                    current.provider != frozen.provider
                    or current.model != frozen.model
                    or str(current.base_url).rstrip("/") != str(frozen.base_url).rstrip("/")
                )
            ):
                raise Unavailable(
                    "Authorization differs from the frozen model. No call made.", "report"
                )
            return analyze_batch(
                self.repo, run_id, provider=self.provider, current=current, clock=self.clock
            )

    def report(self, run_id: UUID) -> tuple[Path, reporting.ReportData]:
        """Return the verified publication, including its original generation time."""
        with reporting.guard(self.root):
            batch = self.repo.load_batch(run_id)
            folder = reporting.directory(self.root, batch)
            relative = folder.relative_to(self.root).as_posix()
            reported = batch.status == "reported"
            if batch.report_path != (relative if reported else None):
                raise ValueError("inconsistent report path")
            analyses = self.repo.load_analyses(run_id)
            data = reporting.build(
                batch,
                self.repo.load_settings(run_id),
                self.repo.load_scores(run_id),
                analyses,
                self.clock(),
            )
            verified, digest = reporting.publish(
                folder, data, reported=reported, digest=batch.diagnostics.get("report_sha256")
            )
            if not reported:
                self.repo.mark_reported(run_id, analyses, relative, digest)
            return folder, verified
