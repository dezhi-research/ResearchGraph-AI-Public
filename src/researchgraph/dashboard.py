"""Build a self-contained reading desk from local report-v1 snapshots."""

import base64
import hashlib
import json
import os
import re
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, FiniteFloat, StrictBool, StrictInt

from .history import ambiguous_boundary, archive_day, audit_published_reports, is_rolling
from .insights import attach_abstracts, claims, keyword_evidence

_MARK = "<!doctype html><!-- ResearchGraph local dashboard v1 -->"
_STATIC_DEMO_MARK = _MARK + "\n<!-- ResearchGraph standalone demo v1 -->"
_ARXIV = re.compile(r"(?:[0-9]{4}\.[0-9]{4,5}|[a-zA-Z][a-zA-Z0-9.-]{0,63}/[0-9]{7})")


class Paper(BaseModel):
    source: Literal["arxiv"]
    paper_id: str = Field(min_length=1)
    version_no: StrictInt | None = None
    title: str = Field(min_length=1)
    authors: list[str]
    published_at: AwareDatetime | None
    topics: list[str]
    score: FiniteFloat
    reason: str
    questions: list[str]
    relevance: str
    paper_url: str | None = None
    breakdown: dict | None = None
    analysis_state: str = "not_requested"
    analysis: dict | None = None

    def project(self):
        item = self.model_dump(mode="json", exclude={"paper_url", "breakdown", "analysis"})
        terms, evidence = keyword_evidence(self.breakdown)
        item["keywords"] = terms
        item["keyword_evidence"] = (
            evidence if "breakdown" in self.model_fields_set else "unknown"
        )
        item["claims"] = claims(self.analysis, self.analysis_state)
        suffix = f"v{self.version_no}" if self.version_no else ""
        expected = f"https://arxiv.org/abs/{self.paper_id}{suffix}"
        if self.paper_url == expected and _ARXIV.fullmatch(self.paper_id):
            item["url"] = expected
        return item


class Stats(BaseModel):
    candidates: StrictInt = Field(ge=0)
    recommended: StrictInt = Field(ge=0)


class Brief(BaseModel):
    schema_version: Literal["report-v1"]
    run_id: UUID
    started_at: AwareDatetime
    stats: Stats
    items: list[Paper]
    warnings: list[str]
    incomplete: StrictBool
    # Optional view-only metadata. Older report-v1 files may not contain it.
    generated_at: AwareDatetime | None = None
    coverage: str | None = None
    ranker_version: str | None = None
    query: dict | None = None

    def collection_status(self) -> str:
        """Keep collection coverage separate from the legacy combined flag."""
        if self.coverage == "complete":
            return "complete"
        if self.coverage in {"partial", "truncated", "failed"}:
            return "incomplete"
        return "unknown"

    def analysis_status(self) -> tuple[str, dict[str, int]]:
        """Read explicit per-item states; never infer a missing state from its default."""
        groups = {
            "complete": {"success", "cached"},
            "not_requested": {"not_requested"},
            "disabled": {"disabled"},
            "incomplete": {"failed", "budget_exhausted", "no_abstract", "pending"},
        }
        counts = {
            name: 0
            for name in ("complete", "not_requested", "disabled", "incomplete", "unknown")
        }
        if not self.items:
            return "not_applicable", counts
        for paper in self.items:
            state = paper.analysis_state if "analysis_state" in paper.model_fields_set else None
            group = next((name for name, values in groups.items() if state in values), None)
            counts[group or "unknown"] += 1
        if counts["incomplete"]:
            return "incomplete", counts
        if counts["unknown"]:
            return "unknown", counts
        if counts["complete"] == len(self.items):
            return "complete", counts
        if counts["complete"]:
            return "partial", counts
        if counts["not_requested"] == len(self.items):
            return "not_requested", counts
        if counts["disabled"] == len(self.items):
            return "disabled", counts
        return "optional-mixed", counts

    def project(self, folder: Path):
        instant = self.started_at.astimezone(UTC)
        if (
            str(self.run_id) != folder.name
            or instant.date().isoformat() != folder.parent.name
            or len(self.items) != self.stats.recommended
            or self.stats.candidates < self.stats.recommended
            or len({p.paper_id for p in self.items}) != len(self.items)
        ):
            raise ValueError("Inconsistent report")
        query = self.query if isinstance(self.query, dict) else {}
        query_hash = query.get("query_hash")
        source = query.get("source")
        window_start = query.get("window_start")
        window_end = query.get("window_end")
        legacy = not any(
            isinstance(value, str) and value
            for value in (query_hash, source, self.ranker_version, window_start, window_end)
        )
        projected_items = []
        for paper in self.items:
            item = paper.project()
            if (
                item["keyword_evidence"] == "unknown"
                and not legacy
                and "breakdown" not in paper.model_fields_set
            ):
                item["keyword_evidence"] = "missing"
            # RankedBatch.recommendations requires keyword hits for keyword-v3.
            # An otherwise well-formed empty list on a recommended item conflicts
            # with that invariant. Older rankers may allow it, so we preserve the
            # item but leave its empty evidence unconfirmed.
            if item["keyword_evidence"] == "valid" and not item["keywords"]:
                if self.ranker_version == "keyword-v3":
                    item["keyword_evidence"] = "inconsistent"
                elif isinstance(self.ranker_version, str) and self.ranker_version:
                    item["keyword_evidence"] = "uncertain"
                else:
                    item["keyword_evidence"] = "unknown"
            projected_items.append(item)
        analysis_status, analysis_counts = self.analysis_status()
        return {
            "id": str(self.run_id),
            "time": instant.isoformat(),
            "archive_day": archive_day(query, instant),
            "rolling": is_rolling(query, instant),
            "ambiguous_intent": ambiguous_boundary(query, instant),
            "collection_intent": None,
            "report_integrity": "unknown",
            "coverage_superseded": False,
            "generated_at": (
                self.generated_at.astimezone(UTC).isoformat() if self.generated_at else None
            ),
            "candidates": self.stats.candidates,
            "items": projected_items,
            "warnings": self.warnings,
            "incomplete": self.incomplete,
            "collection_status": self.collection_status(),
            "analysis_status": analysis_status,
            "analysis_counts": analysis_counts,
            "scope": {
                "query_hash": query_hash if isinstance(query_hash, str) else None,
                "source": source if isinstance(source, str) else None,
                "ranker_version": (
                    self.ranker_version if isinstance(self.ranker_version, str) else None
                ),
                "window_start": window_start if isinstance(window_start, str) else None,
                "window_end": window_end if isinstance(window_end, str) else None,
            },
        }


