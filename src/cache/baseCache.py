"""
Abstract cache interface — defines the contract for all cache implementations.
"""
from abc import ABC, abstractmethod
from typing import Any, Optional


class AbstractCache(ABC):
    """Base class for all cache implementations."""

    @abstractmethod
    def get(self, key: str, default: Any = None) -> Any:
        """Retrieve a value from cache. Returns default if not found or expired."""
        ...

    @abstractmethod
    def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        """Store a value in cache with optional TTL override."""
        ...

    @abstractmethod
    def invalidate(self, key: str) -> None:
        """Remove a specific key from cache."""
        ...

    @abstractmethod
    def invalidate_all(self) -> None:
        """Clear entire cache."""
        ...

    @property
    @abstractmethod
    def stats(self) -> dict:
        """Return cache statistics (hits, misses, size, etc.)."""
        ...