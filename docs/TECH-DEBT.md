# Technical Debt — Parked for Future Upgrade

> **Date:** 2026-08-05 (updated)  
> **Branch:** `modularVanillaUI`  
> **Context:** Identified during the modular re-architecture review. Updated after Svelte migration was abandoned.  

This file documents architectural issues that were intentionally **not resolved** during
the re-architecture because they require behavioral changes, new infrastructure dependencies,
or are out of scope for a backend refactor. Each item includes findings, impact assessment,
and a concrete implementation path for when the upgrade becomes necessary.

---

## TD-001: In-Memory Pipeline Registry → Redis/Distributed Store

**Priority:** Medium (only matters for multi-user/team deployment)  
**Effort:** ~2-3 days  
**Blocked by:** Decision on deployment model (single-user local vs team service)

### Current State

```python
# main.py line 215
pipelines: dict[str, dict] = {}  # Global mutable state
```

All active pipeline runs live in a process-global Python dictionary. The SSE streaming
endpoint (`/pipeline/{pid}/stream`) polls this dict every 500ms to send updates to the UI.

### What IS Already Persisted (Important Context)

The system already has significant persistence via SQLite + filesystem:

1. **`_save_session()`** writes every pipeline to SQLite with a `localagent_path` column
   pointing to `~/.localagent/<pid>/` where session artifacts are stored
2. **`_load_awaiting_sessions()`** on startup restores all `awaiting_approval` sessions
   from SQLite back into the in-memory dict, including reading `log_events` from
   `~/.localagent/<pid>/session.log`
3. **`localagent_path`** column in sessions table → filesystem directory with:
   - `session.log` — full log event history
   - `plan.md` — task planner output
   - `requirements.md` — parsed ACs and subtasks
   - `code_diffs.json` — all code changes per repo
   - `overseer_review.md` — quality gate feedback
   - `expert_review.md` — code reviewer comments
   - `metadata.json` — token counts, timings, config snapshot

**What survives restart:** `awaiting_approval` sessions (fully restored), completed/failed
sessions (viewable from history), all session artifacts on filesystem.

**What is lost on crash:** Only the **LangGraph execution state** of actively-running
pipelines (status=`running` or `starting`) — i.e., which agent node is currently executing
and the in-memory checkpointer state. The session data, logs, and artifacts up to the
crash point survive via the filesystem.

### Remaining Problems (Narrower Than Initially Stated)

| Problem | Impact | When It Matters |
|---------|--------|-----------------|
| Mid-execution LangGraph state lost on crash | Medium | Only for pipelines actively running (not paused/completed) |
| Cannot run multiple server instances | Medium | Only for team deployment behind load balancer |
| No locking on concurrent dict access | Low | Python GIL protects dict ops, but architecturally fragile |
| SSE polling (500ms) is inefficient | Low | Works fine for 1-5 concurrent pipelines |
| Cannot resume a crashed pipeline from last agent | Medium | Would need persistent checkpointer (Redis/PostgreSQL) |

### Implementation Path (When Ready)

**Prerequisites:**
- `brew install redis` (macOS) or Docker Redis container
- Add `redis>=5.0.0` to `requirements.txt`

**Step 1 — Replace the dict with Redis-backed store:**
```python
# src/server/pipeline_store.py (new file)
import json
import redis

class PipelineStore:
    def __init__(self, redis_url: str = "redis://localhost:6379"):
        self._r = redis.from_url(redis_url)
        self._ttl = 86400  # 24 hours

    def get(self, pid: str) -> dict | None:
        raw = self._r.get(f"pipeline:{pid}")
        return json.loads(raw) if raw else None

    def set(self, pid: str, data: dict) -> None:
        self._r.set(f"pipeline:{pid}", json.dumps(data, default=str), ex=self._ttl)

    def delete(self, pid: str) -> None:
        self._r.delete(f"pipeline:{pid}")

    def list_all(self) -> list[str]:
        keys = self._r.keys("pipeline:*")
        return [k.decode().split(":", 1)[1] for k in keys]

    def append_log(self, pid: str, event: str) -> None:
        self._r.rpush(f"pipeline:{pid}:log", event)

    def get_log(self, pid: str, from_idx: int = 0) -> list[str]:
        return [e.decode() for e in self._r.lrange(f"pipeline:{pid}:log", from_idx, -1)]
```

**Step 2 — Replace SSE polling with Redis pub/sub:**
```python
# Instead of polling dict every 500ms:
async def event_generator():
    pubsub = redis_client.pubsub()
    pubsub.subscribe(f"pipeline:{pid}:events")
    async for message in pubsub.listen():
        if message["type"] == "message":
            yield {"data": message["data"].decode()}
```

