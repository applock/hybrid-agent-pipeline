"""
Builds a LangGraph StateGraph from graph.yaml at startup.

This is the new version that resolves nodes through AgentRegistry
when available, falling back to importlib for backward compatibility
during migration.

Uses AsyncSqliteSaver for persistent checkpointing (survives restarts).
Must be called from an async context (e.g., FastAPI lifespan).
"""
import importlib
import os
import time as _time
from pathlib import Path
from typing import Any

import aiosqlite
import yaml
from langgraph.graph import StateGraph, END
from langgraph.types import Send
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from src.core.registry import AgentRegistry


def _load(dotpath: str) -> Any:
    """Import a Python object by dotted path, e.g. 'src.agents.ingestion.jira_parser.run'."""
    module_path, attr = dotpath.rsplit(".", 1)
    module = importlib.import_module(module_path)
    return getattr(module, attr)


# ── Stage I/O instrumentation ─────────────────────────────────────────────────

# Global sequence counter — incremented per node execution across the pipeline
_seq_counter: list[int] = [0]


def _summarize_input(state: dict, stage: str) -> dict:
    """Build a compact input summary for the stage snapshot (avoids storing full state)."""
    summary: dict[str, Any] = {}
    # Common fields
    if state.get("pipeline_id"):
        summary["pipeline_id"] = state["pipeline_id"]
    if state.get("current_repo"):
        summary["repo"] = state["current_repo"]
    # Stage-specific summaries
    if stage in ("task_planner", "feasibility_scanner"):
        report = state.get("feasibility_report", {})
        feasible = report.get("feasible_subtasks", [])
        summary["feasible_count"] = len(feasible)
        summary["repos"] = list(state.get("worker_assignments", {}).keys()) or []
    elif stage in ("code_worker", "test_agent"):
        summary["repo"] = state.get("current_repo", "")
        task = state.get("current_task", {})
        summary["files_to_modify"] = len(task.get("files_to_modify", []))
        summary["files_to_create"] = len(task.get("files_to_create", []))
    elif stage == "overseer":
        summary["quality_score"] = state.get("quality_score", 0)
        summary["iteration"] = state.get("iteration_count", 0)
    elif stage in ("jira_parser", "plain_text_input"):
        summary["input_mode"] = state.get("input_mode", "")
    return summary


def _summarize_output(result: dict, stage: str) -> dict:
    """Build a compact output summary for the stage snapshot."""
    if not result or not isinstance(result, dict):
        return {}
    summary: dict[str, Any] = {}
    # Capture key output fields without the full log_events list
    for key in ("worker_assignments", "plan_reasoning", "plan_questions",
                "quality_score", "overseer_notes", "status", "checkstyle_pass",
                "coverage_report", "code_review_comments"):
        if key in result:
            val = result[key]
            # Truncate large string values
            if isinstance(val, str) and len(val) > 500:
                summary[key] = val[:500] + "..."
            elif isinstance(val, dict) and key == "worker_assignments":
                summary[key] = {k: {"files": len(v.get("files_to_modify", []) + v.get("files_to_create", []))}
                                for k, v in val.items()} if val else {}
            else:
                summary[key] = val
    return summary


def _instrumented_node(name: str, fn):
    """Wrap a node function to capture stage I/O snapshots automatically."""

    def wrapper(state):
        from src.tools.context_tools import write_stage_snapshot

        _seq_counter[0] += 1
        seq = _seq_counter[0]
        start = _time.time()

        # Execute the actual node function
        result = fn(state)

        duration_ms = int((_time.time() - start) * 1000)

        # Determine iteration and repo for filename
        iteration = state.get("iteration_count", 0) + 1
        repo = state.get("current_repo", "")

        # Extract token usage from result if available
        token_usage = {}
        if isinstance(result, dict):
            for k in ("total_input_tokens", "total_output_tokens",
                      "expert_input_tokens", "expert_output_tokens"):
                if k in result:
                    token_usage[k] = result[k]

        # Write snapshot (fire-and-forget — never blocks pipeline)
        write_stage_snapshot(
            pipeline_id=state.get("pipeline_id", "unknown"),
            stage=name,
            seq=seq,
            input_summary=_summarize_input(state, name),
            output=_summarize_output(result, name) if isinstance(result, dict) else {},
            duration_ms=duration_ms,
            llm_alias="",  # Could be enriched later from node config
            token_usage=token_usage,
            iteration=iteration,
            repo=repo,
        )

        return result

    # Preserve function name for debugging
    wrapper.__name__ = f"_instrumented_{name}"
    wrapper.__qualname__ = f"_instrumented_{name}"
    return wrapper


async def build_graph(yaml_path: str | Path = "graph.yaml"):
    """
    Read graph.yaml and compile a LangGraph StateGraph.

    Resolution order for node functions:
    1. If the node name is registered in AgentRegistry, use the registered
       agent's execute() method directly (new modular path)
    2. Otherwise, fall back to importlib resolution of the dotpath

    Uses interrupt_before for human approval gates.
    AsyncSqliteSaver checkpointer for persistent state across restarts.
    Each pipeline run uses its own thread_id (pipeline_id) for state isolation.
    """
    with open(yaml_path) as f:
        cfg = yaml.safe_load(f)

    state_cls = _load(cfg["state_schema"])
    graph = StateGraph(state_cls)

    for node in cfg["nodes"]:
        node_name = node["name"]
        # Try registry first (new modular agents)
        if AgentRegistry.has(node_name):
            agent_instance = AgentRegistry.get_instance(node_name)
            node_fn = agent_instance.execute
        else:
            # Fallback to dotpath import
            node_fn = _load(node["function"])

        # Wrap with instrumentation for stage I/O persistence
        graph.add_node(node_name, _instrumented_node(node_name, node_fn))

    graph.set_entry_point(cfg["entry_point"])

    for edge in cfg.get("edges", []):
        if edge.get("is_send_router"):
            router_fn = _load(edge["router"])
            graph.add_conditional_edges(edge["from"], router_fn)
        else:
            graph.add_edge(edge["from"], edge["to"])

    for ce in cfg.get("conditional_edges", []):
        router_fn = _load(ce["router"])

        if ce.get("is_send_router"):
            graph.add_conditional_edges(ce["from"], router_fn)
        else:
            mapping = {
                k: (END if v == "__end__" else v)
                for k, v in ce["mapping"].items()
            }
            graph.add_conditional_edges(ce["from"], router_fn, mapping)

    # Persistent checkpointer — survives process restarts
    db_path = Path.home() / ".localagent" / "checkpoints.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)

    conn = await aiosqlite.connect(str(db_path))
    checkpointer = AsyncSqliteSaver(conn)
    await checkpointer.setup()

    compiled = graph.compile(
        checkpointer=checkpointer,
        interrupt_before=["requirements_approval", "planning_approval", "file_handler"],
    )
    # Set recursion limit high enough for complex pipelines
    compiled.config = {"recursion_limit": 500}
    compiled._max_concurrency = int(os.getenv("MAX_WORKER_CONCURRENCY", "2"))
    compiled._checkpointer = checkpointer
    return compiled