"""
Tests for the Jira parser feedback loop bug fix.

Verifies that:
1. When approval_feedback is present, it's included in the LLM prompt
2. approval_iteration increments correctly
3. On first run (no feedback), normal behavior is preserved
"""
from unittest.mock import patch, MagicMock

from src.agents.ingestion.jira_parser import JiraParserAgent


def test_jira_parser_includes_feedback_in_prompt_on_rework():
    """When approval_feedback is set, jira_parser should include it in the LLM prompt
    and increment approval_iteration. This prevents the infinite question loop."""
    agent = JiraParserAgent()

    # Simulate state after user answered questions (rework pass)
    state = {
        "jira_ticket_id": "TEST-123",
        "pipeline_id": "test-pid",
        "approval_feedback": "Q: Which module should be changed?\nA: The events module",
        "approval_iteration": 1,
        "ticket_data": {
            "summary": "Add PIR flag to sourcing events",
            "acceptance_criteria": ["AC1: PIR flag visible in UI"],
            "subtasks": [{"id": 1, "description": "Add flag field", "type": "code"}],
        },
    }

    # Mock LLM response (no questions this time — feedback resolved ambiguity)
    mock_response = MagicMock()
    mock_response.content = '{"summary":"Add PIR flag to events module","acceptance_criteria":["AC1: PIR flag visible in UI","AC2: Flag persisted in DB"],"affected_components":["events"],"subtasks":[{"id":1,"description":"Add PIR flag field to SourcingEvent entity","type":"code"},{"id":2,"description":"Update event handler","type":"code"}],"questions":[]}'
    mock_response.usage_metadata = {"input_tokens": 100, "output_tokens": 50}

    with patch("src.agents.ingestion.jira_parser.get_jira_issue") as mock_jira, \
         patch.object(agent, "_get_llm") as mock_llm_fn, \
         patch.object(agent, "_get_llm_alias", return_value="planning-llm"):
        mock_jira.return_value = {
            "summary": "Add PIR flag",
            "description": "Need to add PIR flag somewhere",
            "components": ["sourcing"],
        }
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = mock_response
        mock_llm_fn.return_value = mock_llm

        result = agent.execute(state)

        # Verify feedback was included in the prompt sent to LLM
        call_args = mock_llm.invoke.call_args[0][0]
        prompt_text = call_args[1].content  # HumanMessage content
        assert "already answered" in prompt_text, \
            "Feedback context with 'already answered' instruction not found in prompt"
        assert "events module" in prompt_text, \
            "User's answer not included in prompt"
        assert "Do NOT re-ask" in prompt_text, \
            "Anti-re-ask instruction not found in prompt"

        # Verify iteration incremented (was 1, should now be 2)
        assert result["approval_iteration"] == 2, \
            f"Expected iteration 2, got {result['approval_iteration']}"

        # Verify no questions returned (LLM returned empty list)
        assert result["requirements_questions"] == [], \
            f"Expected no questions, got {result['requirements_questions']}"


def test_jira_parser_first_run_no_feedback():
    """On first run (no feedback), jira_parser should work normally with questions."""
    agent = JiraParserAgent()

    state = {
        "jira_ticket_id": "TEST-456",
        "pipeline_id": "test-pid-2",
        # No approval_feedback, no approval_iteration — first run
    }

    mock_response = MagicMock()
    mock_response.content = '{"summary":"Fix login bug","acceptance_criteria":["AC1: Login works"],"affected_components":["auth"],"subtasks":[{"id":1,"description":"Fix auth handler","type":"code"}],"questions":[{"question":"Which auth provider?","suggestions":["SAML","OAuth2"],"context":"Multiple providers configured"}]}'
    mock_response.usage_metadata = {"input_tokens": 80, "output_tokens": 40}

    with patch("src.agents.ingestion.jira_parser.get_jira_issue") as mock_jira, \
         patch.object(agent, "_get_llm") as mock_llm_fn, \
         patch.object(agent, "_get_llm_alias", return_value="planning-llm"):
        mock_jira.return_value = {
            "summary": "Fix login bug",
            "description": "Login fails intermittently",
            "components": ["auth"],
        }
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = mock_response
        mock_llm_fn.return_value = mock_llm

        result = agent.execute(state)

        # First run should have questions
        assert len(result["requirements_questions"]) == 1, \
            f"Expected 1 question, got {len(result['requirements_questions'])}"
        assert result["requirements_questions"][0]["question"] == "Which auth provider?"

        # Iteration should be 1 (first run: 0 + 1)
        assert result["approval_iteration"] == 1

        # Prompt should NOT contain feedback context
        call_args = mock_llm.invoke.call_args[0][0]
        prompt_text = call_args[1].content
        assert "already answered" not in prompt_text, \
            "Feedback context should not be present on first run"


def test_jira_parser_feedback_clears_after_processing():
    """After processing feedback, approval_feedback should be reset to empty
    so the next approval click (without new answers) is a true approval."""
    agent = JiraParserAgent()

    state = {
        "jira_ticket_id": "TEST-789",
        "pipeline_id": "test-pid-3",
        "approval_feedback": "Q: Scope?\nA: Only backend",
        "approval_iteration": 1,
        "ticket_data": {"summary": "Refactor", "acceptance_criteria": [], "subtasks": []},
    }

    mock_response = MagicMock()
    mock_response.content = '{"summary":"Refactor backend only","acceptance_criteria":["AC1"],"subtasks":[{"id":1,"description":"refactor","type":"code"}],"questions":[]}'
    mock_response.usage_metadata = {"input_tokens": 50, "output_tokens": 30}

    with patch("src.agents.ingestion.jira_parser.get_jira_issue") as mock_jira, \
         patch.object(agent, "_get_llm") as mock_llm_fn, \
         patch.object(agent, "_get_llm_alias", return_value="planning-llm"):
        mock_jira.return_value = {"summary": "Refactor", "description": "...", "components": []}
        mock_llm = MagicMock()
        mock_llm.invoke.return_value = mock_response
        mock_llm_fn.return_value = mock_llm

        result = agent.execute(state)

        # approval_feedback should be cleared in the return
        assert result["approval_feedback"] == "", \
            "approval_feedback should be reset to empty after processing"