**Step 3 — Update `_run_pipeline` to publish events:**
```python
# After each agent step:
redis_client.publish(f"pipeline:{pid}:events", log_line)
redis_client.set(f"pipeline:{pid}", json.dumps(state))
```

**Step 4 — Update all route handlers** to use `PipelineStore` instead of `pipelines[pid]`

### Benefits When Implemented

| Benefit | Value |
|---------|-------|
| Server restart doesn't lose running pipelines | Pipelines resume from last checkpoint |
| Multiple server instances possible | Load balance across machines |
| Pipeline state survives crashes | 30+ min pipelines are protected |
| Pub/sub for SSE | More efficient than 500ms polling, instant updates |
| TTL auto-cleanup | Old pipeline data expires automatically |

### Decision Criteria

Implement this when ANY of these become true:
- [ ] More than 1 person uses the pipeline simultaneously
- [ ] Server needs to be deployed as a persistent service (not local dev tool)
- [ ] Pipeline runs regularly exceed 30 minutes and crash recovery matters
- [ ] You want to run the server behind nginx/Caddy with multiple workers

---

## TD-002: UI Modularization (Vanilla JS — ES Modules)

**Priority:** Medium (functional, but hard to maintain at 2592 lines)  
**Effort:** ~2-3 days  
**Blocked by:** Nothing — can be done incrementally  
**Status:** ⚠️ Svelte migration attempted and abandoned (see note below)

### Current State

`ui/app.js` is a single 2592-line imperative JavaScript file. It works well and the UX
is good, but maintenance requires careful testing since changes can break unrelated features.

### Note on Svelte Migration (Abandoned 2026-08-05)

A full Svelte 5 + Tailwind + Flowbite migration was attempted on the `modular` branch.
It was abandoned because:
- Svelte 5 runes syntax incompatible with Svelte 4 component patterns
- Flowbite-svelte required Tailwind v4 (breaking change from v3)
- Multiple UI regressions: MCP panel broken, test buttons non-functional, styling conflicts
- The vanilla JS UI already works perfectly — the framework added complexity without benefit

**Decision: Keep vanilla JS, modularize with ES modules instead.**

### Implementation Path (Recommended)

Split `app.js` into ES modules — no build step, no npm, no framework:
```
ui/
├── index.html          (add type="module" to script tag)
├── app.js              → thin bootstrap (imports modules)
├── modules/
│   ├── theme.js        (~30 lines)
│   ├── tabs.js         (~200 lines)
│   ├── pipeline.js     (~400 lines — SSE, stages, log viewer)
│   ├── history.js      (~150 lines)
│   ├── settings.js     (~200 lines)
│   ├── mcp.js          (~400 lines)
│   ├── appconfig.js    (~300 lines)
│   ├── jira.js         (~150 lines)
│   └── at-mention.js   (~100 lines)
└── components/
    ├── stage-bar.js
    ├── approval-panel.js
    ├── plan-approval.js
    ├── log-viewer.js
    └── sparkline.js
```

### Decision Criteria

Implement this when:
- [ ] A new major UI feature is planned (e.g., visual pipeline editor)
- [ ] Multiple developers need to work on the UI simultaneously
- [ ] UI bugs become frequent due to the monolithic structure

---

## TD-003: ~~Remaining 8 Agents Not Yet Migrated to src/~~ ✅ RESOLVED

**Status:** ✅ **Fully resolved** (2026-08-06, Phase 5 commits `7328f60`–`913c4e1`)  
**Resolution:** All 15 agents migrated to `src/agents/` with `@register_agent` pattern.

### Final Architecture

```
src/agents/
├── ingestion/   → InputRouterAgent, JiraParserAgent, PlainTextInputAgent
├── planning/    → RequirementsApprovalAgent, PlanningApprovalAgent, FeasibilityScannerAgent, TaskPlannerAgent
├── execution/   → CheckstyleCheckerAgent, CodeWorkerAgent, ReviewImplementerAgent, TestRunnerAgent
└── audit/       → OverseerAgent, CoverageCheckerAgent, CodeReviewerAgent, FinalGateAgent
```

- **17 registrations** in AgentRegistry (15 classes; CheckstyleChecker registers 3 variants)
- **All `pipeline/agents/` files** are thin shims (7 lines each, except `task_planner` which keeps routing functions)
- **Only `start_workers`** remains on dotpath fallback (passthrough function, not an agent)

---

## TD-004: ~~Tools Not Yet Inheriting AbstractTool~~ ✅ RESOLVED

**Status:** ✅ **Fully resolved** (2026-08-06, Phase 6 commits `d59563c`–`1eb55d4`)  
**Resolution:** All 7 tools migrated to `src/tools/` with `@register_tool` pattern.

