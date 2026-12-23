"""Offline Stage 12.5 tests: native-task adapter is always faked."""

import base64
import json
import shutil
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from test_stage5 import SECRET, Lab, entry, feed, partial_feed

from researchgraph import reporting, scheduling
from researchgraph.cli import main
from researchgraph.collectors import ArxivCollector
from researchgraph.dashboard import build_dashboard
from researchgraph.studio import Studio


class FakeScheduler:
    def __init__(self):
        self.tasks = {}
        self.calls = []
        self.specs = []
        self.fail_query = False
        self.query_results = []

    def query(self, name):
        self.calls.append(("query", name))
        if self.fail_query:
            raise scheduling.SchedulerQueryError
        if self.query_results:
            return self.query_results.pop(0)
        return self.tasks.get(name)

    def install(self, spec):
        self.calls.append(("install", spec.name))
        self.specs.append(spec)
        self.tasks[spec.name] = scheduling.TaskInfo(
            description=spec.description,
            enabled=spec.enabled,
            execute=spec.executable,
            arguments=spec.arguments,
            working_directory=spec.working_directory,
            start_boundary=spec.start_boundary,
            next_run=spec.next_local,
            actions=(
                scheduling.TaskAction(spec.executable, spec.arguments, spec.working_directory),
            ),
            triggers=(scheduling.TaskTrigger("daily", spec.start_boundary, True, 1),),
            start_when_available=True,
            multiple_instances="IgnoreNew",
            run_level="Limited",
            logon_type="Interactive",
            current_user=True,
        )

    def set_enabled(self, name, enabled):
        self.calls.append(("enable" if enabled else "disable", name))
        self.tasks[name] = replace(self.tasks[name], enabled=enabled)

    def remove(self, name):
        self.calls.append(("remove", name))
        self.tasks.pop(name, None)


class WindowsBoundaryScheduler(FakeScheduler):
    """Simulate the UTC StartBoundary serialized by native Windows task objects."""

    def __init__(self, local_timezone):
        super().__init__()
        self.local_timezone = local_timezone

    def install(self, spec):
        super().install(spec)
        info = self.tasks[spec.name]
        local = datetime.fromisoformat(spec.start_boundary).replace(tzinfo=self.local_timezone)
        boundary = local.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        trigger = replace(info.triggers[0], start_boundary=boundary)
        self.tasks[spec.name] = replace(
            info,
            start_boundary=boundary,
            triggers=(trigger,),
        )


class ExplodingScheduler:
    def query(self, name):
        raise AssertionError("demo/static must not query the system scheduler")

    def install(self, spec):
        raise AssertionError

    def set_enabled(self, name, enabled):
        raise AssertionError

    def remove(self, name):
        raise AssertionError


def lane(lab):
    return ArxivCollector(
        transport=httpx.MockTransport(lab.atom),
        clock=lambda: lab.now,
        monotonic=lambda: lab.elapsed,
        wait=lab.wait,
        jitter=lambda: 0,
    )


def run_play(lab, *args, **kwargs):
    return main(
        [*args, "--config", str(lab.cfg)],
        clock=kwargs.pop("clock", lambda: lab.now),
        **kwargs,
    )


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return Lab(tmp_path / "科研 工作区")


def state_file(lab):
    return scheduling.journal_path(lab.root, lab.cfg)


def json_output(capsys):
    text = capsys.readouterr().out.strip()
    return json.loads(text.splitlines()[-1])


def test_schedule_status_and_preview_are_readonly(lab, capsys):
    lab.init(enabled=True)
    fake = FakeScheduler()
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    assert (
        run_play(
            lab,
            "schedule",
            "install",
            "--at",
            "09:00",
            "--dry-run",
            scheduler=fake,
            clock=lambda: stamp,
        )
        == 0
    )
    preview = json_output(capsys)
    assert preview["action"] == "dry-run"
    assert preview["at"] == "09:00"
    assert preview["model_enabled"] is False and preview["yaml_llm_enabled"] is True
    spec = scheduling.build_task_spec(lab.cfg, "09:00", stamp)
    assert preview["next_local"] == spec.next_local and preview["next_utc"] == spec.next_utc
    assert preview["config"] == str(lab.cfg.resolve())
    assert preview["search_terms"] and "categories" in preview
    assert preview["system"]["state"] == "not_installed"
    assert not fake.specs and not [call for call in fake.calls if call[0] != "query"]
    assert not (lab.root / "data").exists()
    assert not lab.requests
    missing = lab.root.parent / "not-created" / "missing.yaml"
    assert (
        main(
            ["schedule", "status", "--config", str(missing)],
            scheduler=fake,
            clock=lambda: stamp,
        )
        == 0
    )
    status = json_output(capsys)
    assert status["state"] == "not_installed"
    assert not missing.exists() and not missing.parent.exists()


def test_installed_task_launcher_uses_isolated_cli_module(lab):
    lab.init()
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    spec = scheduling.build_task_spec(lab.cfg, "09:00", stamp)
    assert spec.argv[:4] == ("-I", "-m", "researchgraph.cli", "schedule")
    assert spec.arguments == subprocess.list2cmdline(spec.argv)
    assert Path(spec.executable) == Path(sys.executable).absolute()
    # build_task_spec must not turn a venv launcher into the base interpreter.
    linked = lab.root / "venv" / "bin" / "python"
    built = scheduling.build_task_spec(lab.cfg, "09:00", stamp, executable=linked)
    assert built.executable == str(linked.absolute())


@pytest.mark.parametrize(
    "at", ["9:00", "24:00", "09:60", "09:00:00", "09:00 ", "", "０９:００"]
)
def test_schedule_rejects_bad_local_times(lab, capsys, at):
    lab.init()
    fake = FakeScheduler()
    assert run_play(lab, "schedule", "install", "--at", at, "--dry-run", scheduler=fake) == 2
    assert not fake.specs and not fake.tasks


def test_schedule_writes_need_explicit_confirmation(lab, capsys):
    lab.init()
    fake = FakeScheduler()
    for args in [
        ("install", "--at", "09:00"),
        ("disable",),
        ("enable",),
        ("remove",),
    ]:
        assert run_play(lab, "schedule", *args, scheduler=fake) == 2
    assert not fake.specs and not fake.tasks
    assert not fake.calls


