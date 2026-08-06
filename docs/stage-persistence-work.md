# Stage I/O Persistence, Richer Plans & Conversational Gates

> **Status:** ✅ Complete — All 4 phases implemented  
> **Created:** 2026-08-06  
> **Last Updated:** 2026-08-07  
> **Branch:** `modularVanillaUI`  
> **Phase 0 Commit:** `7fc460f` — Codebase consolidation (55 files, -846 lines)  
> **Phase 1 Commit:** `744bfdb` — Schema & Persistence Core  
> **Phase 2 Commit:** `e5f1e01` — LLM Engine & API Gateways  
> **Phase 3 Commit:** `8cdf3cb` — Tests & Verification (21 new tests)

---

## Selected Architectural Decisions

| # | Feature | Selected Option | Rationale |
|---|---------|----------------|-----------|
| 1 | Stage I/O Persistence | **Option A — Per-stage snapshot files** | Isolated reads/writes, no lock contention, easy single-stage inspection |
| 2 | Richer Plan Content | **Option C — Hybrid single-pass with fallback** | Works with capable LLMs, degrades gracefully for local models |
| 3 | Conversational Gates | **Option C — Stateless backend + client-side history** | Simple server, rich UI, no graph state pollution |
| 4 | Checkpointer | **AsyncSqliteSaver (immediate)** | Survives restarts, enables future time-travel |
| 5 | Stage Re-run | **DEFERRED** | Requires workspace snapshotting foundations first |

---

## Execution Phases

### Phase 0: Codebase Consolidation & Refactoring (PREREQUISITE)

**Goal:** Eliminate root-level `pipeline/` and `tools/` directories. All code lives under `src/`.

#### Current Duplication Audit

**`pipeline/` directory (to be deleted):**

| File | Content Type | Action |
|------|-------------|--------|
| `pipeline/__init__.py` | Empty | Delete |
| `pipeline/state.py` | Duplicate of `src/core/state.py` (older, missing `pending_writes`) | Delete |
| `pipeline/debug_logger.py` | **Real logic**: `dbg()`, `generate_title()`, `parse_llm_json()`, `extract_tokens()`, `token_update*()`, `get_stage_llm_*()` | Verify all migrated to `src/utils/`, then delete |
| `pipeline/graph_loader.py` | Old version (real one is `src/core/graph_loader.py`) | Delete |
| `pipeline/agents/task_planner.py` | **Real routing logic**: `route_task_planner_context()`, `start_workers_passthrough()`, `route_to_workers()`, `route_to_test_agents()`, `route_task_planner()` | Move routing functions into `src/agents/planning/task_planner.py` |
| `pipeline/agents/*.py` (12 other files) | Pure shims re-exporting from `src/agents/` | Delete |

**`tools/` directory (to be deleted):**

| File | Content Type | Action |
|------|-------------|--------|
| `tools/__init__.py` | Empty | Delete |
| `tools/build_tools.py` | Shim → `src/tools/build_tools.py` | Delete |
| `tools/context_tools.py` | Shim → `src/tools/context_tools.py` | Delete |
| `tools/filesystem_tools.py` | Shim → `src/tools/filesystem_tools.py` | Delete |
| `tools/git_tools.py` | Shim → `src/tools/git_tools.py` | Delete |
| `tools/jira_mcp.py` | Shim → `src/tools/jira_mcp.py` | Delete |
| `tools/mcp_tools.py` | Shim → `src/tools/mcp_tools.py` | Delete |
| `tools/web_tools.py` | Shim → `src/tools/web_tools.py` | Delete |

#### Import References to Fix

**`from tools.*` — 65 occurrences across:**
- `src/agents/planning/task_planner.py` (4 imports)
- `src/agents/planning/feasibility_scanner.py` (5 imports)
- `src/agents/execution/code_worker.py` (4 imports)
- `src/agents/execution/checkstyle_checker.py` (1 import)
- `src/agents/execution/review_implementer.py` (2 imports)
- `src/agents/execution/test_agent.py` (2 imports)
- `src/agents/ingestion/jira_parser.py` (1 import)
- `src/agents/ingestion/plain_text_input.py` (2 imports)
- `src/agents/audit/code_reviewer.py` (1 import)
- `src/agents/audit/final_gate.py` (4 imports)
- `src/agents/audit/overseer.py` (1 import)
- `src/tools/jira_mcp.py` (1 import)
- `src/server/pipeline_runner.py` (3 imports)
- `src/server/routes/sessions.py` (2 imports)
- `src/server/routes/config.py` (3 imports)
- `src/server/routes/jira.py` (3 imports)
- `src/server/routes/mcp.py` (3 imports)
- `src/server/routes/system.py` (1 import)
- `main.py` (~15 imports)

