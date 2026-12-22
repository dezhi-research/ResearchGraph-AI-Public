"""Timezone, logging and default network isolation checks."""

import logging
import socket
import warnings
from datetime import UTC, datetime, timedelta, timezone
from io import StringIO
from uuid import uuid4

import pytest
from pytest_socket import SocketBlockedError

from researchgraph.log import configure_logging
from researchgraph.schemas import Observation, PaperSnapshot, RunSpec


def test_observation_does_not_replace_source_dates() -> None:
    local = datetime(2026, 12, 20, 8, tzinfo=timezone(timedelta(hours=8)))
    paper = PaperSnapshot(source="sample", paper_id="A", fetched_at=local)
    event = Observation(run_id=uuid4(), paper=paper, observed_at=local + timedelta(hours=2))
    assert event.observed_at.hour == 2 and event.paper.fetched_at.hour == 0
    assert event.paper.fetched_at.tzinfo == UTC
    assert paper.published_at is paper.updated_at is paper.version_no is None


def test_naive_and_inverted_times() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError, match="fetched_at"):
        PaperSnapshot(source="sample", paper_id="A", fetched_at=now.replace(tzinfo=None))
    with pytest.raises(ValueError, match="window_end"):
        RunSpec(
            source="sample", query_hash="x", started_at=now, window_start=now, window_end=now
        )


def test_redaction_in_message_arguments_and_traceback() -> None:
    stream = StringIO()
    root_handlers = logging.getLogger().handlers[:]
    for _ in range(2):
        log = configure_logging(stream=stream, secrets=["opaque-value"])
    log.info("visible %s Authorization: Bearer %s", "opaque-value", "auth-value")
    log.warning("https://user:pass@example.org/?token=secret-value %s", {"api_key": "abc123"})
    try:
        raise ValueError("password=hunter2")
    except ValueError:
        log.exception("failed")
    output = stream.getvalue()
    assert root_handlers == logging.getLogger().handlers
    assert output.count("visible") == 1 and "REDACTED" in output
    for value in [
        "opaque-value",
        "auth-value",
        "user:pass",
        "secret-value",
        "abc123",
        "hunter2",
    ]:
        assert value not in output


def test_network_disabled() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with pytest.raises(SocketBlockedError):
            socket.socket()