def test_schedule_install_paths_idempotence_and_lifecycle(lab, capsys):
    lab.init()
    fake = FakeScheduler()
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    assert (
        run_play(
            lab,
            "schedule",
            "install",
            "--at",
            "09:00",
            "--confirm",
            scheduler=fake,
            clock=lambda: stamp,
        )
        == 0
    )
    first = json_output(capsys)
    assert first["action"] == "install" and first["state"] == "enabled"
    assert first["at"] == "09:00"
    (spec,) = fake.specs
    assert first["next_run"] == spec.next_local
    assert spec.project == lab.root.resolve() and spec.config == lab.cfg.resolve()
    assert Path(spec.executable) == Path(sys.executable).absolute()
    assert Path(spec.executable).is_absolute() and spec.working_directory == str(spec.project)
    assert spec.start_when_available is True and spec.multiple_instances == "IgnoreNew"
    assert "researchgraph" in spec.arguments and "schedule" in spec.arguments
    assert f'"{lab.cfg.resolve()}"' in spec.arguments
    assert spec.name.isascii() and spec.marker in spec.description
    assert str(lab.root) not in spec.description
    assert not (lab.root / "data").exists() and not lab.requests
    assert (
        run_play(
            lab,
            "schedule",
            "install",
            "--at",
            "09:00",
            "--confirm",
            scheduler=fake,
            clock=lambda: stamp,
        )
        == 0
    )
    assert len(fake.tasks) == 1 and len(fake.specs) == 1
    assert run_play(lab, "schedule", "status", scheduler=fake) == 0
    assert json_output(capsys)["state"] == "enabled"
    assert run_play(lab, "schedule", "disable", "--confirm", scheduler=fake) == 0
    assert json_output(capsys)["state"] == "disabled"
    assert run_play(lab, "schedule", "enable", "--confirm", scheduler=fake) == 0
    assert json_output(capsys)["state"] == "enabled"
    keep = lab.root / "keep.txt"
    keep.write_text("kept", encoding="utf-8")
    assert run_play(lab, "schedule", "remove", "--confirm", scheduler=fake) == 0
    assert json_output(capsys)["state"] == "not_installed"
    assert not fake.tasks and keep.read_text(encoding="utf-8") == "kept"
    assert lab.cfg.is_file()


def test_reinstall_is_noop_and_changed_time_preserves_disabled(lab, capsys, monkeypatch):
    lab.init()
    fake = FakeScheduler()
    first_day = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    assert (
        scheduling.install_schedule(lab.cfg, "09:00", scheduler=fake, clock=lambda: first_day)[
            "state"
        ]
        == "enabled"
    )
    name, _ = scheduling.task_identity(lab.cfg)
    original = fake.tasks[name]
    assert (
        scheduling.set_task_enabled(lab.cfg, False, scheduler=fake, clock=lambda: first_day)[
            "state"
        ]
        == "disabled"
    )
    fake.calls.clear()
    original_set_enabled = fake.set_enabled

    def fail_if_second_phase(name, enabled):
        fake.calls.append(("unexpected_enable", name))
        raise scheduling.SchedulerQueryError

    monkeypatch.setattr(fake, "set_enabled", fail_if_second_phase)
    next_day = first_day + timedelta(days=1)
    view = scheduling.install_schedule(lab.cfg, "09:00", scheduler=fake, clock=lambda: next_day)
    assert view["state"] == "disabled"
    assert len(fake.specs) == 1 and fake.tasks[name].enabled is False
    assert fake.tasks[name].start_boundary == original.start_boundary
    assert not [call for call in fake.calls if call[0] != "query"]
    later = next_day + timedelta(hours=1)
    view = scheduling.install_schedule(lab.cfg, "10:00", scheduler=fake, clock=lambda: later)
    assert view["state"] == "disabled" and view["at"] == "10:00"
    assert len(fake.specs) == 2 and fake.tasks[name].enabled is False
    assert fake.specs[-1].at == "10:00"
    assert fake.specs[-1].enabled is False
    assert not [
        call for call in fake.calls if call[0] in {"enable", "disable", "unexpected_enable"}
    ]
    monkeypatch.setattr(fake, "set_enabled", original_set_enabled)
    view = scheduling.set_task_enabled(lab.cfg, True, scheduler=fake, clock=lambda: later)
    assert view["state"] == "enabled"


def test_schedule_refuses_same_name_foreign_task(lab, capsys):
    lab.init()
    name, _ = scheduling.task_identity(lab.cfg)
    fake = FakeScheduler()
    fake.tasks[name] = scheduling.TaskInfo(description="someone else's task", enabled=True)
    before = dict(fake.tasks)
    for args in [
        ("install", "--at", "09:00", "--confirm"),
        ("disable", "--confirm"),
        ("enable", "--confirm"),
        ("remove", "--confirm"),
    ]:
        assert run_play(lab, "schedule", *args, scheduler=fake) == 1
    assert fake.tasks == before
    assert not [call for call in fake.calls if call[0] != "query"]
    assert run_play(lab, "schedule", "status", scheduler=fake) == 1
    assert json_output(capsys)["state"] == "foreign"


@pytest.mark.parametrize("kind", ["changed_action", "multiple_actions", "incomplete"])
def test_task_ownership_requires_exact_unique_observable_action(lab, capsys, kind):
    lab.init()
    fake = FakeScheduler()
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    scheduling.install_schedule(lab.cfg, "09:00", scheduler=fake, clock=lambda: stamp)
    name, _ = scheduling.task_identity(lab.cfg)
    good = fake.tasks[name]
    if kind == "changed_action":
        broken = replace(good, execute="C:/other/python.exe", arguments="evil")
    elif kind == "multiple_actions":
        broken = replace(good, actions=good.actions + good.actions)
    else:
        broken = replace(good, actions=(), triggers=())
    fake.tasks[name] = broken
    fake.calls.clear()
    assert scheduling.schedule_view(lab.root, lab.cfg, fake, stamp)["state"] == "mismatch"
    assert (
        scheduling.preview_schedule(lab.cfg, "09:00", scheduler=fake, clock=lambda: stamp)[
            "system"
        ]["state"]
        == "mismatch"
    )
    for args in [
        ("install", "--at", "09:00", "--confirm"),
        ("disable", "--confirm"),
        ("enable", "--confirm"),
        ("remove", "--confirm"),
    ]:
        assert run_play(lab, "schedule", *args, scheduler=fake, clock=lambda: stamp) == 1
    assert fake.tasks[name] == broken
    assert not [call for call in fake.calls if call[0] != "query"]


def test_outdated_launcher_is_reported_and_only_explicit_install_upgrades(lab, capsys):
    lab.init()
    fake = FakeScheduler()
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    scheduling.install_schedule(lab.cfg, "09:00", scheduler=fake, clock=lambda: stamp)
    name, _ = scheduling.task_identity(lab.cfg)
    current = fake.tasks[name]
    old_arguments = subprocess.list2cmdline(
        ["-m", "researchgraph", "schedule", "run", "--config", str(lab.cfg.resolve())]
        + ["--trigger", "unknown"]
    )
    old_action = replace(current.actions[0], arguments=old_arguments)
    fake.tasks[name] = replace(
        current,
        arguments=old_arguments,
        actions=(old_action,),
        enabled=False,
    )
    assert scheduling.schedule_view(lab.root, lab.cfg, fake, stamp)["state"] == "outdated"
    fake.calls.clear()
    assert (
        run_play(lab, "schedule", "enable", "--confirm", scheduler=fake, clock=lambda: stamp)
        == 1
    )
    assert fake.tasks[name].enabled is False
    assert not [call for call in fake.calls if call[0] != "query"]
    assert (
        scheduling.install_schedule(lab.cfg, "09:00", scheduler=fake, clock=lambda: stamp)[
            "state"
        ]
        == "disabled"
    )
    assert fake.tasks[name].enabled is False
    assert (
        fake.tasks[name].arguments
        == scheduling.build_task_spec(lab.cfg, "09:00", stamp).arguments
    )


