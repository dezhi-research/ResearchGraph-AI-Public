"""Check release archives and smoke-test the wheel outside the source tree."""

import argparse
import re
import subprocess
import sys
import tarfile
import tempfile
import venv
import zipfile
from pathlib import Path, PurePosixPath

SECRET = re.compile(
    rb"sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}"
    rb"|-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
)


def audit(name, data):
    path = PurePosixPath(name)
    if (
        path.is_absolute()
        or "\\" in name
        or ".." in path.parts
        or {"data", "reports", ".git", ".venv", "__pycache__"}.intersection(path.parts)
        or path.name.startswith(".env")
        or path.suffix.lower() in {".db", ".log", ".pyc", ".pem", ".key"}
        or ".sqlite" in path.name.lower()
        or path.name in {"report.json", "report.md"}
        or (
            path.suffix.lower() in {".yaml", ".yml"}
            and path.name not in {"default.yaml", "ci.yml", "daily_update.yml"}
        )
        or SECRET.search(data)
    ):
        raise ValueError(f"Unexpected or sensitive package member: {name}")


def inspect_archives(folder):
    (wheel,) = folder.glob("*.whl")
    (source,) = folder.glob("*.tar.gz")
    with zipfile.ZipFile(wheel) as z:
        for name in z.namelist():
            audit(name, z.read(name))
        for name in (
            "default.yaml",
            "web/index.html",
            "web/app.css",
            "web/app.js",
            "web/library.js",
            "web/graph.css",
            "web/graph.js",
            "web/trends.js",
            "web/discover.js",
            "web/discovery-view.js",
            "web/discover.css",
            "web/evolution.js",
            "web/evolution-view.js",
            "web/evolution.css",
            "web/canvas.js",
            "web/studio.js",
            "web/studio.css",
            "storage/migrations/001_initial.sql",
            "storage/migrations/002_freeze.sql",
            "storage/migrations/003_history.sql",
        ):
            if not z.read("researchgraph/" + name):
                raise ValueError("Empty resource")
    with tarfile.open(source) as z:
        for member in z:
            if member.isdir():
                continue
            if not member.isfile():
                raise ValueError("Unexpected archive link")
            audit(member.name, z.extractfile(member).read())
        names = {member.name for member in z}
        for required in (
            "tests/trends.cjs",
            "tests/trends-ui.cjs",
            "tests/discover.cjs",
            "tests/evolution.cjs",
            "web/evolution.js",
            "web/evolution-view.js",
            "web/evolution.css",
            "web/trends.js",
            "web/discover.js",
            "web/discovery-view.js",
            "web/discover.css",
        ):
            if not any(name.endswith("/" + required) for name in names):
                raise ValueError(f"Missing source-distribution member: {required}")
    return wheel.resolve()


SMOKE = """
import sqlite3,sys
from pathlib import Path
import researchgraph
from researchgraph.config import load_settings
from researchgraph.storage import SQLiteRepository
from researchgraph.dashboard import render_page
from researchgraph.studio import Studio
assert Path(researchgraph.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
assert not load_settings(Path('researchgraph.yaml')).llm.enabled
repo=SQLiteRepository(Path('data/check.sqlite3'))
repo.initialize()
repo.initialize()
with sqlite3.connect(repo.path) as db:
    assert db.execute('PRAGMA user_version').fetchone()[0]==3
    assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
for live in (False, True):
    html=render_page({'studio': True} if live else {'batches': [], 'demo': False}, live=live)
    assert 'id="trendList"' in html and 'function trendComparison(' in html
    assert 'TREND_SCOPE_CHANGED' in html
demo=Path('reports/demo.html').read_text(encoding='utf-8')
assert 'id="recommendationTrends"' in demo and 'renderTermTrends(' in demo
state=Studio(Path('studio-verify.yaml'), demo=True).state()
assert len(state['batches']) == 60 and state['issues'] == []
from researchgraph.history import snapshot
from datetime import datetime, UTC
assert snapshot(Path("missing-history"), datetime.now(UTC))["unique_papers"] is None
assert not Path("missing-history").exists()
assert 'historyStatus' in demo and 'historyCoverage(' in demo
assert 'renderEvolution(' in demo and 'evolutionSeries(' in demo
assert all('collection_status' in batch for batch in state['batches'])
print('Installed wheel, CLI, template and migrations OK',researchgraph.__version__)
"""


def verify(folder):
    wheel = inspect_archives(folder)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        env = root / "venv"
        venv.create(env, with_pip=True)
        scripts = env / ("Scripts" if sys.platform == "win32" else "bin")
        py = scripts / ("python.exe" if sys.platform == "win32" else "python")
        cli = scripts / ("researchgraph.exe" if sys.platform == "win32" else "researchgraph")
        for cmd in (
            [py, "-I", "-m", "pip", "install", wheel],
            [py, "-I", "-m", "pip", "check"],
            [cli, "--help"],
            [cli, "studio", "--help"],
            [cli, "init"],
            [cli, "dashboard", "--demo"],
            [cli, "dashboard"],
            [py, "-I", "-c", SMOKE],
        ):
            subprocess.run(cmd, cwd=root, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    verify(parser.parse_args().dist)
