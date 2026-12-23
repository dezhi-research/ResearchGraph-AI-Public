"""Console entry point with injectable offline dependencies and fixed diagnostics."""

import argparse
import json
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, tzinfo
from importlib.resources import files
from pathlib import Path
from uuid import UUID

from .analysis import LLMProvider
from .collectors import Collector
from .collectors.http import utc_now
from .config import load_settings
from .log import redact
from .pipeline import Pipeline, Unavailable
from .reporting import GuardBusy
from .reporting.models import collection_stats, collection_warnings, stamp
from .storage import SQLiteRepository


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse embeds raw arguments, including mistyped secrets, in its usual errors.
        self.print_usage(sys.stderr)
        self.exit(2, "Invalid arguments. Check --help, UUID and paired timezone-aware dates.\n")


def _instant(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError
    return result.astimezone(UTC)


def _arguments(argv):
    parser = Parser(
        prog="researchgraph",
        allow_abbrev=False,
        description="ResearchGraph AI · local research briefs",
        epilog=(
            "Default researchgraph.yaml is relative to the working directory. "
            "data/researchgraph.sqlite3 and reports/ are beside the config. "
            "Example: researchgraph init"
        ),
    )
    actions = parser.add_subparsers(required=True, dest="command")
    for name, help_text in {
        "history": "Show local history, or explicitly collect one model-free arXiv batch.",
        "studio": "Launch a private, loopback-only reading workspace.",
        "dashboard": "Build a local HTML library from saved reports. No network calls.",
        "init": "Create a local UTF-8 configuration without overwriting it.",
        "fetch": "Fetch arXiv records over the network into a new batch.",
        "rank": "Rank a collected batch locally or replay its scores.",
        "analyze": "Analyze recommendations. Enabled model calls may incur charges.",
        "report": "Publish or verify the two local files. No network calls.",
        "run": "Fetch, rank, optionally analyze (may cost money), then publish.",
        "schedule": "Manage the optional Windows daily task and its local run history.",
    }.items():
        sub = actions.add_parser(
            name, help=help_text, description=help_text, allow_abbrev=False
        )
        sub.add_argument(
            "--config",
            type=Path,
            default=Path("researchgraph.yaml"),
            help="YAML file relative to cwd (default researchgraph.yaml)",
        )
        if name == "history":
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument(
                "--daily",
                action="store_true",
                help="Collect today's rolling window once per UTC day and configuration.",
            )
            mode.add_argument(
                "--backfill",
                type=date.fromisoformat,
                metavar="YYYY-MM-DD",
                help="Fetch one past UTC publication day separately from rolling trends.",
            )
        elif name == "schedule":
            sub.add_argument(
                "action",
                choices=["status", "install", "disable", "enable", "remove", "run"],
                help=(
                    "Query, preview/install, enable/disable/remove, "
                    "or run the internal daily job."
                ),
            )
            sub.add_argument("--at", metavar="HH:MM", help="Local wall-clock time for --daily.")
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument(
                "--dry-run", action="store_true", help="Preview only; no task changes."
            )
            mode.add_argument("--confirm", action="store_true", help="Confirm a task write.")
            sub.add_argument(
                "--trigger",
                choices=["unknown", "scheduled", "missed", "manual", "retry"],
                default="unknown",
                help="Internal trigger label for `schedule run` (default unknown).",
            )
        elif name == "studio":
            sub.add_argument(
                "--demo",
                action="store_true",
                help="Only fictional papers. Network runs disabled.",
            )
            sub.add_argument("--open", action="store_true", help="Launch the local page.")
            sub.add_argument(
                "--port", type=int, default=0, help="Local port, default automatic."
            )
        elif name == "dashboard":
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument("--demo", action="store_true", help="Use fictional data only.")
            mode.add_argument(
                "--with-abstracts",
                action="store_true",
                help="Read matching abstracts from the local SQLite database.",
            )
            sub.add_argument(
                "--open", action="store_true", help="Open in your default browser."
            )
        elif name in {"fetch", "run"}:
            sub.add_argument("--since", type=_instant, help="Inclusive, e.g. 2026-01-01T00:00Z")
            sub.add_argument(
                "--until", type=_instant, help="Exclusive, supply both with timezone"
            )
        elif name != "init":
            sub.add_argument(
                "--run-id", type=UUID, help="Batch UUID (default latest compatible)"
            )
    args = parser.parse_args(argv)
    if args.command in {"fetch", "run"} and (
        (args.since is None) != (args.until is None)
        or (args.since is not None and args.since >= args.until)
    ):
        parser.error("window")
    return args


def _warn(message: str):
    print(redact(message), file=sys.stderr)


def _schedule(args, config: Path, *, collector, clock, scheduler, local_timezone=None) -> int:
    from . import scheduling

    action = args.action
    if action != "run" and args.trigger != "unknown":
        _warn("Only `schedule run` accepts --trigger.")
        return 2
    if action == "install":
        if args.at is None:
            _warn("Install needs --at HH:MM.")
            return 2
        try:
            scheduling.parse_clock(args.at)
        except ValueError:
            _warn("Use a strict local time in 24-hour HH:MM form.")
            return 2
        if not args.dry_run and not args.confirm:
            _warn("Preview with --dry-run, or explicitly write with --confirm.")
            return 2
    else:
        if args.at is not None or args.dry_run:
            _warn("Only `schedule install` accepts --at and --dry-run.")
            return 2
    if action not in {"install", "status", "run"} and not args.confirm:
        _warn("Task changes require --confirm.")
        return 2
    if action == "status" and args.confirm:
        _warn("Status is read-only; --confirm is not accepted.")
        return 2
    if action == "run" and args.confirm:
        _warn("Run does not accept --confirm.")
        return 2
    if action == "run":
        try:
            code, record = scheduling.run_scheduled(
                config,
                collector=collector,
                clock=clock,
                trigger=args.trigger,
            )
        except (OSError, ValueError, scheduling.SchedulerError):
            _warn("Scheduled collection could not start. Check local state and journal.")
            return 1
        if record.get("result") == "not_run":
            _warn("Missing or invalid configuration. No default configuration was created.")
        print(json.dumps(record, ensure_ascii=False, sort_keys=True))
        return code
    if scheduler is None:
        scheduler = scheduling.default_scheduler()
    try:
        if action == "status":
            view = scheduling.status_schedule(
                config,
                scheduler=scheduler,
                clock=clock,
                local_timezone=local_timezone,
            )
            view["config"] = redact(str(config))
            print(json.dumps(view, ensure_ascii=False, sort_keys=True))
            return 0 if view["state"] in {"enabled", "disabled", "not_installed"} else 1
        if action == "install" and args.dry_run:
            preview = scheduling.preview_schedule(
                config,
                args.at,
                scheduler=scheduler,
                clock=clock,
                local_timezone=local_timezone,
            )
            preview["config"] = redact(preview["config"])
            print(json.dumps(preview, ensure_ascii=False, sort_keys=True))
            return 0
        if action == "install":
            view = scheduling.install_schedule(
                config,
                args.at,
                scheduler=scheduler,
                clock=clock,
                local_timezone=local_timezone,
            )
            print(json.dumps({"action": "install", **view}, ensure_ascii=False, sort_keys=True))
            return 0
        if action in {"disable", "enable"}:
            view = scheduling.set_task_enabled(
                config,
                action == "enable",
                scheduler=scheduler,
                clock=clock,
                local_timezone=local_timezone,
            )
            print(json.dumps({"action": action, **view}, ensure_ascii=False, sort_keys=True))
            return 0
        view = scheduling.remove_schedule(
            config,
            scheduler=scheduler,
            clock=clock,
            local_timezone=local_timezone,
        )
        print(json.dumps({"action": "remove", **view}, ensure_ascii=False, sort_keys=True))
        return 0
    except scheduling.SchedulerConflict:
        _warn("Task ownership or its exact action could not be verified; no change made.")
        return 1
    except scheduling.SchedulerOutdated:
        _warn(
            "This task uses an older launcher. Run schedule install --at HH:MM --confirm "
            "to upgrade it before enabling."
        )
        return 1
    except scheduling.SchedulerChanged:
        _warn("The task changed during verification; no write was made. Check status again.")
        return 1
    except scheduling.SchedulerUnverified:
        _warn(
            "The scheduler write was attempted, but the resulting task could not be confirmed. "
            "Check schedule status; do not assume the change was applied."
        )
        return 1
    except scheduling.SchedulerUnavailable:
        _warn("Windows Task Scheduler is unavailable on this platform.")
        return 1
    except scheduling.SchedulerError:
        _warn("Task Scheduler request failed and its result is unconfirmed. Check status.")
        return 1
    except (ValueError, OSError, TypeError, RecursionError, OverflowError):
        _warn("Missing or invalid configuration. No default configuration was created.")
        return 2


def main(
    argv: list[str] | None = None,
    *,
    collector: Collector | None = None,
    provider: LLMProvider | None = None,
    clock: Callable[[], datetime] = utc_now,
    scheduler=None,
    local_timezone: tzinfo | None = None,
) -> int:
    """Run exactly the requested stages. Never interpolate external exception messages."""
    try:
        args = _arguments(argv)
    except SystemExit as exc:
        return int(exc.code)
    except OverflowError:
        _warn("Date out of range. Check --help.")
        return 2
    config = args.config.absolute()
    command = args.command
    step = "fetch" if command == "run" else command
    pipe = None
    selected = None

    def announce(key: UUID):
        nonlocal selected
        selected = key
        print(f"run_id={key}", flush=True)

    def recover(action: str):
        suffix = (
            f" --run-id {selected}"
            if selected and action in {"rank", "analyze", "report"}
            else ""
        )
        _warn(f'Next: researchgraph {action} --config "{args.config}"{suffix}')

    try:
        if command == "schedule":
            return _schedule(
                args,
                config,
                collector=collector,
                clock=clock,
                scheduler=scheduler,
                local_timezone=local_timezone,
            )
        if command == "history" and not (args.daily or args.backfill):
            from .history import snapshot

            status = snapshot(config.parent, clock())
            print(json.dumps(status, sort_keys=True))
            return 3 if status["skipped"] else 0
        if command == "studio":
            from .local_server import serve

            if not 0 <= args.port <= 65535:
                _warn("Invalid port. Choose a value from 0 to 65535.")
                return 2
            try:
                return serve(
                    config,
                    demo=args.demo,
                    port=args.port,
                    launch=args.open,
                    scheduler=scheduler,
                    local_timezone=local_timezone,
                )
            except (ValueError, OSError):
                _warn("Studio unavailable. Check configuration, local directory and port.")
                return 1
        if command == "dashboard":
            import sqlite3
            import webbrowser

            from .dashboard import build_dashboard

            try:
                path, count, skipped = build_dashboard(
                    config.parent, demo=args.demo, with_abstracts=args.with_abstracts
                )
            except (ValueError, OSError, sqlite3.Error):
                _warn("Cannot build dashboard. Check the reports directory and output file.")
                if args.with_abstracts:
                    _warn("Check data/researchgraph.sqlite3 or omit --with-abstracts.")
                return 1
            print(redact(str(path)))
            print(f"batches={count} skipped={skipped}")
            if skipped:
                _warn("Some report folders were invalid or unreadable and were skipped.")
            if args.open and not webbrowser.open(path.as_uri()):
                _warn("Open the HTML file above in your browser.")
            return 3 if skipped else 0
        if command == "init":
            config.parent.mkdir(parents=True, exist_ok=True)
            template = files("researchgraph").joinpath("default.yaml").read_bytes()
            try:
                with config.open("xb") as handle:
                    handle.write(template)
            except FileExistsError:
                if not config.is_file():
                    raise
                print("Existing file unchanged.")
            else:
                print("Created configuration. Model disabled.")
            print(redact(f"config={config}"))
            return 0
        try:
            settings = load_settings(config)
        except (ValueError, OSError, TypeError, RecursionError, OverflowError):
            _warn("Missing or invalid configuration. Check UTF-8 YAML and required fields.")
            recover("init")
            return 2
        root = config.parent.resolve()
        if command == "history":
            from .history import CollectionInputError, ReportIntegrityError, collect

            try:
                key, action, incomplete = collect(
                    root, settings, args.backfill, collector=collector, clock=clock
                )
            except CollectionInputError:
                _warn("Check the past UTC date, query and existing report pair.")
                return 2
            except ReportIntegrityError:
                _warn(
                    "Published report is missing, damaged or conflicts with its database "
                    "record. "
                    "No new request was made; files were left unchanged."
                )
                return 1
            print(f"run_id={key} history={action} incomplete={int(incomplete)}")
            return 1 if action == "failed" else 3 if incomplete else 0
        repo = SQLiteRepository(root / "data" / "researchgraph.sqlite3")
        repo.initialize()
        pipe = Pipeline(
            root,
            repo,
            settings,
            collector=collector,
            provider=provider,
            clock=clock,
            selected=announce,
        )
        summary = None
        if command in {"fetch", "run"}:
            try:
                if command == "run":
                    summary = pipe.run(args.since, args.until)
                batch = summary.batch if summary else pipe.fetch(args.since, args.until)
            except (ValueError, OverflowError):
                if selected is None:
                    _warn("Invalid search configuration or window. Check fetch --help.")
                    return 2
                raise
            spec = batch.spec
            print(
                f"window=[{stamp(spec.window_start)}, {stamp(spec.window_end)}) "
                f"coverage={batch.coverage}"
            )
            print("stats=" + json.dumps(collection_stats(batch)))
            if command == "fetch" or batch.status == "failed":
                for warning in collection_warnings(batch, settings.llm.language == "en"):
                    _warn(warning)
            if batch.status == "failed":
                recover("fetch")
                return 1
            if command == "fetch":
                return 0
        else:
            batch = pipe.select(command, args.run_id)
            if batch.config_hash != settings.snapshot()[1]:
                _warn("Using frozen batch settings. Current configuration differs.")
        run_id = batch.spec.run_id
        if command in {"rank", "run"}:
            step = "rank"
            ranking = summary.ranking if summary else pipe.rank(batch)
            print(f"ranked={len(ranking.scores)} recommended={len(ranking.recommendations)}")
            if command == "rank":
                return 0
        if command == "analyze" or (command == "run" and settings.llm.enabled):
            step = "analyze"
            analysis = summary.analysis if summary else pipe.analyze(run_id)
            print(
                f"attempts={analysis.attempts} reserved={analysis.reserved_tokens} "
                f"actual={analysis.actual_tokens} input={analysis.prompt_tokens} "
                f"output={analysis.completion_tokens}"
            )
            for index, outcome in enumerate(analysis.items.values(), 1):
                for issue in outcome.field_issues:
                    _warn(
                        f"Rank {index} {issue['path']} expected {issue['expected']}, "
                        f"got {issue['actual']} ({issue['reason']})"
                    )
            missing = sum(
                o.state in {"failed", "budget_exhausted", "no_abstract"}
                for o in analysis.items.values()
            )
            if missing:
                _warn(f"Analysis incomplete for {missing} recommendation(s).")
                for error in sorted(
                    {o.response_error for o in analysis.items.values() if o.response_error}
                ):
                    _warn(f"Model response: {error}")
                if command == "analyze":
                    recover("report")
                    return 1
            if command == "analyze":
                if batch.status == "reported":
                    print("Reported batch. Read-only replay.")
                elif not settings.llm.enabled or not repo.load_settings(run_id).llm.enabled:
                    print("Analysis disabled.")
                return 0
        step = "report"
        folder, data = summary.report if summary else pipe.report(run_id)
        for name in ("report.md", "report.json"):
            print(redact(str(folder / name)))
        for warning in data.warnings:
            _warn(warning)
        return 3 if data.incomplete else 0
    except Unavailable as exc:
        _warn(exc.message)
        recover(exc.next_command)
    except GuardBusy:
        _warn("Another local collection or publication is in progress. No request was made.")
        recover(step)
    except (Exception, KeyboardInterrupt):
        if command == "run" and pipe is not None:
            step = pipe.step
        _warn(f"{step} unavailable or interrupted. Check local state and permissions.")
        if step == "report":
            _warn("Check the report pair for conflicts or damage before retrying.")
        recover(step)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
