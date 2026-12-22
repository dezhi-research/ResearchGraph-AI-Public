"""A01 packaged resources and A02 configuration contracts."""

from importlib.resources import files
from pathlib import Path

import pytest
import yaml

from researchgraph.config import Settings, load_settings


def test_template_and_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    sample = Path(__file__).resolve().parents[1] / "configs/default.yaml"
    template = files("researchgraph").joinpath("default.yaml")
    assert template.read_text(encoding="utf-8") == sample.read_text(encoding="utf-8")
    settings = load_settings()
    assert [t.weight for t in settings.research.topics] == [3, 2, 1.5, 1]
    assert not settings.llm.enabled and settings.llm.model is None
    assert settings.snapshot() == load_settings(sample).snapshot()


def test_legacy_and_custom_topic(tmp_path: Path) -> None:
    config = tmp_path / "星系.yaml"
    config.write_text(
        "research:\n  topics:\n    - name: 星系\n      keywords: [galaxy, dark matter]\n",
        encoding="utf-8",
    )
    original = load_settings(config)
    topic = original.research.topics[0]
    assert (topic.role, topic.weight, topic.match_all) == ("core", 1, [])
    data = original.model_dump(mode="json")
    data["research"]["topics"][0].update(
        weight=2, role="auxiliary", match_all=[["galaxy", "dark-matter"]]
    )
    data["ranking"]["keyword_weights"] = {"dark matter": 3}
    config.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    custom = load_settings(config)
    assert custom.ranking.keyword_weights["dark matter"] == 3
    assert original.snapshot()[1] != custom.snapshot()[1]
    assert Settings.model_validate_json(custom.snapshot()[0]).snapshot() == custom.snapshot()


@pytest.mark.parametrize(
    ("section", "field", "value"),
    [
        ("research", "top_k", 101),
        ("research", "lookback_days", 0),
        ("research", "max_results", "100"),
        ("research", "categories", ["cs.LG OR all:*"]),
        ("research", "topics", []),
        ("research", "unknown", 1),
        ("collection", "min_interval_seconds", 2),
        ("collection", "max_retries", -1),
        ("collection", "page_size", 2001),
        ("llm", "language", "fr"),
        ("llm", "enabled", True),
        ("llm", "run_token_budget", 0),
        ("llm", "base_url", "http://example.org/v1"),
        ("llm", "base_url", "https://example.org/v1?key=secret"),
        ("llm", "base_url", "https://user:secret@example.org/v1"),
        ("llm", "api_key", "secret"),
        ("ranking", "title", float("nan")),
        ("ranking", "keyword_weights", {"unknown": 1}),
        ("ranking", "keyword_weights", {"dynamic graph": 0}),
    ],
)
def test_invalid_config(tmp_path: Path, section: str, field: str, value: object) -> None:
    payload = load_settings().model_dump(mode="json")
    payload[section][field] = value
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    with pytest.raises(ValueError) as error:
        load_settings(path)
    assert section in str(error.value)
    assert "secret" not in str(error.value)


@pytest.mark.parametrize(
    "change",
    [
        {"keywords": [" "]},
        {"keywords": ["X-Y", "x y"]},
        {"weight": 0},
        {"weight": float("inf")},
        {"role": "primary"},
        {"match_all": [["a"]]},
        {"match_all": [["a", "c"]]},
        {"match_all": [["a", "A"]]},
    ],
)
def test_invalid_topic(change: dict) -> None:
    topic = {"name": "Astronomy", "keywords": ["a", "b"], **change}
    with pytest.raises(ValueError, match="topics"):
        Settings.model_validate({"research": {"topics": [topic]}})


@pytest.mark.parametrize("source", ["a: 1\na: 2", "x: [", "!!python/object:os.system {}"])
def test_yaml_error_has_location(tmp_path: Path, source: str) -> None:
    path = tmp_path / "invalid.yaml"
    path.write_text(source, encoding="utf-8")
    with pytest.raises(ValueError, match="line"):
        load_settings(path)
