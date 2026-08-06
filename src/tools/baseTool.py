"""
AbstractTool — base class for all pipeline tools.

Enforces a consistent contract:
- Synchronous execution (matching Phase 0 sync decision for agents)
- Structured error handling via ToolError
- Subprocess wrapping with timeout + structured errors
- Retry support for transient failures
- Registration via @register_tool decorator

Note: Tools are called synchronously from agents. The entire graph invocation
runs in asyncio.to_thread() (main.py), so subprocess calls here don't block
the FastAPI event loop.
"""
from __future__ import annotations

import subprocess
import time
from abc import ABC, abstractmethod
from typing import Any, ClassVar, Optional

from src.core.exceptions import ToolError


class AbstractTool(ABC):
    """
    Base class for all pipeline tools.

    Subclasses must define:
        name: str — tool identifier for registry

    And implement:
        def execute(self, **kwargs) -> Any

    Tools that call subprocess should use self._run_subprocess() which
    provides structured error handling (ToolError) and timeout management.
    """

    name: ClassVar[str] = ""

    # ── Core execution ────────────────────────────────────────────────────────

    @abstractmethod
    def execute(self, **kwargs) -> Any:
        """
        Main execution method. All tools implement this synchronously.

        Raises ToolError on failure (not bare exceptions).
        """
        ...

    def execute_with_retry(self, max_retries: int = 2, **kwargs) -> Any:
        """Execute with automatic retry on ToolError (exponential backoff)."""
        last_error = None
        for attempt in range(max_retries + 1):
            try:
                return self.execute(**kwargs)
            except ToolError as e:
                last_error = e
                if attempt < max_retries:
                    time.sleep(1 * (attempt + 1))  # linear backoff
                    continue
                raise
        raise last_error  # type: ignore

    # ── Subprocess helpers ─────────────────────────────────────────────────────

    def _run_subprocess(
        self,
        cmd: list[str],
        cwd: Optional[str] = None,
        timeout: int = 300,
        input_data: Optional[str] = None,
    ) -> subprocess.CompletedProcess:
        """
        Run a subprocess with structured error handling.

        Raises ToolError on:
        - Timeout (subprocess.TimeoutExpired)
        - Missing executable (FileNotFoundError)
        - Other subprocess errors

        Note: This runs synchronously. The entire graph invocation is already
        off the event loop (via asyncio.to_thread in main.py), so blocking
        here is acceptable and expected.
        """
        try:
            return subprocess.run(
                cmd,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
                input=input_data,
            )
        except subprocess.TimeoutExpired as e:
            raise ToolError(
                message=f"Command timed out after {timeout}s: {' '.join(cmd[:3])}",
                tool=self.name,
            ) from e
        except FileNotFoundError as e:
            raise ToolError(
                message=f"Executable not found: {cmd[0]}",
                tool=self.name,
            ) from e
        except Exception as e:
            raise ToolError(
                message=f"Subprocess error: {e}",
                tool=self.name,
            ) from e

    # ── Validation ────────────────────────────────────────────────────────────

    def validate_input(self, **kwargs) -> None:
        """
        Override in subclasses to validate inputs before execution.
        Raises ToolError on invalid input.
        """
        pass