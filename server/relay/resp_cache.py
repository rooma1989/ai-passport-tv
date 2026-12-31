"""Thread-safe LRU cache for serialized, optionally gzip-compressed JSON responses.

Pure stdlib helper used by ``server/relay/web.py`` (``ManageHandler._json_cached``)
to avoid re-aggregating and re-compressing stable read-heavy JSON endpoints when
neither query parameters nor backing file mtimes have changed.
"""

from __future__ import annotations

from collections import OrderedDict
import gzip
import hashlib
import json
import threading
from typing import Callable

GZIP_MIN_BYTES = 2048


class ResponseCache:
    """Thread-safe LRU cache storing ``(raw_bytes, gzip_bytes_or_none, etag)``."""

    def __init__(self, max_entries: int = 24):
        self.max_entries = max(0, int(max_entries))
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple, tuple[bytes, bytes | None, str]] = OrderedDict()
        self._hits = 0
        self._misses = 0

    def get_or_build(self, key: tuple, builder: Callable[[], object]) -> tuple[bytes, bytes | None, str]:
        """Return cached ``(raw, gz, etag)`` or build, serialize, compress, and cache it."""
        with self._lock:
            cached = self._entries.get(key)
            if cached is not None:
                self._entries.move_to_end(key)
                self._hits += 1
                return cached

        data = builder()
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        etag = f'W/"{hashlib.sha256(raw).hexdigest()[:16]}"'
        gz: bytes | None = None
        if len(raw) >= GZIP_MIN_BYTES:
            compressed = gzip.compress(raw, compresslevel=5, mtime=0)
            if len(compressed) < len(raw):
                gz = compressed
        entry = (raw, gz, etag)

        with self._lock:
            self._misses += 1
            if self.max_entries > 0:
                self._entries[key] = entry
                self._entries.move_to_end(key)
                while len(self._entries) > self.max_entries:
                    self._entries.popitem(last=False)
        return entry

    def invalidate(self, prefix: tuple | None = None) -> int:
        """Remove all entries (when ``prefix`` is None) or those starting with ``prefix``."""
        with self._lock:
            if prefix is None:
                removed = len(self._entries)
                self._entries.clear()
                return removed
            prefix_len = len(prefix)
            doomed = [key for key in self._entries if len(key) >= prefix_len and key[:prefix_len] == prefix]
            for key in doomed:
                del self._entries[key]
            return len(doomed)

    def stats(self) -> dict[str, int]:
        """Return ``{"entries": int, "hits": int, "misses": int}``."""
        with self._lock:
            return {
                "entries": len(self._entries),
                "hits": self._hits,
                "misses": self._misses,
            }
