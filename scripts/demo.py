"""Make a bilingual-friendly sample brief using the installed package and no sockets."""

import argparse
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape

import httpx

from researchgraph.collectors import ArxivCollector
from researchgraph.config import Settings, load_settings
from researchgraph.pipeline import Pipeline
from researchgraph.reporting.render import json_report, markdown
from researchgraph.storage import SQLiteRepository

NOW = datetime(2026, 6, 12, 12, tzinfo=UTC)
PAPERS = (
    ("Temporal link prediction across cities", "We transfer a dynamic graph between cities."),
    ("Graph domain adaptation for road networks", "We study sensor drift across regions."),
    ("Mapping a dynamic graph", "We visualize a single network over time."),
    ("Forecasting water demand", "We compare seasonal averages in two cities."),
)


def fixture(request: httpx.Request) -> httpx.Response:
    entries = "".join(
        f"<entry><id>https://arxiv.org/abs/9900.{i:05d}v1</id>"
        f"<title>{escape(title)} (fictional)</title>"
        "<author><name>Demo Group</name></author>"
        "<published>2026-06-11T10:00:00Z</published>"
        "<updated>2026-06-11T10:00:00Z</updated>"
        f'<category term="cs.LG"/><summary>{escape(abstract)}</summary></entry>'
        for i, (title, abstract) in enumerate(PAPERS, 1)
    )
    return httpx.Response(
        200, text=f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'
    )


def demo(output: Path, language: str) -> None:
    """Run the normal pipeline in a disposable database, then export a labeled copy."""
    config = load_settings().model_dump(mode="json")
    config["llm"].update(enabled=False, language=language)
    settings = Settings.model_validate(config)
    with (
        TemporaryDirectory() as tmp,
        ArxivCollector(transport=httpx.MockTransport(fixture), clock=lambda: NOW) as collector,
    ):
        root = Path(tmp)
        repo = SQLiteRepository(root / "data" / "researchgraph.sqlite3")
        repo.initialize()
        result = Pipeline(root, repo, settings, collector=collector, clock=lambda: NOW).run()
        if result.report is None:
            raise RuntimeError("The offline demo did not produce a report.")
        _, report = result.report
        warning = (
            "Offline example. All papers and identifiers are fictional. No model was called."
            if language == "en"
            else "离线示例。论文和编号均为虚构，未调用模型。"
        )
        sample = replace(
            report,
            items=[dict(item, paper_url=None, pdf_url=None) for item in report.items],
            warnings=[warning, *report.warnings],
        )
        output.mkdir(parents=True, exist_ok=False)
        for name, render in (("brief.md", markdown), ("brief.json", json_report)):
            (output / name).write_text(render(sample), encoding="utf-8", newline="\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="A new directory for brief.md and brief.json")
    parser.add_argument("--language", choices=("en", "zh-CN"), default="en")
    args = parser.parse_args()
    try:
        demo(args.output, args.language)
    except FileExistsError:
        parser.error("Choose a new output directory. Existing files are left untouched.")
    print(args.output / "brief.md")
    print(args.output / "brief.json")


if __name__ == "__main__":
    main()