### Final Architecture

```
src/tools/
├── baseTool.py          — AbstractTool (sync, structured ToolError, retry support)
├── build_tools.py       — BuildTools @register_tool("build_tools")
├── web_tools.py         — WebSearchTool @register_tool("web_search")
├── git_tools.py         — GitTools @register_tool("git_tools")
├── filesystem_tools.py  — FilesystemTools @register_tool("filesystem_tools")
├── context_tools.py     — ContextTools @register_tool("context_tools")
├── jira_mcp.py          — JiraMcpTool @register_tool("jira_mcp")
└── mcp_tools.py         — (module-level functions, registered as "mcp_tools")
```

- **ToolRegistry:** `['build_tools', 'context_tools', 'filesystem_tools', 'git_tools', 'jira_mcp', 'mcp_tools', 'web_search']`
- **All `tools/*.py` files** are thin shims (7-15 lines) re-exporting from `src/tools/`
- **AbstractTool** rewritten to sync (matching Phase 0 decision) with `_run_subprocess()` + `ToolError`
- **Subprocess calls** now have structured error handling (timeout, not-found, generic)
- **Retry support** via `execute_with_retry(max_retries=2)` with linear backoff

---

## TD-005: main.py Routes — Cutover Gap (Phase 3.2)

**Priority:** Low (only needed if Phase 3.3 is pursued)  
**Effort:** ~2-3 hours  
**Blocked by:** Nothing  
**Status:** ⏸ **DEFERRED** — no runtime benefit until Phase 3.3 (thin main.py) is done

### Risk-Reward Analysis

| Dimension | Assessment |
|-----------|-----------|
| **Risk** | 🟢 Very Low — straightforward copy from main.py to route modules |
| **Reward** | 🟡 Low-Medium — only matters if Phase 3.3 is done |
| **Why deferred** | Zero runtime benefit. main.py already has all 41 endpoints working. The route modules in `src/server/routes/` are parallel infrastructure not connected to the running app. |

### Current State

**7 route modules** already exist in `src/server/routes/` with real logic:

| Module | Endpoints covered |
|--------|-------------------|
| `system.py` | `/system/stats`, `/cache/stats`, `/cache/clear`, `/i18n`, `/i18n/{locale}`, `/files/search` |
| `pipeline.py` | `/pipeline/start`, `/pipeline/list`, `/pipeline/{pid}`, `/pipeline/{pid}/stream`, `/pipeline/{pid}/approve`, `/pipeline/{pid}/feedback`, `/pipeline/{pid}/approve-plan`, `/pipeline/{pid}/replan`, `/pipeline/{pid}/stop`, `DELETE /pipeline/{pid}` |
| `sessions.py` | `/sessions`, `/sessions/{sid}`, `DELETE /sessions/{sid}` |
| `config.py` | `/app-config` (GET/POST), `/config` (GET/POST), `/repos` (GET/POST), `/models`, `/global-context` (GET), `/global-context/upload`, `/global-context/download` |
| `jira.py` | `/jira/status`, `/jira/ticket`, `/jira/search` |
| `mcp.py` | `/mcp-servers` (GET/POST), `/mcp-servers/test`, `/mcp-servers/status` |
| `landing.py` | `/` (landing page HTML) |

### Missing Endpoints (must be added before cutover)

These 8 endpoints exist in `main.py` but have **no counterpart** in `src/server/routes/`:

| Endpoint | Should go in |
|----------|-------------|
| `POST /pipeline/{pid}/snapshot` | `pipeline.py` |
| `POST /pipeline/{pid}/update-ac` | `pipeline.py` |
| `GET /mcp-servers/{name}/auth-url` | `mcp.py` |
| `GET /mcp-oauth-callback` | `mcp.py` |
| `GET /guidelines` | `config.py` |
| `POST /guidelines/upload` | `config.py` |
| `DELETE /guidelines/{filename}` | `config.py` |
| `GET /guidelines/{filename}` | `config.py` |

### When to Complete

- Before Phase 3.3 cutover (switching `main.py` to thin entrypoint calling `create_app()`)
- Each missing endpoint is a straightforward copy from `main.py` into the appropriate route module

### Decision Criteria

Implement this when:
- [ ] Phase 3.3 (thin main.py) is actively being pursued
- [ ] A new endpoint needs to be added and you want it in the modular route structure
- [ ] Route-level middleware (auth, rate limiting) is needed on specific endpoint groups

---

## TD-008: Thin main.py Entrypoint (Phase 3.3)

