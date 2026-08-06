"""
Phase 0 sanity check: verify no legacy imports remain after codebase consolidation.

Asserts that no file in src/, tests/, or main.py imports from the deleted
'pipeline' or 'tools' (bare) packages.
"""
import ast
import os
from pathlib import Path


_PROJECT_ROOT = Path(__file__).parent.parent


def _check_file(path: Path, violations: list[str]) -> None:
    """Parse a Python file and check for legacy imports."""
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (SyntaxError, UnicodeDecodeError):
        return  # skip unparseable files

    rel = path.relative_to(_PROJECT_ROOT)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            # Catch: from pipeline.* or from tools.* (but NOT from src.tools.*)
            if node.module.startswith("pipeline"):
                violations.append(f"  {rel}:{node.lineno} — from {node.module} import ...")
            elif node.module == "tools" or node.module.startswith("tools."):
                violations.append(f"  {rel}:{node.lineno} — from {node.module} import ...")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("pipeline") or alias.name == "tools" or alias.name.startswith("tools."):
                    violations.append(f"  {rel}:{node.lineno} — import {alias.name}")


def test_no_legacy_imports():
    """No file in src/, tests/, or main.py should import from 'pipeline' or 'tools' (bare)."""
    violations: list[str] = []

    # Check src/
    for root, _, files in os.walk(_PROJECT_ROOT / "src"):
        for f in files:
            if f.endswith(".py"):
                _check_file(Path(root) / f, violations)

    # Check tests/
    for root, _, files in os.walk(_PROJECT_ROOT / "tests"):
        for f in files:
            if f.endswith(".py"):
                _check_file(Path(root) / f, violations)

    # Check main.py
    main_py = _PROJECT_ROOT / "main.py"
    if main_py.exists():
        _check_file(main_py, violations)

    assert not violations, (
        f"Legacy imports found ({len(violations)} violations):\n" + "\n".join(violations)
    )


def test_pipeline_directory_deleted():
    """The pipeline/ directory should no longer exist."""
    assert not (_PROJECT_ROOT / "pipeline").exists(), "pipeline/ directory still exists!"


def test_tools_directory_deleted():
    """The tools/ directory should no longer exist."""
    assert not (_PROJECT_ROOT / "tools").exists(), "tools/ directory still exists!"