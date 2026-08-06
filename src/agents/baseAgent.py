"""
AbstractAgent — base class for all pipeline agents.

Enforces a consistent contract and provides shared utilities:
- Standardized execute() method signature (synchronous)
- Automatic LLM client with semantic caching
- Consolidated JSON parsing (eliminates 5 duplicates)
- Structured logging (eliminates 14 duplicated _now() helpers)
- Token tracking
- Registration via @register_agent decorator
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar, Optional

from src.core.exceptions import AgentError
from src.utils.formatting import parse_llm_json, parse_delimiter_response
from src.utils.logger import AgentLogger, dbg
from src.utils.time_helpers import (
    now,
    extract_tokens,
    token_update_for_stage,
)


class AbstractAgent(ABC):
    """
    Base class for all pipeline agents.

    Subclasses must define:
        name: str           — graph.yaml node name (e.g., "code_worker")
        stage: str          — LLM stage for config lookup (e.g., "worker")
        required_tools: list[str] — tool names validated at registration

    And implement:
        def execute(self, state: dict) -> dict
    """

    # Class-level attributes — set by subclasses
    name: ClassVar[str] = ""
    stage: ClassVar[str] = ""
    required_tools: ClassVar[list[str]] = []

    def __init__(self):
        self._logger: Optional[AgentLogger] = None

    # ── Core execution ────────────────────────────────────────────────────────

    @abstractmethod
    def execute(self, state: dict) -> dict:
        """
        Main execution method. All agents implement this synchronously.

        Args:
            state: Current pipeline state dict (PipelineState-compatible)

        Returns:
            Partial state dict with updates to merge back into pipeline state.

        Note:
            This is called synchronously by LangGraph. The outer FastAPI layer
            uses asyncio.to_thread(_graph.invoke, ...) to keep the event loop
            unblocked for SSE streaming. Individual blocking calls (subprocess,
            requests, sqlite) run in the calling thread — this is acceptable
            because the entire graph invocation is already off the event loop.
        """
        ...

    # ── LLM access ────────────────────────────────────────────────────────────

    def _get_llm(self):
        """
        Get the LLM client for this agent's stage.
        Returns a CachedLLMClient that transparently handles semantic caching.
        Local models (planning-llm, coding-llm) are cached; expert-llm bypasses.
        """
        from src.core.baseConfig import get_stage_llm_client
        return get_stage_llm_client(self.stage)

    def _get_llm_alias(self) -> str:
        """Get the resolved LLM alias for this agent's stage."""
        from src.core.baseConfig import get_stage_llm_alias
        return get_stage_llm_alias(self.stage)

    # ── Logging ───────────────────────────────────────────────────────────────

    def _get_logger(self, pipeline_id: str = "") -> AgentLogger:
        """Get or create the agent logger."""
        if self._logger is None or self._logger.pipeline_id != pipeline_id:
            self._logger = AgentLogger(self.name, pipeline_id)
        return self._logger

    def _log(self, message: str, pipeline_id: str = "") -> str:
        """Return a formatted log line with timestamp and agent name."""
        return f"[{now()}] {self.name}: {message}"

    def _dbg(self, log_events: list, pipeline_id: str, action: str,
             message: str = "", **fields) -> None:
        """Emit a debug entry."""
        dbg(log_events, pipeline_id, self.name, action, message, **fields)

    def _reasoning(self, summary: str) -> str:
        """Return a [REASONING] log line for UI visibility."""
        label = self.name.replace("_", " ").title()
        return f"[REASONING] {label}: {summary}"

    # ── JSON parsing ──────────────────────────────────────────────────────────

    def _parse_json(self, text: str) -> dict:
        """
        Parse JSON from LLM response. Handles code fences, control chars.
        Consolidates the parse_llm_json() that was duplicated in 5 agent files.
        """
        return parse_llm_json(text)

    def _parse_delimiter(self, text: str) -> dict:
        """Parse ===FILE:=== delimiter format from code worker responses."""
        return parse_delimiter_response(text)

    # ── Token tracking ────────────────────────────────────────────────────────

    def _track_tokens(self, response: Any, state: dict) -> dict:
        """
        Extract tokens from response and return partial state dict
        with updated counters routed to correct bucket (local vs expert).
        """
        input_tok, output_tok = extract_tokens(response)
        return token_update_for_stage(state, self.stage, input_tok, output_tok)

    # ── Utilities ─────────────────────────────────────────────────────────────

    @staticmethod
    def _now() -> str:
        """Current time as HH:MM:SS (for backward compat during migration)."""
        return now()