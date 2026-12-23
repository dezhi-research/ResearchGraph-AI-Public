"""Optional Windows daily scheduling and a bounded, privacy-safe run journal.

The collection itself stays in :mod:`researchgraph.history`; this module only
describes a local task, checks its ownership and records safe outcomes.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Protocol

from .collectors import ArxivCollector
from .config import load_settings
from .history import CollectionInputError, ReportIntegrityError, collect
from .reporting import GuardBusy
from .storage import SQLiteRepository

MAX_ATTEMPTS = 3
RECORD_LIMIT = 20
FAILURE_LIMIT = 5
STALE_RUN = timedelta(hours=6)
MAX_STATE_BYTES = 1_000_000
_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.Lock] = {}

INTENTS = ("rolling", "daily", "backfill", "custom")
TRIGGERS = {"unknown", "scheduled", "missed", "manual", "retry"}
RESULTS = {
    "running",
    "success",
    "reused",
    "partial",
    "conflict",
    "failed",
    "not_run",
    "interrupted",
}
ERROR_CATEGORIES = {
    "rate_limited",
    "network",
    "remote_unavailable",
    "collection_incomplete",
    "truncated",
    "source_data",
    "collection_busy",
    "report_integrity",
    "configuration",
    "local_io",
    "internal",
    "interrupted",
}
TRANSIENT_CODES = {
    "http_429",
    "http_500",
    "http_502",
    "http_503",
    "http_504",
    "timeout",
    "transport",
}


def utc_now() -> datetime:
    return datetime.now(UTC)


class SchedulerError(Exception):
    """A fixed error code; platform diagnostics are deliberately discarded."""


class SchedulerUnavailable(SchedulerError):
    """This platform or PowerShell installation cannot provide Task Scheduler."""


class SchedulerQueryError(SchedulerError):
    """The task query or update failed without a safe user-facing reason."""


class SchedulerConflict(SchedulerError):
    """A same-name task does not belong to this project and configuration."""


class SchedulerChanged(SchedulerError):
    """The task definition changed between verification reads; no write was made."""


class SchedulerOutdated(SchedulerError):
    """A verified older launcher must be upgraded explicitly before enabling."""


class SchedulerUnverified(SchedulerError):
    """A write returned but the resulting task could not be confirmed safely."""


@dataclass(frozen=True)
class TaskAction:
    execute: str
    arguments: str
    working_directory: str | None = None


@dataclass(frozen=True)
class TaskTrigger:
    kind: str
    start_boundary: str
    enabled: bool = True
    days_interval: int | None = None


@dataclass(frozen=True)
class TaskInfo:
    """Owned fields read from the Windows task; never sent to the browser."""

    description: str
    enabled: bool
    execute: str = ""
    arguments: str = ""
    working_directory: str | None = None
    start_boundary: str | None = None
    next_run: str | None = None
    actions: tuple[TaskAction, ...] = ()
    triggers: tuple[TaskTrigger, ...] = ()
    start_when_available: bool | None = None
    multiple_instances: str | None = None
    run_level: str | None = None
    logon_type: str | None = None
    current_user: bool | None = None


@dataclass(frozen=True)
class TaskSpec:
    """Everything needed to register the single daily task for one config."""

    name: str
    marker: str
    description: str
    config: Path
    project: Path
    executable: str
    arguments: str
    argv: tuple[str, ...]
    working_directory: str
    at: str
    start_boundary: str
    next_local: str
    next_utc: str
    start_when_available: bool = True
    multiple_instances: str = "IgnoreNew"
    execution_limit_minutes: int = 240
    enabled: bool = True


class TaskScheduler(Protocol):
    def query(self, name: str) -> TaskInfo | None: ...

    def install(self, spec: TaskSpec) -> None: ...

    def set_enabled(self, name: str, enabled: bool) -> None: ...

    def remove(self, name: str) -> None: ...


def _canonical_path(path: Path) -> Path:
    path = path.expanduser()
    try:
        return path.resolve(strict=True)
    except OSError:
        return Path(os.path.abspath(path))


def _normal(path: Path) -> str:
    return os.path.normcase(str(_canonical_path(path)))


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def task_identity(config: Path, project: Path | None = None) -> tuple[str, str]:
    """Return an opaque task name and ownership marker for one config path."""
    config = _canonical_path(config)
    project = _canonical_path(project or config.parent)
    config_key = _digest(_normal(config))
    project_key = _digest(_normal(project))
    name = "ResearchGraphAI-" + _digest(f"{project_key}:{config_key}")[:24]
    marker = f"ResearchGraphAI-schedule-v1:{project_key}:{config_key}"
    return name, marker


def config_identity(config: Path) -> str:
    """An opaque, stable identifier for one normalized configuration path."""
    return _digest(_normal(config))[:32]


def journal_path(root: Path, config: Path) -> Path:
    return root / "data" / f"schedule-state-{config_identity(config)}.json"


def _clock_at(clock: Callable[[], datetime]) -> datetime:
    now = clock()
    if now.tzinfo is None:
        raise ValueError("Clock must be timezone-aware")
    return now.astimezone(UTC)


def parse_clock(value: str) -> tuple[int, int]:
    """Accept exactly one zero-padded 24-hour HH:MM value."""
    if (
        not isinstance(value, str)
        or len(value) != 5
        or not value.isascii()
        or value[2] != ":"
        or not value[:2].isdigit()
        or not value[3:].isdigit()
    ):
        raise ValueError("Expected HH:MM")
    hour, minute = int(value[:2]), int(value[3:])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("Invalid clock time")
    return hour, minute


def next_local_occurrence(now_local: datetime, at: str) -> datetime:
    """Return the next local occurrence, never the current instant."""
    hour, minute = parse_clock(at)
    if now_local.tzinfo is None:
        raise ValueError("Local time must be timezone-aware")
    candidate = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now_local:
        candidate += timedelta(days=1)
    return candidate


def build_task_spec(
    config: Path,
    at: str,
    now: datetime,
    *,
    executable: Path | None = None,
    project: Path | None = None,
    local_timezone: tzinfo | None = None,
) -> TaskSpec:
    """Describe the exact next daily invocation without touching Task Scheduler."""
    parse_clock(at)
    if now.tzinfo is None:
        raise ValueError("Now must be timezone-aware")
    config = config.expanduser().resolve()
    project = (project or config.parent).expanduser().resolve()
    python = Path(executable or sys.executable).expanduser()
    if not python.is_absolute():
        python = python.absolute()
    name, marker = task_identity(config, project)
    now_local = now.astimezone(local_timezone)
    next_local = next_local_occurrence(now_local, at)
    argv = [
        "-I",
        "-m",
        "researchgraph.cli",
        "schedule",
        "run",
        "--config",
        str(config),
        "--trigger",
        "unknown",
    ]
    arguments = subprocess.list2cmdline(argv)
    description = f"{marker} | ResearchGraph AI daily local collector"
    return TaskSpec(
        name=name,
        marker=marker,
        description=description,
        config=config,
        project=project,
        executable=str(python),
        arguments=arguments,
        argv=tuple(argv),
        working_directory=str(project),
        at=at,
        start_boundary=next_local.strftime("%Y-%m-%dT%H:%M:%S"),
        next_local=next_local.isoformat(timespec="seconds"),
        next_utc=next_local.astimezone(UTC).isoformat(timespec="seconds"),
    )


_BOUNDARY = re.compile(
    r"(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})T"
    r"(?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})"
    r"(?:\.(?P<fraction>\d{1,9}))?"
    r"(?P<zone>Z|[+-]\d{2}:\d{2})?"
)


def _parse_boundary(value: object) -> datetime | None:
    """Parse a complete Windows ISO timestamp, including optional zero fractions."""
    if not isinstance(value, str):
        return None
    match = _BOUNDARY.fullmatch(value)
    if match is None:
        return None
    fraction = match.group("fraction")
    if fraction is not None and fraction.strip("0"):
        return None
    if match.group("second") != "00":
        return None
    try:
        parsed = datetime(
            int(match.group("year")),
            int(match.group("month")),
            int(match.group("day")),
            int(match.group("hour")),
            int(match.group("minute")),
        )
    except ValueError:
        return None
    zone = match.group("zone")
    if zone is None:
        return parsed
    if zone == "Z":
        return parsed.replace(tzinfo=UTC)
    hours, minutes = int(zone[1:3]), int(zone[4:6])
    if hours > 23 or minutes > 59:
        return None
    offset = timedelta(hours=hours, minutes=minutes)
    if zone[0] == "-":
        offset = -offset
    try:
        return parsed.replace(tzinfo=timezone(offset))
    except ValueError:
        return None


def _clock_from_boundary(value: str | None, local_timezone: tzinfo | None = None) -> str | None:
    parsed = _parse_boundary(value)
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        return f"{parsed.hour:02d}:{parsed.minute:02d}"
    try:
        local = parsed.astimezone(local_timezone)
    except (OSError, OverflowError, TypeError, ValueError):
        return None
    return f"{local.hour:02d}:{local.minute:02d}"


def _same_path(left: str | None, right: str | None) -> bool:
    if not left or not right:
        return False
    return os.path.normcase(os.path.normpath(left)) == os.path.normcase(os.path.normpath(right))


def _legacy_arguments(spec: TaskSpec) -> set[str]:
    """Launchers produced by earlier Stage 12.5 drafts; recognisable for safe upgrade."""
    base = ["-m", "researchgraph", "schedule", "run", "--config", str(spec.config)]
    variants = [
        base,
        [*base, "--trigger", "unknown"],
        ["-I", *base],
        ["-I", *base, "--trigger", "unknown"],
    ]
    return {subprocess.list2cmdline(argv) for argv in variants}


def task_assessment(info: TaskInfo | None, spec: TaskSpec) -> str:
    """Classify an observed task using its full structure, not its name/marker alone."""
    if info is None:
        return "not_installed"
    if (
        not isinstance(info.description, str)
        or not isinstance(info.actions, tuple)
        or not isinstance(info.triggers, tuple)
    ):
        return "mismatch"
    if info.description.split("|", 1)[0].strip() != spec.marker:
        return "foreign"
    if (
        info.current_user is not True
        or str(info.run_level or "").lower() != "limited"
        or str(info.logon_type or "").lower() not in {"interactive", "interactivetoken"}
        or len(info.actions) != 1
        or len(info.triggers) != 1
        or not isinstance(info.actions[0], TaskAction)
        or not isinstance(info.triggers[0], TaskTrigger)
    ):
        return "mismatch"
    action, trigger = info.actions[0], info.triggers[0]
    if (
        info.execute != action.execute
        or info.arguments != action.arguments
        or info.working_directory != action.working_directory
        or info.start_boundary != trigger.start_boundary
    ):
        return "mismatch"
    kind = str(trigger.kind or "").lower()
    if (
        ("daily" not in kind)
        or trigger.enabled is not True
        or type(trigger.days_interval) is not int
        or trigger.days_interval != 1
        or _clock_from_boundary(trigger.start_boundary) is None
        or not _same_path(action.execute, spec.executable)
        or not _same_path(action.working_directory, spec.working_directory)
    ):
        return "mismatch"
    if action.arguments == spec.arguments:
        return "owned"
    if action.arguments in _legacy_arguments(spec):
        return "outdated"
    return "mismatch"


def task_definition_matches(
    info: TaskInfo, spec: TaskSpec, local_timezone: tzinfo | None = None
) -> bool:
    if task_assessment(info, spec) != "owned":
        return False
    action, trigger = info.actions[0], info.triggers[0]
    return (
        info.description == spec.description
        and _same_path(action.execute, spec.executable)
        and action.arguments == spec.arguments
        and _same_path(action.working_directory, spec.working_directory)
        and _clock_from_boundary(trigger.start_boundary, local_timezone) == spec.at
        and info.start_when_available is True
        and (info.multiple_instances or "").lower() == "ignorenew"
    )


def _stable_task(info: TaskInfo) -> tuple:
    """Fields that must not change between a read-only check and a task write."""
    return (
        info.description,
        info.enabled,
        info.execute,
        info.arguments,
        info.working_directory,
        info.start_boundary,
        info.actions,
        info.triggers,
        info.start_when_available,
        info.multiple_instances,
        info.run_level,
        info.logon_type,
        info.current_user,
    )


def _safe_record(raw: object, now: datetime) -> dict | None:
    if not isinstance(raw, dict):
        return None
    try:
        record_id = str(uuid.UUID(str(raw["id"])))
    except (KeyError, TypeError, ValueError):
        return None
    started = raw.get("started_at")
    finished = raw.get("finished_at")
    if not isinstance(started, str):
        return None
    try:
        started_at = datetime.fromisoformat(started)
        if started_at.tzinfo is None:
            return None
    except (ValueError, OverflowError):
        return None
    finished_at = None
    if finished is not None:
        try:
            parsed_finished = datetime.fromisoformat(finished)
            if parsed_finished.tzinfo is None:
                return None
            finished_at = parsed_finished.astimezone(UTC).isoformat()
        except (TypeError, ValueError, OverflowError):
            return None
    trigger = raw.get("trigger", "unknown")
    result = raw.get("result")
    error = raw.get("error")
    attempts = raw.get("attempts", 0)
    if (
        trigger not in TRIGGERS
        or result not in RESULTS
        or (error is not None and error not in ERROR_CATEGORIES)
        or type(attempts) is not int
        or not 0 <= attempts <= MAX_ATTEMPTS
    ):
        return None
    batch = raw.get("batch_id")
    if batch is not None:
        try:
            batch = str(uuid.UUID(str(batch)))
        except (TypeError, ValueError):
            return None
    recommended = raw.get("recommended")
    if recommended is not None and (
        type(recommended) is not int or not 0 <= recommended <= 10_000_000
    ):
        return None
    if result == "running" and now - started_at.astimezone(UTC) > STALE_RUN:
        result, error, finished_at = "interrupted", "interrupted", None
    return {
        "id": record_id,
        "started_at": started_at.astimezone(UTC).isoformat(),
        "finished_at": finished_at,
        "trigger": trigger,
        "result": result,
        "attempts": attempts,
        "batch_id": batch,
        "recommended": recommended,
        "error": error,
    }


def _attempts(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    clean = []
    for item in raw[:MAX_ATTEMPTS]:
        if not isinstance(item, dict):
            continue
        attempt = item.get("attempt")
        trigger = item.get("trigger")
        result = item.get("result")
        error = item.get("error")
        started = item.get("started_at")
        if (
            type(attempt) is not int
            or not 1 <= attempt <= MAX_ATTEMPTS
            or trigger not in TRIGGERS
            or result not in RESULTS
            or (error is not None and error not in ERROR_CATEGORIES)
            or not isinstance(started, str)
        ):
            continue
        try:
            if datetime.fromisoformat(started).tzinfo is None:
                continue
        except (ValueError, OverflowError):
            continue
        clean.append(
            {
                "attempt": attempt,
                "trigger": trigger,
                "result": result,
                "started_at": started,
                "finished_at": item.get("finished_at"),
                "batch_id": item.get("batch_id"),
                "recommended": item.get("recommended"),
                "error": error,
            }
        )
    return clean


def _read_journal(root: Path, config: Path, now: datetime) -> tuple[list[dict], str]:
    path = journal_path(root, config)
    try:
        size = path.stat().st_size
        raw = path.read_bytes() if size <= MAX_STATE_BYTES else b""
    except FileNotFoundError:
        return [], "missing"
    except OSError:
        return [], "corrupt"
    try:
        document = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return [], "corrupt"
    if (
        not isinstance(document, dict)
        or document.get("schema") != 1
        or not isinstance(document.get("recent"), list)
    ):
        return [], "corrupt"
    records = []
    for entry in document["recent"][:RECORD_LIMIT]:
        safe = _safe_record(entry, now)
        if safe is not None:
            records.append((safe, _attempts(entry.get("attempt_log"))))
    if len(records) != min(len(document["recent"]), RECORD_LIMIT):
        return [], "corrupt"
    return records, "ok"


def _journal_view(root: Path, config: Path, now: datetime) -> dict:
    records, status = _read_journal(root, config, now)
    if status != "ok":
        return {"last": None, "recent_failures": [], "journal": status}
    active = [record for record, _ in records if record["result"] == "running"]
    if active:
        last = max(active, key=lambda record: record["started_at"])
    elif records:
        last = max(
            (record for record, _ in records),
            key=lambda record: record["finished_at"] or record["started_at"],
        )
    else:
        last = None
    failures: list[dict] = []
    seen: set[tuple] = set()

    def add(at: str, result: str, error: str | None, attempt: int | None) -> None:
        key = (at, result, error, attempt)
        if key not in seen:
            seen.add(key)
            failures.append({"at": at, "result": result, "error": error, "attempt": attempt})

    for record, log in records:
        for attempt in reversed(log):
            if attempt["result"] in {"failed", "partial", "conflict", "interrupted", "not_run"}:
                add(
                    attempt["started_at"],
                    attempt["result"],
                    attempt["error"],
                    attempt["attempt"],
                )
        if not log and record["result"] in {
            "failed",
            "partial",
            "conflict",
            "interrupted",
            "not_run",
        }:
            add(
                record["started_at"],
                record["result"],
                record["error"],
                record["attempts"] or None,
            )
        elif record["result"] == "interrupted" and not any(
            attempt["result"] == "interrupted" for attempt in log
        ):
            add(record["started_at"], "interrupted", "interrupted", record["attempts"] or None)
    failures.sort(key=lambda item: item["at"], reverse=True)
    return {"last": last, "recent_failures": failures[:FAILURE_LIMIT], "journal": status}


def _schedule_view_base(root: Path, config: Path, now: datetime) -> dict:
    now = now.astimezone(UTC)
    return {
        "supported": None,
        "state": "unknown",
        "at": None,
        "next_run": None,
        "next_known": False,
        **_journal_view(root, config, now),
    }


def _apply_task_view(
    view: dict,
    info: TaskInfo | None,
    spec: TaskSpec,
    local_timezone: tzinfo | None = None,
) -> dict:
    view["supported"] = True
    assessment = task_assessment(info, spec)
    if assessment == "not_installed":
        view["state"] = "not_installed"
        return view
    if assessment == "foreign":
        view["state"] = "foreign"
        return view
    if assessment in {"mismatch", "outdated"}:
        view["state"] = assessment
        if assessment == "outdated":
            view["at"] = _clock_from_boundary(info.start_boundary, local_timezone)
        return view
    view["state"] = "enabled" if info.enabled else "disabled"
    view["at"] = _clock_from_boundary(info.start_boundary, local_timezone)
    if info.enabled:
        view["next_run"] = info.next_run
        view["next_known"] = isinstance(info.next_run, str) and bool(info.next_run)
    return view


def _task_view(
    root: Path,
    config: Path,
    info: TaskInfo | None,
    spec: TaskSpec,
    now: datetime,
    local_timezone: tzinfo | None = None,
) -> dict:
    return _apply_task_view(_schedule_view_base(root, config, now), info, spec, local_timezone)


def schedule_view(
    root: Path,
    config: Path,
    scheduler: TaskScheduler | None,
    now: datetime,
    *,
    local_timezone: tzinfo | None = None,
) -> dict:
    """Safe, read-only status for CLI output and the local Studio panel."""
    view = _schedule_view_base(root, config, now)
    if scheduler is None:
        return view
    name, _ = task_identity(config)
    try:
        info = scheduler.query(name)
    except SchedulerUnavailable:
        view.update(supported=False, state="unsupported")
        return view
    except Exception:
        view.update(supported=True, state="query_failed")
        return view
    return _apply_task_view(
        view,
        info,
        build_task_spec(config, "00:00", now, local_timezone=local_timezone),
        local_timezone,
    )


def _fresh_state() -> dict:
    return {"schema": 1, "recent": []}


def _load_for_write(path: Path) -> dict:
    try:
        document = json.loads(path.read_bytes())
    except (OSError, TypeError, ValueError, RecursionError):
        return _fresh_state()
    if (
        isinstance(document, dict)
        and document.get("schema") == 1
        and isinstance(document.get("recent"), list)
        and all(_safe_record(item, utc_now()) is not None for item in document["recent"])
    ):
        return document
    return _fresh_state()


def _save_atomic(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            delete=False,
            dir=path.parent,
            prefix=".schedule-",
            suffix=".tmp",
        ) as handle:
            temporary = Path(handle.name)
            json.dump(document, handle, ensure_ascii=False, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


@contextmanager
def _journal_lock(root: Path, config: Path) -> Iterator[None]:
    path = journal_path(root, config).with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    key = os.path.normcase(os.path.abspath(path))
    with _LOCKS_GUARD:
        thread_lock = _THREAD_LOCKS.setdefault(key, threading.Lock())
    with thread_lock, path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX)
            yield
        finally:
            # Closing the file releases the advisory lock on both platforms.
            try:
                lock.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock, fcntl.LOCK_UN)
            except OSError:
                pass


def _mutate_journal(root: Path, config: Path, change: Callable[[dict], None]) -> dict:
    path = journal_path(root, config)
    with _journal_lock(root, config):
        document = _load_for_write(path)
        change(document)
        document["schema"] = 1
        document["recent"] = document["recent"][:RECORD_LIMIT]
        _save_atomic(path, document)
        return document


def start_run(root: Path, config: Path, trigger: str, now: datetime) -> str:
    """Open a bounded invocation record without touching another active invocation."""
    if trigger not in TRIGGERS or trigger == "retry":
        trigger = "unknown"
    invocation = str(uuid.uuid4())
    stamp = now.astimezone(UTC).isoformat()

    def change(document: dict) -> None:
        document["recent"].insert(
            0,
            {
                "id": invocation,
                "started_at": stamp,
                "finished_at": None,
                "trigger": trigger,
                "result": "running",
                "attempts": 0,
                "batch_id": None,
                "recommended": None,
                "error": None,
                "attempt_log": [],
            },
        )

    _mutate_journal(root, config, change)
    return invocation


def record_not_run(root: Path, config: Path, trigger: str, now: datetime, error: str) -> str:
    """Record a launch that could not load trusted configuration."""
    if error not in ERROR_CATEGORIES:
        error = "configuration"
    invocation = start_run(root, config, trigger, now)
    stamp = now.astimezone(UTC).isoformat()

    def change(document: dict) -> None:
        for record in document["recent"]:
            if isinstance(record, dict) and record.get("id") == invocation:
                record.update(result="not_run", error=error, finished_at=stamp)

    _mutate_journal(root, config, change)
    return invocation


def start_attempt(
    root: Path, config: Path, invocation: str, trigger: str, now: datetime
) -> int:
    stamp = now.astimezone(UTC).isoformat()
    number: int | None = None

    def change(document: dict) -> None:
        nonlocal number
        for record in document["recent"]:
            if not isinstance(record, dict) or record.get("id") != invocation:
                continue
            log = record.setdefault("attempt_log", [])
            if not isinstance(log, list) or len(log) >= MAX_ATTEMPTS:
                return
            number = len(log) + 1
            entry = {
                "attempt": number,
                "trigger": trigger if number == 1 else "retry",
                "result": "running",
                "started_at": stamp,
                "finished_at": None,
                "batch_id": None,
                "recommended": None,
                "error": None,
            }
            log.append(entry)
            record.update(
                result="running",
                attempts=number,
                error=None,
                finished_at=None,
                batch_id=None,
                recommended=None,
            )
            return

    _mutate_journal(root, config, change)
    if number is None:
        raise SchedulerError("journal_unavailable")
    return number


def finish_attempt(
    root: Path,
    config: Path,
    invocation: str,
    outcome: Mapping[str, object],
    now: datetime,
) -> None:
    stamp = now.astimezone(UTC).isoformat()
    result = str(outcome.get("result", "failed"))
    if result not in RESULTS or result == "running":
        result = "failed"
    error = outcome.get("error")
    if error not in ERROR_CATEGORIES:
        error = None if error is None else "internal"
    batch = outcome.get("batch_id")
    recommended = outcome.get("recommended")

    def change(document: dict) -> None:
        for record in document["recent"]:
            if not isinstance(record, dict) or record.get("id") != invocation:
                continue
            log = record.get("attempt_log", [])
            current = log[-1] if isinstance(log, list) and log else None
            if isinstance(current, dict) and current.get("result") == "running":
                current.update(
                    result=result,
                    finished_at=stamp,
                    batch_id=batch,
                    recommended=recommended,
                    error=error,
                )
            record.update(
                result=result,
                error=error,
                finished_at=stamp,
                batch_id=batch,
                recommended=recommended,
            )
            return

    _mutate_journal(root, config, change)


def _record_for_invocation(
    root: Path, config: Path, invocation: str, now: datetime
) -> dict | None:
    records, status = _read_journal(root, config, now)
    if status != "ok":
        return None
    for record, _ in records:
        if record["id"] == invocation:
            return record
    return None


def _error_decision(error: object) -> tuple[str, bool]:
    """Map only known static collector codes to a safe category and retry decision."""
    if not isinstance(error, list):
        return "collection_incomplete", False
    codes = [item for item in error if isinstance(item, str)]
    if not codes or len(codes) != len(error):
        return "collection_incomplete", False
    if all(code in TRANSIENT_CODES for code in codes):
        if "http_429" in codes:
            return "rate_limited", True
        if any(code in {"timeout", "transport"} for code in codes):
            return "network", True
        return "remote_unavailable", True
    if "http_429" in codes or "retry_after_exceeds_budget" in codes:
        return "rate_limited", False
    if any(code in {"timeout", "transport"} for code in codes):
        return "network", False
    if any(code.startswith("http_5") for code in codes):
        return "remote_unavailable", False
    return "collection_incomplete", False


def _ps_text(value: str) -> str:
    encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
    return f"[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}'))"


def _ps_task_guard(current: TaskInfo) -> str:
    """Refuse a write unless the task still has the exact observed primary action."""
    action = current.actions[0]
    trigger = current.triggers[0]
    description = _ps_text(current.description)
    executable = _ps_text(action.execute)
    arguments = _ps_text(action.arguments)
    working = _ps_text(action.working_directory or "")
    run_level = _ps_text((current.run_level or "").lower())
    logon_type = _ps_text((current.logon_type or "").lower())
    instances = _ps_text((current.multiple_instances or "").lower())
    expected_enabled = "$true" if current.enabled else "$false"
    expected_start = "$true" if current.start_when_available is True else "$false"
    expected_trigger_enabled = "$true" if trigger.enabled else "$false"
    trigger_kind = _ps_text(trigger.kind)
    trigger_start = _ps_text(trigger.start_boundary)
    trigger_days = trigger.days_interval if type(trigger.days_interval) is int else -1
    return (
        "$guard=@(Get-ScheduledTask | Where-Object "
        "{($_.TaskName -eq $taskName) -and ($_.TaskPath -eq '\\')});"
        "if($guard.Count -ne 1){exit 4};"
        "$guardTask=$guard[0];$guardActions=@($guardTask.Actions);"
        "$guardTriggers=@($guardTask.Triggers);"
        f"if([string]$guardTask.Description -ne {description}){{exit 4}};"
        f"if($guardActions.Count -ne 1 "
        f"-or [string]$guardActions[0].Execute -ne {executable} "
        f"-or [string]$guardActions[0].Arguments -ne {arguments} "
        f"-or [string]$guardActions[0].WorkingDirectory -ne {working}){{exit 4}};"
        f"if($guardTriggers.Count -ne 1 "
        f"-or [string]$guardTriggers[0].CimClass.CimClassName -ne {trigger_kind} "
        f"-or [bool]$guardTriggers[0].Enabled -ne {expected_trigger_enabled} "
        f"-or [int]$guardTriggers[0].DaysInterval -ne {trigger_days} "
        f"-or [string]$guardTriggers[0].StartBoundary -ne {trigger_start}){{exit 4}};"
        f"if(([string]$guardTask.Principal.RunLevel).ToLowerInvariant() -ne "
        f"{run_level}){{exit 4}};"
        f"if(([string]$guardTask.Principal.LogonType).ToLowerInvariant() -ne "
        f"{logon_type}){{exit 4}};"
        "if(-not (Test-RgCurrentUser -Candidate ([string]$guardTask.Principal.UserId) "
        "-CurrentSid ([string]$currentSid) -ResolveSid $resolveSid)){exit 4};"
        f"if([bool]($guardTask.State -ne 'Disabled') -ne {expected_enabled}){{exit 4}};"
        f"if([bool]$guardTask.Settings.StartWhenAvailable -ne {expected_start}){{exit 4}};"
        f"if(([string]$guardTask.Settings.MultipleInstances).ToLowerInvariant() -ne "
        f"{instances}){{exit 4}};"
    )


_PS_PREAMBLE = (
    "$ErrorActionPreference='Stop'; "
    "[Console]::OutputEncoding=New-Object System.Text.UTF8Encoding($false); "
    "$ProgressPreference='SilentlyContinue';\n"
    "$currentSid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value;\n"
    "$resolveSid={ param([string]$name) "
    "$account=[System.Security.Principal.NTAccount]::new($name); "
    "$account.Translate([System.Security.Principal.SecurityIdentifier]).Value };\n"
)

_PS_IDENTITY_FUNCTION = r"""
function Test-RgCurrentUser {
    param([string]$Candidate,[string]$CurrentSid,[scriptblock]$ResolveSid)
    if([string]::IsNullOrWhiteSpace($Candidate) -or
       [string]::IsNullOrWhiteSpace($CurrentSid)){ return $false }
    $Candidate=$Candidate.Trim(); $CurrentSid=$CurrentSid.Trim();
    if($Candidate -match '^[Ss]-\d+(?:-\d+)+$'){
        return [string]::Equals($Candidate,$CurrentSid,[StringComparison]::OrdinalIgnoreCase)
    }
    try {
        $resolved=[string](& $ResolveSid $Candidate);
        if([string]::IsNullOrWhiteSpace($resolved)){ return $false }
        $resolved=$resolved.Trim();
        return [string]::Equals($resolved,$CurrentSid,[StringComparison]::OrdinalIgnoreCase)
    } catch { return $false }
}
"""


class UnsupportedTaskScheduler:
    def query(self, name: str) -> TaskInfo | None:
        raise SchedulerUnavailable

    def install(self, spec: TaskSpec) -> None:
        raise SchedulerUnavailable

    def set_enabled(self, name: str, enabled: bool) -> None:
        raise SchedulerUnavailable

    def remove(self, name: str) -> None:
        raise SchedulerUnavailable


class WindowsTaskScheduler:
    """Small adapter over Windows' built-in ScheduledTasks PowerShell cmdlets."""

    def __init__(self, runner: Callable[..., subprocess.CompletedProcess] = subprocess.run):
        if sys.platform != "win32":
            raise SchedulerUnavailable
        self.runner = runner

    def _run(self, script: str) -> dict:
        root = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
        executable = root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if not executable.is_file():
            raise SchedulerUnavailable
        encoded = base64.b64encode(
            (_PS_PREAMBLE + _PS_IDENTITY_FUNCTION + "\n" + script).encode("utf-16-le")
        ).decode("ascii")
        try:
            completed = self.runner(
                [
                    str(executable),
                    "-NoLogo",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-EncodedCommand",
                    encoded,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            raise SchedulerUnavailable from None
        if completed.returncode == 4:
            raise SchedulerChanged
        if completed.returncode != 0:
            raise SchedulerQueryError
        try:
            result = json.loads(completed.stdout.decode("utf-8-sig"))
        except (UnicodeError, ValueError, TypeError, RecursionError):
            raise SchedulerQueryError from None
        if not isinstance(result, dict):
            raise SchedulerQueryError
        return result

    def query(self, name: str) -> TaskInfo | None:
        literal = _ps_text(name)
        script = f"""
$name={literal};
$tasks=@(Get-ScheduledTask | Where-Object {{$_.TaskName -eq $name -and $_.TaskPath -eq '\\'}});
        if($tasks.Count -eq 0){{ '{{"found":false}}'; exit 0 }}
$task=$tasks[0];
$info=Get-ScheduledTaskInfo -TaskName $name -TaskPath '\\';
$action=@($task.Actions)[0];
$trigger=@($task.Triggers)[0];
$actions=@($task.Actions | ForEach-Object {{
[ordered]@{{
execute=[string]$_.Execute;
arguments=[string]$_.Arguments;
working_directory=[string]$_.WorkingDirectory
}}
}});
$triggers=@($task.Triggers | ForEach-Object {{
$days=$null;
if($_.DaysInterval){{$days=[int]$_.DaysInterval}};
[ordered]@{{
kind=[string]$_.CimClass.CimClassName;
start_boundary=[string]$_.StartBoundary;
enabled=[bool]$_.Enabled;
days_interval=$days
}}
}});
$principal=$task.Principal;
$next=$null;
if($info.NextRunTime -and $info.NextRunTime.Year -gt 2000){{
$next=$info.NextRunTime.ToString('o')
}};
$out=[ordered]@{{
found=$true;
enabled=([string]$task.State -ne 'Disabled');
description=[string]$task.Description;
execute=[string]$action.Execute;
arguments=[string]$action.Arguments;
working_directory=[string]$action.WorkingDirectory;
start_boundary=[string]$trigger.StartBoundary;
next_run=$next;
actions=$actions;
triggers=$triggers;
start_when_available=$task.Settings.StartWhenAvailable;
multiple_instances=[string]$task.Settings.MultipleInstances;
run_level=[string]$principal.RunLevel;
logon_type=[string]$principal.LogonType;
current_user=(Test-RgCurrentUser -Candidate ([string]$principal.UserId) `
-CurrentSid ([string]$currentSid) -ResolveSid $resolveSid)
}};
$out|ConvertTo-Json -Compress -Depth 8
"""
        result = self._run(script)
        if result.get("found") is False:
            return None
        if result.get("found") is not True:
            raise SchedulerQueryError
        try:
            raw_actions = result.get("actions") or []
            raw_triggers = result.get("triggers") or []
            if isinstance(raw_actions, dict):
                raw_actions = [raw_actions]
            if isinstance(raw_triggers, dict):
                raw_triggers = [raw_triggers]
            if (
                not isinstance(raw_actions, list)
                or any(not isinstance(item, dict) for item in raw_actions)
                or not isinstance(raw_triggers, list)
                or any(not isinstance(item, dict) for item in raw_triggers)
            ):
                raise SchedulerQueryError
            actions = tuple(
                TaskAction(
                    execute=str(item.get("execute") or ""),
                    arguments=str(item.get("arguments") or ""),
                    working_directory=(
                        str(item["working_directory"])
                        if item.get("working_directory")
                        else None
                    ),
                )
                for item in raw_actions
                if isinstance(item, dict)
            )
            triggers = tuple(
                TaskTrigger(
                    kind=str(item.get("kind") or ""),
                    start_boundary=str(item.get("start_boundary") or ""),
                    enabled=bool(item.get("enabled")),
                    days_interval=(
                        int(item["days_interval"])
                        if type(item.get("days_interval")) is int
                        else None
                    ),
                )
                for item in raw_triggers
                if isinstance(item, dict)
            )
            return TaskInfo(
                description=str(result.get("description") or ""),
                enabled=bool(result["enabled"]),
                execute=str(result.get("execute") or ""),
                arguments=str(result.get("arguments") or ""),
                working_directory=(
                    str(result["working_directory"])
                    if result.get("working_directory")
                    else None
                ),
                start_boundary=str(result.get("start_boundary") or "") or None,
                next_run=str(result["next_run"]) if result.get("next_run") else None,
                actions=actions,
                triggers=triggers,
                start_when_available=(
                    result["start_when_available"]
                    if type(result.get("start_when_available")) is bool
                    else None
                ),
                multiple_instances=(
                    str(result["multiple_instances"])
                    if result.get("multiple_instances")
                    else None
                ),
                run_level=str(result.get("run_level") or "") or None,
                logon_type=str(result.get("logon_type") or "") or None,
                current_user=result["current_user"]
                if type(result.get("current_user")) is bool
                else None,
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            raise SchedulerQueryError from None

    def install(self, spec: TaskSpec, *, expected: TaskInfo | None = None) -> None:
        current = self.query(spec.name)
        if expected is None and current is not None:
            raise SchedulerChanged
        if expected is not None and (
            current is None or _stable_task(current) != _stable_task(expected)
        ):
            raise SchedulerChanged
        assessment = task_assessment(current, spec)
        if assessment in {"foreign", "mismatch"}:
            raise SchedulerConflict
        force = current is not None
        name, description = _ps_text(spec.name), _ps_text(spec.description)
        executable, arguments = _ps_text(spec.executable), _ps_text(spec.arguments)
        project, boundary, at = (
            _ps_text(spec.working_directory),
            _ps_text(spec.start_boundary),
            spec.execution_limit_minutes,
        )
        disable = " -Disable" if not spec.enabled else ""
        if force:
            registration = """Register-ScheduledTask -TaskName $taskName -TaskPath '\\' `
-Action $action -Trigger $trigger -Settings $settings -Principal $principal `
-Description $description -Force | Out-Null"""
        else:
            registration = """$existing=@(Get-ScheduledTask | Where-Object {
$_.TaskName -eq $taskName -and $_.TaskPath -eq '\\'
});
if($existing.Count -ne 0){exit 4};
Register-ScheduledTask -TaskName $taskName -TaskPath '\\' `
-Action $action -Trigger $trigger -Settings $settings -Principal $principal `
-Description $description | Out-Null"""
        guard = _ps_task_guard(current) if force and current is not None else ""
        script = f"""
$taskName={name};
$description={description};
$execute={executable};
$arguments={arguments};
$project={project};
$when=[datetime]::ParseExact({boundary},'yyyy-MM-ddTHH:mm:ss',[Globalization.CultureInfo]::InvariantCulture);
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value;
$action=New-ScheduledTaskAction -Execute $execute -Argument $arguments `
-WorkingDirectory $project;
$trigger=New-ScheduledTaskTrigger -Daily -At $when;
$trigger.StartBoundary=$when.ToString('yyyy-MM-ddTHH:mm:ss',[Globalization.CultureInfo]::InvariantCulture);
$settings=New-ScheduledTaskSettingsSet -StartWhenAvailable `
-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
-MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes {at}){disable};
$principal=New-ScheduledTaskPrincipal -UserId $sid -LogonType Interactive -RunLevel Limited;
{guard}
{registration};
'{{"ok":true}}'
"""
        result = self._run(script)
        if result.get("ok") is not True:
            raise SchedulerQueryError

    def set_enabled(
        self, name: str, enabled: bool, *, expected: TaskInfo | None = None
    ) -> None:
        current = self.query(name)
        if current is None:
            raise SchedulerConflict
        if not current.actions:
            raise SchedulerConflict
        if expected is not None and _stable_task(current) != _stable_task(expected):
            raise SchedulerChanged
        if current.enabled == enabled:
            return
        action = "Enable-ScheduledTask" if enabled else "Disable-ScheduledTask"
        guard = _ps_task_guard(current)
        script = f"""
$taskName={_ps_text(name)};
{guard}
$task=$guardTask;
{action} -InputObject $task | Out-Null;
'{{"ok":true}}'
"""
        result = self._run(script)
        if result.get("ok") is not True:
            raise SchedulerQueryError

    def remove(self, name: str, *, expected: TaskInfo | None = None) -> None:
        current = self.query(name)
        if current is None:
            raise SchedulerConflict
        if not current.actions:
            raise SchedulerConflict
        if expected is not None and _stable_task(current) != _stable_task(expected):
            raise SchedulerChanged
        guard = _ps_task_guard(current)
        script = f"""
$taskName={_ps_text(name)};
{guard}
Unregister-ScheduledTask -InputObject $guardTask -Confirm:$false | Out-Null;
'{{"ok":true}}'
"""
        result = self._run(script)
        if result.get("ok") is not True:
            raise SchedulerQueryError


def default_scheduler() -> TaskScheduler:
    if sys.platform != "win32":
        return UnsupportedTaskScheduler()
    return WindowsTaskScheduler()


def preview_schedule(
    config: Path,
    at: str,
    *,
    scheduler: TaskScheduler | None,
    clock: Callable[[], datetime] = utc_now,
    local_timezone: tzinfo | None = None,
) -> dict:
    """Read-only description of the next local trigger and what arXiv would receive."""
    from .collectors.query import QueryPlan

    config = config.expanduser().resolve()
    now = _clock_at(clock)
    settings = load_settings(config)
    plan = QueryPlan.build(settings, now)
    spec = build_task_spec(config, at, now, local_timezone=local_timezone)
    return {
        "action": "dry-run",
        "config": str(config),
        "at": at,
        "next_local": spec.next_local,
        "next_utc": spec.next_utc,
        "local_timezone": datetime.fromisoformat(spec.next_local).tzname(),
        "model_enabled": False,
        "yaml_llm_enabled": settings.llm.enabled,
        "search_terms": list(plan.terms),
        "categories": list(plan.categories),
        "topics": [topic.name for topic in settings.research.topics],
        "lookback_days": settings.research.lookback_days,
        "max_results": settings.research.max_results,
        "system": schedule_view(
            config.parent, config, scheduler, now, local_timezone=local_timezone
        ),
    }


def status_schedule(
    config: Path,
    *,
    scheduler: TaskScheduler,
    clock: Callable[[], datetime] = utc_now,
    local_timezone: tzinfo | None = None,
) -> dict:
    now = _clock_at(clock)
    return schedule_view(
        config.parent.resolve(),
        config,
        scheduler,
        now,
        local_timezone=local_timezone,
    )


def _confirm_same_task(
    scheduler: TaskScheduler, name: str, first: TaskInfo | None
) -> TaskInfo | None:
    second = scheduler.query(name)
    if (first is None) != (second is None):
        raise SchedulerChanged
    if first is not None and second is not None and _stable_task(first) != _stable_task(second):
        raise SchedulerChanged
    return second


def _install_confirmed(
    scheduler: TaskScheduler, spec: TaskSpec, expected: TaskInfo | None
) -> None:
    if isinstance(scheduler, WindowsTaskScheduler):
        scheduler.install(spec, expected=expected)
    else:
        scheduler.install(spec)


def _set_enabled_confirmed(
    scheduler: TaskScheduler, name: str, enabled: bool, expected: TaskInfo
) -> None:
    if isinstance(scheduler, WindowsTaskScheduler):
        scheduler.set_enabled(name, enabled, expected=expected)
    else:
        scheduler.set_enabled(name, enabled)


def _remove_confirmed(scheduler: TaskScheduler, name: str, expected: TaskInfo) -> None:
    if isinstance(scheduler, WindowsTaskScheduler):
        scheduler.remove(name, expected=expected)
    else:
        scheduler.remove(name)


def _write_or_unverified(action: Callable[[], None]) -> None:
    try:
        action()
    except (SchedulerConflict, SchedulerChanged, SchedulerOutdated):
        raise
    except Exception:
        raise SchedulerUnverified from None


def _read_after_write(scheduler: TaskScheduler, name: str) -> TaskInfo | None:
    try:
        return scheduler.query(name)
    except Exception:
        raise SchedulerUnverified from None


def install_schedule(
    config: Path,
    at: str,
    *,
    scheduler: TaskScheduler,
    clock: Callable[[], datetime] = utc_now,
    local_timezone: tzinfo | None = None,
) -> dict:
    """Register or update the owned task, after checking config and ownership."""
    from .collectors.query import QueryPlan

    config = config.expanduser().resolve()
    now = _clock_at(clock)
    parse_clock(at)
    settings = load_settings(config)
    QueryPlan.build(settings, now)
    spec = build_task_spec(config, at, now, local_timezone=local_timezone)
    current = scheduler.query(spec.name)
    assessment = task_assessment(current, spec)
    if assessment in {"foreign", "mismatch"}:
        raise SchedulerConflict
    if assessment in {"owned", "outdated"}:
        if assessment == "owned" and task_definition_matches(current, spec, local_timezone):
            checked = _confirm_same_task(scheduler, spec.name, current)
            if checked is None or not task_definition_matches(checked, spec, local_timezone):
                raise SchedulerChanged
            return _task_view(spec.project, config, checked, spec, now, local_timezone)
        checked = _confirm_same_task(scheduler, spec.name, current)
        assessment = task_assessment(checked, spec)
        if assessment not in {"owned", "outdated"}:
            raise SchedulerConflict
    elif assessment == "not_installed":
        _confirm_same_task(scheduler, spec.name, None)
    else:
        raise SchedulerConflict
    desired_enabled = current.enabled if current is not None else True
    install_spec = replace(spec, enabled=desired_enabled)
    _write_or_unverified(lambda: _install_confirmed(scheduler, install_spec, current))
    final = _read_after_write(scheduler, spec.name)
    if (
        final is None
        or not task_definition_matches(final, spec, local_timezone)
        or final.enabled != desired_enabled
    ):
        raise SchedulerUnverified
    return _task_view(spec.project, config, final, spec, now, local_timezone)


def set_task_enabled(
    config: Path,
    enabled: bool,
    *,
    scheduler: TaskScheduler,
    clock: Callable[[], datetime] = utc_now,
    local_timezone: tzinfo | None = None,
) -> dict:
    config = config.expanduser().resolve()
    name, _ = task_identity(config)
    now = _clock_at(clock)
    spec = build_task_spec(config, "00:00", now, local_timezone=local_timezone)
    info = scheduler.query(name)
    assessment = task_assessment(info, spec)
    if assessment == "not_installed":
        raise SchedulerError("not_installed")
    if assessment in {"foreign", "mismatch"}:
        raise SchedulerConflict
    if assessment == "outdated" and enabled:
        raise SchedulerOutdated
    checked = _confirm_same_task(scheduler, name, info)
    if checked is None:
        raise SchedulerChanged
    if info.enabled != enabled:
        _write_or_unverified(lambda: _set_enabled_confirmed(scheduler, name, enabled, checked))
        final = _read_after_write(scheduler, name)
        expected = replace(checked, enabled=enabled)
        if final is None or _stable_task(final) != _stable_task(expected):
            raise SchedulerUnverified
        return _task_view(config.parent, config, final, spec, now, local_timezone)
    return _task_view(config.parent, config, checked, spec, now, local_timezone)


def remove_schedule(
    config: Path,
    *,
    scheduler: TaskScheduler,
    clock: Callable[[], datetime] = utc_now,
    local_timezone: tzinfo | None = None,
) -> dict:
    config = config.expanduser().resolve()
    name, _ = task_identity(config)
    now = _clock_at(clock)
    spec = build_task_spec(config, "00:00", now, local_timezone=local_timezone)
    info = scheduler.query(name)
    assessment = task_assessment(info, spec)
    if assessment in {"foreign", "mismatch"}:
        raise SchedulerConflict
    if assessment in {"owned", "outdated"}:
        checked = _confirm_same_task(scheduler, name, info)
        if checked is None:
            raise SchedulerChanged
        _write_or_unverified(lambda: _remove_confirmed(scheduler, name, checked))
        if _read_after_write(scheduler, name) is not None:
            raise SchedulerUnverified
        return _task_view(config.parent, config, None, spec, now, local_timezone)
    return _task_view(config.parent, config, None, spec, now, local_timezone)


def _recommended(repo: SQLiteRepository, key: str, batch: Any) -> int | None:
    if batch.status not in {"ranked", "analyzed", "reported"}:
        return None
    try:
        return len(repo.load_scores(uuid.UUID(str(key))).recommendations)
    except (KeyError, OSError, TypeError, ValueError):
        return None


def _attempt_outcome(repo: SQLiteRepository, key: str, action: str, incomplete: bool) -> dict:
    try:
        run_id = uuid.UUID(str(key))
        batch = repo.load_batch(run_id)
    except (KeyError, OSError, TypeError, ValueError):
        return {
            "result": "failed",
            "error": "local_io",
            "batch_id": None,
            "recommended": None,
            "retryable": False,
        }
    errors = batch.diagnostics.get("errors", [])
    if action == "failed" or batch.status == "failed":
        result = "failed"
    elif incomplete:
        result = "partial"
    elif action == "reused":
        result = "reused"
    else:
        result = "success"
    category, retryable = _error_decision(errors)
    if result in {"success", "reused"}:
        error = None
        retryable = False
    elif result == "partial" and batch.coverage == "truncated" and not errors:
        error, retryable = "truncated", False
    elif result == "partial" and not errors:
        error, retryable = "collection_incomplete", False
    else:
        error = category
    retryable = (
        retryable
        and result in {"failed", "partial"}
        and batch.coverage in {"failed", "partial"}
    )
    return {
        "result": result,
        "error": error,
        "batch_id": str(run_id),
        "recommended": (
            _recommended(repo, key, batch)
            if result in {"success", "reused", "partial"}
            else None
        ),
        "retryable": retryable,
    }


def run_scheduled(
    config: Path,
    *,
    collector=None,
    clock: Callable[[], datetime] = utc_now,
    trigger: str = "unknown",
) -> tuple[int, dict]:
    """Run one model-free daily history acquisition with bounded transient retries."""
    config = config.expanduser().resolve()
    root = config.parent.resolve()
    if trigger not in TRIGGERS:
        trigger = "unknown"
    started_at = _clock_at(clock)
    try:
        settings = load_settings(config)
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        invocation = None
        if root.is_dir():
            with suppress(OSError):
                invocation = record_not_run(root, config, trigger, started_at, "configuration")
        return 2, {
            "id": invocation,
            "result": "not_run",
            "error": "configuration",
            "attempts": 0,
            "batch_id": None,
            "recommended": None,
        }
    invocation = start_run(root, config, trigger, started_at)
    owned = collector is None
    if owned:
        collector = ArxivCollector(clock=clock)
    repo = SQLiteRepository(root / "data" / "researchgraph.sqlite3")
    outcome = {
        "result": "failed",
        "error": "internal",
        "batch_id": None,
        "recommended": None,
        "retryable": False,
    }
    try:
        for number in range(1, MAX_ATTEMPTS + 1):
            attempt_started = _clock_at(clock)
            start_attempt(root, config, invocation, trigger, attempt_started)
            try:
                key, action, incomplete = collect(
                    root,
                    settings,
                    None,
                    collector=collector,
                    clock=clock,
                )
            except GuardBusy:
                outcome = {
                    "result": "conflict",
                    "error": "collection_busy",
                    "batch_id": None,
                    "recommended": None,
                    "retryable": False,
                }
            except ReportIntegrityError as exc:
                outcome = {
                    "result": "conflict",
                    "error": "report_integrity",
                    "batch_id": str(exc.run_id) if exc.run_id else None,
                    "recommended": None,
                    "retryable": False,
                }
            except CollectionInputError:
                outcome = {
                    "result": "not_run",
                    "error": "configuration",
                    "batch_id": None,
                    "recommended": None,
                    "retryable": False,
                }
            except KeyboardInterrupt:
                outcome = {
                    "result": "interrupted",
                    "error": "interrupted",
                    "batch_id": None,
                    "recommended": None,
                    "retryable": False,
                }
            except OSError:
                outcome = {
                    "result": "failed",
                    "error": "local_io",
                    "batch_id": None,
                    "recommended": None,
                    "retryable": False,
                }
            except Exception:
                outcome = {
                    "result": "failed",
                    "error": "internal",
                    "batch_id": None,
                    "recommended": None,
                    "retryable": False,
                }
            else:
                outcome = _attempt_outcome(repo, key, action, incomplete)
            finish_attempt(root, config, invocation, outcome, _clock_at(clock))
            if outcome["retryable"] and number < MAX_ATTEMPTS:
                continue
            break
    finally:
        if owned:
            collector.close()
    record = _record_for_invocation(root, config, invocation, _clock_at(clock))
    code = (
        0
        if outcome["result"] in {"success", "reused"}
        else 3
        if outcome["result"] == "partial"
        else 2
        if outcome["result"] == "not_run"
        else 1
    )
    return code, record or {
        "id": invocation,
        "result": outcome["result"],
        "error": outcome["error"],
        "attempts": 0,
        "batch_id": None,
        "recommended": None,
    }
