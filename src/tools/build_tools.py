"""
Build Tools — Maven test runner, checkstyle runner, H2 schema reader.

run_checkstyle is used both as a reusable tool inside code_worker/review_implementer
(inner self-correction loop) and by the graph-level checkstyle_checker nodes.

Migrated from: tools/build_tools.py
"""
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from src.tools.baseTool import AbstractTool
from src.core.registry import register_tool
from src.core.exceptions import ToolError
from config import LOCAL_DEV_REPOS


@register_tool("build_tools")
class BuildTools(AbstractTool):
    """Maven build, test, and checkstyle operations."""

    name = "build_tools"

    def execute(self, action: str = "test", **kwargs) -> dict:
        """
        Dispatch to the appropriate build action.
        Actions: test, compile, checkstyle, h2_schema, parse_test_results
        """
        if action == "test":
            return {"output": self.run_maven_tests(**kwargs)}
        elif action == "compile":
            success, output = self.run_maven_compile(**kwargs)
            return {"success": success, "output": output}
        elif action == "checkstyle":
            return self.run_checkstyle(**kwargs)
        elif action == "h2_schema":
            return {"schema": self.get_h2_schema_summary()}
        elif action == "parse_test_results":
            return self.parse_test_results(**kwargs)
        else:
            raise ToolError(message=f"Unknown build action: {action}", tool=self.name)

    def run_maven_tests(self, worktree_path: str = "", repo_name: str = "",
                        test_class: str | None = None, **kwargs) -> str:
        """
        Run Maven tests in a worktree.
        Returns stdout + stderr as a single string (truncated to last 4000 chars).
        """
        cmd = ["mvn", "test", "-pl", "srv", "-Denforcer.skip=true", "-Dcheckstyle.skip=true"]
        if test_class:
            cmd += [f"-Dtest={test_class}"]

        try:
            result = self._run_subprocess(cmd, cwd=worktree_path, timeout=300)
            output = result.stdout + result.stderr
            return output[-4000:] if len(output) > 4000 else output
        except ToolError as e:
            return f"ERROR: {e.message}"

    def run_maven_compile(self, worktree_path: str = "", **kwargs) -> tuple[bool, str]:
        """Quick compile check before running full tests. Returns (success, output)."""
        cmd = ["mvn", "compile", "-pl", "srv", "-Denforcer.skip=true", "-Dcheckstyle.skip=true", "-q"]
        try:
            result = self._run_subprocess(cmd, cwd=worktree_path, timeout=120)
            success = result.returncode == 0
            return success, (result.stdout + result.stderr)[-2000:]
        except ToolError as e:
            return False, e.message

    def run_checkstyle(self, worktree_path: str = "", **kwargs) -> dict:
        """
        Run mvn checkstyle:check and return structured results.
        Returns: {"violations": [...], "passed": bool, "summary": str}
        """
        cmd = ["mvn", "checkstyle:check", "-pl", "srv", "-Denforcer.skip=true", "-q"]
        try:
            self._run_subprocess(cmd, cwd=worktree_path, timeout=120)
        except ToolError as e:
            return {"violations": [], "passed": False, "summary": e.message}

        violations = self.parse_checkstyle_xml(worktree_path)
        passed = len(violations) == 0
        summary = (
            "No violations — checkstyle clean"
            if passed
            else self.format_violations_summary(violations)
        )
        return {"violations": violations, "passed": passed, "summary": summary}

    def parse_checkstyle_xml(self, worktree_path: str, **kwargs) -> list[dict]:
        """Parse srv/target/checkstyle-result.xml and return list of violation dicts."""
        xml_path = Path(worktree_path) / "srv" / "target" / "checkstyle-result.xml"
        if not xml_path.exists():
            return []

        violations = []
        try:
            tree = ET.parse(xml_path)
            root = tree.getroot()
            for file_elem in root.findall("file"):
                file_name = file_elem.get("name", "")
                try:
                    rel = Path(file_name).relative_to(worktree_path)
                    file_name = str(rel)
                except ValueError:
                    pass
                for error in file_elem.findall("error"):
                    violations.append({
                        "file": file_name,
                        "line": int(error.get("line", 0)),
                        "rule": error.get("source", "").split(".")[-1],
                        "message": error.get("message", ""),
                        "severity": error.get("severity", "error"),
                    })
        except ET.ParseError:
            pass

        return violations

    def get_h2_schema_summary(self, **kwargs) -> str:
        """Read the local H2 database schema from the default location."""
        ses_path = LOCAL_DEV_REPOS.get("sourcing-event-service")
        if not ses_path:
            return "H2 schema not available (sourcing-event-service repo not found)"

        h2_db = ses_path.parent / "local-h2-db.mv.db"
        if not h2_db.exists():
            return "H2 database file not found (start the service once to initialise it)"

        schema_files = list(ses_path.rglob("*.hdbcds")) + list(ses_path.rglob("schema.sql"))
        if schema_files:
            content = schema_files[0].read_text(encoding="utf-8", errors="replace")
            return f"Schema source: {schema_files[0].name}\n{content[:3000]}"

        return f"H2 DB exists at {h2_db} — schema readable via H2 TCP server or CDS SQL files"

    def parse_test_results(self, mvn_output: str = "", **kwargs) -> dict:
        """Extract test counts from Maven Surefire output."""
        pattern = r"Tests run: (\d+), Failures: (\d+), Errors: (\d+), Skipped: (\d+)"
        matches = re.findall(pattern, mvn_output)
        if not matches:
            return {"total": 0, "passed": 0, "failed": 0, "errors": 0, "skipped": 0}

        total = failures = errors = skipped = 0
        for m in matches:
            total += int(m[0])
            failures += int(m[1])
            errors += int(m[2])
            skipped += int(m[3])

        passed = total - failures - errors - skipped
        return {"total": total, "passed": passed, "failed": failures, "errors": errors, "skipped": skipped}

    @staticmethod
    def format_violations_summary(violations: list[dict], cap: int = 20) -> str:
        lines = [f"{len(violations)} checkstyle violation(s):"]
        for v in violations[:cap]:
            lines.append(f"  {v['file']}:{v['line']} [{v['rule']}] {v['message']}")
        if len(violations) > cap:
            lines.append(f"  ... and {len(violations) - cap} more")
        return "\n".join(lines)


# ── Backward-compatible function API ──────────────────────────────────────────
_tool = BuildTools()


def run_maven_tests(worktree_path: str, repo_name: str, test_class: str | None = None) -> str:
    return _tool.run_maven_tests(worktree_path=worktree_path, repo_name=repo_name, test_class=test_class)


def run_maven_compile(worktree_path: str) -> tuple[bool, str]:
    return _tool.run_maven_compile(worktree_path=worktree_path)


def run_checkstyle(worktree_path: str) -> dict:
    return _tool.run_checkstyle(worktree_path=worktree_path)


def parse_checkstyle_xml(worktree_path: str) -> list[dict]:
    return _tool.parse_checkstyle_xml(worktree_path=worktree_path)


def get_h2_schema_summary() -> str:
    return _tool.get_h2_schema_summary()


def parse_test_results(mvn_output: str) -> dict:
    return _tool.parse_test_results(mvn_output=mvn_output)


def format_violations_summary(violations: list[dict], cap: int = 20) -> str:
    return BuildTools.format_violations_summary(violations, cap)
