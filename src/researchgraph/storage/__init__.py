"""Storage interface and local implementation."""

from .repository import Repository
from .sqlite import SQLiteRepository

__all__ = ["Repository", "SQLiteRepository"]
