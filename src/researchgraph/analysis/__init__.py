"""Optional analysis of ranked, frozen batches. No client exists by default."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from ..config import LLM
from .contracts import AnalysisBatch, Reply, prepare
from .providers import ChatCompletions, InvalidReply, LLMProvider, Refused, Retryable

if TYPE_CHECKING:
    from ..storage.repository import Repository

__all__ = ["ChatCompletions", "LLMProvider", "analyze_batch"]


def _utc() -> datetime:
    return datetime.now(UTC)


def analyze_batch(
    repo: "Repository",
    run_id: UUID,
    *,
    provider: LLMProvider | None = None,
    current: LLM | None = None,
    retry_failed: bool = False,
    clock: Callable[[], datetime] = _utc,
) -> AnalysisBatch:
    """Replay successes and resume unfinished work within the original batch limits."""
    ranking = repo.load_scores(run_id)
    settings = repo.load_settings(run_id)
    cfg = settings.llm
    selected = {row.paper.paper_id for row in ranking.recommendations}
    existing = repo.load_analyses(run_id)
    for row in ranking.scores:
        paper = row.paper
        key = paper.paper_id
        if existing.items[key].result is not None:
            continue
        if key not in selected:
            repo.skip_analysis(run_id, key, "not_selected")
            continue
        if not cfg.enabled or (current is not None and not current.enabled):
            repo.skip_analysis(run_id, key, "disabled")
            continue
        if not paper.abstract or not paper.abstract.strip():
            repo.skip_analysis(run_id, key, "no_abstract")
            continue
        request = prepare(paper, settings)
        if repo.lookup_analysis(run_id, key, request):
            continue
        if current is not None and (
            str(current.base_url).rstrip("/") != request.endpoint
            or current.provider != cfg.provider
            or current.model != cfg.model
        ):
            repo.skip_analysis(run_id, key, "disabled")
            continue
        if provider is None and current is not None:
            provider = ChatCompletions(current)
        while True:
            try:
                estimate = provider.estimate(request) if provider else None
            except Exception:
                estimate = None
            attempt = repo.reserve_analysis(run_id, key, request, estimate, retry_failed)
            if attempt is None:
                break
            reply = None
            reason = None
            try:
                response = provider.generate(request)
                if not isinstance(response, Reply):
                    raise InvalidReply
                reply = response
            except Retryable:
                reason = "retryable"
            except Refused:
                reason = "refused"
            except InvalidReply:
                reason = "invalid_response"
            except Exception:
                # Timeout or provider error after a possible send. Never persist the exception.
                reason = "outcome_unknown"
            outcome = repo.attach_analysis(
                run_id, key, request, attempt, reply, reason, clock()
            )
            if outcome != "retryable":
                break
    return repo.finish_analysis(run_id)
