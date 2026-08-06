# Observability Enhancement — Work Plan

> **Branch:** `modularVanillaUI`  
> **Created:** 2026-08-06  
> **Status:** Planned (not started)  
> **Priority:** Medium  
> **Effort:** ~3-4 days across multiple phases

This document is a self-contained continuation prompt for implementing comprehensive
observability across the pipeline. It covers backend instrumentation, a dedicated
observability UI page, and integration with external monitoring tools.

---

## Current Observability State

| Layer | Mechanism | Output | Always-on? |
|-------|-----------|--------|------------|
| Live UI log | `log_events` streamed via SSE | Browser real-time | ✅ |
| Structured debug log | JSON-lines (ECS-aligned) | `debug.log` | Only when `DEBUG_MODE=true` |
| MCP debug log | JSON-lines | `mcpDebug.log` | ✅ |
| Token tracking | Per-stage counters in state | `metadata.json` + UI pill | ✅ |
| System stats | CPU + memory (psutil) | UI sparklines | ✅ |
| Session persistence | Full state + logs | `sessions.db` + `~/.localagent/` | ✅ |
| LLM resolution | Each agent logs model used | `debug.log` + UI log | ✅ |
| [REASONING] tags | Visible reasoning summaries | UI log stream | ✅ |
| Cache stats | Hit/miss counts | `GET /cache/stats` | ✅ |

### What's missing:

- No per-agent execution timing (duration per node)
- No end-to-end pipeline latency breakdown
- No cost estimation (tokens × price)
- No OpenTelemetry tracing (spans, traces)
- No LangSmith integration (prompt/response inspection)
- No Prometheus metrics (counters, histograms)
- No dedicated observability UI page
- No error rate tracking per agent
- No graph visualization at runtime

---

## Phased Implementation Plan

### Phase O1 — Agent Timing + Observability API (Backend)

**Goal:** Instrument all agents with execution timing and expose via API.

**Changes to `src/agents/baseAgent.py`:**
```python
import time

# Wrap execute() in AbstractAgent or graph_loader:
def _timed_execute(self, state: dict) -> dict:
    t0 = time.monotonic()
    result = self.execute(state)
    duration_ms = int((time.monotonic() - t0) * 1000)
    # Store timing in a module-level collector
    _metrics_collector.record_agent_execution(
        agent=self.name,
        pipeline_id=state.get("pipeline_id", ""),
        duration_ms=duration_ms,
        llm_alias=self._get_llm_alias() if self.stage else None,
    )
    return result
```

**New file: `src/observability/collector.py`:**
```python
from dataclasses import dataclass, field
from collections import defaultdict
import threading

@dataclass
class AgentMetric:
    agent: str
    pipeline_id: str
    duration_ms: int
    llm_alias: str | None
    timestamp: str
    tokens_in: int = 0
    tokens_out: int = 0
    cache_hit: bool = False
    error: str | None = None

class MetricsCollector:
    """Thread-safe in-memory metrics store with ring buffer."""
    def __init__(self, max_entries: int = 1000):
        self._lock = threading.Lock()
        self._entries: list[AgentMetric] = []
        self._max = max_entries

    def record_agent_execution(self, **kwargs) -> None: ...
    def get_pipeline_timeline(self, pipeline_id: str) -> list[AgentMetric]: ...
    def get_agent_stats(self) -> dict: ...  # avg/p95/max per agent
    def get_summary(self) -> dict: ...      # total runs, errors, cache hits
```

**New API endpoints:**
```
GET /observability/timeline/{pid}    → agent execution waterfall for one pipeline
GET /observability/stats             → aggregate stats (avg duration, error rate, cache hit rate)
GET /observability/metrics           → Prometheus-compatible text format (optional)
GET /observability/agents            → per-agent breakdown (calls, avg_ms, errors, tokens)
```

---

### Phase O2 — Observability UI Page

**Goal:** Dedicated page at `http://localhost:7000/ui/observability.html` (or tab in main UI).

**UI Components:**

1. **Pipeline Timeline (waterfall chart)**
   - Horizontal bars per agent, positioned by start time
   - Color-coded by category (ingestion=blue, planning=purple, execution=green, audit=orange)
   - Hover shows: duration, tokens, model used, cache hit
   - Select pipeline from dropdown

