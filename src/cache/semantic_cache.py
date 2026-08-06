"""
Tier 1: Application-Level Semantic Cache for local LLM calls.

Uses sentence-transformers for embedding and FAISS for vector similarity search.
Returns cached responses for semantically equivalent prompts (cosine sim ≥ 0.92).

Key design decisions:
- Separate FAISS indices per model alias (planning-llm, coding-llm)
- Expert-llm (Claude) calls are NEVER cached
- TTL: 24h for planning-llm, 12h for coding-llm
- Max 10,000 entries per model (FIFO eviction)
- Cache is in-memory (lost on restart) — acceptable for local LLM responses
"""
from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

logger = logging.getLogger(__name__)

# ── Configuration ─────────────────────────────────────────────────────────────

SIMILARITY_THRESHOLD = 0.92
MAX_ENTRIES_PER_MODEL = 10_000
TTL_SECONDS = {
    "planning-llm": 86400,  # 24 hours
    "coding-llm": 43200,    # 12 hours
}
DEFAULT_TTL = 86400  # 24 hours fallback

# Models that should NEVER be cached
CACHE_BYPASS_MODELS = {"expert-llm"}

# Embedding model (loaded lazily on first use)
EMBEDDING_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"


@dataclass
class CacheEntry:
    """A single cached LLM response."""
    prompt_hash: str
    embedding: np.ndarray
    response_text: str
    model_alias: str
    created_at: float
    hit_count: int = 0
    ttl: int = DEFAULT_TTL

    @property
    def is_expired(self) -> bool:
        return time.time() - self.created_at > self.ttl