@pytest.mark.parametrize("action", ["install", "enable", "disable", "remove"])
def test_second_verification_detects_replaced_task_before_write(lab, action):
    lab.init()
    fake = FakeScheduler()
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    scheduling.install_schedule(lab.cfg, "09:00", scheduler=fake, clock=lambda: stamp)
    name, _ = scheduling.task_identity(lab.cfg)
    good = fake.tasks[name]
    foreign = replace(good, description="replaced by another owner", enabled=False)
    fake.tasks[name] = good
    fake.calls.clear()
    fake.query_results = [good, foreign]
    try:
        if action == "install":
            scheduling.install_schedule(lab.cfg, "10:00", scheduler=fake, clock=lambda: stamp)
        elif action in {"enable", "disable"}:
            scheduling.set_task_enabled(
                lab.cfg, action == "enable", scheduler=fake, clock=lambda: stamp
            )
        else:
            scheduling.remove_schedule(lab.cfg, scheduler=fake, clock=lambda: stamp)
    except scheduling.SchedulerChanged:
        pass
    else:
        raise AssertionError("changed task was not detected")
    assert fake.tasks[name] == good
    assert not [call for call in fake.calls if call[0] != "query"]


def test_first_creation_second_check_detects_appearing_task(lab):
    lab.init()
    fake = FakeScheduler()
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    spec = scheduling.build_task_spec(lab.cfg, "09:00", stamp)
    appeared = scheduling.TaskInfo(
        description="another task",
        enabled=True,
        execute=spec.executable,
        arguments=spec.arguments,
        working_directory=spec.working_directory,
        start_boundary=spec.start_boundary,
        actions=(
            scheduling.TaskAction(spec.executable, spec.arguments, spec.working_directory),
        ),
        triggers=(scheduling.TaskTrigger("daily", spec.start_boundary, True, 1),),
        start_when_available=True,
        multiple_instances="IgnoreNew",
        run_level="Limited",
        logon_type="Interactive",
        current_user=True,
    )
    fake.query_results = [None, appeared]
    fake.calls.clear()
    with pytest.raises(scheduling.SchedulerChanged):
        scheduling.install_schedule(lab.cfg, "09:00", scheduler=fake, clock=lambda: stamp)
    assert not [call for call in fake.calls if call[0] != "query"]


def test_schedule_tasks_are_isolated_by_config(lab, capsys):
    first = lab
    first.init()
    second = Lab(lab.root.parent / "第二 项目")
    second.init()
    fake = FakeScheduler()
    assert (
        run_play(first, "schedule", "install", "--at", "09:00", "--confirm", scheduler=fake)
        == 0
    )
    capsys.readouterr()
    assert run_play(second, "schedule", "status", scheduler=fake) == 0
    assert json_output(capsys)["state"] == "not_installed"
    assert scheduling.task_identity(first.cfg)[0] != scheduling.task_identity(second.cfg)[0]
    assert (
        run_play(second, "schedule", "install", "--at", "10:00", "--confirm", scheduler=fake)
        == 0
    )
    capsys.readouterr()
    assert len(fake.tasks) == 2
    assert run_play(first, "schedule", "remove", "--confirm", scheduler=fake) == 0
    capsys.readouterr()
    assert run_play(second, "schedule", "status", scheduler=fake) == 0
    assert json_output(capsys)["state"] == "enabled"


def test_schedule_missing_or_invalid_config_never_uses_defaults(lab, capsys):
    fake = FakeScheduler()
    missing = lab.root / "missing.yaml"
    assert (
        main(
            ["schedule", "install", "--at", "09:00", "--confirm", "--config", str(missing)],
            scheduler=fake,
        )
        == 2
    )
    assert not missing.exists() and not fake.specs
    lab.root.mkdir(parents=True, exist_ok=True)
    lab.cfg.write_text("research: [", encoding="utf-8")
    assert (
        run_play(lab, "schedule", "install", "--at", "09:00", "--confirm", scheduler=fake) == 2
    )
    assert lab.cfg.read_text(encoding="utf-8") == "research: ["
    assert not fake.specs and not (lab.root / "data").exists()


def test_non_windows_and_query_failure_are_distinct(monkeypatch, lab, capsys):
    lab.init()
    monkeypatch.setattr(scheduling.sys, "platform", "linux")
    assert isinstance(scheduling.default_scheduler(), scheduling.UnsupportedTaskScheduler)
    with pytest.raises(scheduling.SchedulerUnavailable):
        scheduling.WindowsTaskScheduler()
    unsupported = scheduling.UnsupportedTaskScheduler()
    assert (
        main(
            ["schedule", "status", "--config", str(lab.cfg)],
            scheduler=unsupported,
            clock=lambda: lab.now,
        )
        == 1
    )
    assert json_output(capsys)["state"] == "unsupported"
    assert (
        main(
            ["schedule", "install", "--at", "09:00", "--confirm", "--config", str(lab.cfg)],
            scheduler=unsupported,
            clock=lambda: lab.now,
        )
        == 1
    )
    failing = FakeScheduler()
    failing.fail_query = True
    assert (
        main(
            ["schedule", "status", "--config", str(lab.cfg)],
            scheduler=failing,
            clock=lambda: lab.now,
        )
        == 1
    )
    assert json_output(capsys)["state"] == "query_failed"
    assert (
        main(
            ["schedule", "install", "--at", "09:00", "--confirm", "--config", str(lab.cfg)],
            scheduler=failing,
            clock=lambda: lab.now,
        )
        == 1
    )
    assert not failing.tasks


def test_local_time_can_cross_utc_date():
    zone = timezone(timedelta(hours=8))
    now = datetime(2026, 12, 21, 23, 30, tzinfo=zone)
    nxt = scheduling.next_local_occurrence(now, "00:30")
    assert nxt.isoformat() == "2026-12-22T00:30:00+08:00"
    assert nxt.astimezone(UTC).isoformat() == "2026-12-21T16:30:00+00:00"
    assert (
        scheduling.next_local_occurrence(datetime(2026, 12, 22, 9, 0, tzinfo=zone), "09:00")
        .date()
        .isoformat()
        == "2026-12-23"
    )


def test_schedule_daily_run_uses_utc_window_and_model_is_never_used(lab, capsys):
    lab.init(enabled=True)
    lab.now = datetime(2026, 12, 24, 16, 30, tzinfo=UTC)
    lab.pages = [feed(entry())]
    with lane(lab) as collector:
        code, record = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 0 and record["result"] == "success"
    assert record["recommended"] == 1 and record["attempts"] == 1
    assert lab.models == [] and len(lab.requests) == 1
    with lab.repo._connect() as db:
        runs = db.execute(
            "SELECT started_at,coverage,diagnostics_json FROM collection_runs ORDER BY rowid"
        ).fetchall()
    assert len(runs) == 1 and runs[0][0].startswith("2026-12-24")
    assert runs[0][1] == "complete"
    assert json.loads(runs[0][2])["collection_intent"] == "daily"
    assert Path(next((lab.root / "reports").glob("*/*"))).parent.name == "2026-12-24"


