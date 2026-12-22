"""DeepSeek compact responses: bounded normalization and value-free diagnostics."""

import re

FACTS = (
    "summary",
    "research_problem",
    "motivation",
    "core_assumption",
    "method",
    "main_contributions",
    "datasets",
    "evaluation_protocol",
    "baselines",
    "main_findings",
    "limitations",
)
LIST_FIELDS = {"main_contributions", "datasets", "baselines", "main_findings", "limitations"}
_ALIASES = {
    "contribution": "main_contributions",
    "main_contribution": "main_contributions",
    "contributions": "main_contributions",
    "finding": "main_findings",
    "main_finding": "main_findings",
    "findings": "main_findings",
    "dataset": "datasets",
    "baseline": "baselines",
    "limitation": "limitations",
}
_MISSING = object()
_PATH = re.compile(
    r"(?:response|facts(?:\[[0-7]\](?:\.(?:field|text|value|sentence_ids?|extra))?)?"
    r"|questions(?:\[[01]\])?|relevance(?:\.(?:text|level|sentence_ids?|extra))?"
    r"|analysis_scope|extra)(?:\[[0-7]\])?"
)
_EXPECTED = {
    "object",
    "up_to_8_facts",
    "up_to_2_questions",
    "nonblank_string",
    "known_field",
    "single_value",
    "one_citation_form",
    "sentence_number",
    "one_to_eight_ids",
    "relevance_level",
    "abstract_only",
    "no_extra_fields",
    "supported_fact",
}
_TYPES = {"missing", "null", "boolean", "integer", "number", "string", "object", "array"}
_REASONS = {
    "type",
    "unknown",
    "duplicate",
    "ambiguous",
    "out_of_range",
    "limit",
    "unexpected",
    "unsupported",
    "blank",
}


def safe_issues(raw: object) -> list[dict]:
    """Project only locally defined paths and labels, including during replay."""
    if not isinstance(raw, list):
        return []
    return [
        {k: issue[k] for k in ("path", "expected", "actual", "reason")}
        for issue in raw[:16]
        if isinstance(issue, dict)
        and all(isinstance(issue.get(k), str) for k in ("path", "expected", "actual", "reason"))
        and _PATH.fullmatch(issue["path"])
        and issue["expected"] in _EXPECTED
        and issue["actual"] in _TYPES
        and issue["reason"] in _REASONS
    ]


def _issue(issues: list, path: str, expected: str, value: object, reason: str = "type") -> None:
    if len(issues) >= 16:
        return
    kind = {
        str: "string",
        int: "integer",
        float: "number",
        list: "array",
        dict: "object",
        bool: "boolean",
        type(None): "null",
    }.get(type(value), "missing")
    issues.append(dict(path=path, expected=expected, actual=kind, reason=reason))


def _text(value: object, path: str, issues: list) -> bool:
    if isinstance(value, str) and value.strip() not in {"", "...", "…"}:
        return True
    _issue(
        issues, path, "nonblank_string", value, "blank" if isinstance(value, str) else "type"
    )
    return False


def _ids(row: dict, path: str, limit: int, issues: list) -> list[int]:
    if "sentence_id" in row and "sentence_ids" in row:
        _issue(
            issues, path + ".sentence_id", "one_citation_form", row["sentence_id"], "ambiguous"
        )
        return []
    key = "sentence_ids" if "sentence_ids" in row else "sentence_id"
    raw = row.get(key, _MISSING)
    values = raw if isinstance(raw, list) else [raw]
    if not 1 <= len(values) <= 8:
        _issue(issues, path + "." + key, "one_to_eight_ids", raw, "limit")
        return []
    ids = []
    for index, value in enumerate(values):
        location = path + "." + key + (f"[{index}]" if isinstance(raw, list) else "")
        number = value
        if isinstance(value, str) and re.fullmatch("[1-9][0-9]{0,5}", value.strip()):
            number = int(value.strip())
        if type(number) is not int:
            _issue(issues, location, "sentence_number", value)
            return []
        if not 1 <= number <= limit:
            _issue(issues, location, "sentence_number", value, "out_of_range")
            return []
        if number not in ids:
            ids.append(number)
    return ids


