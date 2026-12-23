"""Publish a verified pair in a single directory rename. Never replace a report."""

import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from ..batches import FrozenBatch
from .models import ReportData, build, stamp
from .render import json_report, markdown

__all__ = ["GuardBusy", "ReportData", "build", "directory", "guard", "pair_digest", "publish"]


class GuardBusy(OSError):
    """Another process holds the requested local lock."""


def directory(root: Path, batch: FrozenBatch) -> Path:
    return root / "reports" / batch.spec.started_at.date().isoformat() / str(batch.spec.run_id)


@contextmanager
def guard(root: Path, *, history: bool = False, collection: bool = False):
    """Serialize collection, analysis or publication without holding a DB lock."""
    if history and collection:
        raise ValueError("collection lock requested twice")
    name = "history.lock" if history or collection else "publication.lock"
    with (root / "data" / name).open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise GuardBusy("Another local collection or publication is in progress") from None
        yield


def _pair(data: ReportData) -> dict[str, bytes]:
    return {"report.md": markdown(data).encode(), "report.json": json_report(data).encode()}


def pair_digest(contents: dict[str, bytes]) -> str:
    """Hash the two published report files in their canonical order."""
    return hashlib.sha256(
        b"\0".join(contents[name] for name in ("report.md", "report.json"))
    ).hexdigest()


def _verify(folder: Path, data: ReportData) -> str:
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("invalid directory")
    expected = _pair(data)
    if {p.name for p in folder.iterdir()} != set(expected):
        raise ValueError("incomplete or conflicting report")
    for name, content in expected.items():
        path = folder / name
        if not path.is_file() or path.is_symlink() or path.read_bytes() != content:
            raise ValueError("report differs from frozen data")
    return pair_digest(expected)


def publish(
    folder: Path, data: ReportData, *, reported: bool, digest: str | None
) -> tuple[ReportData, str]:
    """Return the exact data verified against both files and the pair's digest."""
    if any(
        p.is_symlink() or p.resolve() != p
        for p in (folder.parent.parent, folder.parent, folder)
    ):
        raise ValueError("unsafe report path")
    if folder.exists():
        path = folder / "report.json"
        if not path.is_file() or path.is_symlink():
            raise ValueError("missing manifest")
        original = json.loads(path.read_bytes())["generated_at"]
        when = datetime.fromisoformat(original)
        if stamp(when) != original:
            raise ValueError("invalid generation time")
        data = replace(data, generated_at=original)
        actual = _verify(folder, data)
        if reported and digest != actual:
            raise ValueError("published report changed")
        return data, actual
    if reported:
        raise FileNotFoundError("published files missing")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder.parent, prefix=".building-") as temp:
        stage = Path(temp)
        for name, content in _pair(data).items():
            (stage / name).write_bytes(content)
        actual = _verify(stage, data)
        if folder.exists() or folder.is_symlink():
            raise FileExistsError("report path occupied")
        stage.rename(folder)
    return data, actual
