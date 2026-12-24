"""Offline first-touch demo and guided Studio entry regressions."""

import json
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_studio import request

import researchgraph.studio as studio_module
from researchgraph import dashboard
from researchgraph.cli import main
from researchgraph.studio import Refusal, Studio

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "src" / "researchgraph" / "web"


def test_static_demo_is_deterministic_private_and_self_contained(tmp_path, monkeypatch):
    private = tmp_path / "private"
    (private / "reports" / "2026-01-01" / "secret").mkdir(parents=True)
    (private / "data").mkdir()
    (private / "reports" / "2026-01-01" / "secret" / "report.json").write_text(
        "TOP-SECRET-REPORT", encoding="utf-8"
    )
    (private / "data" / "researchgraph.sqlite3").write_text(
        "TOP-SECRET-DATABASE", encoding="utf-8"
    )
    (private / "researchgraph.yaml").write_text("TOP-SECRET-CONFIG", encoding="utf-8")
    monkeypatch.chdir(private)

    def must_not_read(*args, **kwargs):
        raise AssertionError("the static demo must not read local reports or databases")

    monkeypatch.setattr(dashboard, "_read", must_not_read)
    monkeypatch.setattr(dashboard, "attach_abstracts", must_not_read)
    first = dashboard.build_static_demo(tmp_path / "site-one")
    html = first.read_text(encoding="utf-8")
    assert first == tmp_path / "site-one" / "index.html"
    assert list(first.parent.iterdir()) == [first]
    assert html.startswith(dashboard._STATIC_DEMO_MARK)
    assert len(html) > 150_000
    assert "查看今日示例日报" in html
    assert "查看推荐理由" in html and "探索研究图谱" in html
    assert "虚构示例" in html and "示例日期：" in html and "2026-06-12" in html
    assert "浏览器不支持本地存储" in html or "浏览器不允许本地存储" in html
    assert "当前浏览器" in html
    assert "连接网络" not in html or "不会联网" in html
    assert "<link" not in html
    assert not re.search(r"<script[^>]+\bsrc\s*=", html, re.I)
    assert "@import" not in html
    assert "https://" not in html
    assert "http://" not in html.replace("http://www.w3.org/2000/svg", "")
    for secret in (
        "TOP-SECRET-REPORT",
        "TOP-SECRET-DATABASE",
        "TOP-SECRET-CONFIG",
        str(tmp_path),
    ):
        assert secret not in html
    second = dashboard.build_static_demo(tmp_path / "site-two")
    assert second.read_text(encoding="utf-8") == html
    assert (private / "researchgraph.yaml").read_text(encoding="utf-8") == "TOP-SECRET-CONFIG"


def test_static_demo_builder_preserves_unrelated_output_and_allows_rebuild(tmp_path):
    occupied = tmp_path / "occupied"
    occupied.mkdir()
    other = occupied / "notes.txt"
    other.write_text("keep me", encoding="utf-8")
    with pytest.raises(FileExistsError):
        dashboard.build_static_demo(occupied)
    assert other.read_text(encoding="utf-8") == "keep me"
    assert not (occupied / "index.html").exists()

    wrong = tmp_path / "wrong"
    wrong.mkdir()
    original = wrong / "index.html"
    original.write_text("my own page", encoding="utf-8")
    with pytest.raises(FileExistsError):
        dashboard.build_static_demo(wrong)
    assert original.read_text(encoding="utf-8") == "my own page"

    rebuilt = dashboard.build_static_demo(tmp_path / "rebuild")
    html = rebuilt.read_text(encoding="utf-8")
    assert dashboard.build_static_demo(tmp_path / "rebuild") == rebuilt
    assert rebuilt.read_text(encoding="utf-8") == html


def test_build_demo_script_creates_one_file_without_a_server(tmp_path):
    output = tmp_path / "public-demo"
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_demo.py"), "--out", str(output)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-1000:]
    assert Path(completed.stdout.strip()) == output / "index.html"
    assert list(output.iterdir()) == [output / "index.html"]
    assert (
        (output / "index.html")
        .read_text(encoding="utf-8")
        .startswith(dashboard._STATIC_DEMO_MARK)
    )


def test_fresh_studio_offers_sample_without_touching_real_state(tmp_path):
    app = Studio(tmp_path / "project" / "researchgraph.yaml")
    before = app.state()
    assert before["firstRun"] is True and before["batches"] == []
    sample = app.dispatch({"op": "sample"})
    assert sample["demo"] is True and len(sample["batches"]) == 60
    assert sample["batches"][0]["items"][0]["paper_id"].startswith("demo-")
    after = app.state()
    assert after == before
    assert not app.library.exists()
    assert app.dispatch({"op": "sample"}) == sample


