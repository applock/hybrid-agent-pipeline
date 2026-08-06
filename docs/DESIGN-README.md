# hybrid-agent-pipeline — Design & Architecture

## Overview

A fully local, multi-agent coding pipeline that accepts a Jira ticket or plain text requirements
and autonomously delivers code changes, tests, and quality validation across your `~/nexusdev`
repositories. Human approval is required once — after requirements are parsed — before coding begins.

All LLM traffic routes through a **LiteLLM proxy** on port 4000. Swapping the inference backend
(MLX LM on macOS, Ollama on Windows) requires changing one line in `config/litellm.yaml`.

---

## Full Pipeline Topology

```
START
  │
  ▼
[input_router]               reads input_mode, routes to correct parser
  │
  ├─ jira ──► [jira_parser]           planning-llm — fetches ticket via Bearer REST
  │
  └─ text ──► [plain_text_input]      planning-llm — parses freeform dev requirements
                    │
               (both converge)
               session_title generated (LLM summary for history display)
                    ▼
        [requirements_approval]       ← HUMAN GATE #1: review what AI understood
              │           │
          approved     feedback ──► back to parser (loops up to 5×)
              ▼
   [feasibility_scanner]              planning-llm — scans ~/nexusdev + H2 schema
              ▼
    [task_planner]                    planning-llm — assigns concrete tasks per repo
              │
              ▼  (static edge — always)
    [planning_approval]               ← HUMAN GATE #2: review the technical plan
              │                 │
          proceed            replan ──► back to task_planner (re-plans with feedback)
              ▼
    [start_workers]                   pass-through fan-out node (avoids routing loop)
              │  Send API fan-out (parallel, capped at MAX_WORKER_CONCURRENCY=2)
    ┌─────────┼─────────┐
    ▼         ▼         ▼
[code_worker×N]         coding-llm (Devstral-Small-2507) — multi-file Java codegen per repo
    │ generates files into pending_writes (does NOT write to disk)
    ▼
[file_handler]           ← HUMAN GATE #3: per-file write approval
    │ User per file: ✓ Approve | ✗ Skip | 💬 Feedback
    │ Feedback → back to code_worker (targeted rework, max 3 loops)
    │ All decided → writes approved files to disk
    ▼
[checkstyle_after_code]  ← mvn checkstyle:check — violations → back to code_worker
    │ clean
    ▼
[test_agent×N]           planning-llm — JUnit 5 tests + mvn test
    │ inline checkstyle self-correction (1 pass)
    ▼
[checkstyle_after_tests] ← same check — violations → back to test_agent
    │ clean
    ▼
[overseer]               expert-llm (Claude via hai) — quality score vs ACs
    │ score ≥ 0.85 + all tests pass
    ▼
[coverage_checker]        planning-llm — mvn verify + jacoco.xml → ≥ 80% line coverage
    │ pass
    ▼
[code_reviewer]           expert-llm — direct LiteLLM API (Pydantic structured output)
    ▼
[review_implementer]      coding-llm (Devstral-Small-2507) — applies MUST + SHOULD comments
    │ inline checkstyle self-correction
    ▼
[checkstyle_after_review] ← final style check — violations → back to review_implementer
    │ clean
    ▼
[final_gate]              mvn test — if pass → commit + Jira comment → DONE
                               if fail (< 2×) → back to review_implementer
                               if fail (≥ 2×) → escalate to user → END
```

**Why checkstyle runs 3 times (+ inline):**
`mvn test` does not run when there are checkstyle violations. Each code-writing agent
also runs checkstyle inline (before returning to the graph) to self-correct minor style errors,
reducing expensive graph-level transitions for formatting issues.

**Three human approval gates:**
- Gate #1 (`requirements_approval`): Did the AI understand WHAT to build correctly?
- Gate #2 (`planning_approval`): Does the technical plan (files, instructions) look right?
  User can approve to start workers or give feedback to trigger a replan.
- Gate #3 (`file_handler`): Per-file write approval — review each generated file before
  it's written to disk. Approve, skip, or give feedback for targeted rework (max 3 loops).

---

## Key Design Decisions

### 1. Configurable topology via `graph.yaml`

The LangGraph graph is never hardcoded. `graph_loader.py` reads `graph.yaml` at startup and
compiles the `StateGraph` dynamically. Agent functions are referenced by Python dotpath.

**To add an agent between two existing nodes:**
1. Create `pipeline/agents/my_agent.py` with a `run(state)` function
2. Add 3 lines to `graph.yaml` (node entry + update edges)
3. Restart the server

No Python graph code changes needed.

### 2. Human-in-the-loop approval gate

`requirements_approval.py` contains no LLM. It is a pure state-checking node that sets
`status="awaiting_approval"` and loops on itself until `requirements_approved=True` is set via:
- `POST /pipeline/{pid}/approve` — from the UI Approve button
- `POST /pipeline/{pid}/feedback` — sends correction text, loops back to the parser

The approval panel in the UI shows the parsed summary, ACs, and subtasks — giving the developer
full visibility before any code is written.

### 3. Cross-platform inference — dual-port MLX

`mlx_lm.server` is single-model per process. Both model aliases run on **separate ports**
so they are available simultaneously with no swap overhead:

| Alias | macOS (Apple Silicon) | Windows |
|---|---|---|
| `planning-llm` | MLX LM `:13001` (phi-4-reasoning) | Ollama `:11434` |
| `coding-llm` | MLX LM `:13002` (Devstral-Small-2507) | Ollama `:11434` |

`start_local_ai.sh` launches both MLX processes and waits for both to be healthy before
starting LiteLLM. Total RAM at rest: ~21.5 GB (fits alongside 35 GB daily apps in 48 GB).

### 4. Code review via direct LiteLLM API (Pydantic structured output)

`code_reviewer.py` calls `expert-llm` directly through LiteLLM using
`ChatOpenAI.with_structured_output(ReviewResponse)` — a Pydantic model enforcing the
`MUST | SHOULD | NIT` severity schema. This replaces the previous `subprocess claude --print`
approach and gains LiteLLM retry logic and validated structured output.

### 5. Checkstyle reuse + inline self-correction

XML parsing (`parse_checkstyle_xml`) lives in `tools/build_tools.py` and is shared with
`checkstyle_checker.py` (graph nodes) and the worker agents.

`code_worker.py` and `review_implementer.py` call `run_checkstyle()` **inline** after writing
files (max 2 inner passes) to self-correct style violations without a full graph-level state
transition. Graph-level `checkstyle_after_*` nodes act as the final safety net.

### 6. Git worktree isolation

Each parallel worker gets an isolated git branch via `git worktree add`. Branch naming:
`agent/{pipeline_id}/{repo_name}`. Commits happen only in `final_gate` after all quality gates pass.

### 7. Parallel fan-out with concurrency cap

Worker and test agents use `Send` for true parallel execution — one graph instance per repo.
Results merge back into `PipelineState` via `Annotated[dict, merge_dicts]`.

`graph.compile(max_concurrency=MAX_WORKER_CONCURRENCY)` (default: 2) caps simultaneous
`coding-llm` workers. With Devstral at ~13 GB each, more than 2 concurrent workers would
exceed the 48 GB RAM headroom. Set `MAX_WORKER_CONCURRENCY` in `.env` to adjust.

### 8. Shared-state orchestration (not Agent-to-Agent protocol)

Inter-agent communication uses **LangGraph's shared-state pattern** — not the Agent-to-Agent
(A2A) protocol, Google's decentralized agent communication standard.

**How agents communicate:**
1. Agent A's `execute(state)` returns a partial state dict (e.g., `{"subtasks": [...]}`)
2. LangGraph merges this into the shared `PipelineState` using field-level reducers
3. Agent B's `execute(state)` receives the full updated state including A's output
4. Routing decisions are made by `decide()` functions that read state fields

**Comparison with A2A:**

| Aspect | This pipeline (shared-state) | A2A protocol |
|--------|------------------------------|--------------|
| Communication | Shared `PipelineState` dict | HTTP/JSON-RPC between services |
| Orchestration | LangGraph `StateGraph` (centralized) | Decentralized peer-to-peer |
| State | Single mutable dict flows through graph | Each agent owns its state; messages exchanged |
| Parallelism | `Send` API (in-process fan-out) | Independent processes over network |
| Discovery | `AgentRegistry` + `graph.yaml` (compile-time) | Runtime service discovery |
| Latency | Zero (function call) | Network round-trip per interaction |
| Deployment | Single process, single machine | Distributed microservices |