**All become:** `from src.tools.*`

**`from pipeline.*` — 5 occurrences:**
- `main.py`: `from pipeline.state import PipelineState` → `from src.core.state import PipelineState`
- `pipeline/agents/task_planner.py`: `from pipeline.state import PipelineState` → moved into `src/`
- `src/tools/mcp_tools.py`: `from pipeline.debug_logger import dbg` → `from src.utils.logger import dbg`
- `src/agents/ingestion/plain_text_input.py`: `from pipeline.debug_logger import generate_title` → `from src.utils.formatting import generate_title`

**`graph.yaml` dotpaths — all 19 nodes + 13 routers:**
- `pipeline.agents.<name>.run` → `src.agents.<category>.<name>.run`
- `pipeline.agents.<name>.decide*` → `src.agents.<category>.<name>.decide*`
- `pipeline.agents.task_planner.route_*` → `src.agents.planning.task_planner.route_*`

#### Phase 0 Steps

| Step | What | Files Affected |
|------|------|---------------|
| 0.1 | Move routing functions (`route_task_planner_context`, `start_workers_passthrough`, `route_to_workers`, `route_to_test_agents`) from `pipeline/agents/task_planner.py` → append to `src/agents/planning/task_planner.py` | `src/agents/planning/task_planner.py` |
| 0.2 | Verify `generate_title()` exists in `src/utils/formatting.py`. If not, migrate from `pipeline/debug_logger.py` | `src/utils/formatting.py` |
| 0.3 | Update `graph.yaml` — change all `pipeline.agents.*` dotpaths to `src.agents.*` paths | `graph.yaml` |
| 0.4 | Global replace: `from tools.` → `from src.tools.` in all `src/` and `main.py` files | ~20 files |
| 0.5 | Replace remaining `from pipeline.*` imports with `from src.*` equivalents | 3-4 files |
| 0.6 | Replace `MemorySaver` with `AsyncSqliteSaver` in `src/core/graph_loader.py` | `src/core/graph_loader.py`, `requirements.txt` |
| 0.7 | Delete `pipeline/` and `tools/` directories entirely | Directory deletion |
| 0.8 | Create `tests/test_import_sanity.py` — asserts no `import pipeline` or `from tools` in `src/` or `tests/` | New test file |
| 0.9 | Run full test suite — verify 100% pass | All tests |

#### Key Routing Functions Being Moved (reference)

```python
# These live in pipeline/agents/task_planner.py and must move to src/agents/planning/task_planner.py

def route_task_planner_context(state: PipelineState) -> str:
    """Routes task_planner output to planning_approval (review) or start_workers (workers)."""
    plan_approved = state.get("plan_approved", False)
    overseer_notes = state.get("overseer_notes", "")
    if plan_approved:
        return "workers"
    if overseer_notes:
        return "workers"
    return "review"

def start_workers_passthrough(state: PipelineState) -> dict:
    """Pass-through node: logs dispatch info, resets plan_approved."""
    # ... logs repos being dispatched ...
    return {"log_events": log, "plan_approved": False}

def route_to_workers(state: PipelineState) -> list[Send]:
    """Send API router — dispatches one code_worker per assigned repo."""
    return [Send("code_worker", {...}) for repo, task in state["worker_assignments"].items()]

def route_to_test_agents(state: PipelineState) -> list[Send]:
    """Send API router — dispatches one test_agent per assigned repo."""
    return [Send("test_agent", {...}) for repo, task in state["worker_assignments"].items()]
```

---

### Phase 1: Schema & Persistence Core

| Step | What | Files |
|------|------|-------|
| 1.1 | Add `PlanChange` and `EnrichedAssignment` Pydantic models | `src/core/state.py` |
| 1.2 | Implement `write_stage_snapshot()` and `read_stage_snapshots()` | `src/tools/context_tools.py` |
| 1.3 | Add `_instrumented_node()` wrapper in graph_loader that captures stage I/O | `src/core/graph_loader.py` |
| 1.4 | Add `GET /pipeline/{pid}/stages` and `GET /pipeline/{pid}/stages/{name}` endpoints | `src/server/routes/pipeline.py` |