2. **Agent Performance Table**
   - Columns: Agent | Calls | Avg ms | P95 ms | Errors | Tokens | Cache hits
   - Sortable by any column
   - Sparkline for last 20 executions per agent

3. **Token Usage Dashboard**
   - Pie chart: local vs expert tokens
   - Bar chart: tokens per agent
   - Running cost estimate (configurable $/token rates)

4. **Cache Effectiveness**
   - Hit rate % (gauge)
   - Hit/miss over time (line chart)
   - Top cached prompts (by hit count)

5. **System Health**
   - CPU/Memory (larger sparklines than topbar)
   - Disk usage for `~/.localagent/` and `sessions.db`
   - Model server status (Ollama, MLX, LiteLLM health)

6. **Error Log**
   - Filterable table of ToolError/AgentError occurrences
   - Stack trace expandable
   - Grouped by agent

**Technology:** Vanilla JS + Canvas (consistent with existing UI). No frameworks.

---

### Phase O3 — LangSmith Integration (Zero-Code)

**Goal:** Enable LangChain's native tracing with one env var.

**Implementation:**
```bash
# .env
LANGCHAIN_TRACING_V2=true
LANGCHAIN_API_KEY=<key>
LANGCHAIN_PROJECT=hybrid-agent-pipeline
```

No code changes needed — LangChain auto-detects these env vars and traces all
`ChatOpenAI.invoke()` calls with full prompt/response/token data.

**What you get:**
- Full prompt → response traces per LLM call
- Token usage per call
- Latency breakdown
- Prompt debugging (see exactly what was sent)
- Run comparison across pipeline versions

**Prerequisite:** LangSmith account (free tier available).

---

### Phase O4 — OpenTelemetry Spans

**Goal:** Distributed tracing with spans per agent, exportable to Jaeger/Zipkin/OTLP.

**New dependency:** `opentelemetry-sdk`, `opentelemetry-exporter-otlp`

**Instrumentation in `src/core/graph_loader.py`:**
```python
from opentelemetry import trace
tracer = trace.get_tracer("pipeline")

# Wrap each agent node:
def _instrumented_execute(agent, state):
    with tracer.start_as_current_span(f"agent.{agent.name}") as span:
        span.set_attribute("pipeline_id", state.get("pipeline_id", ""))
        span.set_attribute("agent.stage", agent.stage)
        span.set_attribute("agent.category", agent.__module__.split(".")[-2])
        result = agent.execute(state)
        span.set_attribute("tokens.input", result.get("total_input_tokens", 0))
        return result
```

**Export targets:**
- Jaeger (local Docker): `docker run -p 16686:16686 jaegertracing/all-in-one`
- Console (dev): `ConsoleSpanExporter` for stdout
- OTLP (production): any OTLP-compatible backend

---

### Phase O5 — Prometheus Metrics

**Goal:** Expose `/metrics` endpoint for Grafana dashboards.

**New dependency:** `prometheus-client`

**Metrics to expose:**
```python
from prometheus_client import Counter, Histogram, Gauge

PIPELINE_RUNS = Counter("pipeline_runs_total", "Total pipeline runs", ["status", "input_mode"])
AGENT_DURATION = Histogram("agent_duration_seconds", "Agent execution time", ["agent", "stage"])
LLM_TOKENS = Counter("llm_tokens_total", "LLM tokens used", ["model", "direction"])
CACHE_HITS = Counter("cache_hits_total", "Semantic cache hits", ["model"])
CACHE_MISSES = Counter("cache_misses_total", "Semantic cache misses", ["model"])
ACTIVE_PIPELINES = Gauge("active_pipelines", "Currently running pipelines")
```

**Endpoint:** `GET /metrics` → Prometheus text format

---

### Phase O6 — Cost Tracking

**Goal:** Per-pipeline cost estimation based on token usage × model pricing.

**Config (in `.env` or DB):**
```
COST_PER_1K_TOKENS_LOCAL=0.0      # local models are free
COST_PER_1K_TOKENS_EXPERT=0.003   # Claude pricing
```

**Implementation:**
- Calculate cost at end of each pipeline run
- Store in `metadata.json` alongside token counts
- Display in observability UI as running total
- Show per-session cost in history panel

---

## File Structure (when complete)

