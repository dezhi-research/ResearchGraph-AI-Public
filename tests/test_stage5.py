"""Exercise argparse, real local storage and rendering with synthetic HTTP only."""

import hashlib
import json
import re
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID
from xml.sax.saxutils import escape

import httpx
import pytest
import yaml

from researchgraph import reporting
from researchgraph.analysis import ChatCompletions
from researchgraph.analysis.evidence import FACTS
from researchgraph.analysis.providers import byte_bound
from researchgraph.cli import main
from researchgraph.collectors import ArxivCollector
from researchgraph.config import load_settings
from researchgraph.pipeline import Pipeline
from researchgraph.ranking import KeywordRanker
from researchgraph.reporting.render import json_report, markdown
from researchgraph.storage import SQLiteRepository

NOW = datetime(2026, 12, 21, 23, 59, tzinfo=UTC)
TITLE = "Cross-domain dynamic graph link prediction · Fictional study / 虚构研究"
QUOTE = "We transfer temporal embeddings across domains."
ABSTRACT = QUOTE + " We evaluate future links on two synthetic graphs."
SECRET = "sk-fictional-stage5"
WINDOW = ["--since", "2026-12-20T08:00:00+08:00", "--until", "2026-12-21T23:59:00Z"]


def entry(n=1, title=TITLE, abstract=ABSTRACT, author="A. Fiction", version=1):
    return (
        f"<entry><id>https://arxiv.org/abs/9912.{n:05d}v{version}</id>"
        f"<title>{escape(title)}</title><author><name>{escape(author)}</name></author>"
        "<published>2026-12-20T10:00:00Z</published><updated>2026-12-21T00:00:00Z</updated>"
        f'<category term="cs.LG"/><summary>{escape(abstract)}</summary></entry>'
    )


def feed(*entries):
    return (
        '<feed xmlns="http://www.w3.org/2005/Atom">' + "".join(entries) + "</feed>"
    ).encode()


def partial_feed(*entries, total=2):
    return (
        '<feed xmlns="http://www.w3.org/2005/Atom"'
        ' xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
        f"<opensearch:totalResults>{total}</opensearch:totalResults>"
        + "".join(entries)
        + "</feed>"
    ).encode()


def response(en):
    raw = dict.fromkeys(FACTS)
    raw.update(
        main_contributions=[],
        datasets=["NotMentioned"],
        baselines=[],
        limitations=[],
        main_findings=["19%"],
        method=QUOTE,
        evidence=[
            {"field": "/method", "quote": QUOTE},
            {"field": "/main_findings/0", "quote": QUOTE},
        ],
        unverified_fields=[],
        summary="Transfer across domains" if en else "研究跨域迁移",
        relevance_level="direct",
        analysis_scope="abstract_only",
        relevance_to_user=(
            "Temporal transfer may help with sparse targets."
            if en
            else "时间嵌入迁移可能适用于目标域稀疏的情形。"
        ),
        potential_research_questions=[
            "Does the split avoid future information?"
            if en
            else "时间切分是否避免了未来信息泄漏？"
        ],
    )
    raw["evidence"].extend(
        [
            {"field": "/summary", "quote": QUOTE},
            {"field": "/relevance_level", "quote": QUOTE},
        ]
    )
    return raw


class Lab:
    """Temporary work area, virtual wait lane and a mock authenticated model."""

    def __init__(self, root):
        self.root = root
        self.cfg = root / "researchgraph.yaml"
        self.repo = SQLiteRepository(root / "data" / "researchgraph.sqlite3")
        self.requests = []
        self.models = []
        self.pages = [feed(entry())]
        self.payload = response(False)
        self.now = NOW
        self.elapsed = 0

    def init(self, *, en=False, enabled=False):
        assert main(["init", "--config", str(self.cfg)]) == 0
        cfg = yaml.safe_load(self.cfg.read_text(encoding="utf-8"))
        cfg["llm"].update(language="en" if en else "zh-CN", enabled=enabled, model="fixture")
        cfg["research"]["topics"] = cfg["research"]["topics"][:1]
        cfg["collection"]["max_retries"] = 0
        self.configure(cfg)
        self.payload = response(en)

    def configure(self, cfg):
        self.cfg.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")

    def atom(self, request):
        with self.repo.transaction():
            self.requests.append(request)
        page = self.pages.pop(0)
        if isinstance(page, int):
            return httpx.Response(page, text=SECRET)
        return httpx.Response(200, content=page)

    def model(self, request):
        with self.repo.transaction():
            self.models.append(request)
        raw = self.payload
        return httpx.Response(
            200,
            json={
                "usage": {"total_tokens": 73},
                "choices": [
                    {"message": {"content": json.dumps(raw) if isinstance(raw, dict) else raw}}
                ],
            },
        )

    def wait(self, delay):
        self.elapsed += delay

    def call(self, *args):
        provider = None
        if self.cfg.is_file() and load_settings(self.cfg).llm.enabled:
            provider = ChatCompletions(
                load_settings(self.cfg).llm,
                transport=httpx.MockTransport(self.model),
                credentials=lambda _: SECRET,
                estimator=byte_bound,
            )
        with ArxivCollector(
            transport=httpx.MockTransport(self.atom),
            clock=lambda: self.now,
            monotonic=lambda: self.elapsed,
            wait=self.wait,
            jitter=lambda: 0,
        ) as lane:
            return main(
                [*args, "--config", str(self.cfg)],
                collector=lane,
                provider=provider,
                clock=lambda: self.now,
            )

    def folder(self, key):
        return self.root / "reports" / "2026-12-21" / str(key)

    def read(self, key):
        path = self.folder(key)
        md = (path / "report.md").read_text(encoding="utf-8")
        data = json.loads((path / "report.json").read_bytes())
        assert data["run_id"] == str(key) and str(key) in md
        return md, data


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return Lab(tmp_path / "科研 工作区")


def test_history_read_only_in_empty_directory(lab, capsys):
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert len(status["missing_14"]) == 14
    assert status["unique_papers"] is None and status["latest_attempt"] is None
    assert not lab.root.exists() and not lab.requests


def test_history_daily_is_model_free_and_reuses_only_same_settings(lab, capsys):
    lab.init(enabled=True)
    original = lab.cfg.read_bytes()
    assert lab.call("history", "--daily") == 0
    assert lab.call("history", "--daily") == 0
    assert "history=reused" in capsys.readouterr().out
    assert len(lab.requests) == 1 and not lab.models and lab.cfg.read_bytes() == original
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["complete_days_14"] == status["complete_days_60"] == 1
    assert status["rolling_reports"] == status["unique_papers"] == 1
    assert status["latest_attempt"]["status"] == "reported"
    cfg = yaml.safe_load(original)
    cfg["research"]["top_k"] = 1
    lab.configure(cfg)
    lab.pages = [feed(entry()), feed(entry())]
    assert lab.call("history", "--daily") == 0
    lab.now += timedelta(days=1)
    assert lab.call("history", "--daily") == 0
    assert len(lab.requests) == 3 and not lab.models


def test_history_backfill_keeps_true_acquisition_time(lab, capsys):
    from researchgraph.dashboard import _read

    lab.init(enabled=True)
    assert lab.call("history", "--daily") == 0
    lab.pages = [feed(entry())]
    for _ in range(2):
        assert lab.call("history", "--backfill", "2026-12-20") == 0
    assert len(lab.requests) == 2 and not lab.models
    assert "202612200000 TO 202612210000" in lab.requests[-1].url.params["search_query"]
    batches, skipped = _read(lab.root / "reports")
    assert not skipped and len(batches) == 2
    archive = next(b for b in batches if b["archive_day"])
    assert archive["archive_day"] == "2026-12-20" and not archive["rolling"]
    assert archive["time"].startswith("2026-12-21")
    capsys.readouterr()
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["backfill_reports"] == status["rolling_reports"] == 1
    assert status["unique_papers"] == status["paper_versions"] == 1
    assert "2026-12-20" in status["missing_14"]


@pytest.mark.parametrize(
    "day", ["2026-12-21", "2026-12-22", "invalid", "2026-02-29", "9999-12-31"]
)
def test_history_forbids_unfinished_or_invalid_day(lab, day):
    lab.init()
    assert lab.call("history", "--backfill", day) == 2
    assert not lab.requests


@pytest.mark.parametrize(
    ("offset_us", "expected"),
    [(-1, 2), (0, 0), (1, 0)],
)
def test_history_backfill_utc_midnight_boundary(lab, offset_us, expected):
    lab.init()
    lab.now = datetime(2026, 12, 21, 0, 0, tzinfo=UTC) + timedelta(microseconds=offset_us)
    lab.pages = [feed(entry())]
    assert lab.call("history", "--backfill", "2026-12-20") == expected
    assert len(lab.requests) == (0 if expected == 2 else 1)