**Priority:** Low (no user-facing benefit)  
**Effort:** ~1-2 days  
**Blocked by:** TD-005 (missing endpoints must be added first)  
**Status:** ⏸ **DEFERRED** — high risk, no runtime benefit

### Risk-Reward Analysis

| Dimension | Assessment |
|-----------|-----------|
| **Risk** | 🔴 **High** — replaces 1971 lines of working code with `create_app()` |
| **Reward** | 🟡 Medium — cleaner architecture, route-level testing, per-router middleware |
| **Why deferred** | The app works perfectly with the current 1971-line main.py. This refactor provides no user-facing benefit and carries significant regression risk. |

### Specific Risks

1. **1971 lines of working code replaced** — any missed endpoint, middleware, or startup logic breaks the app
2. **Complex state management** — global `pipelines` dict, SSE streaming, SQLite session restore on startup, background tasks, CORS config, static file serving
3. **Route modules may be stale** — `src/server/routes/` were written speculatively and may not handle all edge cases that `main.py` handles (error responses, auth headers, etc.)
4. **Testing is hard** — requires running the full server with AI models to verify all 41 endpoints work
5. **Debugging is painful** — if it breaks, which of 41 endpoints broke? Rollback is easy (git revert) but root-cause analysis is time-consuming

### What Would Be Gained

- `main.py` becomes ~50 lines (import + `create_app()` + `uvicorn.run()`)
- Route-level testing possible (test individual route modules in isolation)
- Easier to add new endpoints (just add to the right route module)
- Middleware can be applied per-router (e.g., auth only on pipeline routes)

### Decision Criteria

Implement this when:
- [ ] Auth middleware is needed on specific route groups (not all endpoints)
- [ ] main.py becomes genuinely difficult to navigate (currently manageable with IDE search)
- [ ] Multiple developers need to work on different endpoints simultaneously
- [ ] Route-level unit testing becomes a requirement

---

## TD-009: Config Consolidation (Phase 3.4)

**Priority:** Low (both configs coexist without conflict)  
**Effort:** ~3-4 hours  
**Blocked by:** Nothing  
**Status:** ⏸ **DEFERRED** — no conflict today, medium risk due to universal import

### Risk-Reward Analysis

| Dimension | Assessment |
|-----------|-----------|
| **Risk** | 🟡 **Medium** — `config.py` is imported by everything (main.py, all agents, all tools) |
| **Reward** | 🟢 Low — eliminates developer confusion, single source of truth |
| **Why deferred** | Both `config.py` and `src/core/baseConfig.py` coexist peacefully. They serve different purposes (constants vs runtime DB-backed config). Merging risks import cycles or breaking the config cache. |

### Current Coexistence

| File | Purpose | Imported by |
|------|---------|-------------|
| `config.py` | Constants: `MODEL_CONFIG`, `LOCAL_DEV_REPOS`, `ACTIVE_REPOS`, `WORKTREE_BASE`, etc. | main.py, all agents, all tools, pipeline modules |
| `src/core/baseConfig.py` | Runtime: `get_stage_llm_client()`, `get_stage_llm_alias()`, `CachedLLMClient`, `Settings` singleton | AbstractAgent._get_llm(), all migrated agents |

### Specific Risks

1. **`config.py` is imported by everything** — any change to its API breaks the world
2. **`baseConfig.py` provides LLM resolution** — touching this affects all agent LLM calls
3. **Import cycles** — if `baseConfig.py` imports from `config.py` AND `config.py` imports from `baseConfig.py`, circular import
4. **DB-backed config cache** — `baseConfig.py` uses `ConfigCache` with 30s TTL; merging must preserve this behavior

### Consolidation Path (When Ready)

1. Keep `config.py` as the authoritative source for all constants
2. Make `baseConfig.py` import constants FROM `config.py` (not duplicate them)
3. Move `get_stage_llm_client()` and `get_stage_llm_alias()` into `config.py` or a new `src/core/llm_resolver.py`
4. Deprecate `baseConfig.py` Settings class (merge into `config.py`)

### Decision Criteria

Implement this when:
- [ ] A new config value is needed and it's unclear which file to put it in
- [ ] Import cycles become a problem
- [ ] The Settings singleton in baseConfig.py diverges from config.py values

---

## TD-006: Language-Aware System Prompts for Code Agents

**Priority:** Medium (pipeline only works for Java/SAP CAP projects currently)  
**Effort:** ~1 day  
**Blocked by:** Nothing — can be done incrementally  
**Affects:** `code_worker`, `test_agent`, `review_implementer`

### Current State

Three agents have **hardcoded Java/SAP CAP system prompts**:

