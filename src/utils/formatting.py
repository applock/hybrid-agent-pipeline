"""
LLM output parsing utilities — consolidates parse_llm_json() and
parse_delimiter_response() that were duplicated across 5+ agent files.
"""
import json
import re
from typing import Any


def parse_llm_json(text: str) -> dict:
    """
    Parse JSON from LLM response, handling markdown code fences and control characters.
    Models often wrap JSON in ```json ... ``` blocks — strip those first.
    Also strips invalid JSON control characters (raw \\x00-\\x1f except \\t \\n \\r)
    that some models embed in code strings, causing JSONDecodeError.
    """
    t = text.strip()

    # Strip ```json ... ``` or ``` ... ``` fences
    if t.startswith("```"):
        lines = t.splitlines()
        inner = "\n".join(lines[1:] if lines[-1].strip() == "```" else lines[1:])
        inner = inner.rstrip().rstrip("```").strip()
        t = inner

    # Remove ASCII control characters invalid in JSON (keep \t=\x09, \n=\x0a, \r=\x0d)
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", t)

    # Try direct parse first
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        # Extract first {...} block
        start = t.find("{")
        end = t.rfind("}") + 1
        if start >= 0 and end > start:
            return json.loads(t[start:end])
        raise


def parse_delimiter_response(text: str) -> dict:
    """
    Parse ===FILE: path===...===END FILE=== blocks from LLM output.
    This format avoids JSON string-escaping issues with multi-line file content.
    Falls back to trying JSON if no delimiter blocks are found.

    Returns: {"files": [{"path": str, "action": str, "content": str}], "summary": str}
    """
    files = []
    for m in re.finditer(r"===FILE:\s*(.+?)===\n(.*?)===END FILE===", text, re.DOTALL):
        path = m.group(1).strip()
        content = m.group(2)
        files.append({"path": path, "action": "create", "content": content})

    summary_m = re.search(r"===SUMMARY===\n(.*?)===END SUMMARY===", text, re.DOTALL)
    summary = summary_m.group(1).strip() if summary_m else ""

    if not files:
        raise ValueError("No ===FILE:=== blocks found in response")
    return {"files": files, "summary": summary}


def generate_title(summary: str, raw_input: str, llm: Any) -> str:
    """
    Generate a concise 5-8 word session title for history display.
    Uses the already-parsed summary if short enough, otherwise asks the LLM.
    Falls back gracefully — never blocks the pipeline on a title failure.
    """
    # If summary is already short and clean, use it directly
    if summary and len(summary) <= 60:
        return summary.strip()

    # For long inputs, ask LLM for a crisp title
    try:
        from langchain_core.messages import HumanMessage

        prompt = (
            f"Summarise this task in 5-8 words as a history entry title. "
            f"No punctuation at the end. Be specific, not generic.\n\n"
            f"Task summary: {summary[:300] or raw_input[:300]}"
        )
        response = llm.invoke([HumanMessage(content=prompt)])
        title = (response.content or "").strip().strip(".")
        if title and len(title) <= 80:
            return title
    except Exception:
        pass

    # Fallback: first 60 chars of summary or raw input
    return (summary or raw_input)[:60].strip()