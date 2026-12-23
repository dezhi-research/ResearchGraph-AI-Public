"""View-only integrity metadata for recommendation trends."""

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from researchgraph.dashboard import _demo, _read, build_dashboard, render_page
from researchgraph.insights import keyword_evidence
from researchgraph.studio import Studio

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "zh-CN" / "brief.json"


def sample():
    return json.loads(SAMPLE.read_bytes())


def publish(root, report):
    path = root / "reports" / report["started_at"][:10] / report["run_id"] / "report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def stored(root):
    batches, skipped = _read(root / "reports")
    assert skipped == 0
    return batches


def test_projection_separates_collection_and_ai_metadata(tmp_path):
    report = sample()
    publish(tmp_path, report)
    batch = stored(tmp_path)[0]
    assert batch["collection_status"] == "complete"
    assert batch["analysis_status"] == "disabled"
    assert batch["analysis_counts"] == {
        "complete": 0,
        "not_requested": 0,
        "disabled": len(report["items"]),
        "incomplete": 0,
        "unknown": 0,
    }
    assert batch["scope"]["query_hash"] == report["query"]["query_hash"]
    assert batch["scope"]["source"] == report["query"]["source"]
    assert batch["scope"]["ranker_version"] == report["ranker_version"]
    assert batch["scope"]["window_start"] == report["query"]["window_start"]
    assert batch["scope"]["window_end"] == report["query"]["window_end"]
    assert batch["generated_at"] == "2026-06-12T12:00:00+00:00"


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("success", "partial"),
        ("cached", "partial"),
        ("failed", "incomplete"),
        ("not_requested", "optional-mixed"),
        ("disabled", "disabled"),
    ],
)
def test_analysis_state_groups_and_missing_is_not_off(tmp_path, state, expected):
    report = sample()
    report["items"][0]["analysis_state"] = state
    path = publish(tmp_path, report)
    first = _read(tmp_path / "reports")[0][0]
    # A defaulted missing field is explicitly unknown, even though Paper has a default.
    report["items"][1].pop("analysis_state")
    path.write_text(json.dumps(report), encoding="utf-8")
    second = _read(tmp_path / "reports")[0][0]
    assert first["analysis_status"] == expected
    assert second["analysis_status"] == ("incomplete" if state == "failed" else "unknown")
    assert second["analysis_counts"]["unknown"] == 1
    remaining = (
        "not_requested"
        if state == "not_requested"
        else "disabled"
        if state == "disabled"
        else "complete"
        if state in {"success", "cached"}
        else expected
    )
    assert second["analysis_counts"][remaining] == 1


def test_explicit_not_requested_is_not_unknown(tmp_path):
    report = sample()
    for item in report["items"]:
        item["analysis_state"] = "not_requested"
    publish(tmp_path, report)
    batch = stored(tmp_path)[0]
    assert batch["analysis_status"] == "not_requested"
    assert batch["analysis_counts"]["unknown"] == 0


@pytest.mark.parametrize(
    ("present", "value", "expected"),
    [
        (True, "partial", "incomplete"),
        (True, "truncated", "incomplete"),
        (True, "failed", "incomplete"),
        (False, None, "unknown"),
    ],
)
def test_collection_status_comes_from_coverage_not_legacy_incomplete(
    tmp_path, present, value, expected
):
    report = sample()
    report["incomplete"] = False
    if present:
        report["coverage"] = value
    else:
        report.pop("coverage")
    publish(tmp_path, report)
    batch = stored(tmp_path)[0]
    assert batch["collection_status"] == expected
    assert batch["incomplete"] is False


def test_ai_failure_does_not_change_collection_status(tmp_path):
    report = sample()
    report["coverage"] = "complete"
    report["items"][0]["analysis_state"] = "failed"
    publish(tmp_path, report)
    batch = stored(tmp_path)[0]
    assert batch["collection_status"] == "complete"
    assert batch["analysis_status"] == "incomplete"
    assert batch["incomplete"] is False


def test_missing_scope_metadata_remains_missing(tmp_path):
    report = sample()
    report.pop("query")
    report.pop("ranker_version")
    for item in report["items"]:
        item.pop("analysis_state")
    publish(tmp_path, report)
    batch = stored(tmp_path)[0]
    assert batch["scope"] == {
        "query_hash": None,
        "source": None,
        "ranker_version": None,
        "window_start": None,
        "window_end": None,
    }
    assert batch["analysis_status"] == "unknown"


