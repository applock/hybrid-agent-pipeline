# hybrid-agent-pipeline — Re-Architecture Design Document

> **Branch:** `modular`  
> **Date:** 2026-08-04  
> **Status:** In Progress  

This document describes the modular re-architecture of the hybrid-agent-pipeline,
addressing critical scalability, maintainability, and performance flaws in the original design.

---

## Table of Contents

1. [Problems Identified](#problems-identified)
2. [New Architecture Overview](#new-architecture-overview)
3. [Directory Structure](#directory-structure)
4. [Core Abstractions](#core-abstractions)
5. [Database Layer](#database-layer)
6. [Caching Architecture](#caching-architecture)
7. [Server Decomposition](#server-decomposition)
8. [Agent Migration](#agent-migration)
9. [Tool Migration](#tool-migration)
10. [Bug Fixes](#bug-fixes)
11. [Migration Guide](#migration-guide)

---

## Problems Identified

### Critical Architectural Flaws

| # | Flaw | Impact | Resolution |
|---|------|--------|------------|
| 1 | **God Object `main.py` (1971 lines)** — handles API routes, DB, sessions, config, HTML, pipeline orchestration all in one file | Any change risks breaking unrelated features; untestable | Split into `src/server/routes/`, `src/db/`, `src/server/models.py` |
| 2 | **No Base Abstractions** — agents are unrelated `run(state)` functions with no shared contract | No compile-time guarantees; duplicated boilerplate in every agent | `src/agents/baseAgent.py` with `AbstractAgent` ABC |
| 3 | **Untyped State** — `PipelineState` is TypedDict but used as `dict`; no validation | Silent runtime KeyError/NameError crashes | Pydantic v2 state models in `src/core/state.py` |
| 4 | **Config hits SQLite on every access** — `_cfg()` opens new connection per call, no pooling | Performance degradation; inconsistent freshness | Connection pool + TTL cache in `src/db/` and `src/cache/` |
| 5 | **No Dependency Injection** — agents directly import globals from `config` | Cannot test in isolation; cannot swap implementations | Registry pattern + constructor injection |
| 6 | **No Error Hierarchy** — bare `except Exception` everywhere | Silent failures; no structured error reporting | Custom exception tree in `src/core/exceptions.py` |
| 7 | **In-Memory Pipeline Registry** — global mutable dict, no locking | Single-process bottleneck; restart loses state | Documented for future Redis migration |
| 8 | **Synchronous subprocess in async context** — `subprocess.run()` blocks event loop | Freezes all SSE streams during Maven builds | `asyncio.to_thread()` wrappers |
| 9 | **Monolithic UI (2592-line app.js)** — no modules, global state | Fragile; any change risks breaking unrelated features | Flagged for future (out of backend scope) |
| 10 | **No Test Infrastructure** — zero automated tests | Every refactor is a gamble | `tests/` directory created with baseline |

### Known Bugs Fixed During Migration

| Bug | Location | Fix |
|-----|----------|-----|
| `llm` variable used in `_run_file_worker` but never passed as parameter | `code_worker.py:316` | Pass `llm` as explicit parameter |
| `pipeline_id` used but never assigned from state | `code_reviewer.py:56` | Add `pipeline_id = state["pipeline_id"]` |
| `get_stage_llm_alias`, `dbg`, `pipeline_id` never imported/assigned | `review_implementer.py:51-54` | Add proper imports and assignments |
| Dead/unreachable duplicate code block | `jira_mcp.py:140-170` | Remove dead code |
| `parse_llm_json()` duplicated in 5 files | Multiple agents | Consolidate to single import |
| `_now()` helper duplicated in every agent | All 14 agents | Consolidate to `src/utils/time_helpers.py` |

---

## New Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────┐
│                         main.py (thin entrypoint)                     │
│                    imports create_app() from src/server               │
└──────────────────────────────┬──────────────────────────────────────┘
                               │
              ┌────────────────┼────────────────┐
              ▼                ▼                ▼
┌──────────────────┐ ┌─────────────────┐ ┌──────────────────┐
│   src/server/    │ │   src/core/     │ │   src/cache/     │
│  FastAPI routes  │ │  Graph, State,  │ │  Semantic LLM    │
│  Models, SSE     │ │  Registry       │ │  Config TTL      │
└────────┬─────────┘ └────────┬────────┘ └────────┬─────────┘
         │                    │                    │
         ▼                    ▼                    ▼
┌──────────────────┐ ┌─────────────────┐ ┌──────────────────┐
│   src/agents/    │ │   src/tools/    │ │     src/db/      │
│  baseAgent.py    │ │  baseTool.py    │ │  Connection pool │
│  ingestion/      │ │  build, git,    │ │  WAL mode        │
│  planning/       │ │  filesystem,    │ │  Schema, migrate │
│  execution/      │ │  mcp, jira      │ │                  │
│  audit/          │ │                 │ │                  │
└──────────────────┘ └─────────────────┘ └──────────────────┘
```

### Design Principles

1. **Single Responsibility** — each module has one reason to change
2. **Dependency Inversion** — agents depend on abstractions, not concrete implementations
3. **Fail Fast** — registry errors, state validation errors surface immediately
4. **Cache Transparency** — caching is invisible to agents (decorator/wrapper pattern)
5. **Async Correctness** — no blocking calls in async code paths

---

## Directory Structure

```
hybrid-agent-pipeline/
├── main.py                          ← thin entrypoint (delegates to src/server)
├── DESIGN-RE-ARCHITECTURE.md        ← this file
├── DESIGN-README.md                 ← original design doc (preserved)
├── graph.yaml                       ← pipeline topology (unchanged)
├── requirements.txt                 ← updated with new dependencies
├── .env.example
│
├── config/
│   └── litellm.yaml                 ← LiteLLM model routing (unchanged)
│
├── src/
│   ├── __init__.py
│   ├── core/
│   │   ├── __init__.py
│   │   ├── state.py                 ← Pydantic v2 pipeline state models
│   │   ├── graph_loader.py          ← builds LangGraph from graph.yaml via registry
│   │   ├── registry.py              ← AgentRegistry + ToolRegistry with decorators
│   │   ├── exceptions.py            ← custom exception hierarchy
│   │   └── baseConfig.py            ← Settings + RuntimeConfig with caching
│   ├── agents/
│   │   ├── __init__.py
│   │   ├── baseAgent.py             ← AbstractAgent ABC
│   │   ├── ingestion/
│   │   │   ├── __init__.py
│   │   │   ├── input_router.py
│   │   │   ├── jira_parser.py
│   │   │   ├── plain_text_input.py
│   │   │   └── feasibility_scanner.py
│   │   ├── planning/
│   │   │   ├── __init__.py
│   │   │   ├── task_planner.py
│   │   │   ├── requirements_approval.py
│   │   │   └── planning_approval.py
│   │   ├── execution/
│   │   │   ├── __init__.py
│   │   │   ├── code_worker.py
│   │   │   ├── test_agent.py
│   │   │   ├── checkstyle_checker.py
│   │   │   ├── code_reviewer.py
│   │   │   └── review_implementer.py
│   │   └── audit/
│   │       ├── __init__.py
│   │       ├── overseer.py
│   │       ├── coverage_checker.py
│   │       └── final_gate.py
│   ├── tools/
│   │   ├── __init__.py
│   │   ├── baseTool.py              ← AbstractTool ABC
│   │   ├── build_tools.py
│   │   ├── context_tools.py
│   │   ├── filesystem_tools.py
│   │   ├── git_tools.py
│   │   ├── jira_mcp.py
│   │   ├── mcp_tools.py
│   │   └── web_tools.py
│   ├── cache/
│   │   ├── __init__.py
│   │   ├── baseCache.py             ← AbstractCache interface
│   │   ├── semantic_cache.py        ← FAISS-based LLM response cache
│   │   └── config_cache.py          ← TTL cache for DB config reads
│   ├── db/
│   │   ├── __init__.py
│   │   ├── connection.py            ← Connection pool + WAL mode
│   │   ├── schema.py                ← Table definitions
│   │   └── migrations.py            ← Idempotent schema migrations
│   ├── utils/
│   │   ├── __init__.py
│   │   ├── logger.py                ← Structured logging (replaces debug_logger)
│   │   ├── formatting.py            ← parse_llm_json, parse_delimiter_response
│   │   └── time_helpers.py          ← now(), extract_tokens(), token_update()
│   └── server/
│       ├── __init__.py
│       ├── app.py                   ← FastAPI app factory + lifespan
│       ├── models.py                ← Pydantic request/response models
│       └── routes/
│           ├── __init__.py
│           ├── pipeline.py          ← pipeline CRUD + execution
│           ├── sessions.py          ← session history
│           ├── config.py            ← app-config + settings
│           ├── mcp.py               ← MCP server management
│           ├── jira.py              ← Jira proxy endpoints
│           └── system.py            ← system stats, file search, health
│
├── pipeline/                        ← PRESERVED as re-export shims during migration
│   ├── __init__.py
│   ├── graph_loader.py              ← shim → src.core.graph_loader
│   ├── state.py                     ← shim → src.core.state
│   ├── debug_logger.py              ← shim → src.utils.logger
│   └── agents/                      ← shims → src.agents.*
│
├── tools/                           ← PRESERVED as re-export shims during migration
│
├── tests/
│   ├── __init__.py
│   ├── test_registry.py
│   ├── test_state.py
│   └── test_cache.py
│
├── ui/                              ← unchanged
├── scripts/                         ← unchanged
├── research/                        ← unchanged
└── docs/                            ← unchanged
```

---

## Core Abstractions

### `src/core/exceptions.py` — Exception Hierarchy

```python
class PipelineError(Exception):
    """Root exception for all pipeline errors."""

class AgentError(PipelineError):
    """Agent execution failure."""

class ToolError(PipelineError):
    """Tool execution failure."""

class StateValidationError(PipelineError):
    """State field missing or invalid type."""

class RegistryError(PipelineError):
    """Unresolved agent/tool identifier in graph.yaml."""

class ConfigError(PipelineError):
    """Configuration loading or validation failure."""

class CacheError(PipelineError):
    """Cache read/write failure (non-fatal, logged)."""
```

### `src/agents/baseAgent.py` — AbstractAgent

```python
class AbstractAgent(ABC):
    name: str                    # graph.yaml node name
    stage: str                   # LLM stage for config lookup (planner/worker/etc)
    required_tools: list[str]    # validated at registration time

    async def execute(self, state: PipelineState) -> dict:
        """Main execution method — all agents implement this."""

    def _get_llm(self) -> CachedLLMClient:
        """Returns LLM client with semantic cache for local models."""

    def _log(self, message: str) -> str:
        """Formatted log line with timestamp and agent name."""

    def _parse_json(self, text: str) -> dict:
        """Consolidated LLM JSON parser (handles fences, control chars)."""

    def _track_tokens(self, response, state: dict) -> dict:
        """Returns partial state dict with token counts."""
```

### `src/tools/baseTool.py` — AbstractTool

```python
class AbstractTool(ABC):
    name: str

    async def execute(self, **kwargs) -> Any:
        """Main execution — subprocess calls wrapped in asyncio.to_thread()."""

    def validate_input(self, **kwargs) -> None:
        """Pydantic validation of inputs."""
```

### `src/core/registry.py` — Registration

```python
@register_agent("code_worker")
class CodeWorkerAgent(AbstractAgent):
    ...

@register_tool("build_tools")
class BuildTools(AbstractTool):
    ...
```

---

## Database Layer

### `src/db/connection.py`

- **WAL mode** enabled on connection for concurrent reads
- **Single shared connection** with thread-safe access (SQLite supports this with `check_same_thread=False`)
- **Context manager** for transactions
- **Prepared statement patterns** for frequent queries

```python
class DatabasePool:
    def __init__(self, db_path: Path):
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()

    def execute(self, sql: str, params=()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    @contextmanager
    def transaction(self):
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
```

---

## Caching Architecture

### Dual-Tier LLM Response Caching

```
[ Incoming LLM Request ]
         │
         ▼
┌─────────────────────────────────────────────────────────────┐
│ Tier 1: Semantic Cache (FAISS + sentence-transformers)        │
│ - Embeds prompt with all-MiniLM-L6-v2                        │
│ - Queries FAISS index (cosine similarity ≥ 0.92)             │
│ - Returns cached response in <10ms on hit                    │
│ - Separate indices per model alias                           │
│ - TTL: 24h planning-llm, 12h coding-llm                     │
│ - Max 10,000 entries per model (FIFO eviction)               │
└──────────────────────────────┬──────────────────────────────┘
                               │
                ┌──────────────┴──────────────┐
                ▼                             ▼
         [ Cache Hit ]                 [ Cache Miss ]
       (Returns in <10ms)                      │
     (Zero GPU compute)                        ▼
                               ┌──────────────────────────────┐
                               │ Tier 2: KV Prefix Cache       │
                               │ (Ollama / MLX LM native)      │
                               │ - Shared system prompts cached │
                               │ - Skips prefill phase          │
                               │ - No code change needed        │
                               └──────────────────────────────┘
```

**Important:** Expert-llm (Claude) calls are NEVER cached — they are context-sensitive
cloud API calls where caching would produce stale/incorrect results.

### Config Cache (`src/cache/config_cache.py`)

- Uses `cachetools.TTLCache` with 30-second TTL
- Wraps all `_cfg()` database reads
- Invalidated immediately on `POST /app-config`
- Eliminates ~20 SQLite connections at module load time

```python
from cachetools import TTLCache

class ConfigCache:
    def __init__(self, db: DatabasePool, ttl: int = 30):
        self._db = db
        self._cache = TTLCache(maxsize=256, ttl=ttl)

    def get(self, key: str, default: str = "") -> str:
        if key in self._cache:
            return self._cache[key]
        value = self._db.execute(
            "SELECT value FROM app_config WHERE key = ?", (key,)
        ).fetchone()
        result = value[0] if value else default
        self._cache[key] = result
        return result

    def invalidate(self, key: str) -> None:
        self._cache.pop(key, None)

    def invalidate_all(self) -> None:
        self._cache.clear()
```

---

## Server Decomposition

The 1971-line `main.py` is split into focused modules:

| New Module | Responsibility | Lines (approx) |
|------------|---------------|----------------|
| `src/server/app.py` | App factory, lifespan, middleware | ~80 |
| `src/server/models.py` | Pydantic request/response models | ~60 |
| `src/server/routes/pipeline.py` | Pipeline CRUD + execution | ~250 |
| `src/server/routes/sessions.py` | Session history | ~80 |
| `src/server/routes/config.py` | App config + settings | ~100 |
| `src/server/routes/mcp.py` | MCP server management | ~200 |
| `src/server/routes/jira.py` | Jira proxy | ~50 |
| `src/server/routes/system.py` | Stats, file search, health | ~80 |
| `src/db/connection.py` | Connection pool | ~50 |
| `src/db/schema.py` | Table definitions | ~40 |
| `src/db/migrations.py` | Schema migrations | ~60 |

Root `main.py` becomes ~20 lines:
```python
from src.server.app import create_app
app = create_app()
```

---

## Agent Migration

Each agent is migrated from a standalone `run(state)` function to a class inheriting
from `AbstractAgent`. The migration preserves exact behavior while gaining:

- Type-safe state access
- Automatic token tracking
- Consolidated JSON parsing
- Structured logging
- Semantic cache integration for local LLM calls

### Before (current):
```python
# pipeline/agents/feasibility_scanner.py
def run(state: PipelineState) -> dict:
    llm_alias = get_stage_llm_alias("planner")
    llm = get_stage_llm_client("planner")
    log = [f"[{_now()}] feasibility_scanner: ..."]
    ...
```

### After (new):
```python
# src/agents/ingestion/feasibility_scanner.py
@register_agent("feasibility_scanner")
class FeasibilityScannerAgent(AbstractAgent):
    name = "feasibility_scanner"
    stage = "planner"
    required_tools = ["filesystem_tools", "build_tools", "mcp_tools"]

    async def execute(self, state: PipelineState) -> dict:
        llm = self._get_llm()  # returns CachedLLMClient
        log = [self._log("scanning subtasks...")]
        ...
```

### Backward Compatibility

During migration, the old `pipeline/agents/` files become thin shims:
```python
# pipeline/agents/feasibility_scanner.py (shim)
from src.agents.ingestion.feasibility_scanner import FeasibilityScannerAgent
_agent = FeasibilityScannerAgent()
def run(state): return _agent.execute_sync(state)
```

This ensures `graph.yaml` dotpath references continue to work until Phase 6 cleanup.

---

## Tool Migration

Tools gain async wrappers for subprocess calls:

### Before:
```python
def run_maven_tests(worktree_path: str, repo_name: str) -> str:
    result = subprocess.run(cmd, ...)  # BLOCKS event loop
    return result.stdout
```

### After:
```python
class BuildTools(AbstractTool):
    async def run_maven_tests(self, worktree_path: str, repo_name: str) -> str:
        result = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, text=True, timeout=300
        )
        return result.stdout
```

---

## Naming Conventions

| Type | File Name | Class Name |
|------|-----------|------------|
| Agent base | `baseAgent.py` | `AbstractAgent` |
| Tool base | `baseTool.py` | `AbstractTool` |
| Cache base | `baseCache.py` | `AbstractCache` |
| Config base | `baseConfig.py` | `Settings`, `RuntimeConfig` |

---

## New Dependencies

Added to `requirements.txt`:
```
# ── Caching ────────────────────────────────────────────────────────────────────
cachetools>=5.3.0           # TTL cache for config reads
faiss-cpu>=1.7.4            # Vector similarity for semantic LLM cache
sentence-transformers>=2.2  # Embedding model for semantic cache
```

---

## Performance Improvements Expected

| Metric | Before | After | Improvement |
|--------|--------|-------|-------------|
| Config read latency | ~2ms (new SQLite conn each time) | <0.1ms (TTL cache hit) | 20× faster |
| Repeated LLM calls | Full inference (~5-30s) | <10ms (semantic cache hit) | 500-3000× faster |
| Event loop blocking | Up to 300s (Maven) | 0ms (async.to_thread) | Non-blocking |
| Module load time | ~20 DB connections | 0 DB connections (lazy) | Instant startup |
| Concurrent reads | Blocked by single writer | WAL mode parallel reads | Multi-reader |

---

## Tier 2 KV Prefix Cache — Infrastructure Configuration

No code changes needed for Tier 2. Document for operators:

### Ollama (planning-llm: qwen2.5-coder:14b)
```bash
# Set keep-alive to benefit from KV cache reuse across requests
OLLAMA_KEEP_ALIVE=5m ollama serve
# Ollama automatically caches KV for repeated system prompts within keep-alive window
```

### MLX LM (coding-llm: Devstral-Small-2507)
```bash
# MLX LM server supports prompt caching natively for shared prefixes
mlx_lm.server --model mlx-community/Devstral-Small-2507-4bit --port 13002 --cache-limit 100
```

### vLLM (alternative, if switching from MLX/Ollama)
```bash
# vLLM has Automatic Prefix Caching (APC) — reuses KV blocks across requests
vllm serve Qwen/Qwen2.5-14B-Instruct \
    --enable-prefix-caching \
    --gpu-memory-utilization 0.90 \
    --max-model-len 8192
```

---

## Changes Log

| Phase | What Changed | Commit Message |
|-------|-------------|----------------|
| 0 | Baseline captured | `refactor(phase-0): capture baseline state` |
| 1 | Core abstractions created | `refactor(phase-1): add core abstractions and directory structure` |
| 2 | DB + Cache infrastructure | `refactor(phase-2): add database pooling and caching layers` |
| 3 | Agents migrated | `refactor(phase-3): migrate agents to modular structure` |
| 4 | Tools migrated | `refactor(phase-4): migrate tools with async wrappers` |
| 5 | Server decomposed | `refactor(phase-5): decompose main.py into server modules` |
| 6 | Wired + verified | `refactor(phase-6): wire registry, verify all entrypoints` |