def test_scheduled_run_reuses_complete_batch_without_duplicate_request(lab):
    lab.init(enabled=True)
    lab.now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    lab.pages = [feed(entry())]
    with lane(lab) as collector:
        code, first = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 0 and first["result"] == "success" and len(lab.requests) == 1
    with lane(lab) as collector:
        code, second = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 0 and second["result"] == "reused"
    assert second["batch_id"] == first["batch_id"]
    assert len(lab.requests) == 1 and lab.models == []
    raw = json.loads(state_file(lab).read_text(encoding="utf-8"))
    assert raw["recent"][0]["attempt_log"][0]["trigger"] == "unknown"
    assert raw["recent"][0]["recommended"] == 1


def test_manual_collection_never_appears_as_a_scheduled_success(lab):
    lab.init()
    assert lab.call("run") == 0
    view = Studio(lab.cfg, scheduler=FakeScheduler()).state()["schedule"]
    assert view["last"] is None
    assert view["journal"] == "missing"


def test_known_zero_recommendations_is_zero_not_unknown(lab):
    lab.init()
    lab.now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    lab.pages = [feed()]
    with lane(lab) as collector:
        code, record = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 0 and record["result"] == "success"
    assert record["recommended"] == 0
    raw = json.loads(state_file(lab).read_text(encoding="utf-8"))
    assert raw["recent"][0]["recommended"] == 0


def test_transient_failures_retry_at_most_twice_on_one_lane(lab):
    lab.init()
    lab.now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    lab.pages = [503, 503, 503]
    with lane(lab) as collector:
        code, record = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 1 and record["result"] == "failed"
    assert record["attempts"] == 3 and record["error"] == "remote_unavailable"
    assert record["recommended"] is None
    assert len(lab.requests) == 3 and lab.elapsed > 0
    raw = json.loads(state_file(lab).read_text(encoding="utf-8"))
    log = raw["recent"][0]["attempt_log"]
    assert [item["trigger"] for item in log] == ["unknown", "retry", "retry"]
    assert [item["result"] for item in log] == ["failed", "failed", "failed"]


def test_retry_after_is_respected_and_second_attempt_can_succeed(lab):
    lab.init()
    lab.now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    responses = [
        httpx.Response(503, headers={"Retry-After": "7"}, text=SECRET),
        httpx.Response(200, content=feed(entry())),
    ]

    def atom(request):
        with lab.repo.transaction():
            lab.requests.append(request)
        return responses.pop(0)

    collector = ArxivCollector(
        transport=httpx.MockTransport(atom),
        clock=lambda: lab.now,
        monotonic=lambda: lab.elapsed,
        wait=lab.wait,
        jitter=lambda: 0,
    )
    with collector:
        code, record = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 0 and record["result"] == "success" and record["attempts"] == 2
    assert len(lab.requests) == 2 and lab.elapsed >= 7
    assert record["batch_id"]


def test_partial_transient_retry_recovers_without_erasing_original(lab):
    lab.init()
    lab.now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    lab.pages = [partial_feed(entry()), 503, feed(entry())]
    inner = lane(lab)

    class AdvanceAfterAttempt:
        def collect(self, plan):
            value = inner.collect(plan)
            lab.now += timedelta(seconds=30)
            return value

    with inner:
        code, record = scheduling.run_scheduled(
            lab.cfg, collector=AdvanceAfterAttempt(), clock=lambda: lab.now
        )
    assert code == 0 and record["result"] == "success" and record["attempts"] == 2
    assert record["recommended"] == 1 and len(lab.requests) == 3
    raw = json.loads(state_file(lab).read_text(encoding="utf-8"))
    log = raw["recent"][0]["attempt_log"]
    assert [item["result"] for item in log] == ["partial", "success"]
    assert len(list((lab.root / "reports").glob("*/*/report.json"))) == 2
    view = scheduling.schedule_view(lab.root, lab.cfg, FakeScheduler(), lab.now)
    assert any(item["result"] == "partial" for item in view["recent_failures"])
    from researchgraph.history import snapshot

    assert snapshot(lab.root, lab.now)["complete_days_14"] == 1


def test_permanent_error_is_not_retried(lab):
    lab.init()
    lab.pages = [400]
    with lane(lab) as collector:
        code, record = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 1 and record["attempts"] == 1 and len(lab.requests) == 1
    assert record["error"] not in {"rate_limited", "network", "remote_unavailable"}
    assert record["recommended"] is None


def test_report_integrity_conflict_is_not_retried(lab):
    lab.init()
    lab.now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    lab.pages = [feed(entry())]
    with lane(lab) as collector:
        code, first = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 0 and len(lab.requests) == 1
    report = next((lab.root / "reports").glob("*/*/report.md"))
    report.write_bytes(report.read_bytes() + b"tampered")
    with lane(lab) as collector:
        code, record = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 1 and record["result"] == "conflict"
    assert record["error"] == "report_integrity" and record["attempts"] == 1
    assert record["recommended"] is None
    assert len(lab.requests) == 1 and first["batch_id"] == record["batch_id"]


def test_unreadable_config_is_recorded_as_not_run(lab):
    lab.init()
    lab.cfg.write_text("research: [", encoding="utf-8")
    code, record = scheduling.run_scheduled(
        lab.cfg, collector=ExplodingScheduler(), clock=lambda: lab.now
    )
    assert code == 2 and record["result"] == "not_run" and record["attempts"] == 0
    assert record["recommended"] is None and record["batch_id"] is None
    raw = json.loads(state_file(lab).read_text(encoding="utf-8"))
    assert raw["recent"][0]["result"] == "not_run"
    view = scheduling.schedule_view(lab.root, lab.cfg, FakeScheduler(), lab.now)
    assert view["last"]["result"] == "not_run"
    assert view["recent_failures"][0]["result"] == "not_run"


def test_collection_lock_conflict_is_recorded_without_request(lab):
    lab.init()
    lab.repo.initialize()
    with reporting.guard(lab.root, collection=True), lane(lab) as collector:
        code, record = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 1 and record["result"] == "conflict"
    assert record["error"] == "collection_busy" and record["attempts"] == 1
    assert record["recommended"] is None and not lab.requests


def test_missed_days_run_once_at_current_time_only(lab):
    lab.init()
    lab.now = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
    lab.pages = [feed(entry())]
    with lane(lab) as collector:
        code, record = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 0 and len(lab.requests) == 1
    with lab.repo._connect() as db:
        rows = db.execute(
            "SELECT started_at,window_start,window_end FROM collection_runs"
        ).fetchall()
    assert len(rows) == 1 and rows[0][0].startswith("2026-12-24")
    assert rows[0][1].startswith("2026-12-17") and rows[0][2].startswith("2026-12-24")
    assert record["started_at"].startswith("2026-12-24")


def test_corrupt_journal_degrades_then_is_replaced(lab, capsys):
    lab.init()
    path = state_file(lab)
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    fake = FakeScheduler()
    view = scheduling.schedule_view(lab.root, lab.cfg, fake, lab.now)
    assert view["journal"] == "corrupt" and view["last"] is None
    assert path.read_text(encoding="utf-8") == "{not json"
    assert run_play(lab, "schedule", "status", scheduler=fake) == 0
    status = json_output(capsys)
    assert status["journal"] == "corrupt" and status["recent_failures"] == []
    lab.pages = [feed(entry())]
    with lane(lab) as collector:
        code, record = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 0 and record["result"] == "success"
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["schema"] == 1 and raw["recent"][0]["result"] == "success"


