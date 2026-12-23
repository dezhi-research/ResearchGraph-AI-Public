"""Exercise the identical offline graph assets in static and local-server modes."""

import shutil
import subprocess
from pathlib import Path

import pytest

from researchgraph.dashboard import render_page


@pytest.mark.parametrize("live", [False, True])
def test_embedded_graph(live):
    html = render_page({"studio": True} if live else {"batches": [], "demo": False}, live=live)
    for control in (
        "relationMode",
        "exportGraph",
        "zoomIn",
        "zoomOut",
        "resetGraph",
        "recommendationTrends",
        "trendList",
    ):
        assert html.count(f'id="{control}"') == 1
    assert ("connect-src 'self'" in html) == live
    assert "function graphData(" in html and "function drawCanvas(" in html
    assert "function trendComparison(" in html and "function renderTermTrends(" in html
    assert ".vertex.central" in html and "innerHTML" not in html
    graph = html.split('<section id="graph" hidden>', 1)[1].split("<noscript>", 1)[0]
    assert 'id="recommendationTrends"' in graph and 'id="trendList"' in graph


@pytest.mark.parametrize(
    "script",
    [
        "library.cjs",
        "graph.cjs",
        "trends.cjs",
        "trends-ui.cjs",
        "discover.cjs",
        "evolution.cjs",
        "schedule.cjs",
        "stage131.cjs",
    ],
)
def test_graph_logic(script):
    node = shutil.which("node")
    if not node:
        pytest.skip("Install Node.js to exercise the browser logic")
    subprocess.run([node, str(Path(__file__).with_name(script))], check=True, timeout=30)
