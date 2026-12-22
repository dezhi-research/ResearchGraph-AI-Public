"""One synchronous request lane for paging, revisits and bounded retries."""

import random
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from threading import Lock

import httpx

from ..batches import Diagnostics
from .atom import MAX_BYTES, FeedError, Page, parse_atom
from .query import QueryPlan


def utc_now() -> datetime:
    return datetime.now(UTC)


def _retry_after(header: str, now: datetime) -> float:
    if header.isascii() and header.isdigit():
        return float(header)
    try:
        return max(0, (parsedate_to_datetime(header) - now).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return 0


class RequestLane:
    """Reuse a single lane across runs. Only static error codes leave the adapter."""

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        wait: Callable[[float], None] = time.sleep,
        jitter: Callable[[], float] = random.random,
        max_bytes: int = MAX_BYTES,
    ):
        self.clock, self.monotonic, self.wait = clock, monotonic, wait
        self.jitter, self.max_bytes = jitter, max_bytes
        self._lock = Lock()
        self._next = 0.0
        self._client = httpx.Client(
            transport=transport,
            trust_env=False,
            limits=httpx.Limits(max_connections=1),
            headers={"Accept-Encoding": "identity"},
        )

    def close(self) -> None:
        self._client.close()

    def request(self, plan: QueryPlan, params: dict, stats: Diagnostics) -> Page:
        """Hold the lane during retries, never a database lock."""
        with self._lock:
            return self._request(plan, params, stats)

    def _request(self, plan: QueryPlan, params: dict, stats: Diagnostics) -> Page:
        for attempt in range(plan.retries + 1):
            delay = self._next - self.monotonic()
            if delay > 3600:
                raise FeedError("retry_after_exceeds_budget")
            if delay > 0:
                self.wait(delay)
            stats.requests += 1
            stats.retries += int(attempt > 0)
            self._next = self.monotonic() + max(plan.interval, 3)
            required = 0.0
            try:
                with self._client.stream(
                    "GET",
                    "https://export.arxiv.org/api/query",
                    params=params,
                    timeout=plan.timeout,
                ) as response:
                    status = response.status_code
                    if status == 200:
                        if response.headers.get("content-encoding", "identity") != "identity":
                            raise FeedError("unexpected_encoding")
                        body = bytearray()
                        for block in response.iter_bytes(chunk_size=65536):
                            if len(body) + len(block) > self.max_bytes:
                                raise FeedError("body_limit")
                            body.extend(block)
                        return parse_atom(bytes(body), self.clock(), limit=self.max_bytes)
                    code = f"http_{status}"
                    if status not in {429, 500, 502, 503, 504}:
                        raise FeedError(code)
                    required = _retry_after(
                        response.headers.get("retry-after", ""), self.clock()
                    )
            except httpx.TransportError as exc:
                code = "timeout" if isinstance(exc, httpx.TimeoutException) else "transport"
            backoff = min(60, 2 ** min(attempt, 6) + self.jitter())
            self._next = max(self._next, self.monotonic() + max(required, backoff))
            if required > 3600:
                raise FeedError("retry_after_exceeds_budget")
            if attempt == plan.retries:
                raise FeedError(code)
        raise AssertionError("invalid retry count")