def test_journal_is_bounded_concurrent_and_marks_stale_runs(lab):
    root = lab.root
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    barrier = threading.Barrier(12)

    def start(_):
        barrier.wait()
        return scheduling.start_run(root, lab.cfg, "unknown", now)

    with ThreadPoolExecutor(max_workers=12) as pool:
        ids = list(pool.map(start, range(12)))
    path = scheduling.journal_path(root, lab.cfg)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert {item["id"] for item in raw["recent"]} == set(ids)
    view = scheduling._journal_view(root, lab.cfg, now + timedelta(hours=7))
    assert view["last"]["result"] == "interrupted"
    for _ in range(15):
        scheduling.start_run(root, lab.cfg, "unknown", now)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert len(raw["recent"]) == scheduling.RECORD_LIMIT


def test_journal_contains_no_secret_query_or_local_path(lab):
    lab.init()
    lab.pages = [503]
    with lane(lab) as collector:
        scheduling.run_scheduled(lab.cfg, collector=collector, clock=lambda: lab.now)
    raw = state_file(lab).read_text(encoding="utf-8")
    assert SECRET not in raw and str(lab.root) not in raw
    assert "search_query" not in raw and "config_json" not in raw
    assert "OPENAI_API_KEY" not in raw and "Traceback" not in raw
    record = json.loads(raw)["recent"][0]
    assert record["recommended"] is None
    assert record["error"] in scheduling.ERROR_CATEGORIES


def test_schedule_run_cli_parses_and_does_not_use_scheduler(lab, capsys):
    lab.init()
    lab.now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    lab.pages = [feed(entry())]
    fake = ExplodingScheduler()
    with lane(lab) as collector:
        code = run_play(
            lab,
            "schedule",
            "run",
            "--trigger",
            "unknown",
            scheduler=fake,
            collector=collector,
            clock=lambda: lab.now,
        )
    assert code == 0
    record = json_output(capsys)
    assert record["result"] == "success" and record["recommended"] == 1
    assert len(lab.requests) == 1


def test_studio_shows_schedule_without_private_paths_and_demo_is_private(lab, capsys):
    lab.init()
    stamp = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    fake = FakeScheduler()
    scheduling.install_schedule(lab.cfg, "09:00", scheduler=fake, clock=lambda: stamp)
    scheduling.record_not_run(lab.root, lab.cfg, "unknown", stamp, "configuration")
    state = Studio(lab.cfg, scheduler=fake).state()
    schedule = state["schedule"]
    assert schedule["state"] == "enabled" and schedule["at"] == "09:00"
    assert schedule["next_run"] == fake.specs[0].next_local
    assert schedule["last"]["result"] == "not_run"
    assert schedule["last"]["recommended"] is None
    assert schedule["recent_failures"][0]["result"] == "not_run"
    assert str(lab.root) not in json.dumps(schedule, ensure_ascii=False)
    assert fake.specs[0].name not in json.dumps(schedule, ensure_ascii=False)
    unknown = Studio(lab.cfg).state()["schedule"]
    assert unknown["state"] == "unknown"
    demo = Studio(lab.cfg, demo=True, scheduler=ExplodingScheduler()).state()
    assert "schedule" not in demo
    page, _, _ = build_dashboard(lab.root)
    payload = json.loads(
        page.read_text(encoding="utf-8").split('id="payload">')[1].split("</script>")[0]
    )
    assert "schedule" not in payload
    rendered = page.read_text(encoding="utf-8")
    assert str(lab.root) not in rendered and fake.specs[0].name not in rendered


@pytest.fixture
def windows_adapter(monkeypatch, tmp_path):
    # The adapter checks the executable path before calling the injected runner.
    root = tmp_path / "Windows"
    executable = root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    executable.parent.mkdir(parents=True)
    executable.touch()
    monkeypatch.setenv("SYSTEMROOT", str(root))
    monkeypatch.setattr(scheduling.sys, "platform", "win32")
    scripts = []

    def runner(args, **kwargs):
        assert Path(args[0]) == executable
        script = base64.b64decode(args[-1]).decode("utf-16-le")
        scripts.append(script)
        output = b'{"found":false}' if "ConvertTo-Json -Compress" in script else b'{"ok":true}'
        return subprocess.CompletedProcess(args, 0, output, b"")

    return scheduling.WindowsTaskScheduler(runner), scripts


def test_windows_adapter_builds_native_current_user_limited_task(lab, windows_adapter):
    lab.init()
    adapter, scripts = windows_adapter
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    adapter.install(scheduling.build_task_spec(lab.cfg, "09:00", stamp))
    install_script = next(script for script in scripts if "Register-ScheduledTask" in script)
    assert "WindowsIdentity]::GetCurrent" in install_script
    assert "-LogonType Interactive -RunLevel Limited" in install_script
    assert "StartWhenAvailable" in install_script
    assert "MultipleInstances IgnoreNew" in install_script
    assert "New-ScheduledTaskTrigger -Daily" in install_script
    assert "$trigger.StartBoundary=$when.ToString('yyyy-MM-ddTHH:mm:ss'" in install_script
    assert "New-TimeSpan -Minutes 240" in install_script
    assert "Register-ScheduledTask" in install_script
    assert "-Force" not in install_script
    assert "-Depth 8" in scripts[0]
    assert "Test-RgCurrentUser" in scripts[0] and "NTAccount" in scripts[0]