def test_history_retries_failed_and_rejects_changed_published_report(lab, capsys):
    lab.init()
    lab.pages = [503, feed(entry())]
    assert lab.call("history", "--daily") == 1
    assert lab.call("history", "--daily") == 0
    path = next((lab.root / "reports").glob("*/*/report.json"))
    path.write_bytes(b"{}")
    assert lab.call("history", "--daily") != 0
    assert len(lab.requests) == 2 and path.read_bytes() == b"{}"
    capsys.readouterr()
    assert lab.call("history") == 3
    status = json.loads(capsys.readouterr().out)
    assert status["uncertain_14"] == ["2026-12-21"] and status["skipped"] == 1


def test_history_resumes_complete_unpublished_fetch(lab):
    lab.init()
    assert lab.call("fetch") == 0
    assert lab.call("history", "--daily") == 0
    assert len(lab.requests) == 1
    assert len(list((lab.root / "reports").glob("*/*/report.json"))) == 1


def test_history_lock_blocks_every_collection_entry(lab, capsys):
    lab.init()
    lab.repo.initialize()
    with reporting.guard(lab.root, history=True):
        assert lab.call("history", "--daily") == 1
        assert lab.call("fetch") == 1
        assert lab.call("run") == 1
    assert not lab.requests
    assert "Another local collection" in capsys.readouterr().err
    lab.pages = [feed(entry())]
    assert lab.call("history", "--daily") == 0
    assert len(lab.requests) == 1


def test_studio_collection_refuses_while_collection_lock_is_held(lab):
    from researchgraph.studio import Refusal, Studio

    lab.init()
    lab.repo.initialize()
    app = Studio(lab.cfg)
    with reporting.guard(lab.root, collection=True), pytest.raises(Refusal):
        app.run({"op": "run", "ticket": app.ticket, "confirm": "arxiv"})
    assert not lab.requests
    assert not app.busy


def test_history_lock_releases_after_failed_collection(lab):
    lab.init()
    lab.pages = [503, feed(entry())]
    assert lab.call("history", "--daily") == 1
    assert lab.call("fetch") == 0
    assert len(lab.requests) == 2


def test_history_daily_blocks_normal_fetch_barrier(lab, monkeypatch):
    lab.init()
    lab.pages = [feed(entry()), feed(entry())]
    original = SQLiteRepository.completed_window
    entered = threading.Event()
    release = threading.Event()

    def paused(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        entered.set()
        release.wait(15)
        return result

    monkeypatch.setattr(SQLiteRepository, "completed_window", paused)
    result = {}

    def history_call():
        result["history"] = lab.call("history", "--daily")

    thread = threading.Thread(target=history_call)
    thread.start()
    try:
        assert entered.wait(15)
        assert lab.call("fetch") == 1
    finally:
        release.set()
        thread.join(30)
    assert result == {"history": 0}
    assert len(lab.requests) == 1
    with lab.repo._connect() as db:
        assert db.execute("SELECT count(*) FROM collection_runs").fetchone()[0] == 1


def test_ordinary_fetch_lock_blocks_history_barrier(lab, monkeypatch):
    lab.init()
    lab.pages = [feed(entry())]
    original = ArxivCollector.collect
    entered = threading.Event()
    release = threading.Event()

    def paused(self, plan):
        entered.set()
        assert release.wait(15)
        return original(self, plan)

    monkeypatch.setattr(ArxivCollector, "collect", paused)
    result = {}

    def fetch_call():
        result["fetch"] = lab.call("fetch")

    thread = threading.Thread(target=fetch_call)
    thread.start()
    try:
        assert entered.wait(15)
        writer = sqlite3.connect(lab.root / "data" / "researchgraph.sqlite3", timeout=1)
        try:
            writer.execute("BEGIN IMMEDIATE")
            writer.rollback()
        finally:
            writer.close()
        assert lab.call("history", "--daily") == 1
        assert len(lab.requests) == 0
    finally:
        release.set()
        thread.join(30)
    assert result == {"fetch": 0}
    assert len(lab.requests) == 1
    with lab.repo._connect() as db:
        assert db.execute("SELECT count(*) FROM collection_runs").fetchone()[0] == 1


def test_exception_releases_collection_lock(lab, monkeypatch):
    lab.init()
    with monkeypatch.context() as patch:

        def explode(self, plan):
            raise RuntimeError("simulated collector failure")

        patch.setattr(ArxivCollector, "collect", explode)
        assert lab.call("fetch") == 1
    lab.pages = [feed(entry())]
    assert lab.call("fetch") == 0
    assert len(lab.requests) == 1


def test_history_retry_complete_supersedes_partial(lab, capsys):
    from researchgraph.dashboard import build_dashboard
    from researchgraph.studio import Studio

    lab.init()
    lab.pages = [partial_feed(entry()), 400, feed(entry())]
    assert lab.call("history", "--daily") == 3
    lab.now += timedelta(seconds=30)
    assert lab.call("history", "--daily") == 0
    assert len(lab.requests) == 3
    capsys.readouterr()
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["complete_days_14"] == 1
    assert "2026-12-21" not in status["uncertain_14"]
    page, count, skipped = build_dashboard(lab.root)
    assert (count, skipped) == (2, 0)
    html = page.read_text(encoding="utf-8")
    payload = json.loads(html.split('id="payload">')[1].split("</script>")[0])
    superseded = [b for b in payload["batches"] if b["coverage_superseded"]]
    assert len(superseded) == 1 and superseded[0]["collection_status"] == "incomplete"
    state = Studio(lab.cfg).state()
    assert len([b for b in state["batches"] if b["coverage_superseded"]]) == 1


def test_history_retry_does_not_cross_config_identity(lab, capsys):
    lab.init()
    lab.pages = [partial_feed(entry()), 400]
    assert lab.call("history", "--daily") == 3
    lab.now += timedelta(seconds=30)
    cfg = yaml.safe_load(lab.cfg.read_text(encoding="utf-8"))
    cfg["ranking"]["title"] = 2.5
    lab.configure(cfg)
    lab.pages = [feed(entry())]
    assert lab.call("history", "--daily") == 0
    capsys.readouterr()
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["complete_days_14"] == 0
    assert status["uncertain_14"] == ["2026-12-21"]


def test_history_complete_then_partial_is_not_recovered_by_order(lab, capsys):
    lab.init()
    lab.pages = [feed(entry())]
    assert lab.call("history", "--daily") == 0
    lab.now += timedelta(seconds=30)
    lab.pages = [partial_feed(entry()), 400]
    assert lab.call("run") != 0
    capsys.readouterr()
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["complete_days_14"] == 0
    assert status["uncertain_14"] == ["2026-12-21"]


def test_history_same_timestamp_does_not_guess_retry_order(lab, capsys):
    lab.init()
    lab.pages = [partial_feed(entry()), 400, feed(entry())]
    assert lab.call("history", "--daily") == 3
    assert lab.call("history", "--daily") == 0
    capsys.readouterr()
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["complete_days_14"] == 0
    assert status["uncertain_14"] == ["2026-12-21"]


def test_history_retry_cannot_cross_dates(lab, capsys):
    lab.init()
    lab.pages = [partial_feed(entry()), 400]
    assert lab.call("history", "--daily") == 3
    lab.now += timedelta(days=1)
    lab.pages = [feed(entry())]
    assert lab.call("history", "--daily") == 0
    capsys.readouterr()
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["complete_days_14"] == 1
    assert status["uncertain_14"] == ["2026-12-21"]


def test_damaged_complete_retry_cannot_supersede_partial(lab, capsys):
    lab.init()
    lab.pages = [partial_feed(entry()), 400, feed(entry())]
    assert lab.call("history", "--daily") == 3
    lab.now += timedelta(seconds=30)
    assert lab.call("history", "--daily") == 0
    with lab.repo._connect() as db:
        run_id, started = db.execute(
            "SELECT run_id,started_at FROM collection_runs "
            "ORDER BY started_at DESC,rowid DESC LIMIT 1"
        ).fetchone()
    folder = lab.root / "reports" / started[:10] / run_id
    markdown = folder / "report.md"
    markdown.write_bytes(markdown.read_bytes() + b"tampered")
    capsys.readouterr()
    assert lab.call("history") == 3
    status = json.loads(capsys.readouterr().out)
    assert status["complete_days_14"] == 0
    assert status["uncertain_14"] == ["2026-12-21"]
    assert status["skipped"] == 1


def test_history_midnight_daily_and_backfill_keep_distinct_intent(lab, capsys):
    from researchgraph.dashboard import build_dashboard

    lab.init()
    cfg = yaml.safe_load(lab.cfg.read_text(encoding="utf-8"))
    cfg["research"]["lookback_days"] = 1
    cfg["collection"]["revisit_limit"] = 0
    lab.configure(cfg)
    lab.now = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)
    lab.pages = [feed(entry()), feed(entry())]
    assert lab.call("history", "--daily") == 0
    assert lab.call("history", "--backfill", "2026-12-20") == 0
    assert len(lab.requests) == 2
    with lab.repo._connect() as db:
        intents = [
            json.loads(value).get("collection_intent")
            for (value,) in db.execute(
                "SELECT diagnostics_json FROM collection_runs ORDER BY rowid"
            )
        ]
    assert intents == ["daily", "backfill"]
    capsys.readouterr()
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["rolling_reports"] == status["complete_days_14"] == 1
    assert status["backfill_reports"] == 1
    page, count, skipped = build_dashboard(lab.root)
    assert (count, skipped) == (2, 0)
    payload = json.loads(
        page.read_text(encoding="utf-8").split('id="payload">')[1].split("</script>")[0]
    )
    daily = next(b for b in payload["batches"] if b["rolling"])
    archive = next(b for b in payload["batches"] if b["archive_day"])
    assert daily["time"] == archive["time"]
    assert archive["archive_day"] == "2026-12-20"
    assert lab.call("history", "--daily") == 0
    assert lab.call("history", "--backfill", "2026-12-20") == 0
    assert len(lab.requests) == 2


