"""
Configuration: model kwargs and repo paths.
All model references use aliases (local, devstral, expert) — never backend-specific strings.
LiteLLM proxy at :4000 resolves aliases to actual backends based on config/litellm.yaml.

Priority order (highest wins):
  1. SQLite app_config table (set via UI ⚙ Config panel — survives restarts)
  2. .env / os.environ (set at startup, seeds the DB on first run)
  3. Hardcoded defaults below
"""
import json
import os
import sqlite3
from pathlib import Path


def _cfg(key: str, default: str = "") -> str:
    """Read a config value from DB first, then os.environ, then default."""
    db_path = Path(__file__).parent / "sessions.db"
    if db_path.exists():
        try:
            conn = sqlite3.connect(db_path)
            row = conn.execute(
                "SELECT value FROM app_config WHERE key = ?", (key,)
            ).fetchone()
            conn.close()
            if row and row[0]:
                return row[0]
        except Exception:
            pass
    return os.getenv(key, default)


def _repo_list() -> list[dict]:
    """Return list of repos from DB: [{name, path}]. Falls back to hardcoded defaults."""
    raw = _cfg("REPO_LIST", "")
    if raw:
        try:
            return json.loads(raw)
        except Exception:
            pass
    # Fallback: derive from LOCAL_DEV_CODE_BASE
    base = Path(_cfg("LOCAL_DEV_CODE_BASE", str(Path.home() / "nexusdev"))).expanduser()
    return [
        {"name": n, "path": str(base / n)}
        for n in ["sourcing-event-service", "onesourcing-lib", "sourcing-event-ui",
                  "sourcing-supplier-ui", "sourcing-template-ui"]
    ]


def _active_repos() -> set[str]:
    """Return set of active repo names. All repos active if not configured."""
    raw = _cfg("ACTIVE_REPOS", "")
    if raw:
        try:
            return set(json.loads(raw))
        except Exception:
            pass
    # All repos active by default
    return {r["name"] for r in _repo_list()}


LITELLM_BASE_URL = _cfg("LITELLM_BASE_URL", "http://localhost:4000/v1")
LITELLM_API_KEY = os.getenv("LITELLM_API_KEY", "local")

# ── App server URL (used for OAuth callbacks, landing page, etc.) ─────────────
APP_PORT = int(_cfg("PORT", "7000"))
APP_BASE_URL = _cfg("APP_BASE_URL", f"http://localhost:{APP_PORT}")


def _read_litellm_model_names() -> dict:
    """Parse config/litellm.yaml to get real model name per alias.
    Returns {alias: display_name} e.g. {"planning-llm": "qwen2.5-coder:14b"}.
    Only reads the first (active) entry per alias — commented-out alternates are ignored."""
    try:
        import yaml  # noqa: PLC0415
        p = Path(__file__).parent / "config" / "litellm.yaml"
        data = yaml.safe_load(p.read_text())
        result = {}
        for entry in data.get("model_list", []):
            alias = entry.get("model_name", "")
            m = entry.get("litellm_params", {}).get("model", "")
            display = m.split("/", 1)[-1] if "/" in m else m
            if alias and display and alias not in result:
                result[alias] = display
        return result
    except Exception:
        return {}


_LITELLM_NAMES = _read_litellm_model_names()

MODEL_CONFIG = {
    "planning-llm": {
        "model": "planning-llm",
        "model_name": _LITELLM_NAMES.get("planning-llm", "planning-llm"),
        "base_url": LITELLM_BASE_URL,
        "api_key": LITELLM_API_KEY,
        "temperature": 0.1,
    },
    "coding-llm": {
        "model": "coding-llm",
        "model_name": _LITELLM_NAMES.get("coding-llm", "coding-llm"),
        "base_url": LITELLM_BASE_URL,
        "api_key": LITELLM_API_KEY,
        "temperature": 0.05,
    },
    "expert-llm": {
        "model": "expert-llm",
        "model_name": _LITELLM_NAMES.get("expert-llm", "expert-llm"),
        "base_url": LITELLM_BASE_URL,
        "api_key": LITELLM_API_KEY,
        "temperature": 0.1,
    },
}

LOCAL_DEV_CODE_BASE = Path(_cfg("LOCAL_DEV_CODE_BASE", str(Path.home() / "nexusdev"))).expanduser()

