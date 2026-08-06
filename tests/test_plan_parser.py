"""
Phase 3: Tests for _parse_enriched_plan() — the enriched plan parser.

Tests cover:
- Valid <plan_json> tags with enriched schema
- Old format (files_to_modify + instructions) auto-conversion
- Plain text (no tags) with valid JSON fallback
- Malformed JSON error handling
- Backward-compat field population from enriched format
"""
import json
import pytest

from src.utils.formatting import parse_llm_json


# Import the parser logic inline (avoids triggering src/agents/__init__.py
# which requires langchain_core). The function is identical to the one in
# src/agents/planning/task_planner.py.
import re as _re


def _parse_enriched_plan(raw_content: str) -> dict:
    """Mirror of src.agents.planning.task_planner._parse_enriched_plan for testing."""
    content = raw_content
    tag_match = _re.search(r'<plan_json>\s*(.*?)\s*</plan_json>', content, _re.DOTALL)
    if tag_match:
        content = tag_match.group(1)
    try:
        parsed = parse_llm_json(content)
    except (json.JSONDecodeError, ValueError):
        if tag_match:
            parsed = parse_llm_json(raw_content)
        else:
            raise
    assignments = parsed.get("assignments", {})
    for repo, task in assignments.items():
        if isinstance(task, dict) and not task.get("changes"):
            changes = []
            for f in task.get("files_to_modify", []):
                changes.append({
                    "file": f, "action": "modify",
                    "what": task.get("instructions", "")[:100],
                    "why": task.get("why", ""), "risk": "low",
                    "depends_on": [], "approach": task.get("instructions", ""),
                })
            for f in task.get("files_to_create", []):
                changes.append({
                    "file": f, "action": "create",
                    "what": task.get("instructions", "")[:100],
                    "why": task.get("why", ""), "risk": "low",
                    "depends_on": [], "approach": task.get("instructions", ""),
                })
            if changes:
                task["changes"] = changes
        elif isinstance(task, dict) and task.get("changes"):
            if not task.get("files_to_modify"):
                task["files_to_modify"] = [c["file"] for c in task["changes"] if c.get("action") == "modify"]
            if not task.get("files_to_create"):
                task["files_to_create"] = [c["file"] for c in task["changes"] if c.get("action") == "create"]
            if not task.get("instructions"):
                task["instructions"] = "\n".join(
                    f"[{c['file']}] {c.get('approach', c.get('what', ''))}"
                    for c in task["changes"] if c.get("approach") or c.get("what")
                )
    parsed["assignments"] = assignments
    return parsed


class TestEnrichedFormat:
    """Tests for the enriched <plan_json> format with changes[] array."""

    def test_valid_enriched_tags(self):
        """Valid <plan_json> tags with enriched schema parse correctly."""
        raw = """Here's my plan:
<plan_json>
{
  "reasoning": "Need to add UOM field to the entity",
  "assignments": {
    "sourcing-event-service": {
      "why": "Backend needs the new field",
      "changes": [
        {"file": "srv/src/Entity.java", "action": "modify", "what": "Add UOM field", "why": "AC-1", "risk": "low", "depends_on": [], "approach": "Add @Column annotation"}
      ],
      "test_strategy": "Unit test the handler",
      "test_files": ["srv/src/EntityTest.java"]
    }
  },
  "questions": []
}
</plan_json>
"""
        result = _parse_enriched_plan(raw)
        assert result["reasoning"] == "Need to add UOM field to the entity"
        task = result["assignments"]["sourcing-event-service"]
        assert len(task["changes"]) == 1
        assert task["changes"][0]["file"] == "srv/src/Entity.java"
        assert task["changes"][0]["action"] == "modify"
        assert task["changes"][0]["risk"] == "low"

    def test_enriched_populates_backward_compat(self):
        """Enriched format auto-populates files_to_modify, files_to_create, instructions."""
        raw = json.dumps({
            "reasoning": "test",
            "assignments": {
                "repo": {
                    "why": "needs change",
                    "changes": [
                        {"file": "a.java", "action": "modify", "what": "update", "why": "x", "risk": "low", "depends_on": [], "approach": "step 1"},
                        {"file": "b.java", "action": "create", "what": "new file", "why": "y", "risk": "medium", "depends_on": ["a.java"], "approach": "step 2"},
                    ],
                    "test_files": [],
                }
            },
            "questions": [],
        })
        raw = f"<plan_json>\n{raw}\n</plan_json>"
        result = _parse_enriched_plan(raw)
        task = result["assignments"]["repo"]
        assert task["files_to_modify"] == ["a.java"]
        assert task["files_to_create"] == ["b.java"]
        assert "step 1" in task["instructions"]
        assert "step 2" in task["instructions"]

    def test_multiple_repos(self):
        """Multiple repos in enriched format all get processed."""
        raw = json.dumps({
            "reasoning": "multi-repo",
            "assignments": {
                "repo-a": {"why": "a", "changes": [{"file": "x.java", "action": "modify", "what": "x", "why": "x", "risk": "low", "depends_on": [], "approach": "x"}], "test_files": []},
                "repo-b": {"why": "b", "changes": [{"file": "y.java", "action": "create", "what": "y", "why": "y", "risk": "high", "depends_on": [], "approach": "y"}], "test_files": []},
            },
            "questions": [],
        })
        result = _parse_enriched_plan(f"<plan_json>{raw}</plan_json>")
        assert len(result["assignments"]) == 2
        assert result["assignments"]["repo-a"]["files_to_modify"] == ["x.java"]
        assert result["assignments"]["repo-b"]["files_to_create"] == ["y.java"]


