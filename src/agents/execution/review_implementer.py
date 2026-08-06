"""
Agent: ReviewImplementer
Applies MUST and SHOULD comments from code_reviewer to the existing worktrees
using coding-llm (Devstral). Includes an inline checkstyle self-correction pass
after all file edits, avoiding a full graph transition for minor style errors.

Context management:
- Uses _windowed_snippet() for targeted edits: header (lines 1-50) + window around
  the target line (±100 lines), joined with a divider. ~250 lines / ~1500 tokens.
- Falls back to MAX_CONTEXT_LINES for files where no target line is provided.
- overseer_notes capped at 2000 chars to prevent KV-cache inflation across retries.

Migrated from: pipeline/agents/review_implementer.py
"""
from pathlib import Path

from langchain_core.messages import HumanMessage

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent
from config import LOCAL_DEV_REPOS, MAX_CONTEXT_LINES
from src.tools.filesystem_tools import read_file_snippet
from src.tools.build_tools import run_checkstyle

_INNER_CHECKSTYLE_MAX = 1
_MAX_VIOLATION_CHARS = 2000
_HEADER_LINES = 50
_WINDOW_LINES = 100

_SYSTEM = """You are an expert Java developer fixing code review comments.
You will be given:
1. The current content of a file
2. Specific review comments with suggestions

Apply ALL the review comments to the file. Be surgical — only change what the comments require.
Do NOT rewrite the entire file — preserve all existing code and logic.

Respond ONLY with valid JSON:
{
  "path": "relative/path/to/File.java",
  "content": "complete updated file content with all review fixes applied"
}"""


