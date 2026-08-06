"""
Input Router — reads input_mode and routes to the correct parser.
No LLM call. Pure state routing.

Migrated from: pipeline/agents/input_router.py
"""
from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent


@register_agent("input_router")
class InputRouterAgent(AbstractAgent):
    """Routes pipeline to jira_parser or plain_text_input based on input_mode."""

    name = "input_router"
    stage = ""  # No LLM call
    required_tools = []

    def execute(self, state: dict) -> dict:
        mode = state.get("input_mode", "jira")
        return {
            "status": "running",
            "log_events": [self._log(f"mode={mode}")],
        }


def decide(state: dict) -> str:
    """Conditional edge router — returns 'text' or 'jira'."""
    return "text" if state.get("input_mode") == "text" else "jira"


# ── Backward-compatible run() function for graph.yaml dotpath resolution ──────
_agent = InputRouterAgent()


def run(state: dict) -> dict:
    """Shim for graph.yaml: pipeline.agents.input_router.run"""
    return _agent.execute(state)