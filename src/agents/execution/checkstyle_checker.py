"""
Agent: CheckstyleChecker (reusable — wired into graph.yaml at 3 points)

Runs `mvn checkstyle:check -pl srv` in each active worktree, parses the XML result.
Three decide_* functions allow graph.yaml to wire each instance independently.

Migrated from: pipeline/agents/checkstyle_checker.py
"""
from pathlib import Path

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent
from src.utils.logger import dbg

# Import tools directly (these will be migrated to AbstractTool later)
from src.tools.build_tools import run_checkstyle, format_violations_summary

MAX_CHECKSTYLE_REWORK = 3


@register_agent("checkstyle_after_code")
@register_agent("checkstyle_after_tests")
@register_agent("checkstyle_after_review")
class CheckstyleCheckerAgent(AbstractAgent):
    """Runs checkstyle on all worktrees and reports violations."""

    name = "checkstyle_checker"
    stage = ""  # No LLM call
    required_tools = ["build_tools"]

    def execute(self, state: dict) -> dict:
        from config import LOCAL_DEV_REPOS

        assignments = state.get("worker_assignments", {})
        log = [self._log(f"── STYLE CHECK on {len(assignments)} repo(s) ──")]

        all_violations: dict[str, list] = {}
        overall_pass = True

        for repo_name, task in assignments.items():
            worktree = task.get("worktree_path") or str(
                LOCAL_DEV_REPOS.get(repo_name, Path(f"/tmp/{repo_name}"))
            )

            # Skip repos with no Java Maven structure
            pom = Path(worktree) / "srv" / "pom.xml"
            if not pom.exists():
                log.append(self._log(f"[{repo_name}]: no srv/pom.xml — skipping"))
                continue

            log.append(self._log(f"[{repo_name}]: running mvn checkstyle:check..."))
            result = run_checkstyle(worktree)
            violations = result["violations"]

            if violations:
                all_violations[repo_name] = violations
                overall_pass = False
                log.append(self._log(f"[{repo_name}]: ✗ {len(violations)} violation(s) found"))
                for v in violations[:5]:
                    log.append(self._log(
                        f"[{repo_name}]:   • {v['file']}:{v['line']} [{v['rule']}] {v['message'][:80]}"
                    ))
                if len(violations) > 5:
                    log.append(self._log(f"[{repo_name}]:   ... and {len(violations)-5} more"))
            else:
                log.append(self._log(f"[{repo_name}]: ✓ clean"))

        if overall_pass:
            log.append(self._log("✓ ALL REPOS CLEAN — proceeding"))
            return {
                "checkstyle_violations": {},
                "checkstyle_pass": True,
                "log_events": log,
            }

        total = sum(len(v) for v in all_violations.values())
        log.append(self._log(f"✗ {total} total violation(s) — routing back to fix"))
        violation_summary = format_violations_summary(
            [v for vs in all_violations.values() for v in vs]
        )
        existing_notes = state.get("overseer_notes", "")
        return {
            "checkstyle_violations": all_violations,
            "checkstyle_pass": False,
            "overseer_notes": f"{existing_notes}\n\nCHECKSTYLE VIOLATIONS TO FIX:\n{violation_summary}".strip(),
            "log_events": log,
        }


def _decide(state: dict, gate: str) -> str:
    """Shared decide logic."""
    passed = state.get("checkstyle_pass", False)
    violations = state.get("checkstyle_violations", {})
    total_v = sum(len(v) for v in violations.values())
    result = "pass" if passed else "rework"
    dbg([], state.get("pipeline_id", "?"), "checkstyle_decide", gate,
        checkstyle_pass=passed, total_violations=total_v, routing_to=result)
    return result


def decide_after_code(state: dict) -> str:
    return _decide(state, "after_code")


def decide_after_tests(state: dict) -> str:
    return _decide(state, "after_tests")


def decide_after_review(state: dict) -> str:
    return _decide(state, "after_review")


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = CheckstyleCheckerAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)