def test_simple_setup_replaces_author_defaults_with_neutral_direction(tmp_path):
    config = tmp_path / "project" / "researchgraph.yaml"
    app = Studio(config)
    initial = app.state()
    assert initial["firstRun"] is True
    assert initial["quickDefaults"]["research"]["topics"] == []
    assert initial["quickDefaults"]["research"]["categories"] == []
    assert initial["quickDefaults"]["research"]["min_score"] == 0
    assert any(
        "graph" in topic["name"].lower() for topic in initial["profile"]["research"]["topics"]
    )
    reply = app.dispatch(
        {
            "op": "simple_profile",
            "ticket": app.ticket,
            "name": "Computational Biology and Health",
            "keywords": ["single-cell genomics", "medical image analysis"],
            "top_k": 7,
        }
    )
    assert reply["firstRun"] is False and reply["ticket"] != initial["ticket"]
    research = reply["profile"]["research"]
    assert len(research["topics"]) == 1
    topic = research["topics"][0]
    assert topic == {
        "name": "Computational Biology and Health",
        "keywords": ["single-cell genomics", "medical image analysis"],
        "weight": 1.0,
        "role": "core",
        "match_all": [],
    }
    assert research["categories"] == []
    assert research["lookback_days"] == 7
    assert research["max_results"] == 100
    assert research["min_score"] == 0
    assert research["require_core"] is False
    assert research["top_k"] == 7
    assert "dynamic graph link prediction" not in json.dumps(reply["profile"])
    assert not config.exists()
    restored = Studio(config).state()
    assert restored["firstRun"] is False
    assert restored["profile"] == reply["profile"]


def test_new_custom_direction_reopens_as_saved_and_survives_reload(tmp_path):
    config = tmp_path / "project" / "researchgraph.yaml"
    app = Studio(config)
    first = app.dispatch(
        {
            "op": "simple_profile",
            "ticket": app.ticket,
            "name": "Acoustics",
            "keywords": ["audio analysis"],
            "top_k": 4,
        }
    )
    assert first["profile"]["research"]["topics"][0]["name"] == "Acoustics"
    assert first["profile"]["research"]["topics"][0]["keywords"] == ["audio analysis"]
    assert first["profile"]["research"]["top_k"] == 4
    reopened = Studio(config)
    reopened_state = reopened.state()
    assert reopened_state["firstRun"] is False
    assert reopened_state["profile"] == first["profile"]
    edited = reopened.dispatch(
        {
            "op": "simple_profile",
            "ticket": reopened.ticket,
            "name": "Acoustics",
            "keywords": ["audio analysis"],
            "top_k": 6,
        }
    )
    expected = json.loads(json.dumps(first["profile"]))
    expected["research"]["top_k"] = 6
    assert edited["profile"] == expected
    assert Studio(config).state()["profile"] == expected


def test_simple_edit_only_changes_explicit_direction_fields(tmp_path):
    config = tmp_path / "project" / "researchgraph.yaml"
    app = Studio(config)
    profile = app.state()["profile"]
    profile["research"].update(
        categories=["cs.CL"],
        lookback_days=14,
        max_results=30,
        top_k=8,
        min_score=4.5,
        require_core=False,
        topics=[
            {
                "name": "Acoustics",
                "keywords": ["audio analysis"],
                "weight": 3.5,
                "role": "auxiliary",
                "match_all": [],
            }
        ],
    )
    profile.update(model="gpt-4.1-mini", language="en", papers=2)
    saved = app.dispatch({"op": "profile", "value": profile, "ticket": app.ticket})
    assert saved["firstRun"] is False
    reply = app.dispatch(
        {
            "op": "simple_profile",
            "ticket": saved["ticket"],
            "name": "Acoustics",
            "keywords": ["audio analysis", "signal processing"],
            "top_k": 6,
        }
    )
    research = reply["profile"]["research"]
    assert research["categories"] == ["cs.CL"]
    assert research["lookback_days"] == 14
    assert research["max_results"] == 30
    assert research["min_score"] == 4.5
    assert research["require_core"] is False
    assert research["top_k"] == 6
    assert research["topics"] == [
        {
            "name": "Acoustics",
            "keywords": ["audio analysis", "signal processing"],
            "weight": 3.5,
            "role": "auxiliary",
            "match_all": [],
        }
    ]
    assert reply["profile"]["model"] == "gpt-4.1-mini"
    assert reply["profile"]["language"] == "en"
    assert reply["profile"]["papers"] == 2
    assert not config.exists()


