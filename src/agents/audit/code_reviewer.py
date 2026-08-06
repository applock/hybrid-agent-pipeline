"""
Agent: CodeReviewer
Calls expert-llm (Claude via hai) through LiteLLM with Pydantic structured output.
Replaces the previous subprocess/claude --print approach with a direct API call —
gets LiteLLM retry logic, Pydantic validation, and consistent error handling.

Migrated from: pipeline/agents/code_reviewer.py
"""
from typing import Literal

from langchain_core.messages import HumanMessage
from pydantic import BaseModel

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent
from src.tools.context_tools import write_session_file

MAX_REVIEW_REWORK = 2


class ReviewComment(BaseModel):
    file: str
    line: int
    severity: Literal["MUST", "SHOULD", "NIT"]
    comment: str
    suggestion: str


class ReviewResponse(BaseModel):
    comments: list[ReviewComment]
    overall_assessment: str
    blocking_count: int


_SYSTEM = """You are a senior Java/SAP CAP code reviewer. Review the following code changes
against the stated requirements and acceptance criteria.

For each issue found, classify it as:
- MUST: blocking issue — incorrect logic, missing AC implementation, security concern, will cause test failure
- SHOULD: quality improvement — better approach exists, code style concern not caught by checkstyle, missing edge case
- NIT: minor preference — naming, comment wording, minor cleanup (do NOT block for NITs)

Be concise and specific. Reference the exact file and approximate line number.
If the code is clean and all ACs are met, return an empty comments list."""


@register_agent("code_reviewer")
class CodeReviewerAgent(AbstractAgent):
    """Expert code reviewer — uses structured output for typed review comments."""

    name = "code_reviewer"
    stage = "reviewer"
    required_tools = []

    def execute(self, state: dict) -> dict:
        review_iteration = state.get("review_iteration", 0)
        pipeline_id = state.get("pipeline_id", "unknown")
        log = [self._log(f"starting independent review (iteration {review_iteration + 1})")]

        llm_alias = self._get_llm_alias()
        llm = self._get_llm()
        log.append(self._log(f"using {llm_alias}"))
        self._dbg(log, pipeline_id, "llm_resolved", alias=llm_alias, stage="reviewer")

        ticket_data = state.get("ticket_data", {})
        code_diffs = state.get("code_diffs", {})

        if not code_diffs:
            log.append(self._log("no diffs to review — skipping"))
            return {"code_review_comments": [], "review_iteration": review_iteration + 1, "log_events": log}

        prompt = self._build_review_context(
            ticket_data, code_diffs,
            state.get("test_results", {}),
            guidelines=state.get("guidelines", ""),
            pending_writes=state.get("pending_writes", []),
        )

        # Use structured output for typed response
        structured_llm = llm.with_structured_output(ReviewResponse)

        try:
            log.append(self._log("calling expert-llm via LiteLLM..."))
            response: ReviewResponse = structured_llm.invoke([
                {"role": "system", "content": _SYSTEM},
                HumanMessage(content=prompt),
            ])
            from src.utils.time_helpers import extract_tokens
            _itok, _otok = extract_tokens(response)
            comments = [c.model_dump() for c in response.comments]
        except Exception as e:
            log.append(self._log(f"LLM call failed: {e}"))
            return {"code_review_comments": [], "review_iteration": review_iteration + 1, "log_events": log}

        must_count = sum(1 for c in comments if c.get("severity") == "MUST")
        should_count = sum(1 for c in comments if c.get("severity") == "SHOULD")
        nit_count = sum(1 for c in comments if c.get("severity") == "NIT")
        log.append(self._log(f"{must_count} MUST, {should_count} SHOULD, {nit_count} NIT"))
        log.append(self._log(f"{response.overall_assessment}"))
        log.append(self._reasoning(
            f"{must_count} MUST + {should_count} SHOULD issues — {response.overall_assessment[:200]}"
        ))

        actionable = [c for c in comments if c.get("severity") in ("MUST", "SHOULD")]

        # Persist review to session file
        review_md = "# Expert Code Review\n\n"
        for c in actionable:
            review_md += f"- **[{c.get('severity')}]** `{c.get('file', '')}:{c.get('line', '')}` — {c.get('comment', '')}\n"
            if c.get('suggestion'):
                review_md += f"  *Suggestion:* {c.get('suggestion')}\n"
        write_session_file(pipeline_id, "expert_review.md", review_md)

        from src.utils.time_helpers import token_update_for_stage
        return {
            "code_review_comments": actionable,
            "review_iteration": review_iteration + 1,
            "log_events": log,
            **token_update_for_stage(state, "reviewer", _itok, _otok),
        }

    def _build_review_context(self, ticket_data: dict, code_diffs: dict,
                              test_results: dict, guidelines: str = "",
                              pending_writes: list = None) -> str:
        """Build the review prompt with requirements, diffs, file manifest, and test results."""
        acs = "\n".join(f"  {i+1}. {ac}" for i, ac in enumerate(ticket_data.get("acceptance_criteria", [])))
        subtasks = "\n".join(f"  • {s.get('description', '')}" for s in ticket_data.get("subtasks", []))

        diffs_text = ""
        for repo, diff in code_diffs.items():
            diffs_text += f"\n=== {repo} ===\n{diff[:3000]}\n"

        # Enhanced: include exact file manifest and content from pending_writes
        if pending_writes:
            written_files = [pw for pw in pending_writes if pw.get("status") == "written"]
            if written_files:
                diffs_text += "\n\nFILES WRITTEN (exact paths and content):\n"
                for pw in written_files:
                    action_label = "NEW FILE" if pw.get("action") == "create" else "MODIFIED"
                    diffs_text += f"\n=== [{action_label}] {pw['repo']}/{pw['path']} ===\n"
                    diffs_text += pw.get("content", "")[:4000] + "\n"

        test_summary = ""
        for repo, result in test_results.items():
            passed = result.get("passed", False)
            test_summary += f"  {repo}: {'PASS' if passed else 'FAIL'}\n"

        guidelines_section = f"\nPROJECT GUIDELINES (MUST be satisfied):\n{guidelines}\n" if guidelines else ""

        return f"""REQUIREMENTS:
Summary: {ticket_data.get('summary', '')}

Acceptance Criteria:
{acs or '  (none specified)'}

Subtasks implemented:
{subtasks or '  (none)'}
{guidelines_section}
CODE CHANGES:
{diffs_text}

TEST RESULTS:
{test_summary or '  (no test results available)'}

Review the code changes above against the requirements and acceptance criteria."""


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = CodeReviewerAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)