def test_powershell_identity_resolution_matches_sid_not_name_suffix():
    executable = shutil.which("powershell.exe") or shutil.which("powershell")
    if sys.platform != "win32" or not executable:
        pytest.skip("Windows PowerShell is required to execute the identity resolver logic")
    script = (
        scheduling._PS_IDENTITY_FUNCTION
        + r"""
$current='S-1-5-21-111-222-333-1001'
$other='S-1-5-21-111-222-333-1002'
$map=@{
'alice'=$current
'HOST\alice'=$current
'OTHER\alice'=$other
'bob'=$other
'ghost'=$null
}
$resolve={
param([string]$name)
if($map.ContainsKey($name)){
$value=$map[$name]
if($null -eq $value){throw 'unresolved'}
return $value
}
throw 'unresolved'
}
$results=[ordered]@{
direct=(Test-RgCurrentUser -Candidate $current -CurrentSid $current -ResolveSid $resolve)
short=(Test-RgCurrentUser -Candidate 'alice' -CurrentSid $current -ResolveSid $resolve)
qualified=(Test-RgCurrentUser -Candidate 'HOST\alice' -CurrentSid $current -ResolveSid $resolve)
other_qualified=(Test-RgCurrentUser -Candidate 'OTHER\alice' `
-CurrentSid $current -ResolveSid $resolve)
other_sid=(Test-RgCurrentUser -Candidate $other -CurrentSid $current -ResolveSid $resolve)
unresolved=(Test-RgCurrentUser -Candidate 'ghost' -CurrentSid $current -ResolveSid $resolve)
empty=(Test-RgCurrentUser -Candidate '' -CurrentSid $current -ResolveSid $resolve)
blank=(Test-RgCurrentUser -Candidate '   ' -CurrentSid $current -ResolveSid $resolve)
}
$results | ConvertTo-Json -Compress
"""
    )
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    completed = subprocess.run(
        [
            executable,
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-EncodedCommand",
            encoded,
        ],
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")
    result = json.loads(completed.stdout.decode("utf-8-sig"))
    assert result == {
        "direct": True,
        "short": True,
        "qualified": True,
        "other_qualified": False,
        "other_sid": False,
        "unresolved": False,
        "empty": False,
        "blank": False,
    }


def test_missing_or_noncurrent_identity_is_untrusted(lab):
    lab.init()
    fake = FakeScheduler()
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    scheduling.install_schedule(lab.cfg, "09:00", scheduler=fake, clock=lambda: stamp)
    name, _ = scheduling.task_identity(lab.cfg)
    good = fake.tasks[name]
    for bad in (
        replace(good, current_user=False),
        replace(good, current_user=None),
        replace(good, run_level="Highest"),
        replace(good, logon_type="Password"),
    ):
        fake.tasks[name] = bad
        assert scheduling.schedule_view(lab.root, lab.cfg, fake, stamp)["state"] == "mismatch"


def test_overlapping_conflict_keeps_active_invocation_and_returns_own_record(lab):
    lab.init()
    lab.now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    lab.pages = [feed(entry())]
    entered, release = threading.Event(), threading.Event()
    inner = lane(lab)
    result = {}

    class BlockingCollector:
        def collect(self, plan):
            entered.set()
            assert release.wait(15)
            return inner.collect(plan)

    def first():
        try:
            result["a"] = scheduling.run_scheduled(
                lab.cfg, collector=BlockingCollector(), clock=lambda: lab.now
            )
        except BaseException as exc:
            result["error"] = exc

    thread = threading.Thread(target=first)
    thread.start()
    try:
        assert entered.wait(15)
        before = json.loads(state_file(lab).read_text(encoding="utf-8"))
        (first_id,) = [item["id"] for item in before["recent"] if item["result"] == "running"]
        code_b, second = scheduling.run_scheduled(
            lab.cfg, collector=object(), clock=lambda: lab.now
        )
        assert code_b == 1 and second["result"] == "conflict"
        assert second["id"] != first_id and second["recommended"] is None
        during = json.loads(state_file(lab).read_text(encoding="utf-8"))
        by_id = {item["id"]: item for item in during["recent"]}
        assert by_id[first_id]["result"] == "running"
        assert by_id[second["id"]]["result"] == "conflict"
        assert all(item["result"] != "interrupted" for item in during["recent"])
        view = scheduling.schedule_view(lab.root, lab.cfg, FakeScheduler(), lab.now)
        assert view["last"]["id"] == first_id and view["last"]["result"] == "running"
    finally:
        release.set()
        thread.join(30)
        inner.close()
    assert "error" not in result
    code_a, record_a = result["a"]
    assert code_a == 0 and record_a["result"] == "success"
    assert record_a["id"] == first_id and record_a["attempts"] == 1
    assert record_a["batch_id"] and record_a["recommended"] == 1
    assert len(lab.requests) == 1
    final = json.loads(state_file(lab).read_text(encoding="utf-8"))
    by_id = {item["id"]: item for item in final["recent"]}
    assert by_id[first_id]["result"] == "success"
    assert by_id[second["id"]]["result"] == "conflict"


def test_same_directory_configs_have_private_isolated_journals(lab, capsys):
    lab.init()
    other = lab.cfg.with_name("B.yaml")
    other.write_bytes(lab.cfg.read_bytes())
    fake = FakeScheduler()
    legacy_path = lab.root / "data" / "schedule-state.json"
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime(2026, 12, 21, 12, 0, tzinfo=UTC).isoformat()
    legacy_record = {
        "id": str(uuid.uuid4()),
        "started_at": stamp,
        "finished_at": stamp,
        "trigger": "unknown",
        "result": "success",
        "attempts": 1,
        "batch_id": None,
        "recommended": 1,
        "error": None,
        "attempt_log": [],
    }
    legacy_path.write_text(
        json.dumps({"schema": 1, "recent": [legacy_record]}), encoding="utf-8"
    )
    assert scheduling.schedule_view(lab.root, other, fake, lab.now)["last"] is None
    assert scheduling.schedule_view(lab.root, lab.cfg, fake, lab.now)["last"] is None
    lab.now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    lab.pages = [feed(entry())]
    with lane(lab) as collector:
        code, record = scheduling.run_scheduled(
            lab.cfg, collector=collector, clock=lambda: lab.now
        )
    assert code == 0 and record["result"] == "success"
    assert (
        scheduling.schedule_view(lab.root, lab.cfg, fake, lab.now)["last"]["id"] == record["id"]
    )
    view_b = scheduling.schedule_view(lab.root, other, fake, lab.now)
    assert (
        view_b["last"] is None
        and view_b["journal"] == "missing"
        and view_b["recent_failures"] == []
    )
    assert (
        main(
            ["schedule", "status", "--config", str(other)],
            scheduler=fake,
            clock=lambda: lab.now,
        )
        == 0
    )
    cli_b = json_output(capsys)
    assert cli_b["last"] is None and cli_b["journal"] == "missing"
    studio_b = Studio(other, scheduler=fake).state()["schedule"]
    studio_a = Studio(lab.cfg, scheduler=fake).state()["schedule"]
    assert studio_b["last"] is None and studio_a["last"]["id"] == record["id"]
    assert scheduling.journal_path(lab.root, lab.cfg) != scheduling.journal_path(
        lab.root, other
    )
    raw = scheduling.journal_path(lab.root, lab.cfg).read_text(encoding="utf-8")
    assert "researchgraph.yaml" not in raw and str(lab.root) not in raw
    assert "B.yaml" not in raw
    # Alternate spellings of the same path share one normalized identity.
    sub = lab.root / "sub"
    sub.mkdir()
    alias = sub / ".." / "researchgraph.yaml"
    assert scheduling.journal_path(lab.root, alias) == scheduling.journal_path(
        lab.root, lab.cfg
    )
    assert scheduling.task_identity(alias) == scheduling.task_identity(lab.cfg)
    # A corrupted file affects only the config that owns it.
    scheduling.journal_path(lab.root, lab.cfg).write_text("{broken", encoding="utf-8")
    assert scheduling.schedule_view(lab.root, lab.cfg, fake, lab.now)["journal"] == "corrupt"
    still_b = scheduling.schedule_view(lab.root, other, fake, lab.now)
    assert still_b["journal"] == "missing" and still_b["last"] is None


def test_journals_are_isolated_under_concurrent_configs(lab):
    lab.init()
    other = lab.cfg.with_name("B.yaml")
    other.write_bytes(lab.cfg.read_bytes())
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    barrier = threading.Barrier(12)

    def start(index):
        barrier.wait()
        config = lab.cfg if index % 2 == 0 else other
        return config, scheduling.start_run(lab.root, config, "unknown", now)

    with ThreadPoolExecutor(max_workers=12) as pool:
        entries = list(pool.map(start, range(12)))
    for config in (lab.cfg, other):
        expected = {ident for cfg, ident in entries if cfg == config}
        raw = json.loads(scheduling.journal_path(lab.root, config).read_text(encoding="utf-8"))
        assert {item["id"] for item in raw["recent"]} == expected


def test_windows_adapter_registers_disabled_without_a_second_write(lab, windows_adapter):
    lab.init()
    adapter, scripts = windows_adapter
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    spec = replace(scheduling.build_task_spec(lab.cfg, "09:00", stamp), enabled=False)
    adapter.install(spec)
    install_script = next(script for script in scripts if "Register-ScheduledTask" in script)
    assert "-Disable" in install_script
    assert "Disable-ScheduledTask" not in install_script
    assert "Enable-ScheduledTask" not in install_script
    assert len([script for script in scripts if "Register-ScheduledTask" in script]) == 1


def test_third_query_appearing_task_is_not_force_overwritten(monkeypatch, lab):
    lab.init()
    monkeypatch.setattr(scheduling.sys, "platform", "win32")
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    spec = scheduling.build_task_spec(lab.cfg, "13:00", stamp)
    appeared = scheduling.TaskInfo(
        description=spec.description,
        enabled=True,
        execute=spec.executable,
        arguments=spec.arguments,
        working_directory=spec.working_directory,
        start_boundary=spec.start_boundary,
        actions=(
            scheduling.TaskAction(spec.executable, spec.arguments, spec.working_directory),
        ),
        triggers=(
            scheduling.TaskTrigger("MSFT_TaskDailyTrigger", spec.start_boundary, True, 1),
        ),
        start_when_available=True,
        multiple_instances="IgnoreNew",
        run_level="Limited",
        logon_type="InteractiveToken",
        current_user=True,
    )
    writes = []

    def forbidden(script):
        writes.append(script)
        raise AssertionError("a registration script must not be generated")

    adapter = scheduling.WindowsTaskScheduler(lambda *args, **kwargs: None)
    answers = iter([None, None, appeared])
    adapter.query = lambda name: next(answers)
    adapter._run = forbidden
    with pytest.raises(scheduling.SchedulerChanged):
        scheduling.install_schedule(lab.cfg, "09:00", scheduler=adapter, clock=lambda: stamp)
    assert writes == []
    assert next(answers, "empty") == "empty"


@pytest.mark.parametrize(
    "mode", ["ignored", "replaced", "wrong_time", "opposite", "query_fail", "write_raises"]
)
def test_install_postcondition_mismatch_is_not_success(lab, capsys, mode):
    lab.init()
    fake = FakeScheduler()
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    original_install = fake.install
    original_query = fake.query
    state = {"post": False}

    def install(spec):
        if mode == "ignored":
            return
        original_install(spec)
        info = fake.tasks[spec.name]
        if mode == "replaced":
            fake.tasks[spec.name] = replace(info, description="someone else's task")
        elif mode == "wrong_time":
            other = scheduling.build_task_spec(lab.cfg, "10:00", stamp).start_boundary
            trigger = replace(info.triggers[0], start_boundary=other)
            fake.tasks[spec.name] = replace(info, start_boundary=other, triggers=(trigger,))
        elif mode == "opposite":
            fake.tasks[spec.name] = replace(info, enabled=not info.enabled)
        state["post"] = True
        if mode == "write_raises":
            raise scheduling.SchedulerQueryError

    fake.install = install
    if mode == "query_fail":

        def query(name):
            if state["post"]:
                raise scheduling.SchedulerQueryError
            return original_query(name)

        fake.query = query
    assert (
        run_play(
            lab,
            "schedule",
            "install",
            "--at",
            "09:00",
            "--confirm",
            scheduler=fake,
            clock=lambda: stamp,
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "could not be confirmed" in captured.err + captured.out
    assert not [call for call in fake.calls if call[0] in {"enable", "disable"}]


@pytest.mark.parametrize("action", ["enable", "disable"])
@pytest.mark.parametrize("mode", ["ignored", "replaced", "opposite", "query_fail"])
def test_enable_disable_postcondition_mismatch_is_not_success(lab, capsys, action, mode):
    lab.init()
    fake = FakeScheduler()
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    scheduling.install_schedule(lab.cfg, "09:00", scheduler=fake, clock=lambda: stamp)
    if action == "enable":
        scheduling.set_task_enabled(lab.cfg, False, scheduler=fake, clock=lambda: stamp)
    name, _ = scheduling.task_identity(lab.cfg)
    original_set = fake.set_enabled
    original_query = fake.query
    state = {"post": False}

    def set_enabled(task_name, enabled):
        if mode == "ignored":
            fake.calls.append(("ignored_enable", task_name))
            return
        original_set(task_name, enabled)
        info = fake.tasks[task_name]
        if mode == "replaced":
            fake.tasks[task_name] = replace(info, description="someone else's task")
        elif mode == "opposite":
            fake.tasks[task_name] = replace(info, enabled=not enabled)
        state["post"] = True

    fake.set_enabled = set_enabled
    if mode == "query_fail":

        def query(task_name):
            if state["post"]:
                raise scheduling.SchedulerQueryError
            return original_query(task_name)

        fake.query = query
    assert (
        run_play(
            lab,
            "schedule",
            action,
            "--confirm",
            scheduler=fake,
            clock=lambda: stamp,
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "could not be confirmed" in captured.err + captured.out


@pytest.mark.parametrize("mode", ["ignored", "query_fail"])
def test_remove_postcondition_mismatch_is_not_success(lab, capsys, mode):
    lab.init()
    fake = FakeScheduler()
    stamp = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)
    scheduling.install_schedule(lab.cfg, "09:00", scheduler=fake, clock=lambda: stamp)
    original_remove = fake.remove
    original_query = fake.query
    state = {"post": False}

    def remove(name):
        if mode == "ignored":
            fake.calls.append(("ignored_remove", name))
            return
        original_remove(name)
        state["post"] = True

    fake.remove = remove
    if mode == "query_fail":

        def query(name):
            if state["post"]:
                raise scheduling.SchedulerQueryError
            return original_query(name)

        fake.query = query
    assert (
        run_play(lab, "schedule", "remove", "--confirm", scheduler=fake, clock=lambda: stamp)
        == 1
    )
    captured = capsys.readouterr()
    assert "could not be confirmed" in captured.err + captured.out


def test_clock_from_boundary_converts_only_complete_whole_minute_instants():
    plus8 = timezone(timedelta(hours=8))
    plus2 = timezone(timedelta(hours=2))
    minus5 = timezone(timedelta(hours=-5))
    assert scheduling._clock_from_boundary("2026-12-22T01:00:00Z", plus8) == "09:00"
    assert scheduling._clock_from_boundary("2026-12-22T03:00:00+02:00", plus8) == "09:00"
    assert scheduling._clock_from_boundary("2026-12-22T01:00:00+08:00", plus2) == "19:00"
    assert scheduling._clock_from_boundary("2026-12-21T20:00:00-05:00", plus8) == "09:00"
    assert scheduling._clock_from_boundary("2026-12-22T09:00:00", minus5) == "09:00"
    assert scheduling._clock_from_boundary("2026-12-22T16:15:00Z", plus8) == "00:15"
    assert scheduling._clock_from_boundary("2026-12-22T01:00:00.0000000Z", plus8) == "09:00"
    assert scheduling._clock_from_boundary("2026-12-22T09:00:00.000000+08:00", plus8) == "09:00"
    for value in (
        "invalidT09:00:00",
        "2026-02-30T09:00:00",
        "2026-02-29T09:00:00",
        "2026-12-22T09:00:30",
        "2026-12-22T09:00:00.0000001",
        "2026-12-22T09:00:00+24:00",
        "2026-12-22T09:00:00+08:60",
        "2026-12-22T09:00:00+8:00",
        "2026-12-22T09:00:00+0800",
        "2026-12-22T09:00",
        "2026-12-22",
        "2026-12-22 09:00:00",
        "2026-12-22T09:00:00z",
        None,
    ):
        assert scheduling._clock_from_boundary(value, plus8) is None


def test_boundary_matching_uses_converted_local_clock_and_rejects_bad_values(lab):
    lab.init()
    plus8 = timezone(timedelta(hours=8))
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    spec = scheduling.build_task_spec(lab.cfg, "09:00", now, local_timezone=plus8)
    scheduler = WindowsBoundaryScheduler(plus8)
    scheduler.install(spec)
    name, _ = scheduling.task_identity(lab.cfg)
    info = scheduler.tasks[name]
    assert info.start_boundary == "2026-12-22T01:00:00Z"
    assert scheduling.task_definition_matches(info, spec, plus8)
    wrong = scheduling.build_task_spec(lab.cfg, "01:00", now, local_timezone=plus8)
    assert not scheduling.task_definition_matches(info, wrong, plus8)
    assert (
        scheduling.schedule_view(lab.root, lab.cfg, scheduler, now, local_timezone=plus8)["at"]
        == "09:00"
    )
    for boundary, expected in (
        ("2026-12-22T01:00:00Z", True),
        ("2026-12-22T09:00:00+08:00", True),
        ("2026-12-21T20:00:00-05:00", True),
        ("2026-12-22T09:00:00", True),
        ("2026-12-22T01:00:00.0000000Z", True),
        ("2026-12-22T09:00:00.000+08:00", True),
        ("2026-12-22T02:00:00+08:00", False),
        ("2026-12-22T01:00:00", False),
        ("invalidT09:00:00", False),
        ("2026-02-30T01:00:00Z", False),
        ("2026-12-22T01:00:30Z", False),
        ("2026-12-22T01:00:00+24:00", False),
    ):
        trigger = replace(info.triggers[0], start_boundary=boundary)
        variant = replace(info, start_boundary=boundary, triggers=(trigger,))
        assert scheduling.task_definition_matches(variant, spec, plus8) is expected, boundary
    assert info.start_boundary == "2026-12-22T01:00:00Z"
    assert info.triggers[0].start_boundary == "2026-12-22T01:00:00Z"


@pytest.mark.parametrize(
    ("now", "target", "first_utc", "changed", "changed_utc"),
    [
        (
            datetime(2026, 12, 21, 12, 0, tzinfo=UTC),
            "09:00",
            "2026-12-22T01:00:00Z",
            "01:00",
            "2026-12-21T17:00:00Z",
        ),
        (
            datetime(2026, 12, 22, 12, 0, tzinfo=UTC),
            "00:15",
            "2026-12-22T16:15:00Z",
            "00:30",
            "2026-12-22T16:30:00Z",
        ),
    ],
)
def test_cli_install_accepts_windows_utc_boundaries_as_local_daily_time(
    lab, capsys, now, target, first_utc, changed, changed_utc
):
    lab.init()
    plus8 = timezone(timedelta(hours=8))
    scheduler = WindowsBoundaryScheduler(plus8)
    name, _ = scheduling.task_identity(lab.cfg)
    common = {
        "scheduler": scheduler,
        "clock": lambda: now,
        "local_timezone": plus8,
    }
    assert run_play(lab, "schedule", "install", "--at", target, "--confirm", **common) == 0
    first = json_output(capsys)
    assert first["state"] == "enabled" and first["at"] == target
    assert scheduler.tasks[name].start_boundary == first_utc
    assert scheduler.specs[-1].start_boundary.endswith(target + ":00")
    assert len(scheduler.specs) == 1
    assert run_play(lab, "schedule", "status", **common) == 0
    status = json_output(capsys)
    assert status["state"] == "enabled" and status["at"] == target
    assert (
        Studio(lab.cfg, scheduler=scheduler, local_timezone=plus8).state()["schedule"]["at"]
        == target
    )
    assert run_play(lab, "schedule", "install", "--at", target, "--confirm", **common) == 0
    repeat = json_output(capsys)
    assert repeat["at"] == target and len(scheduler.specs) == 1
    assert (
        run_play(
            lab,
            "schedule",
            "install",
            "--at",
            changed,
            "--confirm",
            **common,
        )
        == 0
    )
    updated = json_output(capsys)
    assert updated["at"] == changed and len(scheduler.specs) == 2
    assert scheduler.tasks[name].start_boundary == changed_utc
    assert run_play(lab, "schedule", "status", **common) == 0
    after = json_output(capsys)
    assert after["at"] == changed and after["state"] == "enabled"


def test_zoned_disabled_time_change_stays_disabled_without_second_write(lab, capsys):
    lab.init()
    plus8 = timezone(timedelta(hours=8))
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    scheduler = WindowsBoundaryScheduler(plus8)
    name, _ = scheduling.task_identity(lab.cfg)
    common = {
        "scheduler": scheduler,
        "clock": lambda: now,
        "local_timezone": plus8,
    }
    assert run_play(lab, "schedule", "install", "--at", "09:00", "--confirm", **common) == 0
    json_output(capsys)
    assert run_play(lab, "schedule", "disable", "--confirm", **common) == 0
    disabled = json_output(capsys)
    assert disabled["state"] == "disabled" and disabled["at"] == "09:00"
    assert scheduler.tasks[name].enabled is False
    scheduler.calls.clear()
    assert run_play(lab, "schedule", "install", "--at", "01:00", "--confirm", **common) == 0
    updated = json_output(capsys)
    assert updated["state"] == "disabled" and updated["at"] == "01:00"
    assert len(scheduler.specs) == 2 and scheduler.tasks[name].enabled is False
    assert scheduler.tasks[name].start_boundary == "2026-12-21T17:00:00Z"
    assert not [call for call in scheduler.calls if call[0] in {"enable", "disable"}]


def test_zoned_truly_wrong_postcondition_still_exits_one(lab, capsys):
    lab.init()
    plus8 = timezone(timedelta(hours=8))
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)

    class WrongBoundaryScheduler(WindowsBoundaryScheduler):
        def install(self, spec):
            super().install(spec)
            info = self.tasks[spec.name]
            boundary = (
                datetime.fromisoformat(info.start_boundary.replace("Z", "+00:00"))
                + timedelta(hours=1)
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            trigger = replace(info.triggers[0], start_boundary=boundary)
            self.tasks[spec.name] = replace(info, start_boundary=boundary, triggers=(trigger,))

    scheduler = WrongBoundaryScheduler(plus8)
    assert (
        run_play(
            lab,
            "schedule",
            "install",
            "--at",
            "09:00",
            "--confirm",
            scheduler=scheduler,
            clock=lambda: now,
            local_timezone=plus8,
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "could not be confirmed" in captured.err + captured.out
    assert len(scheduler.specs) == 1
