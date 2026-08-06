# Re-Architecture Wire-Up — Phase Work Plan

> **Branch:** `modularVanillaUI`  
> **Last updated:** 2026-08-06 00:30 IST  
> **Base commit:** `c9fb206` (last pre-Svelte backend modularization)

This document is a self-contained continuation prompt. It contains all context
needed to resume the wire-up and completion work from any point.

---

## Context & Current State

The `hybrid-agent-pipeline` project has significant new infrastructure under `src/`
(agents, core, tools, db, cache, server) that was built during a re-architecture.
The goal is to **wire this infrastructure into the running application** — not build
more parallel code.

### Key Files:
- `main.py` — 1971-line FastAPI app (41 endpoints, pipeline runner, session persistence)
- `graph.yaml` — LangGraph node/edge definitions
- `pipeline/agents/` — 15 agent files (7 are now thin shims, 8 are full implementations)
- `src/agents/` — 7 migrated agents using `AbstractAgent` pattern
- `src/core/graph_loader.py` — New graph builder with AgentRegistry resolution
- `src/cache/semantic_cache.py` — FAISS-based LLM response cache (now with scope param)
- `src/server/routes/` — 7 route modules (parallel to main.py, not yet connected)
- `config.py` — Runtime config (authoritative)
- `src/core/baseConfig.py` — Alternative config (coexists, not yet consolidated)

### Decisions Made:
- **Sync execution (Option B):** All agents are plain `def execute()`. No async.
  `main.py` uses `asyncio.to_thread(_graph.invoke, ...)` to keep event loop unblocked.
- **Cache scoping (wide):** `pipeline_id:repo:task_hash` prepended to prompt before embedding.
  Prevents cross-task and intra-pipeline rework collisions.
- **Vanilla JS UI:** Svelte migration abandoned. `ui/app.js` + `ui/index.html` only.

---

## Completed Phases

### Phase 0 — Fully Sync Execution ✅ (`d5a50c7`)

**What was done:**
- Removed `async` from `AbstractAgent.execute()` — now plain `def`
- Deleted `execute_sync()` wrapper (ThreadPoolExecutor + asyncio.run)
- `src/core/graph_loader.py` registers `agent.execute` directly (not `execute_sync`)
- All 7 migrated agents updated: `async def execute` → `def execute`
- `main.py` unchanged (keeps `asyncio.to_thread(_graph.invoke, ...)`)

**Files changed:** `src/agents/baseAgent.py`, `src/core/graph_loader.py`, + 7 agent files

### Phase 1 — Semantic Cache Scoping ✅ (`f22af00`)

**What was done:**
- Added `scope: str = ""` parameter to `lookup()` and `store()` in `src/cache/semantic_cache.py`
- Scope is prepended as `[SCOPE:{scope}]\n{prompt}` before embedding
- Added 3 tests in `tests/test_cache.py`:
  - `test_same_prompt_different_scope_no_cross_hit` (core safety)
  - `test_same_prompt_same_scope_hits` (happy path)
  - `test_same_repo_different_task_no_cross_hit` (rework iteration safety)

**Scope format:** `"{pipeline_id}:{repo_name}:{sha256(task_description)[:12]}"`

**NOT done yet:** Agents don't pass `scope` yet — they will when migrated in Phase 5.

### Phase 2 — Doc Reconciliation ✅ (`ed73ee9`)

**What was done:**
- TD-003: Fixed count from "8/14 migrated" → "7/15 migrated, 8 remaining"
- TD-003: Added `code_reviewer.py` and `review_implementer.py` to remaining list
- TD-003: Updated migration pattern to reflect Phase 0 sync decision
- TD-005: Rewritten — documents all 7 route modules + lists 8 missing endpoints

### Phase 3.1 — Wire AgentRegistry ✅ (`0e1fce3`)

**What was done:**
- `main.py` changed: `from pipeline.graph_loader import build_graph` → `from src.core.graph_loader import build_graph`
- Added `import src.agents` to trigger `@register_agent` decorators
- `src/agents/__init__.py` now imports all 7 migrated agent classes
- Graph resolution: AgentRegistry first → fallback to pipeline/agents/ dotpath

### Phase 3.5 — Agent Shims ✅ (`ca5f5e5`)

**What was done:**
- Converted 7 `pipeline/agents/` files from full implementations (836 lines total) to thin 7-line shims
- Each shim: imports from `src/agents/<category>/`, instantiates agent, exposes `run()` function
- Eliminates duplicate implementations — single source of truth in `src/agents/`

---

## Deferred Work (Phase 3.2-3.4)

### Phase 3.2 — Add 8 Missing Endpoints to Route Modules (DEFERRED)

**Why deferred:** `main.py` already has all 41 endpoints working. The route modules in
`src/server/routes/` are parallel infrastructure that isn't connected to the running app.
Adding the 8 missing endpoints is only needed if/when we do Phase 3.3 (thin main.py).

**Missing endpoints (from TECH-DEBT.md TD-005):**

