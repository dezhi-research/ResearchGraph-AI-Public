"""Offline release checks. All paper metadata is fictional."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import yaml

from researchgraph.collectors import ArxivCollector
from researchgraph.dashboard import build_static_demo
from researchgraph.public_hub import build_public_hub
from scripts import daily_report, verify_arxiv, verify_install

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 5, tzinfo=UTC)


def feed(count=1):
    entries = "".join(
        f"<entry><id>https://arxiv.org/abs/9912.{i:05d}v1</id>"
        "<title>Fictional temporal link prediction</title>"
        "<published>2026-12-03T00:00:00Z</published>"
        '<category term="cs.LG"/></entry>'
        for i in range(1, count + 1)
    )
    return f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'.encode()


def test_two_pass_sample(tmp_path):
    calls, waits = [], []

    def respond(request):
        calls.append(request.url.host)
        return httpx.Response(200, content=feed(2))

    def factory():
        return verify_arxiv.Sample(transport=httpx.MockTransport(respond), clock=lambda: NOW)

    root = tmp_path / "sample"
    verify_arxiv.verify(root, factory, waits.append)
    first, second = json.loads((root / "verification.json").read_bytes())
    assert first["ids"] == second["ids"] and first["run_id"] != second["run_id"]
    assert first["stats"]["new"] == second["stats"]["seen"] == 2
    assert calls == ["export.arxiv.org"] * 2 and waits == [4]
    with pytest.raises(FileExistsError):
        verify_arxiv.verify(root, factory, waits.append)


@pytest.mark.parametrize("count", [0, 20])
def test_sample_rejects_empty_or_unbounded_page(tmp_path, count):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, content=feed(count))

    def factory():
        return verify_arxiv.Sample(transport=httpx.MockTransport(respond), clock=lambda: NOW)

    with pytest.raises(RuntimeError):
        verify_arxiv.verify(tmp_path / "sample", factory, lambda _: None)
    assert len(calls) == 1


@pytest.mark.parametrize("status", [200, 400])
def test_daily_artifacts_only(tmp_path, monkeypatch, status):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "researchgraph.yaml").write_text("not valid configuration", encoding="utf8")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "private-test-value")
    calls = []

    def respond(request):
        calls.append(request.url.host)
        return httpx.Response(status, content=feed())

    output = tmp_path / "output"
    with ArxivCollector(transport=httpx.MockTransport(respond), clock=lambda: NOW) as collector:
        code = daily_report.generate(output, collector=collector, clock=lambda: NOW)
    assert calls == ["export.arxiv.org"]
    if status != 200:
        assert code == 1 and not output.exists()
        return
    assert code == 0
    assert {p.name for p in output.iterdir()} == {"report.md", "report.json", "public-hub.json"}
    data = json.loads((output / "report.json").read_bytes())
    md = (output / "report.md").read_text(encoding="utf8")
    assert daily_report.NOTICE in md and daily_report.NOTICE in data["warnings"]
    assert data["items"][0]["analysis_state"] == "disabled"
    assert "private-test-value" not in md + str(data)

    public_file = output / "public-hub.json"
    public = json.loads(public_file.read_bytes())
    public["report"]["warnings"] = ["PRIVATE-WARNING"]
    public["report"]["query"]["debug"] = "PRIVATE-QUERY"
    public["report"]["items"][0].update(
        abstract="PRIVATE-ABSTRACT",
        relevance="PRIVATE-NOTE",
        paper_url="https://invalid.example/PRIVATE-URL",
    )
    public_file.write_text(json.dumps(public), encoding="utf-8")
    site = build_public_hub([public_file, public_file], tmp_path / "site")
    html = site.read_text(encoding="utf-8")
    assert '"publicHub":true' in html
    assert "Fictional temporal link prediction" in html
    assert "https://arxiv.org/abs/9912.00001v1" in html
    assert "PRIVATE-" not in html and "private-test-value" not in html
    assert str(output) not in html and calls == ["export.arxiv.org"]
    assert html == build_public_hub([public_file], site.parent).read_text(encoding="utf-8")
    demo = build_static_demo(tmp_path / "demo")
    with pytest.raises(FileExistsError):
        build_public_hub([public_file], demo.parent)
    with pytest.raises(ValueError, match="public-hub.json"):
        build_public_hub([output / "report.json"], tmp_path / "rejected")
    public["report"]["items"][0]["analysis"] = {"arbitrary": "PRIVATE-MODEL"}
    public_file.write_text(json.dumps(public), encoding="utf-8")
    with pytest.raises(ValueError, match="disabled analysis"):
        build_public_hub([public_file], tmp_path / "rejected")
    assert not (tmp_path / "rejected").exists()


@pytest.mark.parametrize(
    "name",
    [
        "a/.env",
        "a/data/db",
        "reports/report.md",
        "x.sqlite3-wal",
        "researchgraph.yaml",
        "../outside",
        "a/demo.pem",
        "private.yml",
    ],
)
def test_reject_runtime_files(name):
    with pytest.raises(ValueError):
        verify_install.audit(name, b"x")


def test_check_archive_content():
    verify_install.audit("researchgraph/default.yaml", b"enabled: false")
    verify_install.audit(
        "scripts/verify_install.py", Path(verify_install.__file__).read_bytes()
    )
    for kind in (b"", b"RSA ", b"OPENSSH ", b"ENCRYPTED "):
        with pytest.raises(ValueError):
            verify_install.audit("README.md", b"-----BEGIN " + kind + b"PRIVATE KEY-----")
    with pytest.raises(ValueError):
        verify_install.audit("README.md", b"sk-" + b"a" * 32)


def test_workflows_are_read_only_and_scoped():
    configs = {}
    for name in ("ci", "daily_update"):
        body = (ROOT / ".github/workflows" / (name + ".yml")).read_text(encoding="utf8")
        cfg = configs[name] = yaml.safe_load(body)
        assert cfg["permissions"] == {"contents": "read"}
        assert "secrets." not in body.lower() and "pull_request_target" not in body
        for job in cfg["jobs"].values():
            assert 0 < job["timeout-minutes"] <= 20
            for step in job["steps"]:
                if "uses" in step:
                    assert re.fullmatch(
                        r"actions/(checkout|setup-python|upload-artifact)@[0-9a-f]{40}",
                        step["uses"],
                    )
                    if step["uses"].startswith("actions/checkout@"):
                        assert step["with"]["persist-credentials"] is False
    ci = configs["ci"]
    assert set(ci["on"]) == {"push", "pull_request", "workflow_dispatch"}
    matrix = ci["jobs"]["verify"]["strategy"]["matrix"]
    assert set(matrix["os"]) == {"windows-latest", "ubuntu-latest"}
    assert set(matrix["python"]) == {"3.11", "3.14"}
    daily = configs["daily_update"]
    assert daily["on"]["schedule"] == [{"cron": "17 1 * * *"}]
    job = daily["jobs"]["brief"]
    assert "default_branch" in job["if"] and "ENABLE_DAILY_REPORT" in job["if"]
    assert job["steps"][-1]["with"]["path"].splitlines() == [
        "${{ runner.temp }}/brief/report.md",
        "${{ runner.temp }}/brief/report.json",
        "${{ runner.temp }}/brief/public-hub.json",
    ]