#### Enriched Plan Pydantic Models

```python
# src/core/state.py — new models

class PlanChange(BaseModel):
    """Per-file change entry in the enriched plan."""
    file: str = ""
    action: str = "modify"  # "modify" | "create" | "delete"
    what: str = ""           # One-line description of the change
    why: str = ""            # Why this change is needed (ties to AC)
    risk: str = "low"        # "low" | "medium" | "high"
    depends_on: list[str] = Field(default_factory=list)
    approach: str = ""       # Step-by-step implementation approach (max 5 lines)

class EnrichedAssignment(BaseModel):
    """Per-repo assignment with enriched per-file changes."""
    why: str = ""
    changes: list[PlanChange] = Field(default_factory=list)
    test_strategy: str = ""
    test_files: list[str] = Field(default_factory=list)
    # Backward compat fields (used if LLM returns old format)
    files_to_modify: list[str] = Field(default_factory=list)
    files_to_create: list[str] = Field(default_factory=list)
    instructions: str = ""
    worktree_path: str = ""
```

#### Stage Snapshot File Format

```json
{
  "stage": "task_planner",
  "seq": 5,
  "iteration": 1,
  "timestamp": "2026-08-07T00:30:00Z",
  "duration_ms": 4200,
  "llm_alias": "planning-llm",
  "input_summary": {
    "subtask_count": 4,
    "feasible_count": 3,
    "repos": ["sourcing-event-service"]
  },
  "output": {
    "worker_assignments": {},
    "plan_reasoning": "...",
    "plan_questions": []
  },
  "token_usage": {"input": 2400, "output": 800}
}
```

File path: `~/.localagent/<pid>/stages/<seq>_<stage_name>[__<repo>][_iter<N>].json`

---

### Phase 2: LLM Engine & API Gateways

| Step | What | Files |
|------|------|-------|
| 2.1 | Update `_SYSTEM` prompt to request `<plan_json>...</plan_json>` enriched schema + implement `_parse_enriched_plan()` with fallback | `src/agents/planning/task_planner.py` |
| 2.2 | Update code_worker to consume per-file `changes[].approach` when available | `src/agents/execution/code_worker.py` |
| 2.3 | Add `POST /pipeline/{pid}/ask` endpoint (stateless Q&A) + `AskRequest` model | `src/server/routes/pipeline.py`, `src/server/models.py` |

#### Enriched Planning Prompt (key change)

The `_SYSTEM` prompt in task_planner will request output wrapped in `<plan_json>...</plan_json>` tags:

```
Respond with your plan wrapped in <plan_json> tags:
<plan_json>
{
  "reasoning": "...",
  "assignments": {
    "repo-name": {
      "why": "...",
      "changes": [
        {"file": "...", "action": "modify|create", "what": "...", "why": "...", "risk": "low|medium|high", "depends_on": [], "approach": "..."}
      ],
      "test_strategy": "...",
      "test_files": [...]
    }
  },
  "questions": [...]
}
</plan_json>
```

#### Fallback Parser Logic

```python
def _parse_enriched_plan(raw_content: str) -> dict:
    """Parse plan from LLM response with graceful fallback."""
    # 1. Try to extract <plan_json>...</plan_json>
    # 2. Parse JSON inside tags
    # 3. If "changes" array present → enriched format ✓
    # 4. If old format (files_to_modify + instructions) → auto-convert:
    #    - Each file in files_to_modify → PlanChange(file=f, action="modify", what=instructions[:100])
    #    - Each file in files_to_create → PlanChange(file=f, action="create", what=instructions[:100])
    # 5. If no tags found → try parse_llm_json() on raw content → apply same fallback
```

#### `/ask` Endpoint

```python
@router.post("/pipeline/{pid}/ask")
async def ask_about_plan(pid: str, req: AskRequest, pipelines: dict = Depends(get_pipelines)):
    """Stateless Q&A — user asks a question about the current plan/requirements."""
    # 1. Get current state from pipelines[pid]
    # 2. Build context based on req.gate (requirements_approval | plan_approval)
    # 3. One-shot LLM call with system prompt + context + question
    # 4. Return {"answer": "...", "tokens_used": N}
```

---

