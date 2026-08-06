"""
Agent: FinalGate — Last quality gate.
Runs `mvn test -pl srv` in every active worktree. If all pass: commit + Jira update.

Migrated from: pipeline/agents/final_gate.py
"""
from pathlib import Path

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent

MAX_FINAL_REWORK = 2


@register_agent("final_gate")
class FinalGateAgent(AbstractAgent):
    """Final build + commit gate."""

    name = "final_gate"
    stage = ""  # No LLM call
    required_tools = ["build_tools", "git_tools"]

    def execute(self, state: dict) -> dict:
        from config import LOCAL_DEV_REPOS
        from src.tools.build_tools import run_maven_tests, parse_test_results
        from src.tools.git_tools import commit_worker_changes
        from src.tools.jira_mcp import update_jira_issue

        assignments = state.get("worker_assignments", {})
        review_iteration = state.get("review_iteration", 0)
        log = [self._log(f"── FINAL BUILD & TEST ({len(assignments)} repo(s)) ──")]

        final_results: dict[str, dict] = {}
        all_passed = True

        for repo_name, task in assignments.items():
            worktree = task.get("worktree_path") or str(
                LOCAL_DEV_REPOS.get(repo_name, Path(f"/tmp/{repo_name}"))
            )
            srv_path = Path(worktree) / "srv"
            if not srv_path.exists():
                log.append(self._log(f"[{repo_name}]: ⚠ no srv/ module — skipping"))
                continue

            log.append(self._log(f"[{repo_name}]: running mvn test -pl srv ..."))
            output = run_maven_tests(worktree, repo_name)
            passed = "BUILD SUCCESS" in output
            stats = parse_test_results(output)
            final_results[repo_name] = {"passed": passed, "output": output[-2000:], "stats": stats}

            if passed:
                log.append(self._log(
                    f"[{repo_name}]: ✓ BUILD SUCCESS — {stats.get('passed', 0)}/{stats.get('total', 0)} tests passed"
                ))
            else:
                all_passed = False
                log.append(self._log(
                    f"[{repo_name}]: ✗ BUILD FAILED — {stats.get('failed', 0)} failures"
                ))
                last_lines = [l for l in output.splitlines()[-15:] if l.strip()]
                for line in last_lines:
                    log.append(self._log(f"[{repo_name}]:   {line}"))

        if all_passed:
            log.append(self._log("all builds passed — committing and updating Jira"))
            commit_shas = self._commit_all(state, assignments, log)
            self._update_jira(state, commit_shas, log)
            return {
                "test_results": final_results,
                "status": "done",
                "log_events": log,
            }

        if review_iteration >= MAX_FINAL_REWORK:
            log.append(self._log("max rework iterations reached — escalating to user"))
            return {
                "test_results": final_results,
                "status": "needs_review",
                "log_events": log,
            }

        log.append(self._log("routing back to review_implementer with failure details"))
        return {
            "test_results": final_results,
            "review_iteration": review_iteration + 1,
            "code_review_comments": [
                {
                    "file": repo,
                    "line": 0,
                    "severity": "MUST",
                    "comment": f"Build/test failed in {repo}",
                    "suggestion": details.get("output", "")[-500:],
                }
                for repo, details in final_results.items()
                if not details.get("passed")
            ],
            "overseer_notes": self._format_failures(final_results),
            "log_events": log,
        }

    def _commit_all(self, state: dict, assignments: dict, log: list) -> dict[str, str]:
        from src.tools.git_tools import commit_worker_changes

        pipeline_id = state["pipeline_id"]
        ticket_id = state.get("jira_ticket_id") or "TASK"
        shas = {}
        for repo_name, task in assignments.items():
            worktree = task.get("worktree_path")
            if not worktree:
                continue
            sha = commit_worker_changes(worktree, pipeline_id, ticket_id, repo_name)
            shas[repo_name] = sha
            log.append(self._log(f"[{repo_name}]: committed {sha}"))
        return shas

    def _update_jira(self, state: dict, commit_shas: dict, log: list) -> None:
        from src.tools.jira_mcp import update_jira_issue

        ticket_id = state.get("jira_ticket_id")
        if not ticket_id:
            return
        score = state.get("quality_score", 0)
        sha_lines = "\n".join(f"  {repo}: {sha}" for repo, sha in commit_shas.items())
        comment = (
            f"✅ Agent pipeline completed successfully\n\n"
            f"Quality score: {score:.0%}\n"
            f"Commits:\n{sha_lines}\n\n"
            f"Pipeline ID: {state['pipeline_id']}"
        )
        try:
            update_jira_issue(ticket_id, comment)
            log.append(self._log(f"Jira comment posted on {ticket_id}"))
        except Exception as e:
            log.append(self._log(f"Jira update failed: {e}"))

    def _format_failures(self, results: dict) -> str:
        lines = []
        for repo, r in results.items():
            if not r.get("passed"):
                lines.append(f"FAILED: {repo}")
                lines.append(r.get("output", "")[-300:])
        return "\n".join(lines)


def decide(state: dict) -> str:
    """Conditional edge router for final_gate."""
    status = state.get("status", "")
    if status == "done":
        return "done"
    if status == "needs_review":
        return "escalate"
    if state.get("review_iteration", 0) >= MAX_FINAL_REWORK:
        return "escalate"
    return "rework"


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = FinalGateAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)