def test_ordinary_midnight_one_day_rolling_not_reused_as_backfill(lab):
    lab.init()
    cfg = yaml.safe_load(lab.cfg.read_text(encoding="utf-8"))
    cfg["research"]["lookback_days"] = 1
    cfg["collection"]["revisit_limit"] = 0
    lab.configure(cfg)
    lab.now = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)
    lab.pages = [feed(entry()), feed(entry())]
    assert lab.call("fetch") == 0
    assert lab.call("history", "--backfill", "2026-12-20") == 0
    assert len(lab.requests) == 2
    with lab.repo._connect() as db:
        intents = [
            json.loads(value).get("collection_intent")
            for (value,) in db.execute(
                "SELECT diagnostics_json FROM collection_runs ORDER BY rowid"
            )
        ]
    assert intents == ["rolling", "backfill"]


def test_legacy_midnight_boundary_without_intent_is_not_reused_or_counted(lab, capsys):
    lab.init()
    cfg = yaml.safe_load(lab.cfg.read_text(encoding="utf-8"))
    cfg["research"]["lookback_days"] = 1
    cfg["collection"]["revisit_limit"] = 0
    lab.configure(cfg)
    lab.now = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)
    lab.pages = [feed(entry()), feed(entry())]
    assert lab.call("run") == 0
    with lab.repo.transaction() as db:
        (raw,) = db.execute("SELECT diagnostics_json FROM collection_runs").fetchone()
        value = json.loads(raw)
        value.pop("collection_intent")
        db.execute(
            "UPDATE collection_runs SET diagnostics_json=?",
            (json.dumps(value),),
        )
    capsys.readouterr()
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["rolling_reports"] == status["complete_days_14"] == 0
    assert status["other_reports"] == 1
    assert status["uncertain_14"] == ["2026-12-21"]
    assert lab.call("history", "--daily") == 0
    assert len(lab.requests) == 2
    capsys.readouterr()
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["rolling_reports"] == 1 and status["other_reports"] == 1
    assert status["complete_days_14"] == 0


@pytest.mark.parametrize("command", ["daily", "backfill"])
def test_legacy_midnight_evidence_is_not_reused_at_a_later_time(lab, capsys, command):
    from researchgraph.dashboard import build_dashboard
    from researchgraph.studio import Studio

    lab.init()
    cfg = yaml.safe_load(lab.cfg.read_text(encoding="utf-8"))
    cfg["research"]["lookback_days"] = 1
    cfg["collection"]["revisit_limit"] = 0
    lab.configure(cfg)
    lab.now = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)
    lab.pages = [feed(entry())]
    assert lab.call("run") == 0
    with lab.repo.transaction() as db:
        old = UUID(db.execute("SELECT run_id FROM collection_runs").fetchone()[0])
        (raw,) = db.execute("SELECT diagnostics_json FROM collection_runs").fetchone()
        value = json.loads(raw)
        value.pop("collection_intent")
        db.execute(
            "UPDATE collection_runs SET diagnostics_json=?",
            (json.dumps(value),),
        )
    old_folder = next((lab.root / "reports").glob(f"*/{old}"))
    old_pair = {path.name: path.read_bytes() for path in old_folder.iterdir()}
    page, count, skipped = build_dashboard(lab.root)
    assert (count, skipped) == (1, 0)
    payload = json.loads(
        page.read_text(encoding="utf-8").split('id="payload">')[1].split("</script>")[0]
    )
    stale = next(batch for batch in payload["batches"] if batch["id"] == str(old))
    assert stale["rolling"] is False and stale["ambiguous_intent"] is True
    stale = next(
        batch for batch in Studio(lab.cfg).state()["batches"] if batch["id"] == str(old)
    )
    assert stale["rolling"] is False and stale["ambiguous_intent"] is True
    lab.now = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)
    lab.pages = [feed(entry())]
    before = len(lab.requests)
    capsys.readouterr()
    args = (
        ["history", "--daily"]
        if command == "daily"
        else ["history", "--backfill", "2026-12-20"]
    )
    assert lab.call(*args) == 0
    out = capsys.readouterr().out
    fresh = UUID(re.search(r"run_id=([\da-f-]+)", out).group(1))
    assert fresh != old and "history=collected" in out
    assert len(lab.requests) == before + 1
    with lab.repo._connect() as db:
        row = db.execute(
            "SELECT coverage,status,diagnostics_json FROM collection_runs WHERE run_id=?",
            (str(fresh),),
        ).fetchone()
    assert row[0] == "complete" and row[1] == "reported"
    assert json.loads(row[2])["collection_intent"] == command
    assert {path.name: path.read_bytes() for path in old_folder.iterdir()} == old_pair
    capsys.readouterr()
    assert lab.call(*args) == 0
    out = capsys.readouterr().out
    assert "history=reused" in out
    assert UUID(re.search(r"run_id=([\da-f-]+)", out).group(1)) == fresh
    assert len(lab.requests) == before + 1
    payload = json.loads(
        build_dashboard(lab.root)[0]
        .read_text(encoding="utf-8")
        .split('id="payload">')[1]
        .split("</script>")[0]
    )
    batches = {batch["id"]: batch for batch in payload["batches"]}
    assert batches[str(old)]["ambiguous_intent"] is True
    assert batches[str(fresh)]["ambiguous_intent"] is False
    assert batches[str(fresh)]["rolling"] is (command == "daily")


def test_history_daily_recovers_after_a_later_partial(lab, capsys):
    from researchgraph.dashboard import build_dashboard
    from researchgraph.studio import Studio

    lab.init()
    cfg = yaml.safe_load(lab.cfg.read_text(encoding="utf-8"))
    cfg["research"]["lookback_days"] = 1
    cfg["collection"]["revisit_limit"] = 0
    lab.configure(cfg)
    lab.now = datetime(2026, 12, 21, 1, 0, tzinfo=UTC)
    lab.pages = [feed(entry())]
    assert lab.call("history", "--daily") == 0
    out = capsys.readouterr().out
    first = UUID(re.search(r"run_id=([\da-f-]+)", out).group(1))
    lab.now += timedelta(seconds=30)
    lab.pages = [partial_feed(entry()), 400]
    assert lab.call("run") == 3
    with lab.repo._connect() as db:
        rows = db.execute(
            "SELECT run_id,coverage,status FROM collection_runs ORDER BY rowid"
        ).fetchall()
    assert [tuple(row[1:]) for row in rows] == [
        ("complete", "reported"),
        ("partial", "reported"),
    ]
    partial = UUID(rows[1][0])
    capsys.readouterr()
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["complete_days_14"] == 0
    assert status["uncertain_14"] == ["2026-12-21"]
    old_folder = next((lab.root / "reports").glob(f"*/{partial}"))
    old_pair = {path.name: path.read_bytes() for path in old_folder.iterdir()}
    lab.now += timedelta(hours=2)
    lab.pages = [feed(entry())]
    before = len(lab.requests)
    capsys.readouterr()
    assert lab.call("history", "--daily") == 0
    out = capsys.readouterr().out
    fresh = UUID(re.search(r"run_id=([\da-f-]+)", out).group(1))
    assert "history=collected" in out and fresh not in {first, partial}
    assert len(lab.requests) == before + 1
    with lab.repo._connect() as db:
        latest = db.execute(
            "SELECT coverage,status FROM collection_runs WHERE run_id=?", (str(fresh),)
        ).fetchone()
        assert tuple(latest) == ("complete", "reported")
    assert {path.name: path.read_bytes() for path in old_folder.iterdir()} == old_pair
    capsys.readouterr()
    assert lab.call("history") == 0
    status = json.loads(capsys.readouterr().out)
    assert status["complete_days_14"] == 1
    assert "2026-12-21" not in status["uncertain_14"]
    payload = json.loads(
        build_dashboard(lab.root)[0]
        .read_text(encoding="utf-8")
        .split('id="payload">')[1]
        .split("</script>")[0]
    )
    superseded = {batch["id"] for batch in payload["batches"] if batch["coverage_superseded"]}
    assert superseded == {str(partial)}
    state = Studio(lab.cfg).state()
    assert {batch["id"] for batch in state["batches"] if batch["coverage_superseded"]} == {
        str(partial)
    }
    capsys.readouterr()
    assert lab.call("history", "--daily") == 0
    out = capsys.readouterr().out
    assert "history=reused" in out
    assert UUID(re.search(r"run_id=([\da-f-]+)", out).group(1)) == fresh
    assert len(lab.requests) == before + 1


