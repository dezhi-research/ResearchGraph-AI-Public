"""Source timestamps and observation times are independent, normalized to UTC."""

from datetime import UTC
from typing import Annotated, Self
from uuid import UUID, uuid4

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    PositiveInt,
    model_validator,
)

from .config import Text

Instant = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(UTC))]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class RunSpec(Record):
    """Identity, clock and exact half-open window of one collection."""

    run_id: UUID = Field(default_factory=uuid4)
    source: Text
    started_at: Instant
    window_start: Instant
    window_end: Instant
    query_hash: Text

    @model_validator(mode="after")
    def valid_window(self) -> Self:
        if self.window_end <= self.window_start:
            raise ValueError("window_end must follow window_start")
        return self


class PaperSnapshot(Record):
    """One version as fetched, without ranking or later observations."""

    source: Text
    paper_id: Text
    version_no: PositiveInt | None = None
    title: Text | None = None
    authors: tuple[Text, ...] = ()
    abstract: str | None = None
    published_at: Instant | None = None
    updated_at: Instant | None = None
    categories: tuple[Text, ...] = ()
    doi: Text | None = None
    paper_url: HttpUrl | None = None
    pdf_url: HttpUrl | None = None
    fetched_at: Instant


class Observation(Record):
    """Bind an individual batch to a particular immutable source snapshot."""

    run_id: UUID
    paper: PaperSnapshot
    observed_at: Instant
