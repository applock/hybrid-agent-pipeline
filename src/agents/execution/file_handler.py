"""
Agent: FileHandler — Per-file write approval gate with feedback loop.

Sits between CodeWorker and checkstyle. Pauses the pipeline so the user can
review each generated file and either:
  ✓ Approve — file will be written to disk
  ✗ Skip — file will not be written
  💬 Feedback — file goes back to CodeWorker for rework (max 3 loops)

After all files are decided, writes approved files to the worktree.
"""
from pathlib import Path

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent

_MAX_REWORK_PER_FILE = 3


@register_agent("file_handler")
class FileHandlerAgent(AbstractAgent):
    """Per-file write approval gate — pauses for user review, writes approved files."""

    name = "file_handler"
    stage = ""  # No LLM call — pure gate
    required_tools = []

    def execute(self, state: dict) -> dict:
        pending = state.get("pending_writes", [])
        pipeline_id = state.get("pipeline_id", "unknown")
        log = []

        if not pending:
            log.append(self._log("no pending writes — skipping"))
            return {"log_events": log, "status": "running"}

        # Check if all files have been decided (approved/skipped/written)
        all_decided = all(
            pw["status"] in ("approved", "skipped", "written")
            for pw in pending
        )

        if all_decided:
            # Write approved files to disk
            written = []
            for pw in pending:
                if pw["status"] == "approved":
                    target = Path(pw["worktree_path"]) / pw["path"]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(pw["content"], encoding="utf-8")
                    pw["status"] = "written"
                    written.append(f"{pw['repo']}/{pw['path']}")

            skipped = [
                f"{pw['repo']}/{pw['path']}"
                for pw in pending if pw["status"] == "skipped"
            ]

            if written:
                log.append(self._log(f"wrote {len(written)} file(s): {written}"))
            if skipped:
                log.append(self._log(f"skipped {len(skipped)} file(s): {skipped}"))

            return {
                "pending_writes": pending,
                "status": "running",
                "log_events": log,
            }

        # Check if any files have feedback → need rework
        feedback_files = [pw for pw in pending if pw["status"] == "feedback"]
        if feedback_files:
            # Auto-skip files that have exceeded max rework
            for pw in feedback_files:
                if pw["rework_count"] >= _MAX_REWORK_PER_FILE:
                    pw["status"] = "skipped"
                    log.append(self._log(
                        f"max rework reached for {pw['repo']}/{pw['path']} — auto-skipped"
                    ))

            # Recheck after auto-skip
            remaining_feedback = [pw for pw in pending if pw["status"] == "feedback"]
            if remaining_feedback:
                log.append(self._log(
                    f"{len(remaining_feedback)} file(s) need rework — routing back to code_worker"
                ))
                return {
                    "pending_writes": pending,
                    "status": "running",
                    "log_events": log,
                }
            else:
                # All feedback files were auto-skipped — proceed to write
                return self.execute({**state, "pending_writes": pending})

        # Otherwise, pause for user approval
        log.append(self._log(
            f"waiting for user to review {len(pending)} file(s)"
        ))
        return {
            "pending_writes": pending,
            "status": "awaiting_file_approval",
            "log_events": log,
        }


def decide(state: dict) -> str:
    """Conditional edge router for file_handler.

    Returns:
        "write" — all files decided, proceed to write + checkstyle
        "rework" — some files have feedback, route back to code_worker
        "wait" — should not happen (interrupt_before handles pause)
    """
    pending = state.get("pending_writes", [])

    if not pending:
        return "write"

    # Any files with feedback that haven't exceeded max rework?
    feedback_files = [
        pw for pw in pending
        if pw["status"] == "feedback" and pw["rework_count"] < _MAX_REWORK_PER_FILE
    ]
    if feedback_files:
        return "rework"

    # All decided (approved/skipped/written)?
    if all(pw["status"] in ("approved", "skipped", "written") for pw in pending):
        return "write"

    return "wait"


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = FileHandlerAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)