"""
Agent: RequirementsApproval — Human-in-the-loop gate. No LLM call.

With interrupt_before=["requirements_approval"] in graph_loader.py, LangGraph
pauses BEFORE this node executes and waits for the graph to be resumed.

Migrated from: pipeline/agents/requirements_approval.py
"""
from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent

MAX_APPROVAL_ITERATIONS = 5


@register_agent("requirements_approval")
class RequirementsApprovalAgent(AbstractAgent):
    """Human gate — pauses pipeline for user approval of parsed requirements."""

    name = "requirements_approval"
    stage = ""  # No LLM call
    required_tools = []

    def execute(self, state: dict) -> dict:
        if state.get("requirements_approved"):
            return {
                "status": "running",
                "log_events": [self._log("approved — proceeding to feasibility scan")],
            }

        if state.get("approval_feedback"):
            iteration = state.get("approval_iteration", 0)
            if iteration >= MAX_APPROVAL_ITERATIONS:
                return {
                    "status": "needs_review",
                    "log_events": [self._log("max feedback iterations reached")],
                }
            return {
                "status": "running",
                "log_events": [self._log("feedback received — re-parsing")],
            }

        return {
            "status": "awaiting_approval",
            "log_events": [self._log("waiting for user approval")],
        }


def decide(state: dict) -> str:
    """Conditional edge router for requirements_approval."""
    if state.get("requirements_approved"):
        return "proceed"
    if state.get("approval_feedback"):
        return "rework_jira" if state.get("input_mode") == "jira" else "rework_text"
    return "proceed"


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = RequirementsApprovalAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)