# LOCAL_DEV_REPOS: built from DB REPO_LIST (add/remove/toggle via UI settings panel)
LOCAL_DEV_REPOS: dict[str, Path] = {
    r["name"]: Path(r["path"]).expanduser()
    for r in _repo_list()
}

# ACTIVE_REPOS: subset of LOCAL_DEV_REPOS names that are currently active
# Inactive repos are skipped by feasibility_scanner and other agents
ACTIVE_REPOS: set[str] = _active_repos()

WORKTREE_BASE = Path(_cfg("WORKTREE_BASE", "/tmp/agent-worktrees")).expanduser()

MAX_OVERSEER_ITERATIONS = int(_cfg("MAX_OVERSEER_ITERATIONS", "3"))
QUALITY_THRESHOLD = float(_cfg("QUALITY_THRESHOLD", "0.85"))
MAX_WORKER_CONCURRENCY = int(_cfg("MAX_WORKER_CONCURRENCY", "2"))

MAX_CONTEXT_LINES = int(_cfg("MAX_CONTEXT_LINES", "500"))
LOG_INPUT_MAX_CHARS = int(_cfg("LOG_INPUT_MAX_CHARS", "9999"))
ENABLE_WEB_SEARCH = _cfg("ENABLE_WEB_SEARCH", "false").lower() == "true"

# ── Per-stage LLM selection ───────────────────────────────────────────────────
STAGE_LLM_PLANNER  = _cfg("STAGE_LLM_PLANNER",  "local")
STAGE_LLM_WORKER   = _cfg("STAGE_LLM_WORKER",   "local")
STAGE_LLM_TESTER   = _cfg("STAGE_LLM_TESTER",   "local")
STAGE_LLM_OVERSEER = _cfg("STAGE_LLM_OVERSEER", "expert")
STAGE_LLM_REVIEWER = _cfg("STAGE_LLM_REVIEWER", "expert")

# Local fallback alias per stage when choice == "local"
_STAGE_LOCAL_ALIAS = {
    "planner":  "planning-llm",
    "worker":   "coding-llm",
    "tester":   "planning-llm",
    "overseer": "planning-llm",
    "reviewer": "coding-llm",
}

def get_stage_llm(stage: str) -> str:
    """Return the MODEL_CONFIG alias for a stage based on DB config.
    Reads from DB at call time so Pro tab changes take effect immediately without restart."""
    # Re-read from DB each call — cheap SQLite read, ensures Pro tab changes are live
    stage_key = {
        "planner":  "STAGE_LLM_PLANNER",
        "worker":   "STAGE_LLM_WORKER",
        "tester":   "STAGE_LLM_TESTER",
        "overseer": "STAGE_LLM_OVERSEER",
        "reviewer": "STAGE_LLM_REVIEWER",
    }.get(stage)
    if not stage_key:
        return _STAGE_LOCAL_ALIAS.get(stage, "planning-llm")
    choice = _cfg(stage_key, {"planner":"local","worker":"local","tester":"local",
                               "overseer":"expert","reviewer":"expert"}.get(stage, "local"))
    if choice == "expert":
        return "expert-llm"
    return _STAGE_LOCAL_ALIAS.get(stage, "planning-llm")

DEBUG_MODE = _cfg("DEBUG_MODE", "false").lower() in ("true", "1", "yes")

JIRA_URL = _cfg("JIRA_URL", "")
JIRA_USER = _cfg("JIRA_USER", "")
JIRA_TOKEN = _cfg("JIRA_TOKEN", "")
MCP_JIRA_PORT = int(os.getenv("MCP_JIRA_PORT", "3001"))
JIRA_BACKEND = _cfg("JIRA_BACKEND", "mcp")

# ── HAI proxy ────────────────────────────────────────────────────────────────
HAI_BASE_URL = _cfg("HAI_BASE_URL", "http://localhost:6655/anthropic/")
HAI_API_KEY = _cfg("HAI_API_KEY", "")

HAI_ENV_OVERRIDES = {
    "ANTHROPIC_BASE_URL": HAI_BASE_URL,
    **({"ANTHROPIC_AUTH_TOKEN": HAI_API_KEY} if HAI_API_KEY else {}),
}
