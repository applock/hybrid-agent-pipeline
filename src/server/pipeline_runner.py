"""
Pipeline execution service — extracted from main.py's _run_pipeline/_resume_pipeline.

This module contains the core pipeline orchestration logic that drives
LangGraph execution, handles interrupts, and manages pipeline lifecycle.
It's used by the pipeline routes but separated for testability.
"""
import asyncio
import json
from typing import Any

from src.utils.time_helpers import now_iso


class PipelineRunner:
    """
    Orchestrates pipeline execution via LangGraph.

    Manages the lifecycle: start → run → interrupt (approval) → resume → complete.
    Writes log events to the pipelines dict and persists sessions to DB.
    """

    def __init__(self, graph, pipelines: dict, db=None):
        self._graph = graph
        self._pipelines = pipelines
        self._db = db

    async def run_pipeline(self, pid: str, req) -> None:
        """Execute a full pipeline run from start to completion/interrupt."""
        from src.tools.context_tools import append_log_line, write_session_file

        p = self._pipelines.get(pid)
        if not p:
            return

        try:
            p["status"] = "running"

            # Build initial state
            initial_state = self._build_initial_state(pid, req)

            # Persist guidelines if provided
            if req.guidelines:
                guidelines_content = self._load_guidelines(req.guidelines)
                initial_state["guidelines"] = guidelines_content
                if guidelines_content:
                    write_session_file(pid, "guidelines.md", guidelines_content)

            config = {"configurable": {"thread_id": pid}}

            # Run the graph (will interrupt at approval gates)
            async for event in self._graph.astream(initial_state, config, stream_mode="updates"):
                self._process_event(pid, event)

            # Check final state
            self._finalize(pid, config)

        except Exception as e:
            p["status"] = "error"
            p["log_events"].append(f"[{self._now()}] ❌ Pipeline error: {e}")
            self._save_session(pid)

    async def resume_pipeline(self, pid: str) -> None:
        """Resume a pipeline after user approval/feedback."""
        from src.tools.context_tools import append_log_line

        p = self._pipelines.get(pid)
        if not p:
            return

        try:
            config = {"configurable": {"thread_id": pid}}

            # Update checkpointer state with user's decision
            state_updates = {}
            state = p.get("state", {})
            if state:
                # Only push approval-related fields (never log_events — operator.add would duplicate)
                for key in ("requirements_approved", "approval_feedback", "approval_refs",
                            "plan_approved", "plan_feedback", "plan_refs",
                            "enable_overseer", "enable_expert_review",
                            "plan_approval_iteration", "worker_assignments"):
                    if key in state:
                        state_updates[key] = state[key]

            if state_updates:
                self._graph.update_state(config, state_updates)

            # Resume execution
            async for event in self._graph.astream(None, config, stream_mode="updates"):
                self._process_event(pid, event)

            self._finalize(pid, config)

        except Exception as e:
            p["status"] = "error"
            p["log_events"].append(f"[{self._now()}] ❌ Resume error: {e}")
            self._save_session(pid)

    def _build_initial_state(self, pid: str, req) -> dict:
        """Build the initial pipeline state from a start request."""
        state = {
            "pipeline_id": pid,
            "input_mode": req.input_mode,
            "jira_ticket_id": req.ticket_id if req.input_mode == "jira" else "",
            "plain_text_requirements": req.plain_text if req.input_mode == "text" else "",
            "plain_text_refs": req.refs,
            "guidelines": "",
            "requirements_approved": False,
            "approval_feedback": "",
            "approval_refs": [],
            "approval_iteration": 0,
            "requirements_questions": [],
            "enable_overseer": req.enable_overseer,
            "enable_expert_review": req.enable_expert_review,
            "plan_approved": False,
            "plan_feedback": "",
            "plan_refs": [],
            "plan_approval_iteration": 0,
            "plan_questions": [],
            "ticket_data": {},
            "subtasks": [],
            "feasibility_report": {},
            "worker_assignments": {},
            "plan_reasoning": "",
            "current_repo": "",
            "current_task": {},
            "code_diffs": {},
            "checkstyle_violations": {},
            "checkstyle_pass": True,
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
            "log_events": [],
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "expert_input_tokens": 0,
            "expert_output_tokens": 0,
        }

        # Handle selected subtasks for Jira mode
        if req.input_mode == "jira" and hasattr(req, "selected_subtasks") and req.selected_subtasks:
            state["subtasks"] = req.selected_subtasks

        return state

    def _load_guidelines(self, guideline_names: list[str]) -> str:
        """Load guideline files from the guidelines/ directory."""
        from pathlib import Path
        guidelines_dir = Path(__file__).parent.parent.parent / "guidelines"
        content_parts = []
        for name in guideline_names:
            path = guidelines_dir / name
            if path.exists():
                try:
                    content_parts.append(path.read_text(encoding="utf-8"))
                except Exception:
                    pass
        return "\n\n---\n\n".join(content_parts)

    def _process_event(self, pid: str, event: dict) -> None:
        """Process a single graph stream event — extract log_events and state updates."""
        from src.tools.context_tools import append_log_line

        p = self._pipelines.get(pid)
        if not p:
            return

        for node_name, node_output in event.items():
            if not isinstance(node_output, dict):
                continue

            # Capture log events
            if "log_events" in node_output:
                for line in node_output["log_events"]:
                    p["log_events"].append(line)
                    append_log_line(pid, line)

            # Update status
            if "status" in node_output:
                new_status = node_output["status"]
                p["status"] = new_status

            # Update quality score
            if "quality_score" in node_output:
                p["quality_score"] = node_output["quality_score"]

            # Capture state for approval panels
            if "ticket_data" in node_output or "subtasks" in node_output:
                if p.get("state") is None:
                    p["state"] = {}
                if "ticket_data" in node_output:
                    p["state"]["ticket_data"] = node_output["ticket_data"]
                if "subtasks" in node_output:
                    p["state"]["subtasks"] = node_output["subtasks"]

            # Capture all state fields for the state dict
            if p.get("state") is None:
                p["state"] = {}
            for key in ("worker_assignments", "feasibility_report", "plan_reasoning",
                        "requirements_questions", "plan_questions", "session_title",
                        "total_input_tokens", "total_output_tokens",
                        "expert_input_tokens", "expert_output_tokens",
                        "checkstyle_violations", "coverage_report",
                        "code_review_comments", "code_diffs"):
                if key in node_output:
                    p["state"][key] = node_output[key]

    def _finalize(self, pid: str, config: dict) -> None:
        """Check if pipeline is at an interrupt point or completed."""
        p = self._pipelines.get(pid)
        if not p:
            return

        # Check if graph is at an interrupt
        try:
            snapshot = self._graph.get_state(config)
            if snapshot and snapshot.next:
                # Graph is interrupted — waiting for user action
                next_nodes = list(snapshot.next)
                if "requirements_approval" in next_nodes:
                    p["status"] = "awaiting_approval"
                elif "planning_approval" in next_nodes:
                    p["status"] = "awaiting_plan_approval"
        except Exception:
            pass

        # Save session to DB
        self._save_session(pid)

    def _save_session(self, pid: str) -> None:
        """Persist pipeline session to SQLite."""
        from src.tools.context_tools import _session_dir
        from src.db.connection import get_db

        p = self._pipelines.get(pid)
        if not p:
            return

        state = p.get("state") or {}
        db = get_db()
        try:
            with db.transaction() as conn:
                conn.execute(
                    """INSERT OR REPLACE INTO sessions
                       (id, label, input_mode, status, quality_score,
                        started_at, finished_at, ticket_data, subtasks, localagent_path)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        pid,
                        p.get("label", ""),
                        p.get("input_mode", ""),
                        p.get("status", ""),
                        p.get("quality_score"),
                        p.get("started_at", ""),
                        now_iso(),
                        json.dumps(state.get("ticket_data", {})),
                        json.dumps(state.get("subtasks", [])),
                        str(_session_dir(pid)),
                    ),
                )
        except Exception:
            pass

    @staticmethod
    def _now() -> str:
        from src.utils.time_helpers import now
        return now()