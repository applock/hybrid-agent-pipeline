"""
FastAPI application — pipeline registry, REST API, SSE streaming, and session persistence.
Also serves as the CLI entry point when run directly.

Usage:
  Server:  uvicorn main:app --host 127.0.0.1 --port 7000
  CLI:     python main.py --ticket ARBSS-12345
           python main.py --text "We need to add a UOM field to sourcing event items..."

Session persistence:
  Completed, failed, and awaiting_approval pipelines are saved to sessions.db (SQLite).
  On server restart, awaiting_approval sessions are restored to memory so they can be resumed.
"""
import argparse
import asyncio
import datetime
import json
import os
import re
import sqlite3
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv, set_key, dotenv_values

# Load .env before importing config so env vars are available
_ENV_FILE = Path(__file__).parent / ".env"
if _ENV_FILE.exists():
    load_dotenv(_ENV_FILE, override=True)

from fastapi import FastAPI, HTTPException, Query, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from src.core.graph_loader import build_graph
from src.core.state import PipelineState
import src.agents  # noqa: F401 — triggers @register_agent decorators for AgentRegistry

# ── Session DB ────────────────────────────────────────────────────────────────
DB_PATH = Path(__file__).parent / "sessions.db"

_CREATE_TABLE = """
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

_CREATE_CONFIG_TABLE = """
CREATE TABLE IF NOT EXISTS app_config (
    key        TEXT PRIMARY KEY,
    value      TEXT,
    updated_at TEXT
)
"""

# ── Settings definitions ──────────────────────────────────────────────────────
# Each setting: key, label, section, type, default, description
_SETTINGS_SCHEMA = [
    # ── Basic ──
    {"key": "JIRA_URL",             "label": "Jira URL",               "section": "basic",    "type": "url",    "default": "",                 "description": "SAP Jira base URL"},
    {"key": "JIRA_USER",            "label": "Jira Username",          "section": "basic",    "type": "text",   "default": "",                 "description": "Your SAP email address"},
    {"key": "JIRA_TOKEN",           "label": "Jira API Token (PAT)",   "section": "basic",    "type": "secret", "default": "",                 "description": "Personal Access Token from Jira Profile"},
    {"key": "JIRA_BACKEND",         "label": "Jira Backend",           "section": "basic",    "type": "select", "default": "mcp",             "options": ["mcp", "client"], "description": "mcp = sap-jira, client = direct REST"},
    {"key": "HAI_BASE_URL",         "label": "HAI Proxy URL",          "section": "basic",    "type": "url",    "default": "http://localhost:6655/anthropic/", "description": "SAP internal Claude proxy"},
    {"key": "HAI_API_KEY",          "label": "HAI API Key",            "section": "basic",    "type": "secret", "default": "",                 "description": "Token from `hai proxy start`"},
    # ── Advanced ──
    {"key": "MAX_WORKER_CONCURRENCY","label":"Max Worker Concurrency", "section": "advanced", "type": "number", "default": "2",                "description": "Max parallel coding workers (RAM: 2×13GB)"},
    {"key": "MAX_OVERSEER_ITERATIONS","label":"Max Overseer Iterations","section":"advanced",  "type": "number", "default": "3",                "description": "Max rework cycles before escalating"},
    {"key": "QUALITY_THRESHOLD",    "label": "Overseer Quality Threshold", "section": "advanced", "type": "number", "default": "0.85",             "description": "Minimum overseer score (0.0–1.0) to proceed"},
    {"key": "MAX_CONTEXT_LINES",    "label": "Max Context Lines",      "section": "advanced", "type": "number", "default": "500",              "description": "Max lines per file read into LLM prompts. 500 max is stable."},
    {"key": "WORKTREE_BASE",        "label": "Worktree Base Dir",      "section": "advanced", "type": "path",   "default": "/tmp/agent-worktrees", "description": "Where git worktrees are created per pipeline"},
    {"key": "DEBUG_MODE",           "label": "Debug Mode",             "section": "advanced", "type": "boolean","default": "false",            "description": "Emit Kibana-format JSON debug log"},
    {"key": "LITELLM_BASE_URL",     "label": "LiteLLM Proxy URL",      "section": "advanced", "type": "url",    "default": "http://localhost:4000/v1", "description": "LiteLLM proxy endpoint. Your local LLM backend endpoint."},
    {"key": "LOG_INPUT_MAX_CHARS",  "label": "Log Input Max Length",   "section": "advanced", "type": "number", "default": "9999",              "description": "Max characters of plain-text input shown in pipeline logs and tab label"},
    {"key": "GLOBAL_CONTEXT",       "label": "Global Context",         "section": "advanced", "type": "file",   "default": "",                 "description": "Cross-project knowledge file injected into all agent prompts (like CLAUDE.md). Stored at ~/.localagent/global-context.md"},
    {"key": "ENABLE_WEB_SEARCH",    "label": "Enable Web Search",      "section": "advanced", "type": "boolean","default": "false",            "description": "Inject DuckDuckGo search results into feasibility and planning prompts (opt-in, requires internet)"},
    # ── Pro ──
    {"key": "STAGE_LLM_PLANNER",   "label": "Planner LLM",            "section": "pro",      "type": "select", "default": "local",            "options": ["local", "expert"], "description": "LLM for feasibility_scanner + task_planner"},
    {"key": "STAGE_LLM_WORKER",    "label": "Worker LLM",             "section": "pro",      "type": "select", "default": "local",            "options": ["local", "expert"], "description": "LLM for code_worker"},
    {"key": "STAGE_LLM_TESTER",    "label": "Tester LLM",             "section": "pro",      "type": "select", "default": "local",            "options": ["local", "expert"], "description": "LLM for test_agent"},
    {"key": "STAGE_LLM_OVERSEER",  "label": "Overseer LLM",           "section": "pro",      "type": "select", "default": "expert",           "options": ["local", "expert"], "description": "LLM for overseer. Expert skips quality threshold check."},
    {"key": "STAGE_LLM_REVIEWER",  "label": "Reviewer LLM",           "section": "pro",      "type": "select", "default": "expert",           "options": ["local", "expert"], "description": "LLM for code_reviewer + review_implementer"},
]


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _init_db() -> None:
    with _db() as conn:
        conn.execute(_CREATE_TABLE)
        conn.execute(_CREATE_CONFIG_TABLE)
        # Schema migrations — idempotent
        try:
            conn.execute("ALTER TABLE sessions ADD COLUMN localagent_path TEXT")
        except Exception:
            pass  # column already exists
        # Drop heavy blob columns if they exist (SQLite 3.35+)
        import sqlite3 as _sqlite3  # noqa: PLC0415
        if _sqlite3.sqlite_version_info >= (3, 35, 0):
            for col in ("log_events", "code_diffs"):
                try:
                    conn.execute(f"ALTER TABLE sessions DROP COLUMN {col}")
                except Exception:
                    pass  # column already gone or doesn't exist
        # Seed settings from .env on first run (INSERT OR IGNORE — never overwrite)
        for s in _SETTINGS_SCHEMA:
            key = s["key"]
            env_val = os.getenv(key, "")
            conn.execute(
                "INSERT OR IGNORE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                (key, env_val or s["default"], _now()),
            )
        # Seed REPO_LIST: merge hardcoded defaults + REPO_* env vars
        existing = conn.execute(
            "SELECT value FROM app_config WHERE key = 'REPO_LIST'"
        ).fetchone()
        if not existing or not existing[0] or existing[0] == "[]":
            base = Path(os.getenv("LOCAL_DEV_CODE_BASE", str(Path.home() / "nexusdev"))).expanduser()
            repos: dict[str, str] = {
                n: str(base / n)
                for n in ["sourcing-event-service", "onesourcing-lib", "sourcing-event-ui",
                          "sourcing-supplier-ui", "sourcing-template-ui"]
            }
            # Merge any REPO_<name>=<path> entries from environment
            for key, val in os.environ.items():
                if key.startswith("REPO_") and val and not key.startswith("REPO_LIST"):
                    name = key[5:].lower().replace("_", "-")
                    repos[name] = val
            repo_list = [{"name": n, "path": p} for n, p in repos.items()]
            all_names = [r["name"] for r in repo_list]
            conn.execute(
                "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                ("REPO_LIST", json.dumps(repo_list), _now()),
            )
            conn.execute(
                "INSERT OR IGNORE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                ("ACTIVE_REPOS", json.dumps(all_names), _now()),
            )
        # Seed MCP_SERVERS from MCP_SERVERS_JSON env var (default empty list)
        mcp_json = os.getenv("MCP_SERVERS_JSON", "[]")
        conn.execute(
            "INSERT OR IGNORE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
            ("MCP_SERVERS", mcp_json, _now()),
        )


def _get_all_config() -> dict[str, str]:
    """Load all config from DB. .env values take precedence over DB on startup."""
    with _db() as conn:
        rows = conn.execute("SELECT key, value FROM app_config").fetchall()
    return {r["key"]: r["value"] for r in rows}


def _apply_config_to_env(cfg: dict[str, str]) -> None:
    """
    Reload config module after DB update so the running process picks up new values.
    config.py reads from DB directly, so no os.environ patching needed —
    but we patch it too for any code that reads os.getenv() directly.
    """
    import importlib, config as cfg_module  # noqa: PLC0415
    for k, v in cfg.items():
        os.environ[k] = v
    importlib.reload(cfg_module)


def _save_session(pipeline_id: str, p: dict) -> None:
    from src.tools.context_tools import _session_dir  # noqa: PLC0415
    state = p.get("state") or {}
    with _db() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO sessions
               (id, label, input_mode, status, quality_score,
                started_at, finished_at, ticket_data, subtasks, localagent_path)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                pipeline_id,
                p.get("label", ""),
                p.get("input_mode", ""),
                p.get("status", ""),
                p.get("quality_score"),
                p.get("started_at", ""),
                _now(),
                json.dumps(state.get("ticket_data", {})),
                json.dumps(state.get("subtasks", [])),
                str(_session_dir(pipeline_id)),
            ),
        )


def _load_awaiting_sessions() -> list[dict]:
    """Load pipelines that were paused at approval gate — restore to memory on startup."""
    with _db() as conn:
        rows = conn.execute(
            "SELECT * FROM sessions WHERE status = 'awaiting_approval'"
        ).fetchall()
    return [dict(r) for r in rows]


# ── Global pipeline registry ──────────────────────────────────────────────────
pipelines: dict[str, dict] = {}
_graph = None
# OAuth PKCE state store: state → {code_verifier, server_name, expires_at}
_oauth_state: dict[str, dict] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _graph
    _init_db()
    print("[startup] Building LangGraph from graph.yaml...")
    _graph = await build_graph("graph.yaml")
    from config import APP_BASE_URL as _startup_url  # noqa: PLC0415
    print(f"[startup] Graph ready. APP_BASE_URL={_startup_url}")
    # Warm up psutil CPU counter — first call always returns 0.0, so call it once here
    try:
        import psutil as _psutil  # noqa: PLC0415
        _psutil.cpu_percent(interval=None)
    except Exception:
        pass

    # Restore awaiting_approval sessions so they can be resumed from the UI
    restored = _load_awaiting_sessions()
    for row in restored:
        from src.tools.context_tools import read_session_log  # noqa: PLC0415
        pid = row["id"]
        pipelines[pid] = {
            "label": row["label"],
            "input_mode": row["input_mode"],
            "status": "awaiting_approval",
            "quality_score": row["quality_score"],
            "started_at": row["started_at"],
            "log_events": read_session_log(pid),   # read from ~/.localagent/<pid>/session.log
            "state": {
                "ticket_data": json.loads(row["ticket_data"] or "{}"),
                "subtasks": json.loads(row["subtasks"] or "[]"),
                "requirements_approved": False,
                "approval_feedback": "",
            },
        }
        print(f"[startup] Restored awaiting_approval session: {pid} ({row['label']})")

    yield


app = FastAPI(title="Agent Pipeline", version="2.1.0", lifespan=lifespan)

ui_dir = Path(__file__).parent / "ui"
if ui_dir.exists():
    app.mount("/ui", StaticFiles(directory=str(ui_dir)), name="ui")


# ── API models ────────────────────────────────────────────────────────────────

class StartPipelineRequest(BaseModel):
    input_mode: str = "jira"
    ticket_id: str = ""
    plain_text: str = ""
    guidelines: list[str] = []
    refs: list[dict] = []
    enable_overseer: bool = True
    enable_expert_review: bool = True
    selected_subtasks: list[dict] = []   # [{id, summary}] — from Jira subtask checklist


class FeedbackRequest(BaseModel):
    feedback: str
    refs: list[dict] = []
    enable_overseer: bool = True
    enable_expert_review: bool = True


class ApproveRequest(BaseModel):
    answers: dict[str, str] = {}   # {question_id: user_answer}


class PipelineInfo(BaseModel):
    pipeline_id: str
    label: str
    input_mode: str
    status: str
    quality_score: float | None = None
    started_at: str


class SessionSummary(BaseModel):
    id: str
    label: str
    input_mode: str
    status: str
    quality_score: float | None = None
    started_at: str
    finished_at: str | None = None
    localagent_path: str | None = None
    files_missing: bool = False


# ── Routes ────────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def root():
    return """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Agent Pipeline</title>
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>\U0001F680</text></svg>" />
<style>
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
:root{--bg:#0a0c14;--surface:#1e2130;--border:#2d3148;--accent:#5b6af0;--text:#e2e8f0;--text-dim:#64748b;--text-muted:#475569}
[data-theme="light"]{--bg:#f4f6fb;--surface:#ffffff;--border:#dde1ec;--accent:#4f5de8;--text:#1e2130;--text-dim:#6b7280;--text-muted:#94a3b8}
@media(prefers-color-scheme:light){[data-theme="system"]{--bg:#f4f6fb;--surface:#ffffff;--border:#dde1ec;--accent:#4f5de8;--text:#1e2130;--text-dim:#6b7280;--text-muted:#94a3b8}}
body{font-family:"72","72full",Arial,sans-serif;background:var(--bg);color:var(--text);min-height:100vh;overflow-x:hidden;display:flex;flex-direction:column;align-items:center;justify-content:center;transition:background .2s,color .2s}
body::before{content:'';position:fixed;inset:0;background-image:radial-gradient(circle,var(--border) 1px,transparent 1px);background-size:32px 32px;opacity:.5;pointer-events:none;z-index:0}
body::after{content:'';position:fixed;top:-200px;left:-200px;width:600px;height:600px;background:radial-gradient(circle,rgba(91,106,240,.10) 0%,transparent 70%);pointer-events:none;z-index:0}
.glow-br{position:fixed;bottom:-200px;right:-200px;width:600px;height:600px;background:radial-gradient(circle,rgba(139,92,246,.08) 0%,transparent 70%);pointer-events:none;z-index:0}
.page{position:relative;z-index:1;width:100%;max-width:900px;padding:48px 32px;display:flex;flex-direction:column;align-items:center;gap:48px}
.header{text-align:center;display:flex;flex-direction:column;align-items:center;gap:10px}
.logo-row{display:flex;align-items:center;gap:12px}
.logo-icon{font-size:36px}
.logo-text{font-size:32px;font-weight:700;letter-spacing:-.5px;background:linear-gradient(135deg,#818cf8 0%,#c084fc 100%);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text}
.tagline{font-size:15px;color:var(--text-dim);font-weight:400}
.subtagline{font-size:12px;color:var(--text-muted)}
.llm-badges{display:flex;gap:8px;flex-wrap:wrap;justify-content:center;margin-top:4px}
.badge{font-size:11px;padding:3px 10px;border-radius:20px;border:1px solid;font-weight:500}
.badge.local{background:rgba(34,197,94,.08);border-color:rgba(34,197,94,.3);color:#4ade80}
.badge.cloud{background:rgba(139,92,246,.08);border-color:rgba(139,92,246,.3);color:#a78bfa}
.badge.router{background:rgba(251,191,36,.08);border-color:rgba(251,191,36,.3);color:#fbbf24}
.tiles{display:grid;grid-template-columns:repeat(2,1fr);gap:20px;width:100%}
.tile{display:flex;flex-direction:column;justify-content:space-between;background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:28px 26px 22px;text-decoration:none;color:inherit;min-height:150px;transition:border-color .2s,box-shadow .2s,transform .2s,background .2s;position:relative;overflow:hidden}
.tile::before{content:'';position:absolute;inset:0;opacity:0;transition:opacity .2s;background:radial-gradient(circle at top left,rgba(91,106,240,.08),transparent 60%)}
.tile:hover{border-color:var(--accent);box-shadow:0 8px 32px rgba(91,106,240,.15);transform:translateY(-2px)}
.tile:hover::before{opacity:1}
.tile-top{display:flex;align-items:flex-start;justify-content:space-between}
.tile-icon{font-size:32px;line-height:1}
.tile-arrow{font-size:16px;color:var(--border);transition:color .2s,transform .2s}
.tile:hover .tile-arrow{color:var(--accent);transform:translate(2px,-2px)}
.tile-body{margin-top:20px}
.tile-title{font-size:15px;font-weight:600;color:var(--text);line-height:1.3}
.tile-sub{font-size:12px;color:var(--text-dim);margin-top:5px;line-height:1.5}
.tile.primary{border-color:rgba(129,140,248,.35)}
.tile.primary .tile-title{background:linear-gradient(135deg,#818cf8,#c084fc);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text}
.tile.muted{opacity:.75}
.tile.muted:hover{opacity:1}
.divider{width:100%;border:none;border-top:1px solid var(--border)}
.footer{font-size:11px;color:var(--text-muted);text-align:center}
.theme-btn{position:fixed;top:16px;right:16px;z-index:10;background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:7px 12px;cursor:pointer;font-size:13px;color:var(--text-dim);display:flex;align-items:center;gap:6px;transition:border-color .15s,color .15s}
.theme-btn:hover{border-color:var(--accent);color:var(--text)}
</style></head><body>
<div class="glow-br"></div>
<button class="theme-btn" onclick="cycleTheme()" id="theme-btn">🌙</button>
<div class="page">
  <div class="header">
    <div class="logo-row"><span class="logo-icon">⚡</span><span class="logo-text">Agent Pipeline</span></div>
    <div class="tagline">Hybrid LLM multi-agent coding pipeline</div>
    <div class="subtagline">Local + Cloud LLMs working together for token-optimized development</div>
    <div class="llm-badges">
      <span class="badge local">🖥 Qwen2.5-Coder · Local</span>
      <span class="badge local">🖥 Devstral · Local MLX</span>
      <span class="badge cloud">☁ Claude · Cloud</span>
      <span class="badge router">⚡ LiteLLM Router</span>
    </div>
  </div>
  <div class="tiles">
    <a class="tile primary" href="/ui/index.html">
      <div class="tile-top"><span class="tile-icon">🚀</span><span class="tile-arrow">↗</span></div>
      <div class="tile-body"><div class="tile-title">Agentic Work Pipeline</div><div class="tile-sub">Start tasks, monitor agents, review plans and approve code changes</div></div>
    </a>
    <a class="tile" href="/docs">
      <div class="tile-top"><span class="tile-icon">📖</span><span class="tile-arrow">↗</span></div>
      <div class="tile-body"><div class="tile-title">Swagger UI</div><div class="tile-sub">Interactive API explorer — try endpoints directly in the browser</div></div>
    </a>
    <a class="tile" href="/redoc">
      <div class="tile-top"><span class="tile-icon">📄</span><span class="tile-arrow">↗</span></div>
      <div class="tile-body"><div class="tile-title">ReDoc</div><div class="tile-sub">Full API reference documentation with request and response schemas</div></div>
    </a>
    <a class="tile muted" href="/openapi.json">
      <div class="tile-top"><span class="tile-icon">🔧</span><span class="tile-arrow">↗</span></div>
      <div class="tile-body"><div class="tile-title">openapi.json</div><div class="tile-sub">Raw OpenAPI schema for tooling, code generation and integrations</div></div>
    </a>
  </div>
  <hr class="divider" />
  <div class="footer">Agent Pipeline · Hybrid LLM Orchestration · Running on <span id="base-url"></span></div>
</div>
<script>
const THEMES = ['dark','light','system'];
const ICONS  = {dark:'🌙', light:'☀️', system:'💻'};
let _t = localStorage.getItem('ap-landing-theme') || localStorage.getItem('theme') || 'dark';
function applyTheme(t) {
  _t = t;
  document.documentElement.setAttribute('data-theme', t);
  localStorage.setItem('ap-landing-theme', t);
  const btn = document.getElementById('theme-btn');
  if (btn) btn.textContent = ICONS[t];
}
function cycleTheme() { applyTheme(THEMES[(THEMES.indexOf(_t)+1)%THEMES.length]); }
applyTheme(_t);
document.getElementById('base-url').textContent = window.location.origin;
</script>
</body></html>"""


@app.post("/pipeline/start", response_model=PipelineInfo)
async def start_pipeline(req: StartPipelineRequest):
    if req.input_mode == "jira" and not req.ticket_id:
        raise HTTPException(status_code=400, detail="ticket_id is required when input_mode=jira")
    if req.input_mode == "text" and not req.plain_text:
        raise HTTPException(status_code=400, detail="plain_text is required when input_mode=text")

    pid = str(uuid.uuid4())[:8]
    _cfg = _get_all_config()
    _log_max = int(_cfg.get("LOG_INPUT_MAX_CHARS") or 9999)
    label = req.ticket_id if req.input_mode == "jira" else req.plain_text[:_log_max]
    pipelines[pid] = {
        "label": label,
        "input_mode": req.input_mode,
        "status": "starting",
        "quality_score": None,
        "started_at": _now(),
        "log_events": [f"[{_now()}] Pipeline {pid} created ({req.input_mode}: {label})"],
        "state": None,
    }
    asyncio.create_task(_run_pipeline(pid, req))
    return PipelineInfo(
        pipeline_id=pid, label=label, input_mode=req.input_mode,
        status="starting", started_at=pipelines[pid]["started_at"],
    )


@app.post("/pipeline/{pid}/approve")
async def approve_pipeline(pid: str, req: ApproveRequest = ApproveRequest()):
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    if p["status"] != "awaiting_approval":
        raise HTTPException(status_code=400, detail=f"Pipeline is not awaiting approval (status: {p['status']})")

    if p.get("state"):
        p["state"]["requirements_approved"] = True
        p["state"]["approval_feedback"] = ""
        # Inject question answers into approval_feedback so reparse loop picks them up
        if req.answers:
            questions = p["state"].get("requirements_questions", [])
            answered = [f"Q: {q['question']}\nA: {req.answers[q['id']]}"
                        for q in questions if q["id"] in req.answers]
            if answered:
                p["state"]["approval_feedback"] = "\n\n".join(answered)
                p["state"]["requirements_approved"] = False  # trigger reparse with answers
    p["status"] = "running"
    asyncio.create_task(_resume_pipeline(pid))
    return {"approved": True, "pipeline_id": pid}


@app.post("/pipeline/{pid}/feedback")
async def feedback_pipeline(pid: str, req: FeedbackRequest):
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    if p["status"] != "awaiting_approval":
        raise HTTPException(status_code=400, detail=f"Pipeline is not awaiting approval (status: {p['status']})")

    if p.get("state"):
        p["state"]["approval_feedback"] = req.feedback
        p["state"]["approval_refs"] = req.refs
        p["state"]["enable_overseer"] = req.enable_overseer
        p["state"]["enable_expert_review"] = req.enable_expert_review
        p["state"]["requirements_approved"] = False
    p["status"] = "running"
    asyncio.create_task(_resume_pipeline(pid))
    return {"feedback_received": True, "pipeline_id": pid}


@app.post("/pipeline/{pid}/approve-plan")
async def approve_plan(pid: str, req: ApproveRequest = ApproveRequest()):
    """User approves the technical plan — code workers will now start.
    If answers provided for path questions, applies them to worker_assignments."""
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    if p["status"] != "awaiting_plan_approval":
        raise HTTPException(status_code=400, detail=f"Pipeline is not awaiting plan approval (status: {p['status']})")

    if p.get("state"):
        # Apply path question answers to worker_assignments
        if req.answers:
            questions = p["state"].get("plan_questions", [])
            assignments = p["state"].get("worker_assignments", {})
            for q in questions:
                ans = req.answers.get(q["id"])
                if ans and q.get("_repo") and q.get("_original_path"):
                    repo = q["_repo"]
                    orig = q["_original_path"]
                    if repo in assignments:
                        fc = assignments[repo].get("files_to_create", [])
                        assignments[repo]["files_to_create"] = [
                            ans if f == orig else f for f in fc
                        ]
            p["state"]["worker_assignments"] = assignments
        p["state"]["plan_approved"] = True
        p["state"]["plan_feedback"] = ""
    p["status"] = "running"
    asyncio.create_task(_resume_pipeline(pid))
    return {"plan_approved": True, "pipeline_id": pid}


@app.post("/pipeline/{pid}/replan")
async def replan_pipeline(pid: str, req: FeedbackRequest):
    """User sends feedback on the plan — task_planner will re-plan."""
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    if p["status"] != "awaiting_plan_approval":
        raise HTTPException(status_code=400, detail=f"Pipeline is not awaiting plan approval (status: {p['status']})")

    if p.get("state"):
        iteration = p["state"].get("plan_approval_iteration", 0)
        p["state"]["plan_feedback"] = req.feedback
        p["state"]["plan_refs"] = req.refs
        p["state"]["plan_approved"] = False
        p["state"]["plan_approval_iteration"] = iteration + 1
        # Keep worker_assignments — task_planner uses them as context for re-planning.
        # It will overwrite them with the new plan after re-planning.
    p["status"] = "running"
    asyncio.create_task(_resume_pipeline(pid))
    return {"replan_requested": True, "pipeline_id": pid}


@app.get("/pipeline/list", response_model=list[PipelineInfo])
async def list_pipelines():
    return [
        PipelineInfo(
            pipeline_id=pid, label=p["label"], input_mode=p["input_mode"],
            status=p["status"], quality_score=p.get("quality_score"),
            started_at=p["started_at"],
        )
        for pid, p in pipelines.items()
    ]


@app.get("/pipeline/{pid}")
async def get_pipeline(pid: str):
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    state = p.get("state") or {}
    return {
        "pipeline_id": pid,
        "label": p["label"],
        "input_mode": p["input_mode"],
        "status": p["status"],
        "quality_score": p.get("quality_score"),
        "started_at": p["started_at"],
        "log_events": p["log_events"],
        "session_title": state.get("session_title", p.get("label", "")),
        "ticket_data": state.get("ticket_data", {}),
        "subtasks": state.get("subtasks", []),
        "approval_iteration": state.get("approval_iteration", 0),
        # Plan approval data
        "worker_assignments": state.get("worker_assignments", {}),
        "feasibility_report": state.get("feasibility_report", {}),
        "plan_reasoning": state.get("plan_reasoning", ""),
        "plan_approval_iteration": state.get("plan_approval_iteration", 0),
        # Clarifying questions
        "requirements_questions": state.get("requirements_questions", []),
        "plan_questions": state.get("plan_questions", []),
        # Token usage
        "total_input_tokens": state.get("total_input_tokens", 0),
        "total_output_tokens": state.get("total_output_tokens", 0),
        "expert_input_tokens": state.get("expert_input_tokens", 0),
        "expert_output_tokens": state.get("expert_output_tokens", 0),
        "checkstyle_violations": state.get("checkstyle_violations", {}),
        "coverage_report": state.get("coverage_report", {}),
        "code_review_comments": state.get("code_review_comments", []),
    }


@app.get("/pipeline/{pid}/stream")
async def stream_pipeline(pid: str, from_index: int = Query(default=0, ge=0, alias="from")):
    """SSE stream. Pass ?from=N to start from event index N (avoids replaying seen events)."""
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")

    async def event_generator():
        last_sent = from_index  # start from where the client already is
        while True:
            p = pipelines.get(pid, {})
            events = p.get("log_events", [])
            for event in events[last_sent:]:
                yield {"data": event}
            last_sent = len(events)

            status = p.get("status", "")
            if status == "awaiting_approval":
                yield {"data": "[APPROVAL_REQUIRED]"}
                break
            if status == "awaiting_plan_approval":
                yield {"data": "[PLAN_APPROVAL_REQUIRED]"}
                break
            if status in ("done", "needs_review", "error"):
                yield {"data": f"[DONE] status={status} score={p.get('quality_score', 'N/A')}"}
                break

            await asyncio.sleep(0.5)

    return EventSourceResponse(event_generator())


@app.post("/pipeline/{pid}/snapshot")
async def snapshot_pipeline(pid: str, body: dict = {}):
    """Save a full pipeline snapshot to DB and ~/.localagent/<pid>/.
    Accepts optional {total_elapsed_ms, step_elapsed_ms} from the UI timer."""
    from src.tools.context_tools import write_metadata, _session_dir  # noqa: PLC0415

    p = pipelines.get(pid)
    if not p:
        # Try loading from DB — snapshot a historical session
        with _db() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id = ?", (pid,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Pipeline not found")
        return {"saved": True, "source": "db", "pipeline_id": pid}

    state = p.get("state") or {}

    # Save to DB (full session row)
    _save_session(pid, p)

    # Save extended metadata to ~/.localagent/<pid>/metadata.json
    local_in  = state.get("total_input_tokens", 0)
    local_out = state.get("total_output_tokens", 0)
    exp_in    = state.get("expert_input_tokens", 0)
    exp_out   = state.get("expert_output_tokens", 0)
    write_metadata(pid, {
        "pipeline_id": pid,
        "label": p.get("label", ""),
        "input_mode": p.get("input_mode", ""),
        "started_at": p.get("started_at", ""),
        "snapshot_at": _now(),
        "status": p.get("status", ""),
        "quality_score": p.get("quality_score"),
        "local_input_tokens": local_in,
        "local_output_tokens": local_out,
        "expert_input_tokens": exp_in,
        "expert_output_tokens": exp_out,
        "stage_timings": p.get("stage_timings", []),
        "total_elapsed_ms": body.get("total_elapsed_ms"),
        "step_elapsed_ms": body.get("step_elapsed_ms"),
        "worker_assignments": state.get("worker_assignments", {}),
        "plan_reasoning": state.get("plan_reasoning", ""),
        "plan_questions": state.get("plan_questions", []),
        "requirements_questions": state.get("requirements_questions", []),
        "feasibility_report": state.get("feasibility_report", {}),
        "ticket_data": state.get("ticket_data", {}),
        "subtasks": state.get("subtasks", []),
        "enable_overseer": state.get("enable_overseer", True),
        "enable_expert_review": state.get("enable_expert_review", True),
        "guidelines": state.get("guidelines", ""),
    })

    return {
        "saved": True,
        "pipeline_id": pid,
        "localagent_path": str(_session_dir(pid)),
    }


@app.post("/pipeline/{pid}/stop")
async def stop_pipeline(pid: str):
    """Abort a running pipeline."""
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    if p["status"] not in ("running", "starting"):
        raise HTTPException(status_code=400, detail=f"Pipeline is not running (status: {p['status']})")
    p["status"] = "error"
    p["log_events"] = p["log_events"] + [f"[{_now()}] ⛔ Pipeline stopped by user"]
    _save_session(pid, p)
    return {"stopped": True, "pipeline_id": pid}


@app.post("/pipeline/{pid}/update-ac")
async def update_acceptance_criteria(pid: str, body: dict):
    """
    Update acceptance criteria before workers start.
    Body: {"acceptance_criteria": ["AC1: ...", "AC2: ...", ...]}
    Persists to in-memory state, checkpointer, and sessions DB.
    """
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    if p["status"] not in ("awaiting_plan_approval", "awaiting_approval"):
        raise HTTPException(status_code=400,
            detail=f"Can only update AC when awaiting approval (status: {p['status']})")

    new_ac = body.get("acceptance_criteria", [])
    if not isinstance(new_ac, list):
        raise HTTPException(status_code=400, detail="acceptance_criteria must be a list")

    # Update in-memory state
    if p.get("state") and "ticket_data" in p["state"]:
        p["state"]["ticket_data"]["acceptance_criteria"] = new_ac
        p["state"]["log_events"] = p["state"].get("log_events", []) + [
            f"[{_now()}] ✏ Acceptance criteria updated by user ({len(new_ac)} criteria)"
        ]
        p["log_events"] = p.get("log_events", []) + [
            f"[{_now()}] ✏ Acceptance criteria updated by user ({len(new_ac)} criteria)"
        ]

    # Push to checkpointer so overseer sees the updated AC
    _graph.update_state(
        {"configurable": {"thread_id": pid}},
        {"ticket_data": p["state"].get("ticket_data", {})},
    )

    # Persist to sessions DB
    _save_session(pid, p)

    return {"updated": True, "ac_count": len(new_ac)}


@app.delete("/pipeline/{pid}")
async def delete_pipeline(pid: str):
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    del pipelines[pid]
    return {"deleted": pid}


# ── Session history endpoints ─────────────────────────────────────────────────

@app.get("/sessions", response_model=list[SessionSummary])
async def list_sessions(
    limit: int = Query(default=50, le=200),
    offset: int = Query(default=0, ge=0),
    q: str = Query(default=""),
):
    """List past pipeline sessions, newest first. Optional full-text search via `q`."""
    with _db() as conn:
        if q:
            pattern = f"%{q}%"
            rows = conn.execute(
                "SELECT id, label, input_mode, status, quality_score, started_at, finished_at "
                "FROM sessions WHERE label LIKE ? OR ticket_data LIKE ? "
                "ORDER BY finished_at DESC, started_at DESC LIMIT ? OFFSET ?",
                (pattern, pattern, limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, label, input_mode, status, quality_score, started_at, finished_at, localagent_path "
                "FROM sessions ORDER BY finished_at DESC, started_at DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        lpath = d.get("localagent_path")
        d["files_missing"] = not bool(lpath and Path(lpath).exists())
        result.append(SessionSummary(**d))
    return result


@app.get("/sessions/{sid}")
async def get_session(sid: str):
    """Get full session detail. log_events and code_diffs are read from ~/.localagent/ files."""
    from src.tools.context_tools import read_session_log, read_code_diffs, _session_dir  # noqa: PLC0415
    with _db() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Session not found")
    d = dict(row)
    localagent_path = d.get("localagent_path") or str(_session_dir(sid))
    files_missing = not Path(localagent_path).exists()
    d["log_events"] = read_session_log(sid) if not files_missing else []
    d["code_diffs"] = read_code_diffs(sid) if not files_missing else {}
    d["ticket_data"] = json.loads(d.get("ticket_data") or "{}")
    d["subtasks"] = json.loads(d.get("subtasks") or "[]")
    d["localagent_path"] = localagent_path
    d["files_missing"] = files_missing
    return d


@app.delete("/sessions/{sid}")
async def delete_session(sid: str):
    """Remove a session from history — clears DB row, in-memory state, and ~/.localagent/<sid>/."""
    import shutil  # noqa: PLC0415
    from src.tools.context_tools import _session_dir  # noqa: PLC0415
    with _db() as conn:
        conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
    pipelines.pop(sid, None)
    d = _session_dir(sid)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    return {"deleted": sid}


# ── App config endpoints ──────────────────────────────────────────────────────

@app.get("/app-config")
async def get_app_config():
    """Return all app settings with schema (label, section, type, description, current value)."""
    cfg = _get_all_config()
    result = []
    for s in _SETTINGS_SCHEMA:
        result.append({
            **s,
            "value": cfg.get(s["key"], s["default"]),
            "env_override": bool(os.getenv(s["key"], "")),  # True if .env sets this
        })
    return result


@app.post("/app-config")
async def update_app_config(body: dict):
    """
    Update one or more config values. Persists to DB and applies to running process.
    .env file is NOT modified — DB values are the live source of truth.
    Body: {"KEY": "value", ...}
    """
    now = _now()
    with _db() as conn:
        for key, value in body.items():
            if key in {s["key"] for s in _SETTINGS_SCHEMA}:
                conn.execute(
                    "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, str(value), now),
                )
    # Apply to running process
    _apply_config_to_env({k: str(v) for k, v in body.items()
                          if k in {s["key"] for s in _SETTINGS_SCHEMA}})
    return {"updated": list(body.keys()), "at": now}


# ── MCP server registry endpoints ────────────────────────────────────────────

def _load_mcp_servers() -> list[dict]:
    raw = _get_all_config().get("MCP_SERVERS", "[]")
    try:
        return json.loads(raw) or []
    except Exception:
        return []


def _save_mcp_servers(servers: list[dict]) -> None:
    with _db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
            ("MCP_SERVERS", json.dumps(servers), _now()),
        )


def _normalize_server(raw: dict, name_hint: str = "") -> dict:
    """
    Normalize any MCP server config format into the pipeline's internal format.

    Handles:
      1. Pipeline format:    {"name":..., "transport":"stdio", "command":"uvx", "args":[...]}
      2. OpenCode format:    {"type":"local", "command":["npx","-y","@cap-js/mcp-server"], "enabled":true}
      3. VS Code format:     {"command":"cds-mcp", "args":[], "type":"stdio"}
         (name comes from the outer key, passed as name_hint)
    """
    s = dict(raw)

    # OpenCode/VS Code: command is a list → split into command + args
    if isinstance(s.get("command"), list):
        parts = s["command"]
        s["command"] = parts[0] if parts else ""
        s["args"] = parts[1:]

    # Normalise transport: "local" → "stdio"
    if s.get("type") == "local" or s.get("type") == "stdio":
        s.setdefault("transport", "stdio")
        s.pop("type", None)
    elif s.get("type") == "http":
        s.setdefault("transport", "http")
        s.pop("type", None)

    s.setdefault("transport", "stdio")
    s.setdefault("enabled", False)   # disabled until first successful test

    # Derive name from command args if not present
    if not s.get("name"):
        if name_hint:
            s["name"] = name_hint
        else:
            args = s.get("args", [])
            cmd = s.get("command", "")
            # Use last arg that looks like a package/server name
            candidate = next((a for a in reversed(args) if not a.startswith("-") and "/" in a), None)
            if candidate:
                s["name"] = candidate.split("/")[-1].split("@")[0]
            else:
                s["name"] = cmd.split("/")[-1] or "mcp-server"

    return s


@app.get("/mcp-servers")
async def get_mcp_servers():
    """List all configured MCP servers."""
    return _load_mcp_servers()


@app.post("/mcp-servers")
async def manage_mcp_server(body: dict):
    from src.tools.mcp_tools import _mlog  # noqa: PLC0415
    """
    Manage MCP server registry.
    action=add:    {command: str} — command string like "uvx mcp-filesystem /path"
    action=remove: {name: str}
    action=toggle: {name: str, enabled: bool}
    action=update: {name: str, command: str} — update command of existing server
    """
    action = body.get("action")
    servers = _load_mcp_servers()

    if action == "add":
        cmd_str = body.get("command", "")
        if isinstance(cmd_str, list):
            cmd_str = ""  # will be handled by normalizer
        else:
            cmd_str = cmd_str.strip()
        url = body.get("url", "").strip()
        # JSON mode: body already contains a full server config (has transport/type field or name+url/command)
        if body.get("transport") or body.get("type") or (body.get("name") and (url or cmd_str or body.get("command"))):
            server = _normalize_server({k: v for k, v in body.items() if k != "action"})
            if not server.get("name"):
                _mlog("server_add_error", server="?", error="no name derivable", body=str(body)[:200])
                raise HTTPException(status_code=400, detail="Could not derive server name — add a 'name' field")
            if any(s["name"] == server["name"] for s in servers):
                _mlog("server_add_conflict", server=server["name"], transport=server.get("transport"))
                raise HTTPException(status_code=409, detail=f"Server '{server['name']}' already exists")
            servers.append(server)
            _save_mcp_servers(servers)
            _mlog("server_added", server=server["name"], transport=server.get("transport"),
                  command=server.get("command", ""), url=server.get("url", ""),
                  args=server.get("args", []))
            return {"added": server["name"], "server": server}

        if not cmd_str and not url:
            raise HTTPException(status_code=400, detail="command, url, or full JSON config required")

        if url:
            # HTTP transport: e.g. https://mcp.jira.tools.sap/mcp
            from urllib.parse import urlparse  # noqa: PLC0415
            parsed = urlparse(url)
            name = body.get("name") or parsed.netloc.split(".")[0]
            server = {
                "name": name,
                "transport": "http",
                "url": url,
                "headers": body.get("headers", {}),
                "enabled": False,   # disabled until first successful test
            }
        else:
            # stdio transport — always split into command + args for clean storage
            import shlex as _shlex  # noqa: PLC0415
            parts = _shlex.split(cmd_str)
            name = body.get("name")
            if not name:
                for p in parts:
                    if p.startswith("mcp-"):
                        name = p[4:]
                        break
            if not name:
                name = parts[-1].split("/")[-1].replace("-", "_").split()[0]
            server = {
                "name": name,
                "transport": "stdio",
                "command": parts[0],
                "args": parts[1:],
                "enabled": False,   # disabled until first successful test
            }

        if any(s["name"] == server["name"] for s in servers):
            _mlog("server_add_conflict", server=server["name"], transport=server.get("transport"))
            raise HTTPException(status_code=409, detail=f"Server '{server['name']}' already exists")
        servers.append(server)
        _save_mcp_servers(servers)
        _mlog("server_added", server=server["name"], transport=server.get("transport"),
              command=server.get("command", ""), url=server.get("url", ""))
        return {"added": server["name"], "server": server}

    elif action == "remove":
        name = body.get("name", "")
        servers = [s for s in servers if s["name"] != name]
        _save_mcp_servers(servers)
        _mlog("server_removed", server=name)
        return {"removed": name}

    elif action == "toggle":
        name = body.get("name", "")
        enabled = body.get("enabled", True)
        for s in servers:
            if s["name"] == name:
                s["enabled"] = enabled
                break
        _save_mcp_servers(servers)
        _mlog("server_toggled", server=name, enabled=enabled)
        return {"name": name, "enabled": enabled}

    elif action == "update":
        name = body.get("name", "")
        cmd_str = body.get("command", "").strip()
        parts = cmd_str.split()
        for s in servers:
            if s["name"] == name:
                s["command"] = parts[0] if parts else s["command"]
                s["args"] = parts[1:] if len(parts) > 1 else s.get("args", [])
                break
        _save_mcp_servers(servers)
        _mlog("server_updated", server=name, command=cmd_str)
        return {"updated": name}

    elif action == "update_headers":
        name = body.get("name", "")
        new_headers = body.get("headers", {})
        for s in servers:
            if s["name"] == name:
                s.setdefault("headers", {}).update(new_headers)
                s["enabled"] = True   # re-enable after token update
                s.pop("last_status", None)  # clear cached failure
                break
        _save_mcp_servers(servers)
        _mlog("server_headers_updated", server=name, header_keys=list(new_headers.keys()))
        return {"updated": name}

    _mlog("server_unknown_action", server="?", action=action)
    raise HTTPException(status_code=400, detail=f"Unknown action: {action}")


@app.get("/mcp-servers/test")
async def check_one_mcp_server_status(name: str = Query(...)):
    """Test a single MCP server by name. Enables it if live, disables if unreachable."""
    from src.tools.mcp_tools import list_mcp_tools, _mlog  # noqa: PLC0415
    servers = _load_mcp_servers()
    server = next((s for s in servers if s["name"] == name), None)
    if not server:
        raise HTTPException(status_code=404, detail=f"Server '{name}' not found")
    timeout = 15 if server.get("transport", "stdio") == "stdio" else 5
    tools, error = await asyncio.to_thread(list_mcp_tools, server, timeout)
    status = "live" if tools else "unreachable"
    checked_at = _now()
    server["last_status"] = status
    server["last_tools"] = tools
    server["last_checked"] = checked_at
    if status == "live":
        server["enabled"] = True
        _mlog("server_enabled_after_test", server=name, tools=tools)
    else:
        server["enabled"] = False
        _mlog("server_auto_disabled", server=name, error=error or "no tools returned",
              reason="unreachable during single test")
    _save_mcp_servers(servers)
    return {
        "name": name, "status": status,
        "tools": tools, "tool_count": len(tools),
        "error": error or "", "last_checked": checked_at,
        "auto_disabled": status == "unreachable",
    }


@app.get("/mcp-servers/{name}/auth-url")
async def get_mcp_auth_url(name: str):
    """Probe an HTTP MCP server to extract its OAuth authorization URL.
    Uses POST (same as MCP clients) to get the real 401 WWW-Authenticate header,
    then reads authorization_uri from it and builds a browser-openable auth URL."""
    servers = _load_mcp_servers()
    server = next((s for s in servers if s["name"] == name), None)
    if not server:
        raise HTTPException(status_code=404, detail=f"Server '{name}' not found")
    if server.get("transport", "stdio") != "http":
        return {"auth_url": None, "www_authenticate": None, "note": "not an HTTP server"}
    try:
        import requests as _req, re as _re, secrets as _secrets  # noqa: PLC0415
        url = server.get("url", "").rstrip("/")
        # POST a minimal JSON-RPC request — same as MCP clients do — to get the real 401
        resp = _req.post(url, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                         headers={"Content-Type": "application/json", "Accept": "application/json"},
                         timeout=5, allow_redirects=False)
        www_auth = resp.headers.get("WWW-Authenticate", "")
        location  = resp.headers.get("Location", "")

        # Parse authorization_uri from WWW-Authenticate header
        # Format: Bearer realm="mcp", authorization_uri="https://...", token_uri="..."
        auth_uri_m = _re.search(r'authorization_uri="([^"]+)"', www_auth)
        auth_url = None
        if auth_uri_m:
            base_auth = auth_uri_m.group(1)
            # Discover token endpoint from OAuth server metadata
            import hashlib as _hashlib, base64 as _b64, time as _time  # noqa: PLC0415
            issuer = _re.search(r'token_uri="([^"]+)"', www_auth)
            # Derive token endpoint: try token_uri from header, then /.well-known/oauth-authorization-server
            token_endpoint = None
            if issuer:
                token_endpoint = issuer.group(1)
            else:
                # Discover from /.well-known/oauth-authorization-server on the same host
                try:
                    from urllib.parse import urlparse  # noqa: PLC0415
                    parsed = urlparse(url)
                    meta_url = f"{parsed.scheme}://{parsed.netloc}/.well-known/oauth-authorization-server"
                    meta = _req.get(meta_url, timeout=5).json()
                    token_endpoint = meta.get("token_endpoint")
                except Exception:
                    token_endpoint = f"{url.rstrip('/token').rsplit('/', 1)[0]}/token"

            state = _secrets.token_urlsafe(16)
            code_verifier = _secrets.token_urlsafe(43)
            digest = _hashlib.sha256(code_verifier.encode()).digest()
            code_challenge = _b64.urlsafe_b64encode(digest).rstrip(b'=').decode()
            _oauth_state[state] = {
                "code_verifier": code_verifier,
                "server_name": name,
                "token_endpoint": token_endpoint,
                "expires_at": _time.time() + 600,
            }
            from config import APP_BASE_URL as _app_url  # noqa: PLC0415
            from src.utils.logger import mcp_log as _mcp_log  # noqa: PLC0415
            _redirect = f"{_app_url}/mcp-oauth-callback"
            _mcp_log("oauth_redirect_built", server=name, redirect_uri=_redirect, base_url=_app_url)
            params = (f"?response_type=code&client_id=hybrid-agent-pipeline"
                      f"&redirect_uri={_redirect}"
                      f"&scope=mcp&state={state}"
                      f"&code_challenge={code_challenge}&code_challenge_method=S256")
            auth_url = base_auth + params
        elif location and resp.status_code in (301, 302, 307, 308):
            auth_url = location

        return {
            "auth_url": auth_url,
            "www_authenticate": www_auth or None,
            "status_code": resp.status_code,
        }
    except Exception as exc:
        return {"auth_url": None, "www_authenticate": None, "error": str(exc)[:200]}


@app.get("/mcp-servers/status")
async def check_mcp_servers_status(force: bool = Query(default=False)):
    """Ping each configured MCP server and return live/dead status with tool list.
    force=true: test ALL servers regardless of enabled state (used by 'Test All' button).
    All servers are tested in parallel. Persists last_status/last_tools/last_checked.
    Auto-disables unreachable servers."""
    from src.tools.mcp_tools import list_mcp_tools, _mlog  # noqa: PLC0415
    servers = _load_mcp_servers()

    async def _check_one(s: dict) -> dict:
        if not force and not s.get("enabled", True):
            return {
                "name": s["name"], "status": "disabled",
                "tools": s.get("last_tools", []), "tool_count": len(s.get("last_tools", [])),
                "error": "", "last_checked": s.get("last_checked", ""),
            }
        timeout = 15 if s.get("transport", "stdio") == "stdio" else 5
        tools, error = await asyncio.to_thread(list_mcp_tools, s, timeout)
        status = "live" if tools else "unreachable"
        checked_at = _now()
        s["last_status"] = status
        s["last_tools"] = tools
        s["last_checked"] = checked_at
        if status == "unreachable":
            s["enabled"] = False
            _mlog("server_auto_disabled", server=s["name"], error=error or "no tools returned",
                  reason="unreachable during status check — disabled to prevent agent delays")
        elif status == "live" and not s.get("enabled", True):
            s["enabled"] = True
            _mlog("server_auto_enabled", server=s["name"], tools=tools,
                  reason="server is reachable again after force test")
        return {
            "name": s["name"], "status": status,
            "tools": tools, "tool_count": len(tools),
            "error": error or "", "last_checked": checked_at,
            "auto_disabled": status == "unreachable",
        }

    # Run all checks in parallel — wall-clock = slowest single server, not sum of all
    results = await asyncio.gather(*[_check_one(s) for s in servers])

    # Persist updated server states
    if any(s.get("last_status") for s in servers):
        _save_mcp_servers(servers)

    return list(results)

# ── OAuth callback endpoint ───────────────────────────────────────────────────

@app.get("/mcp-oauth-callback", response_class=HTMLResponse)
async def mcp_oauth_callback(code: str = "", state: str = "", error: str = ""):
    """Handle OAuth authorization code callback from MCP server auth flow.
    Exchanges the code for a token using PKCE and saves it to the server config."""
    if error:
        return HTMLResponse(f"""<html><body style="font-family:sans-serif;padding:24px;background:#0f1117;color:#e2e8f0">
        <h2>❌ Authentication failed</h2><p>{error}</p>
        <p>Close this tab and try again.</p></body></html>""")

    pkce = _oauth_state.pop(state, None)
    if not pkce:
        return HTMLResponse("""<html><body style="font-family:sans-serif;padding:24px;background:#0f1117;color:#e2e8f0">
        <h2>❌ Invalid or expired state</h2>
        <p>The auth flow timed out or state was already used. Close this tab and click Auth URL again.</p>
        </body></html>""")

    import time as _time  # noqa: PLC0415
    if _time.time() > pkce["expires_at"]:
        return HTMLResponse("""<html><body style="font-family:sans-serif;padding:24px;background:#0f1117;color:#e2e8f0">
        <h2>❌ Auth flow expired</h2><p>Close this tab and click Auth URL again.</p></body></html>""")

    # Exchange code for token
    try:
        import requests as _req  # noqa: PLC0415
        from config import APP_BASE_URL as _app_url  # noqa: PLC0415
        from src.utils.logger import mcp_log as _mcp_log  # noqa: PLC0415
        _redirect = f"{_app_url}/mcp-oauth-callback"
        _mcp_log("oauth_token_exchange", server=pkce["server_name"],
                 redirect_uri=_redirect, token_endpoint=pkce["token_endpoint"])
        resp = _req.post(pkce["token_endpoint"], data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": _redirect,
            "client_id": "hybrid-agent-pipeline",
            "code_verifier": pkce["code_verifier"],
        }, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=10)

        if not resp.ok:
            return HTMLResponse(f"""<html><body style="font-family:sans-serif;padding:24px;background:#0f1117;color:#e2e8f0">
            <h2>❌ Token exchange failed</h2>
            <p>HTTP {resp.status_code}: {resp.text[:300]}</p>
            <p>Close this tab and try again.</p></body></html>""")

        token_data = resp.json()
        access_token = token_data.get("access_token", "")
        if not access_token:
            return HTMLResponse(f"""<html><body style="font-family:sans-serif;padding:24px;background:#0f1117;color:#e2e8f0">
            <h2>❌ No access token in response</h2><p>{token_data}</p></body></html>""")

        # Save token to server config
        servers = _load_mcp_servers()
        for s in servers:
            if s["name"] == pkce["server_name"]:
                s.setdefault("headers", {})["Authorization"] = f"Bearer {access_token}"
                s["enabled"] = True
                s.pop("last_status", None)
                # Store refresh token and expiry for auto-refresh
                if token_data.get("refresh_token"):
                    s["oauth_refresh_token"] = token_data["refresh_token"]
                if token_data.get("expires_in"):
                    import time as _t  # noqa: PLC0415
                    s["oauth_expires_at"] = _t.time() + int(token_data["expires_in"])
                if pkce.get("token_endpoint"):
                    s["oauth_token_endpoint"] = pkce["token_endpoint"]
                break
        _save_mcp_servers(servers)
        from src.tools.mcp_tools import _mlog  # noqa: PLC0415
        _mlog("oauth_token_saved", server=pkce["server_name"],
              token_type=token_data.get("token_type", "Bearer"),
              has_refresh=bool(token_data.get("refresh_token")),
              expires_in=token_data.get("expires_in"))

        server_name = pkce["server_name"]
        return HTMLResponse(f"""<html><body style="font-family:sans-serif;padding:24px;background:#0f1117;color:#e2e8f0">
        <h2>✅ Authentication successful!</h2>
        <p>Token saved for <strong>{server_name}</strong>.</p>
        <p>Close this tab and click <strong>Test</strong> in the MCP panel to verify.</p>
        <script>
          // Try to notify the parent window
          if (window.opener) {{
            window.opener.postMessage({{type:'mcp-auth-success', server:'{server_name}'}}, '*');
            setTimeout(() => window.close(), 1500);
          }}
        </script>
        </body></html>""")

    except Exception as exc:
        return HTMLResponse(f"""<html><body style="font-family:sans-serif;padding:24px;background:#0f1117;color:#e2e8f0">
        <h2>❌ Error</h2><p>{exc}</p></body></html>""")


@app.get("/models")
async def get_model_names():
    """Return human-readable model names for each alias (from litellm.yaml via MODEL_CONFIG)."""
    from config import MODEL_CONFIG  # noqa: PLC0415
    return {alias: cfg.get("model_name", alias) for alias, cfg in MODEL_CONFIG.items()}


# ── Jira endpoints ────────────────────────────────────────────────────────────

@app.get("/jira/status")
async def jira_status():
    """Check if Jira connection is available. Returns backend type and availability."""
    from src.tools.jira_mcp import is_jira_available  # noqa: PLC0415
    from config import JIRA_BACKEND  # noqa: PLC0415
    available = await asyncio.to_thread(is_jira_available)
    return {"available": available, "backend": JIRA_BACKEND}


@app.get("/jira/ticket")
async def jira_get_ticket(id: str = Query(...)):
    """Fetch a Jira ticket summary, metadata, and subtasks for modal preview."""
    from src.tools.jira_mcp import get_active_jira_mcp_server  # noqa: PLC0415
    from src.tools.mcp_tools import call_mcp_tool  # noqa: PLC0415
    ticket_id = id.upper()

    server = get_active_jira_mcp_server()
    if not server:
        raise HTTPException(status_code=503, detail="No active Jira MCP server")

    async def _call(tool, args):
        return await asyncio.to_thread(call_mcp_tool, server, tool, args, 15)

    try:
        import json as _j  # noqa: PLC0415
        # Fetch main ticket
        raw_str = await _call("jira_get_issue", {"issue_key": ticket_id})
        if not raw_str:
            raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")
        raw = _j.loads(raw_str)

        # Extract assignee — sap-jira returns flat dict with display_name or displayName
        assignee_raw = raw.get("assignee") or {}
        if isinstance(assignee_raw, dict):
            assignee = (assignee_raw.get("display_name") or
                        assignee_raw.get("displayName") or
                        assignee_raw.get("name") or "")
        else:
            assignee = str(assignee_raw)

        # Extract sprint from customfield_10020 (array of sprint objects or strings)
        sprint = ""
        sprint_raw = raw.get("customfield_10020") or raw.get("sprint")
        if sprint_raw:
            if isinstance(sprint_raw, list) and sprint_raw:
                s = sprint_raw[-1]  # last = active sprint
                sprint = s.get("name", "") if isinstance(s, dict) else str(s)
            elif isinstance(sprint_raw, dict):
                sprint = sprint_raw.get("name", "")
            else:
                sprint = str(sprint_raw)

        # Fetch subtasks via parent JQL — sap-jira doesn't return them in the issue
        subtasks = []
        try:
            subs_str = await _call("jira_search",
                {"jql": f"parent={ticket_id}", "limit": 20,
                 "fields": "summary,status,issuetype"})
            if subs_str:
                subs_data = _j.loads(subs_str)
                subtasks = [
                    {"id": s["key"], "summary": s.get("summary", ""),
                     "status": (s.get("status") or {}).get("name", "") if isinstance(s.get("status"), dict) else s.get("status",""),
                     "type": (s.get("issue_type") or {}).get("name","") if isinstance(s.get("issue_type"), dict) else ""}
                    for s in subs_data.get("issues", [])
                ]
        except Exception:
            pass

        status_raw = raw.get("status") or {}
        return {
            "id": raw.get("key", ticket_id),
            "summary": raw.get("summary", ""),
            "status": status_raw.get("name", "") if isinstance(status_raw, dict) else str(status_raw),
            "priority": (raw.get("priority") or {}).get("name", "") if isinstance(raw.get("priority"), dict) else raw.get("priority",""),
            "assignee": assignee,
            "sprint": sprint,
            "subtasks": subtasks,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)[:200])


@app.get("/jira/search")
async def jira_search(q: str = "", max_results: int = 8):
    """Live search Jira issues by ticket ID prefix or summary text."""
    from src.tools.jira_mcp import search_jira_issues  # noqa: PLC0415
    if not q.strip():
        return []
    results = await asyncio.to_thread(search_jira_issues, q.strip(), max_results)
    return results


# ── System stats endpoint ─────────────────────────────────────────────────────

@app.get("/system/stats")
async def system_stats():
    """Return current CPU and memory usage percentages. Cross-platform via psutil."""
    try:
        import psutil as _psutil  # noqa: PLC0415
        return {
            "cpu": _psutil.cpu_percent(interval=None),
            "memory": _psutil.virtual_memory().percent,
        }
    except Exception:
        return {"cpu": 0.0, "memory": 0.0}


# ── Global context endpoints ──────────────────────────────────────────────────

@app.get("/global-context")
async def get_global_context_endpoint():
    """Return content and path of ~/.localagent/global-context.md."""
    from src.tools.context_tools import get_global_context, global_context_path  # noqa: PLC0415
    return {"content": get_global_context(), "path": global_context_path()}


@app.post("/global-context/upload")
async def upload_global_context(file: UploadFile):
    """Upload and save a new global-context.md."""
    from src.tools.context_tools import save_global_context  # noqa: PLC0415
    content = await file.read()
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File must be UTF-8 text or markdown")
    save_global_context(text)
    return {"saved": True, "chars": len(text)}


@app.get("/global-context/download")
async def download_global_context():
    """Download the current global-context.md file."""
    from src.tools.context_tools import get_global_context, global_context_path  # noqa: PLC0415
    from fastapi.responses import Response  # noqa: PLC0415
    content = get_global_context()
    return Response(
        content=content.encode("utf-8"),
        media_type="text/markdown",
        headers={"Content-Disposition": "attachment; filename=global-context.md"},
    )


# ── File search endpoint ──────────────────────────────────────────────────────

@app.get("/files/search")
async def file_search(q: str = "", limit: int = 15):
    """Search files by name fragment across active repos only."""
    from src.tools.filesystem_tools import search_files_by_name  # noqa: PLC0415
    if not q.strip():
        return []
    active_names = set(_load_active_repos())
    repos_raw = _load_repo_list()
    active_repos = {
        r["name"]: Path(r["path"]).expanduser()
        for r in repos_raw
        if r["name"] in active_names and Path(r["path"]).expanduser().exists()
    }
    return await asyncio.to_thread(search_files_by_name, active_repos, q.strip(), limit)


# ── Guidelines endpoints ───────────────────────────────────────────────────────

_MAX_GUIDELINES = 5
_GUIDELINES_DIR = Path(__file__).parent / "guidelines"
_GUIDELINES_DIR.mkdir(exist_ok=True)


def _load_guidelines_index() -> list[dict]:
    raw = _get_all_config().get("PIPELINE_GUIDELINES", "[]")
    try:
        return json.loads(raw) or []
    except Exception:
        return []


def _save_guidelines_index(items: list[dict]) -> None:
    with _db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
            ("PIPELINE_GUIDELINES", json.dumps(items), _now()),
        )


@app.get("/guidelines")
async def list_guidelines():
    """List all saved guideline files."""
    items = _load_guidelines_index()
    return [
        {**g, "content_preview": _read_guideline_preview(g["filename"])}
        for g in items
    ]


def _read_guideline_preview(filename: str) -> str:
    path = _GUIDELINES_DIR / filename
    try:
        text = path.read_text(encoding="utf-8")
        return text[:200] + ("…" if len(text) > 200 else "")
    except Exception:
        return ""


@app.post("/guidelines/upload")
async def upload_guideline(file: UploadFile, name: str = ""):
    """Upload a markdown guidelines file (max 5 total)."""
    items = _load_guidelines_index()
    if len(items) >= _MAX_GUIDELINES:
        raise HTTPException(status_code=400,
                            detail=f"Max {_MAX_GUIDELINES} guideline files allowed — remove one first")
    content = await file.read()
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File must be UTF-8 text or markdown")

    display_name = name.strip() or file.filename or "guidelines"
    # sanitise filename
    import re as _re  # noqa: PLC0415
    safe = _re.sub(r'[^\w\-.]', '_', display_name)
    if not safe.endswith(".md"):
        safe += ".md"
    # avoid collisions
    if any(g["filename"] == safe for g in items):
        safe = f"{safe[:-3]}_{len(items)}.md"

    (_GUIDELINES_DIR / safe).write_text(text, encoding="utf-8")
    entry = {"name": display_name, "filename": safe, "uploaded_at": _now(), "size": len(text)}
    items.append(entry)
    _save_guidelines_index(items)
    return entry


@app.delete("/guidelines/{filename}")
async def delete_guideline(filename: str):
    """Remove a guideline file."""
    items = _load_guidelines_index()
    items = [g for g in items if g["filename"] != filename]
    _save_guidelines_index(items)
    try:
        (_GUIDELINES_DIR / filename).unlink(missing_ok=True)
    except Exception:
        pass
    return {"deleted": filename}


@app.get("/guidelines/{filename}")
async def get_guideline(filename: str):
    """Return full content of a guideline file."""
    path = _GUIDELINES_DIR / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail="Guideline not found")
    return {"filename": filename, "content": path.read_text(encoding="utf-8")}


# ── Repo management endpoints ─────────────────────────────────────────────────

def _load_repo_list() -> list[dict]:
    raw = _get_all_config().get("REPO_LIST", "[]")
    try:
        return json.loads(raw) or []
    except Exception:
        return []


def _load_active_repos() -> list[str]:
    raw = _get_all_config().get("ACTIVE_REPOS", "[]")
    try:
        return json.loads(raw) or []
    except Exception:
        return []


def _save_repo_list(repos: list[dict], active: list[str]) -> None:
    now = _now()
    with _db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
            ("REPO_LIST", json.dumps(repos), now),
        )
        conn.execute(
            "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
            ("ACTIVE_REPOS", json.dumps(active), now),
        )
    # Reload config so agents pick up new repo list immediately
    _apply_config_to_env({})


@app.get("/repos")
async def get_repos():
    """Return all configured repos with existence check and active status."""
    repos = _load_repo_list()
    active = set(_load_active_repos())
    return [
        {
            "name": r["name"],
            "path": r["path"],
            "exists": Path(r["path"]).expanduser().exists(),
            "active": r["name"] in active,
        }
        for r in repos
    ]


@app.post("/repos")
async def manage_repo(body: dict):
    """
    Manage the repo list.
    action=add:    {path: str} — adds repo, name derived from last path segment
    action=remove: {name: str} — removes repo from list
    action=toggle: {name: str, active: bool} — toggle active state
    """
    action = body.get("action")
    repos = _load_repo_list()
    active = _load_active_repos()

    if action == "add":
        raw_path = body.get("path", "").strip()
        if not raw_path:
            raise HTTPException(status_code=400, detail="path is required")
        p = Path(raw_path).expanduser()
        name = p.name  # last segment is the repo name
        if not name:
            raise HTTPException(status_code=400, detail="Could not derive repo name from path")
        if any(r["name"] == name for r in repos):
            raise HTTPException(status_code=409, detail=f"Repo '{name}' already exists")
        repos.append({"name": name, "path": str(p)})
        active.append(name)  # active by default
        _save_repo_list(repos, active)
        return {"added": name, "path": str(p), "exists": p.exists()}

    elif action == "remove":
        name = body.get("name", "")
        if not name:
            raise HTTPException(status_code=400, detail="name is required")
        repos = [r for r in repos if r["name"] != name]
        active = [n for n in active if n != name]
        _save_repo_list(repos, active)
        return {"removed": name}

    elif action == "toggle":
        name = body.get("name", "")
        make_active = body.get("active", True)
        if not name:
            raise HTTPException(status_code=400, detail="name is required")
        if make_active and name not in active:
            active.append(name)
        elif not make_active and name in active:
            active = [n for n in active if n != name]
        _save_repo_list(repos, active)
        return {"name": name, "active": make_active}

    raise HTTPException(status_code=400, detail=f"Unknown action: {action}")


# ── Config endpoints ──────────────────────────────────────────────────────────

class ConfigResponse(BaseModel):
    local_dev_code_base: str
    is_set: bool
    repos_found: list[str]
    repos_missing: list[str]
    env_file_exists: bool


class UpdateConfigRequest(BaseModel):
    local_dev_code_base: str


@app.get("/config", response_model=ConfigResponse)
async def get_config():
    """Return current LOCAL_DEV_CODE_BASE and repo discovery results."""
    from config import LOCAL_DEV_CODE_BASE, LOCAL_DEV_REPOS
    base_str = str(LOCAL_DEV_CODE_BASE)
    found = [name for name, path in LOCAL_DEV_REPOS.items() if path.exists()]
    missing = [name for name, path in LOCAL_DEV_REPOS.items() if not path.exists()]
    return ConfigResponse(
        local_dev_code_base=base_str,
        is_set=bool(os.getenv("LOCAL_DEV_CODE_BASE", "")),
        repos_found=found,
        repos_missing=missing,
        env_file_exists=_ENV_FILE.exists(),
    )


@app.post("/config")
async def update_config(req: UpdateConfigRequest):
    """Persist LOCAL_DEV_CODE_BASE to .env and reload config."""
    import importlib
    import config as cfg_module

    raw = req.local_dev_code_base.strip()
    if not raw:
        raise HTTPException(status_code=400, detail="local_dev_code_base cannot be empty")

    # Expand ~ before storing
    expanded = str(Path(raw).expanduser())
    resolved = Path(expanded)
    exists = resolved.exists()

    # Write to .env (create if missing)
    if not _ENV_FILE.exists():
        _ENV_FILE.write_text(f"LOCAL_DEV_CODE_BASE={raw}\n", encoding="utf-8")
    else:
        set_key(str(_ENV_FILE), "LOCAL_DEV_CODE_BASE", raw)

    # Reload env + config module so the running process picks it up immediately
    os.environ["LOCAL_DEV_CODE_BASE"] = expanded
    load_dotenv(_ENV_FILE, override=True)
    importlib.reload(cfg_module)

    from config import LOCAL_DEV_REPOS
    found = [name for name, path in LOCAL_DEV_REPOS.items() if path.exists()]
    missing = [name for name, path in LOCAL_DEV_REPOS.items() if not path.exists()]

    return {
        "saved": True,
        "local_dev_code_base": raw,
        "expanded": expanded,
        "path_exists": exists,
        "repos_found": found,
        "repos_missing": missing,
    }


# ── Pipeline runner ───────────────────────────────────────────────────────────

def _make_initial_state(pid: str, req: StartPipelineRequest) -> PipelineState:
    # Load guideline content for any selected files
    guidelines_text = ""
    if req.guidelines:
        parts = []
        for filename in req.guidelines:
            path = _GUIDELINES_DIR / filename
            try:
                parts.append(f"### {filename}\n{path.read_text(encoding='utf-8')}")
            except Exception:
                pass
        if parts:
            guidelines_text = "\n\n".join(parts)

    return {
        "pipeline_id": pid,
        "input_mode": req.input_mode,
        "jira_ticket_id": req.ticket_id,
        "plain_text_requirements": req.plain_text,
        "plain_text_refs": req.refs,
        "guidelines": guidelines_text,
        "enable_overseer": req.enable_overseer,
        "enable_expert_review": req.enable_expert_review,
        "requirements_approved": False,
        "approval_feedback": "",
        "approval_refs": [],
        "approval_iteration": 0,
        "requirements_questions": [],
        "plan_reasoning": "",
        "plan_approved": False,
        "plan_feedback": "",
        "plan_refs": [],
        "plan_approval_iteration": 0,
        "plan_questions": [],
        "total_input_tokens": 0,
        "total_output_tokens": 0,
        "expert_input_tokens": 0,
        "expert_output_tokens": 0,
        "ticket_data": {},
        "subtasks": [],
        "feasibility_report": {},
        "worker_assignments": {},
        "code_diffs": {},
        "checkstyle_violations": {},
        "checkstyle_pass": False,
        "test_results": {},
        "quality_score": 0.0,
        "overseer_notes": "",
        "iteration_count": 0,
        "coverage_report": {},
        "coverage_iteration": 0,
        "code_review_comments": [],
        "review_iteration": 0,
        "status": "running",
        "session_title": "",
        "_log_synced_count": 0,   # tracks how many log_events we've already consumed
        "log_events": [f"[{_now()}] Starting pipeline for {req.input_mode}: {req.ticket_id or req.plain_text}"],
    }


async def _run_pipeline(pipeline_id: str, req: StartPipelineRequest) -> None:
    pipelines[pipeline_id]["status"] = "running"
    initial_state = _make_initial_state(pipeline_id, req)
    # thread_id is required by MemorySaver checkpointer — use pipeline_id as the thread
    config = {"configurable": {"thread_id": pipeline_id}, "max_concurrency": getattr(_graph, "_max_concurrency", 2), "recursion_limit": 500}

    try:
        final_state = await asyncio.to_thread(_graph.invoke, initial_state, config)
        if final_state is None or _graph.get_state({"configurable": {"thread_id": pipeline_id}}).next:
            snapshot = _graph.get_state({"configurable": {"thread_id": pipeline_id}})
            paused_state = snapshot.values
            next_nodes = list(snapshot.next or [])
            paused_state["status"] = "awaiting_plan_approval" if "planning_approval" in next_nodes else "awaiting_approval"
            _sync_state(pipeline_id, paused_state)
        else:
            _sync_state(pipeline_id, final_state)
    except Exception as e:
        pipelines[pipeline_id].update({
            "status": "error",
            "log_events": pipelines[pipeline_id]["log_events"] + [f"[{_now()}] ERROR: {e}"],
        })
        _save_session(pipeline_id, pipelines[pipeline_id])


async def _resume_pipeline(pipeline_id: str) -> None:
    """Resume a pipeline paused at the approval gate using LangGraph interrupt/resume."""
    p = pipelines[pipeline_id]
    state = p.get("state", {})
    config = {"configurable": {"thread_id": pipeline_id}, "max_concurrency": getattr(_graph, "_max_concurrency", 2), "recursion_limit": 500}

    # Push ONLY the approval decision fields into the checkpointer.
    # Never include log_events — its reducer is operator.add so passing
    # the full list would append it again, tripling all log entries.
    _graph.update_state(
        {"configurable": {"thread_id": pipeline_id}},
        {
            "requirements_approved":   state.get("requirements_approved", False),
            "approval_feedback":       state.get("approval_feedback", ""),
            "approval_iteration":      state.get("approval_iteration", 0),
            "plan_approved":           state.get("plan_approved", False),
            "plan_feedback":           state.get("plan_feedback", ""),
            "plan_approval_iteration": state.get("plan_approval_iteration", 0),
            # worker_assignments intentionally NOT pushed — preserve checkpointer value
            # so task_planner's early-exit guard works correctly after approval
        },
    )

    try:
        # Resume from the interrupt point by invoking with None
        final_state = await asyncio.to_thread(_graph.invoke, None, config)
        if final_state is None or _graph.get_state({"configurable": {"thread_id": pipeline_id}}).next:
            snapshot = _graph.get_state({"configurable": {"thread_id": pipeline_id}})
            paused_state = snapshot.values
            # Determine which gate we paused at
            next_nodes = [n for n in (snapshot.next or [])]
            if "planning_approval" in next_nodes:
                paused_state["status"] = "awaiting_plan_approval"
            else:
                paused_state["status"] = "awaiting_approval"
            _sync_state(pipeline_id, paused_state)
        else:
            _sync_state(pipeline_id, final_state)
    except Exception as e:
        pipelines[pipeline_id].update({
            "status": "error",
            "log_events": pipelines[pipeline_id]["log_events"] + [f"[{_now()}] ERROR on resume: {e}"],
        })
        _save_session(pipeline_id, pipelines[pipeline_id])


def _sync_state(pipeline_id: str, final_state: dict) -> None:
    import time as _time  # noqa: PLC0415
    p = pipelines[pipeline_id]
    new_title = final_state.get("session_title", "")
    if new_title and new_title != p.get("label", ""):
        p["label"] = new_title

    existing_count = p.get("_log_synced_count", 0)
    all_events = final_state.get("log_events", [])
    new_events = all_events[existing_count:]
    if new_events:
        p["log_events"] = p.get("log_events", []) + new_events
        p["_log_synced_count"] = len(all_events)
        from src.tools.context_tools import append_log_line  # noqa: PLC0415
        for line in new_events:
            append_log_line(pipeline_id, line)

    # Stage timing telemetry
    now_ms = int(_time.time() * 1000)
    import re as _re  # noqa: PLC0415
    active_stage = None
    for line in reversed(new_events):
        m = _re.match(r'\[[\d:]+\]\s+(\w+)[:\[]', line)
        if m:
            active_stage = m.group(1)
            break
    prev_stage = p.get("_current_stage")
    stage_start = p.get("_stage_start_ms", now_ms)
    if prev_stage and active_stage and prev_stage != active_stage:
        p.setdefault("stage_timings", []).append({
            "stage": prev_stage,
            "duration_ms": now_ms - stage_start,
        })
    if active_stage:
        if active_stage != p.get("_current_stage"):
            p["_current_stage"] = active_stage
            p["_stage_start_ms"] = now_ms
    elif not p.get("_stage_start_ms"):
        p["_stage_start_ms"] = now_ms

    p.update({
        "status": final_state.get("status", "done"),
        "quality_score": final_state.get("quality_score"),
        "state": final_state,
    })
    status = final_state.get("status", "done")
    if status in ("done", "needs_review", "error", "awaiting_approval", "awaiting_plan_approval"):
        _save_session(pipeline_id, pipelines[pipeline_id])

    # Write metadata.json and update global token totals on terminal states
    if status in ("done", "needs_review", "error"):
        from src.tools.context_tools import write_metadata, update_token_totals  # noqa: PLC0415
        local_in  = final_state.get("total_input_tokens", 0)
        local_out = final_state.get("total_output_tokens", 0)
        exp_in    = final_state.get("expert_input_tokens", 0)
        exp_out   = final_state.get("expert_output_tokens", 0)
        write_metadata(pipeline_id, {
            "pipeline_id": pipeline_id,
            "label": p.get("label", ""),
            "started_at": p.get("started_at", ""),
            "finished_at": _now(),
            "status": status,
            "quality_score": final_state.get("quality_score"),
            "local_input_tokens": local_in,
            "local_output_tokens": local_out,
            "expert_input_tokens": exp_in,
            "expert_output_tokens": exp_out,
            "stage_timings": p.get("stage_timings", []),
        })
        update_token_totals(local_in, local_out, exp_in, exp_out)


def _now() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


# ── CLI entry point ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Agent pipeline CLI")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--ticket", help="Jira ticket ID, e.g. ARBSS-12345")
    group.add_argument("--text", help="Plain text requirements (quote the string)")
    args = parser.parse_args()

    import asyncio as _asyncio

    _init_db()
    print("Building graph from graph.yaml...")
    graph = _asyncio.run(build_graph("graph.yaml"))

    pid = str(uuid.uuid4())[:8]
    if args.ticket:
        req = StartPipelineRequest(input_mode="jira", ticket_id=args.ticket)
    else:
        req = StartPipelineRequest(input_mode="text", plain_text=args.text)

    state = _make_initial_state(pid, req)
    print(f"\nRunning pipeline {pid}...\n")
    max_c = getattr(graph, "_max_concurrency", 2)

    prev_log_len = 0
    for chunk in graph.stream(state, {"max_concurrency": max_c}, stream_mode="values"):
        events = chunk.get("log_events", [])
        for event in events[prev_log_len:]:
            print(event)
            if chunk.get("status") == "awaiting_approval":
                print("\n--- REQUIREMENTS PARSED ---")
                td = chunk.get("ticket_data", {})
                print(f"Summary: {td.get('summary', '')}")
                print("Acceptance Criteria:")
                for ac in td.get("acceptance_criteria", []):
                    print(f"  • {ac}")
                print("Subtasks:")
                for st in chunk.get("subtasks", []):
                    print(f"  • {st.get('description', '')}")
                print()
                user_input = input("Type APPROVE to proceed, or enter feedback: ").strip()
                if user_input.upper() == "APPROVE":
                    chunk["requirements_approved"] = True
                    chunk["approval_feedback"] = ""
                else:
                    chunk["approval_feedback"] = user_input
                    chunk["requirements_approved"] = False
                state = chunk
        prev_log_len = len(events)

    print(f"\nDone. Status: {chunk.get('status')} | Score: {chunk.get('quality_score')}")
