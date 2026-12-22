"""Strict model output and local, character-exact abstract evidence checks."""

import json
import re
from collections.abc import Iterator
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .compact import FACTS, LIST_FIELDS, expand_compact

Line = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]


class StrictResponse(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Evidence(StrictResponse):
    field: Line
    quote: Line


def segments(abstract: str) -> list[str]:
    """Return original spans without normalizing Unicode, decimals or internal spaces."""
    return [
        part for part in re.split(r"(?<=[.!?])\s+|(?<=[。！？])\s*", abstract.strip()) if part
    ]


class FactSource(StrictResponse):
    """Local mapping from an accepted field to the original compact response and abstract."""

    field: Line
    fact_index: int = Field(ge=0, le=7)
    sentence_ids: list[Annotated[int, Field(ge=1)]] = Field(min_length=1, max_length=8)


class Analysis(StrictResponse):
    fact_sources: list[FactSource] | None = Field(default=None, max_length=8)
    # Local extracts only. Absent on historical records to preserve report bytes.
    source_excerpts: list[Evidence] | None = None
    # Optional on read for immutable pre-v3 cached analyses.
    summary: Line | None = None
    relevance_level: Literal["direct", "related", "background", "insufficient"] | None = None
    research_problem: Line | None
    motivation: Line | None
    core_assumption: Line | None
    method: Line | None
    main_contributions: list[Line]
    datasets: list[Line]
    evaluation_protocol: Line | None
    baselines: list[Line]
    main_findings: list[Line]
    limitations: list[Line]
    relevance_to_user: Line | None
    potential_research_questions: list[Line]
    evidence: list[Evidence]
    analysis_scope: Literal["abstract_only"]
    unverified_fields: list[Line]


def _unique(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("duplicate field")
    return obj


def _invalid(_: str) -> None:
    raise ValueError("illegal number")


class InvalidJSON(ValueError):
    """Invalid JSON syntax, duplicate keys or non-finite literals."""


def strict_json(raw: str) -> object:
    try:
        return json.loads(raw, object_pairs_hook=_unique, parse_constant=_invalid)
    except (ValueError, RecursionError) as exc:
        raise InvalidJSON("invalid JSON") from exc


# A sentence-final dot is punctuation. Only absorb a decimal separator before digits.
_NUMBER = re.compile(
    r"(?:[+＋\-−﹣－±]\s*)?(?:\d+(?:[.,．，]\d+)*|[.．]\d+)"
    r"(?:[eE][+\-−]?\d+)?(?:\s*[%％‰‱])?"
)


def _numeric_interiors(abstract: str) -> bytearray:
    """Mark character offsets that would split a value in the original abstract."""
    inside = bytearray(len(abstract) + 1)
    for match in _NUMBER.finditer(abstract):
        start, end = match.span()
        inside[start + 1 : end] = b"\x01" * (end - start - 1)
    return inside


def _occurrences(
    abstract: str, text: str, inside: bytearray, start: int, end: int
) -> Iterator[tuple[int, int]]:
    """Yield intact literal spans, including later or overlapping occurrences."""
    while (left := abstract.find(text, start, end)) != -1:
        right = left + len(text)
        if not inside[left] and not inside[right]:
            yield left, right
        start = left + 1


def _supports(abstract: str, quote: str, literal: str | None, inside: bytearray) -> bool:
    for start, end in _occurrences(abstract, quote, inside, 0, len(abstract)):
        if literal is None or any(_occurrences(abstract, literal, inside, start, end)):
            return True
    return False


_PATH = re.compile(r"/?([a-z_]+)(?:(?:[./](0|[1-9][0-9]{0,5}))|(?:\[(0|[1-9][0-9]{0,5})\]))?")


def _pointer(field: str) -> str | None:
    """Normalize unambiguous spellings only. Never guess an array index."""
    match = _PATH.fullmatch(field)
    if not match:
        return None
    name, plain, bracket = match.groups()
    index = plain or bracket
    if name in LIST_FIELDS:
        return f"/{name}/{index}" if index is not None else None
    if index is None and (name in FACTS or name == "relevance_level"):
        return "/" + name
    return None


def _resolve(refs: list, spans: list[str], stats: dict) -> list[dict]:
    """Keep only bounded, unambiguous references to the supplied abstract."""
    resolved = []
    size = 0
    stats["references"] = len(refs)
    if len(refs) > 128:
        raise ValueError("too many citations")
    for ref in refs:
        if (
            not isinstance(ref, dict)
            or not isinstance(ref.get("field"), str)
            or not ref["field"].strip()
        ):
            raise ValueError("invalid citation")
        path = _pointer(ref["field"])
        if not path:
            stats["unknown_paths"] += 1
        if set(ref) == {"field", "quote"}:
            checked = Evidence.model_validate(ref)
            if path:
                resolved.append({"field": path, "quote": checked.quote})
            continue
        if set(ref) == {"field", "sentence_id"}:
            ids = [ref["sentence_id"]]
        elif set(ref) == {"field", "sentence_ids"} and isinstance(ref["sentence_ids"], list):
            ids = ref["sentence_ids"]
        else:
            raise ValueError("invalid citation format")
        if not ids or len(ids) > 128:
            raise ValueError("invalid citation count")
        for number in ids:
            if isinstance(number, str) and re.fullmatch(r"[1-9][0-9]{0,5}", number):
                number = int(number)
            if type(number) is not int:
                raise ValueError("invalid citation number")
            if not 1 <= number <= len(spans):
                stats["out_of_range"] += 1
                continue
            span = spans[number - 1]
            size += len(span)
            if size > 1_000_000 or len(resolved) >= 128:
                raise ValueError("citation expansion limit")
            if path:
                resolved.append({"field": path, "quote": span})
    if len(resolved) > 128:
        raise ValueError("too many citations")
    return resolved


QUALITY_KEYS = (
    "references",
    "unknown_paths",
    "out_of_range",
    "claims",
    "missing_refs",
    "unsupported",
    "unverified",
    "verified_facts",
)


def _literal(name: str, claim: str) -> str | None:
    if name in {"datasets", "baselines"} or re.search(r"[\d%％‰‱]", claim):
        return claim
    return None


def has_facts(result: Analysis) -> bool:
    """Local excerpts, hypotheses and questions alone never qualify as a success."""
    return any(getattr(result, key) for key in FACTS) and any(
        ref.field != "/relevance_level" for ref in result.evidence
    )


def validate_analysis(
    raw: str,
    abstract: str,
    *,
    diagnostics: dict | None = None,
    compact: bool = False,
    field_issues: list | None = None,
) -> Analysis:
    """Keep supported facts, remapping citations without rewriting the source quotes."""
    stats = diagnostics if diagnostics is not None else {}
    stats.update(dict.fromkeys(QUALITY_KEYS, 0))
    if not isinstance(raw, str) or len(raw) > 1_000_000:
        raise ValueError("invalid response")
    payload = strict_json(raw)
    spans = segments(abstract)
    inside = _numeric_interiors(abstract)
    issues = field_issues if field_issues is not None else []
    submitted = None
    sources = None
    if compact and (
        not isinstance(payload, dict) or "facts" in payload or "evidence" not in payload
    ):

        def supported(name, claim, quote):
            return _supports(abstract, quote, _literal(name, claim), inside)

        normalized, sources = expand_compact(payload, spans, issues, supported)
        submitted = len(payload["facts"])
        payload = normalized
    if not isinstance(payload, dict) or {"source_excerpts", "fact_sources"} & payload.keys():
        raise ValueError("invalid response fields")
    if isinstance(payload.get("evidence"), list):
        payload["evidence"] = _resolve(payload["evidence"], spans, stats)
    parsed = Analysis.model_validate(payload)
    if "summary" not in parsed.model_fields_set or parsed.relevance_level is None:
        raise ValueError("missing semantic analysis fields")
    data = parsed.model_dump(exclude={"fact_sources"})
    quotes: dict[str, list[str]] = {}
    for ref in parsed.evidence:
        quotes.setdefault(ref.field, []).append(ref.quote)
    rejected = dict.fromkeys(p for field in parsed.unverified_fields if (p := _pointer(field)))
    whole_lists = {field.removeprefix("/") for field in parsed.unverified_fields} & LIST_FIELDS
    kept = []
    for name in FACTS:
        value = data[name]
        array = isinstance(value, list)
        accepted = []
        for i, claim in enumerate(value if array else [value]):
            if claim is None:
                continue
            path = f"/{name}/{i}" if array else f"/{name}"
            stats["claims"] += 1
            literal = _literal(name, claim)
            refs = [q for q in quotes.get(path, []) if _supports(abstract, q, literal, inside)]
            if name in whole_lists:
                rejected[path] = None
            if not refs or path in rejected:
                if path in rejected:
                    stats["unverified"] += 1
                elif path not in quotes:
                    stats["missing_refs"] += 1
                else:
                    stats["unsupported"] += 1
                rejected[path] = None
                continue
            new_path = f"/{name}/{len(accepted)}" if array else path
            stats["verified_facts"] += 1
            accepted.append(claim)
            kept.extend({"field": new_path, "quote": q} for q in refs)
        data[name] = accepted if array else next(iter(accepted), None)
    if compact:
        # An explicit null identifies the legacy full-format fallback for this schema.
        data["fact_sources"] = sources
    if sources is not None:
        # Original response positions and compacted field positions are different namespaces.
        accepted_indices = {s["fact_index"] for s in sources}
        rejected = dict.fromkeys(
            f"/facts/{i}" for i in range(submitted) if i not in accepted_indices
        )
        stats["unsupported"] = sum(issue["reason"] == "unsupported" for issue in issues)
        stats["claims"] = submitted
        stats["out_of_range"] += sum(issue["reason"] == "out_of_range" for issue in issues)
    if parsed.relevance_level != "insufficient":
        path = "/relevance_level"
        quote = None
        anchors = {
            ref["quote"]
            for ref in kept
            if ref["field"] in {"/method", "/research_problem", "/summary"}
            or ref["field"].startswith("/main_contributions/")
        }
        # A background comparison alone is not evidence of the authors' task.
        allowed = [
            span
            for span in spans
            if any(anchor in span for anchor in anchors)
            and not re.match(
                r"(?i)^(?:existing|previous|prior|earlier)\s|^(?:已有|现有|以往)", span
            )
        ]
        for candidate in quotes.get(path, []):
            if not _supports(abstract, candidate, None, inside):
                continue
            if parsed.relevance_level == "background" or any(
                candidate in span for span in allowed
            ):
                quote = candidate
                break
        if quote and parsed.relevance_to_user and path not in rejected:
            kept.append({"field": path, "quote": quote})
        else:
            rejected[path] = None
            data.update(relevance_level="insufficient", relevance_to_user=None)
    data["source_excerpts"] = source_excerpts(spans, data)
    data.update(evidence=kept, unverified_fields=list(rejected))
    result = Analysis.model_validate(data)
    check_fact_sources(result, abstract)
    return result


def check_fact_sources(result: Analysis, abstract: str) -> None:
    """Validate local provenance on creation and on cross-run cache binding."""
    if result.fact_sources is None:
        if any(p.startswith("/facts/") for p in result.unverified_fields):
            raise ValueError("missing compact fact sources")
        return
    spans = segments(abstract)
    quotes: dict[str, list[str]] = {}
    for ref in result.evidence:
        if ref.field != "/relevance_level":
            quotes.setdefault(ref.field, []).append(ref.quote)
    expected_fields = set()
    for name in FACTS:
        value = getattr(result, name)
        if isinstance(value, list):
            expected_fields.update(f"/{name}/{i}" for i in range(len(value)))
        elif value is not None:
            expected_fields.add(f"/{name}")
    if quotes.keys() != expected_fields:
        raise ValueError("incomplete fact evidence")
    indices = set()
    previous = -1
    for src in result.fact_sources:
        ids = src.sentence_ids
        if (
            src.fact_index <= previous
            or len(set(ids)) != len(ids)
            or max(ids) > len(spans)
            or quotes.pop(src.field, None) != [spans[n - 1] for n in ids]
        ):
            raise ValueError("invalid fact source")
        previous = src.fact_index
        indices.add(src.fact_index)
    rejected = [p for p in result.unverified_fields if p != "/relevance_level"]
    total = len(indices) + len(rejected)
    expected = [f"/facts/{i}" for i in range(total) if i not in indices]
    if (
        quotes
        or total > 8
        or rejected != expected
        or len(set(result.unverified_fields)) != len(result.unverified_fields)
    ):
        raise ValueError("inconsistent fact sources")


def source_excerpts(spans: list[str], data: dict) -> list[dict]:
    extracts = []
    for kind, missing, pattern, limit in (
        (
            "task",
            not data["summary"],
            r"\bwe (?:study|investigate|address|examine)\b|本文研究",
            1,
        ),
        (
            "method",
            not data["main_contributions"],
            r"\bwe (?:propose|introduce|present|develop)\b|本文提出",
            3,
        ),
    ):
        if missing:
            matches = (s for s in spans if re.search(pattern, s, re.I))
            for _, span in zip(range(limit), matches, strict=False):
                extracts.append({"field": kind, "quote": span})
    return extracts
