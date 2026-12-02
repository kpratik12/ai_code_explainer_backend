"""Level-1 cache: in-process TTL LRU in front of the SQLite lookup (level 2)."""

import time
from collections.abc import Callable

from cachetools import TTLCache

MAX_ENTRIES = 1_000


class MemoryCache[V]:
    """A bounded, expiring, process-local cache. Safe because the app is single-process."""

    def __init__(self, ttl_seconds: float, timer: Callable[[], float] = time.monotonic) -> None:
        self._entries: TTLCache[str, V] = TTLCache(
            maxsize=MAX_ENTRIES, ttl=ttl_seconds, timer=timer
        )

    def get(self, key: str) -> V | None:
        """The cached value, or None if missing or expired."""
        return self._entries.get(key)

    def set(self, key: str, value: V) -> None:
        """Store a value (evicting the least recently used entry when full)."""
        self._entries[key] = value

    def __len__(self) -> int:
        return len(self._entries)