**Why shared-state was chosen:**
- All agents run in the same Python process on a single machine
- No network overhead — agent transitions are function calls (~0ms)
- State consistency is guaranteed (no eventual consistency issues)
- Simpler debugging — full state visible at every node transition
- LangGraph's checkpointer provides state persistence for free
- No service mesh, container orchestration, or discovery infrastructure needed

**When A2A would be appropriate:**
- Agents developed by different teams with different runtimes/languages
- Agents deployed as independently scalable microservices
- Cross-organization agent collaboration (different trust boundaries)
- Agents that need to be discoverable at runtime (dynamic topology)

None of these requirements apply to a local, single-machine coding pipeline where
all 15 agents share the same codebase, dependencies, and execution context.

### 9. LangGraph as workflow engine (alternatives evaluated)

The pipeline uses **LangGraph** (by LangChain) for workflow orchestration. This was chosen
after evaluating the major alternatives available for multi-agent AI systems.

**Alternatives considered:**

| Framework | Type | Strengths | Limitations for our use case |
|-----------|------|-----------|------------------------------|
| **LangGraph** ← chosen | Graph-based state machine | Human gates, parallel fan-out, conditional loops, declarative YAML, checkpointing | Single-process only |
| **CrewAI** | Role-based crew | Simple setup, role assignment | No human-in-the-loop gates, limited conditional routing |
| **AutoGen** (Microsoft) | Conversation-based | Multi-turn dialogue, group chat | Sequential only, no parallel fan-out, chat-centric |
| **Temporal** | Durable workflow engine | Fault-tolerant, distributed, event-sourced | Requires server infrastructure, overkill for local use |
| **Prefect / Airflow** | DAG scheduler | Mature, battle-tested for ETL | No human-in-the-loop, no LLM-aware state management |
| **OpenAI Swarm** | Lightweight handoff | Minimal code, simple routing | No parallelism, no persistence, no conditional loops |
| **Semantic Kernel** (Microsoft) | Plugin orchestration | Enterprise .NET/Python, planner | Less flexible graph topology, Microsoft-centric |

**Requirements-based evaluation:**

| Requirement | LangGraph | CrewAI | AutoGen | Temporal |
|-------------|-----------|--------|---------|----------|
| Declarative topology (`graph.yaml`) | ✅ | ❌ | ❌ | ❌ |
| Human approval gates (pause + resume) | ✅ `interrupt_before` | ⚠️ | ✅ | ✅ |
| Parallel fan-out (multiple repos) | ✅ `Send` API | ⚠️ | ❌ | ✅ |
| Conditional retry loops | ✅ Conditional edges | ⚠️ | ❌ | ✅ |
| Shared state (all agents see full context) | ✅ `PipelineState` | ❌ | ❌ | ⚠️ |
| Zero infrastructure (in-process) | ✅ | ✅ | ✅ | ❌ |
| State checkpointing | ✅ `MemorySaver` | ❌ | ❌ | ✅ |
| LLM-agnostic | ✅ Via LangChain | ⚠️ | ⚠️ | ✅ |

**Why LangGraph wins for this project:**
- First-class `interrupt_before` for human approval gates — no workarounds needed
- `Send` API provides true parallel fan-out with automatic state merge
- Conditional edges enable retry loops (overseer rework, checkstyle correction)
- Runs as a pure Python library — no external server, no Docker, no infrastructure
- Combined with our `graph.yaml` loader, topology changes require zero code changes
- LangChain ecosystem provides `ChatOpenAI`, structured output, token tracking

**When we'd reconsider:**
- **Temporal** — if pipeline runs needed to survive server crashes (durable execution)
- **CrewAI** — if we wanted autonomous agent collaboration without explicit graph control
- **Airflow** — if this became a scheduled batch system rather than on-demand

---

## Agent Roles and Model Assignment

