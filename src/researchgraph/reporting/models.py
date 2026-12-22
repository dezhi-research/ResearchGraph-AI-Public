"""Build one public, localized projection of the frozen run. No I/O."""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime

from ..analysis.contracts import AnalysisBatch, Outcome, response_metadata
from ..analysis.evidence import QUALITY_KEYS, check_fact_sources, segments, source_excerpts
from ..batches import FrozenBatch
from ..config import Settings
from ..log import redact
from ..ranking import RankedBatch, ScoredPaper
from ..schemas import PaperSnapshot
from .labels import label

_PRIVATE = re.compile(
    r"(?i)(?:[a-z][a-z0-9+.-]{0,30}://|javascript:|\bdata:|www\.)\S+|"
    r"(?:[a-z]:[/\\]|\\\\|~/|(?:\.\.?/)+|/(?:home|users|tmp|var|etc|root|private|opt|mnt)/"
    r"|(?<!\w)(?:data|reports)[/\\])[^\r\n]+"
)
_ID = re.compile(r"(?:[0-9]{4}\.[0-9]{4,5}|[a-zA-Z][a-zA-Z0-9.-]{0,63}/[0-9]{7})")
_COUNTERS = (
    "raw_entries",
    "duplicates",
    "missing_published",
    "outside_window",
    "invalid_ids",
    "excluded_by_cap",
    "pending",
)
_KINDS = ("new", "revised", "seen", "older", "metadata_changed")


