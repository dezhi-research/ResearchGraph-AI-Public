"""Dashboard projections are bounded by the original report and frozen run."""

import json
from pathlib import Path

import pytest

from researchgraph.cli import main
from researchgraph.dashboard import Paper
from researchgraph.insights import claims, keywords


def analysis():
    return {
        "analysis_scope": "abstract_only",
        "summary": "Two sentences.",
        "main_findings": ["First.", "Second."],
        "fact_sources": [
            {"field": "/summary", "sentence_ids": [1, 3]},
            {"field": "/main_findings/1", "sentence_ids": [4]},
        ],
        "evidence": [
            {"field": "/summary", "quote": "One."},
            {"field": "/summary", "quote": "Three."},
            {"field": "/main_findings/1", "quote": "Four."},
        ],
        "unknown": "private-value",
    }


@pytest.mark.parametrize("state", ["success", "cached"])
def test_exact_report_citations_only(state):
    doc = analysis()
    result = claims(doc, state)
    assert [r["text"] for r in result] == ["Two sentences.", "Second."]
    assert result[0]["evidence"] == [
        {"sentence": 1, "quote": "One."},
        {"sentence": 3, "quote": "Three."},
    ]
    assert result[1]["evidence"][0]["sentence"] == 4
    assert "private-value" not in json.dumps(result)


@pytest.mark.parametrize("bad", [None, [True, 3], [1], [1, -1], "13"])
def test_misaligned_source_does_not_hide_other_claims(bad):
    doc = analysis()
    doc["fact_sources"][0]["sentence_ids"] = bad
    assert [c["text"] for c in claims(doc, "success")] == ["Second."]


def test_historical_quote_without_sentence_ids():
    doc = analysis()
    del doc["fact_sources"]
    assert claims(doc, "success")[0]["evidence"][0]["sentence"] is None
    doc["evidence"][0]["quote"] = None
    assert [c["text"] for c in claims(doc, "success")] == ["Second."]
    assert not claims(doc, "disabled")
    doc["analysis_scope"] = "unknown"
    assert not claims(doc, "success")


def test_keyword_normalization_and_whitelist():
    assert keywords({"keywords": [{"term": " AI  Test "}, {"term": "ai test"}, 3]}) == [
        "ai test"
    ]
    path = Path(__file__).resolve().parents[1] / "examples/en/brief.json"
    paper = json.loads(path.read_bytes())["items"][0]
    paper.update(analysis=analysis(), analysis_state="success")
    projected = Paper.model_validate(paper).project()
    assert projected["keywords"] == ["dynamic graph", "temporal link prediction"]
    assert len(projected["claims"]) == 2
    assert "analysis" not in projected and "breakdown" not in projected
    assert "private-value" not in json.dumps(projected)


def test_missing_database_preserves_snapshot(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["dashboard"]) == 0
    page = Path("reports/library.html")
    old = page.read_bytes()
    assert main(["dashboard", "--with-abstracts"]) == 1
    assert main(["dashboard", "--with-abstracts", "--demo"]) == 2
    assert page.read_bytes() == old and not Path("data").exists()