| Endpoint | Target route module |
|----------|-------------------|
| `POST /pipeline/{pid}/snapshot` | `src/server/routes/pipeline.py` |
| `POST /pipeline/{pid}/update-ac` | `src/server/routes/pipeline.py` |
| `GET /mcp-servers/{name}/auth-url` | `src/server/routes/mcp.py` |
| `GET /mcp-oauth-callback` | `src/server/routes/mcp.py` |
| `GET /guidelines` | `src/server/routes/config.py` |
| `POST /guidelines/upload` | `src/server/routes/config.py` |
| `DELETE /guidelines/{filename}` | `src/server/routes/config.py` |
| `GET /guidelines/{filename}` | `src/server/routes/config.py` |

### Phase 3.3 — Switch main.py to Thin Entrypoint (DEFERRED)

**Why deferred:** High-risk change that replaces 1971 lines with a `create_app()` call.
Requires Phase 3.2 complete first. The current main.py works correctly with AgentRegistry
wired in. No runtime benefit to this change until we need to add middleware or test routes
in isolation.

**When to do:** When main.py becomes difficult to navigate, or when route-level middleware
(rate limiting, auth) is needed.

### Phase 3.4 — Config Consolidation (DEFERRED)

**Why deferred:** Both `config.py` and `src/core/baseConfig.py` coexist without conflict.
`config.py` is authoritative (imported by main.py and all agents). `baseConfig.py` provides
`get_stage_llm_client()` and `get_stage_llm_alias()` used by `AbstractAgent._get_llm()`.

**Decision when ready:** Keep `config.py` authoritative. Make `baseConfig.py` import from
`config.py` rather than duplicating logic. Or merge them.

---

## Remaining Phases

### Phase 4 — Regression Baseline

**Goal:** Prove the Phase 3.1 cutover didn't change agent behavior.

**Steps:**
1. Start server with current code
2. Run one full pipeline (text mode, simple task)
3. Capture log output as baseline
4. Compare against pre-Phase-3.1 output (checkout `ed73ee9`, run same scenario)
5. Document any divergences in `tests/REGRESSION-BASELINE.md`

**Blocker:** Requires AI models running (LiteLLM + Ollama/MLX)

### Phase 5 — Migrate 8 Remaining Agents

**Order (simplest → most complex):**

| # | Agent | Category | Complexity | Notes |
|---|-------|----------|-----------|-------|
| 1 | `code_reviewer.py` | `audit/` | Medium | LLM + structured review comments |
| 2 | `review_implementer.py` | `execution/` | Medium | LLM + applies review fixes |
| 3 | `jira_parser.py` | `ingestion/` | Medium | LLM + Jira fetch + questions |
| 4 | `plain_text_input.py` | `ingestion/` | Medium | LLM + @-ref expansion + questions |
| 5 | `test_agent.py` | `execution/` | Medium | LLM + cds build + Maven test |
| 6 | `feasibility_scanner.py` | `planning/` | High | Parallel I/O + LLM + MCP + web |
| 7 | `task_planner.py` | `planning/` | High | LLM + worktree + Send routing |
| 8 | `code_worker.py` | `execution/` | Very High | Parallel sub-agents + checkstyle loop |

**Per-agent process:**
1. Create `src/agents/<category>/<name>.py` with `@register_agent` + `def execute()`
2. Move logic from `pipeline/agents/<name>.py` into the new class
3. Pass `scope` parameter to cache calls (Phase 1 fix)
4. Convert `pipeline/agents/<name>.py` to thin shim
5. Add agent import to `src/agents/__init__.py`
6. Start server, run pipeline through that agent, verify output
7. Commit. Report.

**Migration pattern:**
```python
from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent

@register_agent("agent_name")
class AgentNameAgent(AbstractAgent):
    name = "agent_name"
    stage = "planner"  # or "worker", "reviewer", etc.
    required_tools = ["filesystem_tools", "build_tools"]

    def execute(self, state: dict) -> dict:
        log = [self._log("starting...")]
        # ... existing logic from pipeline/agents/<name>.py ...
        return {"log_events": log, ...}
```

### Phase 6 — Tool Migration

**Goal:** Migrate 7 tools from `tools/` to `AbstractTool` subclasses in `src/tools/`.

**Tools:** `build_tools.py`, `context_tools.py`, `filesystem_tools.py`, `git_tools.py`,
`jira_mcp.py`, `mcp_tools.py`, `web_tools.py`

**Pattern:** Subclass `AbstractTool`, add structured error handling + retry support.
Lowest priority — tools work fine as standalone functions.

---

## Ground Rules (from architecture review)

1. One commit per phase. Descriptive messages.
2. Stop and report after every phase for review.
3. No new modules/features/abstractions until existing src/ is wired in or deleted.
4. "Migrated" means running, not written. Verify by actually exercising the code.
5. Keep `base<Function>.py` naming convention.
6. Update TECH-DEBT.md and DESIGN-RE-ARCHITECTURE.md as you go.

## Definition of Done (overall)

- `main.py` is a thin entrypoint (or at minimum, uses AgentRegistry for all agents) ✅ partial
- `pipeline/agents/*.py` are shims, not duplicates ✅ for 7 agents
- Every route and every agent has been run and verified post-cutover
- Semantic cache scoping is fixed and tested before any agent uses it ✅
- TECH-DEBT.md and DESIGN-RE-ARCHITECTURE.md accurately reflect end state ✅
- Phase 4 baseline diff is clean, or every divergence is explained

---

*Last updated: 2026-08-06 00:30 IST*