def _clean(obj):
    """Treat source and model strings as data, withholding embedded URLs and secrets."""
    if isinstance(obj, str):
        return _PRIVATE.sub("[REDACTED]", redact(obj))
    if isinstance(obj, list):
        return [_clean(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    return obj


def _link(paper: PaperSnapshot, pdf: bool) -> str | None:
    if paper.source != "arxiv" or not _ID.fullmatch(paper.paper_id):
        return None
    suffix = paper.paper_id + (f"v{paper.version_no}" if paper.version_no else "")
    path = "pdf" if pdf else "abs"
    expected = f"https://arxiv.org/{path}/{suffix}"
    url = str(paper.pdf_url if pdf else paper.paper_url)
    if url == expected or (pdf and url == expected + ".pdf"):
        return url
    return None


def stamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError("timezone required")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def collection_stats(batch: FrozenBatch) -> dict:
    """Count identities from members. Preserve missing historic counters as null."""
    stats = {k: batch.diagnostics.get(k) for k in _COUNTERS}
    if batch.coverage in {"failed", "pending"}:
        return stats
    kinds = Counter(m.discovery_kind for m in batch.members)
    stats["candidates"] = len(batch.members)
    stats.update({k: kinds[k] for k in _KINDS})
    stats["revisit"] = sum(m.via == "revisit" for m in batch.members)
    return stats


def collection_warnings(batch: FrozenBatch, en: bool) -> list[str]:
    d = batch.diagnostics
    warnings = []
    if batch.coverage == "failed":
        warnings.append(
            "Collection failed. No usable batch." if en else "采集失败，无可用批次。"
        )
    if batch.coverage == "partial":
        warnings.append(
            "Some requests or records failed. Coverage is partial."
            if en
            else "部分请求或条目处理失败，采集不完整。"
        )
    if batch.coverage == "truncated" or d.get("truncated"):
        warnings.append(
            "Collection truncated at a candidate or source limit."
            if en
            else "候选或来源上限导致采集截断。"
        )
    for code in dict.fromkeys(d.get("errors", [])):
        if re.fullmatch(r"http_[0-9]{3}", code):
            warnings.append(("Source returned HTTP " if en else "来源返回 HTTP ") + code[-3:])
        elif code in {"timeout", "transport"}:
            warnings.append(
                "Source connection failed or timed out." if en else "来源连接失败或超时。"
            )
        elif code == "revisit_unavailable":
            warnings.append(
                "A historical record was unavailable." if en else "未取到部分复查目标。"
            )
        elif code == "repeated_page":
            warnings.append("The source repeated a page." if en else "来源重复返回整页记录。")
    for start, end in d.get("gaps", []):
        warnings.append(("Coverage gap " if en else "历史覆盖缺口 ") + f"[{start}, {end})")
    if d.get("pending"):
        warnings.append("Historical checks remain pending." if en else "仍有旧文待复查。")
    if any(m.via == "revisit" for m in batch.members):
        warnings.append(
            "Revisits may be outside the window and are not new window papers."
            if en
            else "旧文复查可能来自窗口外，不计为窗口内新增。"
        )
    if d.get("missing_published"):
        warnings.append(
            "Records without a publication time were excluded from the window."
            if en
            else "缺失首版时间的条目已从窗口中排除。"
        )
    return warnings


@dataclass(frozen=True)
class ReportData:
    run_id: str
    language: str
    started_at: str
    generated_at: str
    query: dict
    coverage: str
    ranker_version: str
    stats: dict
    items: list[dict]
    warnings: list[str]
    incomplete: bool
    schema_version: str = "report-v1"


def _item(row: ScoredPaper, outcome: Outcome, enabled: bool, en: bool) -> dict:
    p, b = row.paper, row.breakdown
    state, code = outcome.state, outcome.reason
    available = bool(p.abstract and p.abstract.strip())
    if state == "pending":
        state = "not_requested" if enabled else "disabled"
        code = state
    if outcome.result and outcome.result.fact_sources is not None:
        check_fact_sources(outcome.result, p.abstract or "")
    analysis = outcome.result.model_dump(exclude_unset=True) if outcome.result else None
    topics = [t.name for t in b.topics]
    fields = ("title", "abstract", "phrase") if en else ("标题", "摘要", "连续短语")
    reasons = []
    for hit in b.keywords:
        matches = ", ".join(n for n, v in zip(fields, (hit.T, hit.A, hit.P), strict=True) if v)
        reasons.append(f"{hit.term} ({matches}) +{hit.points:f}")
    reasons.append(("Topics" if en else "主题") + f" +{b.topic_points:f}")
    reasons.append(("Freshness" if en else "新近度") + f" +{b.freshness_points:.4f}")
    if b.future_publication:
        reasons.append("Publication after batch start" if en else "首版晚于批次启动")
    relevance = analysis and analysis["relevance_to_user"]
    questions = analysis and analysis["potential_research_questions"]
    detail = b.model_dump(mode="json", exclude={"reason"})
    item = _clean(
        {
            "rank": row.position,
            "source": p.source,
            "paper_id": p.paper_id,
            "version_no": p.version_no,
            "title": p.title,
            "authors": list(p.authors),
            "published_at": stamp(p.published_at),
            "updated_at": stamp(p.updated_at),
            "abstract_available": available,
            "score": format(row.score, ".4f"),
            "score_units": row.score_units,
            "breakdown": detail,
            "reason": " · ".join(reasons),
            "topics": topics,
            "analysis_state": state,
            "reason_code": code,
            "analysis": analysis,
            "relevance": relevance
            or (
                ("Potential overlap with " if en else "可能关联的命中主题为 ")
                + ", ".join(topics)
            ),
            "relevance_source": "ai" if relevance else "topics",
            "questions": questions
            or (
                ["Which evaluation protocol and baselines are used?"]
                if en
                else ["论文采用了什么评价协议和对比基线？"]
            ),
            "question_source": "ai" if questions else "template",
        }
    )
    if code == "no_verified_facts":
        excerpts = source_excerpts(
            segments(p.abstract or ""), {"summary": None, "main_contributions": []}
        )
        item["source_excerpts"] = [
            {
                "field": e["field"],
                "quote": e["quote"] if _clean(e["quote"]) == e["quote"] else None,
            }
            for e in excerpts
        ]
    item["paper_url"] = _link(p, False)
    item["pdf_url"] = _link(p, True)
    if analysis:
        for raw, public in zip(
            analysis.get("source_excerpts") or [],
            item["analysis"].get("source_excerpts") or [],
            strict=True,
        ):
            if raw["quote"] != public["quote"]:
                public["quote"] = None
        # Never label a sanitized excerpt as an exact quotation.
        for raw, public in zip(analysis["evidence"], item["analysis"]["evidence"], strict=True):
            if raw["quote"] != public["quote"]:
                public["quote"] = None
    return item


def build(
    batch: FrozenBatch,
    cfg: Settings,
    ranking: RankedBatch,
    analyses: AnalysisBatch,
    generated_at: datetime,
) -> ReportData:
    """Localize from structured hits, including historical Chinese ranking reasons."""
    spec = batch.spec
    if not spec.run_id == ranking.run_id == analyses.run_id:
        raise ValueError("mixed runs")
    en = cfg.llm.language == "en"
    members = {m.paper.paper_id: m for m in batch.members}
    items = []
    warnings = collection_warnings(batch, en)
    incomplete = batch.coverage != "complete"
    for row in ranking.recommendations:
        key = row.paper.paper_id
        member = members[key]
        item = _item(row, analyses.items[key], cfg.llm.enabled, en)
        item.update(discovery_kind=member.discovery_kind, via=member.via)
        state = item["analysis_state"]
        attempts = batch.diagnostics.get("analysis_attempts", {}).get(key, [])
        if attempts and any("response" in attempt for attempt in attempts):
            item["model_attempts"] = [
                response_metadata(attempt.get("response", {})) for attempt in attempts
            ]
        if attempts and state in {"failed", "success"} and "quality" in attempts[-1]:
            counts = attempts[-1]["quality"]
            if isinstance(counts, dict) and all(
                type(counts.get(k)) is int for k in QUALITY_KEYS
            ):
                item["analysis_quality"] = {k: counts[k] for k in QUALITY_KEYS}
        if state in {"failed", "budget_exhausted", "no_abstract"}:
            incomplete = True
            reason = label(item["reason_code"] or state, en)
            warnings.append(
                (
                    f"Analysis incomplete for rank {row.position} — "
                    if en
                    else f"第 {row.position} 名分析未完成 — "
                )
                + reason
            )
        items.append(item)
    stats = collection_stats(batch)
    stats["recommended"] = len(items)
    counts = Counter(item["analysis_state"] for item in items)
    for state in (
        "success",
        "cached",
        "disabled",
        "not_requested",
        "no_abstract",
        "failed",
        "budget_exhausted",
    ):
        stats["analysis_failed" if state == "failed" else state] = counts[state]
    return ReportData(
        run_id=str(spec.run_id),
        language=cfg.llm.language,
        started_at=stamp(spec.started_at),
        generated_at=stamp(generated_at),
        coverage=batch.coverage,
        query={
            "source": spec.source,
            "window_start": stamp(spec.window_start),
            "window_end": stamp(spec.window_end),
            "query_hash": spec.query_hash,
        },
        ranker_version=ranking.ranker_version,
        stats=stats,
        items=items,
        warnings=warnings,
        incomplete=incomplete,
    )