@pytest.mark.parametrize(
    "field", ["config_hash", "query_hash", "window_start", "source", "intent"]
)
def test_later_partial_of_another_identity_does_not_block_reuse(lab, capsys, field):
    lab.init()
    cfg = yaml.safe_load(lab.cfg.read_text(encoding="utf-8"))
    cfg["research"]["lookback_days"] = 1
    cfg["collection"]["revisit_limit"] = 0
    lab.configure(cfg)
    lab.now = datetime(2026, 12, 21, 1, 0, tzinfo=UTC)
    lab.pages = [feed(entry())]
    assert lab.call("history", "--daily") == 0
    first = UUID(re.search(r"run_id=([\da-f-]+)", capsys.readouterr().out).group(1))
    lab.now += timedelta(seconds=30)
    lab.pages = [partial_feed(entry()), 400]
    assert lab.call("run") == 3
    with lab.repo.transaction() as db:
        db.execute("DROP TRIGGER immutable_run_inputs")
        if field == "intent":
            (raw,) = db.execute(
                "SELECT diagnostics_json FROM collection_runs WHERE coverage='partial'"
            ).fetchone()
            value = json.loads(raw)
            value["collection_intent"] = "backfill"
            db.execute(
                "UPDATE collection_runs SET diagnostics_json=? WHERE coverage='partial'",
                (json.dumps(value),),
            )
        elif field == "window_start":
            db.execute(
                "UPDATE collection_runs SET window_start=? WHERE coverage='partial'",
                ("2026-12-19T01:00:00.000000+00:00",),
            )
        else:
            db.execute(f"UPDATE collection_runs SET {field}='another' WHERE coverage='partial'")
    lab.now += timedelta(hours=2)
    before = len(lab.requests)
    capsys.readouterr()
    assert lab.call("history", "--daily") == 0
    out = capsys.readouterr().out
    assert "history=reused" in out
    assert UUID(re.search(r"run_id=([\da-f-]+)", out).group(1)) == first
    assert len(lab.requests) == before


def test_history_daily_same_timestamp_partial_blocks_old_complete(lab, capsys):
    lab.init()
    cfg = yaml.safe_load(lab.cfg.read_text(encoding="utf-8"))
    cfg["research"]["lookback_days"] = 1
    cfg["collection"]["revisit_limit"] = 0
    lab.configure(cfg)
    lab.now = datetime(2026, 12, 21, 1, 0, tzinfo=UTC)
    lab.pages = [partial_feed(entry()), 400]
    assert lab.call("run") == 3
    lab.pages = [feed(entry())]
    assert lab.call("history", "--daily") == 0
    complete = UUID(re.search(r"run_id=([\da-f-]+)", capsys.readouterr().out).group(1))
    lab.pages = [feed(entry())]
    before = len(lab.requests)
    capsys.readouterr()
    assert lab.call("history", "--daily") == 0
    out = capsys.readouterr().out
    assert "history=collected" in out
    assert UUID(re.search(r"run_id=([\da-f-]+)", out).group(1)) != complete
    assert len(lab.requests) == before + 1


def test_a_damaged_later_partial_still_blocks_older_complete_reuse(lab, capsys):
    lab.init()
    cfg = yaml.safe_load(lab.cfg.read_text(encoding="utf-8"))
    cfg["research"]["lookback_days"] = 1
    cfg["collection"]["revisit_limit"] = 0
    lab.configure(cfg)
    lab.now = datetime(2026, 12, 21, 1, 0, tzinfo=UTC)
    lab.pages = [feed(entry())]
    assert lab.call("history", "--daily") == 0
    first = UUID(re.search(r"run_id=([\da-f-]+)", capsys.readouterr().out).group(1))
    lab.now += timedelta(seconds=30)
    lab.pages = [partial_feed(entry()), 400]
    assert lab.call("run") == 3
    with lab.repo._connect() as db:
        partial, started = db.execute(
            "SELECT run_id,started_at FROM collection_runs WHERE coverage='partial'"
        ).fetchone()
    shutil.rmtree(lab.root / "reports" / started[:10] / partial)
    lab.now += timedelta(hours=2)
    lab.pages = [feed(entry())]
    before = len(lab.requests)
    capsys.readouterr()
    assert lab.call("history", "--daily") == 0
    out = capsys.readouterr().out
    assert "history=collected" in out
    assert UUID(re.search(r"run_id=([\da-f-]+)", out).group(1)) != first
    assert len(lab.requests) == before + 1
    capsys.readouterr()
    assert lab.call("history") == 3
    status = json.loads(capsys.readouterr().out)
    assert status["complete_days_14"] == 0
    assert status["uncertain_14"] == ["2026-12-21"]


@pytest.mark.parametrize(
    ("mode", "code"),
    [
        ("missing_directory", "published_report_missing"),
        ("missing_markdown", "published_report_invalid"),
        ("missing_json", "report_invalid"),
        ("malformed_json", "report_invalid"),
        ("tampered_json", "published_report_invalid"),
        ("tampered_markdown", "published_report_invalid"),
        ("extra_file", "published_report_invalid"),
    ],
)
def test_history_audits_published_report_pairs(lab, capsys, mode, code):
    lab.init()
    assert lab.call("history", "--daily") == 0
    folder = next((lab.root / "reports").glob("*/*"))
    json_path, md_path = folder / "report.json", folder / "report.md"
    if mode == "missing_directory":
        shutil.rmtree(folder)
    elif mode == "missing_markdown":
        md_path.unlink()
    elif mode == "missing_json":
        json_path.unlink()
    elif mode == "malformed_json":
        json_path.write_bytes(b"{not-json")
    elif mode == "tampered_json":
        data = json.loads(json_path.read_bytes())
        data["items"][0]["title"] += " tampered"
        json_path.write_text(json.dumps(data), encoding="utf-8")
    elif mode == "tampered_markdown":
        md_path.write_bytes(md_path.read_bytes() + b"tampered")
    elif mode == "extra_file":
        (folder / "extra.txt").write_text("unexpected", encoding="utf-8")
    lab.requests.clear()
    capsys.readouterr()
    assert lab.call("history") == 3
    status = json.loads(capsys.readouterr().out)
    assert status["skipped"] == 1
    assert status["complete_days_14"] == 0
    assert status["uncertain_14"] == ["2026-12-21"]
    issues = [issue for issue in status["issues"] if issue.get("date") == "2026-12-21"]
    assert len(issues) == 1
    assert issues[0]["code"] == code
    assert len(lab.requests) == 0


def test_history_daily_reports_integrity_error_without_new_request(lab, capsys):
    lab.init()
    assert lab.call("history", "--daily") == 0
    folder = next((lab.root / "reports").glob("*/*"))
    json_path = folder / "report.json"
    json_path.write_bytes(b"{not-json")
    lab.requests.clear()
    capsys.readouterr()
    assert lab.call("history", "--daily") == 1
    err = capsys.readouterr().err
    assert "report" in err and "request" in err
    assert json_path.read_bytes() == b"{not-json"
    assert len(lab.requests) == 0


def test_history_does_not_trust_or_follow_database_report_path(lab, capsys):
    lab.init()
    assert lab.call("history", "--daily") == 0
    with lab.repo.transaction() as db:
        db.execute(
            "UPDATE collection_runs SET report_path='../../outside/report.json'"
            " WHERE status='reported'"
        )
    lab.requests.clear()
    capsys.readouterr()
    assert lab.call("history") == 3
    status = json.loads(capsys.readouterr().out)
    assert status["skipped"] == 1 and status["complete_days_14"] == 0
    assert status["issues"][0]["code"] == "published_report_invalid"
    assert status["issues"][0]["run_id"]
    assert not (lab.root.parent / "outside").exists()
    assert len(lab.requests) == 0


def selected(capsys):
    out = capsys.readouterr().out
    (raw,) = re.findall(r"run_id=([\da-f-]+)", out)
    return UUID(raw)


@pytest.mark.parametrize("name", ["", "init", "fetch", "rank", "analyze", "report", "run"])
def test_help(lab, name, capsys):
    assert main(([name] if name else []) + ["--help"]) == 0
    assert "researchgraph" in capsys.readouterr().out and not lab.root.exists()


def test_dashboard_from_completed_run(lab):
    lab.init()
    assert lab.call("run") == 0
    calls = len(lab.requests)
    assert lab.call("dashboard") == 0
    page = (lab.root / "reports" / "library.html").read_text(encoding="utf-8")
    data = json.loads(page.split('id="payload">')[1].split("</script>")[0])
    assert data["skipped"] == 0
    (edition,) = data["batches"]
    (paper,) = edition["items"]
    assert paper["title"] == TITLE
    assert paper["url"] == "https://arxiv.org/abs/9912.00001v1"
    assert len(lab.requests) == calls and lab.models == []


