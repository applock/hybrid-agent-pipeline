"""
Agent: Overseer / Quality Judge
Evaluates whether code changes and test results satisfy the original ACs.
Uses expert model (Claude via hai) for highest-quality evaluation.

Migrated from: pipeline/agents/overseer.py
Bug fix: None needed (original was clean)
"""
import json
import time

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent

MAX_OVERSEER_ITERATIONS = 3  # fallback, read from config at runtime

_SYSTEM = """You are a senior engineering lead doing a quality gate review.
Given the original Jira acceptance criteria, code diffs, and test results, evaluate quality.

Respond ONLY with valid JSON:
{
  "quality_score": 0.0,
  "criteria_met": ["AC1 fully met", "AC2 partially met"],
  "criteria_missed": ["AC3 not addressed — no validation for edge case X"],
  "code_issues": ["SourcingEventItemsDraftHandler: missing null check on line 42"],
  "test_issues": ["No test for the error case in feasibility_scanner"],
  "verdict": "done|rework",
  "rework_instructions": "Specific instructions for what to fix in the next iteration"
}

Score guide: 1.0 = all ACs met, tests pass, no issues; 0.0 = nothing works.
Be strict — partial implementations should score below 0.7."""


@register_agent("overseer")
class OverseerAgent(AbstractAgent):
    """Quality gate — evaluates implementation against acceptance criteria."""

    name = "overseer"
    stage = "overseer"
    required_tools = []

    def execute(self, state: dict) -> dict:
        from src.core.baseConfig import get_runtime_config
        from src.tools.context_tools import append_session_file

        QUALITY_THRESHOLD = float(get_runtime_config("QUALITY_THRESHOLD", "0.85"))
        max_iterations = int(get_runtime_config("MAX_OVERSEER_ITERATIONS", "3"))

        iteration = state.get("iteration_count", 1)
        pipeline_id = state.get("pipeline_id", "unknown")
        llm_alias = self._get_llm_alias()
        llm = self._get_llm()

        log = [self._log(f"── QUALITY GATE (iteration {iteration}/{max_iterations}) ──")]
        log.append(self._log(f"using {llm_alias}"))
        self._dbg(log, pipeline_id, "llm_resolved", alias=llm_alias, stage="overseer")

        # Summarise inputs
        repos_with_diffs = list(state.get("code_diffs", {}).keys())
        test_results = state.get("test_results", {})
        all_tests_passed = all(v.get("passed", False) for v in test_results.values())

        log.append(self._log(f"repos with code diffs: {repos_with_diffs}"))
        log.append(self._log(f"all tests passed: {all_tests_passed}"))

        test_summary = {
            repo: {"passed": v["passed"], "tail": v["output"][-500:]}
            for repo, v in test_results.items()
        }

        prompt = f"""Ticket: {state.get('jira_ticket_id', 'N/A')}
Summary: {state['ticket_data'].get('summary', '')}

Acceptance Criteria:
{json.dumps(state['ticket_data'].get('acceptance_criteria', []), indent=2)}

Code diffs per repo:
{json.dumps({k: v[:1500] for k, v in state.get('code_diffs', {}).items()}, indent=2)}

Test results:
{json.dumps(test_summary, indent=2)}

All tests passed: {all_tests_passed}
Iteration: {iteration} of {max_iterations}

{f"Project guidelines (MUST be satisfied):{chr(10)}{state.get('guidelines', '')}" if state.get('guidelines') else ""}

Evaluate whether the implementation satisfies all acceptance criteria."""

        from langchain_core.messages import HumanMessage  # noqa: PLC0415

        t0 = time.monotonic()
        response = llm.invoke([
            {"role": "system", "content": _SYSTEM},
            HumanMessage(content=prompt),
        ])
        llm_ms = int((time.monotonic() - t0) * 1000)

        try:
            evaluation = self._parse_json(response.content)
        except Exception as e:
            log.append(self._log(f"⚠ JSON parse error: {e}"))
            evaluation = {"quality_score": 0.0, "verdict": "rework",
                          "rework_instructions": f"Parse error: {e}"}

        score = evaluation.get("quality_score", 0.0)
        verdict = evaluation.get("verdict", "rework")
        criteria_met = evaluation.get("criteria_met", [])
        criteria_missed = evaluation.get("criteria_missed", [])
        rework_instructions = evaluation.get("rework_instructions", "")

        log.append(self._log(f"quality score: {score:.2f} / 1.0 (threshold: {QUALITY_THRESHOLD:.2f})"))
        log.append(self._log(f"verdict: {verdict.upper()}"))

        if criteria_met:
            for c in criteria_met:
                log.append(self._log(f"✓ {c}"))
        if criteria_missed:
            for c in criteria_missed:
                log.append(self._log(f"✗ MISSED: {c}"))

        # Determine final verdict
        if llm_alias == "expert-llm":
            final_verdict = "done" if score >= 0.5 else "rework" if iteration < max_iterations else "escalate"
            log.append(self._log(f"☁ expert review — score={score:.2f} → {final_verdict} (no threshold)"))
        elif score < QUALITY_THRESHOLD and iteration < max_iterations:
            final_verdict = "rework"
        elif score < QUALITY_THRESHOLD and iteration >= max_iterations:
            final_verdict = "escalate"
        else:
            final_verdict = "done"
            log.append(self._log("→ QUALITY GATE PASSED ✓"))

        evaluation["_final_verdict"] = final_verdict
        log.append(self._reasoning(
            f"score={score:.2f} verdict={final_verdict} | "
            f"✓ {'; '.join(criteria_met[:2]) or '—'} | "
            f"✗ {'; '.join(criteria_missed[:2]) or '—'}"
        ))

        # Persist review
        try:
            review_entry = f"## Iteration {iteration + 1} — Score {score:.2f} — {final_verdict.upper()}\n\n"
            for c in criteria_met:
                review_entry += f"- ✓ {c}\n"
            for c in criteria_missed:
                review_entry += f"- ✗ {c}\n"
            if rework_instructions:
                review_entry += f"\n**Rework instructions:**\n{rework_instructions}\n"
            append_session_file(pipeline_id, "overseer_review.md", review_entry)
        except Exception:
            pass

        return {
            "quality_score": score,
            "overseer_notes": rework_instructions,
            "status": "done" if final_verdict == "done" else "needs_review" if final_verdict == "escalate" else "running",
            "log_events": log,
            "ticket_data": {**state["ticket_data"], "overseer_evaluation": evaluation},
            **self._track_tokens(response, state),
        }


def decide(state: dict) -> str:
    """Conditional edge router for overseer."""
    evaluation = state["ticket_data"].get("overseer_evaluation", {})
    return evaluation.get("_final_verdict", "escalate")


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = OverseerAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)