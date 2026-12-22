"""Offline library safety, packaging contract and CLI behavior."""

import base64
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import pytest

from researchgraph.cli import main
from researchgraph.dashboard import build_dashboard

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "zh-CN" / "brief.json"


def sample():
    return json.loads(SAMPLE.read_bytes())


def publish(root, report):
    path = root / "reports" / report["started_at"][:10] / report["run_id"] / "report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def content(page):
    html = page.read_text(encoding="utf-8")
    assert "@@DATA@@" not in html
    script = html.split("<script>")[1].split("</script>")[0]
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert f"script-src 'sha256-{digest}'" in html
    assert "default-src 'none'" in html
    assert "innerHTML" not in script
    return json.loads(html.split('id="payload">')[1].split("</script>")[0])


def test_demo_and_empty_local(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["dashboard", "--demo"]) == 0
    demo = content(tmp_path / "reports/demo.html")
    assert len(demo["batches"]) == 14
    assert len({p["paper_id"] for b in demo["batches"] for p in b["items"]}) == 12
    assert main(["dashboard"]) == 0
    local = content(tmp_path / "reports/library.html")
    assert local["batches"] == []
    assert local["key"] != demo["key"]
    assert not (tmp_path / "data").exists()
    assert not (tmp_path / "researchgraph.yaml").exists()


def test_report_data_is_inert_and_scoped(tmp_path):
    report = sample()
    injection = "</script><script>alert(1)</script>"
    paper = report["items"][0]
    paper.update(title=injection, paper_url="javascript:bad", extra="PRIVATE-FIELD")
    report["warnings"].append(injection)
    report["items"][1]["paper_url"] = "https://arxiv.org/abs/9900.00002v1"
    doc = publish(tmp_path, report)
    original = doc.read_bytes()
    out, count, skipped = build_dashboard(tmp_path)
    assert (count, skipped) == (1, 0)
    html = out.read_text(encoding="utf-8")
    assert all(x not in html for x in (injection, "javascript:bad", "PRIVATE-FIELD"))
    batch = content(out)["batches"][0]
    assert batch["items"][0]["title"] == injection
    assert "url" not in batch["items"][0]
    assert batch["items"][1]["url"] == "https://arxiv.org/abs/9900.00002v1"
    assert doc.read_bytes() == original


def test_multiple_editions_and_refresh(tmp_path):
    new = sample()
    new.update(
        started_at="2026-06-12T22:00:00Z", run_id=str(uuid4()), items=[], incomplete=True
    )
    new["stats"]["recommended"] = 0
    publish(tmp_path, new)
    page, *_ = build_dashboard(tmp_path)
    publish(tmp_path, sample())
    assert main(["dashboard", "--config", str(tmp_path / "missing.yaml")]) == 0
    batches = content(page)["batches"]
    assert [b["id"] for b in batches] == [new["run_id"], sample()["run_id"]]
    assert batches[0]["incomplete"] and not batches[0]["items"]


@pytest.mark.parametrize("case", ["corrupt", "wrong_id", "wrong_count", "duplicate", "future"])
def test_bad_editions_are_skipped(tmp_path, case, capsys):
    report = sample()
    publish(tmp_path, report)
    report["run_id"] = str(uuid4())
    path = publish(tmp_path, report)
    if case == "wrong_id":
        report["run_id"] = str(uuid4())
    elif case == "wrong_count":
        report["stats"]["recommended"] = 12
    elif case == "duplicate":
        report["items"][1] = report["items"][0]
    elif case == "future":
        report["schema_version"] = "report-v2"
    path.write_text("secret-invalid" if case == "corrupt" else json.dumps(report))
    assert main(["dashboard", "--config", str(tmp_path / "a.yaml")]) == 3
    assert "secret-invalid" not in capsys.readouterr().err
    data = content(tmp_path / "reports/library.html")
    assert data["skipped"] == len(data["batches"]) == 1


def test_unrelated_output_is_preserved(tmp_path):
    path = tmp_path / "reports/library.html"
    path.parent.mkdir()
    path.write_bytes(b"existing")
    assert main(["dashboard", "--config", str(tmp_path / "unused.yaml")]) == 1
    assert path.read_bytes() == b"existing"


def test_rejects_links(tmp_path, monkeypatch):
    outside = tmp_path / "private"
    outside.mkdir()
    try:
        (tmp_path / "reports").symlink_to(outside, target_is_directory=True)
    except OSError:
        # Non-admin Windows users may not have permission to create actual links.
        is_link = Path.is_symlink
        monkeypatch.setattr(Path, "is_symlink", lambda p: p.name == "reports" or is_link(p))
    with pytest.raises(ValueError):
        build_dashboard(tmp_path)
    assert not list(outside.iterdir())
