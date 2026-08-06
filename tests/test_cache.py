"""Tests for the caching infrastructure."""
import hashlib
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock

import numpy as np

from src.db.connection import DatabasePool
from src.cache.config_cache import ConfigCache
from src.cache.semantic_cache import SemanticCache, SIMILARITY_THRESHOLD


class TestConfigCache:
    def setup_method(self):
        """Create a temporary DB for each test."""
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._db_path = Path(self._tmp.name)
        self._db = DatabasePool(self._db_path)
        # Create the app_config table
        with self._db.transaction() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS app_config (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    updated_at TEXT
                )
            """)
            conn.execute(
                "INSERT INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                ("TEST_KEY", "test_value", "2026-01-01T00:00:00"),
            )
        self._cache = ConfigCache(db=self._db, ttl=60)

    def teardown_method(self):
        self._db.close()
        self._db_path.unlink(missing_ok=True)

    def test_get_from_db(self):
        """First read should hit DB and cache the result."""
        value = self._cache.get("TEST_KEY")
        assert value == "test_value"

    def test_get_cached(self):
        """Second read should come from cache (no DB hit)."""
        self._cache.get("TEST_KEY")  # populate cache
        # Modify DB directly (bypassing cache)
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE app_config SET value = 'modified' WHERE key = 'TEST_KEY'"
            )
        # Should still return cached value
        value = self._cache.get("TEST_KEY")
        assert value == "test_value"

    def test_get_default(self):
        """Missing key should return default."""
        value = self._cache.get("NONEXISTENT", "fallback")
        assert value == "fallback"

    def test_invalidate(self):
        """After invalidation, next read should hit DB."""
        self._cache.get("TEST_KEY")  # populate cache
        # Modify DB
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE app_config SET value = 'updated' WHERE key = 'TEST_KEY'"
            )
        # Invalidate
        self._cache.invalidate("TEST_KEY")
        # Should now read fresh from DB
        value = self._cache.get("TEST_KEY")
        assert value == "updated"

    def test_set_updates_both(self):
        """set() should update both DB and cache."""
        self._cache.set("NEW_KEY", "new_value")
        # Cache should have it
        assert self._cache.get("NEW_KEY") == "new_value"
        # DB should have it too
        row = self._db.fetchone("SELECT value FROM app_config WHERE key = ?", ("NEW_KEY",))
        assert row[0] == "new_value"

    def test_stats(self):
        """Stats should report cache size."""
        self._cache.get("TEST_KEY")
        stats = self._cache.stats
        assert stats["size"] >= 1
        assert stats["maxsize"] == 256
        assert stats["ttl"] == 60


class TestSemanticCacheScoping:
    """
    Tests that semantic cache scoping prevents cross-task/cross-repo collisions.

    Uses deterministic mock embeddings derived from text hashes to simulate
    the embedding model without requiring sentence-transformers/FAISS installed.
    """

    def setup_method(self):
        """Reset singleton for each test."""
        SemanticCache.reset_instance()
        self._cache = SemanticCache.get_instance()

    def teardown_method(self):
        SemanticCache.reset_instance()

    def _mock_embed(self, text: str) -> np.ndarray:
        """
        Deterministic mock embedding: hash the text to produce a 384-dim vector.
        Same text → same vector (high cosine similarity).
        Different text → different vector (low cosine similarity).
        """
        h = hashlib.sha256(text.encode()).digest()
        # Expand hash to 384 floats deterministically
        rng = np.random.RandomState(int.from_bytes(h[:4], 'big'))
        vec = rng.randn(384).astype(np.float32)
        # Normalize for cosine similarity
        vec = vec / np.linalg.norm(vec)
        return vec.reshape(1, -1)

    @patch.object(SemanticCache, '_embed')
    @patch.object(SemanticCache, '_get_index')
    def test_same_prompt_different_scope_no_cross_hit(self, mock_get_index, mock_embed):
        """
        Two identical prompts stored with different scopes must NOT cross-hit.
        This is the core safety property: repo A's cached diff must never be
        returned for repo B's request, even if the prompt text is identical.
        """
        import faiss

        # Setup real FAISS index
        index = faiss.IndexFlatIP(384)
        mock_get_index.return_value = index
        self._cache._entries["coding-llm"] = []

        # Mock _embed to use our deterministic function
        mock_embed.side_effect = self._mock_embed

        prompt = "Generate the Java service implementation for UOM field"

        # Store with scope A (pipeline abc123, repo sourcing-event-service)
        scope_a = "abc123:sourcing-event-service:task_hash_aaa"
        self._cache.store(prompt, "response_for_repo_A", "coding-llm", scope=scope_a)

        # Lookup with scope B (same pipeline, DIFFERENT repo)
        scope_b = "abc123:onesourcing-lib:task_hash_bbb"
        result = self._cache.lookup(prompt, "coding-llm", scope=scope_b)

        # Must NOT return repo A's response
        assert result is None, (
            f"Cross-scope collision detected! Got '{result}' but expected None. "
            f"Scope A ({scope_a}) leaked into scope B ({scope_b})."
        )

    @patch.object(SemanticCache, '_embed')
    @patch.object(SemanticCache, '_get_index')
    def test_same_prompt_same_scope_hits(self, mock_get_index, mock_embed):
        """
        Same prompt + same scope should produce a cache hit (the happy path).
        """
        import faiss

        index = faiss.IndexFlatIP(384)
        mock_get_index.return_value = index
        self._cache._entries["coding-llm"] = []

        mock_embed.side_effect = self._mock_embed

        prompt = "Generate the Java service implementation for UOM field"
        scope = "abc123:sourcing-event-service:task_hash_aaa"

        # Store
        self._cache.store(prompt, "cached_response", "coding-llm", scope=scope)

        # Lookup with SAME scope
        result = self._cache.lookup(prompt, "coding-llm", scope=scope)

        assert result == "cached_response", (
            f"Expected cache hit with same scope, got: {result}"
        )

    @patch.object(SemanticCache, '_embed')
    @patch.object(SemanticCache, '_get_index')
    def test_same_repo_different_task_no_cross_hit(self, mock_get_index, mock_embed):
        """
        Same repo but different task hash (e.g., rework iteration) must NOT cross-hit.
        This prevents overseer rework cycles from returning stale cached diffs.
        """
        import faiss

        index = faiss.IndexFlatIP(384)
        mock_get_index.return_value = index
        self._cache._entries["coding-llm"] = []

        mock_embed.side_effect = self._mock_embed

        prompt = "Implement the validation logic for publish action"

        # Store with task hash from iteration 1
        scope_iter1 = "abc123:sourcing-event-service:iteration1_hash"
        self._cache.store(prompt, "iteration_1_code", "coding-llm", scope=scope_iter1)

        # Lookup with task hash from iteration 2 (rework after overseer feedback)
        scope_iter2 = "abc123:sourcing-event-service:iteration2_hash"
        result = self._cache.lookup(prompt, "coding-llm", scope=scope_iter2)

        assert result is None, (
            f"Intra-pipeline rework collision! Got '{result}' from iteration 1 "
            f"when looking up iteration 2. Task hash scoping failed."
        )
