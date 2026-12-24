"""Validated, credential-free run settings and packaged YAML defaults."""

import hashlib
import json
import unicodedata
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from .keywords import normalize

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
_LEGACY_SNAPSHOT = object()
PUBLIC_CONFIG_RESOURCE = "public_graph.yaml"


def _key(text: str, info: ValidationInfo) -> str:
    # Only for reading older snapshots. New runs always validate under current rules.
    if info.context is _LEGACY_SNAPSHOT:
        return " ".join(
            unicodedata.normalize("NFKC", text).casefold().replace("-", " ").split()
        )
    return normalize(text)


def _unique(values: list[str], info: ValidationInfo) -> set[str]:
    keys = {_key(v, info) for v in values}
    if "" in keys or len(keys) != len(values):
        raise ValueError("entries must be non-empty and unique after normalization")
    return keys


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
        validate_default=True,
    )


class Topic(StrictModel):
    name: Text
    keywords: list[Text] = Field(min_length=1)
    weight: PositiveFloat = 1
    role: Literal["core", "auxiliary"] = "core"
    match_all: list[Annotated[list[Text], Field(min_length=2)]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_groups(self, info: ValidationInfo) -> Self:
        keys = _unique(self.keywords, info)
        for group in self.match_all:
            if not _unique(group, info) <= keys:
                raise ValueError("match_all must reference this topic's keywords")
        return self


class Research(StrictModel):
    topics: list[Topic] = Field(min_length=1)
    categories: list[Annotated[Text, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.-]*$")]] = Field(
        default_factory=list
    )
    lookback_days: PositiveInt = 7
    max_results: PositiveInt = 100
    top_k: PositiveInt = 20
    min_score: float = Field(default=0, ge=0, le=9e14)
    require_core: bool = False

    @model_validator(mode="after")
    def check_limits(self, info: ValidationInfo) -> Self:
        _unique([t.name for t in self.topics], info)
        if self.require_core and not any(t.role == "core" for t in self.topics):
            raise ValueError("require_core needs at least one core topic")
        if self.top_k > self.max_results:
            raise ValueError("top_k must not exceed max_results")
        return self


class Collection(StrictModel):
    page_size: int = Field(default=50, ge=1, le=2000)
    min_interval_seconds: float = Field(default=3, ge=3)
    timeout_seconds: PositiveFloat = 30
    max_retries: NonNegativeInt = 3
    revisit_limit: NonNegativeInt = 10


class Ranking(StrictModel):
    title: float = Field(default=3, ge=0)
    abstract: float = Field(default=1, ge=0)
    phrase: float = Field(default=2, ge=0)
    topic: float = Field(default=1, ge=0)
    freshness: float = Field(default=1, ge=0)
    keyword_weights: dict[Text, PositiveFloat] = Field(default_factory=dict)

    @field_validator("keyword_weights", mode="before")
    @classmethod
    def check_raw_keys(cls, value: object, info: ValidationInfo) -> object:
        # Stripping Pydantic dict keys can otherwise merge distinct YAML keys.
        if isinstance(value, dict) and all(isinstance(key, str) for key in value):
            _unique(list(value), info)
        return value


class LLM(StrictModel):
    enabled: bool = False
    provider: Text = "openai"
    model: Text | None = None
    temperature: float = Field(default=0, ge=0, le=2)
    language: Literal["zh-CN", "en"] = "zh-CN"
    base_url: HttpUrl = HttpUrl("https://api.openai.com/v1")
    timeout_seconds: PositiveFloat = 45
    max_retries: NonNegativeInt = 1
    max_papers: PositiveInt = 5
    max_input_tokens: PositiveInt = 4096
    max_output_tokens: PositiveInt = 1000
    run_token_budget: PositiveInt = 18000

    @field_validator("base_url")
    @classmethod
    def check_endpoint(cls, url: HttpUrl) -> HttpUrl:
        if (
            url.username
            or url.password
            or url.query
            or url.fragment
            or url.scheme not in {"https", "http"}
        ):
            raise ValueError("base_url cannot contain credentials, query or fragment")
        if url.scheme != "https" and urlsplit(str(url)).hostname not in {
            "localhost",
            "127.0.0.1",
            "::1",
        }:
            raise ValueError("remote base_url requires HTTPS")
        return url

    @model_validator(mode="after")
    def check_model(self) -> Self:
        if self.provider == "deepseek" and (
            str(self.base_url).rstrip("/") != "https://api.deepseek.com"
            or self.model != "deepseek-flash"
        ):
            raise ValueError("deepseek requires its official endpoint and deepseek-flash")
        if self.enabled and not self.model:
            raise ValueError("model is required when enabled")
        return self


class Settings(StrictModel):
    research: Research
    collection: Collection = Field(default_factory=Collection)
    ranking: Ranking = Field(default_factory=Ranking)
    llm: LLM = Field(default_factory=LLM)

    @model_validator(mode="after")
    def check_weights(self, info: ValidationInfo) -> Self:
        known = {_key(k, info) for t in self.research.topics for k in t.keywords}
        if not _unique(list(self.ranking.keyword_weights), info) <= known:
            raise ValueError("ranking.keyword_weights must reference configured keywords")
        return self

    @classmethod
    def from_snapshot(cls, data: str, app_version: str) -> Self:
        """Read the original configuration, including distinct keys accepted before dev6."""
        legacy = app_version in {f"0.1.0.dev{i}" for i in range(1, 6)}
        return cls.model_validate_json(data, context=_LEGACY_SNAPSHOT if legacy else None)

    def snapshot(self) -> tuple[str, str]:
        """Serialize exactly the public parameters used to identify a run."""
        public = self.model_dump(mode="json")
        # Keep the identity of configurations predating the recommendation filters.
        if not self.research.min_score:
            public["research"].pop("min_score")
        if not self.research.require_core:
            public["research"].pop("require_core")
        # Zero is the implicit sampling default in older batch snapshots.
        if self.llm.temperature == 0:
            public["llm"].pop("temperature")
        data = json.dumps(
            public,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return data, hashlib.sha256(data.encode("utf-8")).hexdigest()


class _Loader(yaml.SafeLoader):
    """Prevent silent overwrites of duplicate configuration keys."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        mapping = super().construct_mapping(node, deep=deep)
        if len(mapping) != len(node.value):
            raise yaml.constructor.ConstructorError(
                None, None, "duplicate YAML key", node.start_mark
            )
        return mapping


# No settings field accepts a YAML timestamp. Preserve these as text so invalid
# calendar dates also reach the normal field validator with their location.
_Loader.add_constructor("tag:yaml.org,2002:timestamp", _Loader.construct_scalar)


def _load_settings(source) -> Settings:
    try:
        raw = yaml.load(source.read_text(encoding="utf-8"), Loader=_Loader)
        return Settings.model_validate(raw)
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark
        where = f"line {mark.line + 1}, column {mark.column + 1}" if mark else "unknown line"
        reason = "duplicate key" if exc.problem == "duplicate YAML key" else "invalid YAML"
        raise ValueError(f"{source}: {reason} at {where}") from None
    except (UnicodeDecodeError, yaml.YAMLError):
        raise ValueError(f"{source}: invalid UTF-8 YAML") from None
    except ValidationError as exc:
        raise ValueError(f"{source}: {exc}") from None


def load_settings(path: Path | None = None) -> Settings:
    """Load a file or the bundled personal defaults, never echoing raw input."""
    source = path if path is not None else files("researchgraph").joinpath("default.yaml")
    return _load_settings(source)


def load_public_settings() -> Settings:
    """Load the packaged, model-free public column configuration."""
    return _load_settings(files("researchgraph").joinpath(PUBLIC_CONFIG_RESOURCE))
