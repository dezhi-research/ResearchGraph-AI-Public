"""Credential-safe formatting for the project's own stderr logger."""

import logging
import re
import time
from collections.abc import Iterable
from typing import TextIO

_AUTH = re.compile(r"""(?i)\b(?:bearer|basic)\s+[^\s'",;]+""")
_FIELD = re.compile(
    r"""(?ix)(?:[\w-]*?(?:api[_-]?key|access[_-]?key|secret|token|password|passwd)"""
    r"""|authorization|cookie)["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,;}&]+)"""
)
_USERINFO = re.compile(r"(?i)(://)[^/\s@]+@")
_KEY = re.compile(r"\b(?:sk-|ghp_|github_pat_)[\w-]+")
_MASK = "[REDACTED]"
# Header values may contain several credentials separated by spaces or punctuation.
_HEADER = re.compile(
    r"""(?i)\b(?:proxy-authorization|authorization|set-cookie|cookie|"""
    r"""(?:[\w-]+[-_])?api(?:[_-]|[ \t]+)?key)["']?[ \t]*[:=][^\r\n]*"""
)


def redact(text: str) -> str:
    """Remove recognizable credentials from plain text before rendering."""
    text = _HEADER.sub(_MASK, text)
    text = _USERINFO.sub(r"\1[REDACTED]@", text)
    text = _AUTH.sub(_MASK, text)
    return _KEY.sub(_MASK, _FIELD.sub(_MASK, text))


class RedactingFormatter(logging.Formatter):
    """Redact the rendered text, including interpolated arguments and tracebacks."""

    converter = time.gmtime

    def __init__(self, secrets: Iterable[str] = ()):
        super().__init__("%(asctime)sZ %(levelname)s %(message)s", "%Y-%m-%dT%H:%M:%S")
        self.secrets = sorted(filter(None, secrets), key=len, reverse=True)

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        for value in self.secrets:
            text = text.replace(value, _MASK)
        return redact(text)


class _SafeHandler(logging.StreamHandler):
    def handleError(self, record: logging.LogRecord) -> None:
        """Never let logging's debug fallback print raw arguments to stderr."""
        try:
            self.stream.write("researchgraph: log output failed\n")
        except Exception:
            # The stream itself may be unavailable. Never re-log the record.
            return


def configure_logging(
    *, secrets: Iterable[str] = (), stream: TextIO | None = None, level: int = logging.INFO
) -> logging.Logger:
    """Configure only researchgraph, never the root logger or other applications."""
    logger = logging.getLogger("researchgraph")
    logger.propagate = False
    logger.setLevel(level)
    handler = _SafeHandler(stream)
    handler.setFormatter(RedactingFormatter(secrets))
    for existing in logger.handlers[:]:
        logger.removeHandler(existing)
        existing.close()
    logger.addHandler(handler)
    return logger
