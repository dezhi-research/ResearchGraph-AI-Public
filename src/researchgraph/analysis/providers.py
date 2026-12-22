"""No automatic HTTP retries, redirects, ambient proxy configuration or tool calls."""

import os
from collections.abc import Callable
from typing import Protocol

import httpx

from ..config import LLM
from .contracts import FINISH_REASONS, AnalysisRequest, Reply, canonical
from .evidence import strict_json

DEFAULT = "https://api.openai.com/v1"


class LLMProvider(Protocol):
    def estimate(self, request: AnalysisRequest) -> int | None:
        """Upper bound on input tokens including framing, or None if unknown."""
        ...

    def generate(self, request: AnalysisRequest) -> Reply: ...


class Refused(Exception):
    """A definite pre-send failure or rejection, safe to classify locally."""


class Retryable(Refused):
    """Request was not accepted. Retry only through another budget reservation."""


class InvalidReply(Exception):
    """A definite response that cannot be used."""


def byte_bound(request: AnalysisRequest) -> int:
    """For byte-fallback tokenizers with at most 128 extra framing tokens."""
    return len(request.body) + 128


def _default_key(endpoint: str) -> str | None:
    if endpoint == DEFAULT:
        return os.getenv("OPENAI_API_KEY")
    return None


def _decode(status: int, body: bytearray, key: str) -> Reply:
    """Preserve usage even when a response cannot be accepted. Never log its text."""
    try:
        payload = strict_json(body.decode("utf-8"))
    except (ValueError, RecursionError):
        payload = None
    usage = payload.get("usage") if isinstance(payload, dict) else None
    counts = (
        {k: usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
        if isinstance(usage, dict)
        else {}
    )
    if status != 200:
        failure = (
            "retryable"
            if status == 429
            else "refused"
            if 300 <= status < 500
            else "outcome_unknown"
        )
        return Reply(None, failure=failure, error="http_error", **counts)
    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return Reply(None, error="invalid_envelope", **counts)
    choice = choices[0]
    finish = choice.get("finish_reason")
    if finish is not None and finish not in FINISH_REASONS:
        finish = "other"

    def reject(error: str) -> Reply:
        return Reply(None, finish_reason=finish, error=error, **counts)

    # A truncated message can happen to be syntactically valid JSON.
    if finish == "length":
        return reject("output_truncated")
    if finish == "content_filter":
        return reject("content_filtered")
    if finish in ("tool_calls", "function_call"):
        return reject("tool_request")
    if finish not in (None, "stop"):
        return reject("unsupported_finish")
    message = choice.get("message")
    if not isinstance(message, dict):
        return reject("invalid_envelope")
    if message.get("tool_calls") or message.get("function_call"):
        return reject("tool_request")
    if message.get("refusal"):
        return reject("model_refusal")
    content = message.get("content")
    if content is None or (isinstance(content, str) and not content.strip()):
        return reject("empty_content")
    if not isinstance(content, str):
        return reject("invalid_envelope")
    try:
        decoded = canonical(strict_json(content))
        decoded.encode("utf-8")
    except (ValueError, TypeError, RecursionError):
        return reject("invalid_json")
    if key in content or key in decoded or "authorization:" in decoded.casefold():
        return reject("unsafe_content")
    return Reply(content, finish_reason=finish, **counts)


class ChatCompletions:
    """Bind current authorization to a specific provider, model and endpoint."""

    def __init__(
        self,
        current: LLM,
        *,
        transport: httpx.BaseTransport | None = None,
        credentials: Callable[[str], str | None] = _default_key,
        estimator: Callable[[AnalysisRequest], int | None] | None = None,
    ):
        self.current = LLM.model_validate(current.model_dump(mode="json"))
        self.transport = transport
        self.credentials = credentials
        self.estimator = estimator

    def estimate(self, request: AnalysisRequest) -> int | None:
        # Unknown tokenizers need an explicit, suitable upper bound.
        if self.estimator:
            return self.estimator(request)
        if request.provider == "deepseek":
            return byte_bound(request)
        if (
            request.endpoint == DEFAULT
            and request.provider == "openai"
            and request.model in {"gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini"}
        ):
            return byte_bound(request)
        return None

    def generate(self, request: AnalysisRequest) -> Reply:
        cfg = self.current
        if (
            not cfg.enabled
            or request.endpoint != str(cfg.base_url).rstrip("/")
            or cfg.provider != request.provider
            or cfg.model != request.model
            or (self.credentials is _default_key and cfg.provider not in {"openai", "deepseek"})
        ):
            raise Refused
        try:
            if cfg.provider == "deepseek" and self.credentials is _default_key:
                if request.endpoint != "https://api.deepseek.com":
                    raise Refused
                key = os.getenv("DEEPSEEK_API_KEY")
            else:
                key = self.credentials(request.endpoint)
        except Exception:
            raise Refused from None
        if not key:
            raise Refused
        with httpx.Client(
            transport=self.transport,
            trust_env=False,
            follow_redirects=False,
            timeout=request.timeout,
        ) as client:
            try:
                with client.stream(
                    "POST",
                    request.endpoint + "/chat/completions",
                    headers={
                        "Authorization": "Bearer " + key,
                        "Content-Type": "application/json",
                        "Accept-Encoding": "identity",
                    },
                    content=request.body,
                ) as response:
                    if response.headers.get("content-encoding", "identity") != "identity":
                        return Reply(None, error="unexpected_encoding")
                    body = bytearray()
                    for chunk in response.iter_bytes(chunk_size=65536):
                        body.extend(chunk)
                        if len(body) > 2_000_000:
                            return Reply(None, error="response_too_large")
            except (httpx.ConnectError, httpx.ConnectTimeout):
                raise Retryable from None
        return _decode(response.status_code, body, key)