### Phase 3: Tests & Verification

| Step | What | Files |
|------|------|-------|
| 3.1 | Test AsyncSqliteSaver state survival across graph re-initialization | `tests/test_checkpointer.py` |
| 3.2 | Test `_parse_enriched_plan()`: valid tags, malformed JSON, plain text fallback, old format conversion | `tests/test_plan_parser.py` |
| 3.3 | Test `write_stage_snapshot()` / `read_stage_snapshots()`: file paths, ordering, parallel naming, iteration naming | `tests/test_stage_snapshots.py` |

---

## Explicit Exclusions

- **Feature 4 (Stage Re-run):** DEFERRED. No re-execution or workspace rollback logic.
- **UI changes:** No UI implementation in this pass (backend-only for P1-P3).
- **`main.py` full replacement:** `main.py` still exists as the primary entry point; only its imports change.

---

## Full File Change Matrix

| File | Phase | Change Description |
|------|-------|--------------------|
| `src/agents/planning/task_planner.py` | P0 + P2 | Add routing functions (P0), enriched prompt + parser (P2) |
| `src/utils/formatting.py` | P0 | Ensure `generate_title()` exists here |
| `graph.yaml` | P0 | All dotpaths: `pipeline.agents.*` → `src.agents.*` |
| `src/core/graph_loader.py` | P0 + P1 | AsyncSqliteSaver (P0), `_instrumented_node()` wrapper (P1) |
| `src/core/state.py` | P1 | Add `PlanChange`, `EnrichedAssignment` models |
| `src/tools/context_tools.py` | P1 | Add `write_stage_snapshot()`, `read_stage_snapshots()` |
| `src/server/routes/pipeline.py` | P1 + P2 | `/stages` endpoints (P1), `/ask` endpoint (P2) |
| `src/server/models.py` | P2 | Add `AskRequest` model |
| `src/agents/execution/code_worker.py` | P0 + P2 | Fix imports (P0), consume `changes[]` (P2) |
| `src/agents/planning/feasibility_scanner.py` | P0 | Fix `from tools.*` → `from src.tools.*` |
| `src/agents/execution/checkstyle_checker.py` | P0 | Fix imports |
| `src/agents/execution/review_implementer.py` | P0 | Fix imports |
| `src/agents/execution/test_agent.py` | P0 | Fix imports |
| `src/agents/ingestion/jira_parser.py` | P0 | Fix imports |
| `src/agents/ingestion/plain_text_input.py` | P0 | Fix imports |
| `src/agents/audit/code_reviewer.py` | P0 | Fix imports |
| `src/agents/audit/final_gate.py` | P0 | Fix imports |
| `src/agents/audit/overseer.py` | P0 | Fix imports |
| `src/tools/jira_mcp.py` | P0 | Fix imports |
| `src/tools/mcp_tools.py` | P0 | Fix imports |
| `src/server/pipeline_runner.py` | P0 | Fix imports |
| `src/server/routes/sessions.py` | P0 | Fix imports |
| `src/server/routes/config.py` | P0 | Fix imports |
| `src/server/routes/jira.py` | P0 | Fix imports |
| `src/server/routes/mcp.py` | P0 | Fix imports |
| `src/server/routes/system.py` | P0 | Fix imports |
| `main.py` | P0 | Fix ~15 `from tools.*` + 1 `from pipeline.*` imports |
| `requirements.txt` | P0 | Add `aiosqlite` |
| `tests/test_import_sanity.py` | P0 | New — asserts no `pipeline`/`tools` imports |
| `tests/test_structural.py` | P0 | Update expected dotpaths |
| `tests/test_checkpointer.py` | P3 | New — SqliteSaver persistence test |
| `tests/test_plan_parser.py` | P3 | New — enriched plan parser tests |
| `tests/test_stage_snapshots.py` | P3 | New — stage snapshot I/O tests |
| `pipeline/` (entire directory) | P0 | **DELETED** |
| `tools/` (entire directory) | P0 | **DELETED** |

---

## graph.yaml Dotpath Mapping (Phase 0.3)

