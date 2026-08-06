"""
Configuration layer — replaces the old config.py with proper caching and separation.

Two classes:
- Settings: immutable after startup (model URLs, repo paths, etc.)
- RuntimeConfig: live from DB with TTL caching (stage LLM selection, thresholds)

All config reads go through the ConfigCache (30s TTL) instead of opening
a new SQLite connection on every access.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from src.cache.config_cache import ConfigCache, get_config_cache
from src.db.connection import DatabasePool, get_db


def _cfg(key: str, default: str = "") -> str:
    """
    Read a config value — uses cache if DB exists, else falls back to env/default.
    This is the drop-in replacement for the old config._cfg() function.
    """
    # Try DB cache first (only if sessions.db exists)
    db_path = Path(__file__).parent.parent.parent / "sessions.db"
    if db_path.exists():
        try:
            cache = get_config_cache()
            value = cache.get(key, "")
            if value:
                return value
        except Exception:
            pass
    # Fallback to environment variable
    return os.getenv(key, default)


# ── Settings (immutable after startup) ────────────────────────────────────────


class Settings:
    """
    Immutable settings loaded once at startup.
    These don't change during runtime — restart required to pick up changes.
    """

    def __init__(self):
        self.LITELLM_BASE_URL = _cfg("LITELLM_BASE_URL", "http://localhost:4000/v1")
        self.LITELLM_API_KEY = os.getenv("LITELLM_API_KEY", "local")

        self.LOCAL_DEV_CODE_BASE = Path(
            _cfg("LOCAL_DEV_CODE_BASE", str(Path.home() / "nexusdev"))
        ).expanduser()

        self.WORKTREE_BASE = Path(
            _cfg("WORKTREE_BASE", "/tmp/agent-worktrees")
        ).expanduser()

        self.JIRA_URL = _cfg("JIRA_URL", "")
        self.JIRA_USER = _cfg("JIRA_USER", "")
        self.JIRA_TOKEN = _cfg("JIRA_TOKEN", "")
        self.MCP_JIRA_PORT = int(os.getenv("MCP_JIRA_PORT", "3001"))
        self.JIRA_BACKEND = _cfg("JIRA_BACKEND", "mcp")

        self.HAI_BASE_URL = _cfg("HAI_BASE_URL", "http://localhost:6655/anthropic/")
        self.HAI_API_KEY = _cfg("HAI_API_KEY", "")

        self.DEBUG_MODE = _cfg("DEBUG_MODE", "false").lower() in ("true", "1", "yes")

        # Model config
        self._litellm_names = self._read_litellm_model_names()
        self.MODEL_CONFIG = {
            "planning-llm": {
                "model": "planning-llm",
                "model_name": self._litellm_names.get("planning-llm", "planning-llm"),
                "base_url": self.LITELLM_BASE_URL,
                "api_key": self.LITELLM_API_KEY,
                "temperature": 0.1,
            },
            "coding-llm": {
                "model": "coding-llm",
                "model_name": self._litellm_names.get("coding-llm", "coding-llm"),
                "base_url": self.LITELLM_BASE_URL,
                "api_key": self.LITELLM_API_KEY,
                "temperature": 0.05,
            },
            "expert-llm": {
                "model": "expert-llm",
                "model_name": self._litellm_names.get("expert-llm", "expert-llm"),
                "base_url": self.LITELLM_BASE_URL,
                "api_key": self.LITELLM_API_KEY,
                "temperature": 0.1,
            },
        }

    def _read_litellm_model_names(self) -> dict:
        """Parse config/litellm.yaml to get real model name per alias."""
        try:
            import yaml
            p = Path(__file__).parent.parent.parent / "config" / "litellm.yaml"
            data = yaml.safe_load(p.read_text())
            result = {}
            for entry in data.get("model_list", []):
                alias = entry.get("model_name", "")
                m = entry.get("litellm_params", {}).get("model", "")
                display = m.split("/", 1)[-1] if "/" in m else m
                if alias and display and alias not in result:
                    result[alias] = display
            return result
        except Exception:
            return {}

    def get_repo_list(self) -> list[dict]:
        """Return list of repos from DB: [{name, path}]."""
        raw = _cfg("REPO_LIST", "")
        if raw:
            try:
                return json.loads(raw)
            except Exception:
                pass
        base = self.LOCAL_DEV_CODE_BASE
        return [
            {"name": n, "path": str(base / n)}
            for n in [
                "sourcing-event-service", "onesourcing-lib", "sourcing-event-ui",
                "sourcing-supplier-ui", "sourcing-template-ui",
            ]
        ]

    def get_active_repos(self) -> set[str]:
        """Return set of active repo names."""
        raw = _cfg("ACTIVE_REPOS", "")
        if raw:
            try:
                return set(json.loads(raw))
            except Exception:
                pass
        return {r["name"] for r in self.get_repo_list()}

    @property
    def LOCAL_DEV_REPOS(self) -> dict[str, Path]:
        """Built from DB REPO_LIST."""
        return {
            r["name"]: Path(r["path"]).expanduser()
            for r in self.get_repo_list()
        }

    @property
    def ACTIVE_REPOS(self) -> set[str]:
        return self.get_active_repos()


# ── Runtime Config (live from DB with caching) ────────────────────────────────


def get_runtime_config(key: str, default: str = "") -> str:
    """Read a runtime config value (cached, 30s TTL)."""
    return _cfg(key, default)


def get_stage_llm_alias(stage: str) -> str:
    """
    Return the MODEL_CONFIG alias for a stage based on DB config.
    Reads from cache at call time so Pro tab changes take effect immediately.
    """
    stage_key = {
        "planner": "STAGE_LLM_PLANNER",
        "worker": "STAGE_LLM_WORKER",
        "tester": "STAGE_LLM_TESTER",
        "overseer": "STAGE_LLM_OVERSEER",
        "reviewer": "STAGE_LLM_REVIEWER",
    }.get(stage)

    if not stage_key:
        return _STAGE_LOCAL_ALIAS.get(stage, "planning-llm")

    choice = _cfg(
        stage_key,
        {"planner": "local", "worker": "local", "tester": "local",
         "overseer": "expert", "reviewer": "expert"}.get(stage, "local"),
    )

    if choice == "expert":
        return "expert-llm"
    return _STAGE_LOCAL_ALIAS.get(stage, "planning-llm")


def get_stage_llm_client(stage: str):
    """Return a ChatOpenAI instance for the given stage, with semantic cache wrapping."""
    from langchain_openai import ChatOpenAI

    alias = get_stage_llm_alias(stage)
    settings = get_settings()
    llm = ChatOpenAI(**settings.MODEL_CONFIG[alias])
    return CachedLLMClient(llm, alias)


# Local fallback alias per stage when choice == "local"
_STAGE_LOCAL_ALIAS = {
    "planner": "planning-llm",
    "worker": "coding-llm",
    "tester": "planning-llm",
    "overseer": "planning-llm",
    "reviewer": "coding-llm",
}


# ── Cached LLM Client ─────────────────────────────────────────────────────────


class CachedLLMClient:
    """
    Wrapper around ChatOpenAI that integrates semantic caching.
    Transparent to callers — they call .invoke() as normal.
    Expert-llm calls bypass the cache automatically.
    """

    def __init__(self, llm, model_alias: str):
        self._llm = llm
        self._model_alias = model_alias

    def invoke(self, messages, **kwargs):
        """
        Invoke the LLM with semantic cache check.
        On cache hit: returns a mock response with cached content.
        On cache miss: calls real LLM, caches result, returns response.
        """
        from src.cache.semantic_cache import get_semantic_cache

        cache = get_semantic_cache()

        # Build prompt text for cache lookup (concatenate all message contents)
        prompt_text = self._messages_to_text(messages)

        # Check cache (returns None for expert-llm automatically)
        cached_response = cache.lookup(prompt_text, self._model_alias)
        if cached_response is not None:
            return _MockAIMessage(cached_response)

        # Cache miss — call real LLM
        response = self._llm.invoke(messages, **kwargs)

        # Store in cache (no-op for expert-llm)
        if response and hasattr(response, "content") and response.content:
            cache.store(prompt_text, response.content, self._model_alias)

        return response

    def with_structured_output(self, schema):
        """Pass through to underlying LLM (no caching for structured output)."""
        return self._llm.with_structured_output(schema)

    def _messages_to_text(self, messages) -> str:
        """Convert message list to a single text string for embedding."""
        parts = []
        for msg in messages:
            if isinstance(msg, dict):
                parts.append(msg.get("content", ""))
            elif hasattr(msg, "content"):
                parts.append(msg.content)
        return "\n".join(parts)

    @property
    def model_alias(self) -> str:
        return self._model_alias


class _MockAIMessage:
    """Minimal mock of LangChain AIMessage for cache hits."""

    def __init__(self, content: str):
        self.content = content
        self.usage_metadata = {"input_tokens": 0, "output_tokens": 0}
        self.response_metadata = {}


# ── Singleton Settings ────────────────────────────────────────────────────────

_settings_instance: Optional[Settings] = None


def get_settings() -> Settings:
    """Get or create the global Settings instance."""
    global _settings_instance
    if _settings_instance is None:
        _settings_instance = Settings()
    return _settings_instance


def reset_settings() -> None:
    """Reset settings (for testing or config reload)."""
    global _settings_instance
    _settings_instance = None