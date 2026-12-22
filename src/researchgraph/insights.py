"""Read only the public, evidence-bearing subset needed by the offline library."""

import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from .analysis.compact import FACTS
from .reporting.labels import label
from .reporting.models import _clean


def keyword_evidence(breakdown: object) -> tuple[list[str], str]:
    """Return confirmed terms and whether the recorded hit structure is usable.

    Valid entries are retained even when a sibling entry is malformed, so the
    UI can show confirmed hits while warning that the count may be incomplete.
    """
    if breakdown is None:
        return [], "missing"
    if not isinstance(breakdown, dict):
        return [], "malformed"
    if "keywords" not in breakdown:
        return [], "missing"
    hits = breakdown["keywords"]
    if not isinstance(hits, list):
        return [], "malformed"
    found = {}
    malformed = False
    for hit in hits:
        term = hit.get("term") if isinstance(hit, dict) else None
        if isinstance(term, str) and term.strip():
            key = " ".join(term.split()).lower()
            found[key] = key
        else:
            malformed = True
    return list(found), "malformed" if malformed else "valid"


def keywords(breakdown: dict | None) -> list[str]:
    """Count each matched phrase once per paper, regardless of case."""
    return keyword_evidence(breakdown)[0]


def claims(analysis: dict | None, state: str) -> list[dict]:
    """Retain only claims with visible report citations. Never reconstruct withheld quotes."""
    if not analysis or state not in {"success", "cached"}:
        return []
    evidence = analysis.get("evidence")
    if not isinstance(evidence, list) or analysis.get("analysis_scope") != "abstract_only":
        return []
    quotes = defaultdict(list)
    for ref in evidence:
        if isinstance(ref, dict) and isinstance(ref.get("field"), str):
            quotes[ref["field"]].append(ref.get("quote"))
    sources = analysis.get("fact_sources")
    numbers = {}
    if isinstance(sources, list):
        for src in sources:
            if isinstance(src, dict) and isinstance(src.get("field"), str):
                numbers[src["field"]] = src.get("sentence_ids")
    result = []
    for key in FACTS:
        value = analysis.get(key)
        values = value if isinstance(value, list) else [value]
        for i, text in enumerate(values):
            if not isinstance(text, str) or not text.strip():
                continue
            path = f"/{key}/{i}" if isinstance(value, list) else f"/{key}"
            refs = quotes.get(path)
            if not refs or not all(isinstance(q, str) and q.strip() for q in refs):
                continue
            ids = numbers.get(path)
            if sources is not None and (
                not isinstance(ids, list)
                or len(ids) != len(refs)
                or not all(type(n) is int and n > 0 for n in ids)
            ):
                continue
            result.append(
                {
                    "label": label(key, False),
                    "text": text,
                    "evidence": [
                        {"sentence": ids[j] if ids else None, "quote": q}
                        for j, q in enumerate(refs)
                    ],
                }
            )
    return result


_SELECT = """
SELECT p.paper_id, v.version_no, v.title, v.abstract
FROM run_papers AS r
JOIN papers AS p ON p.paper_pk = r.paper_pk
JOIN paper_versions AS v ON v.version_id = r.version_id AND v.paper_pk = p.paper_pk
JOIN collection_runs AS c ON c.run_id = r.run_id
WHERE r.run_id = ? AND p.source = 'arxiv' AND c.status = 'reported'
"""


def attach_abstracts(root: Path, batches: list[dict]) -> None:
    """Resolve only frozen run members from this workspace, without initializing a DB."""
    path = root.resolve() / "data" / "researchgraph.sqlite3"
    if path.resolve() != path or not path.is_file():
        raise ValueError("Missing or linked local database")
    uri = path.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA trusted_schema = OFF")
        conn.execute("BEGIN")
        for batch in batches:
            papers = {p["paper_id"]: p for p in batch["items"]}
            for paper_id, version, title, abstract in conn.execute(_SELECT, (batch["id"],)):
                p = papers.get(paper_id)
                if (
                    p is not None
                    and version == p["version_no"]
                    and isinstance(title, str)
                    and _clean(title) == p["title"]
                    and isinstance(abstract, str)
                    and abstract.strip()
                ):
                    p["abstract"] = _clean(abstract.strip())
