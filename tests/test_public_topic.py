"""Offline public-column coverage: topic policy, provenance, archive and legacy imports."""

import copy
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from test_stage5 import entry, feed

from researchgraph.collectors import ArxivCollector
from researchgraph.collectors.query import QueryPlan
from researchgraph.config import load_public_settings, load_settings
from researchgraph.dashboard import build_static_demo
from researchgraph.public_hub import (
    PUBLIC_COLUMN_NAME,
    build_public_hub,
    public_extension,
)
from scripts import daily_report, public_window_compare

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 21, 23, 59, tzinfo=UTC)

RELEVANT = [
    (
        10001,
        "Temporal Graph Learning with Adaptive Memory",
        "We study temporal graph learning and dynamic link prediction on evolving graphs.",
    ),
    (
        10002,
        "Inductive Link Prediction for Dynamic Graphs",
        "We propose a method for dynamic link prediction and graph link prediction.",
    ),
    (
        10003,
        "Graph Domain Adaptation for Sparse Interaction Networks",
        "We study graph domain adaptation and graph transfer learning "
        "under graph distribution shift.",
    ),
]
OFF_TOPIC = (
    10004,
    "Forecasting Urban Water Demand with Seasonal Time Series",
    "We forecast water consumption using weather and calendar data. No graph methods.",
)
WEAK_MENTION = (
    10005,
    "A Water Demand Study",
    "We mention temporal graph learning only in passing while forecasting water demand.",
)
MOLECULAR = (
    10006,
    "Graph Neural Networks for Molecular Property Prediction",
    "We propose a graph encoder for molecules.",
)


def generate(output: Path, papers, now=NOW) -> int:
    def respond(request):
        return httpx.Response(200, content=feed(*(entry(*paper) for paper in papers)))

    with ArxivCollector(transport=httpx.MockTransport(respond), clock=lambda: now) as collector:
        return daily_report.generate(output, collector=collector, clock=lambda: now)


def payload_from_site(path: Path) -> dict:
    html = path.read_text(encoding="utf-8")
    match = re.search(
        r'<script type="application/json" id="payload">(.*?)</script>', html, re.DOTALL
    )
    assert match is not None
    return json.loads(match.group(1))


def test_public_config_is_independent_and_covers_three_directions():
    public = load_public_settings()
    personal = load_settings()
    assert [topic.name for topic in public.research.topics] == [
        "时序图学习",
        "链接预测",
        "图域适应",
    ]
    assert all(topic.role == "core" for topic in public.research.topics)
    assert public.research.require_core is True
    assert public.research.min_score >= 6
    assert public.research.lookback_days == 7
    assert public.research.top_k <= public.research.max_results
    assert public.llm.enabled is False
    # Personal defaults are intentionally untouched.
    assert [topic.name for topic in personal.research.topics][:2] == [
        "Cross-Domain Dynamic Graph Link Prediction",
        "Dynamic Graph Learning",
    ]
    assert personal.research.min_score == 6
    assert personal.research.require_core is True
    assert public.snapshot()[1] != personal.snapshot()[1]

    plan = QueryPlan.build(public, NOW)
    for phrase in (
        "temporal graph learning",
        "temporal link prediction",
        "graph domain adaptation",
    ):
        assert phrase in plan.terms
        assert any(phrase in query for query in plan.queries)
    assert set(public.research.categories) <= set(plan.categories)


def test_public_daily_selects_relevant_tracks_source_and_builds_column_home(tmp_path):
    output = tmp_path / "public-export"
    status = generate(output, [*RELEVANT, OFF_TOPIC, WEAK_MENTION, MOLECULAR])
    assert status == 0
    report = json.loads((output / "report.json").read_bytes())
    public = json.loads((output / "public-hub.json").read_bytes())
    assert report["stats"]["candidates"] == 4
    assert report["stats"]["recommended"] == 3
    assert {item["title"] for item in report["items"]} == {paper[1] for paper in RELEVANT}
    assert OFF_TOPIC[1] not in {item["title"] for item in report["items"]}
    assert WEAK_MENTION[1] not in {item["title"] for item in report["items"]}
    assert all(item["analysis_state"] == "disabled" for item in report["items"])
    for item in report["items"]:
        assert re.fullmatch(r"https://arxiv\.org/abs/9912\.\d{5}v1", item["paper_url"])
    assert {item["paper_url"] for item in public["report"]["items"]} == {
        item["paper_url"] for item in report["items"]
    }
    extension = public["extension"]
    assert extension == public_extension(load_public_settings())
    assert extension["name"] == PUBLIC_COLUMN_NAME
    assert public["report"]["query"]["source"] == "arxiv"
    assert (
        public["report"]["query"]["query_hash"]
        == QueryPlan.build(load_public_settings(), NOW).spec.query_hash
    )
    assert "abstract" not in public["report"]["items"][0]

    site = build_public_hub([output / "public-hub.json"], tmp_path / "public-site")
    data = payload_from_site(site)
    assert data["publicColumn"] == {
        "id": extension["id"],
        "name": PUBLIC_COLUMN_NAME,
        "source": "arXiv",
    }
    assert data["batches"][0]["scope"]["extension"] == extension["id"]
    assert "publicColumn" in site.read_text(encoding="utf-8")