@pytest.mark.parametrize("mismatch", ["none", "version_no", "title", "paper_id", "run_id"])
def test_dashboard_uses_only_frozen_abstracts(lab, mismatch):
    lab.init()
    assert lab.call("run") == 0
    calls = len(lab.requests)
    (path,) = (lab.root / "reports").glob("*/*/report.json")
    db = lab.root / "data/researchgraph.sqlite3"
    before = db.read_bytes()
    report = json.loads(path.read_bytes())
    if mismatch == "run_id":
        report["run_id"] = str(UUID(int=100))
        path = path.parent.rename(path.parent.with_name(report["run_id"])) / "report.json"
    elif mismatch != "none":
        report["items"][0][mismatch] = 99 if mismatch == "version_no" else "different"
    path.write_text(json.dumps(report), encoding="utf-8")
    raw = path.read_bytes()
    assert lab.call("dashboard") == 0
    page = lab.root / "reports/library.html"
    assert ABSTRACT not in page.read_text(encoding="utf-8")
    assert lab.call("dashboard", "--with-abstracts") == 0
    data = json.loads(page.read_text(encoding="utf-8").split('id="payload">')[1].split("<")[0])
    item = data["batches"][0]["items"][0]
    assert item.get("abstract") == (ABSTRACT if mismatch == "none" else None)
    assert path.read_bytes() == raw and db.read_bytes() == before
    assert len(lab.requests) == calls and lab.models == []


@pytest.mark.parametrize("ai", [False, True])
def test_studio_publishes_with_offline_sources(lab, monkeypatch, ai):
    from researchgraph.studio import Studio

    lab.init(enabled=True)
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    with ArxivCollector(
        transport=httpx.MockTransport(lab.atom), clock=lambda: NOW
    ) as collector:

        def offline(root, repo, cfg):
            assert cfg.llm.enabled is ai
            assert cfg.llm.max_retries == 0
            model = ChatCompletions(cfg.llm, transport=httpx.MockTransport(lab.model))
            return Pipeline(
                root, repo, cfg, collector=collector, provider=model, clock=lambda: NOW
            )

        app = Studio(lab.cfg, pipeline=offline)
        profile = app.state()["profile"]
        profile["model"] = "gpt-4.1-mini"
        app.dispatch(dict(op="profile", ticket=app.ticket, value=profile))
        outcome = app.dispatch(
            dict(op="run", ticket=app.ticket, confirm="arxiv+model" if ai else "arxiv")
        )
        (batch,) = app.state()["batches"]
        assert batch["id"] == outcome["id"]
        assert batch["items"][0]["abstract"] == ABSTRACT
        assert batch["items"][0]["analysis_state"] == ("success" if ai else "disabled")
        assert len(lab.requests) == 1 and len(lab.models) == int(ai)
        assert SECRET not in json.dumps(app.state())
        assert (lab.folder(outcome["id"]) / "report.md").exists()


def test_init_missing_invalid(lab, capsys):
    assert main(["run"]) == 2
    assert "researchgraph init" in capsys.readouterr().err
    assert main(["init"]) == 0
    path = Path("researchgraph.yaml")
    assert not load_settings(path).llm.enabled
    content = path.read_bytes() + b"\n# custom\n"
    path.write_bytes(content)
    assert main(["init"]) == 0 and "unchanged" in capsys.readouterr().out
    assert path.read_bytes() == content
    path.write_text("authorization: " + SECRET, encoding="utf-8")
    assert main(["fetch"]) == 2
    assert SECRET not in capsys.readouterr().err


@pytest.mark.parametrize(
    "args",
    [
        ["run", "--since", "2026-01-01T00:00Z"],
        ["fetch", "--until", "2026-01-01T00:00Z"],
        ["fetch", "--since", "2026-01-01T00:00", "--until", "2026-01-02T00:00Z"],
        ["run", "--since", "2026-01-02T00:00Z", "--until", "2026-01-02T00:00Z"],
        ["run", "--since", "2026-01-02T00:00Z", "--until", "2026-01-01T00:00Z"],
        ["report", "--run-id", SECRET],
        ["rank", "--secret", SECRET],
    ],
)
def test_invalid_args(lab, args, capsys):
    lab.init()
    assert lab.call(*args) == 2 and not lab.requests
    assert SECRET not in capsys.readouterr().err


def test_selection_and_preconditions(lab, capsys):
    lab.init()
    assert lab.call("rank") == 1
    assert "researchgraph fetch" in capsys.readouterr().err
    assert lab.call("report", "--run-id", str(UUID(int=3))) == 1
    assert "Unknown run" in capsys.readouterr().err
    assert lab.call("fetch", *WINDOW) == 0
    first = selected(capsys)
    assert lab.call("report") == 1
    err = capsys.readouterr().err
    assert "researchgraph rank" in err and str(first) in err
    assert lab.call("rank") == 0 and selected(capsys) == first
    lab.pages.append(feed(entry(2)))
    assert lab.call("fetch", *WINDOW) == 0
    second = selected(capsys)
    assert first != second
    assert lab.call("report") == 0 and selected(capsys) == first
    assert lab.call("rank") == 0 and selected(capsys) == second
    assert lab.call("report") == 0 and selected(capsys) == second
    lab.init(en=True)
    assert lab.call("report") == 1
    capsys.readouterr()
    assert lab.call("report", "--run-id", str(first)) == 0 and selected(capsys) == first
    assert lab.read(first)[1]["language"] == "zh-CN"
    assert len(lab.requests) == 2 and not lab.models


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("en", [True, False])
def test_run_vs_steps(lab, enabled, en, capsys, monkeypatch):
    monkeypatch.setattr(
        "researchgraph.analysis.ChatCompletions", lambda *_: pytest.fail("unexpected client")
    )
    results = []
    for name in ("one", "steps"):
        box = Lab(lab.root / name)
        box.init(enabled=enabled, en=en)
        box.pages = [feed(entry(2), entry(), entry())]
        if name == "one":
            assert box.call("run", *WINDOW) == 0
            key = selected(capsys)
        else:
            assert box.call("fetch", *WINDOW) == 0
            key = selected(capsys)
            assert box.call("rank") == 0 and selected(capsys) == key
            if enabled:
                assert box.call("analyze") == 0 and selected(capsys) == key
            assert box.call("report") == 0 and selected(capsys) == key
        md, data = box.read(key)
        assert data["query"]["window_start"] == "2026-12-20T00:00:00Z"
        stats = data["stats"]
        assert [
            stats[k] for k in ("raw_entries", "duplicates", "candidates", "new", "recommended")
        ] == [3, 1, 2, 2, 2]
        assert [i["paper_id"] for i in data["items"]] == ["9912.00001", "9912.00002"]
        assert md.index("9912.00001") < md.index("9912.00002")
        for i in data["items"]:
            assert Decimal(i["score"]) * 10000 == i["score_units"]
            assert all(i[k] in md for k in ("score", "paper_url", "pdf_url"))
            assert ("title" if en else "标题") in i["reason"]
            assert i["question_source"] == ("ai" if enabled else "template")
            if enabled:
                assert ("Abstract-only analysis" if en else "仅摘要分析") in md
                assert ("Direct" if en else "直接相关") in md
                assert i["analysis"]["summary"] in md
                assert QUOTE in md and i["analysis"]["evidence"][0]["quote"] == QUOTE
                assert i["analysis"]["unverified_fields"] == ["/datasets/0", "/main_findings/0"]
            else:
                assert i["analysis_state"] == "disabled"
                assert ("from template" if en else "模板阅读问题") in md
        assert len(box.requests) == 1 and len(box.models) == (2 if enabled else 0)
        assert box.repo.load_batch(key).status == "reported"
        assert box.call("rank") == box.call("analyze") == box.call("report") == 0
        assert len(box.requests) == 1 and len(box.models) == (2 if enabled else 0)
        capsys.readouterr()
        data.pop("run_id")
        results.append((md.replace(str(key), "ID"), data))
    assert results[0] == results[1]