def test_simple_top_k_only_preserves_every_other_field_on_complex_profile(tmp_path):
    config = tmp_path / "project" / "researchgraph.yaml"
    app = Studio(config)
    profile = app.state()["profile"]
    profile["research"].update(
        categories=["cs.SD", "cs.RO"],
        lookback_days=12,
        max_results=25,
        top_k=4,
        min_score=3.25,
        require_core=True,
        topics=[
            {
                "name": "Acoustics",
                "keywords": ["signal processing", "audio analysis"],
                "weight": 4.0,
                "role": "core",
                "match_all": [["signal processing", "audio analysis"]],
            },
            {
                "name": "Robotics",
                "keywords": ["mobile robot"],
                "weight": 2.0,
                "role": "auxiliary",
                "match_all": [],
            },
        ],
    )
    profile.update(model="gpt-4.1-mini", language="en", papers=3)
    saved = app.dispatch({"op": "profile", "value": profile, "ticket": app.ticket})
    before = saved["profile"]
    reply = app.dispatch(
        {
            "op": "simple_profile",
            "ticket": saved["ticket"],
            "name": "Acoustics",
            "keywords": ["signal processing", "audio analysis"],
            "top_k": 6,
        }
    )
    expected = json.loads(json.dumps(before))
    expected["research"]["top_k"] = 6
    assert reply["profile"] == expected
    assert reply["profile"]["research"]["topics"] == before["research"]["topics"]
    restored = Studio(config).state()["profile"]
    assert restored == expected


def test_simple_edit_refuses_to_collapse_complex_profile(tmp_path):
    config = tmp_path / "project" / "researchgraph.yaml"
    app = Studio(config)
    profile = app.state()["profile"]
    profile["research"].update(
        categories=["cs.SD"],
        lookback_days=12,
        top_k=4,
        min_score=2.5,
        topics=[
            {
                "name": "Acoustics",
                "keywords": ["signal processing", "audio analysis"],
                "weight": 4.0,
                "role": "core",
                "match_all": [["signal processing", "audio analysis"]],
            },
            {
                "name": "Robotics",
                "keywords": ["mobile robot"],
                "weight": 2.0,
                "role": "auxiliary",
                "match_all": [],
            },
        ],
    )
    saved = app.dispatch({"op": "profile", "value": profile, "ticket": app.ticket})
    before_state = app.state()
    before_database = app.db.read_bytes()
    with pytest.raises(Refusal) as refused:
        app.dispatch(
            {
                "op": "simple_profile",
                "ticket": saved["ticket"],
                "name": "AI for Climate and Energy",
                "keywords": ["machine learning for climate"],
                "top_k": 6,
            }
        )
    assert refused.value.code == "advanced_required"
    assert "没有保存任何更改" in str(refused.value)
    assert app.ticket == saved["ticket"]
    assert app.state() == before_state
    assert app.db.read_bytes() == before_database


def test_existing_yaml_without_studio_profile_is_not_fresh_user(tmp_path):
    config = tmp_path / "project" / "researchgraph.yaml"
    config.parent.mkdir(parents=True)
    assert main(["init", "--config", str(config)]) == 0
    text = config.read_text(encoding="utf-8").replace(
        "Cross-Domain Dynamic Graph Link Prediction", "Acoustics"
    )
    config.write_text(text, encoding="utf-8")
    app = Studio(config)
    state = app.state()
    assert state["firstRun"] is False
    assert state["profile"]["research"]["topics"][0]["name"] == "Acoustics"
    ticket = app.ticket
    with pytest.raises(Refusal) as refused:
        app.dispatch(
            {
                "op": "simple_profile",
                "ticket": ticket,
                "name": "AI for Climate and Energy",
                "keywords": ["machine learning for climate"],
                "top_k": 6,
            }
        )
    assert refused.value.code == "advanced_required"
    assert app.ticket == ticket
    assert app.state() == state


@pytest.mark.parametrize(
    "change",
    [
        {"keywords": []},
        {"keywords": ["中文关键词"]},
        {"keywords": ["valid", "<script>"]},
        {"keywords": ["x"]},
        {"keywords": [f"term {i}" for i in range(13)]},
        {"top_k": 0},
        {"top_k": 101},
        {"top_k": True},
        {"name": ""},
    ],
)
def test_simple_setup_rejects_bad_direction_without_saving(tmp_path, change):
    app = Studio(tmp_path / "project" / "researchgraph.yaml")
    before = app.state()
    request_value = {
        "op": "simple_profile",
        "ticket": app.ticket,
        "name": "Example Direction",
        "keywords": ["machine learning"],
        "top_k": 5,
        **change,
    }
    with pytest.raises(Refusal) as refused:
        app.dispatch(request_value)
    assert refused.value.code == "direction_invalid"
    assert app.state() == before


def test_existing_profile_user_is_not_forced_through_onboarding(tmp_path):
    config = tmp_path / "project" / "researchgraph.yaml"
    app = Studio(config)
    assert app.state()["firstRun"] is True
    profile = app.state()["profile"]
    app.dispatch({"op": "profile", "value": profile, "ticket": app.ticket})
    assert Studio(config).state()["firstRun"] is False


