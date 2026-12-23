"""Data exchanged between acquisition and storage. No database or HTTP imports."""

import hashlib
import json
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from .schemas import Instant, Observation, PaperSnapshot, RunSpec

Coverage = Literal["complete", "truncated", "partial", "failed"]


def content_hash(paper: PaperSnapshot) -> str:
    """Identity uses metadata, never observation times, request order or version tags."""
    data = paper.model_dump(
        mode="json",
        exclude={
            "source",
            "paper_id",
            "version_no",
            "published_at",
            "updated_at",
            "fetched_at",
        },
    )
    data["categories"] = sorted(set(paper.categories))
    for key in ("title", "abstract"):
        if data[key]:
            data[key] = " ".join(data[key].split())
    data["authors"] = [" ".join(name.split()) for name in paper.authors]
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(unicodedata.normalize("NFC", payload).encode()).hexdigest()


def snapshot_key(paper: PaperSnapshot) -> str:
    return f"{paper.version_no or 'unknown'}:{content_hash(paper)}"


@dataclass(frozen=True)
class Revisit:
    paper_id: str
    known_keys: frozenset[str]
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None

    def check(self, at: datetime, status: Literal["ok", "missing"]) -> dict[str, str | None]:
        """Keep the original check timestamp and carry forward only confirmed success."""
        success = at if status == "ok" else self.last_success_at
        return {
            "status": status,
            "at": at.isoformat(),
            "last_attempt_at": at.isoformat(),
            "last_success_at": success.isoformat() if success else None,
        }


@dataclass(frozen=True)
class History:
    targets: tuple[Revisit, ...] = ()
    pending: int = 0
    gaps: tuple[tuple[str, str], ...] = ()


class BatchObservation(Observation):
    via: Literal["window", "revisit"] = "window"


class Candidate(BatchObservation):
    # Set only when the same version was coalesced across pages of this run.
    first_observed_at: Instant | None = None


@dataclass
class Diagnostics:
    """Only counters, source identifiers and fixed codes. No remote text or headers."""

    requests: int = 0
    retries: int = 0
    pages: int = 0
    raw_entries: int = 0
    invalid_ids: int = 0
    missing_published: int = 0
    invalid_dates: int = 0
    outside_window: int = 0
    wrong_category: int = 0
    unmatched: int = 0
    duplicates: int = 0
    excluded_by_cap: int = 0
    pending: int = 0
    checks: dict[str, dict[str, str | None]] = field(default_factory=dict)
    gaps: tuple[tuple[str, str], ...] = ()
    groups: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    truncated: bool = False
    collection_intent: str | None = None


@dataclass(frozen=True)
class CollectionResult:
    observations: tuple[Candidate, ...]
    coverage: Coverage
    finished_at: datetime
    diagnostics: Diagnostics = field(default_factory=Diagnostics)


@dataclass(frozen=True)
class BatchStats:
    run_id: UUID
    coverage: Coverage
    counts: dict[str, int] | None


class Member(BatchObservation):
    discovery_kind: Literal["new", "seen", "older", "revised", "metadata_changed"]


@dataclass(frozen=True)
class FrozenBatch:
    spec: RunSpec
    status: str
    coverage: str
    members: tuple[Member, ...]
    diagnostics: dict
    config_hash: str
    config_json: str
    finished_at: datetime | None
    ranker_version: str | None = None
    report_path: str | None = None