@pytest.mark.parametrize("fault", ["first", "rename", "commit"])
def test_interrupted_publication(lab, monkeypatch, capsys, fault):
    lab.init(enabled=True)
    lab.repo.initialize()
    if fault == "commit":
        with lab.repo.transaction() as db:
            db.execute("""CREATE TRIGGER interrupt BEFORE UPDATE OF status ON collection_runs
             WHEN NEW.status='reported' BEGIN SELECT RAISE(ABORT,'sk-fictional-stage5'); END""")

    def fail(*args):
        raise OSError(SECRET)

    original = Path.write_bytes

    def write(path, body):
        with lab.repo.transaction():
            result = original(path, body)
        if fault == "first" and path.name == "report.md":
            raise KeyboardInterrupt
        return result

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", write)
        if fault == "rename":
            patch.setattr(Path, "rename", fail)
        assert lab.call("run") == 1
    output = capsys.readouterr()
    key = UUID(re.search(r"run_id=([\da-f-]+)", output.out)[1])
    assert SECRET not in output.err and "researchgraph report" in output.err
    assert f"--run-id {key}" in output.err
    repo = SQLiteRepository(lab.repo.path)
    before = repo.load_batch(key)
    assert before.status == "analyzed" and before.report_path is None
    folder = lab.folder(key)
    assert not list(folder.parent.glob(".building-*"))
    assert folder.exists() == (fault == "commit")
    if fault == "commit":
        original_pair = lab.read(key)
        assert lab.call("analyze", "--run-id", str(key)) == 1
        with repo.transaction() as db:
            db.execute("DROP TRIGGER interrupt")
    lab.now += timedelta(days=1)
    assert lab.call("report", "--run-id", str(key)) == 0
    saved = repo.load_batch(key)
    assert (
        saved.status == "reported"
        and saved.report_path == folder.relative_to(lab.root).as_posix()
    )
    assert saved.members == before.members
    assert lab.call("report") == 0
    if fault == "commit":
        assert lab.read(key) == original_pair
    else:
        assert lab.read(key)[1]["generated_at"].startswith("2026-12-22")
    assert len(lab.requests) == len(lab.models) == 1


@pytest.mark.parametrize(
    "conflict", ["occupied", "missing", "json", "md", "foreign", "date", "gone"]
)
def test_no_overwrite(lab, capsys, conflict):
    lab.init()
    assert lab.call("fetch") == 0
    key = selected(capsys)
    assert lab.call("rank") == 0
    folder = lab.folder(key)
    if conflict == "occupied":
        folder.mkdir(parents=True)
    else:
        assert lab.call("report") == 0
        path = folder / "report.json"
        if conflict == "missing":
            path.unlink()
        elif conflict == "json":
            path.write_bytes(b"{}")
        elif conflict == "md":
            (folder / "report.md").write_bytes(b"tampered")
        elif conflict == "gone":
            folder.rename(folder.with_name("prior"))
        else:
            data = json.loads(path.read_bytes())
            if conflict == "foreign":
                data["run_id"] = str(UUID(int=9))
            else:
                data["generated_at"] = "2025-01-01T00:00:00Z"
            path.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode())
    before = {p: p.read_bytes() for p in folder.glob("*")}
    assert lab.call("report") == 1
    assert {p: p.read_bytes() for p in folder.glob("*")} == before
    assert folder.exists() == (conflict != "gone")
    assert lab.repo.load_batch(key).status == (
        "ranked" if conflict == "occupied" else "reported"
    )
    assert len(lab.requests) == 1 and not lab.models


def test_publication_lock_and_replay(lab, capsys, monkeypatch):
    lab.init(enabled=True)
    assert lab.call("fetch") == 0
    key = selected(capsys)
    assert lab.call("rank") == 0
    with reporting.guard(lab.root):
        assert lab.call("report") == lab.call("analyze") == 1
    assert not lab.folder(key).exists() and not lab.models
    assert lab.call("report") == 0
    assert lab.read(key)[1]["items"][0]["analysis_state"] == "not_requested"
    prior = lab.repo.load_analyses(key)
    monkeypatch.setattr(KeywordRanker, "rank", lambda *_: pytest.fail("reranked"))
    assert lab.call("analyze") == lab.call("rank") == 0
    lab.repo.skip_analysis(key, "9912.00001", "disabled")
    assert lab.repo.load_analyses(key) == prior and not lab.models


@pytest.mark.parametrize(
    "field,value",
    [
        ("model", "other"),
        ("provider", "different"),
        ("base_url", "https://other.invalid/v1"),
        ("enabled", False),
    ],
)
def test_frozen_target(lab, field, value, capsys):
    lab.init(enabled=True)
    assert lab.call("fetch") == 0
    key = selected(capsys)
    assert lab.call("rank") == 0
    cfg = load_settings(lab.cfg).model_dump(mode="json")
    cfg["llm"][field] = value
    lab.configure(cfg)
    assert lab.call("analyze", "--run-id", str(key)) == (0 if field == "enabled" else 1)
    assert not lab.models
    assert lab.call("report", "--run-id", str(key)) == 0


@pytest.mark.parametrize(
    "case,exit_code",
    [
        ("empty", 0),
        ("no_match", 0),
        ("disabled", 0),
        ("no_abstract", 3),
        ("malformed", 3),
        ("truncated", 3),
        ("partial", 3),
        ("failed", 1),
        ("budget", 3),
    ],
)
def test_coverage_and_fallback(lab, case, exit_code, capsys):
    lab.init(en=True, enabled=case in {"malformed", "no_abstract", "budget"})
    cfg = load_settings(lab.cfg).model_dump(mode="json")
    if case == "empty":
        lab.pages = [feed()]
    if case == "no_match":
        cfg["research"]["topics"][0]["match_all"] = [
            ["dynamic graph link prediction", "temporal link prediction"]
        ]
    if case == "no_abstract":
        lab.pages = [feed(entry(abstract=""))]
    if case == "malformed":
        lab.payload = "not JSON " + SECRET
    if case == "truncated":
        cfg["research"].update(max_results=1, top_k=1)
        lab.pages = [feed(entry(), entry(2))]
    if case == "partial":
        cfg["collection"]["page_size"] = 1
        lab.pages = [feed(entry()), 400]
    if case == "failed":
        lab.pages = [400]
    if case == "budget":
        cfg["llm"]["run_token_budget"] = 1
    lab.configure(cfg)
    assert lab.call("run") == exit_code
    out = capsys.readouterr()
    assert SECRET not in out.out + out.err
    key = UUID(re.search(r"run_id=([\da-f-]+)", out.out)[1])
    if case == "failed":
        assert "coverage=failed" in out.out and "candidates" not in out.out
        assert not lab.folder(key).exists()
        assert lab.call("report", "--run-id", str(key)) == 1
        return
    md, data = lab.read(key)
    assert bool(data["incomplete"]) == (exit_code == 3)
    assert lab.call("report") == exit_code
    if case in {"partial", "truncated"}:
        assert data["coverage"] == case and data["warnings"][0] in md
        assert len(data["items"]) == 1
    elif case in {"no_match", "empty"}:
        assert not data["items"]
        assert ("No candidates" if case == "empty" else "No qualifying") in md
    else:
        item = data["items"][0]
        assert (
            item["analysis_state"]
            == {
                "malformed": "failed",
                "budget": "budget_exhausted",
                "disabled": "disabled",
                "no_abstract": "no_abstract",
            }[case]
        )
        assert item["question_source"] == "template" and item["analysis"] is None
    assert len(lab.models) == int(case == "malformed")
    assert len(lab.requests) == (2 if case == "partial" else 1)
    if case == "partial":
        assert lab.elapsed >= 3


def test_untrusted_text_and_urls(lab, capsys):
    lab.init(enabled=True, en=True)
    bad = "## Injected ![pixel](https://evil.invalid/x) <script>alert(1)</script>"
    cfg = load_settings(lab.cfg).model_dump(mode="json")
    cfg["research"]["topics"][0]["name"] = bad
    lab.configure(cfg)
    lab.pages = [
        feed(entry(title=TITLE + bad, author=bad + " Authorization: Bearer " + SECRET))
    ]
    lab.payload["relevance_to_user"] = bad + "\n# Heading\nC:\\Users\\Private\\path"
    lab.payload["potential_research_questions"] = ["[click](javascript:alert(1))"]
    assert lab.call("run") == 0
    key = selected(capsys)
    md, data = lab.read(key)
    for text in (md, json.dumps(data)):
        assert all(
            s not in text
            for s in (SECRET, "Authorization:", "evil.invalid", "Private", "javascript:")
        )
    assert "<script>" not in md and "![" not in md and "\n# Heading" not in md
    assert md.count("](") == 2


def test_legacy_report_no_rerank_or_links(lab, monkeypatch):
    lab.init()
    lab.repo.initialize()
    sql = (Path(__file__).parent / "fixtures/keyword_v1.sql").read_text(encoding="utf-8")
    with lab.repo.transaction() as db:
        db.executescript(sql)
    key = UUID(int=1)
    prior = lab.repo.load_scores(key)
    monkeypatch.setattr(KeywordRanker, "rank", lambda *_: pytest.fail("reranked"))
    assert lab.call("report", "--run-id", str(key)) == 0
    md = next(lab.root.rglob("report.md")).read_text(encoding="utf-8")
    assert "keyword-v1" in md and "无链接" in md
    assert lab.repo.load_scores(key) == prior
    lab.repo.save_scores(key, prior)
    assert lab.repo.load_analyses(key).attempts == 0


