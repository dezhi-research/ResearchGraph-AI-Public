"""Exercise argparse, real local storage and rendering with synthetic HTTP only."""

import hashlib
import json
import re
import sqlite3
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
