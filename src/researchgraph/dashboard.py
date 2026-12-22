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

from .insights import attach_abstracts, claims, keywords

_MARK = "<!doctype html><!-- ResearchGraph local dashboard v1 -->"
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
        item["keywords"] = keywords(self.breakdown)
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
        return {
            "id": str(self.run_id),
            "time": instant.isoformat(),
            "candidates": self.stats.candidates,
            "items": [p.project() for p in self.items],
            "warnings": self.warnings,
            "incomplete": self.incomplete,
        }


def _linked(path: Path) -> bool:
    return path.is_symlink() or path.resolve() != path


def _read(reports: Path) -> tuple[list[dict], int]:
    batches = []
    skipped = 0
    if reports.exists():
        for day in reports.iterdir():
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day.name):
                continue
            if _linked(day) or not day.is_dir():
                skipped += 1
                continue
            for folder in day.iterdir():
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
    batches = []
    for i, count in enumerate((5, 3, 6, 4, 2, 4, 3)):
        day = datetime(2026, 6, 12, 9, tzinfo=UTC) - timedelta(days=i)
        items = []
        for j in range(count):
            idx = (2 * i + j) % len(_CATALOG)
            title, authors, topic = _CATALOG[idx]
            term = ("temporal graph", "link prediction", "domain shift", "graph learning")[
                idx % 4
            ]
            abstract = f"虚构摘要。该示例围绕{topic}，展示如何追踪关键词 {term}。"
            items.append(
                dict(
                    keywords=list(
                        dict.fromkeys([term, ("graph learning", "transfer learning")[idx % 2]])
                    ),
                    abstract=abstract,
                    analysis_state="disabled",
                    claims=[],
                    paper_id=f"demo-{idx + 1:02d}",
                    version_no=1,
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
                id=f"demo-{i + 1}",
                time=day.isoformat(),
                candidates=(16, 11, 19, 14, 8, 13, 10)[i],
                items=sorted(items, key=lambda p: -p["score"]),
                warnings=[],
                incomplete=False,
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
    batches, skipped = (_demo(), 0) if demo else _read(reports)
    if with_abstracts:
        if demo:
            raise ValueError("Demo cannot read a local database")
        attach_abstracts(root, batches)
    return write_dashboard(reports, batches, skipped, demo=demo)


def write_dashboard(
    reports: Path, batches: list[dict], skipped: int, *, demo: bool = False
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
    html = render_page(dict(batches=batches, skipped=skipped, demo=demo, key=key))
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


def render_page(data: dict, *, live: bool = False) -> str:
    assets = files("researchgraph").joinpath("web")
    template = assets.joinpath("index.html").read_text(encoding="utf-8")
    script = "\n".join(
        assets.joinpath(name).read_text(encoding="utf-8")
        for name in ("library.js", "graph.js", "canvas.js", "studio.js", "app.js")
    )
    script = (
        "(async () => {\n"
        + script
        + "\n})().catch(()=>{const notice=document.getElementById('notice');"
        "notice.hidden=false;notice.textContent='无法载入工作台，请重新打开启动链接。';});"
    )
    style = "\n".join(
        assets.joinpath(n).read_text(encoding="utf-8")
        for n in ("app.css", "studio.css", "graph.css")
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