def test_revisit_gap(lab, capsys):
    lab.init(en=True)
    assert lab.call("run") == 0
    selected(capsys)
    lab.now += timedelta(days=12)
    lab.pages = [feed(entry(version=2)), feed()]
    assert lab.call("run") == 0
    key = selected(capsys)
    data = json.loads(next(lab.root.rglob(f"{key}/report.json")).read_bytes())
    assert data["stats"]["revised"] == data["stats"]["revisit"] == 1
    assert data["stats"]["new"] == 0 and data["items"][0]["via"] == "revisit"
    assert "Coverage gap" in str(data["warnings"])
    assert "outside the window" in str(data["warnings"])


@pytest.mark.parametrize(
    "url",
    [
        "https://arxiv.org.evil.invalid/abs/9912.00001v1",
        "https://arxiv.org@evil.invalid/abs/9912.00001v1",
        "https://arxiv.org/abs/9912.00001v2",
        "https://arxiv.org/abs/9912.00001v1?token=secret",
        "http://arxiv.org/abs/9912.00001v1",
        "javascript:alert(1)",
    ],
)
def test_reject_untrusted_source_link(lab, url, capsys):
    lab.init()
    assert lab.call("fetch") == 0
    key = selected(capsys)
    assert lab.call("rank") == 0
    batch = lab.repo.load_batch(key)
    ranking = lab.repo.load_scores(key)
    row = ranking.scores[0]
    # Include even links that the source schema would have rejected on ingestion.
    paper = row.paper.model_copy(update={"paper_url": url, "pdf_url": url})
    ranking = ranking.model_copy(update={"scores": (row.model_copy(update={"paper": paper}),)})
    result = reporting.build(
        replace(batch, diagnostics={}),
        lab.repo.load_settings(key),
        ranking,
        lab.repo.load_analyses(key),
        NOW,
    )
    assert result.items[0]["paper_url"] is result.items[0]["pdf_url"] is None
    assert result.stats["raw_entries"] is result.stats["duplicates"] is None


def test_unmodified_template_and_recovery_from_rank_failure(lab, monkeypatch, capsys):
    assert main(["init", "--config", str(lab.cfg)]) == 0
    with monkeypatch.context() as patch:

        def fail(*args):
            raise RuntimeError(SECRET)

        patch.setattr(KeywordRanker, "rank", fail)
        assert lab.call("run") == 1
    out = capsys.readouterr()
    key = UUID(re.search(r"run_id=([\da-f-]+)", out.out)[1])
    assert "researchgraph rank" in out.err and SECRET not in out.err
    assert lab.repo.load_batch(key).status == "fetched"
    assert lab.call("rank", "--run-id", str(key)) == 0
    assert lab.call("analyze", "--run-id", str(key)) == 0
    assert lab.call("report", "--run-id", str(key)) == 0
    assert len(lab.requests) == 1 and not lab.models


def test_cached_failure_and_reported_immutable(lab, capsys):
    lab.init(enabled=True)
    assert lab.call("run") == 0
    first = selected(capsys)
    prior = lab.repo.load_analyses(first)
    lab.pages.append(feed(entry(), entry(2)))
    lab.payload = "bad"
    assert lab.call("fetch") == lab.call("rank") == 0
    capsys.readouterr()
    assert lab.call("analyze") == 1
    key = selected(capsys)
    assert lab.call("report") == 3
    data = lab.read(key)[1]
    assert data["stats"]["cached"] == data["stats"]["analysis_failed"] == 1
    assert lab.repo.load_analyses(first) == prior
    assert lab.call("analyze", "--run-id", str(key)) == 1
    assert len(lab.models) == len(lab.requests) == 2


def test_sensitive_evidence_not_relabelled_as_verbatim(lab, capsys):
    lab.init(enabled=True)
    raw = "See https://unsafe.invalid/paper and /home/example/private.db"
    lab.pages = [feed(entry(abstract=raw))]
    lab.payload.update(method=raw, evidence=[{"field": "/method", "quote": raw}])
    assert lab.call("run") == 0
    key = selected(capsys)
    md, data = lab.read(key)
    assert data["items"][0]["analysis"]["evidence"][0]["quote"] is None
    assert "已隐藏引文" in md and "unsafe.invalid" not in md and "private.db" not in str(data)
    stored = lab.repo.load_analyses(key).items["9912.00001"].result
    assert stored.evidence[0].quote == raw


@contextmanager
def pipeline_for(lab, **kwargs):
    settings = load_settings(lab.cfg)
    provider = None
    if settings.llm.enabled:
        provider = ChatCompletions(
            settings.llm,
            transport=httpx.MockTransport(lab.model),
            credentials=lambda _: SECRET,
            estimator=byte_bound,
        )
    with ArxivCollector(
        transport=httpx.MockTransport(lab.atom),
        clock=lambda: lab.now,
        monotonic=lambda: lab.elapsed,
        wait=lab.wait,
        jitter=lambda: 0,
    ) as lane:
        yield Pipeline(
            lab.root,
            lab.repo,
            settings,
            collector=lane,
            provider=provider,
            clock=lambda: lab.now,
            **kwargs,
        )


def published_pair(folder):
    """Record identity, modification times and bytes to detect any replay write."""
    paths = (folder / "report.md", folder / "report.json")
    return tuple((p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes()) for p in paths)


def assert_rendered_pair(report, batch):
    folder, data = report
    md = (folder / "report.md").read_bytes()
    raw = (folder / "report.json").read_bytes()
    assert data.generated_at == json.loads(raw)["generated_at"] == "2026-12-21T23:59:00Z"
    assert markdown(data).encode("utf-8") == md
    assert json_report(data).encode("utf-8") == raw
    assert batch.diagnostics["report_sha256"] == hashlib.sha256(md + b"\0" + raw).hexdigest()
    assert str(batch.spec.run_id) == data.run_id == folder.name


@pytest.mark.parametrize(
    ("case", "coverage", "requests", "models"),
    [
        ("disabled", "complete", 1, 0),
        ("enabled", "complete", 1, 1),
        ("empty", "complete", 1, 0),
        ("partial", "partial", 2, 1),
        ("truncated", "truncated", 1, 1),
        ("failed", "failed", 1, 0),
    ],
)
def test_pipeline_final_batch(lab, case, coverage, requests, models):
    lab.init(enabled=case != "disabled")
    cfg = load_settings(lab.cfg).model_dump(mode="json")
    if case == "empty":
        lab.pages = [feed()]
    elif case == "failed":
        lab.pages = [400]
    elif case == "partial":
        cfg["collection"]["page_size"] = 1
        lab.pages = [feed(entry()), 400]
    elif case == "truncated":
        cfg["research"].update(max_results=1, top_k=1)
        lab.pages = [feed(entry(), entry(2))]
    lab.configure(cfg)
    lab.repo.initialize()
    with pipeline_for(lab) as pipe:
        summary = pipe.run()
    assert (len(lab.requests), len(lab.models)) == (requests, models)
    batch = summary.batch
    assert batch.coverage == coverage
    assert batch == lab.repo.load_batch(batch.spec.run_id)
    if case == "failed":
        assert batch.status == "failed" and batch.report_path is None
        assert summary.ranking is summary.analysis is summary.report is None
        assert not lab.folder(batch.spec.run_id).exists()
        return
    folder, data = summary.report
    assert batch.status == "reported"
    assert batch.report_path == folder.relative_to(lab.root).as_posix()
    assert batch.ranker_version == summary.ranking.ranker_version == data.ranker_version
    assert data.incomplete == (coverage != "complete")
    assert_rendered_pair(summary.report, batch)


@pytest.mark.parametrize("en", [False, True], ids=["zh-CN", "en"])
@pytest.mark.parametrize("interrupted", [False, True], ids=["registered", "recover"])
def test_pipeline_original_publication(lab, en, interrupted):
    lab.init(en=en, enabled=True)
    lab.repo.initialize()
    if interrupted:
        with lab.repo.transaction() as db:
            db.execute("""CREATE TRIGGER abort_registration BEFORE UPDATE OF status
                ON collection_runs WHEN NEW.status='reported'
                BEGIN SELECT RAISE(ABORT,'registration interrupted'); END""")
    ids = []
    with pipeline_for(lab, selected=ids.append) as pipe:
        if interrupted:
            with pytest.raises(sqlite3.IntegrityError, match="registration interrupted"):
                pipe.run()
        else:
            first = pipe.run().report
            assert_rendered_pair(first, lab.repo.load_batch(ids[0]))
    (key,) = ids
    folder = lab.folder(key)
    before = published_pair(folder)
    assert len(lab.requests) == len(lab.models) == 1
    lab.repo = SQLiteRepository(lab.repo.path)
    if interrupted:
        assert lab.repo.load_batch(key).status == "analyzed"
        with lab.repo.transaction() as db:
            db.execute("DROP TRIGGER abort_registration")
    with pipeline_for(lab) as pipe:
        for days in (1, 2):
            lab.now = NOW + timedelta(days=days)
            result = pipe.report(key)
            batch = lab.repo.load_batch(key)
            assert batch.status == "reported" and result[0] == folder
            assert result[1].language == ("en" if en else "zh-CN")
            assert published_pair(folder) == before
            assert len(lab.requests) == len(lab.models) == 1
            assert_rendered_pair(result, batch)
            if not interrupted:
                assert result == first


