"""A16. Opt-in two-pass arXiv check. No private configuration or model requests."""

import argparse
import json
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

from researchgraph.batches import snapshot_key
from researchgraph.collectors import ArxivCollector
from researchgraph.collectors.atom import FeedError
from researchgraph.config import Collection, Research, Settings, Topic
from researchgraph.pipeline import Pipeline
from researchgraph.storage import SQLiteRepository


class Sample(ArxivCollector):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.received = {}

    def request(self, plan, params, stats):
        if stats.requests:
            raise FeedError("sample_limit")
        page = super().request(plan, params, stats)
        self.received.update({p.paper_id: snapshot_key(p) for p in page.papers})
        return page


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def verify(root, factory=Sample, wait=time.sleep):
    root.mkdir(parents=True, exist_ok=False)
    repo = SQLiteRepository(root / "data" / "sample.sqlite3")
    repo.initialize()
    cfg = Settings(
        research=Research(
            topics=[
                Topic(
                    name="Graph learning",
                    keywords=["graph domain adaptation", "temporal link prediction"],
                )
            ],
            max_results=20,
            top_k=20,
        ),
        collection=Collection(page_size=20, revisit_limit=0, max_retries=0),
    )
    check(not cfg.llm.enabled, "Model must stay disabled")
    first = None
    trace = []
    for round_no in range(2):
        if round_no:
            wait(4)
        with factory() as lane:
            pipeline = Pipeline(root, repo, cfg, collector=lane, clock=lane.clock)
            run = pipeline.run(
                datetime(2026, 11, 25, tzinfo=UTC), datetime(2026, 12, 9, tzinfo=UTC)
            )
        b = run.batch
        check(
            b.coverage == "complete" and run.report is not None,
            f"Collection {b.coverage}: {b.diagnostics.get('errors')}",
        )
        folder, report = run.report
        data = json.loads((folder / "report.json").read_bytes())
        md = (folder / "report.md").read_text(encoding="utf8")
        key = str(b.spec.run_id)
        check(key == data["run_id"] and key in md and not report.incomplete, "Report mismatch")
        stored = {m.paper.paper_id: snapshot_key(m.paper) for m in b.members}
        check(stored and len(stored) == len(b.members), "Empty or duplicated sample")
        check(
            all(lane.received.get(k) == v for k, v in stored.items()), "Atom snapshot mismatch"
        )
        ids = [item["paper_id"] for item in data["items"]]
        check(
            set(ids) == set(stored) and len(ids) == len(stored), "Missing or repeated report ID"
        )
        for item in data["items"]:
            check(
                item["analysis_state"] == "disabled"
                and item["paper_url"]
                and item["paper_url"] in md,
                "Report link or analysis mismatch",
            )
        expected = "seen" if round_no else "new"
        check(
            all(m.discovery_kind == expected for m in b.members)
            and data["stats"][expected] == len(stored),
            "Unexpected discovery state",
        )
        if first is not None:
            check(first == stored, "Results changed between requests")
        first = stored
        trace.append(
            dict(
                run_id=key,
                ids=ids,
                stats=data["stats"],
                report=folder.relative_to(root).as_posix(),
            )
        )
        print(expected, len(ids), key, ids, flush=True)
    with sqlite3.connect(root / "data" / "sample.sqlite3") as db:
        for table in ("papers", "paper_versions"):
            check(
                db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == len(first),
                "Duplicate row",
            )
        check(not db.execute("PRAGMA foreign_key_check").fetchall(), "Foreign key violation")
        check(
            db.execute("SELECT count(*) FROM paper_analyses").fetchone()[0] == 0,
            "Unexpected analysis",
        )
    (root / "verification.json").write_text(json.dumps(trace, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("new_directory", type=Path)
    verify(parser.parse_args().new_directory)
