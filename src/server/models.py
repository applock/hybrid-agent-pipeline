"""
Pydantic request/response models for the API — extracted from main.py.
"""
from pydantic import BaseModel


class StartPipelineRequest(BaseModel):
    input_mode: str = "jira"
    ticket_id: str = ""
    plain_text: str = ""
    guidelines: list[str] = []
    refs: list[dict] = []
    enable_overseer: bool = True
    enable_expert_review: bool = True
    selected_subtasks: list[dict] = []  # [{id, summary}] — from Jira subtask checklist


class FeedbackRequest(BaseModel):
    feedback: str
    refs: list[dict] = []
    enable_overseer: bool = True
    enable_expert_review: bool = True


class ApproveRequest(BaseModel):
    answers: dict[str, str] = {}  # {question_id: user_answer}


class PipelineInfo(BaseModel):
    pipeline_id: str
    label: str
    input_mode: str
    status: str
    quality_score: float | None = None
    started_at: str


class FileDecision(BaseModel):
    path: str
    repo: str = ""
    status: str  # "approved" | "skipped" | "feedback"
    feedback: str = ""


class FileApprovalRequest(BaseModel):
    decisions: list[FileDecision]


class AskRequest(BaseModel):
    """Stateless Q&A request — user asks a question about the current plan/requirements."""
    question: str
    gate: str = "plan_approval"  # "requirements_approval" | "plan_approval"
    history: list[dict] = []     # client-side chat history [{role, content}]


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
