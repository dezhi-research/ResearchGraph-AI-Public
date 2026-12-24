"""Prepare or run one public-column comparison window with a shared cutoff."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "src" / "researchgraph").is_dir():
    sys.path.insert(0, str(ROOT / "src"))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from researchgraph.collectors import ArxivCollector  # noqa: E402
from researchgraph.collectors.atom import FeedError  # noqa: E402
from researchgraph.collectors.query import QueryPlan  # noqa: E402
from researchgraph.config import load_public_settings  # noqa: E402
from researchgraph.public_hub import load_public_batch, public_extension  # noqa: E402
from scripts import daily_report  # noqa: E402

SCHEMA = "researchgraph-public-window-comparison-v1"
ARXIV_QUERY = ("https", "export.arxiv.org", "/api/query")


class OneArxivRequest(httpx.BaseTransport):
    """Allow one bounded arXiv request in a manual comparison."""

    def __init__(self, inner: httpx.BaseTransport):
        self.inner = inner
        self.sent = 0
        self.http_status: int | None = None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if (
            request.method != "GET"
            or (url.scheme, url.host, url.path) != ARXIV_QUERY
            or url.port not in (None, 443)
        ):
            raise FeedError("unexpected_comparison_request")
        if self.sent:
            raise FeedError("comparison_request_limit")
        self.sent += 1
        response = self.inner.handle_request(request)
        self.http_status = response.status_code
        return response

    def close(self) -> None:
        self.inner.close()


def _counts(report: dict) -> dict:
    stats = report.get("stats") if isinstance(report.get("stats"), dict) else {}
    return {
        "raw_entries": stats.get("raw_entries"),
        "candidates": stats.get("candidates"),
        "recommended": stats.get("recommended"),
        "coverage": report.get("coverage"),
    }


def build_comparison(
    reference: Path,
    out: Path,
    *,
    days: int = 14,
    collector=None,
    clock=None,
    allow_network: bool = False,
) -> dict:
    if days < 1:
        raise ValueError("comparison days must be positive")
    if out.exists() or out.is_symlink():
        raise FileExistsError("Choose a new comparison directory")
    cfg = load_public_settings()
    batch = load_public_batch(reference)
    payload = json.loads(reference.read_bytes())
    reference_report = payload["report"]
    baseline_extension = payload.get("extension")
    if baseline_extension != public_extension(cfg):
        raise ValueError("Reference export does not match the current public column policy")
    if reference_report.get("ranker_version") != "keyword-v3":
        raise ValueError("Reference export uses another ranker")
    end = datetime.fromisoformat(batch["scope"]["window_end"]).astimezone(UTC)
    comparison = cfg.model_copy(deep=True)
    comparison.research.lookback_days = days
    same_policy = comparison.model_copy(deep=True)
    same_policy.research.lookback_days = cfg.research.lookback_days
    if same_policy.snapshot()[1] != cfg.snapshot()[1]:
        raise ValueError("Only the lookback window may differ in the comparison policy")
    plan = QueryPlan.build(comparison, end, start=end - timedelta(days=days), end=end)
    if plan.spec.query_hash != batch["scope"]["query_hash"]:
        raise ValueError("Reference export query does not match the public search terms")

    reference_path = reference.with_name("report.json")
    raw_baseline = reference_report
    if reference_path.is_file():
        candidate = json.loads(reference_path.read_bytes())
        if candidate.get("run_id") == reference_report.get("run_id"):
            raw_baseline = candidate
    record = {
        "schema": SCHEMA,
        "network_query_performed": False,
        "network_requests": 0,
        "http_status": None,
        "reference": {
            "run_id": reference_report.get("run_id"),
            "window_start": batch["scope"]["window_start"],
            "window_end": batch["scope"]["window_end"],
            "query_hash": batch["scope"]["query_hash"],
            "ranker_version": reference_report.get("ranker_version"),
            "extension": baseline_extension,
            **_counts(raw_baseline),
        },
        "comparison": {
            "days": days,
            "window_start": plan.spec.window_start.isoformat(),
            "window_end": plan.spec.window_end.isoformat(),
            "query_hash": plan.spec.query_hash,
            "ranker_version": "keyword-v3",
            "extension": public_extension(comparison),
            "same_collection_and_ranking_policy_except_window": True,
            "status": "not_run_network_not_authorized",
            "raw_entries": None,
            "candidates": None,
            "recommended": None,
            "coverage": "not_run",
        },
    }
    if collector is None and not allow_network:
        out.mkdir(parents=True, exist_ok=False)
        (out / "comparison.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return record

    options = {"clock": clock, "lookback_days": days, "window_end": end}
    if collector is not None:
        code = daily_report.generate(out, collector=collector, **options)
    else:
        transport = OneArxivRequest(httpx.HTTPTransport(retries=0, trust_env=False))
        with ArxivCollector(transport=transport, wait=lambda _: None) as arxiv:
            code = daily_report.generate(out, collector=arxiv, **options)
        record["network_query_performed"] = transport.sent > 0
        record["network_requests"] = transport.sent
        record["http_status"] = transport.http_status
    if code == 1:
        out.mkdir(parents=True, exist_ok=False)
        record["comparison"]["status"] = "failed"
        record["comparison"]["coverage"] = "failed"
        (out / "comparison.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return record
    report = json.loads((out / "report.json").read_bytes())
    record["comparison"].update(
        {
            **_counts(report),
            "run_id": report.get("run_id"),
            "status": "incomplete" if code == 3 else "complete",
        }
    )
    (out / "comparison.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument(
        "--allow-network",
        action="store_true",
        help="allow at most one official arXiv request; otherwise only write the plan",
    )
    args = parser.parse_args()
    try:
        record = build_comparison(
            args.reference,
            args.out,
            days=args.days,
            allow_network=args.allow_network,
        )
    except (OSError, ValueError, OverflowError):
        parser.error("Use a matching public-hub.json, a new output directory and one window.")
    print(json.dumps(record["comparison"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
