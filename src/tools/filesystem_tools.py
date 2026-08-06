"""
Filesystem Tools — file reading, grep, listing, @-ref expansion.

Used by feasibility_scanner, code_worker, review_implementer, plain_text_input.

Migrated from: tools/filesystem_tools.py
"""
import subprocess
from pathlib import Path

from src.tools.baseTool import AbstractTool
from src.core.registry import register_tool
from src.core.exceptions import ToolError

_SEARCH_EXCLUDE_DIRS = {".git", "node_modules", ".venv", "target", "__pycache__", ".idea", "dist", "build"}


@register_tool("filesystem_tools")
class FilesystemTools(AbstractTool):
    """File reading, grep, listing, and @-ref expansion operations."""

    name = "filesystem_tools"

    def execute(self, action: str = "read", **kwargs) -> dict:
        """Dispatch to the appropriate filesystem action."""
        if action == "read":
            return {"content": self.read_file_snippet(**kwargs)}
        elif action == "list_packages":
            return {"packages": self.list_java_packages(**kwargs)}
        elif action == "list_files":
            return {"files": self.list_files_in_dir(**kwargs)}
        elif action == "grep":
            return {"hits": self.grep_codebase(**kwargs)}
        elif action == "search_by_name":
            return {"results": self.search_files_by_name(**kwargs)}
        elif action == "expand_refs":
            return {"text": self.expand_at_refs(**kwargs)}
        else:
            raise ToolError(message=f"Unknown filesystem action: {action}", tool=self.name)

    def read_file_snippet(self, path: str | Path = "", max_lines: int | None = None, **kwargs) -> str:
        """Read up to max_lines from a file, returning empty string if not found."""
        if max_lines is None:
            from config import MAX_CONTEXT_LINES
            max_lines = MAX_CONTEXT_LINES

        path = Path(path)
        if not path.exists():
            return ""
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            snippet = "\n".join(lines[:max_lines])
            if len(lines) > max_lines:
                snippet += f"\n... ({len(lines) - max_lines} more lines)"
            return snippet
        except Exception:
            return ""

    def list_java_packages(self, repo_path: str | Path = "", **kwargs) -> list[str]:
        """Return unique Java package names found in the repo."""
        repo_path = Path(repo_path)
        packages = set()
        try:
            for java_file in repo_path.rglob("*.java"):
                if "test" in str(java_file).lower():
                    continue
                try:
                    for line in java_file.read_text(encoding="utf-8", errors="replace").splitlines()[:3]:
                        if line.startswith("package "):
                            packages.add(line.replace("package ", "").rstrip(";").strip())
                            break
                except Exception:
                    pass
        except Exception:
            pass
        return sorted(packages)

    def list_files_in_dir(self, path: str | Path = "", extension: str = ".java",
                          max_files: int = 50, **kwargs) -> list[str]:
        """List files with a given extension, relative to path."""
        path = Path(path)
        if not path.exists():
            return []
        try:
            files = [str(f.relative_to(path)) for f in path.rglob(f"*{extension}")]
            return files[:max_files]
        except Exception:
            return []

    def grep_codebase(self, search_term: str = "", repo_paths: list = None,
                      max_hits: int = 10, **kwargs) -> list[str]:
        """Grep all repos for a search term. Returns list of match strings."""
        if repo_paths is None:
            repo_paths = []
        results = []
        for repo_path in repo_paths:
            repo_path = Path(repo_path)
            if not repo_path.exists():
                continue
            try:
                result = self._run_subprocess(
                    ["grep", "-rn", "--include=*.java", "--include=*.cds", "-l",
                     search_term, str(repo_path)],
                    timeout=15
                )
                for match_file in result.stdout.strip().splitlines():
                    results.append(f"{repo_path.name}:{Path(match_file).relative_to(repo_path)}")
                    if len(results) >= max_hits:
                        return results
            except ToolError:
                pass
        return results

    def search_files_by_name(self, active_repos: dict = None, q: str = "",
                             limit: int = 15, **kwargs) -> list[dict]:
        """Search files/dirs by name fragment across active repos."""
        if not q or not active_repos:
            return []
        q_lower = q.lower()
        results = []
        for repo_name, repo_path in active_repos.items():
            repo_path = Path(repo_path)
            if not repo_path.exists():
                continue
            try:
                for item in repo_path.rglob("*"):
                    if any(part in _SEARCH_EXCLUDE_DIRS for part in item.parts):
                        continue
                    if q_lower not in item.name.lower():
                        continue
                    rel = str(item.relative_to(repo_path))
                    results.append({
                        "repo": repo_name,
                        "relative_path": rel,
                        "filename": item.name,
                        "type": "dir" if item.is_dir() else "file",
                    })
                    if len(results) >= limit * 3:
                        break
            except Exception:
                pass

        def _rank(r: dict) -> tuple:
            name = r["filename"].lower()
            return (0 if name == q_lower else 1 if name.startswith(q_lower) else 2,
                    len(name), r["repo"])

        results.sort(key=_rank)
        return results[:limit]

    def expand_at_refs(self, text: str = "", refs: list = None,
                       active_repos: dict = None, max_lines: int = 150, **kwargs) -> str:
        """Expand @-mention file references into inline content."""
        if not refs:
            return text
        if active_repos is None:
            active_repos = {}
        sections = []
        for ref in refs:
            repo_path = active_repos.get(ref.get("repo", ""))
            rel = ref.get("relative_path", "")
            if not repo_path or not rel:
                continue
            full_path = Path(repo_path) / rel
            content = self.read_file_snippet(path=full_path, max_lines=max_lines)
            if content:
                sections.append(f"### {ref['repo']}/{rel}\n```\n{content}\n```")
        if not sections:
            return text
        return text + "\n\n## Referenced Files\n\n" + "\n\n".join(sections)


# ── Backward-compatible function API ──────────────────────────────────────────
_tool = FilesystemTools()


def read_file_snippet(path: Path, max_lines: int | None = None) -> str:
    return _tool.read_file_snippet(path=path, max_lines=max_lines)


def list_java_packages(repo_path: Path) -> list[str]:
    return _tool.list_java_packages(repo_path=repo_path)


def list_files_in_dir(path: Path, extension: str = ".java", max_files: int = 50) -> list[str]:
    return _tool.list_files_in_dir(path=path, extension=extension, max_files=max_files)


def grep_codebase(search_term: str, repo_paths: list[Path], max_hits: int = 10) -> list[str]:
    return _tool.grep_codebase(search_term=search_term, repo_paths=repo_paths, max_hits=max_hits)


def search_files_by_name(active_repos: dict[str, Path], q: str, limit: int = 15) -> list[dict]:
    return _tool.search_files_by_name(active_repos=active_repos, q=q, limit=limit)


def expand_at_refs(text: str, refs: list[dict], active_repos: dict[str, Path],
                   max_lines: int = 150) -> str:
    return _tool.expand_at_refs(text=text, refs=refs, active_repos=active_repos, max_lines=max_lines)