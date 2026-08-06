"""
Pipeline state models — Pydantic v2 for validation at boundaries,
TypedDict preserved for LangGraph internal compatibility.

The PipelineState TypedDict is kept for LangGraph's Annotated reducer pattern
(merge_dicts, operator.add) which requires TypedDict. Pydantic models are used
for validation at API boundaries and for type-safe access in new agent code.
"""
from __future__ import annotations

import operator
from typing import Annotated, Any, Optional

from pydantic import BaseModel, Field
from typing_extensions import TypedDict


# ── Merge helpers (unchanged from original) ───────────────────────────────────


def merge_dicts(a: dict, b: dict) -> dict:
    """Merge two dicts — used as Annotated reducer for parallel worker results."""
    return {**a, **b}


# ── LangGraph-compatible TypedDict (internal state) ───────────────────────────
# This MUST remain a TypedDict for LangGraph's StateGraph to work correctly
# with Annotated reducers (merge_dicts, operator.add).


class WorkerState(TypedDict):
    """Slice of state passed to each parallel worker via Send API."""
    pipeline_id: str
    repo: str
    task: dict
    ticket_data: dict
    overseer_notes: str


class PipelineState(TypedDict):
    """
    Full pipeline state — TypedDict for LangGraph compatibility.
    Every field that agents read/write is declared here.
    """
    # ── identity ──────────────────────────────────────────────────────────────
    pipeline_id: str

    # ── input handling ────────────────────────────────────────────────────────
    input_mode: str                              # "jira" | "text"
    jira_ticket_id: str                          # set when input_mode=jira
    plain_text_requirements: str                 # set when input_mode=text
    plain_text_refs: list[dict]                  # [{repo, relative_path}]
    guidelines: str                              # concatenated markdown guidelines

    # ── requirements approval gate ────────────────────────────────────────────
    requirements_approved: bool
    approval_feedback: str
    approval_refs: list[dict]
    approval_iteration: int                      # max 5
    requirements_questions: list[dict]           # clarifying questions (max 5)

    # ── pipeline options ──────────────────────────────────────────────────────
    enable_overseer: bool
    enable_expert_review: bool

    # ── planning approval gate ────────────────────────────────────────────────
    plan_approved: bool
    plan_feedback: str
    plan_refs: list[dict]
    plan_approval_iteration: int                 # max 3
    plan_questions: list[dict]                   # clarifying questions (max 5)

    # ── parsed requirements ───────────────────────────────────────────────────
    ticket_data: dict                            # summary, ACs, components, subtasks
    subtasks: list[dict]

    # ── feasibility + planning ────────────────────────────────────────────────
    feasibility_report: dict
    worker_assignments: dict                     # repo_name → task dict
    plan_reasoning: str

    # ── coding (parallel workers, merged) ─────────────────────────────────────
    current_repo: str                            # set per-worker via Send API
    current_task: dict                           # set per-worker via Send API
    code_diffs: Annotated[dict, merge_dicts]     # repo → diff string
    checkstyle_violations: Annotated[dict, merge_dicts]
    checkstyle_pass: bool

    # ── testing (parallel, merged) ────────────────────────────────────────────
    test_results: Annotated[dict, merge_dicts]   # repo → {passed, output}

    # ── overseer ──────────────────────────────────────────────────────────────
    quality_score: float
    overseer_notes: str
    iteration_count: int                         # max 3

    # ── coverage gate ─────────────────────────────────────────────────────────
    coverage_report: dict
    coverage_iteration: int                      # max 2

    # ── code review ───────────────────────────────────────────────────────────
    code_review_comments: list[dict]
    review_iteration: int                        # max 2

    # ── file write approval gate ─────────────────────────────────────────────
    pending_writes: list[dict]                   # [{path, repo, worktree_path, content, action, status, feedback, rework_count}]
    file_write_iteration: int                    # tracks rework loops (max 3)

    # ── pipeline lifecycle ────────────────────────────────────────────────────
    status: str                                  # running | awaiting_approval | done | needs_review | error
    session_title: str
    log_events: Annotated[list, operator.add]    # append-only, streamed to UI

    # ── token usage tracking ──────────────────────────────────────────────────
    total_input_tokens: int
    total_output_tokens: int
    expert_input_tokens: int
    expert_output_tokens: int


# ── Pydantic models for API validation ────────────────────────────────────────
# Used at API boundaries (request/response validation) and for type-safe
# access in new agent code. NOT used as LangGraph state directly.


class TicketData(BaseModel):
    """Structured ticket/requirements data."""
    summary: str = ""
    description: str = ""
    acceptance_criteria: list[str] = Field(default_factory=list)
    affected_components: list[str] = Field(default_factory=list)
    subtasks: list[dict[str, Any]] = Field(default_factory=list)
    components: list[str] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    priority: str = ""
    status: str = ""
    assignee: str = ""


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


class WorkerAssignment(BaseModel):
    """Per-repo task assignment from task_planner (legacy format, kept for compat)."""
    why: str = ""
    files_to_modify: list[str] = Field(default_factory=list)
    files_to_create: list[str] = Field(default_factory=list)
    instructions: str = ""
    test_files: list[str] = Field(default_factory=list)
    worktree_path: str = ""


class ReviewComment(BaseModel):
    """Code review comment from code_reviewer."""
    file: str = ""
    line: int = 0
    severity: str = "NIT"  # MUST | SHOULD | NIT
    comment: str = ""
    suggestion: str = ""


class PipelineStateModel(BaseModel):
    """
    Pydantic model for full pipeline state validation.
    Used for API responses and type-safe access — NOT for LangGraph internal state.
    """
    pipeline_id: str = ""
    input_mode: str = "jira"
    jira_ticket_id: str = ""
    plain_text_requirements: str = ""
    requirements_approved: bool = False
    approval_feedback: str = ""
    approval_iteration: int = 0
    enable_overseer: bool = True
    enable_expert_review: bool = True
    plan_approved: bool = False
    plan_feedback: str = ""
    plan_approval_iteration: int = 0
    ticket_data: dict[str, Any] = Field(default_factory=dict)
    subtasks: list[dict[str, Any]] = Field(default_factory=list)
    feasibility_report: dict[str, Any] = Field(default_factory=dict)
    worker_assignments: dict[str, Any] = Field(default_factory=dict)
    plan_reasoning: str = ""
    code_diffs: dict[str, str] = Field(default_factory=dict)
    checkstyle_violations: dict[str, list] = Field(default_factory=dict)
    checkstyle_pass: bool = True
    test_results: dict[str, dict] = Field(default_factory=dict)
    quality_score: float = 0.0
    overseer_notes: str = ""
    iteration_count: int = 0
    coverage_report: dict[str, Any] = Field(default_factory=dict)
    coverage_iteration: int = 0
    code_review_comments: list[dict[str, Any]] = Field(default_factory=list)
    review_iteration: int = 0
    pending_writes: list[dict[str, Any]] = Field(default_factory=list)
    file_write_iteration: int = 0
    status: str = "starting"
    session_title: str = ""
    log_events: list[str] = Field(default_factory=list)
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    expert_input_tokens: int = 0
    expert_output_tokens: int = 0

    model_config = {"extra": "allow"}  # Allow extra fields during migration