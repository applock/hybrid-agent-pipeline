"""
Agent: PlainTextInput
Parses freeform developer requirements text into the same structured schema
that jira_parser produces — so all downstream agents are input-mode agnostic.

Migrated from: pipeline/agents/plain_text_input.py
"""
import json
import time

from langchain_core.messages import HumanMessage

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent
from src.utils.time_helpers import extract_tokens, token_update_for_stage
from config import LOCAL_DEV_REPOS, ACTIVE_REPOS
from src.tools.filesystem_tools import expand_at_refs
from src.tools.context_tools import write_session_file

_SYSTEM = """You are a software requirements analyst. Given a developer's plain-text description
of a change they want to make, extract the key information and structure it.

Respond ONLY with valid JSON matching this schema:
{
  "summary": "one concise sentence describing the overall change",
  "acceptance_criteria": [
    "AC1: specific, testable criterion",
    "AC2: ..."
  ],
  "affected_components": ["component or module name", "..."],
  "subtasks": [
    {"id": 1, "description": "specific task", "type": "code|test|config|doc"}
  ],
  "questions": [
    {
      "question": "Clarifying question that would significantly affect the plan",
      "suggestions": ["Option A", "Option B"],
      "context": "brief reason why this is uncertain"
    }
  ]
}

Rules:
- Acceptance criteria must be testable (start with a verb: "User can...", "System validates...", "API returns...")
- Subtasks must be concrete enough for a developer to act on
- If the text is vague, infer reasonable ACs based on standard software practices
- affected_components: use Java package names or CDS entity names if mentioned
- questions: ONLY include if genuinely uncertain about scope or approach (max 5). Omit if requirements are clear.
- Each question must have 1-2 concrete suggestions to help the user choose quickly."""


@register_agent("plain_text_input")
class PlainTextInputAgent(AbstractAgent):
    """Parses freeform text requirements into structured subtasks."""

    name = "plain_text_input"
    stage = "planner"
    required_tools = ["filesystem_tools"]

    def execute(self, state: dict) -> dict:
        raw_text = state.get("plain_text_requirements", "")
        approval_feedback = state.get("approval_feedback", "")
        approval_iteration = state.get("approval_iteration", 0)
        pipeline_id = state["pipeline_id"]
        llm_alias = self._get_llm_alias()
        llm = self._get_llm()

        # Expand @-mention file references into prompt context
        active_repos = {k: v for k, v in LOCAL_DEV_REPOS.items() if k in ACTIVE_REPOS}
        plain_refs = state.get("plain_text_refs") or []
        approval_refs = state.get("approval_refs") or []
        raw_text = expand_at_refs(raw_text, plain_refs, active_repos, max_lines=150)
        if approval_feedback and approval_refs:
            approval_feedback = expand_at_refs(approval_feedback, approval_refs, active_repos, max_lines=150)

        log = [self._log(f"parsing requirements (iteration {approval_iteration + 1})")]

        self._dbg(log, pipeline_id, "parse_start",
                  iteration=approval_iteration + 1,
                  input_chars=len(raw_text),
                  has_feedback=bool(approval_feedback),
                  feedback_chars=len(approval_feedback) if approval_feedback else 0)

        feedback_context = ""
        if approval_feedback:
            prev_data = state.get("ticket_data", {})
            feedback_context = f"""
Previous parse result:
Summary: {prev_data.get('summary', '')}
ACs: {json.dumps(prev_data.get('acceptance_criteria', []))}
Subtasks: {json.dumps(prev_data.get('subtasks', []))}

User feedback / corrections:
{approval_feedback}

Please revise the above based on the user's feedback.
"""
            self._dbg(log, pipeline_id, "feedback_applied",
                      prev_summary=prev_data.get("summary", "")[:100],
                      prev_subtask_count=len(prev_data.get("subtasks", [])),
                      feedback_preview=approval_feedback[:150])

        prompt = f"""Developer requirements:

{raw_text}
{feedback_context}
{f"Project guidelines (MUST follow):{chr(10)}{state.get('guidelines', '')}" if state.get('guidelines') else ""}"""

        self._dbg(log, pipeline_id, "llm_call_start",
                  model=llm_alias, prompt_chars=len(prompt),
                  prompt_lines=prompt.count("\n"))

        t0 = time.monotonic()
        response = llm.invoke([
            {"role": "system", "content": _SYSTEM},
            HumanMessage(content=prompt),
        ])
        llm_ms = int((time.monotonic() - t0) * 1000)

        raw_content = response.content
        self._dbg(log, pipeline_id, "llm_call_done",
                  llm_ms=llm_ms, response_chars=len(raw_content),
                  response_preview=raw_content[:200].replace("\n", " "))

        try:
            parsed = self._parse_json(raw_content)
            self._dbg(log, pipeline_id, "json_parse_ok",
                      subtask_count=len(parsed.get("subtasks", [])),
                      ac_count=len(parsed.get("acceptance_criteria", [])),
                      summary_preview=parsed.get("summary", "")[:100])
        except Exception as e:
            self._dbg(log, pipeline_id, "json_parse_failed",
                      error=str(e), raw_preview=raw_content[:300].replace("\n", " "))
            log.append(self._log(f"parse error: {e}"))
            parsed = {
                "summary": raw_text[:100],
                "acceptance_criteria": ["Requirements could not be fully parsed — please review"],
                "affected_components": [],
                "subtasks": [{"id": 1, "description": raw_text[:200], "type": "code"}],
            }

        log.append(self._log(f"extracted {len(parsed.get('subtasks', []))} subtasks"))
        log.append(self._reasoning(
            f"understood as \"{parsed.get('summary', '')[:200]}\" — "
            f"{len(parsed.get('subtasks', []))} subtasks, "
            f"{len(parsed.get('acceptance_criteria', []))} ACs"
        ))
        log.append(self._log("waiting for user approval"))

        _itok, _otok = extract_tokens(response)

        # Generate title
        from src.utils.formatting import generate_title
        title = generate_title(parsed.get("summary", ""), raw_text, llm)

        # Persist requirements to session file
        req_md = f"# Requirements\n\n## Summary\n{parsed.get('summary', '')}\n\n"
        req_md += "## Acceptance Criteria\n" + "\n".join(f"- {ac}" for ac in parsed.get('acceptance_criteria', [])) + "\n\n"
        req_md += "## Subtasks\n" + "\n".join(f"- {s.get('description', '')}" for s in parsed.get('subtasks', []))
        write_session_file(pipeline_id, "requirements.md", req_md)

        # Extract clarifying questions (max 5)
        raw_questions = parsed.pop("questions", []) or []
        questions = [
            {**q, "id": f"req_q{i}", "stage": "requirements", "user_answer": None}
            for i, q in enumerate(raw_questions[:5])
        ]
        if questions:
            log.append(self._log(f"{len(questions)} clarifying question(s) for user"))

        return {
            "ticket_data": parsed,
            "subtasks": parsed.get("subtasks", []),
            "requirements_questions": questions,
            "approval_feedback": "",
            "approval_iteration": approval_iteration + 1,
            "requirements_approved": False,
            "status": "awaiting_approval",
            "session_title": title,
            "log_events": log,
            **token_update_for_stage(state, "planner", _itok, _otok),
        }


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = PlainTextInputAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)