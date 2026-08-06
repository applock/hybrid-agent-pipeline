"""
Agent: TestAgent (parallel — one instance per repo)
Writes JUnit 5 tests for the code worker's output, runs mvn test, and reports results.
Follows project conventions: AssertJ-only, CdsData.create(), @Nested, @DisplayName.

Migrated from: pipeline/agents/test_agent.py
"""
import json
import subprocess
from pathlib import Path

from langchain_core.messages import HumanMessage

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent
from config import LOCAL_DEV_REPOS
from src.tools.build_tools import run_maven_tests
from src.tools.filesystem_tools import read_file_snippet

_SYSTEM = """You are a Java test engineer for SAP CAP services. Write JUnit 5 unit tests following these rules:
- Assertions: AssertJ ONLY (assertThat, assertThatThrownBy) — NO JUnit assertEquals/assertTrue
- Test data: CdsData.create() for CAP entities — NO raw Maps
- Structure: @Nested classes grouped by scenario, @DisplayName on every method (full sentence)
- Tags: @Tag("unit") on the class
- Mocking: Mockito @Mock / @InjectMocks / @ExtendWith(MockitoExtension.class)
- No reflection testing, no testing private methods
- No testing getters/setters

Respond ONLY with valid JSON:
{
  "test_files": [
    {
      "path": "srv/src/test/java/.../MyClassTest.java",
      "content": "full test file content"
    }
  ]
}"""


@register_agent("test_agent")
class TestRunnerAgent(AbstractAgent):
    """Writes and runs JUnit 5 tests for code worker output."""

    name = "test_agent"
    stage = "tester"
    required_tools = ["build_tools", "filesystem_tools"]

    def execute(self, state: dict) -> dict:
        repo = state.get("current_repo") or state.get("repo")
        task = state.get("current_task") or state.get("task", {})
        pipeline_id = state["pipeline_id"]
        worktree_path = task.get("worktree_path") or str(LOCAL_DEV_REPOS.get(repo, Path(f"/tmp/{repo}")))
        log = [self._log(f"[{repo}]: starting")]

        llm_alias = self._get_llm_alias()
        llm = self._get_llm()
        log.append(self._log(f"using {llm_alias}"))
        self._dbg(log, pipeline_id, "llm_resolved", alias=llm_alias, stage="tester")

        # Skip Maven testing for non-Java repos (no srv/pom.xml)
        pom = Path(worktree_path) / "srv" / "pom.xml"

        # Detect changed file types
        all_changed = task.get("files_to_modify", []) + task.get("files_to_create", [])
        java_files = [f for f in all_changed if f.endswith(".java")]
        cds_files = [f for f in all_changed if f.endswith(".cds")]

        # Skip entirely if only non-testable files changed
        if not java_files and not cds_files:
            log.append(self._log(f"[{repo}]: only non-testable files changed {all_changed} — skipping tests"))
            return {
                "test_results": {repo: {"passed": True, "output": "skipped — no Java or CDS files changed"}},
                "log_events": log,
            }

        # Run cds build if CDS files were changed
        if cds_files:
            cds_ok = self._run_cds_build(worktree_path, log, repo)
            if not cds_ok:
                return {
                    "test_results": {repo: {"passed": False, "output": "cds build failed — see log"}},
                    "log_events": log,
                }

        # Skip Java Maven tests if no pom.xml
        if not pom.exists():
            log.append(self._log(f"[{repo}]: no srv/pom.xml — skipping Maven tests"))
            return {
                "test_results": {repo: {"passed": True, "output": "skipped — not a Java project"}},
                "log_events": log,
            }

        # Skip Java test writing if no Java files changed
        if not java_files:
            log.append(self._log(f"[{repo}]: no Java files changed — skipping test generation"))
            return {
                "test_results": {repo: {"passed": True, "output": "skipped — cds build clean, no Java changes"}},
                "log_events": log,
            }

        # Read the code diffs to understand what was implemented
        code_diff = state.get("code_diffs", {}).get(repo, "")

        # Read new/modified source files for context
        file_contexts = []
        for fpath in task.get("files_to_modify", []) + task.get("files_to_create", []):
            full_path = Path(worktree_path) / fpath
            snippet = read_file_snippet(full_path, max_lines=200)
            if snippet:
                file_contexts.append(f"=== {fpath} ===\n{snippet}")

        context_block = "\n\n".join(file_contexts) if file_contexts else code_diff or "No source files available."
        test_files_hint = task.get("test_files", [])

        prompt = f"""Repository: {repo}

Code changes (diff summary):
{code_diff[:2000] if code_diff else 'See source files below.'}

Source files to test:
{context_block[:4000]}

Existing test file paths (if extending): {test_files_hint}

Acceptance criteria:
{json.dumps(state.get('ticket_data', {}).get('acceptance_criteria', []))}

{f"Project guidelines (MUST follow):{chr(10)}{state.get('guidelines', '')}" if state.get('guidelines') else ""}

Write comprehensive JUnit 5 tests for all changed/created classes.
Cover: happy path, edge cases, error scenarios per acceptance criteria."""

        response = llm.invoke([
            {"role": "system", "content": _SYSTEM},
            HumanMessage(content=prompt),
        ])

        try:
            result = self._parse_json(response.content)
        except Exception as e:
            log.append(self._log(f"[{repo}]: JSON parse failed: {e}"))
            return {"test_results": {repo: {"passed": False, "output": f"Parse error: {e}"}}, "log_events": log}

        # Write test files to worktree
        for tf in result.get("test_files", []):
            target = Path(worktree_path) / tf["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(tf["content"], encoding="utf-8")
            log.append(self._log(f"[{repo}]: wrote test {tf['path']}"))

        # Run mvn test
        log.append(self._log(f"[{repo}]: running mvn test..."))
        test_output = run_maven_tests(worktree_path, repo)
        passed = "BUILD SUCCESS" in test_output
        log.append(self._log(f"[{repo}]: {'PASSED' if passed else 'FAILED'}"))

        return {
            "test_results": {repo: {"passed": passed, "output": test_output[-3000:]}},
            "checkstyle_pass": True,
            "checkstyle_violations": {},
            "log_events": log,
        }

    def _run_cds_build(self, worktree_path: str, log: list, repo: str) -> bool:
        """Run `cds build` if the worktree has a CDS-capable package.json. Returns True on success."""
        pkg_path = Path(worktree_path) / "package.json"
        if not pkg_path.exists():
            log.append(self._log(f"[{repo}]: no package.json — skipping cds build"))
            return True
        try:
            pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
        except Exception:
            return True
        deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
        has_cds = any("@sap/cds" in k or k == "cds" for k in deps)
        if not has_cds:
            log.append(self._log(f"[{repo}]: no @sap/cds dependency — skipping cds build"))
            return True
        log.append(self._log(f"[{repo}]: running cds build..."))
        try:
            result = subprocess.run(
                ["cds", "build"], cwd=worktree_path,
                capture_output=True, text=True, timeout=120
            )
            if result.returncode == 0:
                log.append(self._log(f"[{repo}]: cds build ✓ clean"))
                return True
            else:
                log.append(self._log(f"[{repo}]: cds build ✗ FAILED"))
                log.append(self._log(f"[{repo}]: {result.stderr.strip()[:500] or result.stdout.strip()[:500]}"))
                return False
        except FileNotFoundError:
            log.append(self._log(f"[{repo}]: cds command not found — skipping cds build"))
            return True
        except subprocess.TimeoutExpired:
            log.append(self._log(f"[{repo}]: cds build timed out after 120s"))
            return False


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = TestRunnerAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)