```
src/
├── observability/
│   ├── __init__.py
│   ├── collector.py        — MetricsCollector (in-memory ring buffer)
│   ├── timing.py           — Agent timing decorator/wrapper
│   ├── prometheus.py       — Prometheus metric definitions + /metrics endpoint
│   └── cost.py             — Cost calculation utilities
│
ui/
├── observability.html      — Dedicated observability page
└── modules/
    └── observability.js    — Charts, tables, polling logic
```

---

## Dependencies to Add

```
# requirements.txt (optional — only needed for specific phases)
opentelemetry-sdk>=1.20        # Phase O4
opentelemetry-exporter-otlp    # Phase O4
prometheus-client>=0.20        # Phase O5
```

---

### Phase O7 — Live Graph Visualization

**Goal:** Render the pipeline graph topology in the observability UI with real-time execution state.

**Backend:**
```python
# New endpoint: GET /observability/graph
# Returns the graph topology + current execution state for a pipeline

@app.get("/observability/graph")
async def get_graph_topology(pid: str = None):
    """Return graph nodes, edges, and current execution position."""
    import yaml
    with open("graph.yaml") as f:
        cfg = yaml.safe_load(f)
    
    topology = {
        "nodes": [{"name": n["name"], "category": _categorize(n["name"])} for n in cfg["nodes"]],
        "edges": cfg.get("edges", []) + cfg.get("conditional_edges", []),
    }
    
    # If pipeline_id provided, overlay execution state
    if pid and pid in pipelines:
        state = pipelines[pid]["state"]
        topology["active_node"] = _get_current_node(state)
        topology["completed_nodes"] = _get_completed_nodes(state)
        topology["status"] = state.get("status", "unknown")
    
    return topology
```

**UI rendering options:**

| Option | Pros | Cons |
|--------|------|------|
| **Mermaid.js** (recommended) | Declarative, auto-layout, supports live updates | Requires mermaid.js CDN (~300KB) |
| **Canvas custom** | No dependencies, full control | Complex layout algorithm needed |
| **SVG + dagre** | Good layout, lightweight | dagre.js dependency |

**Mermaid approach (simplest):**
```javascript
// Generate Mermaid graph definition from topology JSON
function renderGraph(topology) {
    let mermaid = "graph TD\n";
    for (const node of topology.nodes) {
        const style = node.name === topology.active_node ? ":::active" : 
                      topology.completed_nodes?.includes(node.name) ? ":::done" : "";
        mermaid += `    ${node.name}${style}\n`;
    }
    for (const edge of topology.edges) {
        if (edge.to) mermaid += `    ${edge.from} --> ${edge.to}\n`;
    }
    // Render with mermaid.js
    document.getElementById("graph-container").innerHTML = mermaid;
    mermaid.init();
}
```

**Visual features:**
- Nodes color-coded by category (ingestion, planning, execution, audit)
- Active node pulses/glows (CSS animation)
- Completed nodes show green checkmark
- Conditional edges shown as dashed lines with labels
- Retry loops visible as back-edges
- Parallel fan-out shown as fork/join
- Click node → shows last execution timing + tokens

**Live updates:** Poll `/observability/graph?pid=<active>` every 2s during pipeline execution.

---

## Implementation Order (recommended)

| Phase | Effort | Depends on | Value |
|-------|--------|-----------|-------|
| O1 — Agent timing + API | 0.5 day | Nothing | Foundation for all other phases |
| O2 — Observability UI | 1-2 days | O1 | Visual debugging, performance insight |
| O3 — LangSmith | 5 min | Nothing | Zero-code, immediate prompt debugging |
| O4 — OpenTelemetry | 0.5 day | O1 | Distributed tracing, Jaeger integration |
| O5 — Prometheus | 0.5 day | O1 | Grafana dashboards, alerting |
| O6 — Cost tracking | 0.5 day | O1 | Budget visibility |
| O7 — Graph visualization | 0.5 day | O2 | Live topology view with execution state |

**Start with O3 (free, zero-code) + O1 (foundation), then O2 (UI), then O7 (graph viz).**

---

## Ground Rules

1. All observability is **opt-in** — disabled by default, no performance impact when off
2. Metrics collector uses a **ring buffer** (max 1000 entries) — no unbounded memory growth
3. UI page is **standalone** — works without external tools (Jaeger, Grafana not required)
4. OpenTelemetry and Prometheus are **optional dependencies** — pipeline works without them
5. Cost tracking uses **configurable rates** — not hardcoded to any provider's pricing

---

*Created: 2026-08-06 02:26 IST*