def test_existing_reports_user_is_not_forced_through_onboarding(tmp_path, monkeypatch):
    config = tmp_path / "project" / "researchgraph.yaml"
    reports = config.parent / "reports"
    reports.mkdir(parents=True)
    app = Studio(config)
    batch = {"time": "2026-06-12T09:00:00+00:00", "items": [], "id": "existing"}
    monkeypatch.setattr(studio_module, "_read", lambda reports, issues: ([batch], 0))
    monkeypatch.setattr(studio_module, "audit_published_reports", lambda *a, **k: 0)
    state = app.state()
    assert state["firstRun"] is False and state["batches"]
    assert app.has_existing_workspace is True
    ticket = app.ticket
    with pytest.raises(Refusal) as refused:
        app.dispatch(
            {
                "op": "simple_profile",
                "ticket": ticket,
                "name": "AI for Climate and Energy",
                "keywords": ["machine learning for climate"],
                "top_k": 9,
            }
        )
    assert refused.value.code == "advanced_required"
    assert app.ticket == ticket and app.state()["profile"] == state["profile"]
    topic = state["profile"]["research"]["topics"][0]
    reply = app.dispatch(
        {
            "op": "simple_profile",
            "ticket": ticket,
            "name": topic["name"],
            "keywords": topic["keywords"],
            "top_k": 9,
        }
    )
    expected = json.loads(json.dumps(state["profile"]))
    expected["research"]["top_k"] = 9
    assert reply["profile"] == expected


def test_first_run_empty_collection_returns_actionable_data(tmp_path):
    report = SimpleNamespace(run_id="new-report", incomplete=False, items=[])
    result = SimpleNamespace(
        report=(tmp_path / "report", report), batch=SimpleNamespace(diagnostics={})
    )
    app = Studio(
        tmp_path / "project" / "researchgraph.yaml",
        pipeline=lambda *args, **kwargs: SimpleNamespace(run=lambda: result),
    )
    response = app.run({"ticket": app.ticket, "confirm": "arxiv"})
    assert response == {"id": "new-report", "incomplete": False, "recommended": 0}
    assert app.busy is False


def test_collection_failure_has_a_safe_code_and_next_step(tmp_path):
    result = SimpleNamespace(
        report=None,
        batch=SimpleNamespace(diagnostics={"errors": ["timeout"]}),
    )
    app = Studio(
        tmp_path / "project" / "researchgraph.yaml",
        pipeline=lambda *args, **kwargs: SimpleNamespace(run=lambda: result),
    )
    with pytest.raises(Refusal) as refused:
        app.run({"ticket": app.ticket, "confirm": "arxiv"})
    assert refused.value.code == "network"
    assert "检查网络后刷新" in str(refused.value)
    assert app.busy is False


def test_storage_failure_is_mapped_to_a_visible_recovery_code(tmp_path, monkeypatch):
    app = Studio(tmp_path / "project" / "researchgraph.yaml")

    def unavailable(*args, **kwargs):
        raise OSError("offline")

    monkeypatch.setattr(studio_module, "SQLiteRepository", unavailable)
    status, body = request(
        app,
        {"op": "run", "ticket": app.ticket, "confirm": "arxiv"},
    )
    result = json.loads(body)
    assert status == 500 and result["code"] == "storage"
    assert "目录权限" in result["error"]
    assert app.busy is False


def test_render_page_contains_guided_entry_without_changing_schedule_ui():
    html = dashboard.render_page({"studio": True}, live=True)
    for identifier in (
        "startSample",
        "startProfile",
        "sampleView",
        "demoIntro",
        "demoOpenDaily",
        "demoOpenReason",
        "demoOpenGraph",
        "demoHomeNav",
        "demoPapers",
        "demoTrends",
        "demoArchive",
    ):
        assert html.count(f'id="{identifier}"') == 1
    assert "看示例日报" in html and "设置我的研究方向" in html
    script = (WEB / "onboarding.js").read_text(encoding="utf-8")
    for expected in (
        "RG_DIRECTIONS",
        "simple_profile",
        "confirmRun()",
        "打开完整高级设置",
    ):
        assert expected in script
    studio_js = (WEB / "studio.js").read_text(encoding="utf-8")
    for expected in (
        "AI 分析：关闭",
        "阅读第一份日报",
        "调整研究方向",
        "重新查看确认",
        "刷新查看状态",
        "error.code",
    ):
        assert expected in studio_js
    css = (WEB / "studio.css").read_text(encoding="utf-8")
    assert "@media(max-width:760px)" in css
    assert ".direction-choice" in css and "#sampleView" not in css
    assert "innerHTML" not in script