def test_skipped_corrupt_report_keeps_its_known_date(tmp_path):
    report = sample()
    publish(tmp_path, report)
    corrupt = tmp_path / "reports" / report["started_at"][:10] / "broken" / "report.json"
    corrupt.parent.mkdir(parents=True)
    corrupt.write_text("not json", encoding="utf-8")
    issues = []
    batches, skipped = _read(tmp_path / "reports", issues)
    assert len(batches) == 1 and skipped == 1
    assert issues == [
        {"date": report["started_at"][:10], "code": "report_invalid", "run_id": "broken"}
    ]


def test_all_reports_on_a_day_corrupt_are_not_a_zero_batch(tmp_path):
    report = sample()
    corrupt = tmp_path / "reports" / report["started_at"][:10] / "broken" / "report.json"
    corrupt.parent.mkdir(parents=True)
    corrupt.write_text("not json", encoding="utf-8")
    issues = []
    batches, skipped = _read(tmp_path / "reports", issues)
    assert batches == [] and skipped == 1
    assert issues[0]["date"] == report["started_at"][:10]


def test_static_payload_carries_quality_issues_without_changing_report(tmp_path):
    report = sample()
    doc = publish(tmp_path, report)
    original = doc.read_bytes()
    corrupt = tmp_path / "reports" / report["started_at"][:10] / "broken" / "report.json"
    corrupt.parent.mkdir(parents=True)
    corrupt.write_text("not json", encoding="utf-8")
    out, count, skipped = build_dashboard(tmp_path)
    assert (count, skipped) == (1, 1)
    assert doc.read_bytes() == original
    html = out.read_text(encoding="utf-8")
    payload = json.loads(html.split('id="payload">')[1].split("</script>")[0])
    assert payload["issues"] == [
        {"date": "2026-06-12", "code": "report_invalid", "run_id": "broken"}
    ]
    assert payload["batches"][0]["collection_status"] == "complete"


def test_demo_has_sixty_complete_consistent_editions():
    batches = _demo()
    assert len(batches) == 60
    assert len({batch["id"] for batch in batches}) == 60
    assert {b["collection_status"] for b in batches} == {"complete"}
    assert {b["scope"]["query_hash"] for b in batches} == {"demo-local-recommendations-v1"}
    assert {b["scope"]["ranker_version"] for b in batches} == {"keyword-v3"}
    assert all(b["scope"]["window_start"] and b["scope"]["window_end"] for b in batches)
    assert all(b["analysis_status"] == "disabled" for b in batches)
    assert [batch["time"][:10] for batch in batches] == [
        (date(2026, 6, 12) - timedelta(days=i)).isoformat() for i in range(60)
    ]


def test_demo_keywords_cover_comparison_cases():
    batches = _demo()
    by_day = {batch["time"][:10]: batch for batch in batches}
    current = [f"2026-06-{day:02d}" for day in range(6, 13)]
    previous = [f"2026-06-{day:02d}" for day in range(1, 6)] + ["2026-05-30", "2026-05-31"]

    def count(term, dates):
        return len(
            {
                item["paper_id"]
                for day in dates
                for item in by_day[day]["items"]
                if term in item["keywords"]
            }
        )

    assert count("temporal graph", previous) == 3
    assert count("temporal graph", current) == 8
    assert count("link prediction", previous) == 6
    assert count("link prediction", current) == 0
    assert count("graph learning", previous) == 1
    assert count("graph learning", current) == 2
    assert count("foundation models", previous) == 0
    assert count("foundation models", current) == 4


@pytest.mark.parametrize(
    ("breakdown", "terms", "state"),
    [
        (None, [], "missing"),
        ({}, [], "missing"),
        ({"keywords": None}, [], "malformed"),
        ([], [], "malformed"),
        ({"keywords": []}, [], "valid"),
        ({"keywords": [{"term": "  "}, 3]}, [], "malformed"),
        ({"keywords": [{"term": "Valid Term"}, {"term": 7}]}, ["valid term"], "malformed"),
    ],
)
def test_keyword_evidence_preserves_only_confirmed_terms(breakdown, terms, state):
    assert keyword_evidence(breakdown) == (terms, state)


