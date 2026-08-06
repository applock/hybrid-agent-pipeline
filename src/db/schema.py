"""
Database schema definitions — extracted from main.py.
All CREATE TABLE statements and schema constants in one place.
"""

SESSIONS_TABLE = """
CREATE TABLE IF NOT EXISTS sessions (
    id            TEXT PRIMARY KEY,
    label         TEXT,
    input_mode    TEXT,
    status        TEXT,
    quality_score REAL,
    started_at    TEXT,
    finished_at   TEXT,
    ticket_data   TEXT,
    subtasks      TEXT,
    localagent_path TEXT
)
"""

APP_CONFIG_TABLE = """
CREATE TABLE IF NOT EXISTS app_config (
    key        TEXT PRIMARY KEY,
    value      TEXT,
    updated_at TEXT
)
"""

# Settings schema — defines all configurable keys with metadata
SETTINGS_SCHEMA = [
    # ── Basic ──
    {"key": "JIRA_URL", "label": "Jira URL", "section": "basic", "type": "url", "default": "", "description": "SAP Jira base URL"},
    {"key": "JIRA_USER", "label": "Jira Username", "section": "basic", "type": "text", "default": "", "description": "Your SAP email address"},
    {"key": "JIRA_TOKEN", "label": "Jira API Token (PAT)", "section": "basic", "type": "secret", "default": "", "description": "Personal Access Token from Jira Profile"},
    {"key": "JIRA_BACKEND", "label": "Jira Backend", "section": "basic", "type": "select", "default": "mcp", "options": ["mcp", "client"], "description": "mcp = sap-jira, client = direct REST"},
    {"key": "HAI_BASE_URL", "label": "HAI Proxy URL", "section": "basic", "type": "url", "default": "http://localhost:6655/anthropic/", "description": "SAP internal Claude proxy"},
    {"key": "HAI_API_KEY", "label": "HAI API Key", "section": "basic", "type": "secret", "default": "", "description": "Token from `hai proxy start`"},
    # ── Advanced ──
    {"key": "MAX_WORKER_CONCURRENCY", "label": "Max Worker Concurrency", "section": "advanced", "type": "number", "default": "2", "description": "Max parallel coding workers (RAM: 2×13GB)"},
    {"key": "MAX_OVERSEER_ITERATIONS", "label": "Max Overseer Iterations", "section": "advanced", "type": "number", "default": "3", "description": "Max rework cycles before escalating"},
    {"key": "QUALITY_THRESHOLD", "label": "Overseer Quality Threshold", "section": "advanced", "type": "number", "default": "0.85", "description": "Minimum overseer score (0.0–1.0) to proceed"},
    {"key": "MAX_CONTEXT_LINES", "label": "Max Context Lines", "section": "advanced", "type": "number", "default": "500", "description": "Max lines per file read into LLM prompts. 500 max is stable."},
    {"key": "WORKTREE_BASE", "label": "Worktree Base Dir", "section": "advanced", "type": "path", "default": "/tmp/agent-worktrees", "description": "Where git worktrees are created per pipeline"},
    {"key": "DEBUG_MODE", "label": "Debug Mode", "section": "advanced", "type": "boolean", "default": "false", "description": "Emit Kibana-format JSON debug log"},
    {"key": "LITELLM_BASE_URL", "label": "LiteLLM Proxy URL", "section": "advanced", "type": "url", "default": "http://localhost:4000/v1", "description": "LiteLLM proxy endpoint."},
    {"key": "LOG_INPUT_MAX_CHARS", "label": "Log Input Max Length", "section": "advanced", "type": "number", "default": "9999", "description": "Max characters of plain-text input shown in pipeline logs"},
    {"key": "GLOBAL_CONTEXT", "label": "Global Context", "section": "advanced", "type": "file", "default": "", "description": "Cross-project knowledge file injected into all agent prompts"},
    {"key": "ENABLE_WEB_SEARCH", "label": "Enable Web Search", "section": "advanced", "type": "boolean", "default": "false", "description": "Inject DuckDuckGo search results into feasibility and planning prompts"},
    # ── Pro ──
    {"key": "STAGE_LLM_PLANNER", "label": "Planner LLM", "section": "pro", "type": "select", "default": "local", "options": ["local", "expert"], "description": "LLM for feasibility_scanner + task_planner"},
    {"key": "STAGE_LLM_WORKER", "label": "Worker LLM", "section": "pro", "type": "select", "default": "local", "options": ["local", "expert"], "description": "LLM for code_worker"},
    {"key": "STAGE_LLM_TESTER", "label": "Tester LLM", "section": "pro", "type": "select", "default": "local", "options": ["local", "expert"], "description": "LLM for test_agent"},
    {"key": "STAGE_LLM_OVERSEER", "label": "Overseer LLM", "section": "pro", "type": "select", "default": "expert", "options": ["local", "expert"], "description": "LLM for overseer. Expert skips quality threshold check."},
    {"key": "STAGE_LLM_REVIEWER", "label": "Reviewer LLM", "section": "pro", "type": "select", "default": "expert", "options": ["local", "expert"], "description": "LLM for code_reviewer + review_implementer"},
]

SETTINGS_KEYS = {s["key"] for s in SETTINGS_SCHEMA}