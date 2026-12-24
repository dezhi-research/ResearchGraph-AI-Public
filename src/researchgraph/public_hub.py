"""Assemble a static website from explicitly exported, model-free public briefs."""

import json
import re
from datetime import UTC
from pathlib import Path

from pydantic import AwareDatetime, TypeAdapter

from .dashboard import _ARXIV, _MARK, Brief, render_page, write_standalone_page
from .insights import keyword_evidence

SCHEMA = "researchgraph-public-brief-v1"
PUBLIC_COLUMN_NAME = "图学习观察"
PUBLIC_EXTENSION_PREFIX = "graph-learning"
_EXTENSION_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
MARK = _MARK + "\n<!-- ResearchGraph public research hub v1 -->"
MAX_BRIEF_BYTES = 2 * 1024 * 1024
_instant = TypeAdapter(AwareDatetime)


def public_extension(settings) -> dict[str, str]:
    """Stable identity for the public column and its full collection/ranking policy."""
    return {
        "id": f"{PUBLIC_EXTENSION_PREFIX}-{settings.snapshot()[1][:16]}",
        "name": PUBLIC_COLUMN_NAME,
    }


def _read_extension(payload: dict) -> dict[str, str] | None:
    value = payload.get("extension")
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"id", "name"}:
        raise ValueError("Invalid public column extension")
    identifier, name = value["id"], value["name"]
    if not isinstance(identifier, str) or not _EXTENSION_ID.fullmatch(identifier):
        raise ValueError("Invalid public column extension")
    if (
        not isinstance(name, str)
        or not name.strip()
        or len(name.strip()) > 80
        or any(ord(character) < 32 for character in name)
    ):
        raise ValueError("Invalid public column extension")
    return {"id": identifier, "name": name.strip()}


def public_report(report: Brief) -> dict:
    """Project trusted public-generator output to the fields the site needs."""
    if len(report.items) != report.stats.recommended:
        raise ValueError("Inconsistent paper count")
    query = report.query or {}
    if query.get("source") != "arxiv" or not re.fullmatch(
        r"[a-f0-9]{64}", str(query.get("query_hash", ""))
    ):
        raise ValueError("Missing public arXiv query provenance")
    scope = {key: query[key] for key in ("source", "query_hash")}
    for key in ("window_start", "window_end"):
        scope[key] = _instant.validate_python(query.get(key)).astimezone(UTC).isoformat()
    items = []
    for paper in report.items:
        if (
            paper.analysis is not None
            or paper.analysis_state != "disabled"
            or not _ARXIV.fullmatch(paper.paper_id)
            or (paper.version_no is not None and paper.version_no < 1)
        ):
            raise ValueError("Public briefs require valid arXiv papers and disabled analysis")
        terms, evidence = keyword_evidence(paper.breakdown)
        keywords = None
        if evidence in {"valid", "malformed"}:
            hits = [{"term": term} for term in terms]
            if evidence == "malformed":
                hits.append({})
            keywords = {"keywords": hits}
        fields = paper.model_dump(
            mode="json",
            include={
                "source",
                "paper_id",
                "version_no",
                "title",
                "authors",
                "published_at",
                "topics",
                "score",
                "reason",
            },
        )
        suffix = f"v{paper.version_no}" if paper.version_no else ""
        items.append(
            dict(
                fields,
                paper_url=f"https://arxiv.org/abs/{paper.paper_id}{suffix}",
                breakdown=keywords,
                analysis_state="disabled",
                questions=[],
                relevance="",
            )
        )
    public = report.model_dump(
        mode="json",
        include={
            "schema_version",
            "run_id",
            "started_at",
            "generated_at",
            "stats",
            "incomplete",
        },
    )
    ranker = report.ranker_version or ""
    return dict(
        public,
        query=scope,
        coverage=report.coverage
        if report.coverage in {"complete", "partial", "truncated", "failed"}
        else None,
        ranker_version=ranker if re.fullmatch(r"[a-z][a-z0-9-]{0,39}", ranker) else None,
        warnings=["本期采集覆盖不完整。"] if report.incomplete else [],
        items=items,
    )


def export_public_brief(raw: str, *, extension: dict | None = None) -> str:
    payload = {"schema": SCHEMA, "report": public_report(Brief.model_validate_json(raw))}
    if extension is not None:
        accepted = _read_extension({"extension": extension})
        if accepted is None:
            raise ValueError("Invalid public column extension")
        payload["extension"] = accepted
    return json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + "\n"


def load_public_batch(path: Path) -> dict:
    path = path.expanduser().absolute()
    if path.resolve() != path or not path.is_file() or path.stat().st_size > MAX_BRIEF_BYTES:
        raise ValueError("Expected an explicit public brief file within the size limit")
    payload = json.loads(path.read_bytes())
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        raise ValueError("Expected a public-hub.json export from the public brief job")
    extension = _read_extension(payload)
    projected = public_report(Brief.model_validate(payload.get("report")))
    brief = Brief.model_validate(projected)
    day = brief.started_at.astimezone(UTC).date().isoformat()
    batch = brief.project(Path(day) / str(brief.run_id))
    batch["scope"]["extension"] = extension["id"] if extension is not None else None
    batch["public_extension"] = extension
    return batch


def build_public_hub(briefs: list[Path], out: Path) -> Path:
    if not briefs:
        raise ValueError("Provide at least one public brief")
    runs: dict[str, dict] = {}
    extensions: list[dict | None] = []
    for path in briefs:
        batch = load_public_batch(path)
        extensions.append(batch.pop("public_extension", None))
        previous = runs.setdefault(batch["id"], batch)
        if previous != batch:
            raise ValueError("Conflicting public brief for the same run")
    batches = sorted(runs.values(), key=lambda b: (b["time"], b["id"]), reverse=True)
    recorded = {json.dumps(value, sort_keys=True) for value in extensions if value is not None}
    one_column = all(value is not None for value in extensions) and len(recorded) == 1
    column = json.loads(next(iter(recorded))) if one_column else None
    data = dict(
        batches=batches,
        skipped=0,
        demo=False,
        publicHub=True,
        key="public-hub-v1",
        issues=[],
        publicColumn={
            "id": column["id"] if column else None,
            "name": column["name"] if column else "公开 arXiv 日报",
            "source": "arXiv",
        },
    )
    content = MARK + render_page(data)[len(_MARK) :]
    return write_standalone_page(out, content, MARK)
