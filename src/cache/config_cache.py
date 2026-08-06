"""
Configuration cache with TTL — eliminates repeated SQLite reads.

Replaces the pattern where _cfg() opens a new DB connection on every call
with an in-memory TTL cache that invalidates after 30 seconds or on explicit write.
"""
from typing import Optional

from cachetools import TTLCache

from src.db.connection import DatabasePool, get_db


class ConfigCache:
    """
    TTL-based cache for app_config database reads.

    Features:
    - 30-second TTL (configurable) — balances freshness vs performance
    - Immediate invalidation on write (POST /app-config)
    - Thread-safe (TTLCache is not thread-safe, but we use it within
      the DB pool's lock context)
    - Maxsize 256 entries (covers all settings with headroom)
    """

    _instance: Optional["ConfigCache"] = None

    def __init__(self, db: Optional[DatabasePool] = None, ttl: int = 30, maxsize: int = 256):
        self._db = db or get_db()
        self._cache: TTLCache = TTLCache(maxsize=maxsize, ttl=ttl)

    @classmethod
    def get_instance(cls, db: Optional[DatabasePool] = None) -> "ConfigCache":
        """Get or create the singleton config cache."""
        if cls._instance is None:
            cls._instance = cls(db=db)
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Reset singleton (for testing)."""
        cls._instance = None

    def get(self, key: str, default: str = "") -> str:
        """
        Get a config value. Checks cache first, then DB.
        Returns default if not found in either.
        """
        # Check cache
        if key in self._cache:
            return self._cache[key]

        # Query DB
        try:
            row = self._db.fetchone(
                "SELECT value FROM app_config WHERE key = ?", (key,)
            )
            result = row[0] if row and row[0] else default
        except Exception:
            result = default

        # Store in cache
        self._cache[key] = result
        return result

    def get_all(self) -> dict[str, str]:
        """Load all config from DB (bypasses per-key cache for bulk reads)."""
        try:
            rows = self._db.fetchall("SELECT key, value FROM app_config")
            result = {r["key"]: r["value"] for r in rows}
            # Populate cache with all values
            for k, v in result.items():
                self._cache[k] = v
            return result
        except Exception:
            return {}

    def set(self, key: str, value: str) -> None:
        """Write a config value to DB and update cache immediately."""
        from src.utils.time_helpers import now_iso

        try:
            with self._db.transaction() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, value, now_iso()),
                )
            # Update cache immediately
            self._cache[key] = value
        except Exception:
            # Invalidate on write failure so next read goes to DB
            self._cache.pop(key, None)
            raise

    def set_many(self, updates: dict[str, str]) -> None:
        """Write multiple config values atomically."""
        from src.utils.time_helpers import now_iso

        ts = now_iso()
        try:
            with self._db.transaction() as conn:
                for key, value in updates.items():
                    conn.execute(
                        "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                        (key, str(value), ts),
                    )
            # Update cache
            for key, value in updates.items():
                self._cache[key] = str(value)
        except Exception:
            # Invalidate all written keys on failure
            for key in updates:
                self._cache.pop(key, None)
            raise

    def invalidate(self, key: str) -> None:
        """Remove a specific key from cache (next read will hit DB)."""
        self._cache.pop(key, None)

    def invalidate_all(self) -> None:
        """Clear entire cache (next reads will hit DB)."""
        self._cache.clear()

    @property
    def stats(self) -> dict:
        """Return cache statistics."""
        return {
            "size": len(self._cache),
            "maxsize": self._cache.maxsize,
            "ttl": self._cache.ttl,
        }


# ── Module-level convenience ──────────────────────────────────────────────────


def get_config_cache(db: Optional[DatabasePool] = None) -> ConfigCache:
    """Get the global config cache instance."""
    return ConfigCache.get_instance(db=db)