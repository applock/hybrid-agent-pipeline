"""
Structured, configurable logging for the pipeline.
Replaces pipeline/debug_logger.py with a unified logging system.

Features:
- JSON-lines output for Kibana/ECS compatibility (when DEBUG_MODE=true)
- Standardized levels (DEBUG/INFO/WARN/ERROR)
- Context-aware: includes pipeline_id, agent_name automatically
- UI log event generation (append to log_events list)
"""
import datetime
import json
import logging
import os
from pathlib import Path
from typing import Optional


# ── File handler for debug.log ────────────────────────────────────────────────

_LOG_FILE = Path(__file__).parent.parent.parent / "debug.log"
_MCP_LOG_FILE = Path(__file__).parent.parent.parent / "mcpDebug.log"

_debug_logger = logging.getLogger("pipeline.debug")
_mcp_logger = logging.getLogger("mcp.debug")


def _is_debug_mode() -> bool:
    """Check DEBUG_MODE without importing config (avoids circular imports)."""
    return os.getenv("DEBUG_MODE", "false").lower() in ("true", "1", "yes")


def init_loggers() -> None:
    """Initialize file loggers. Called once at startup."""
    if _is_debug_mode() and not _debug_logger.handlers:
        fh = logging.FileHandler(_LOG_FILE, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(message)s"))
        _debug_logger.addHandler(fh)
        _debug_logger.setLevel(logging.DEBUG)
        _debug_logger.propagate = False

    if not _mcp_logger.handlers:
        fh = logging.FileHandler(_MCP_LOG_FILE, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(message)s"))
        _mcp_logger.addHandler(fh)
        _mcp_logger.setLevel(logging.DEBUG)
        _mcp_logger.propagate = False


def dbg(
    log_events: list,
    pipeline_id: str,
    agent: str,
    action: str,
    message: str = "",
    **fields,
) -> None:
    """
    Emit a debug entry if DEBUG_MODE is enabled.

    Always safe to call regardless of DEBUG_MODE — is a no-op when disabled.
    `log_events` is mutated in-place (appended) so the UI live log picks it up.
    """
    if not _is_debug_mode():
        return

    now = datetime.datetime.now(datetime.timezone.utc)
    entry = {
        "@timestamp": now.isoformat(timespec="milliseconds"),
        "log.level": "debug",
        "agent": agent,
        "pipeline_id": pipeline_id,
        "event.action": action,
        "message": message or action,
        **fields,
    }

    # Write to debug.log as a JSON line (Kibana-ingestible)
    _debug_logger.debug(json.dumps(entry, default=str))

    # Also surface in the UI live log with a [DEBUG] prefix
    ui_msg = f"[DEBUG] [{agent}] {action}"
    if message:
        ui_msg += f" — {message}"
    if fields:
        ui_msg += " | " + " ".join(f"{k}={v}" for k, v in fields.items())
    log_events.append(ui_msg)


def mcp_log(event: str, server: str = "", **kwargs) -> None:
    """Write one JSON-line entry to mcpDebug.log (always-on, independent of DEBUG_MODE)."""
    entry = {
        "@timestamp": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
        "event": event,
        "server": server,
        **{k: v for k, v in kwargs.items() if v is not None},
    }
    _mcp_logger.debug(json.dumps(entry))


class AgentLogger:
    """
    Per-agent logger instance providing structured logging methods.
    Created by AbstractAgent base class for each agent.
    """

    def __init__(self, agent_name: str, pipeline_id: str = ""):
        self.agent_name = agent_name
        self.pipeline_id = pipeline_id

    def log(self, message: str) -> str:
        """Return a formatted log line with timestamp and agent name."""
        from src.utils.time_helpers import now
        return f"[{now()}] {self.agent_name}: {message}"

    def debug(self, log_events: list, action: str, message: str = "", **fields) -> None:
        """Emit a debug entry (delegates to module-level dbg)."""
        dbg(log_events, self.pipeline_id, self.agent_name, action, message, **fields)

    def reasoning(self, summary: str) -> str:
        """Return a [REASONING] log line for UI visibility."""
        return f"[REASONING] {self.agent_name.replace('_', ' ').title()}: {summary}"