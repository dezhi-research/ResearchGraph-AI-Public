"""Collect changed older records first, then merge bounded, date-ordered searches."""

from collections.abc import Iterator
from typing import Self

from ..batches import Candidate, CollectionResult, Diagnostics, snapshot_key
from .atom import FeedError, Page
from .http import RequestLane
from .query import QueryPlan

SOURCE_LIMIT = 30_000


class ArxivCollector(RequestLane):
    """Use one instance for all sequential queries and close it after the last run."""

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _pages(
        self, plan: QueryPlan, params: dict, stats: Diagnostics, group: dict
    ) -> Iterator[Page]:
        offset = 0
        signatures = set()
        total = None
        try:
            while offset < SOURCE_LIMIT:
                size = min(plan.page_size, SOURCE_LIMIT - offset)
                page = self.request(
                    plan, {**params, "start": offset, "max_results": size}, stats
                )
                stats.raw_entries += page.raw_count
                group["raw"] += page.raw_count
                signature = tuple(sorted((p.paper_id, snapshot_key(p)) for p in page.papers))
                if signature and signature in signatures:
                    raise FeedError("repeated_page")
                signatures.add(signature)
                # Later pages may omit OpenSearch metadata. Keep the earlier promise.
                if page.total is not None:
                    if total is not None and page.total != total:
                        stats.errors.append("total_changed")
                        group["reason"] = "total_changed"
                    total = max(total or 0, page.total)
                if total is not None and offset + page.raw_count > total:
                    raise FeedError("inconsistent_total")
                if not page.raw_count and total is not None and offset < total:
                    raise FeedError("premature_empty")
                group["pages"] += 1
                if page.papers or not page.raw_count:
                    stats.pages += 1
                stats.invalid_dates += page.invalid_dates
                stats.invalid_ids += page.raw_count - len(page.papers)
                if page.raw_count != len(page.papers):
                    stats.errors.append("invalid_id")
                    group["invalid_ids"] = (
                        group.get("invalid_ids", 0) + page.raw_count - len(page.papers)
                    )
                if not page.raw_count:
                    group["status"] = "partial" if group.get("invalid_ids") else "complete"
                    return
                offset += page.raw_count
                last = offset >= total if total is not None else page.raw_count < size
                if last:
                    incomplete = group.get("invalid_ids") or group.get("reason")
                    group["status"] = "partial" if incomplete else "complete"
                yield page
                if last:
                    return
            group["status"] = "truncated"
            stats.truncated = True
            group["reason"] = "source_limit"
        except FeedError as exc:
            group["status"] = "partial" if group["pages"] else "failed"
            group["reason"] = str(exc)
            stats.errors.append(str(exc))

    @staticmethod
    def _group(stats: Diagnostics, kind: str) -> dict:
        group = {"kind": kind, "pages": 0, "raw": 0, "status": "pending"}
        stats.groups.append(group)
        return group

    def _revisit(self, plan: QueryPlan, stats: Diagnostics) -> list[Candidate]:
        targets = plan.history.targets[: plan.revisit_limit]
        changed = []
        for i in range(0, len(targets), 50):
            old = {t.paper_id: t for t in targets[i : i + 50]}
            group = self._group(stats, "revisit")
            found = set()
            for page in self._pages(plan, {"id_list": ",".join(old)}, stats, group):
                for paper in page.papers:
                    key = paper.paper_id
                    if key not in old:
                        stats.errors.append("unexpected_revisit_id")
                        continue
                    found.add(key)
                    stats.checks[key] = old[key].check(page.fetched_at, "ok")
                    if snapshot_key(paper) not in old[key].known_keys:
                        changed.append(
                            Candidate(
                                run_id=plan.spec.run_id,
                                paper=paper,
                                observed_at=page.fetched_at,
                                via="revisit",
                            )
                        )
            for key in sorted(old.keys() - found):
                stats.checks[key] = old[key].check(self.clock(), "missing")
                stats.errors.append("revisit_unavailable")
            if len(found) != len(old) and group["status"] == "complete":
                group["status"] = "partial"
        stats.pending += sum(c["status"] != "ok" for c in stats.checks.values())
        return changed

    def collect(self, plan: QueryPlan) -> CollectionResult:
        """Keep all observed versions of selected identities, counting each ID once."""
        stats = Diagnostics(gaps=plan.history.gaps, pending=plan.history.pending)
        revised = self._revisit(plan, stats)
        reserved = {r.paper.paper_id for r in revised}
        capacity = plan.max_results - len(reserved)
        by_id: dict[str, dict[str, Candidate]] = {}
        for query in plan.queries:
            group = self._group(stats, "window")
            local = set()
            params = {
                "search_query": query,
                "sortBy": "submittedDate",
                "sortOrder": "descending",
            }
            for page in self._pages(plan, params, stats, group):
                for paper in page.papers:
                    if paper.published_at is None:
                        stats.missing_published += 1
                        continue
                    if not plan.spec.window_start <= paper.published_at < plan.spec.window_end:
                        stats.outside_window += 1
                        continue
                    if plan.categories and set(plan.categories).isdisjoint(paper.categories):
                        stats.wrong_category += 1
                        continue
                    if not plan.matches(paper.title, paper.abstract):
                        stats.unmatched += 1
                        continue
                    if paper.paper_id in reserved:
                        continue
                    local.add(paper.paper_id)
                    versions = by_id.setdefault(paper.paper_id, {})
                    key = snapshot_key(paper)
                    if key in versions:
                        stats.duplicates += 1
                        prior = versions[key]
                        versions[key] = prior.model_copy(
                            update={
                                "first_observed_at": prior.first_observed_at
                                or prior.observed_at,
                                "observed_at": paper.fetched_at,
                            }
                        )
                    else:
                        versions[key] = Candidate(
                            run_id=plan.spec.run_id, paper=paper, observed_at=page.fetched_at
                        )
                if len(local) >= capacity and group["status"] == "pending":
                    stats.truncated = True
                    group.update(status="truncated", reason="candidate_limit")
                    break
            group["eligible"] = len(local)
            if not local and group.get("invalid_ids") == group["raw"]:
                group["status"] = "failed"

        # Each split query supplied its newest candidates. Break ties by base ID.
        def order(key: str) -> tuple[float, str]:
            return (-max(c.paper.published_at.timestamp() for c in by_id[key].values()), key)

        selected = sorted(by_id, key=order)[:capacity]
        stats.excluded_by_cap = len(by_id) - len(selected)
        stats.truncated |= stats.excluded_by_cap > 0
        observations = revised + [c for key in selected for c in by_id[key].values()]
        if stats.errors:
            coverage = "partial" if stats.pages else "failed"
        else:
            coverage = "truncated" if stats.truncated else "complete"
        return CollectionResult(tuple(observations), coverage, self.clock(), stats)
