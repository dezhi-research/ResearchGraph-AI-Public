"""Keep both published examples reproducible without network access."""

import json
from pathlib import Path

import pytest

from scripts.demo import demo


@pytest.mark.parametrize("language", ["en", "zh-CN"])
def test_offline_brief(tmp_path, language, monkeypatch):
    examples = Path(__file__).resolve().parents[1] / "examples" / language
    monkeypatch.chdir(tmp_path)
    (tmp_path / "researchgraph.yaml").write_text("invalid: [", encoding="utf-8")
    output = tmp_path / "sample"
    demo(output, language)
    assert sorted(p.name for p in output.iterdir()) == ["brief.json", "brief.md"]
    sample = json.loads((output / "brief.json").read_text(encoding="utf-8"))
    expected = json.loads((examples / "brief.json").read_text(encoding="utf-8"))
    assert sample == {**expected, "run_id": sample["run_id"]}
    assert sample["stats"]["candidates"] == 3
    assert sample["stats"]["recommended"] == sample["stats"]["disabled"] == 2
    assert all(i["paper_url"] is None and i["pdf_url"] is None for i in sample["items"])
    md = (output / "brief.md").read_text(encoding="utf-8")
    assert md == (examples / "brief.md").read_text(encoding="utf-8").replace(
        expected["run_id"], sample["run_id"]
    )
    assert ("fictional" if language == "en" else "虚构") in sample["warnings"][0]
    with pytest.raises(FileExistsError):
        demo(output, language)
    assert md == (output / "brief.md").read_text(encoding="utf-8")