def _fact(row: object, path: str, limit: int, issues: list):
    if not isinstance(row, dict):
        _issue(issues, path, "object", row)
        return None
    if set(row) - {"field", "text", "value", "sentence_id", "sentence_ids"}:
        _issue(issues, path + ".extra", "no_extra_fields", row, "unexpected")
        return None
    field = row.get("field", _MISSING)
    name = field.strip().removeprefix("/").casefold() if isinstance(field, str) else ""
    name = _ALIASES.get(name, name)
    if name not in FACTS:
        _issue(issues, path + ".field", "known_field", field, "unknown")
        return None
    if "text" in row and "value" in row:
        _issue(issues, path + ".text", "single_value", row["text"], "ambiguous")
        return None
    key = "value" if "value" in row else "text"
    text = row.get(key, _MISSING)
    if not _text(text, path + "." + key, issues):
        return None
    ids = _ids(row, path, limit, issues)
    return (name, text, ids) if ids else None


def _relation(row: object, limit: int, issues: list):
    if row is None or row == "insufficient":
        return None
    if not isinstance(row, dict):
        _issue(issues, "relevance", "object", row)
        return None
    if set(row) - {"level", "text", "sentence_id", "sentence_ids"}:
        _issue(issues, "relevance.extra", "no_extra_fields", row, "unexpected")
        return None
    level = row.get("level", _MISSING)
    if isinstance(level, str):
        level = level.strip().casefold()
    if level == "insufficient":
        return None
    if level not in ("direct", "related", "background"):
        _issue(issues, "relevance.level", "relevance_level", level, "unknown")
        return None
    text = row.get("text", _MISSING)
    if not _text(text, "relevance.text", issues):
        return None
    ids = _ids(row, "relevance", limit, issues)
    return (level, text, ids) if ids else None


def expand_compact(
    payload: dict, spans: list[str], issues: list, supported
) -> tuple[dict, list[dict]]:
    """Discard a malformed item without changing any other item's source binding."""
    if not isinstance(payload, dict):
        _issue(issues, "response", "object", payload)
        raise ValueError("invalid compact object")
    if "facts" not in payload:
        _issue(issues, "facts", "up_to_8_facts", _MISSING)
        raise ValueError("missing fact list")
    if set(payload) - {"facts", "relevance", "questions", "analysis_scope"}:
        _issue(issues, "extra", "no_extra_fields", payload, "unexpected")
        raise ValueError("unknown compact keys")
    if payload.get("analysis_scope", "abstract_only") != "abstract_only":
        _issue(issues, "analysis_scope", "abstract_only", payload["analysis_scope"], "unknown")
        raise ValueError("invalid scope")
    facts = payload.get("facts", _MISSING)
    if not isinstance(facts, list) or len(facts) > 8:
        _issue(
            issues,
            "facts",
            "up_to_8_facts",
            facts,
            "limit" if isinstance(facts, list) else "type",
        )
        raise ValueError("invalid fact list")
    data = {name: [] if name in LIST_FIELDS else None for name in FACTS}
    refs = []
    sources = []
    for i, row in enumerate(facts):
        path = f"facts[{i}]"
        fact = _fact(row, path, len(spans), issues)
        if not fact:
            continue
        field, text, ids = fact
        ids = [n for n in ids if supported(field, text, spans[n - 1])]
        if not ids:
            _issue(
                issues,
                path + (".value" if "value" in row else ".text"),
                "supported_fact",
                text,
                "unsupported",
            )
            continue
        target = "/" + field
        if field in LIST_FIELDS:
            target += f"/{len(data[field])}"
            data[field].append(text)
        elif data[field] is None:
            data[field] = text
        else:
            _issue(issues, path + ".field", "single_value", field, "duplicate")
            continue
        refs.append({"field": target, "sentence_ids": ids})
        sources.append({"field": target, "fact_index": i, "sentence_ids": ids})

    relevance = _relation(payload.get("relevance"), len(spans), issues)
    level, explanation = "insufficient", None
    if relevance:
        level, explanation, ids = relevance
        refs.append({"field": "/relevance_level", "sentence_ids": ids})

    questions = payload.get("questions")
    if questions is None:
        questions = []
    if isinstance(questions, str):
        questions = [questions]
    if not isinstance(questions, list) or len(questions) > 2:
        _issue(
            issues,
            "questions",
            "up_to_2_questions",
            questions,
            "limit" if isinstance(questions, list) else "type",
        )
        questions = []
    return dict(
        data,
        analysis_scope="abstract_only",
        evidence=refs,
        unverified_fields=[],
        potential_research_questions=[
            q for i, q in enumerate(questions) if _text(q, f"questions[{i}]", issues)
        ],
        relevance_level=level,
        relevance_to_user=explanation,
    ), sources