@register_agent("review_implementer")
class ReviewImplementerAgent(AbstractAgent):
    """Applies code review comments to worktree files with inline checkstyle correction."""

    name = "review_implementer"
    stage = "reviewer"
    required_tools = ["filesystem_tools", "build_tools"]

    def execute(self, state: dict) -> dict:
        comments = state.get("code_review_comments", [])
        assignments = state.get("worker_assignments", {})
        review_iteration = state.get("review_iteration", 0)
        pipeline_id = state.get("pipeline_id", "unknown")
        log = [self._log(f"applying {len(comments)} comments (iteration {review_iteration})")]

        llm_alias = self._get_llm_alias()
        llm = self._get_llm()
        log.append(self._log(f"using {llm_alias}"))
        self._dbg(log, pipeline_id, "llm_resolved", alias=llm_alias, stage="reviewer")

        if not comments:
            log.append(self._log("no comments to apply — skipping"))
            return {"log_events": log}

        # Group comments by file
        by_file: dict[str, list] = {}
        for comment in comments:
            f = comment.get("file", "")
            by_file.setdefault(f, []).append(comment)

        # Determine which worktree owns each file and apply fixes
        for file_path, file_comments in by_file.items():
            worktree, repo_name = self._find_worktree(file_path, assignments)
            if not worktree:
                log.append(self._log(f"cannot locate worktree for {file_path} — skipping"))
                continue

            full_path = Path(worktree) / file_path
            target_line = max(c.get("line", 0) for c in file_comments)
            current_content = self._windowed_snippet(full_path, target_line)
            if not current_content:
                log.append(self._log(f"{file_path} not found in {worktree}"))
                continue

            comments_text = "\n".join(
                f"Line {c.get('line', '?')} [{c['severity']}]: {c['comment']}\nSuggestion: {c['suggestion']}"
                for c in file_comments
            )

            prompt = f"""File: {file_path}

Current content:
{current_content}

Review comments to fix:
{comments_text}

{f"Project guidelines (MUST follow):{chr(10)}{state.get('guidelines', '')}" if state.get('guidelines') else ""}

Apply all comments to the file."""

            response = llm.invoke([
                {"role": "system", "content": _SYSTEM},
                HumanMessage(content=prompt),
            ])

            try:
                result = self._parse_json(response.content)
                new_content = result.get("content", "")
                if new_content:
                    full_path.parent.mkdir(parents=True, exist_ok=True)
                    full_path.write_text(new_content, encoding="utf-8")
                    log.append(self._log(f"updated {file_path}"))
            except Exception as e:
                log.append(self._log(f"failed to apply comments to {file_path}: {e}"))

        log.append(self._log("all comments applied — running inline checkstyle check"))

        # ── Inline checkstyle self-correction ─────────────────────────────────
        seen_worktrees: set[str] = set()
        for repo_name, task in assignments.items():
            worktree = task.get("worktree_path")
            if not worktree or worktree in seen_worktrees:
                continue
            seen_worktrees.add(worktree)

            cs_result = run_checkstyle(worktree)
            if cs_result["passed"]:
                log.append(self._log(f"[{repo_name}]: checkstyle clean"))
                continue

            log.append(self._log(f"[{repo_name}]: checkstyle violations — self-correcting"))
            fix_prompt = f"""Fix these checkstyle violations introduced by the review edits.
Return corrected files in the same JSON format (path + content).

{self._trim(cs_result['summary'])}"""

            fix_response = llm.invoke([
                {"role": "system", "content": _SYSTEM},
                HumanMessage(content=fix_prompt),
            ])
            try:
                fix_result = self._parse_json(fix_response.content)
                for file_entry in fix_result.get("files", [fix_result]):
                    fpath = file_entry.get("path", "")
                    content = file_entry.get("content", "")
                    if fpath and content:
                        target = Path(worktree) / fpath
                        if target.exists():
                            target.write_text(content, encoding="utf-8")
                            log.append(self._log(f"[{repo_name}]: style-fixed {fpath}"))
            except Exception as e:
                log.append(self._log(f"[{repo_name}]: style fix failed: {e}"))

        log.append(self._log("done"))
        return {"log_events": log}

    def _windowed_snippet(self, path: Path, target_line: int) -> str:
        """
        Return a focused view of a Java file optimised for targeted edits:
          - Lines 1.._HEADER_LINES: package, imports, class annotations (always included)
          - Lines target±_WINDOW_LINES: focused window around the edit target
        Falls back to read_file_snippet(MAX_CONTEXT_LINES) when target_line is 0.
        """
        if not path.exists():
            return ""
        if not target_line:
            return read_file_snippet(path, max_lines=MAX_CONTEXT_LINES)

        try:
            all_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            total = len(all_lines)

            header = all_lines[:_HEADER_LINES]
            win_start = max(_HEADER_LINES, target_line - 1 - _WINDOW_LINES)
            win_end = min(total, target_line - 1 + _WINDOW_LINES + 1)
            window = all_lines[win_start:win_end]

            parts = ["\n".join(header)]
            if win_start > _HEADER_LINES:
                parts.append(f"// ... [lines {_HEADER_LINES + 1}–{win_start} omitted for context window] ...")
            parts.append("\n".join(window))
            if win_end < total:
                parts.append(f"// ... [lines {win_end + 1}–{total} omitted] ...")

            return "\n".join(parts)
        except Exception:
            return read_file_snippet(path, max_lines=MAX_CONTEXT_LINES)

    def _find_worktree(self, file_path: str, assignments: dict) -> tuple[str | None, str | None]:
        """Return (worktree_path, repo_name) for the repo that owns this file."""
        for repo_name, task in assignments.items():
            worktree = task.get("worktree_path")
            if not worktree:
                continue
            full = Path(worktree) / file_path
            if full.exists():
                return worktree, repo_name
            if repo_name in file_path:
                return worktree, repo_name
        # Fallback: return first available worktree
        for repo_name, task in assignments.items():
            wt = task.get("worktree_path")
            if wt:
                return wt, repo_name
        return None, None

    @staticmethod
    def _trim(text: str, max_chars: int = _MAX_VIOLATION_CHARS) -> str:
        """Truncate text to max_chars to prevent KV-cache growth across retry loops."""
        if len(text) <= max_chars:
            return text
        return text[:max_chars] + f"\n... [truncated — {len(text) - max_chars} chars omitted]"


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = ReviewImplementerAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)