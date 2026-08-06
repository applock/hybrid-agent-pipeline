"""
Agent: JiraParser
Fetches a Jira ticket via MCP and produces structured subtasks.
Uses a small/fast local model — this is pure text parsing.

Migrated from: pipeline/agents/jira_parser.py
"""
import json
import time

from langchain_core.messages import HumanMessage

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent
from src.utils.time_helpers import extract_tokens, token_update_for_stage
from src.tools.jira_mcp import get_jira_issue

_SYSTEM = """You are a software task analyst. Given a Jira ticket, extract:
1. A concise summary of what needs to be built or fixed
2. Acceptance criteria (numbered list)
3. Affected components/modules (if mentioned)
4. A list of concrete subtasks needed to complete the ticket

Respond ONLY with valid JSON matching this schema:
{
  "summary": "...",
  "acceptance_criteria": ["...", "..."],
  "affected_components": ["...", "..."],
  "subtasks": [
    {"id": 1, "description": "...", "type": "code|test|config|doc"}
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
- questions: ONLY include if the ticket is ambiguous about scope or approach (max 5). Omit if clear.
- Each question must have 1-2 concrete suggestions."""


@register_agent("jira_parser")
class JiraParserAgent(AbstractAgent):
    """Fetches Jira ticket and parses into structured subtasks."""

    name = "jira_parser"
    stage = "planner"
    required_tools = ["jira_mcp"]

    def execute(self, state: dict) -> dict:
        ticket_id = state["jira_ticket_id"]
        pipeline_id = state["pipeline_id"]
        approval_feedback = state.get("approval_feedback", "")
        approval_iteration = state.get("approval_iteration", 0)
        llm_alias = self._get_llm_alias()
        llm = self._get_llm()
        log = [self._log(f"fetching {ticket_id} (iteration {approval_iteration + 1})")]
        log.append(self._log(f"using {llm_alias}"))

        # Fetch ticket
        t0 = time.monotonic()
        raw = get_jira_issue(ticket_id)
        fetch_ms = int((time.monotonic() - t0) * 1000)
        log.append(self._log(f"ticket fetched — {raw.get('summary', '')[:80]}"))
        self._dbg(log, pipeline_id, "ticket_fetched",
                  ticket_id=ticket_id, fetch_ms=fetch_ms,
                  summary_chars=len(raw.get("summary", "")),
                  description_chars=len(raw.get("description", "") or ""),
                  components=raw.get("components", []),
                  status=raw.get("status", ""),
                  is_stub="STUB" in raw.get("summary", ""),
                  has_feedback=bool(approval_feedback),
                  iteration=approval_iteration + 1)

        # Build feedback context if user already answered questions
        feedback_context = ""
        if approval_feedback:
            prev_data = state.get("ticket_data", {})
            feedback_context = f"""

Previous parse result:
Summary: {prev_data.get('summary', '')}
ACs: {json.dumps(prev_data.get('acceptance_criteria', []))}
Subtasks: {json.dumps(prev_data.get('subtasks', []))}

The user has already answered your previous clarifying questions:
{approval_feedback}

IMPORTANT: Do NOT re-ask any question that is already answered above.
Only include a NEW question if something ELSE is still genuinely unclear.
If all ambiguities are resolved, return an empty questions list.
"""
            log.append(self._log(f"re-parsing with user feedback ({len(approval_feedback)} chars)"))
            self._dbg(log, pipeline_id, "feedback_applied",
                      prev_summary=prev_data.get("summary", "")[:100],
                      prev_subtask_count=len(prev_data.get("subtasks", [])),
                      feedback_preview=approval_feedback[:150])

        prompt = f"""Jira Ticket: {ticket_id}

Summary: {raw.get('summary', '')}

Description:
{raw.get('description', 'No description provided.')}

Components: {', '.join(raw.get('components', [])) or 'not specified'}

{f"Project guidelines (MUST follow):{chr(10)}{state.get('guidelines', '')}" if state.get('guidelines') else ""}
{feedback_context}"""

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
            parsed = json.loads(raw_content)
            self._dbg(log, pipeline_id, "json_parse_ok",
                      subtask_count=len(parsed.get("subtasks", [])),
                      ac_count=len(parsed.get("acceptance_criteria", [])),
                      components=parsed.get("affected_components", []))
        except json.JSONDecodeError as e:
            self._dbg(log, pipeline_id, "json_parse_fallback",
                      error=str(e), raw_preview=raw_content[:300].replace("\n", " "))
            content = raw_content
            start = content.find("{")
            end = content.rfind("}") + 1
            try:
                parsed = json.loads(content[start:end])
                self._dbg(log, pipeline_id, "json_extract_ok", extracted_chars=end - start)
            except json.JSONDecodeError as e2:
                self._dbg(log, pipeline_id, "json_parse_failed",
                          error=str(e2), raw_full=raw_content)
                raise

        log.append(self._log(f"found {len(parsed.get('subtasks', []))} subtasks"))
        log.append(self._log("waiting for user approval"))
        log.append(self._reasoning(
            f"understood {ticket_id} as \"{parsed.get('summary', '')[:200]}\" — "
            f"{len(parsed.get('subtasks', []))} subtasks"
        ))

        _itok, _otok = extract_tokens(response)
        # For Jira: "ARBSS-1234 — <summary>" is more informative than just the ticket ID
        jira_summary = parsed.get("summary", raw.get("summary", ""))
        title = f"{ticket_id} — {jira_summary[:50]}" if jira_summary else ticket_id

        raw_questions = parsed.pop("questions", []) or []
        questions = [
            {**q, "id": f"req_q{i}", "stage": "requirements", "user_answer": None}
            for i, q in enumerate(raw_questions[:5])
        ]
        if questions:
            log.append(self._log(f"{len(questions)} clarifying question(s) for user"))

        return {
            "ticket_data": {**raw, **parsed},
            "subtasks": parsed.get("subtasks", []),
            "requirements_questions": questions,
            "approval_feedback": "",
            "approval_iteration": approval_iteration + 1,
            "requirements_approved": False,
            "session_title": title,
            "log_events": log,
            "status": "awaiting_approval",
            **token_update_for_stage(state, "planner", _itok, _otok),
        }


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = JiraParserAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)