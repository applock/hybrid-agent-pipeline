"""
Git Tools — worktree management, diff, commit.

Migrated from: tools/git_tools.py
"""
from pathlib import Path

from src.tools.baseTool import AbstractTool
from src.core.registry import register_tool
from src.core.exceptions import ToolError
from config import WORKTREE_BASE, LOCAL_DEV_REPOS


@register_tool("git_tools")
class GitTools(AbstractTool):
    """Git worktree management, diff, and commit operations."""

    name = "git_tools"

    def execute(self, action: str = "diff", **kwargs) -> dict:
        """Dispatch to the appropriate git action."""
        if action == "setup_worktree":
            path = self.setup_worker_worktree(**kwargs)
            return {"worktree_path": str(path)}
        elif action == "remove_worktree":
            self.remove_worker_worktree(**kwargs)
            return {"removed": True}
        elif action == "diff":
            return {"diff": self.get_diff(**kwargs)}
        elif action == "commit":
            return {"sha": self.commit_worker_changes(**kwargs)}
        elif action == "list_changed":
            return {"files": self.list_changed_files(**kwargs)}
        else:
            raise ToolError(message=f"Unknown git action: {action}", tool=self.name)

    def setup_worker_worktree(self, repo_path: str | Path = "", pipeline_id: str = "",
                              repo_name: str = "", **kwargs) -> Path:
        """
        Create a git worktree for an isolated worker branch.
        Branch name: agent/{pipeline_id}/{repo_name}
        Returns the worktree path.
        """
        repo_path = Path(repo_path)
        branch = f"agent/{pipeline_id}/{repo_name}"
        worktree = WORKTREE_BASE / pipeline_id / repo_name
        worktree.parent.mkdir(parents=True, exist_ok=True)

        # Check if worktree already exists (resume case)
        result = self._run_subprocess(
            ["git", "worktree", "list", "--porcelain"],
            cwd=str(repo_path)
        )
        if str(worktree) in result.stdout:
            return worktree

        try:
            self._run_subprocess(
                ["git", "worktree", "add", "-b", branch, str(worktree)],
                cwd=str(repo_path)
            )
        except ToolError:
            # Branch might already exist — try without -b
            self._run_subprocess(
                ["git", "worktree", "add", str(worktree), branch],
                cwd=str(repo_path)
            )
        return worktree

    def remove_worker_worktree(self, repo_path: str | Path = "", pipeline_id: str = "",
                               repo_name: str = "", **kwargs) -> None:
        """Remove a worktree (called after merge or abandonment)."""
        repo_path = Path(repo_path)
        worktree = WORKTREE_BASE / pipeline_id / repo_name
        branch = f"agent/{pipeline_id}/{repo_name}"
        try:
            self._run_subprocess(
                ["git", "worktree", "remove", "--force", str(worktree)],
                cwd=str(repo_path)
            )
        except ToolError:
            pass
        try:
            self._run_subprocess(
                ["git", "branch", "-D", branch],
                cwd=str(repo_path)
            )
        except ToolError:
            pass

    def get_diff(self, worktree_path: str = "", **kwargs) -> str:
        """Return unified diff of all changes in a worktree."""
        try:
            result = self._run_subprocess(
                ["git", "diff"],
                cwd=worktree_path, timeout=30
            )
            return result.stdout[:8000]
        except ToolError:
            return ""

    def commit_worker_changes(self, worktree_path: str = "", pipeline_id: str = "",
                              ticket_id: str = "", repo_name: str = "", **kwargs) -> str:
        """Stage all changes and commit in a worktree. Returns commit SHA."""
        try:
            self._run_subprocess(["git", "add", "-A"], cwd=worktree_path)
            msg = f"feat({ticket_id}): agent pipeline changes\n\nPipeline run: {pipeline_id}"
            result = self._run_subprocess(
                ["git", "commit", "-m", msg],
                cwd=worktree_path
            )
            for line in result.stdout.splitlines():
                if "]" in line:
                    return line.split("]")[0].split("[")[-1].strip()
        except ToolError as e:
            return f"commit failed: {e.message}"
        return ""

    def list_changed_files(self, worktree_path: str = "", **kwargs) -> list[str]:
        """Return list of files changed vs HEAD."""
        try:
            result = self._run_subprocess(
                ["git", "diff", "--name-only", "HEAD"],
                cwd=worktree_path, timeout=15
            )
            return [f for f in result.stdout.strip().splitlines() if f]
        except ToolError:
            return []


# ── Backward-compatible function API ──────────────────────────────────────────
_tool = GitTools()


def setup_worker_worktree(repo_path: Path, pipeline_id: str, repo_name: str) -> Path:
    return _tool.setup_worker_worktree(repo_path=repo_path, pipeline_id=pipeline_id, repo_name=repo_name)


def remove_worker_worktree(repo_path: Path, pipeline_id: str, repo_name: str) -> None:
    _tool.remove_worker_worktree(repo_path=repo_path, pipeline_id=pipeline_id, repo_name=repo_name)


def get_diff(worktree_path: str) -> str:
    return _tool.get_diff(worktree_path=worktree_path)


def commit_worker_changes(worktree_path: str, pipeline_id: str, ticket_id: str, repo_name: str) -> str:
    return _tool.commit_worker_changes(worktree_path=worktree_path, pipeline_id=pipeline_id,
                                       ticket_id=ticket_id, repo_name=repo_name)


def list_changed_files(worktree_path: str) -> list[str]:
    return _tool.list_changed_files(worktree_path=worktree_path)