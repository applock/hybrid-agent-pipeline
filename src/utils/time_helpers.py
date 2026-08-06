"""
Time and token utility helpers — consolidates duplicated _now(), extract_tokens(),
and token_update() functions that were copy-pasted across all 14 agent files.
"""
import datetime
from typing import Any


def now() -> str:
    """Return current time as HH:MM:SS string for log messages."""
    return datetime.datetime.now().strftime("%H:%M:%S")


def now_iso() -> str:
    """Return current time as ISO 8601 string for DB/API timestamps."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def now_local_iso() -> str:
    """Return current local time as ISO string (for session timestamps)."""
    return datetime.datetime.now().isoformat(timespec="seconds")


def extract_tokens(response: Any) -> tuple[int, int]:
    """
    Extract (input_tokens, output_tokens) from a LangChain AIMessage response.
    Works with both Ollama and OpenAI-compat providers.
    Returns (0, 0) if usage metadata is unavailable.
    """
    usage = getattr(response, "usage_metadata", None)
    if usage:
        return usage.get("input_tokens", 0), usage.get("output_tokens", 0)
    rm = getattr(response, "response_metadata", {}) or {}
    tu = rm.get("token_usage", {}) or {}
    return tu.get("prompt_tokens", 0), tu.get("completion_tokens", 0)


def token_update(state: dict, input_tok: int, output_tok: int) -> dict:
    """Return a partial state dict adding local LLM token counts to running totals."""
    return {
        "total_input_tokens": state.get("total_input_tokens", 0) + input_tok,
        "total_output_tokens": state.get("total_output_tokens", 0) + output_tok,
    }


def token_update_expert(state: dict, input_tok: int, output_tok: int) -> dict:
    """Return a partial state dict adding expert-llm (Claude) token counts."""
    return {
        "expert_input_tokens": state.get("expert_input_tokens", 0) + input_tok,
        "expert_output_tokens": state.get("expert_output_tokens", 0) + output_tok,
    }


def token_update_for_stage(state: dict, stage: str, input_tok: int, output_tok: int) -> dict:
    """Route token counts to local or expert counter based on stage's runtime LLM choice."""
    from src.core.baseConfig import get_stage_llm_alias

    alias = get_stage_llm_alias(stage)
    if alias == "expert-llm":
        return token_update_expert(state, input_tok, output_tok)
    return token_update(state, input_tok, output_tok)