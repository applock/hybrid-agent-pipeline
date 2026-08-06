"""
Agent: PlanningApproval — Pre-worker human gate. No LLM call.

Pauses the pipeline AFTER feasibility scanning and task planning, BEFORE code workers start.

Migrated from: pipeline/agents/planning_approval.py
"""
from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent

MAX_PLAN_ITERATIONS = 3


@register_agent("planning_approval")
class PlanningApprovalAgent(AbstractAgent):
    """Human gate — pauses pipeline for user approval of the technical plan."""

    name = "planning_approval"
    stage = ""  # No LLM call
    required_tools = []

    def execute(self, state: dict) -> dict:
        if state.get("plan_approved"):
            return {
                "status": "running",
                "plan_approved": True,
                "plan_feedback": "",
                "log_events": [self._log("plan approved — starting code workers")],
            }

        if state.get("plan_feedback"):
            iteration = state.get("plan_approval_iteration", 0)
            if iteration >= MAX_PLAN_ITERATIONS:
                return {
                    "status": "needs_review",
                    "log_events": [self._log("max re-plan iterations reached — escalating")],
                }
            return {
                "status": "running",
                "plan_approved": False,
                "log_events": [self._log("plan feedback received — re-planning")],
            }

        return {
            "status": "awaiting_plan_approval",
            "log_events": [self._log("waiting for user to review the plan")],
        }


def decide(state: dict) -> str:
    """Conditional edge router for planning_approval."""
    if state.get("status") == "needs_review":
        return "escalate"
    if state.get("plan_feedback") and not state.get("plan_approved"):
        return "replan"
    return "proceed"


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = PlanningApprovalAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)