class SemanticCache:
    """
    FAISS-based semantic cache for LLM responses.

    Usage:
        cache = SemanticCache.get_instance()
        # Check cache before LLM call
        cached = cache.lookup(prompt_text, model_alias="planning-llm")
        if cached:
            return cached  # <10ms, zero GPU
        # On cache miss, call LLM then store
        response = llm.invoke(messages)
        cache.store(prompt_text, response.content, model_alias="planning-llm")
    """

    _instance: Optional["SemanticCache"] = None
    _embedding_model: Any = None

    def __init__(self):
        self._indices: dict[str, Any] = {}  # model_alias → FAISS index
        self._entries: dict[str, list[CacheEntry]] = {}  # model_alias → entries list
        self._stats = {"hits": 0, "misses": 0, "stores": 0, "evictions": 0}

    @classmethod
    def get_instance(cls) -> "SemanticCache":
        """Get or create the singleton semantic cache."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Reset singleton (for testing)."""
        cls._instance = None
        cls._embedding_model = None

    def _get_embedding_model(self):
        """Lazy-load the embedding model on first use."""
        if SemanticCache._embedding_model is None:
            try:
                from sentence_transformers import SentenceTransformer
                SemanticCache._embedding_model = SentenceTransformer(EMBEDDING_MODEL_NAME)
                logger.info(f"Loaded embedding model: {EMBEDDING_MODEL_NAME}")
            except ImportError:
                logger.warning(
                    "sentence-transformers not installed — semantic cache disabled. "
                    "Install with: pip install sentence-transformers"
                )
                return None
            except Exception as e:
                logger.error(f"Failed to load embedding model: {e}")
                return None
        return SemanticCache._embedding_model

    def _get_index(self, model_alias: str):
        """Get or create FAISS index for a model alias."""
        if model_alias not in self._indices:
            try:
                import faiss
                # Inner product index (for cosine similarity with normalized vectors)
                dim = 384  # all-MiniLM-L6-v2 output dimension
                self._indices[model_alias] = faiss.IndexFlatIP(dim)
                self._entries[model_alias] = []
            except ImportError:
                logger.warning(
                    "faiss-cpu not installed — semantic cache disabled. "
                    "Install with: pip install faiss-cpu"
                )
                return None
        return self._indices[model_alias]

    def _embed(self, text: str) -> Optional[np.ndarray]:
        """Embed text using the sentence transformer model."""
        model = self._get_embedding_model()
        if model is None:
            return None
        try:
            embedding = model.encode(text, normalize_embeddings=True)
            return embedding.astype(np.float32).reshape(1, -1)
        except Exception as e:
            logger.debug(f"Embedding failed: {e}")
            return None

    def _prompt_hash(self, prompt: str) -> str:
        """Create a hash of the prompt for exact-match deduplication."""
        return hashlib.sha256(prompt.encode()).hexdigest()[:16]

    def should_cache(self, model_alias: str) -> bool:
        """Check if this model's responses should be cached."""
        return model_alias not in CACHE_BYPASS_MODELS

    def lookup(self, prompt: str, model_alias: str, scope: str = "") -> Optional[str]:
        """
        Look up a semantically similar prompt in the cache.

        Args:
            prompt: The LLM prompt text
            model_alias: Which model (planning-llm, coding-llm, etc.)
            scope: Scoping key to prevent cross-task/cross-repo collisions.
                   Format: "{pipeline_id}:{repo_name}:{task_hash}"
                   When provided, the scope is prepended to the prompt before
                   embedding, ensuring that identical prompts for different
                   tasks/repos produce different embeddings and cannot cross-hit.

        Returns the cached response text if found (similarity ≥ threshold),
        or None on cache miss.
        """
        if not self.should_cache(model_alias):
            return None

        index = self._get_index(model_alias)
        if index is None or index.ntotal == 0:
            self._stats["misses"] += 1
            return None

        # Prepend scope to prompt before embedding — prevents cross-task collisions
        scoped_text = f"[SCOPE:{scope}]\n{prompt}" if scope else prompt
        embedding = self._embed(scoped_text)
        if embedding is None:
            self._stats["misses"] += 1
            return None

        # Search for nearest neighbor
        scores, indices = index.search(embedding, 1)
        if len(scores) == 0 or len(indices) == 0:
            self._stats["misses"] += 1
            return None

        best_score = float(scores[0][0])
        best_idx = int(indices[0][0])

        if best_score >= SIMILARITY_THRESHOLD:
            entries = self._entries.get(model_alias, [])
            if best_idx < len(entries):
                entry = entries[best_idx]
                # Check TTL
                if entry.is_expired:
                    self._stats["misses"] += 1
                    return None
                entry.hit_count += 1
                self._stats["hits"] += 1
                logger.debug(
                    f"Semantic cache HIT: model={model_alias}, "
                    f"score={best_score:.4f}, hits={entry.hit_count}"
                )
                return entry.response_text

        self._stats["misses"] += 1
        return None

    def store(self, prompt: str, response: str, model_alias: str, scope: str = "") -> None:
        """
        Store a prompt-response pair in the cache.
        Handles FIFO eviction when max entries reached.

        Args:
            prompt: The LLM prompt text
            response: The LLM response to cache
            model_alias: Which model (planning-llm, coding-llm, etc.)
            scope: Scoping key — must match what's passed to lookup().
                   Format: "{pipeline_id}:{repo_name}:{task_hash}"
        """
        if not self.should_cache(model_alias):
            return

        index = self._get_index(model_alias)
        if index is None:
            return

        # Prepend scope to prompt before embedding — must match lookup()
        scoped_text = f"[SCOPE:{scope}]\n{prompt}" if scope else prompt
        embedding = self._embed(scoped_text)
        if embedding is None:
            return

        entries = self._entries.setdefault(model_alias, [])

        # FIFO eviction if at capacity
        if len(entries) >= MAX_ENTRIES_PER_MODEL:
            self._evict_oldest(model_alias)

        # Create entry
        ttl = TTL_SECONDS.get(model_alias, DEFAULT_TTL)
        entry = CacheEntry(
            prompt_hash=self._prompt_hash(prompt),
            embedding=embedding.flatten(),
            response_text=response,
            model_alias=model_alias,
            created_at=time.time(),
            ttl=ttl,
        )

        # Add to FAISS index and entries list
        index.add(embedding)
        entries.append(entry)
        self._stats["stores"] += 1

    def _evict_oldest(self, model_alias: str) -> None:
        """Remove the oldest entry (FIFO eviction)."""
        entries = self._entries.get(model_alias, [])
        if not entries:
            return

        # Rebuild index without the first entry
        entries.pop(0)
        self._rebuild_index(model_alias)
        self._stats["evictions"] += 1

    def _rebuild_index(self, model_alias: str) -> None:
        """Rebuild FAISS index from current entries."""
        try:
            import faiss
            entries = self._entries.get(model_alias, [])
            dim = 384
            new_index = faiss.IndexFlatIP(dim)
            if entries:
                vectors = np.array([e.embedding for e in entries], dtype=np.float32)
                new_index.add(vectors)
            self._indices[model_alias] = new_index
        except ImportError:
            pass

    def clear(self, model_alias: Optional[str] = None) -> None:
        """Clear cache for a specific model or all models."""
        if model_alias:
            if model_alias in self._indices:
                self._indices[model_alias].reset()
            self._entries.pop(model_alias, None)
        else:
            self._indices.clear()
            self._entries.clear()

    @property
    def stats(self) -> dict:
        """Return cache statistics."""
        total = self._stats["hits"] + self._stats["misses"]
        hit_rate = self._stats["hits"] / total if total > 0 else 0.0
        entries_count = sum(len(e) for e in self._entries.values())
        return {
            **self._stats,
            "hit_rate": round(hit_rate, 4),
            "entries_count": entries_count,
            "models_cached": list(self._entries.keys()),
        }


# ── Module-level convenience ──────────────────────────────────────────────────


def get_semantic_cache() -> SemanticCache:
    """Get the global semantic cache instance."""
    return SemanticCache.get_instance()