| Agent | Hardcoded Assumption |
|-------|---------------------|
| `CodeWorkerAgent` | "You are an expert Java developer specialising in SAP CAP..." + Java-specific rules (import order, AssertJ, checkstyle) |
| `TestRunnerAgent` | "You are a Java test engineer for SAP CAP services" + JUnit 5 rules, Mockito, CdsData.create() |
| `ReviewImplementerAgent` | System prompt assumes Java files, uses checkstyle correction |

If the pipeline is used on a **JavaScript/Node.js**, **Python**, **Go**, or any non-Java project,
the LLM will still receive Java-specific instructions, leading to:
- Wrong coding conventions applied
- Irrelevant test framework references (JUnit instead of Jest/Mocha/pytest)
- Checkstyle runs that always pass (no Java files) or fail to find violations
- Confusing LLM output mixing Java patterns into non-Java code

### Implementation Plan: Option A + B Hybrid

**Approach:** Detect language from file extensions in the task, select appropriate base
system prompt, and always append user-provided project guidelines.

**Step 1 — Create language-specific prompt templates:**

```python
# src/agents/prompts/code_worker_prompts.py

_SYSTEM_JAVA = """You are an expert Java developer specialising in SAP CAP...
[existing Java rules]"""

_SYSTEM_JAVASCRIPT = """You are an expert JavaScript/TypeScript developer for Node.js services.
You write clean, production-ready code following these rules:
- Use ES modules (import/export) unless the project uses CommonJS
- Prefer async/await over callbacks
- Use const by default, let when reassignment needed
- Structured logging (no console.log in production code)
- Follow project's existing code style (prettier/eslint config)

When asked to implement a task, emit your response using this EXACT delimiter format:
===FILE: relative/path/to/file.js===
..."""

_SYSTEM_PYTHON = """You are an expert Python developer.
You write clean, production-ready Python code following these rules:
- Type hints on all function signatures
- Docstrings on public functions (Google style)
- No bare except clauses
- Use pathlib for file operations
- Structured logging (no print statements)

When asked to implement a task, emit your response using this EXACT delimiter format:
===FILE: relative/path/to/file.py===
..."""

_SYSTEM_ABAP = """You are an expert SAP ABAP developer.
You write clean, production-ready ABAP code following these rules:
- Use ABAP OO (classes, interfaces) over procedural code where possible
- Naming conventions: CL_ for classes, IF_ for interfaces, ZCL_ for custom classes
- Use CDS views for data modeling, not SE11 dictionary views
- ABAP Unit for testing (cl_abap_unit_assert)
- No SELECT * — always specify field lists
- Use NEW, VALUE, CORRESPONDING operators (modern ABAP syntax)
- Structured exception handling (TRY/CATCH, CX_ exception classes)

When asked to implement a task, emit your response using this EXACT delimiter format:
===FILE: src/zcl_my_class.clas.abap===
..."""

_SYSTEM_GENERIC = """You are an expert software developer.
Analyze the file extensions and existing code to determine the language and framework.
Follow the project's existing conventions and style.

When asked to implement a task, emit your response using this EXACT delimiter format:
===FILE: relative/path/to/file===
..."""
```

**Step 2 — Add language detection utility:**

```python
# src/utils/language_detect.py
from pathlib import Path

def detect_project_language(files: list[str]) -> str:
    """Detect primary language from file extensions."""
    extensions = {Path(f).suffix.lower() for f in files if Path(f).suffix}
    
    if extensions & {'.abap', '.clas', '.fugr', '.prog', '.intf'}:
        return "abap"
    elif extensions & {'.java'}:
        return "java"
    elif extensions & {'.js', '.ts', '.mjs', '.cjs', '.jsx', '.tsx'}:
        return "javascript"
    elif extensions & {'.py', '.pyi'}:
        return "python"
    elif extensions & {'.go'}:
        return "go"
    elif extensions & {'.rs'}:
        return "rust"
    elif extensions & {'.cds'}:
        # CDS files often accompany Java CAP projects
        return "java"
    else:
        return "generic"
```

**Step 3 — Update agents to use dynamic prompts:**

```python
# In CodeWorkerAgent.execute():
from src.utils.language_detect import detect_project_language
from src.agents.prompts.code_worker_prompts import (
    _SYSTEM_JAVA, _SYSTEM_JAVASCRIPT, _SYSTEM_PYTHON, _SYSTEM_GENERIC
)

all_files = files_to_modify + files_to_create
language = detect_project_language(all_files)
system_prompt = {
    "java": _SYSTEM_JAVA,
    "javascript": _SYSTEM_JAVASCRIPT,
    "python": _SYSTEM_PYTHON,
    "abap": _SYSTEM_ABAP,
}.get(language, _SYSTEM_GENERIC)

# Always append project guidelines (Option B)
if state.get("guidelines"):
    system_prompt += f"\n\nProject-specific guidelines (MUST follow):\n{state['guidelines']}"
```