def test_projection_marks_missing_keyword_details(tmp_path):
    report = sample()
    report["items"][0].pop("breakdown")
    publish(tmp_path, report)
    item = _read(tmp_path / "reports")[0][0]["items"][0]
    assert item["keywords"] == []
    assert item["keyword_evidence"] == "missing"
    assert _read(tmp_path / "reports")[0][0]["collection_status"] == "complete"


def test_projection_marks_partly_malformed_keywords(tmp_path):
    report = sample()
    hits = report["items"][0]["breakdown"]["keywords"]
    expected = [hit["term"] for hit in hits]
    hits.append({"term": " "})
    publish(tmp_path, report)
    item = _read(tmp_path / "reports")[0][0]["items"][0]
    assert item["keywords"] == expected
    assert item["keyword_evidence"] == "malformed"


def test_old_report_without_keyword_evidence_is_unknown_not_zero(tmp_path):
    report = sample()
    report.pop("query")
    report.pop("ranker_version")
    report.pop("coverage")
    report["items"][0].pop("breakdown")
    for item in report["items"]:
        item.pop("analysis_state")
    publish(tmp_path, report)
    batch = _read(tmp_path / "reports")[0][0]
    assert batch["collection_status"] == "unknown"
    assert batch["items"][0]["keyword_evidence"] == "unknown"


def test_keyword_v3_recommended_empty_list_is_an_evidence_anomaly(tmp_path):
    report = sample()
    report["ranker_version"] = "keyword-v3"
    report["items"][0]["breakdown"]["keywords"] = []
    publish(tmp_path, report)
    batch = _read(tmp_path / "reports")[0][0]
    assert batch["items"][0]["keywords"] == []
    assert batch["items"][0]["keyword_evidence"] == "inconsistent"
    html = render_page(dict(batches=[batch], skipped=0, demo=False, key="k", issues=[]))
    payload = json.loads(html.split('id="payload">')[1].split("</script>")[0])
    assert payload["batches"][0]["items"][0]["keyword_evidence"] == "inconsistent"
    assert payload["batches"][0]["items"][1]["keyword_evidence"] == "valid"


@pytest.mark.parametrize(
    ("ranker", "expected"), [("keyword-v1", "uncertain"), (None, "unknown")]
)
def test_historical_ranker_empty_keywords_are_uncertain(tmp_path, ranker, expected):
    report = sample()
    report["items"][0]["breakdown"]["keywords"] = []
    if ranker is None:
        report.pop("ranker_version")
    else:
        report["ranker_version"] = ranker
    publish(tmp_path, report)
    item = _read(tmp_path / "reports")[0][0]["items"][0]
    assert item["keywords"] == []
    assert item["keyword_evidence"] == expected


def _make_unreadable(monkeypatch, name):
    original = Path.iterdir

    def guarded(path):
        if path.name == name:
            raise PermissionError("simulated unreadable day")
        return original(path)

    monkeypatch.setattr(Path, "iterdir", guarded)


def test_unreadable_date_does_not_fail_static_dashboard(tmp_path, monkeypatch):
    report = sample()
    publish(tmp_path, report)
    other = sample()
    other["run_id"] = "1b658d3e-d3cf-4a0b-adbf-3a437f10d4a2"
    other["started_at"] = "2026-06-11T12:00:00Z"
    publish(tmp_path, other)
    _make_unreadable(monkeypatch, "2026-06-11")
    issues = []
    batches, skipped = _read(tmp_path / "reports", issues)
    assert len(batches) == 1 and skipped == 1
    assert issues == [{"date": "2026-06-11", "code": "day_unavailable"}]
    out, count, skipped = build_dashboard(tmp_path)
    assert (count, skipped) == (1, 1)
    payload = json.loads(
        out.read_text(encoding="utf-8").split('id="payload">')[1].split("</script>")[0]
    )
    assert payload["issues"] == issues


def test_unreadable_date_does_not_fail_studio_state(tmp_path, monkeypatch):
    report = sample()
    publish(tmp_path, report)
    other = sample()
    other["run_id"] = "1b658d3e-d3cf-4a0b-adbf-3a437f10d4a2"
    other["started_at"] = "2026-06-11T12:00:00Z"
    publish(tmp_path, other)
    _make_unreadable(monkeypatch, "2026-06-11")
    state = Studio(tmp_path / "researchgraph.yaml").state()
    assert len(state["batches"]) == 1 and state["skipped"] == 1
    assert state["issues"] == [{"date": "2026-06-11", "code": "day_unavailable"}]
