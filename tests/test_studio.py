"""No sockets, model accounts or live papers are needed to test the local studio."""

import io
import json
from email.message import Message
from types import SimpleNamespace

import pytest

from researchgraph.cli import main
from researchgraph.dashboard import render_page
from researchgraph.local_server import Handler
from researchgraph.studio import Refusal, Studio


@pytest.fixture
def studio(tmp_path):
    return Studio(tmp_path / "researchgraph.yaml", demo=True)


def test_saved_reading_and_theme_are_separate(studio):
    state = studio.state()
    pid = state["batches"][0]["items"][0]["paper_id"]
    reading = dict(status="reading", note="核对数据划分 <example>", saved=True)
    studio.dispatch({"op": "reading", "id": pid, "value": reading})
    studio.dispatch({"op": "theme", "dark": True})
    config = studio.root / "researchgraph.yaml"
    restored = Studio(config, True).state()
    assert restored["reading"] == {pid: reading}
    assert restored["dark"]
    assert not Studio(config).state()["reading"] and not config.exists()
    assert not (studio.root / "reports").exists()


def test_watch_is_persistent_isolated_and_does_not_change_collection(studio):
    original = studio.state()
    config = studio.root / "researchgraph.yaml"
    action = dict(op="watch", term="Ｍemory  Replay", enabled=True)
    assert studio.dispatch(action) == {"watch": ["memory replay"]}
    assert studio.dispatch(action) == {"watch": ["memory replay"]}
    second = Studio(config, True)
    second.dispatch(dict(action, term="图结构蒸馏"))
    assert studio.state()["watch"] == ["memory replay", "图结构蒸馏"]
    assert Studio(config).state()["watch"] == []
    assert studio.state()["ticket"] == original["ticket"]
    assert studio.state()["profile"] == original["profile"]
    assert not config.exists() and not studio.library.exists()
    assert studio.dispatch(dict(action, enabled=False)) == {"watch": ["图结构蒸馏"]}
    assert second.state()["watch"] == ["图结构蒸馏"]


@pytest.mark.parametrize(
    ("term", "enabled"),
    [
        (" ", True),
        ("<script>", True),
        ("x" * 81, True),
        (None, False),
        ("test", 1),
        ("---", True),
    ],
)
def test_watch_rejects_bad_input(studio, term, enabled):
    with pytest.raises(ValueError):
        studio.dispatch(dict(op="watch", term=term, enabled=enabled))
    assert studio.state()["watch"] == []


def test_watch_limit_is_transactional(studio):
    studio.put("watch", [f"term {i}" for i in range(100)])
    with pytest.raises(Refusal):
        studio.dispatch(dict(op="watch", term="one more", enabled=True))
    assert len(studio.state()["watch"]) == 100
    studio.dispatch(dict(op="watch", term="term 5", enabled=False))
    assert len(studio.dispatch(dict(op="watch", term="one more", enabled=True))["watch"]) == 100


def test_demo_disallows_network_and_unknown_ids(studio):
    for confirm in ("arxiv", "arxiv+model"):
        with pytest.raises(Refusal):
            studio.run(dict(ticket=studio.ticket, confirm=confirm))
    with pytest.raises(Refusal):
        studio.dispatch({"op": "reading", "id": "unknown", "value": {}})
    assert not studio.library.exists()


def test_profile_survives_restart_and_yaml_is_preserved(tmp_path):
    config = tmp_path / "project.yaml"
    assert main(["init", "--config", str(config)]) == 0
    original = config.read_bytes()
    studio = Studio(config)
    old = studio.ticket
    settings = studio.state()["profile"]
    settings["research"]["topics"] = [dict(name="Astronomy", keywords=["planet formation"])]
    settings.update(model="gpt-4.1-mini", papers=2, language="en")
    reply = studio.dispatch(dict(op="profile", value=settings, ticket=old))
    assert old != reply["ticket"]
    assert Studio(config).pref.research.topics[0].name == "Astronomy"
    assert config.read_bytes() == original
    with pytest.raises(Refusal):
        studio.run(dict(ticket=old, confirm="arxiv"))
    assert not studio.library.exists()


@pytest.mark.parametrize(
    "extra",
    [
        {"papers": 0},
        {"papers": 6},
        {"model": "unknown"},
        {"base_url": "https://example.invalid"},
        {"enabled": True},
        {"research": {"topics": []}},
    ],
)
def test_reject_unsupported_settings(studio, extra):
    orig = studio.state()["profile"]
    with pytest.raises(ValueError):
        studio.dispatch(dict(op="profile", ticket=studio.ticket, value={**orig, **extra}))
    assert studio.state()["profile"] == orig


def test_ai_needs_explicit_confirmation_and_key(tmp_path, monkeypatch):
    app = Studio(tmp_path / "config.yaml")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(Refusal):
        app.run({"ticket": app.ticket})
    with pytest.raises(Refusal):
        app.run(dict(ticket=app.ticket, confirm="arxiv+model"))
    assert not app.library.exists()
    app.busy = True
    with pytest.raises(Refusal):
        app.run(dict(ticket=app.ticket, confirm="arxiv"))


def test_one_run_per_ticket_even_after_failure(tmp_path):
    def fail(*args):
        raise RuntimeError("offline")

    app = Studio(tmp_path / "config.yaml", pipeline=fail)
    req = dict(ticket=app.ticket, confirm="arxiv")
    with pytest.raises(RuntimeError):
        app.run(req)
    assert not app.busy
    with pytest.raises(Refusal):
        app.run(req)


def request(
    app,
    values,
    *,
    host="127.0.0.1:8899",
    origin="http://127.0.0.1:8899",
    token="test-only",
    path="/api",
    mime="application/json",
):
    handler = object.__new__(Handler)
    handler.server = SimpleNamespace(studio=app, key="test-only", host="127.0.0.1:8899")
    handler.headers = Message()
    handler.path = path
    raw = json.dumps(values).encode()
    for key, value in {
        "Host": host,
        "Origin": origin,
        "X-Session": token,
        "Content-Type": mime,
        "Content-Length": str(len(raw)),
    }.items():
        handler.headers[key] = value
    handler.rfile = io.BytesIO(raw)
    captured = []
    handler.respond = lambda code, body: captured.append((code, body))
    handler.do_POST()
    return captured[0]


@pytest.mark.parametrize(
    "change",
    [
        {"host": "example.invalid"},
        {"origin": "https://example.invalid"},
        {"token": ""},
        {"token": "mismatch"},
        {"mime": "text/plain"},
        {"path": "/outside"},
    ],
)
def test_only_session_same_origin_requests_are_allowed(studio, change):
    assert request(studio, {"op": "theme", "dark": True}, **change)[0] == 403
    assert not studio.state()["dark"]


def test_shell_and_response_do_not_leak_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key-never-echo")
    app = Studio(tmp_path / "config.yaml")
    status, body = request(app, {"op": "state"})
    assert status == 200 and json.loads(body)["models"]["deepseek-flash"]["ready"]
    assert b"test-key-never-echo" not in body
    html = render_page({"studio": True}, live=True)
    assert "connect-src 'self'" in html and app.ticket not in html
    assert "test-key-never-echo" not in html and str(tmp_path) not in html
    status, body = request(
        app, {"op": "profile", "ticket": app.ticket, "value": {"secret": "test-key-never-echo"}}
    )
    assert status == 400 and b"test-key-never-echo" not in body
    assert main(["studio", "--port", "65536"]) == 2