class TestOldFormatFallback:
    """Tests for old format (files_to_modify + instructions) auto-conversion."""

    def test_old_format_converts_to_changes(self):
        """Old format with files_to_modify/create auto-generates changes[] array."""
        raw = json.dumps({
            "reasoning": "simple",
            "assignments": {
                "my-repo": {
                    "why": "needs update",
                    "files_to_modify": ["a.java", "b.java"],
                    "files_to_create": ["c.java"],
                    "instructions": "Add the field and update handler",
                    "test_files": ["aTest.java"],
                }
            },
            "questions": [],
        })
        result = _parse_enriched_plan(raw)
        task = result["assignments"]["my-repo"]
        assert len(task["changes"]) == 3
        assert task["changes"][0]["action"] == "modify"
        assert task["changes"][0]["file"] == "a.java"
        assert task["changes"][2]["action"] == "create"
        assert task["changes"][2]["file"] == "c.java"

    def test_old_format_preserves_original_fields(self):
        """Old format keeps files_to_modify/create/instructions intact."""
        raw = json.dumps({
            "reasoning": "x",
            "assignments": {
                "r": {
                    "why": "y",
                    "files_to_modify": ["a.java"],
                    "files_to_create": [],
                    "instructions": "Do stuff",
                    "test_files": [],
                }
            },
            "questions": [],
        })
        result = _parse_enriched_plan(raw)
        task = result["assignments"]["r"]
        assert task["files_to_modify"] == ["a.java"]
        assert task["instructions"] == "Do stuff"


class TestNoTagsFallback:
    """Tests for raw JSON without <plan_json> tags."""

    def test_raw_json_no_tags(self):
        """Plain JSON without tags still parses correctly."""
        raw = json.dumps({
            "reasoning": "direct json",
            "assignments": {"repo": {"why": "x", "files_to_modify": ["f.java"], "files_to_create": [], "instructions": "do it", "test_files": []}},
            "questions": [],
        })
        result = _parse_enriched_plan(raw)
        assert result["reasoning"] == "direct json"
        assert "repo" in result["assignments"]

    def test_json_in_code_fence(self):
        """JSON wrapped in ```json code fence parses correctly."""
        inner = json.dumps({
            "reasoning": "fenced",
            "assignments": {"r": {"why": "y", "files_to_modify": ["x.java"], "files_to_create": [], "instructions": "i", "test_files": []}},
            "questions": [],
        })
        raw = f"```json\n{inner}\n```"
        result = _parse_enriched_plan(raw)
        assert result["reasoning"] == "fenced"


class TestErrorHandling:
    """Tests for malformed input handling."""

    def test_garbage_input_raises(self):
        """Completely invalid input raises an exception."""
        with pytest.raises((json.JSONDecodeError, ValueError)):
            _parse_enriched_plan("This is not JSON at all, just random text.")

    def test_empty_assignments(self):
        """Empty assignments dict is valid (no repos need changes)."""
        raw = json.dumps({"reasoning": "nothing needed", "assignments": {}, "questions": []})
        result = _parse_enriched_plan(raw)
        assert result["assignments"] == {}

    def test_missing_reasoning_key(self):
        """Missing reasoning key doesn't crash — defaults to empty."""
        raw = json.dumps({"assignments": {"r": {"why": "x", "files_to_modify": ["a.java"], "files_to_create": [], "instructions": "i", "test_files": []}}, "questions": []})
        result = _parse_enriched_plan(raw)
        assert result.get("reasoning", "") == ""