**Step 4 — Conditional checkstyle/linting:**

```python
# Only run checkstyle for Java projects
if language == "java":
    for cs_attempt in range(_INNER_CHECKSTYLE_MAX):
        cs_result = run_checkstyle(worktree_path)
        ...
elif language == "javascript":
    # Could run eslint instead (future enhancement)
    pass
```

**Step 5 — Update TestRunnerAgent similarly:**

```python
# Detect language → select test framework prompt
if language == "java":
    system_prompt = _SYSTEM_TEST_JAVA  # JUnit 5 + AssertJ + Mockito
elif language == "javascript":
    system_prompt = _SYSTEM_TEST_JS    # Jest/Vitest + describe/it
elif language == "python":
    system_prompt = _SYSTEM_TEST_PY    # pytest + fixtures
elif language == "abap":
    system_prompt = _SYSTEM_TEST_ABAP  # ABAP Unit + cl_abap_unit_assert
```

### Benefits When Implemented

| Benefit | Value |
|---------|-------|
| Pipeline works for any language | Not limited to Java/SAP CAP |
| Correct test framework used | Jest for JS, pytest for Python, JUnit for Java, ABAP Unit for ABAP |
| Appropriate linting | checkstyle for Java, eslint for JS, ruff for Python, ATC for ABAP |
| Guidelines still override | User can always add project-specific rules |
| Zero config for common languages | Auto-detection from file extensions |

### Decision Criteria

Implement this when:
- [x] Pipeline is used on a non-Java project (already relevant — user identified the gap)
- [ ] A new language-specific project is onboarded
- [ ] The guidelines field becomes insufficient for language-specific rules

---

## TD-007: Feasibility Scanner — Project Language/Stack Detection & Propagation

**Priority:** Medium (enables TD-006 to work reliably; currently language is guessed per-file)  
**Effort:** ~0.5 day  
**Blocked by:** Nothing  
**Depends on:** TD-006 (language-aware prompts consume this data)  
**Affects:** `feasibility_scanner` → `task_planner` → `code_worker`, `test_agent`, `review_implementer`

### Current State

The `FeasibilityScannerAgent` already scans repos during its parallel I/O phase:
- Lists Java packages (`list_java_packages()`)
- Greps for key terms
- Checks H2 schema
- Gathers MCP context

But it does **not** detect or report the project's language/stack. Downstream agents
(code_worker, test_agent, review_implementer) have no authoritative way to know what
language a repo uses — they must guess from file extensions in their task assignment.

### Problem

Without stack detection at the feasibility stage:
- TD-006's file-extension detection is fragile (what if the task only touches `.xml` config files in a Java project?)
- Multi-language repos (e.g., Java backend + JavaScript UI) get a single language guess
- The task_planner can't include language-specific instructions in its plan
- Test agent doesn't know whether to generate JUnit, Jest, pytest, or ABAP Unit tests

### Implementation Plan

**Step 1 — Add `detect_repo_stack()` utility:**

```python
# src/utils/language_detect.py (extend existing planned file)
from pathlib import Path

def detect_repo_stack(repo_path: Path) -> dict:
    """
    Analyze a repository to determine its technology stack.
    Returns: {
        "primary_language": "java" | "javascript" | "python" | "abap" | "generic",
        "languages": ["java", "cds"],
        "build_tool": "maven" | "gradle" | "npm" | "pip" | "abapgit" | None,
        "test_framework": "junit5" | "jest" | "pytest" | "abap_unit" | None,
        "linter": "checkstyle" | "eslint" | "ruff" | "atc" | None,
        "frameworks": ["sap-cap", "spring-boot", "express", "fastapi", ...]
    }
    """
    stack = {"languages": [], "frameworks": []}
    
    # Check for build tool markers
    if (repo_path / "srv" / "pom.xml").exists() or (repo_path / "pom.xml").exists():
        stack["build_tool"] = "maven"
        stack["languages"].append("java")
        stack["test_framework"] = "junit5"
        stack["linter"] = "checkstyle"
    elif (repo_path / "build.gradle").exists():
        stack["build_tool"] = "gradle"
        stack["languages"].append("java")
    
    if (repo_path / "package.json").exists():
        stack["build_tool"] = stack.get("build_tool") or "npm"
        stack["languages"].append("javascript")
        # Check for test framework in package.json
        pkg = _read_package_json(repo_path)
        if "jest" in pkg.get("devDependencies", {}):
            stack["test_framework"] = "jest"
        elif "vitest" in pkg.get("devDependencies", {}):
            stack["test_framework"] = "vitest"
        if "@sap/cds" in pkg.get("dependencies", {}):
            stack["frameworks"].append("sap-cap")
            stack["languages"].append("cds")
    
    if (repo_path / "requirements.txt").exists() or (repo_path / "pyproject.toml").exists():
        stack["build_tool"] = stack.get("build_tool") or "pip"
        stack["languages"].append("python")
        stack["test_framework"] = stack.get("test_framework") or "pytest"
        stack["linter"] = stack.get("linter") or "ruff"
    
    if any(repo_path.rglob("*.abap")) or (repo_path / ".abapgit.xml").exists():
        stack["build_tool"] = "abapgit"
        stack["languages"].append("abap")
        stack["test_framework"] = "abap_unit"
        stack["linter"] = "atc"
    
    # Determine primary language (most files or build tool indicator)
    stack["primary_language"] = stack["languages"][0] if stack["languages"] else "generic"
    
    return stack
```