def _linked(path: Path) -> bool:
    return path.is_symlink() or path.resolve() != path


def _read(reports: Path, issues: list[dict[str, str]] | None = None) -> tuple[list[dict], int]:
    batches = []
    skipped = 0
    if reports.exists():
        for day in reports.iterdir():
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day.name):
                continue
            if _linked(day) or not day.is_dir():
                skipped += 1
                if issues is not None:
                    issues.append({"date": day.name, "code": "day_unavailable"})
                continue
            try:
                folders = list(day.iterdir())
            except OSError:
                skipped += 1
                if issues is not None:
                    issues.append({"date": day.name, "code": "day_unavailable"})
                continue
            for folder in folders:
                if folder.name.startswith("."):
                    continue
                path = folder / "report.json"
                try:
                    if _linked(folder) or _linked(path) or not path.is_file():
                        raise ValueError
                    report = Brief.model_validate_json(path.read_bytes())
                    batches.append(report.project(folder))
                except (ValueError, OSError, OverflowError, RecursionError, RuntimeError):
                    skipped += 1
                    if issues is not None:
                        issues.append(
                            {
                                "date": day.name,
                                "code": "report_invalid",
                                "run_id": folder.name,
                            }
                        )
    batches.sort(key=lambda b: (b["time"], b["id"]), reverse=True)
    return batches, skipped


# Fictional catalog, kept separate from real reports. No arXiv URLs or model responses.
_CATALOG = (
    ("Temporal Graph Learning with Adaptive Memory", "Lin Chen, Maya Lee", "时序图学习"),
    ("Cross-Domain Link Prediction with Structural Priors", "Alex Wu, Jia Lu", "链接预测"),
    ("Graph Contrastive Learning under Distribution Shift", "Bo Lin, Kai Xu", "图对比学习"),
    (
        "Learning Stable Representations for Evolving Networks",
        "Aria Li, Noah Kim",
        "时序图学习",
    ),
    ("Domain Adaptation for Sparse Interaction Graphs", "Jun Xu, Mei Tan", "图域适应"),
    ("A Benchmark for Inductive Link Prediction", "Wei Yan, Sam Liu", "链接预测"),
    ("Temporal Attention over Streaming Edges", "Lin Chen, Yi He", "时序图学习"),
    ("Contrastive Views of Dynamic Neighborhoods", "Noah Kim, Tao Yu", "图对比学习"),
    ("Transfer across Graphs with Missing Features", "Bo Lin, Jia Lu", "图域适应"),
    ("Calibrating Future Edge Probabilities", "Aria Li, Jun Xu", "链接预测"),
    ("Robust Graph Encoders for Noisy Domains", "Alex Wu, Maya Lee", "图域适应"),
    ("Multi-Scale Temporal Graph Embeddings", "Lin Chen, Sam Liu", "时序图学习"),
)


