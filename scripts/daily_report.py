"""Generate a public, model-free report using a fresh database for every job."""

import os
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from researchgraph.config import load_public_settings
from researchgraph.pipeline import Pipeline
from researchgraph.public_hub import export_public_brief, public_extension
from researchgraph.reporting.render import json_report, markdown
from researchgraph.storage import SQLiteRepository

NOTICE = "本次使用临时数据库。“新增”只表示本次临时库首次见到，未与往期日报去重。"


def generate(
    output: Path,
    *,
    collector=None,
    clock=None,
    lookback_days: int | None = None,
    window_end: datetime | None = None,
) -> int:
    if output.exists() or output.is_symlink():
        raise FileExistsError("Choose a new public output directory")
    cfg = load_public_settings()
    cfg.llm.enabled = False
    cfg.llm.language = "zh-CN"
    if lookback_days is not None:
        if lookback_days < 1:
            raise ValueError("lookback_days must be positive")
        cfg.research.lookback_days = lookback_days
    with TemporaryDirectory() as work:
        root = Path(work).resolve()
        repo = SQLiteRepository(root / "data/researchgraph.sqlite3")
        repo.initialize()
        options = {"clock": clock} if clock else {}
        run_options = {}
        if window_end is not None:
            if window_end.tzinfo is None:
                raise ValueError("window_end must be timezone-aware")
            end = window_end.astimezone(UTC)
            run_options = {
                "start": end - timedelta(days=cfg.research.lookback_days),
                "end": end,
            }
        run = Pipeline(root, repo, cfg, collector=collector, **options).run(**run_options)
        if run.report is None:
            print("Collection failed. No report to upload.", file=sys.stderr)
            return 1
        _, data = run.report
        if run.analysis is not None or any(i["analysis"] is not None for i in data.items):
            raise RuntimeError("Unexpected analysis in public report")
        public = replace(data, warnings=[NOTICE, *data.warnings])
        report = json_report(public)
        hub = export_public_brief(report, extension=public_extension(cfg))
        output.mkdir(parents=True, exist_ok=False)
        (output / "report.md").write_text(markdown(public), encoding="utf8")
        (output / "report.json").write_text(report, encoding="utf8")
        (output / "public-hub.json").write_text(hub, encoding="utf8")
        return 3 if data.incomplete else 0


if __name__ == "__main__":
    status = generate(Path(sys.argv[1]))
    if status in (0, 3) and os.getenv("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf8") as handle:
            handle.write("ready=true\n")
    sys.exit(status)