def test_public_empty_result_is_zero_and_extension_tracks_policy_changes(tmp_path):
    output = tmp_path / "empty-export"
    assert generate(output, [OFF_TOPIC, MOLECULAR]) == 0
    report = json.loads((output / "report.json").read_bytes())
    public = json.loads((output / "public-hub.json").read_bytes())
    assert report["stats"]["candidates"] == 0
    assert report["stats"]["recommended"] == 0
    assert report["items"] == [] and public["report"]["items"] == []
    site = build_public_hub([output / "public-hub.json"], tmp_path / "empty-site")
    data = payload_from_site(site)
    assert data["batches"][0]["items"] == []
    assert data["publicColumn"]["name"] == PUBLIC_COLUMN_NAME

    base = load_public_settings()
    changed = base.model_copy(deep=True)
    changed.research.min_score += 1
    assert (
        QueryPlan.build(base, NOW).spec.query_hash
        == QueryPlan.build(changed, NOW).spec.query_hash
    )
    assert public_extension(base)["id"] != public_extension(changed)["id"]


def test_public_archive_legacy_import_and_private_extension_fields(tmp_path):
    outputs = []
    for day in (0, 1):
        output = tmp_path / f"day-{day}"
        assert generate(output, [*RELEVANT, OFF_TOPIC], NOW + timedelta(days=day)) == 0
        outputs.append(output / "public-hub.json")
    site = build_public_hub(outputs, tmp_path / "archive-site")
    data = payload_from_site(site)
    assert len(data["batches"]) == 2
    assert len({batch["time"][:10] for batch in data["batches"]}) == 2

    legacy = json.loads(outputs[0].read_bytes())
    legacy.pop("extension")
    legacy_file = tmp_path / "legacy-public-hub.json"
    legacy_file.write_text(json.dumps(legacy), encoding="utf-8")
    legacy_site = build_public_hub([legacy_file], tmp_path / "legacy-site")
    legacy_data = payload_from_site(legacy_site)
    assert legacy_data["publicColumn"] == {
        "id": None,
        "name": "公开 arXiv 日报",
        "source": "arXiv",
    }
    assert legacy_data["batches"][0]["scope"]["extension"] is None

    injected = copy.deepcopy(json.loads(outputs[0].read_bytes()))
    injected["extension"]["private"] = "PRIVATE-EXTENSION"
    injected_file = tmp_path / "injected-public-hub.json"
    injected_file.write_text(json.dumps(injected), encoding="utf-8")
    try:
        build_public_hub([injected_file], tmp_path / "rejected-extension")
    except ValueError:
        pass
    else:
        raise AssertionError("unexpected public extension field was accepted")
    assert not (tmp_path / "rejected-extension").exists()