**Step 2 — Call from FeasibilityScannerAgent during repo scan:**

```python
# In _scan_repos() parallel I/O function:
def _scan_repos():
    info = {}
    for repo_name, repo_path in LOCAL_DEV_REPOS.items():
        if repo_name not in ACTIVE_REPOS:
            continue
        if repo_path.exists():
            info[repo_name] = {
                "packages": list_java_packages(repo_path)[:30],
                "stack": detect_repo_stack(repo_path),  # NEW
            }
    return info
```

**Step 3 — Include in feasibility report output:**

```python
# Add to the return dict:
return {
    "feasibility_report": report,
    "repo_stacks": {repo: info.get("stack", {}) for repo, info in repo_info.items()},  # NEW
    "log_events": log,
    ...
}
```

**Step 4 — Add `repo_stacks` to PipelineState TypedDict:**

```python
# pipeline/state.py
class PipelineState(TypedDict):
    ...
    repo_stacks: dict  # {repo_name: {primary_language, languages, build_tool, ...}}
```

**Step 5 — Downstream agents consume `state["repo_stacks"]`:**

```python
# In CodeWorkerAgent.execute():
repo_stack = state.get("repo_stacks", {}).get(repo, {})
language = repo_stack.get("primary_language", "generic")
# Falls back to file-extension detection if repo_stacks not available
if language == "generic":
    language = detect_project_language(files_to_modify + files_to_create)
```

**Step 6 — TaskPlannerAgent includes stack info in instructions:**

```python
# In TaskPlannerAgent prompt:
prompt += f"\nRepo technology stacks:\n{json.dumps(state.get('repo_stacks', {}), indent=2)}"
```

### Data Flow

```
feasibility_scanner
    ├── scans repos → detect_repo_stack() per repo
    ├── returns repo_stacks in state
    ▼
task_planner
    ├── includes stack info in LLM prompt for better planning
    ├── passes repo_stacks through state
    ▼
code_worker / test_agent / review_implementer
    ├── reads state["repo_stacks"][repo]["primary_language"]
    ├── selects appropriate system prompt (TD-006)
    └── selects appropriate linter/test framework
```

### Benefits

| Benefit | Value |
|---------|-------|
| Authoritative stack detection | Based on actual repo contents, not file-extension guessing |
| Multi-language awareness | Repos with Java + CDS + JS correctly identified |
| Better planning | Task planner knows which test framework to reference |
| Correct linting | checkstyle for Java, eslint for JS, ATC for ABAP |
| Single detection point | Scan once in feasibility, use everywhere downstream |
| Graceful fallback | If repo_stacks missing, TD-006 file-extension detection still works |

### Related: Generalize `get_h2_schema_summary()` → `get_schema_summary()`

