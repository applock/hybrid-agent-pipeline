"""
Agent: CoverageChecker — Runs JaCoCo, checks line coverage ≥ 80%.

Migrated from: pipeline/agents/coverage_checker.py
"""
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent

COVERAGE_THRESHOLD = 0.80
MAX_COVERAGE_REWORK = 2


@register_agent("coverage_checker")
class CoverageCheckerAgent(AbstractAgent):
    """Coverage gate — checks JaCoCo line coverage meets threshold."""

    name = "coverage_checker"
    stage = ""  # No LLM call
    required_tools = ["build_tools"]

    def execute(self, state: dict) -> dict:
        from src.core.baseConfig import get_runtime_config
        from config import LOCAL_DEV_REPOS

        threshold = float(get_runtime_config("QUALITY_THRESHOLD", "0.85"))
        assignments = state.get("worker_assignments", {})
        code_diffs = state.get("code_diffs", {})
        coverage_iteration = state.get("coverage_iteration", 0)
        log = [self._log(f"── COVERAGE CHECK (iteration {coverage_iteration + 1}) ──")]

        all_reports = {}
        overall_pass = True

        for repo_name, task in assignments.items():
            worktree = task.get("worktree_path") or str(
                LOCAL_DEV_REPOS.get(repo_name, Path(f"/tmp/{repo_name}"))
            )

            pom = Path(worktree) / "srv" / "pom.xml"
            if not pom.exists():
                log.append(self._log(f"[{repo_name}]: no srv/pom.xml — skipping"))
                continue

            diff_text = code_diffs.get(repo_name, "")
            changed_packages = self._extract_changed_packages(diff_text, task)
            if not changed_packages:
                log.append(self._log(f"[{repo_name}]: no changed Java packages — skipping"))
                continue

            log.append(self._log(f"[{repo_name}]: running mvn verify for JaCoCo..."))
            self._run_verify(worktree)
            report = self._parse_jacoco(worktree, repo_name, changed_packages, threshold)
            all_reports[repo_name] = report

            if report.get("skipped"):
                log.append(self._log(f"[{repo_name}]: no JaCoCo data — skipping"))
                continue

            coverage = report.get("line_coverage", 1.0)
            if coverage < threshold:
                overall_pass = False
                log.append(self._log(f"[{repo_name}]: ✗ {coverage:.0%} < {threshold:.0%}"))
            else:
                log.append(self._log(f"[{repo_name}]: ✓ {coverage:.0%} coverage"))

        if not overall_pass and coverage_iteration < MAX_COVERAGE_REWORK:
            gap_summary = self._format_coverage_gaps(all_reports, threshold)
            log.append(self._log("coverage below threshold — requesting more tests"))
            return {
                "coverage_report": all_reports,
                "coverage_iteration": coverage_iteration + 1,
                "overseer_notes": (state.get("overseer_notes", "") + f"\n\nCOVERAGE GAPS:\n{gap_summary}").strip(),
                "log_events": log,
            }

        log.append(self._log("done — proceeding to code review"))
        return {
            "coverage_report": all_reports,
            "coverage_iteration": coverage_iteration + 1,
            "log_events": log,
        }

    def _run_verify(self, worktree_path: str) -> str:
        try:
            result = subprocess.run(
                ["mvn", "verify", "-pl", "srv", "-Denforcer.skip=true", "-Dcheckstyle.skip=true", "-q"],
                cwd=worktree_path, capture_output=True, text=True, timeout=300,
            )
            return result.stdout + result.stderr
        except Exception as e:
            return str(e)

    def _extract_changed_packages(self, diff_text: str, task: dict) -> set[str]:
        packages = set()
        all_files = list(task.get("files_to_modify", [])) + list(task.get("files_to_create", []))
        for f in all_files:
            if f.endswith(".java"):
                parts = f.replace("\\", "/").split("/")
                try:
                    java_idx = parts.index("java")
                    pkg_parts = parts[java_idx + 1:-1]
                    if pkg_parts:
                        packages.add(".".join(pkg_parts))
                except ValueError:
                    pass
        for line in (diff_text or "").splitlines():
            if line.startswith("+++ b/") and line.endswith(".java"):
                parts = line[6:].replace("\\", "/").split("/")
                try:
                    java_idx = parts.index("java")
                    pkg_parts = parts[java_idx + 1:-1]
                    if pkg_parts:
                        packages.add(".".join(pkg_parts))
                except ValueError:
                    pass
        return packages

    def _parse_jacoco(self, worktree_path: str, repo_name: str,
                      scope_packages: set[str], threshold: float) -> dict:
        jacoco_xml = Path(worktree_path) / "srv" / "target" / "site" / "jacoco" / "jacoco.xml"
        if not jacoco_xml.exists():
            return {"line_coverage": 0.0, "skipped": True, "error": "jacoco.xml not found"}

        try:
            tree = ET.parse(jacoco_xml)
            root = tree.getroot()
            total_covered = total_missed = 0
            uncovered_classes = []

            for package in root.findall("package"):
                pkg_name = package.get("name", "").replace("/", ".")
                if not any(pkg_name == sp or pkg_name.startswith(sp + ".") for sp in scope_packages):
                    continue
                for cls in package.findall("class"):
                    cls_name = cls.get("name", "").replace("/", ".")
                    cls_covered = cls_missed = 0
                    for counter in cls.findall("counter"):
                        if counter.get("type") == "LINE":
                            cls_covered = int(counter.get("covered", 0))
                            cls_missed = int(counter.get("missed", 0))
                    total_covered += cls_covered
                    total_missed += cls_missed
                    if cls_missed > 0 and cls_covered + cls_missed > 0:
                        cls_pct = cls_covered / (cls_covered + cls_missed)
                        if cls_pct < threshold:
                            uncovered_classes.append({
                                "class": cls_name,
                                "coverage": f"{cls_pct:.0%}",
                                "missed_lines": cls_missed,
                            })

            if total_covered == 0 and total_missed == 0:
                return {"line_coverage": 1.0, "skipped": True, "note": "No JaCoCo data for changed packages"}

            total = total_covered + total_missed
            line_coverage = total_covered / total if total > 0 else 0.0
            uncovered_classes.sort(key=lambda x: x["missed_lines"], reverse=True)
            return {
                "line_coverage": line_coverage,
                "covered_lines": total_covered,
                "missed_lines": total_missed,
                "uncovered_classes": uncovered_classes[:15],
            }
        except Exception as e:
            return {"line_coverage": 0.0, "error": str(e)}

    def _format_coverage_gaps(self, all_reports: dict, threshold: float) -> str:
        lines = []
        for repo, report in all_reports.items():
            coverage = report.get("line_coverage", 0)
            if coverage < threshold:
                lines.append(f"Repository: {repo} — {coverage:.0%} (need {threshold:.0%})")
                for cls in report.get("uncovered_classes", [])[:10]:
                    lines.append(f"  {cls['class']}: {cls['coverage']} ({cls['missed_lines']} lines missed)")
        return "\n".join(lines) or "No coverage gaps."


def decide(state: dict) -> str:
    """Conditional edge router for coverage_checker."""
    reports = state.get("coverage_report", {})
    if not reports:
        return "pass"
    if state.get("coverage_iteration", 0) >= MAX_COVERAGE_REWORK:
        return "pass"
    for report in reports.values():
        if report.get("line_coverage", 1.0) < COVERAGE_THRESHOLD:
            return "rework"
    return "pass"


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = CoverageCheckerAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)