def test_window_comparison_uses_shared_cutoff_and_real_14_day_policy(tmp_path):
    baseline_output = tmp_path / "seven-day"
    assert generate(baseline_output, [*RELEVANT, OFF_TOPIC]) == 0
    baseline_public = baseline_output / "public-hub.json"
    baseline = json.loads(baseline_public.read_bytes())["report"]
    plan_dir = tmp_path / "comparison-plan"
    plan = public_window_compare.build_comparison(baseline_public, plan_dir)
    assert plan["network_query_performed"] is False
    assert plan["reference"]["window_end"] == baseline["query"]["window_end"]
    assert plan["reference"]["raw_entries"] == 4
    assert plan["reference"]["candidates"] == 3
    assert plan["reference"]["recommended"] == 3
    assert plan["reference"]["coverage"] == "complete"
    assert plan["comparison"]["window_end"] == plan["reference"]["window_end"]
    assert plan["comparison"]["window_start"] != plan["reference"]["window_start"]
    assert (
        plan["comparison"]["window_start"]
        == (
            datetime.fromisoformat(plan["reference"]["window_end"]) - timedelta(days=14)
        ).isoformat()
    )
    assert plan["comparison"]["query_hash"] == plan["reference"]["query_hash"]
    assert plan["comparison"]["status"] == "not_run_network_not_authorized"
    assert plan["comparison"]["raw_entries"] is None
    assert plan["comparison"]["candidates"] is None
    assert plan["comparison"]["recommended"] is None
    assert plan["comparison"]["coverage"] == "not_run"

    older = entry(
        10007,
        "Graph Domain Adaptation with Structural Alignment",
        "We study graph domain adaptation for source and target graphs.",
    ).replace("2026-12-20T10:00:00Z", "2026-12-10T10:00:00Z")

    # A paper older than seven days but inside fourteen days is visible only to
    # the comparison window. All other policy inputs stay identical.
    papers = [
        *(entry(*paper) for paper in [*RELEVANT, OFF_TOPIC]),
        older,
    ]

    def respond(request):
        return httpx.Response(200, content=feed(*papers))

    observed = NOW + timedelta(hours=3)
    with ArxivCollector(
        transport=httpx.MockTransport(respond), clock=lambda: observed
    ) as collector:
        record = public_window_compare.build_comparison(
            baseline_public,
            tmp_path / "fourteen-day",
            days=14,
            collector=collector,
            clock=lambda: observed,
        )
    assert record["network_query_performed"] is False
    assert record["comparison"]["status"] == "complete"
    assert record["comparison"]["window_end"] == record["reference"]["window_end"]
    assert record["comparison"]["raw_entries"] == 5
    assert record["comparison"]["candidates"] == 4
    assert record["comparison"]["recommended"] == 4
    assert record["comparison"]["coverage"] == "complete"
    assert record["comparison"]["extension"] != record["reference"]["extension"]
    assert (tmp_path / "fourteen-day" / "comparison.json").is_file()
    report = json.loads((tmp_path / "fourteen-day" / "report.json").read_bytes())
    assert datetime.fromisoformat(report["query"]["window_end"]) == datetime.fromisoformat(
        baseline["query"]["window_end"]
    )
    assert (
        datetime.fromisoformat(report["query"]["window_end"])
        - datetime.fromisoformat(report["query"]["window_start"])
    ) == timedelta(days=14)
    assert datetime.fromisoformat(report["started_at"]) == observed
    assert datetime.fromisoformat(report["generated_at"]) == observed


def test_authorized_window_comparison_keeps_failed_result_and_stops_at_one_request(
    tmp_path, monkeypatch
):
    baseline = tmp_path / "seven-day"
    assert generate(baseline, [*RELEVANT]) == 0
    requests = []

    def refuser(request):
        requests.append(request)
        return httpx.Response(503)

    transport = httpx.MockTransport(refuser)
    monkeypatch.setattr(
        public_window_compare.httpx, "HTTPTransport", lambda **kwargs: transport
    )
    out = tmp_path / "failed"
    record = public_window_compare.build_comparison(
        baseline / "public-hub.json",
        out,
        allow_network=True,
        clock=lambda: NOW + timedelta(hours=3),
    )
    assert len(requests) == record["network_requests"] == 1
    assert record["http_status"] == 503 and record["network_query_performed"]
    assert record["comparison"]["status"] == record["comparison"]["coverage"] == "failed"
    assert record["comparison"]["recommended"] is None
    assert {p.name for p in out.iterdir()} == {"comparison.json"}
    assert json.loads((out / "comparison.json").read_bytes()) == record


def test_default_and_fictional_demo_are_separate_from_public_column(tmp_path):
    personal = load_settings()
    assert personal.research.min_score == 6
    assert personal.research.top_k == 20
    demo = build_static_demo(tmp_path / "demo")
    data = payload_from_site(demo)
    assert data["demo"] is True
    assert "publicHub" not in data and "publicColumn" not in data
    assert PUBLIC_COLUMN_NAME not in demo.read_text(encoding="utf-8")