| Current (`pipeline.agents.*`) | New (`src.agents.*`) |
|------|------|
| `pipeline.agents.input_router.run` | `src.agents.ingestion.input_router.run` |
| `pipeline.agents.input_router.decide` | `src.agents.ingestion.input_router.decide` |
| `pipeline.agents.jira_parser.run` | `src.agents.ingestion.jira_parser.run` |
| `pipeline.agents.plain_text_input.run` | `src.agents.ingestion.plain_text_input.run` |
| `pipeline.agents.requirements_approval.run` | `src.agents.planning.requirements_approval.run` |
| `pipeline.agents.requirements_approval.decide` | `src.agents.planning.requirements_approval.decide` |
| `pipeline.agents.feasibility_scanner.run` | `src.agents.planning.feasibility_scanner.run` |
| `pipeline.agents.task_planner.run` | `src.agents.planning.task_planner.run` |
| `pipeline.agents.task_planner.route_task_planner_context` | `src.agents.planning.task_planner.route_task_planner_context` |
| `pipeline.agents.task_planner.route_to_workers` | `src.agents.planning.task_planner.route_to_workers` |
| `pipeline.agents.task_planner.route_to_test_agents` | `src.agents.planning.task_planner.route_to_test_agents` |
| `pipeline.agents.task_planner.start_workers_passthrough` | `src.agents.planning.task_planner.start_workers_passthrough` |
| `pipeline.agents.planning_approval.run` | `src.agents.planning.planning_approval.run` |
| `pipeline.agents.planning_approval.decide` | `src.agents.planning.planning_approval.decide` |
| `pipeline.agents.code_worker.run` | `src.agents.execution.code_worker.run` |
| `pipeline.agents.file_handler.run` | `src.agents.execution.file_handler.run` |
| `pipeline.agents.file_handler.decide` | `src.agents.execution.file_handler.decide` |
| `pipeline.agents.checkstyle_checker.run` | `src.agents.execution.checkstyle_checker.run` |
| `pipeline.agents.checkstyle_checker.decide_after_tests` | `src.agents.execution.checkstyle_checker.decide_after_tests` |
| `pipeline.agents.checkstyle_checker.decide_after_review` | `src.agents.execution.checkstyle_checker.decide_after_review` |
| `pipeline.agents.test_agent.run` | `src.agents.execution.test_agent.run` |
| `pipeline.agents.overseer.run` | `src.agents.audit.overseer.run` |
| `pipeline.agents.overseer.decide` | `src.agents.audit.overseer.decide` |
| `pipeline.agents.coverage_checker.run` | `src.agents.audit.coverage_checker.run` |
| `pipeline.agents.coverage_checker.decide` | `src.agents.audit.coverage_checker.decide` |
| `pipeline.agents.code_reviewer.run` | `src.agents.audit.code_reviewer.run` |
| `pipeline.agents.review_implementer.run` | `src.agents.execution.review_implementer.run` |
| `pipeline.agents.final_gate.run` | `src.agents.audit.final_gate.run` |
| `pipeline.agents.final_gate.decide` | `src.agents.audit.final_gate.decide` |

---

## Context for Future Sessions

If this document is loaded into a new context window, here's what you need to know:

1. **Project:** `hybrid-agent-pipeline` — a LangGraph-based multi-agent pipeline for automated Java/CAP development
2. **Architecture:** `src/` is the sole source tree. Legacy `pipeline/` and `tools/` directories were eliminated in Phase 0.
3. **Key files:**
   - `src/core/graph_loader.py` — builds the LangGraph StateGraph from `graph.yaml`, uses `AsyncSqliteSaver`, wraps nodes with `_instrumented_node()` for stage I/O capture
   - `src/core/state.py` — TypedDict `PipelineState` + Pydantic models (`PlanChange`, `EnrichedAssignment`)
   - `src/agents/planning/task_planner.py` — generates enriched plans with `<plan_json>` tags, includes `_parse_enriched_plan()` with fallback, routing functions
   - `src/tools/context_tools.py` — `write_stage_snapshot()` / `read_stage_snapshots()` for per-stage JSON persistence
   - `src/server/routes/pipeline.py` — `/stages`, `/stages/{name}`, `/ask` endpoints
   - `graph.yaml` — declarative pipeline topology (all dotpaths use `src.agents.*`)
4. **Current state:** All 4 phases complete. Deferred items: code_worker `changes[]` consumption (backward-compat works), AsyncSqliteSaver persistence test (needs full env), Stage Re-run feature.
5. **Test command:** `python -m pytest tests/ --ignore=tests/test_jira_parser_feedback.py` (or `scripts/run_tests.sh` for full env with all deps)