| Agent | Alias | Model (current) | Rationale |
|---|---|---|---|
| input_router | — | — | No LLM — pure routing |
| jira_parser | `planning-llm` | Phi-4-reasoning 14B | Text parsing + Jira fetch |
| plain_text_input | `planning-llm` | Phi-4-reasoning 14B | Text parsing + structuring |
| requirements_approval | — | — | No LLM — state gate |
| feasibility_scanner | `planning-llm` | Phi-4-reasoning 14B | File reading + grep |
| task_planner | `planning-llm` | Phi-4-reasoning 14B | Structured output, task assignments |
| planning_approval | — | — | No LLM — human gate #2 (pre-worker plan review) |
| start_workers | — | — | No LLM — pass-through fan-out node (avoids routing loop) |
| code_worker | `coding-llm` | Devstral-Small-2507 | Multi-file Java codegen with tools |
| file_handler | — | — | No LLM — per-file write approval gate (human gate #3) |
| checkstyle_after_code | — | — | Shell + XML parse — no LLM |
| test_agent | `planning-llm` | Phi-4-reasoning 14B | JUnit 5 generation |
| checkstyle_after_tests | — | — | Shell + XML parse — no LLM |
| overseer | `expert-llm` | Claude via hai | Highest reasoning for quality evaluation |
| coverage_checker | — | — | Shell + XML parse — no LLM |
| code_reviewer | `expert-llm` | claude --print via hai | Independent review |
| review_implementer | `coding-llm` | Devstral-Small-2507 | Surgical file edits |
| checkstyle_after_review | — | — | Shell + XML parse — no LLM |
| final_gate | — | — | Shell + git commit — no LLM |

To change any model: update its alias entry in `config/litellm.yaml`. No agent code changes needed.

---

## Model Selection Rationale and Alternatives

**Why `coding-llm` (Devstral-Small-2507) for coding workers?**
Devstral is purpose-built for agentic coding — trained on OpenHands trajectories for multi-step
file exploration and surgical editing. v1.1 (2507) scores 53.6% SWE-bench Verified; v2.0 (2512)
scores 68.0%. Both have confirmed MLX builds for Apple Silicon.

**Why `planning-llm` (Phi-4-reasoning 14B) for planning/reasoning?**
256K context for large file reads, tight schema-adherent JSON output, chain-of-thought reasoning
for complex Jira decomposition. No 2026 sub-14GB reasoning model was found to replace it.

**Changing models is a one-line config change** in `config/litellm.yaml` — no agent code changes needed.

### Current best options (verified July 2026)

**`coding-llm` alias — Coding Worker (fits ≤14GB)**

| Model | RAM | Ollama | MLX build | SWE-bench |
|---|---|---|---|---|
| **Devstral-Small-2507** ← current | ~13 GB | `ollama pull devstral` | `mlx-community/Devstral-Small-2507-4bit` | 53.6% |
| Devstral-Small-2512 (v2.0) | ~13-14 GB | — | `mlx-community/Devstral-Small-2-24B-Instruct-2512-4bit` | 68.0% |
| Ornith 9B (2026) | 5.6 GB | `ollama pull ornith:9b` | Unconfirmed | Unpublished |

**`planning-llm` alias — Reasoning/Planning (fits ≤14GB)**

| Model | RAM | Ollama | MLX build | Notes |
|---|---|---|---|---|
| **Phi-4-reasoning 14B** ← current | ~8-9 GB | `ollama pull phi4-reasoning` | `mlx-community/phi-4-reasoning-4bit` | 256K context, CoT |
| DeepSeek-R1-Distill 14B | ~9 GB | `ollama pull deepseek-r1:14b` | `mlx-community/DeepSeek-R1-Distill-Qwen-14B-4bit` | LCB 53.1% |
| Qwen3 14B | ~9.3 GB | `ollama pull qwen3:14b` | `mlx-community/Qwen3-14B-4bit` | 131K context (YaRN) |

**2026 landscape note:** The market bifurcated — small specialists (Ornith 9B at 5.6GB) vs large
cloud MoE models (50GB+). No mid-range 10-22B coding model was released in 2026.

→ Full benchmark analysis, all URLs fetched, known issues, and switching instructions:
[research/LLM-COMPARISON-2026-07-26.md](research/LLM-COMPARISON-2026-07-26.md)

---

## API Endpoints

```
POST /pipeline/start
  Body: {
    "input_mode": "jira" | "text",
    "ticket_id": "ARBSS-12345",    # required when input_mode=jira
    "plain_text": "..."            # required when input_mode=text
  }
  Returns: {pipeline_id, label, input_mode, status, started_at}

POST /pipeline/{pid}/approve
  Effect: sets requirements_approved=True, pipeline resumes
  Returns: {approved: true, pipeline_id}

POST /pipeline/{pid}/feedback
  Body: {"feedback": "You missed the validation requirement"}
  Effect: sets approval_feedback, loops back to parser
  Returns: {feedback_received: true, pipeline_id}

GET  /pipeline/list          → list all active (in-memory) pipeline runs
GET  /pipeline/{pid}         → full pipeline state (ticket_data, subtasks, violations, etc.)
GET  /pipeline/{pid}/stream  → SSE live log stream
DELETE /pipeline/{pid}       → remove pipeline from in-memory registry

── Session history (persistent, survives restart) ──────────────────────────

GET  /sessions?limit=50&offset=0
  Returns: [{id, label, input_mode, status, quality_score, started_at, finished_at}]
  Newest first. Includes all terminal and awaiting_approval sessions.

GET  /sessions/{sid}
  Returns: full session including log_events, ticket_data, subtasks, code_diffs

DELETE /sessions/{sid}
  Returns: {deleted: sid}
```

---

## Session Persistence

All completed (`done`, `needs_review`, `error`) and paused (`awaiting_approval`) pipeline
runs are written to **`sessions.db`** (SQLite, repo root, excluded from git).

**Schema:**
```sql
sessions (
    id, label, input_mode, status, quality_score,
    started_at, finished_at,
    log_events TEXT,    -- JSON array
    ticket_data TEXT,   -- JSON object
    subtasks TEXT,      -- JSON array
    code_diffs TEXT     -- JSON object
)
```

**On server startup:** `awaiting_approval` sessions are loaded from SQLite back into the
in-memory `pipelines` registry so they can be resumed without data loss.

**UI history panel:** The `⏱ History` button in the top bar opens a slide-in panel listing
all past sessions. Completed sessions open as read-only tabs; paused sessions get a Resume
button. See `ui/app.js` → `loadHistory()`, `openHistoryTab()`, `resumeHistorySession()`.

---

## State Schema

```python
class PipelineState(TypedDict):
    # Identity
    pipeline_id: str
    # Input
    input_mode: str                  # "jira" | "text"
    jira_ticket_id: str
    plain_text_requirements: str
    # Approval gate
    requirements_approved: bool
    approval_feedback: str
    approval_iteration: int          # max 5
    # Parsed requirements
    ticket_data: dict                # summary, ACs, components, subtasks
    subtasks: list[dict]
    # Planning
    feasibility_report: dict
    worker_assignments: dict         # repo → task
    # Code + style
    code_diffs: dict                 # repo → diff (merged from parallel workers)
    checkstyle_violations: dict      # repo → [violations]
    checkstyle_pass: bool
    # Tests
    test_results: dict               # repo → {passed, output}
    # Quality
    quality_score: float
    overseer_notes: str
    iteration_count: int             # max 3
    # Coverage
    coverage_report: dict
    coverage_iteration: int          # max 2
    # Code review
    code_review_comments: list[dict] # [{file, line, severity, comment, suggestion}]
    review_iteration: int            # max 2
    # File write approval
    pending_writes: list[dict]       # [{path, repo, worktree_path, content, action, status, feedback, rework_count}]
    file_write_iteration: int        # max 3
    # Lifecycle
    status: str                      # running | awaiting_approval | done | needs_review | error
    log_events: list[str]            # append-only, streamed to UI
```

---

## Directory Structure

```
hybrid-agent-pipeline/
├── DESIGN-README.md         ← this file
├── HOW-TO-RUN.md            ← layman setup guide
├── main.py                  ← FastAPI server + CLI (--ticket / --text)
├── graph.yaml               ← pipeline topology (add/remove agents here)
├── config.py                ← model config, repo paths
├── requirements.txt
├── .env.example
│
├── config/
│   └── litellm.yaml         ← LiteLLM model routing (cross-platform)
│
├── pipeline/
│   ├── graph_loader.py      ← builds LangGraph from graph.yaml at startup
│   ├── state.py             ← PipelineState TypedDict
│   └── agents/
│       ├── input_router.py           ← routes jira vs text
│       ├── jira_parser.py            ← fetches + structures Jira ticket
│       ├── plain_text_input.py       ← structures plain text requirements
│       ├── requirements_approval.py  ← human gate (no LLM)
│       ├── feasibility_scanner.py    ← scans codebase + H2 schema
│       ├── task_planner.py           ← per-repo task assignments + Send fan-out
│       ├── code_worker.py            ← multi-file Java codegen (devstral)
│       ├── checkstyle_checker.py     ← reusable: mvn checkstyle + XML parse
│       ├── test_agent.py             ← JUnit 5 generation + mvn test
│       ├── overseer.py               ← quality scoring (Claude)
│       ├── coverage_checker.py       ← JaCoCo XML parse + threshold check
│       ├── code_reviewer.py          ← claude --print independent review
│       ├── review_implementer.py     ← applies MUST/SHOULD comments (devstral)
│       └── final_gate.py             ← final mvn test + git commit + Jira update
│
├── tools/
│   ├── jira_mcp.py          ← atlassian-python-api wrapper
│   ├── filesystem_tools.py  ← read_file, grep_codebase, list_java_packages
│   ├── git_tools.py         ← worktree setup, commit, diff
│   └── build_tools.py       ← mvn test runner, JaCoCo parser, test result parser
│
├── scripts/
│   ├── start_local_ai.sh    ← starts MLX LM + LiteLLM (macOS)
│   └── start_pipeline_ui.sh ← starts FastAPI on :7000
│
└── ui/
    ├── index.html           ← multi-tab pipeline manager (dual input mode)
    └── app.js               ← SSE client, tab management, approval actions
```

---

## Local Ports Reference

| Service | Port | Purpose |
|---|---|---|
| MLX LM | 8080 | Local inference (macOS, OpenAI-compat) — serves one model at a time |
| Ollama | 11434 | Local inference (fallback / Windows) |
| LiteLLM | 4000 | Model routing proxy — exposes `planning-llm`, `coding-llm`, `expert-llm` |
| hai proxy | 6655 | SAP Claude (expert-llm escalation, code review) |
| Langflow | 7860 | Visual pipeline editor (optional) |
| Pipeline API + UI | 7000 | FastAPI server + web interface |

---

## VS Code Integration (Continue.dev)

Continue.dev connects VS Code directly to the same LiteLLM aliases used by the pipeline.
Config is at `~/.continue/config.yaml` (a copy lives in `docs/continue-config.yaml`).

| Feature | Alias used | Model |
|---|---|---|
| Inline autocomplete | `planning-llm` | Phi-4-reasoning |
| Chat sidebar (default) | `planning-llm` | Phi-4-reasoning |
| Chat sidebar (coding tasks) | `coding-llm` | Devstral-Small-2507 |
| Expert escalation | `expert-llm` | Claude via hai |

**Session history in VS Code:** The `sessionOptions` block in `config.yaml` enables the
**Past Sessions** panel in the Continue sidebar. All VS Code chat conversations are stored
locally in `~/.continue/sessions/sessions.json` and can be resumed at any time.

> Note: Continue.dev sessions (VS Code chat) and pipeline runs are separate.
> VS Code sessions = `~/.continue/sessions/sessions.json`
> Pipeline runs = `sessions.db` (pipeline repo root)

**Prerequisite:** LiteLLM must be running (`./scripts/start_local_ai.sh`) before Continue
can reach any model.

**Setup:** Install `Continue.continue` in VS Code, then run:
```bash
cp docs/continue-config.yaml ~/.continue/config.yaml
# Reload: ⌘+Shift+P → Continue: Reload Config
```

---

## Extending the Pipeline

### Adding a new agent (example: Dependency Checker after feasibility)

1. **Create `pipeline/agents/dependency_checker.py`:**
```python
from pipeline.state import PipelineState

def run(state: PipelineState) -> dict:
    # check pom.xml for required dependencies
    ...
    return {"log_events": ["[dependency_checker] done"], "status": "running"}
```

2. **Update `graph.yaml`:**
```yaml
# Under nodes:
- name: dependency_checker
  function: pipeline.agents.dependency_checker.run
  model: planning-llm

# Under edges — replace feasibility_scanner→task_planner with:
- from: feasibility_scanner
  to: dependency_checker
- from: dependency_checker
  to: task_planner
```

3. Restart the server. Done.

### Removing an agent
Delete its `nodes:` entry and update `edges:` to bridge over it.

### Changing a model for one agent
Update the `model:` field in its `nodes:` entry in `graph.yaml`.

---

## RAM Management (macOS 48GB)

With `OLLAMA_KEEP_ALIVE=0`, Ollama evicts models immediately when idle.
LangGraph's sequential node execution creates natural gaps for model handoff.

| Stage | Active model | RAM (approx) |
|---|---|---|
| Parsing / planning | `planning-llm` — Phi-4-reasoning (MLX) | ~8.5 GB |
| Coding workers (×2) | `coding-llm` — Devstral-Small-2507 (MLX) | ~13 GB |
| Test writing | `planning-llm` — Phi-4-reasoning (MLX) | ~8.5 GB |
| Overseer / reviewer | `expert-llm` — Claude via hai | 0 GB local |

Peak: daily apps (~35 GB) + coding-llm Devstral (~13 GB) = ~48 GB — at the limit; time-multiplexing keeps both models from being loaded simultaneously.

---

## Operational & VRAM Constraints

### KV-Cache Memory Math

Devstral-Small-2507 (24B, 4-bit) uses ~13 GB of base weight memory. KV-cache is additional:

| Input tokens | KV-cache added (FP16) | Total Devstral footprint |
|---|---|---|
| 4 000 tokens | ~0.65 GB | ~13.7 GB |
| 13 000 tokens | ~2.1 GB | ~15.1 GB |
| 50 000 tokens | ~8.2 GB | ~21.2 GB |

Formula: `KV-cache (GB) ≈ input_tokens × 163 KB` (FP16, Devstral architecture)

At 50K+ tokens, the model can push a 48 GB machine into swap. Three safeguards prevent this:

### Safeguard 1 — Configurable line cap (default 500)

`MAX_CONTEXT_LINES=500` in `.env` controls how many lines `read_file_snippet()` returns.
500 lines preserves full Java class structure (imports, annotations, method bodies) while
keeping prompt size predictable. Reduce to 200–300 if swap pressure is observed.

```bash
# Check current setting:
grep MAX_CONTEXT_LINES .env

# Reduce if needed:
MAX_CONTEXT_LINES=250
```

### Safeguard 2 — Targeted snippet windowing in review_implementer

When applying a review comment at a known line number, `_windowed_snippet()` sends:
- Lines 1–50: structural header (package, imports, class annotations)
- Lines `target ± 100`: focused window around the edit target
- Total: ~250 lines / ~1 500 tokens vs 500 lines / ~3 000 tokens for flat reads

### Safeguard 3 — State history pruning on retry loops

`code_worker.py` and `review_implementer.py` cap violation text passed to the LLM at
2 000 chars (`_trim()`) and include only the last 2 000 chars of `overseer_notes`. This
prevents KV-cache from ballooning from ~13K to 35K+ tokens across 3+ retry turns.

### Note on model swap latency (macOS dual-MLX)

With two dedicated MLX LM servers (`:13001` planning, `:13002` coding), **both models stay
loaded simultaneously** — there is no swap latency between pipeline phases on macOS.
`OLLAMA_KEEP_ALIVE=0` applies only to the Windows/Ollama fallback path.

### Note on parallel workers vs model size

`MAX_WORKER_CONCURRENCY=2` (default) runs at most 2 Devstral workers simultaneously.
At ~13 GB each, 2 workers = ~26 GB — fits within the 13 GB headroom.
3+ workers would require switching to Ornith 9B (~5.6 GB) as the `coding-llm`.
Sequential execution with Devstral consistently outperforms parallel execution with
smaller models for enterprise Java due to higher raw capability per task.

---

## Recent Design Changes (2026-07-27)

### Planning Approval Gate (Human Gate #2)

A second human review gate was added between `task_planner` and the coding workers.
After feasibility scanning and task planning, the user sees the full technical plan
(affected repos, files, step-by-step instructions, reasoning) and can approve or
give feedback to trigger a replan before any code is written.

**New nodes:**
- `planning_approval` — no-LLM gate, interrupted by LangGraph `interrupt_before`
- `start_workers` — dedicated pass-through fan-out node (prevents routing loops)

**Routing:** `task_planner → planning_approval` (static edge) → on approve: `start_workers → Send fan-out`; on replan: `task_planner` (re-plans with feedback injected into prompt, interrupt fires again)

**Why `start_workers` exists:** Having both a static edge and a Send router from the same node
causes LangGraph routing conflicts. A dedicated pass-through node (`start_workers`) sits between
`planning_approval` and the workers, with `route_to_workers` as its router.

**New state fields:** `plan_approved`, `plan_feedback`, `plan_approval_iteration`, `plan_reasoning`, `current_repo`, `current_task`

---

### LangGraph Interrupt-Based Human Gates

Both human gates (`requirements_approval`, `planning_approval`) use LangGraph's
`interrupt_before` mechanism rather than self-loop edges:

```python
graph.compile(
    checkpointer=MemorySaver(),
    interrupt_before=["requirements_approval", "planning_approval"],
)
```

The graph genuinely pauses before the node runs. The `POST /pipeline/{pid}/approve`
and `POST /pipeline/{pid}/approve-plan` endpoints update state in the checkpointer
and resume via `_graph.invoke(None, config)`. Only approval decision fields are pushed
(never `log_events` — its `operator.add` reducer would duplicate all log entries).

---

### Jira Client — Bearer Token Auth

SAP Jira has Basic Auth disabled. The `JIRA_BACKEND=client` path now uses a direct
`requests.get` call with `Authorization: Bearer {JIRA_TOKEN}` instead of the
`atlassian-python-api` client, which crashes with `OverflowError` on SAP Jira's
oversized `Retry-After` headers. The token must be a Personal Access Token (PAT)
from Jira → Profile → Personal Access Tokens.

---

### UI Enhancements

**Theme switcher:** Three-mode cycle (dark / light / system) in the topbar. Persisted
to `localStorage`. CSS uses `[data-theme="light"]` attribute on `<html>`.

**Planning approval panel:** Shows reasoning, feasibility analysis, and per-repo
plan with collapsible step-by-step instructions. Scrollable (`max-height: 70vh`).
User can approve or give feedback to trigger replan.

**Stage bar:** Merged `jira_parser`/`plain_text_input` into single "Parser" stage.
Each stage has precise `keys` array and per-stage `DONE_SIGNALS` for accurate tick/active
detection. Active indicator changed from `⟳` to `▶`. Stage bar fills full width with
`flex: 1` instead of fixed pixel widths.

**Token pill:** Shows `⚡ N tok` (real accumulated tokens from `total_input_tokens` +
`total_output_tokens`) + context bar (% of 128K qwen2.5-coder limit). Hidden when 0.

**Busy spinner:** Spinning circle appears right of token pill whenever `status === 'running'`.

**Quality bar:** Hidden when `quality_score === 0` — only shown after overseer runs.

**Session title:** LLM-generated short title (5-8 words) set by parsers using
`generate_title()`. Updates the pipeline label in the tab bar and history panel.
For Jira: `"ARBSS-1234 — <summary>"`. For plain text: LLM summarises the input.

**Log copy buttons:** `⎘ Copy` at top-right of log header and bottom-right of log body.
Copies all log events to clipboard. Flashes green `✓ Copied` for 2s.

---

### Token Usage Tracking

All planning agents (`jira_parser`, `plain_text_input`, `feasibility_scanner`,
`task_planner`) track LLM token usage via `extract_tokens(response)` and accumulate
into `total_input_tokens` / `total_output_tokens` in state. Helpers in
`pipeline/debug_logger.py`: `extract_tokens()`, `token_update()`, `generate_title()`.

---

### Debug Logging (Kibana-Compatible)

Set `DEBUG_MODE=true` in `.env` to enable structured JSON-line logging to `debug.log`.
ECS-aligned format: `@timestamp`, `log.level`, `agent`, `pipeline_id`, `event.action` + extra fields.
Also emits `[DEBUG]` entries into the UI live log.
Ingest into Kibana with filebeat `json.keys_under_root: true`.


---

## MCP Server Integration

### Overview

MCP (Model Context Protocol) servers provide real-time, private, and domain-specific context
to agents during planning and coding. Instead of relying only on training-time knowledge,
agents can query MCP servers for live data before each LLM invocation.

**Key design decision:** MCP tools are NOT bound to the LLM via function-calling syntax.
Local models (qwen2.5-coder:14b, Devstral) do not reliably produce valid function-call JSON.
Instead, tool results are called separately and injected as plain text context into the prompt.

### Architecture

```
feasibility_scanner / code_worker
    │
    ├── gather_mcp_context(query)   ← tools/mcp_tools.py
    │       │
    │       ├── list_mcp_tools(server)     → "tools/list" JSON-RPC
    │       └── call_mcp_tool(server, ...) → "tools/call" JSON-RPC
    │           ├── stdio transport: subprocess stdin/stdout (uvx/npx pattern)
    │           └── HTTP transport:  POST to URL (Streamable HTTP / SSE)
    │
    └── inject result as "MCP context" section in LLM prompt
```

### Transport Types

| Type | Format | Example | Use case |
|---|---|---|---|
| **HTTP** | URL | `https://mcp.jira.tools.sap/mcp` | SAP Jira MCP, cloud-hosted MCP servers |
| **stdio** | Command string | `uvx mcp-filesystem ~/nexusdev` | Local file search, GitHub, DBs |

### Configuration

MCP servers are stored as `MCP_SERVERS` JSON in the `app_config` SQLite table.
Each server has: `name`, `transport`, `url` (HTTP) or `command`+`args` (stdio),
`headers` (optional, for auth), `enabled` (true/false).

Seed via environment variable at startup:
```bash
MCP_SERVERS_JSON='[{"name":"sap-jira","transport":"http","url":"https://mcp.jira.tools.sap/mcp","enabled":true}]'
```

### Adding Servers

**From the UI (🔌 MCP button in topbar):**
- HTTP tab: paste URL (e.g. `https://mcp.jira.tools.sap/mcp`)
- stdio tab: paste command (e.g. `uvx mcp-filesystem ~/nexusdev`)
- Name auto-derived from URL hostname or `mcp-*` arg
- Test button pings the server and lists available tools
- Active/Off toggle per server — inactive servers skipped by agents

**From the API:**
```bash
# HTTP server (SAP Jira)
curl -X POST http://localhost:7000/mcp-servers \
  -d '{"action":"add","url":"https://mcp.jira.tools.sap/mcp"}'

# stdio server (filesystem)
curl -X POST http://localhost:7000/mcp-servers \
  -d '{"action":"add","command":"uvx mcp-filesystem ~/nexusdev"}'

# Check status of all servers
curl http://localhost:7000/mcp-servers/status
```

### About Claude Code Skills

Claude Code skills (`cap-java-test-generator`, `sourcing-developer`, `sourcing-architect`,
`sourcing-reviewer`, `cds-structure-generator`, `fiori-annotations-generator`, etc.) are
**Claude Code agent skills** — they run inside Claude Code's context as specialized prompts
and are **not standalone MCP servers**. They cannot be invoked directly by local LLMs.

To leverage these skills:
- They are available in your Claude Code sessions via `/skill-name` commands
- The pipeline's `expert-llm` (Claude via hai) can potentially invoke them indirectly
  if given instructions that align with what those skills do
- Future: the `code_reviewer` agent (which uses `expert-llm`) could be enhanced to
  invoke specific skills via the `claude --print` subprocess pattern

### MCP Protocol — Correct stdio Handshake

MCP stdio servers require a 3-step handshake before any tool call. Skipping any step
causes the server to ignore or reject the request:

```
client → initialize        (JSON-RPC id=0, includes protocolVersion + clientInfo)
server → initialize result (returns server capabilities)
client → notifications/initialized  (notification, no id — signals handshake complete)
client → tools/list OR tools/call   (now valid)
server → response
```

All messages are newline-delimited JSON on stdin. The pipeline sends them as a single
`subprocess.run` call with all messages concatenated:

```python
input_data = init_msg + "\n" + initialized_notif + "\n" + tool_msg + "\n"
result = subprocess.run(cmd, input=input_data, capture_output=True, ...)
# Parse all JSON lines from stdout — find the one with id=1 (our tool request)
```

### uvx PATH Resolution

`uvx` is installed via Homebrew at `/opt/homebrew/bin/uvx`. When the pipeline runs
inside a Python venv, `subprocess` may not inherit the full shell PATH, causing
`FileNotFoundError: uvx`.

`tools/mcp_tools.py` uses `shutil.which("uvx")` to resolve the executable to its full
path before calling subprocess:

```python
def _resolve_cmd(server: dict) -> list[str]:
    parts = shlex.split(server["command"]) + server.get("args", [])  # or split if stored as single string
    full_exe = shutil.which(parts[0])   # finds /opt/homebrew/bin/uvx
    if full_exe:
        parts[0] = full_exe
    return parts
```

**Command storage format:** commands are always stored split into `command` + `args`:
- ✅ `{"command": "uvx", "args": ["--from", "git+...", "server-name"]}`
- ❌ `{"command": "uvx --from git+..."}` (legacy, auto-fixed on load)

The `add` endpoint uses `shlex.split` to correctly parse quoted args when the user
types a full command string in the UI.

### MCP Debug Logging

All MCP activity is written to **`mcpDebug.log`** in the project root as newline-delimited
JSON (always-on, independent of `DEBUG_MODE`). One JSON object per line, ECS-aligned:

```
<project-root>/mcpDebug.log
```

#### Log entry format

```json
{"@timestamp": "2026-07-27T17:23:37.120Z", "event": "list_tools_success", "server": "cap", "transport": "stdio", "tools": ["search_model", "search_docs"], "stdout_lines": 2}
```

#### Events logged

| Event | Trigger |
|-------|---------|
| `server_added` | POST `/mcp-servers` add succeeds |
| `server_add_conflict` | add rejected — name already exists (409) |
| `server_add_error` | add rejected — could not derive name (400) |
| `server_removed` | remove action |
| `server_toggled` | enable/disable toggle |
| `server_updated` | update command action |
| `resolve_cmd` | executable resolved successfully |
| `resolve_cmd_fallback` | `shutil.which` failed; found via nvm/Homebrew search |
| `resolve_cmd_not_found` | executable not found anywhere |
| `list_tools_start` | `list_mcp_tools()` called |
| `list_tools_stdio_spawn` | subprocess about to launch for stdio server |
| `list_tools_success` | tools returned successfully |
| `list_tools_error` | non-2xx HTTP or non-zero subprocess exit |
| `list_tools_bad_exit` | subprocess exited non-zero |
| `list_tools_empty_response` | subprocess returned no stdout |
| `list_tools_timeout` | subprocess exceeded timeout |
| `list_tools_not_found` | executable not found (FileNotFoundError) |
| `list_tools_exception` | unexpected exception |
| `tool_call_start` | `call_mcp_tool()` called |
| `tool_call_stdio_spawn` | stdio subprocess about to launch |
| `tool_call_success` | tool result received |
| `tool_call_stdio_bad_exit` | bad exit code or empty stdout |
| `tool_call_timeout` | subprocess timed out |
| `tool_call_exception` | unexpected exception |
| `tool_call_http_send` | HTTP POST about to be sent |
| `tool_call_http_error` | non-2xx HTTP response |
| `tool_call_no_result` | response parsed but no content found |
| `gather_context_start` | agent calling `gather_mcp_context()` |
| `gather_context_done` | gather complete; includes `servers_with_results` count |

#### Tailing the log

```bash
# live tail, pretty-print each JSON line
tail -f mcpDebug.log | python3 -c "
import sys, json
for line in sys.stdin:
    try: print(json.dumps(json.loads(line), indent=2))
    except: print(line, end='')
"

# filter to a specific server
grep '"server": "cap"' mcpDebug.log | tail -20

# show only errors/failures
grep -E '"event": ".*error|.*timeout|.*not_found|.*conflict|.*bad_exit"' mcpDebug.log
```

#### Implementation

Logger is defined at the top of `tools/mcp_tools.py` as `_mcp_logger` — a standard
`logging.FileHandler` always writing to `mcpDebug.log`, separate from the pipeline's
`debug.log` (which requires `DEBUG_MODE=true`). The `_mlog(event, server, **kwargs)`
helper writes one JSON-line entry per call.

The SAP Jira MCP server (`https://mcp.jira.tools.sap/mcp`) is already configured in
your Claude Code setup. To add it to the pipeline:

1. Open `🔌 MCP` panel in the topbar
2. Select **HTTP URL** tab
3. Enter: `https://mcp.jira.tools.sap/mcp`
4. Click **+ Add Server** → name auto-set to `jira`
5. Click **Test** to verify connectivity

The server requires authentication — if it shows "unreachable", it may need auth headers
(Bearer token) which can be added via the API:
```bash
curl -X POST http://localhost:7000/mcp-servers \
  -d '{"action":"add","url":"https://mcp.jira.tools.sap/mcp","name":"sap-jira","headers":{"Authorization":"Bearer YOUR_TOKEN"}}'
```

---

## Agent Reliability & Memory (2026-07-28)

### Code Worker — Delimiter Output Format

The previous JSON-based output format for `code_worker` caused consistent parse failures:

```
JSON parse failed: Unterminated string starting at: line 6 column 18
```

**Root cause:** LLMs embed multi-line file content inside JSON string values, routinely
producing unescaped newlines, quotes, and backslashes — making `json.loads()` fail.

**Fix:** `code_worker._SYSTEM` now instructs the LLM to use a delimiter format:

```
===FILE: relative/path/to/File.java===
full file content — newlines, quotes, backslashes all OK
===END FILE===

===SUMMARY===
what was implemented
===END SUMMARY===
```

`_parse_delimiter_response(text)` uses `re.finditer` on `===FILE:...===END FILE===` blocks.
JSON is kept as a fallback for models that still output it.

The inner checkstyle self-correction loop also uses the delimiter format.

---

### Guidelines Coverage — All Agents

Project guidelines (uploaded via the modal) are now injected into **every** LLM-calling
agent, not just `code_worker`, `feasibility_scanner`, and `task_planner`:

| Agent | Guidelines injected? |
|---|---|
| `plain_text_input` | ✅ |
| `jira_parser` | ✅ |
| `feasibility_scanner` | ✅ |
| `task_planner` | ✅ |
| `code_worker` | ✅ |
| `test_agent` | ✅ |
| `overseer` | ✅ |
| `code_reviewer` | ✅ |
| `review_implementer` | ✅ |

Pattern used in each agent's prompt:
```python
{f"Project guidelines (MUST follow):{chr(10)}{state.get('guidelines', '')}" if state.get('guidelines') else ""}
```

---

### Pipeline Memory — `~/.localagent/`

The pipeline now maintains persistent session files for cross-run context and auditability.

#### Cross-platform path

```python
# tools/context_tools.py
def _localagent_root() -> Path:
    if platform.system() == "Windows":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        return base / "localagent"       # C:\Users\<user>\AppData\Local\localagent
    return Path.home() / ".localagent"  # /Users/<user>/.localagent
```

On Windows: `%LOCALAPPDATA%\localagent\` (idiomatic app data location).
On macOS/Linux: `~/.localagent/` (dotfile convention).

#### Folder structure

```
~/.localagent/
  global-context.md            — user-maintained cross-project knowledge (like CLAUDE.md)
                                  injected into feasibility_scanner, task_planner,
                                  code_worker, code_reviewer at runtime
  <pipeline-id>/
    requirements.md            — ACs + subtasks (written by plain_text_input / jira_parser)
    plan.md                    — task planner assignments per repo (written after each plan)
    guidelines.md              — merged guidelines for this run (written at start)
    overseer_review.md         — overseer notes, appended after each iteration
    expert_review.md           — code reviewer MUST/SHOULD comments
```

All writes are fire-and-forget (wrapped in `try/except`) — never block the pipeline.

#### Global Context in Advanced Settings

The **Global Context** widget in ⚙ Config → Advanced tab allows:
- **Upload** a `.md` file → saved to `~/.localagent/global-context.md`
- **Download** the current file
- **Preview** first 1000 characters inline

Endpoints:
- `GET /global-context` — returns `{content, path}`
- `POST /global-context/upload` — saves uploaded file
- `GET /global-context/download` — serves file as download attachment

#### Session restore

When restoring a pipeline from history, the `~/.localagent/<pid>/` folder contains
a complete snapshot of requirements, plan, overseer feedback, and review comments —
useful for understanding what happened in a past run without re-reading raw logs.

---

### test_agent — Skip Non-Java Repos

`test_agent` previously ran `mvn test` unconditionally on all repos including `documents`
(which has no `srv/pom.xml`), causing Maven failures every time.

Fix: check for `srv/pom.xml` before writing tests or running Maven:
```python
if not (Path(worktree_path) / "srv" / "pom.xml").exists():
    return {"test_results": {repo: {"passed": True, "output": "skipped — not a Java project"}}, ...}
```

---

## MCP HTTP Auth — OAuth 2.0 PKCE Flow (2026-07-28)

### Problem

HTTP MCP servers like `https://mcp.jira.tools.sap/mcp` use OAuth 2.0 with PKCE
(Proof Key for Code Exchange) for authentication. A simple static Bearer token
expires after a short period. The server returns:

```
HTTP 401
WWW-Authenticate: Bearer realm="mcp",
  authorization_uri="https://mcp.jira.tools.sap/authorize",
  token_uri="https://mcp.jira.tools.sap/token",
  resource_metadata="https://mcp.jira.tools.sap/.well-known/oauth-protected-resource"
```

### OAuth Flow

```
User clicks 🔑 Authenticate via Browser
        ↓
GET /mcp-servers/{name}/auth-url
  - POSTs to MCP server to get 401 + WWW-Authenticate header
  - Parses authorization_uri and token_uri
  - Discovers token endpoint from /.well-known/oauth-authorization-server if needed
  - Generates PKCE: code_verifier (random), code_challenge (SHA256 of verifier)
  - Stores {code_verifier, server_name, token_endpoint, expires_at} in _oauth_state[state]
  - Returns full auth URL with PKCE params
        ↓
Browser opens: https://mcp.jira.tools.sap/authorize?
    response_type=code&client_id=hybrid-agent-pipeline
    &redirect_uri=http://localhost:7000/mcp-oauth-callback
    &scope=mcp&state=<random>&code_challenge=<S256>&code_challenge_method=S256
        ↓
User authenticates in browser (SSO / Jira login)
        ↓
Browser redirected to: http://localhost:7000/mcp-oauth-callback?code=...&state=...
        ↓
GET /mcp-oauth-callback
  - Looks up PKCE state by `state` param (10 min TTL)
  - POSTs code + code_verifier to token_endpoint
  - Receives: access_token, refresh_token, expires_in
  - Saves Bearer token to server's headers in DB
  - Saves oauth_refresh_token, oauth_expires_at, oauth_token_endpoint to server entry
  - Re-enables the server (enabled=True)
  - Returns HTML success page that postMessages to parent window
        ↓
UI receives postMessage({type: 'mcp-auth-success', server: name})
  → auto-calls testMcpServer(name) → server shows green ✓ live
```

### Token Auto-Refresh

`_try_refresh_token(server)` in `tools/mcp_tools.py` is called at the start of
every `list_mcp_tools` and `_call_mcp_http` invocation:

```python
def _try_refresh_token(server: dict) -> bool:
    # Skip if token still valid (>5 min remaining)
    if time.time() < server.get("oauth_expires_at", 0) - 300:
        return False
    # POST refresh_token to token_endpoint
    # Updates server headers + persists to DB on success
```

- Refreshes **silently** 5 minutes before expiry — no user action needed
- Persists the new token and new `refresh_token` to DB immediately
- Logs `oauth_token_refreshed` / `oauth_refresh_failed` to `mcpDebug.log`
- If refresh fails (server revoked token), next test will show 401 and the
  `🔑 Authenticate via Browser` button reappears

### SSE Response Parsing

The sap-jira MCP server returns **Server-Sent Events** format instead of plain JSON:

```
event: message
data: {"jsonrpc":"2.0","id":1,"result":{"tools":[...]}}
```

Both `list_mcp_tools` and `_call_mcp_http` now detect the response format:
- `Content-Type: text/event-stream` → parse `data:` lines
- Plain JSON → `json.loads` directly
- Fallback: scan all lines for `data:` prefix regardless of Content-Type

### Accept Header

All HTTP MCP requests now send:
```
Accept: application/json, text/event-stream
```
Previously only `application/json` was sent, causing HTTP 406 from servers
that exclusively speak SSE.

### New Server Default: disabled Until Tested

New MCP servers are added with `enabled: false`. The UI auto-calls
`GET /mcp-servers/test?name=<server>` immediately after add — the server
is only enabled if the first test passes. This prevents the pipeline's
agents from using unconfigured or broken MCP servers.

### Single-Server Test Endpoint

`GET /mcp-servers/test?name=<server>` — tests exactly one server without
affecting any others. Used by the individual Test button and auto-test on add.

`GET /mcp-servers/status?force=true` — tests ALL servers in **parallel**
(`asyncio.gather`) regardless of enabled state. Used by the Test All button.
Previously serial; now wall-clock = slowest single server.

---

## LLM Clarification Questions at Human Gates (2026-07-29)

### Context

At all three human-review gates, the LLM may have genuine uncertainties it cannot
resolve from context alone. Rather than proceeding with wrong assumptions (placeholder
file paths, misunderstood scope), agents now surface up to **5 clarifying questions
per gate** — the same pattern as Claude Code's interactive clarification flow.

### Three gates where questions appear

| Gate | Agent | Example questions |
|---|---|---|
| Requirements approval | `plain_text_input`, `jira_parser` | "Should this produce code changes or just a documentation report?" |
| Plan approval | `task_planner` | "Where should the design document be created in sourcing-event-service?" |

### Question structure

```python
{
  "id": "plan_q0",
  "stage": "requirements|plan",
  "question": "Where should 'PIR design doc' be created in sourcing-event-service?",
  "suggestions": [
    {"label": "docs/design/pir-design.md", "value": "docs/design/pir-design.md"},
    {"label": "docs/pir/design.md",        "value": "docs/pir/design.md"},
  ],
  "allows_custom": True,
  "user_answer": None,
  "context": "files_to_create in sourcing-event-service",
  "_repo": "sourcing-event-service",          # plan questions only
  "_original_path": "UNKNOWN:design doc",     # for path replacement
}
```

### How questions are generated

**Requirements agents** (`plain_text_input.py`, `jira_parser.py`):
Updated `_SYSTEM` prompts instruct the LLM to emit a `"questions"` array (max 5)
alongside the JSON output when scope or approach is genuinely ambiguous. Questions
are stored in `state.requirements_questions`.

**Task planner** (`task_planner.py`):
1. LLM is instructed to use `"UNKNOWN:<description>"` sentinel in `files_to_create`
   when exact path is unknown
2. Post-processing scans all `files_to_create` for: `path/to/` prefix, `<ClassName>`
   placeholders, `UNKNOWN:` sentinel
3. For each uncertain path, `_suggest_paths(repo, desc)` scans existing repo
   directory structure and suggests up to 2 paths based on similar files
4. Questions are stored in `state.plan_questions`

### UI flow

Questions render above the feedback box in each approval panel:

```
┌─────────────────────────────────────────────────────────────┐
│ 💬 1 clarification needed               Skip all →          │
├─────────────────────────────────────────────────────────────┤
│ Where should 'design doc' be created?                       │
│                                                             │
│ ○ docs/design/pir-design.md    (suggested)                  │
│ ○ docs/pir/design.md           (suggested)                  │
│ ○ Custom: [__________________________]                      │
└─────────────────────────────────────────────────────────────┘
```

- **Approve button is disabled** until all questions answered or "Skip all" clicked
- "Skip all" proceeds with LLM's original guesses
- Each answered card gets a green left border
- Answers stored client-side in `_questionAnswers[pid]`

### How answers are applied

**Requirements questions**: answers are injected into `approval_feedback` as
structured Q&A text, triggering the existing reparse loop with the clarifications
as additional context.

**Plan questions**: answers are sent to `POST /pipeline/{pid}/approve-plan` in
`{answers: {questionId: value}}`. The `/approve-plan` endpoint replaces uncertain
paths (`UNKNOWN:design doc`) in `worker_assignments` with the user's chosen path
before workers start.

### `_is_uncertain_path` detection patterns

```python
_UNCERTAIN_PATH_RE = re.compile(
    r'^path/to/|^/path/|<[^>]+>|^UNKNOWN:|your[-_]?\w+\.', re.I
)
```

Catches: `path/to/file.md`, `<ClassName>.java`, `UNKNOWN:design doc`,
`yourFeature.md` but NOT real paths like `srv/src/main/java/Handler.java`.

---

## LLM Usage by Stage

Each pipeline stage is categorised by whether it calls an LLM, and which model alias it uses.

### Stages that call LLMs

| Stage | Agent file | LLM alias | Current model | Notes |
|---|---|---|---|---|
| Parser (Jira) | `jira_parser.py` | `planning-llm` | qwen2.5-coder:14b (Ollama) | Extracts summary, ACs, subtasks, questions |
| Parser (text) | `plain_text_input.py` | `planning-llm` | qwen2.5-coder:14b | Parses free-text requirements |
| Feasibility | `feasibility_scanner.py` | `planning-llm` | qwen2.5-coder:14b | Assesses feasibility, identifies files |
| Planner | `task_planner.py` | `planning-llm` | qwen2.5-coder:14b | Produces per-repo implementation plan |
| Workers | `code_worker.py` | `coding-llm` | Devstral-Small-2507 (MLX) | Multi-file code generation; also runs inline checkstyle correction loops |
| Tests | `test_agent.py` | `planning-llm` | qwen2.5-coder:14b | Writes JUnit 5 tests |
| Overseer | `overseer.py` | `expert-llm` ☁ | Claude via hai proxy | Quality gate — evaluates against ACs, scores, rework or pass |
| Review | `code_reviewer.py` | `expert-llm` ☁ | Claude via hai proxy | Structured code review (MUST/SHOULD/NIT) |
| Apply | `review_implementer.py` | `coding-llm` | Devstral-Small-2507 (MLX) | Applies review comments to files |

### Stages with NO LLM call

`input_router`, `requirements_approval`, `planning_approval`, `start_workers`,
`checkstyle_after_code`, `checkstyle_after_tests`, `checkstyle_after_review`,
`coverage_checker`, `final_gate`

These nodes are pure routing/gating logic with no model invocation.

### Token tracking

Token counters in the UI reflect this split:

| Counter | Colour | What it counts |
|---|---|---|
| 🖥 Local | accent blue | `planning-llm` + `coding-llm` calls — all 7 stages above that use local models |
| ☁ Expert | info blue | `expert-llm` calls only — `overseer` + `code_reviewer` (2 stages, cloud Claude) |

Both counters accumulate across the full pipeline run and are persisted to
`~/.localagent/<pid>/metadata.json` as `local_input_tokens`, `local_output_tokens`,
`expert_input_tokens`, `expert_output_tokens`.

---

## Pro Config Tab — Per-Stage LLM Selection (2026-08-04)

### Context

All agent LLM aliases were previously hardcoded at module load time. The Pro tab
lets users switch any stage between local and cloud (Expert/Claude) at runtime
without editing code. Changes persist in `sessions.db` and survive restarts.

### Stage → Agent → Default mapping

| Pro Tab Stage | Agents | Default | Local model | Expert model |
|---|---|---|---|---|
| Planner | `feasibility_scanner`, `task_planner` | local | planning-llm | expert-llm |
| Worker | `code_worker` | local | coding-llm | expert-llm |
| Tester | `test_agent` | local | planning-llm | expert-llm |
| Overseer | `overseer` | expert | planning-llm | expert-llm |
| Reviewer | `code_reviewer`, `review_implementer` | expert | coding-llm | expert-llm |

### Configuration keys

5 keys stored in `app_config` table: `STAGE_LLM_PLANNER`, `STAGE_LLM_WORKER`,
`STAGE_LLM_TESTER`, `STAGE_LLM_OVERSEER`, `STAGE_LLM_REVIEWER`.
Values: `"local"` or `"expert"`. Seeded from `.env` on first run (INSERT OR IGNORE).

### `config.py` — `get_stage_llm(stage)`

```python
def get_stage_llm(stage: str) -> str:
    # Returns "expert-llm" when stage configured to cloud, else the stage's local alias
```

### Agent changes

All 7 LLM-calling agents now resolve their model at call time in `run()`:
```python
llm_alias = get_stage_llm_alias("planner")   # from debug_logger, reads DB
llm = get_stage_llm_client("planner")         # returns ChatOpenAI instance
log.append(f"... using {llm_alias}")
dbg(log, pid, "agent", "llm_resolved", alias=llm_alias, stage="planner")
```

### Token counter alignment

`token_update_for_stage(state, stage, in_tok, out_tok)` routes token counts to
the correct counter based on runtime choice:
- Expert LLM → `expert_input/output_tokens`
- Local LLM → `total_input/output_tokens`

This ensures the dual token counter in the UI always shows accurate local vs cloud split
regardless of which stages were switched.

### Overseer special case

When `STAGE_LLM_OVERSEER == "expert"`, quality threshold comparison is skipped —
the expert LLM score is treated as authoritative. A score ≥ 0.5 → done, < 0.5 →
rework (up to MAX_OVERSEER_ITERATIONS), then escalate.

### Dynamic model names in Pro tab

`GET /models` returns current model names from `MODEL_CONFIG` with provider prefix
stripped (`ollama/qwen2.5-coder:14b` → `qwen2.5-coder:14b`). The Pro tab fetches
this on panel open so labels always reflect the current `litellm.yaml` configuration.

### Live log visibility

Each agent logs its resolved LLM at run time:
```
[22:15:03] feasibility_scanner: using expert-llm
```
Also emits `llm_resolved` debug event to `debug.log` for Kibana analysis.

---

## System Stats Sparklines in Topbar (2026-08-04)

Two small live sparkline graphs sit immediately left of the `+ New Task` button,
showing real-time CPU and Memory usage. Same height/width as the button (32×48px canvas).

### Color coding

| Range | Color | Hex |
|---|---|---|
| ≤ 50% | Green | `#22c55e` |
| 51–85% | Amber/Yellow | `#f59e0b` |
| > 85% | Dark Orange | `#f97316` |

### Backend — `GET /system/stats`

```python
@app.get("/system/stats")
async def system_stats():
    import psutil
    return {"cpu": psutil.cpu_percent(interval=None), "memory": psutil.virtual_memory().percent}
```

Uses `psutil>=5.9` — fully cross-platform (macOS, Windows, Linux). The `cpu_percent(interval=None)`
call is non-blocking; it returns the delta since the previous call. A warm-up call in the
`lifespan` startup ensures the first reading is valid on all platforms.

### Frontend — Canvas sparklines

`_drawSparkline(canvasId, history, label)` draws a filled area chart on a `<canvas>` element.
History ring buffer stores last 20 data points. Polled every 2 seconds via `_pollSystemStats()`.

Label format: `CPU 28%` / `MEM 60%` — drawn top-right of each canvas in the current color.

---

## Modular Agent Architecture

All 16 pipeline agents inherit from `AbstractAgent` and are registered via the `@register_agent`
decorator. The graph loader resolves nodes through `AgentRegistry` first, falling back to
dotpath import for non-agent nodes (e.g., `start_workers` passthrough).

### AbstractAgent Contract (`src/agents/baseAgent.py`)

```python
class AbstractAgent(ABC):
    name: ClassVar[str]              # graph.yaml node name
    stage: ClassVar[str]             # LLM stage for config lookup
    required_tools: ClassVar[list]   # validated at registration

    def execute(self, state: dict) -> dict: ...   # synchronous
    def _get_llm(self) -> CachedLLMClient: ...    # semantic cache integrated
    def _get_llm_alias(self) -> str: ...          # resolved from DB at call time
    def _log(self, message: str) -> str: ...      # formatted log line
    def _dbg(self, log, pid, action, **kw): ...   # structured debug entry
    def _reasoning(self, summary: str) -> str: ... # [REASONING] UI line
    def _parse_json(self, text: str) -> dict: ... # consolidated JSON parser
    def _parse_delimiter(self, text: str) -> dict: ... # ===FILE:=== format
    def _track_tokens(self, response, state) -> dict: ... # token accounting
```

### Agent Categories

```
src/agents/
├── ingestion/    InputRouterAgent, JiraParserAgent, PlainTextInputAgent
├── planning/     RequirementsApprovalAgent, PlanningApprovalAgent,
│                 FeasibilityScannerAgent, TaskPlannerAgent
├── execution/    CheckstyleCheckerAgent, CodeWorkerAgent, FileHandlerAgent,
│                 ReviewImplementerAgent, TestRunnerAgent
└── audit/        OverseerAgent, CoverageCheckerAgent,
                  CodeReviewerAgent, FinalGateAgent
```

### Graph Resolution Order

```python
# src/core/graph_loader.py
for node in cfg["nodes"]:
    if AgentRegistry.has(node_name):
        graph.add_node(node_name, agent_instance.execute)  # registry path
    else:
        graph.add_node(node_name, _load(node["function"]))  # dotpath fallback
```

### Backward Compatibility

All `pipeline/agents/*.py` files are thin shims (7 lines) that delegate to `src/agents/`:
```python
from src.agents.<category>.<name> import <Name>Agent, decide  # + routing functions
_agent = <Name>Agent()
def run(state: dict) -> dict:
    return _agent.execute(state)
```

---

## Tool Architecture

All 7 tools inherit from `AbstractTool` and are registered via `@register_tool`.

### AbstractTool Contract (`src/tools/baseTool.py`)

```python
class AbstractTool(ABC):
    name: ClassVar[str]

    def execute(self, **kwargs) -> Any: ...              # synchronous
    def execute_with_retry(self, max_retries=2, **kw): ... # linear backoff
    def _run_subprocess(self, cmd, cwd, timeout) -> CompletedProcess: ...
    def validate_input(self, **kwargs) -> None: ...
```

- `_run_subprocess()` raises `ToolError` on timeout, missing executable, or failure
- All tools are synchronous (matching Phase 0 decision for agents)
- `execute_with_retry()` provides automatic retry with linear backoff

### Tool Registry

```
src/tools/
├── build_tools.py       BuildTools         — Maven test/compile/checkstyle, H2 schema
├── web_tools.py         WebSearchTool      — DuckDuckGo context search
├── git_tools.py         GitTools           — worktree management, diff, commit
├── filesystem_tools.py  FilesystemTools    — file read, grep, @-ref expansion
├── context_tools.py     ContextTools       — session files, global context, tokens
├── jira_mcp.py          JiraMcpTool        — Jira fetch/search/update (MCP + REST)
└── mcp_tools.py         McpTools           — MCP server management, tool calls
```

All `tools/*.py` files are thin shims re-exporting from `src/tools/`.

---

## Updated Directory Structure

```
hybrid-agent-pipeline/
├── main.py                  ← FastAPI server (uses src.core.graph_loader)
├── graph.yaml               ← pipeline topology
├── config.py                ← constants (MODEL_CONFIG, LOCAL_DEV_REPOS, etc.)
├── requirements.txt
├── .env.example
│
├── config/
│   ├── litellm.yaml         ← LiteLLM model routing
│   └── continue-config.yaml ← VS Code Continue extension config
│
├── src/
│   ├── agents/              ← all 16 agents (AbstractAgent subclasses)
│   ├── tools/               ← all 7 tools (AbstractTool subclasses)
│   ├── core/                ← graph_loader, registry, baseConfig, exceptions, state
│   ├── cache/               ← semantic_cache (FAISS), config_cache (TTL)
│   ├── db/                  ← connection pool, schema, migrations
│   ├── server/              ← route modules (parallel to main.py, not yet active)
│   └── utils/               ← formatting, logger, time_helpers
│
├── pipeline/                ← thin shims delegating to src/agents/
├── tools/                   ← thin shims delegating to src/tools/
│
├── tests/                   ← automated test suite
├── scripts/                 ← startup, shutdown, test runner scripts
├── docs/                    ← all documentation (design, tech-debt, research, workLog)
├── ui/                      ← vanilla JS frontend (app.js + index.html)
└── guidelines/              ← project-specific guidelines (uploaded via UI)
```

---

## Testing Framework

### Test Runner

```bash
./scripts/run_tests.sh              # run all tests (isolated venv)
./scripts/run_tests.sh -v           # verbose output
./scripts/run_tests.sh -k cache     # filter by name
./scripts/run_tests.sh --tb=long    # full tracebacks
```

The script creates a temporary `.venv-test`, installs all dependencies + pytest,
runs tests, then deletes the venv. No pollution of the development environment.

### Test File Naming Convention

| Pattern | Location | Purpose |
|---------|----------|---------|
| `tests/test_<module>.py` | `tests/` directory | Unit/integration tests for a specific module |
| `tests/test_structural.py` | `tests/` | Graph wiring + import verification |

**Naming rules:**
- All test files: `test_<descriptive_name>.py`
- All test functions: `test_<what_is_being_tested>()`
- Test classes (if grouping): `TestClassName`
- Fixtures/mocks: use `unittest.mock.patch` + `MagicMock`

### Current Test Files

| File | Tests | What it verifies |
|------|-------|-----------------|
| `test_structural.py` | 5 | AgentRegistry, graph build, routing functions, fallback agents |
| `test_cache.py` | 3 | Semantic cache scoping (cross-scope isolation, same-scope hits) |
| `test_registry.py` | — | AgentRegistry/ToolRegistry registration and lookup |
| `test_state.py` | — | Pipeline state validation |
| `test_jira_parser_feedback.py` | 3 | Jira parser feedback loop fix (approval_feedback consumed) |

### Adding a New Test

```python
# tests/test_my_feature.py
from unittest.mock import patch, MagicMock

def test_my_feature_does_something():
    """Clear description of what is being tested."""
    # Arrange
    agent = MyAgent()
    state = {"pipeline_id": "test", ...}

    # Mock external dependencies
    with patch("src.agents.category.my_agent.external_call") as mock:
        mock.return_value = expected_value

        # Act
        result = agent.execute(state)

        # Assert
        assert result["key"] == expected
```

### Test Dependencies

Tests use only `pytest` + `unittest.mock` (stdlib). No additional test frameworks needed.
The test runner installs pytest automatically into the isolated test venv.

---

## Naming Conventions

| Type | File name | Class name | Registration |
|------|-----------|------------|--------------|
| Agent | `src/agents/<category>/<name>.py` | `<Name>Agent` | `@register_agent("<graph_yaml_name>")` |
| Tool | `src/tools/<name>.py` | `<Name>Tool` or `<Name>Tools` | `@register_tool("<name>")` |
| Base class | `base<Type>.py` | `Abstract<Type>` | — |
| Test file | `tests/test_<module>.py` | — | — |
| Shim | `pipeline/agents/<name>.py` | — | — |

**Agent class naming:** `<FunctionDescription>Agent` — e.g., `TestRunnerAgent` (not `TestAgent`),
`CodeWorkerAgent`, `FeasibilityScannerAgent`.

**Graph node names** (in `graph.yaml`) use snake_case: `code_worker`, `test_agent`, `feasibility_scanner`.