Currently `get_h2_schema_summary()` in `build_tools` is hardcoded for H2 (local SAP CAP dev).
When TD-007 is implemented, this should become a generic `get_schema_summary(repo_stack)` that:
- For CDS-based projects: reads `.cds` entity definitions directly (no DB needed)
- For H2 (Java CAP local dev): current behavior (read H2 file or CDS SQL)
- For SQLite: `sqlite3 <db> .schema`
- For HANA: reads from CDS definitions (can't connect locally)
- For PostgreSQL/MySQL: reads from migration files or schema dumps

The `repo_stack` from TD-007 tells us which DB type to expect.

### Decision Criteria

Implement this when:
- [ ] TD-006 (language-aware prompts) is being implemented
- [ ] Pipeline is used on multi-language or non-Java repos
- [ ] Task planner generates incorrect instructions due to wrong language assumption

---

## TD-010: Retry/Restart Failed Stage Button

**Priority:** Medium (currently a failed pipeline must restart from scratch)  
**Effort:** ~1 day  
**Blocked by:** Nothing  
**Affects:** UI + `main.py` pipeline runner

### Problem

When a pipeline fails at a specific stage (e.g., `code_worker` fails due to LLM timeout,
`test_agent` fails because Maven is not running, `overseer` gives a low score), the user
has only two options:
1. Start a completely new pipeline from scratch (re-parse, re-plan, re-approve)
2. Manually fix the issue and hope the next run succeeds

There is no way to **retry just the failed stage** or **resume from the last successful checkpoint**.
This wastes significant time on long pipelines (30+ minutes) where early stages (parsing,
planning, approval) already completed successfully.

### Current Behavior

```
Pipeline fails at code_worker (e.g., LLM timeout after 300s)
  → status = "error"
  → session saved to history
  → user must click "+ New Task" and start over
  → re-fetches Jira ticket, re-parses, re-approves, re-scans feasibility...
```

### Desired Behavior

```
Pipeline fails at code_worker
  → status = "error"
  → UI shows "⟳ Retry Failed Stage" button next to the failed stage in the stage bar
  → Click → resumes graph execution from the failed node with existing state
  → Skips all previously-completed stages
```

### Implementation Plan

**Step 1 — Backend: Add retry endpoint**

```python
# POST /pipeline/{pid}/retry
@app.post("/pipeline/{pid}/retry")
async def retry_failed_stage(pid: str):
    """Resume a failed pipeline from its last checkpoint."""
    p = pipelines.get(pid)
    if not p:
        raise HTTPException(404, "Pipeline not found")
    if p["state"]["status"] != "error":
        raise HTTPException(400, "Pipeline is not in error state")
    
    # Reset status to running
    p["state"]["status"] = "running"
    
    # Resume graph from checkpoint (MemorySaver has the last state)
    config = {"configurable": {"thread_id": pid}}
    asyncio.create_task(_resume_pipeline(pid, config))
    
    return {"retrying": True, "pipeline_id": pid}
```

**Step 2 — LangGraph checkpoint resume**

LangGraph's `MemorySaver` checkpointer already stores state at each node transition.
To resume from the last successful node:

```python
async def _resume_pipeline(pid, config):
    """Resume graph execution from the last checkpoint."""
    try:
        # graph.invoke(None, config) resumes from where it left off
        result = await asyncio.to_thread(_graph.invoke, None, config)
        pipelines[pid]["state"].update(result)
        pipelines[pid]["state"]["status"] = "done"
    except Exception as e:
        pipelines[pid]["state"]["status"] = "error"
        pipelines[pid]["state"]["log_events"].append(f"[{_now()}] RETRY FAILED: {e}")
```

**Step 3 — UI: Add retry button**

In the stage bar, when `status === 'error'`:
- Show a "⟳ Retry" button next to the last active (failed) stage
- On click: `POST /pipeline/{pid}/retry` → re-subscribe to SSE

```javascript
// In renderPanel(), when tab.status === 'error':
const retryBtn = `<button class="btn-retry" onclick="retryPipeline('${tab.id}')">
  ⟳ Retry Failed Stage
</button>`;
```

**Step 4 — Alternative: Restart from specific stage**

More advanced — allow user to pick which stage to restart from:
```
POST /pipeline/{pid}/restart-from?stage=code_worker
```
This would reset all state fields produced by `code_worker` and later stages,
then re-invoke the graph from that node.

### Challenges

1. **MemorySaver is in-memory** — if server restarts, checkpoints are lost. Need persistent
   checkpointer (Redis/PostgreSQL) for true crash recovery (see TD-001).
2. **State pollution** — a failed `code_worker` may have partially written files to the
   worktree. Retry needs to either clean up or handle partial state.
3. **Idempotency** — some agents have side effects (git worktree creation, file writes).
   Retrying must not create duplicate worktrees or double-write files.
4. **Parallel workers** — if one of N parallel `code_worker` instances failed, retrying
   should only re-run the failed one, not all N.

### UI Placement Options

| Option | Where | UX |
|--------|-------|-----|
| Stage bar button | Next to the failed stage indicator | Most intuitive — click the failed stage to retry |
| Pipeline header | Next to the Stop button area | Always visible, clear action |
| Log footer | Below the error log line | Contextual — appears right where the error is shown |

**Recommended:** Pipeline header (next to Stop button area) — always visible, no confusion.

### Decision Criteria

Implement this when:
- [ ] Pipeline runs regularly take 10+ minutes and failures at late stages are common
- [ ] TD-001 (persistent checkpointer) is implemented (enables true crash recovery)
- [ ] Users report frustration with restarting from scratch after transient failures

---

*Last updated: 2026-08-06 02:52 IST*