def _demo() -> list[dict]:
    """Sixty fictional editions with stable scope and explicit coverage."""
    # Each row has seven previous-window days followed by seven current days.
    # The series intentionally includes growth, a decline to zero, small samples,
    # a zero baseline and a term with enough support for a normal comparison.
    frequencies = {
        "temporal graph": [1, 0, 1, 0, 1, 0, 0, 1, 1, 2, 0, 1, 1, 2],
        "link prediction": [1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0],
        "graph learning": [0, 0, 1, 0, 0, 0, 0, 0, 1, 1, 0, 0, 0, 0],
        "domain shift": [1, 1, 0, 1, 1, 1, 0, 1, 2, 1, 1, 1, 1, 1],
        "foundation models": [0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 0, 0, 0],
    }
    offsets = {
        "temporal graph": 0,
        "link prediction": 4,
        "graph learning": 7,
        "domain shift": 2,
        "foundation models": 9,
    }
    batches = []
    for i in range(13, -47, -1):
        day = datetime(2026, 6, 12, 9, tzinfo=UTC) - timedelta(days=13 - i)
        day_keywords: dict[int, list[str]] = {}
        # Extend the original two weeks with a separate, deterministic history.
        if i < 0:
            earlier = i < -16
            for term, base, size in [
                ("temporal graph", 0, 3 if earlier else 7),
                ("link prediction", 4, 8 if earlier else 3),
                ("graph learning", 7, 4),
                ("domain shift", 2, 6),
            ]:
                idx = (base + (-i - 1) % size) % len(_CATALOG)
                day_keywords.setdefault(idx, []).append(term)
            if i % 3 == 0:
                alias = "graph encoders" if i % 2 else "graph-encoder"
                day_keywords.setdefault((-i // 3) % 6, []).append(alias)
        for term, counts in frequencies.items() if i >= 0 else ():
            # Number each term independently inside its seven-day window. This
            # keeps a term's demo paper IDs unique within a window and lets two
            # terms point at the same fictional paper without double-counting it.
            window_start = 0 if i < 7 else 7
            serial = sum(counts[window_start:i])
            for _ in range(counts[i]):
                idx = (offsets[term] + serial) % len(_CATALOG)
                day_keywords.setdefault(idx, []).append(term)
                serial += 1
        items = []
        for idx in sorted(day_keywords):
            title, authors, topic = _CATALOG[idx]
            terms = list(dict.fromkeys(day_keywords[idx]))
            # Revised fictional titles make both signals reproducible in the demo.
            revised = i >= 7 and idx in {0, 3, 6, 7}
            if idx in {10, 11} or (revised and idx == 6):
                title += ": Spectral Routing"
            if idx == 1 or (revised and idx in {0, 3, 7}):
                title += ": Memory Replay"
            abstract = f"示例：{topic}。{'、'.join(terms)}。"
            if idx in {0, 4, 8}:
                abstract += " 基于图结构蒸馏的研究。"
            items.append(
                dict(
                    keywords=terms,
                    keyword_evidence="valid",
                    abstract=abstract,
                    analysis_state="disabled",
                    claims=[],
                    paper_id=f"demo-{idx + 1:02d}",
                    version_no=2 if revised else 1,
                    title=title,
                    authors=authors.split(", "),
                    topics=[topic],
                    score=round(15.8 - idx * 0.71, 2),
                    published_at=None,
                    reason=f"示例匹配主题为「{topic}」。分数仅用于演示排序。",
                    relevance="虚构论文，仅用于体验论文库与日报功能。",
                    questions=["论文采用了什么评价协议和对比基线？"],
                )
            )
        batches.append(
            dict(
                rolling=True,
                id=f"demo-{i + 1}" if i >= 0 else f"demo-history-{-i}",
                time=day.isoformat(),
                generated_at=(day + timedelta(days=1, hours=1)).isoformat(),
                candidates=len(items) + 5,
                items=sorted(items, key=lambda p: -p["score"]),
                warnings=[],
                incomplete=False,
                collection_status="complete",
                analysis_status="disabled",
                analysis_counts={
                    "complete": 0,
                    "not_requested": 0,
                    "disabled": len(items),
                    "unknown": 0,
                    "incomplete": 0,
                },
                scope={
                    "query_hash": "demo-local-recommendations-v1",
                    "source": "arxiv",
                    "ranker_version": "keyword-v3",
                    "window_start": (day - timedelta(days=7)).isoformat(),
                    "window_end": day.isoformat(),
                },
            )
        )
    return batches


def build_dashboard(
    root: Path, *, demo: bool = False, with_abstracts: bool = False
) -> tuple[Path, int, int]:
    root = root.resolve()
    reports = root / "reports"
    if _linked(reports):
        raise ValueError("Linked reports directory")
    issues: list[dict[str, str]] = []
    batches, skipped = (_demo(), 0) if demo else _read(reports, issues)
    if not demo:
        skipped = audit_published_reports(root, batches, issues, skipped, strict=False)
    if with_abstracts:
        if demo:
            raise ValueError("Demo cannot read a local database")
        attach_abstracts(root, batches)
    return write_dashboard(reports, batches, skipped, demo=demo, issues=issues)


def write_dashboard(
    reports: Path,
    batches: list[dict],
    skipped: int,
    *,
    demo: bool = False,
    issues: list[dict[str, str]] | None = None,
) -> tuple[Path, int, int]:
    """Render already projected snapshots. Never pass raw database rows or model output."""
    if _linked(reports):
        raise ValueError("Linked reports directory")
    folder = reports / ("demo.html" if demo else "library.html")
    if _linked(folder):
        raise ValueError("Linked dashboard")
    if folder.exists():
        with folder.open("rb") as current:
            if current.read(len(_MARK)) != _MARK.encode():
                raise FileExistsError("Unrelated file")
    key = hashlib.sha256(str(folder).encode()).hexdigest()[:24]
    html = render_page(
        dict(batches=batches, skipped=skipped, demo=demo, key=key, issues=issues or [])
    )
    reports.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=reports, delete=False) as temp:
        tmp = Path(temp.name)
        try:
            temp.write(html.encode())
            temp.close()
            os.replace(tmp, folder)
        finally:
            temp.close()
            tmp.unlink(missing_ok=True)
    return folder, len(batches), skipped


def render_static_demo() -> str:
    """Render the public first-touch demo from built-in fictional data only."""
    batches = _demo()
    sample_date = max(batch["time"] for batch in batches)[:10]
    html = render_page(
        dict(
            batches=batches,
            skipped=0,
            demo=True,
            demoIntro=True,
            sample_date=sample_date,
            key="public-demo-v1",
            issues=[],
        )
    )
    return _STATIC_DEMO_MARK + html[len(_MARK) :]


def build_static_demo(out: Path) -> Path:
    """Create or rebuild a self-contained demo/index.html without touching local data."""
    return write_standalone_page(out, render_static_demo(), _STATIC_DEMO_MARK)


def write_standalone_page(out: Path, html: str, marker: str) -> Path:
    """Write a designated static page without replacing unrelated files."""
    out = out.expanduser().absolute()
    if out.exists() or out.is_symlink():
        if out.is_symlink() or not out.is_dir():
            raise FileExistsError("Demo output must be a directory")
        entries = list(out.iterdir())
        target = out / "index.html"
        if entries and (len(entries) != 1 or entries[0].name != "index.html"):
            raise FileExistsError("Demo output directory must be empty")
    else:
        out.mkdir(parents=True)
        target = out / "index.html"
    if target.exists() or target.is_symlink():
        if target.is_symlink() or not target.is_file():
            raise FileExistsError("Unrelated demo output")
        with target.open("rb") as current:
            encoded_marker = marker.encode("utf-8")
            if current.read(len(encoded_marker)) != encoded_marker:
                raise FileExistsError("Unrelated static site output")
    content = html.encode("utf-8")
    with NamedTemporaryFile(dir=out, delete=False) as temp:
        temporary = Path(temp.name)
        try:
            temp.write(content)
            temp.close()
            os.replace(temporary, target)
        finally:
            temp.close()
            temporary.unlink(missing_ok=True)
    return target


def render_page(data: dict, *, live: bool = False) -> str:
    assets = files("researchgraph").joinpath("web")
    template = assets.joinpath("index.html").read_text(encoding="utf-8")
    script = "\n".join(
        assets.joinpath(name).read_text(encoding="utf-8")
        for name in (
            "library.js",
            "trends.js",
            "discover.js",
            "evolution.js",
            "evolution-view.js",
            "discovery-view.js",
            "graph.js",
            "canvas.js",
            "studio.js",
            "schedule.js",
            "demo-intro.js",
            "onboarding.js",
            "app.js",
        )
    )
    script = (
        "(async () => {\n"
        + script
        + "\n})().catch(()=>{const notice=document.getElementById('notice');"
        "notice.hidden=false;notice.textContent='无法载入工作台，请重新打开启动链接。';});"
    )
    style = "\n".join(
        assets.joinpath(n).read_text(encoding="utf-8")
        for n in ("app.css", "studio.css", "graph.css", "discover.css", "evolution.css")
    )
    if live:
        template = template.replace(
            "default-src 'none';", "default-src 'none'; connect-src 'self';"
        )
    payload = json.dumps(
        data,
        ensure_ascii=True,
        allow_nan=False,
        separators=(",", ":"),
    ).replace("<", "\\u003c")
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    html = (
        _MARK
        + "\n"
        + template.replace("@@DIGEST@@", digest)
        .replace("@@STYLE@@", style)
        .replace("@@SCRIPT@@", script)
        .replace("@@DATA@@", payload)
    )
    return html