@pytest.mark.parametrize("damage", ["markdown", "json", "both"])
def test_pipeline_rejects_changed_pair(lab, damage):
    lab.init(enabled=True)
    lab.repo.initialize()
    with pipeline_for(lab) as pipe:
        folder, data = pipe.run().report
        key = UUID(data.run_id)
        batch = lab.repo.load_batch(key)
        lab.now += timedelta(days=1)
        forged = replace(data, generated_at="2026-12-22T23:59:00Z")
        if damage != "json":
            (folder / "report.md").write_bytes(markdown(forged).encode())
        if damage != "markdown":
            (folder / "report.json").write_bytes(json_report(forged).encode())
        damaged = published_pair(folder)
        with pytest.raises(
            ValueError,
            match="published report changed"
            if damage == "both"
            else "report differs from frozen data",
        ):
            pipe.report(key)
        assert published_pair(folder) == damaged
        assert lab.repo.load_batch(key) == batch
        assert len(lab.requests) == len(lab.models) == 1


def test_local_excerpts_are_separate_and_redacted(lab, capsys):
    lab.init(enabled=True)
    lab.pages = [feed(entry(abstract="We study graphs. We propose https://private.invalid/x."))]
    lab.payload.update(method="Graph study", evidence=[{"field": "/method", "sentence_id": 1}])
    assert lab.call("run") == 0
    key = selected(capsys)
    md, data = lab.read(key)
    analysis = data["items"][0]["analysis"]
    assert analysis["summary"] is None and not analysis["main_contributions"]
    assert "研究任务原文" in md and "We study graphs." in md
    assert analysis["source_excerpts"][1]["quote"] is None
    assert "private.invalid" not in md + str(data)
    assert lab.call("report", "--run-id", str(key)) == 0
    assert lab.read(key) == (md, data)


@pytest.mark.parametrize("en", [True, False])
def test_no_verified_facts_is_incomplete_with_local_excerpts(lab, capsys, en):
    lab.init(enabled=True, en=en)
    lab.pages = [feed(entry(abstract="We study graphs. We propose https://private.invalid/x."))]
    lab.payload.update(evidence=[], unverified_fields=["untrusted-model-text"])
    assert lab.call("run") == 3
    key = selected(capsys)
    md, data = lab.read(key)
    item = data["items"][0]
    assert data["incomplete"] and data["stats"]["analysis_failed"] == 1
    assert item["analysis"] is None and item["reason_code"] == "no_verified_facts"
    assert item["analysis_quality"]["verified_facts"] == 0
    assert item["analysis_quality"]["missing_refs"] > 0
    assert ("No verified facts" if en else "没有通过原文校验的事实") in md
    assert "We study graphs." in md and item["source_excerpts"][1]["quote"] is None
    assert "untrusted-model-text" not in md + str(data)
    assert "private.invalid" not in md + str(data) and SECRET not in md + str(data)
    assert lab.call("report", "--run-id", str(key)) == 3
    assert lab.read(key) == (md, data) and len(lab.models) == 1


@pytest.mark.parametrize(
    ("en", "finish", "content", "error", "caption"),
    [
        (False, "length", "{", "output_truncated", "输出达到长度上限"),
        (True, "stop", "{", "invalid_json", "Invalid model JSON"),
        (False, "stop", "{}", "invalid_fields", "分析字段不符合要求"),
        (True, SECRET, "{}", "unsupported_finish", "Unexpected finish"),
    ],
)
def test_diagnostic_report_round_trip(lab, capsys, en, finish, content, error, caption):
    lab.init(en=en, enabled=True)

    def handler(req):
        lab.models.append(req)
        return httpx.Response(
            200,
            json={
                "usage": {"prompt_tokens": 60, "completion_tokens": 13},
                "choices": [{"finish_reason": finish, "message": {"content": content}}],
            },
        )

    lab.model = handler
    assert lab.call("run") == 3
    captured = capsys.readouterr()
    assert error in captured.err and SECRET not in captured.err
    assert "input=60 output=13" in captured.out
    key = UUID(re.search(r"run_id=([a-f0-9-]+)", captured.out)[1])
    md, data = lab.read(key)
    item = data["items"][0]
    assert item["reason_code"] == "invalid_response" and data["incomplete"]
    assert item["model_attempts"] == [
        dict(
            finish_reason=finish if finish != SECRET else "other",
            error=error,
            prompt_tokens=60,
            completion_tokens=13,
            total_tokens=73,
        )
    ]
    assert caption in md and "60 tokens" in md and "13 tokens" in md
    assert SECRET not in md + str(data)
    assert lab.call("report", "--run-id", str(key)) == 3
    assert lab.read(key) == (md, data) and len(lab.models) == 1


@pytest.mark.parametrize("en", [True, False])
@pytest.mark.parametrize("partial", [True, False])
def test_field_diagnostics_are_safe_and_replayable(lab, capsys, en, partial):
    lab.init(enabled=True, en=en)
    cfg = load_settings(lab.cfg).model_dump(mode="json")
    cfg["llm"].update(
        provider="deepseek", model="deepseek-flash", base_url="https://api.deepseek.com"
    )
    lab.configure(cfg)
    marker = "do-not-publish-field-values"
    facts = [{"field": "method", "text": marker, "sentence_id": True}]
    if partial:
        facts.append({"field": "summary", "text": "Transfer", "sentence_id": 1})
    lab.payload = {"facts": facts, "questions": "How?"}
    code = 0 if partial else 3
    assert lab.call("run") == code
    captured = capsys.readouterr()
    assert "facts[0].sentence_id" in captured.err and "boolean" in captured.err
    key = UUID(re.search(r"run_id=([a-f0-9-]+)", captured.out)[1])
    md, data = lab.read(key)
    item = data["items"][0]
    issue = item["model_attempts"][0]["field_issues"][0]
    assert issue == dict(
        path="facts[0].sentence_id", expected="sentence_number", actual="boolean", reason="type"
    )
    assert item["analysis_quality"]["verified_facts"] == int(partial)
    assert item["analysis_quality"]["claims"] == len(facts)
    assert ("Field diagnostic" if en else "字段诊断") in md
    assert ("boolean" if en else "布尔值") in md
    assert marker not in captured.err + captured.out + md + str(data)
    assert bool(item["analysis"]) == partial and data["incomplete"] != partial
    assert lab.call("report", "--run-id", str(key)) == code
    assert lab.read(key) == (md, data) and len(lab.models) == 1


@pytest.mark.parametrize("en", [True, False])
@pytest.mark.parametrize("sensitive", [True, False])
def test_cited_facts_group_quotes_and_keep_input_indices(lab, capsys, en, sensitive):
    import html

    lab.init(enabled=True, en=en)
    cfg = load_settings(lab.cfg).model_dump(mode="json")
    cfg["llm"].update(
        provider="deepseek", model="deepseek-flash", base_url="https://api.deepseek.com"
    )
    lab.configure(cfg)
    last = "See https://unsafe.invalid/paper" if sensitive else "We evaluate future links."
    lab.pages = [feed(entry(abstract=QUOTE + " " + last))]
    lab.payload = {
        "facts": [
            {"field": "finding", "text": "19%", "sentence_id": 2},
            {"field": "finding", "text": "Original claim", "sentence_ids": [1, 2, 1]},
            {"field": "finding", "text": "Another claim", "sentence_id": 1},
        ]
    }
    assert lab.call("run") == 0
    key = selected(capsys)
    md, data = lab.read(key)
    analysis = data["items"][0]["analysis"]
    assert analysis["unverified_fields"] == ["/facts/0"]
    assert analysis["fact_sources"] == [
        dict(field="/main_findings/0", fact_index=1, sentence_ids=[1, 2]),
        dict(field="/main_findings/1", fact_index=2, sentence_ids=[1]),
    ]
    text = html.unescape(md)
    assert ("Findings 1" if en else "主要发现 1") in text
    assert ("Excluded model entries" if en else "未采纳的模型条目") in text
    assert "facts[0]" in text and "/main_findings/0" not in text
    assert text.count(QUOTE) == 1
    assert ("See above" if en else "见上文同一句") in text
    second = "Sentence 2" if en else "摘要第 2 句"
    assert (
        text.index("Original claim")
        < text.index(QUOTE)
        < text.index(second)
        < text.index("Another claim")
    )
    if sensitive:
        assert "unsafe.invalid" not in text + str(data)
        assert analysis["evidence"][1]["quote"] is None
        assert ("Excerpt withheld" if en else "已隐藏引文") in text
    else:
        assert last in text
    assert lab.call("report", "--run-id", str(key)) == 0
    assert lab.read(key) == (md, data) and len(lab.models) == 1
