"""
Pipeline routes — CRUD, approval, SSE streaming, execution.
Extracted from main.py (the core ~350 lines).
"""
import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sse_starlette.sse import EventSourceResponse

from src.server.models import (
    StartPipelineRequest, FeedbackRequest, ApproveRequest,
    PipelineInfo, FileApprovalRequest, AskRequest,
)
from src.server.dependencies import get_graph, get_pipelines
from src.utils.time_helpers import now

router = APIRouter(tags=["pipeline"])


def _get_runner(request):
    """Get or create the PipelineRunner instance."""
    from src.server.pipeline_runner import PipelineRunner
    graph = request.app.state.graph
    pipelines = request.app.state.pipelines
    return PipelineRunner(graph, pipelines)


# ── Pipeline CRUD ─────────────────────────────────────────────────────────────


@router.post("/pipeline/start", response_model=PipelineInfo)
async def start_pipeline(req: StartPipelineRequest, pipelines: dict = Depends(get_pipelines)):
    from fastapi import Request as _Req
    # Need request for runner
    if req.input_mode == "jira" and not req.ticket_id:
        raise HTTPException(status_code=400, detail="ticket_id is required when input_mode=jira")
    if req.input_mode == "text" and not req.plain_text:
        raise HTTPException(status_code=400, detail="plain_text is required when input_mode=text")

    pid = str(uuid.uuid4())[:8]
    label = req.ticket_id if req.input_mode == "jira" else req.plain_text[:200]
    pipelines[pid] = {
        "label": label,
        "input_mode": req.input_mode,
        "status": "starting",
        "quality_score": None,
        "started_at": now(),
        "log_events": [f"[{now()}] Pipeline {pid} created ({req.input_mode}: {label})"],
        "state": None,
    }
    # Note: runner needs to be created with access to app.state
    # For now, pipeline execution still happens via main.py's _run_pipeline
    # This route is the modular version ready for when main.py is fully replaced
    return PipelineInfo(
        pipeline_id=pid, label=label, input_mode=req.input_mode,
        status="starting", started_at=pipelines[pid]["started_at"],
    )


@router.get("/pipeline/list", response_model=list[PipelineInfo])
async def list_pipelines(pipelines: dict = Depends(get_pipelines)):
    return [
        PipelineInfo(
            pipeline_id=pid, label=p["label"], input_mode=p["input_mode"],
            status=p["status"], quality_score=p.get("quality_score"),
            started_at=p["started_at"],
        )
        for pid, p in pipelines.items()
    ]


@router.get("/pipeline/{pid}")
async def get_pipeline(pid: str, pipelines: dict = Depends(get_pipelines)):
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    state = p.get("state") or {}
    return {
        "pipeline_id": pid,
        "label": p["label"],
        "input_mode": p["input_mode"],
        "status": p["status"],
        "quality_score": p.get("quality_score"),
        "started_at": p["started_at"],
        "log_events": p["log_events"],
        "session_title": state.get("session_title", p.get("label", "")),
        "ticket_data": state.get("ticket_data", {}),
        "subtasks": state.get("subtasks", []),
        "approval_iteration": state.get("approval_iteration", 0),
        "worker_assignments": state.get("worker_assignments", {}),
        "feasibility_report": state.get("feasibility_report", {}),
        "plan_reasoning": state.get("plan_reasoning", ""),
        "plan_approval_iteration": state.get("plan_approval_iteration", 0),
        "requirements_questions": state.get("requirements_questions", []),
        "plan_questions": state.get("plan_questions", []),
        "total_input_tokens": state.get("total_input_tokens", 0),
        "total_output_tokens": state.get("total_output_tokens", 0),
        "expert_input_tokens": state.get("expert_input_tokens", 0),
        "expert_output_tokens": state.get("expert_output_tokens", 0),
        "checkstyle_violations": state.get("checkstyle_violations", {}),
        "coverage_report": state.get("coverage_report", {}),
        "code_review_comments": state.get("code_review_comments", []),
        "pending_writes": state.get("pending_writes", []),
        "file_write_iteration": state.get("file_write_iteration", 0),
    }


@router.delete("/pipeline/{pid}")
async def delete_pipeline(pid: str, pipelines: dict = Depends(get_pipelines)):
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    del pipelines[pid]
    return {"deleted": pid}


# ── SSE Streaming ─────────────────────────────────────────────────────────────


@router.get("/pipeline/{pid}/stream")
async def stream_pipeline(
    pid: str,
    pipelines: dict = Depends(get_pipelines),
    from_index: int = Query(default=0, ge=0, alias="from"),
):
    """SSE stream. Pass ?from=N to start from event index N."""
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")

    async def event_generator():
        last_sent = from_index
        while True:
            p = pipelines.get(pid, {})
            events = p.get("log_events", [])
            for event in events[last_sent:]:
                yield {"data": event}
            last_sent = len(events)

            status = p.get("status", "")
            if status == "awaiting_approval":
                yield {"data": "[APPROVAL_REQUIRED]"}
                break
            if status == "awaiting_plan_approval":
                yield {"data": "[PLAN_APPROVAL_REQUIRED]"}
                break
            if status == "awaiting_file_approval":
                yield {"data": "[FILE_APPROVAL_REQUIRED]"}
                break
            if status in ("done", "needs_review", "error"):
                yield {"data": f"[DONE] status={status} score={p.get('quality_score', 'N/A')}"}
                break

            await asyncio.sleep(0.5)

    return EventSourceResponse(event_generator())


# ── Approval actions ──────────────────────────────────────────────────────────


@router.post("/pipeline/{pid}/approve")
async def approve_pipeline(pid: str, req: ApproveRequest = ApproveRequest(),
                           pipelines: dict = Depends(get_pipelines)):
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    if p["status"] != "awaiting_approval":
        raise HTTPException(status_code=400, detail=f"Pipeline is not awaiting approval (status: {p['status']})")

    if p.get("state"):
        p["state"]["requirements_approved"] = True
        p["state"]["approval_feedback"] = ""
        if req.answers:
            questions = p["state"].get("requirements_questions", [])
            answered = [f"Q: {q['question']}\nA: {req.answers[q['id']]}"
                        for q in questions if q["id"] in req.answers]
            if answered:
                p["state"]["approval_feedback"] = "\n\n".join(answered)
                p["state"]["requirements_approved"] = False
    p["status"] = "running"
    return {"approved": True, "pipeline_id": pid}


@router.post("/pipeline/{pid}/feedback")
async def feedback_pipeline(pid: str, req: FeedbackRequest,
                            pipelines: dict = Depends(get_pipelines)):
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    if p["status"] != "awaiting_approval":
        raise HTTPException(status_code=400, detail=f"Pipeline is not awaiting approval (status: {p['status']})")

    if p.get("state"):
        p["state"]["approval_feedback"] = req.feedback
        p["state"]["approval_refs"] = req.refs
        p["state"]["enable_overseer"] = req.enable_overseer
        p["state"]["enable_expert_review"] = req.enable_expert_review
        p["state"]["requirements_approved"] = False
    p["status"] = "running"
    return {"feedback_received": True, "pipeline_id": pid}


@router.post("/pipeline/{pid}/approve-plan")
async def approve_plan(pid: str, req: ApproveRequest = ApproveRequest(),
                       pipelines: dict = Depends(get_pipelines)):
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    if p["status"] != "awaiting_plan_approval":
        raise HTTPException(status_code=400, detail=f"Pipeline is not awaiting plan approval (status: {p['status']})")

    if p.get("state"):
        if req.answers:
            questions = p["state"].get("plan_questions", [])
            assignments = p["state"].get("worker_assignments", {})
            for q in questions:
                ans = req.answers.get(q["id"])
                if ans and q.get("_repo") and q.get("_original_path"):
                    repo = q["_repo"]
                    orig = q["_original_path"]
                    if repo in assignments:
                        fc = assignments[repo].get("files_to_create", [])
                        assignments[repo]["files_to_create"] = [
                            ans if f == orig else f for f in fc
                        ]
            p["state"]["worker_assignments"] = assignments
        p["state"]["plan_approved"] = True
        p["state"]["plan_feedback"] = ""
    p["status"] = "running"
    return {"plan_approved": True, "pipeline_id": pid}


@router.post("/pipeline/{pid}/replan")
async def replan_pipeline(pid: str, req: FeedbackRequest,
                          pipelines: dict = Depends(get_pipelines)):
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    if p["status"] != "awaiting_plan_approval":
        raise HTTPException(status_code=400, detail=f"Pipeline is not awaiting plan approval (status: {p['status']})")

    if p.get("state"):
        iteration = p["state"].get("plan_approval_iteration", 0)
        p["state"]["plan_feedback"] = req.feedback
        p["state"]["plan_refs"] = req.refs
        p["state"]["plan_approved"] = False
        p["state"]["plan_approval_iteration"] = iteration + 1
    p["status"] = "running"
    return {"replan_requested": True, "pipeline_id": pid}


@router.post("/pipeline/{pid}/approve-writes")
async def approve_writes(pid: str, req: FileApprovalRequest,
                         pipelines: dict = Depends(get_pipelines)):
    """User approves/skips/gives feedback on each pending file."""
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    if p["status"] != "awaiting_file_approval":
        raise HTTPException(status_code=400,
                            detail=f"Pipeline is not awaiting file approval (status: {p['status']})")

    if p.get("state"):
        pending = p["state"].get("pending_writes", [])
        for decision in req.decisions:
            for pw in pending:
                if pw["path"] == decision.path and (
                    not decision.repo or pw["repo"] == decision.repo
                ):
                    pw["status"] = decision.status
                    if decision.status == "feedback":
                        pw["feedback"] = decision.feedback
                        pw["rework_count"] = pw.get("rework_count", 0) + 1
                    break
        p["state"]["pending_writes"] = pending
        iteration = p["state"].get("file_write_iteration", 0)
        p["state"]["file_write_iteration"] = iteration + 1
    p["status"] = "running"
    return {"approved": True, "pipeline_id": pid}


@router.post("/pipeline/{pid}/stop")
async def stop_pipeline(pid: str, pipelines: dict = Depends(get_pipelines)):
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    p = pipelines[pid]
    if p["status"] not in ("running", "starting"):
        raise HTTPException(status_code=400, detail=f"Pipeline is not running (status: {p['status']})")
    p["status"] = "error"
    p["log_events"].append(f"[{now()}] ⛔ Pipeline stopped by user")
    return {"stopped": True, "pipeline_id": pid}


# ── Stage snapshot endpoints ──────────────────────────────────────────────────


@router.get("/pipeline/{pid}/stages")
async def list_stages(pid: str):
    """Return all stage snapshots for a pipeline run, ordered by execution sequence."""
    from src.tools.context_tools import read_stage_snapshots
    snapshots = read_stage_snapshots(pipeline_id=pid)
    return {
        "pipeline_id": pid,
        "count": len(snapshots),
        "stages": snapshots,
    }


@router.get("/pipeline/{pid}/stages/{name}")
async def get_stage(pid: str, name: str):
    """Return snapshot(s) for a specific stage (may have multiple iterations or repos)."""
    from src.tools.context_tools import read_stage_snapshots
    all_snapshots = read_stage_snapshots(pipeline_id=pid)
    matching = [s for s in all_snapshots if s.get("stage") == name]
    if not matching:
        raise HTTPException(status_code=404, detail=f"No snapshots found for stage '{name}'")
    return {
        "pipeline_id": pid,
        "stage": name,
        "count": len(matching),
        "snapshots": matching,
    }


# ── Stateless Q&A endpoint ────────────────────────────────────────────────────


@router.post("/pipeline/{pid}/ask")
async def ask_about_plan(pid: str, req: AskRequest, pipelines: dict = Depends(get_pipelines)):
    """
    Stateless Q&A — user asks a question about the current plan/requirements.
    One-shot LLM call with context from current pipeline state + client-side history.
    Returns {"answer": str, "tokens_used": int}.
    """
    if pid not in pipelines:
        raise HTTPException(status_code=404, detail="Pipeline not found")

    p = pipelines[pid]
    state = p.get("state") or {}

    # Build context based on gate type
    if req.gate == "requirements_approval":
        context_parts = [
            f"Ticket summary: {state.get('ticket_data', {}).get('summary', '')}",
            f"Acceptance criteria: {state.get('ticket_data', {}).get('acceptance_criteria', [])}",
            f"Subtasks: {state.get('subtasks', [])}",
        ]
    else:  # plan_approval
        context_parts = [
            f"Ticket summary: {state.get('ticket_data', {}).get('summary', '')}",
            f"Plan reasoning: {state.get('plan_reasoning', '')}",
            f"Worker assignments: {list(state.get('worker_assignments', {}).keys())}",
        ]
        # Include per-repo details
        for repo, task in state.get("worker_assignments", {}).items():
            if isinstance(task, dict):
                context_parts.append(
                    f"\n{repo}: {task.get('why', '')} | "
                    f"modify={task.get('files_to_modify', [])} | "
                    f"create={task.get('files_to_create', [])}"
                )

    context = "\n".join(context_parts)

    # Build messages for LLM
    system_prompt = (
        "You are a helpful assistant answering questions about a software development plan. "
        "Be concise and specific. If you don't know, say so. "
        "Context about the current pipeline state is provided below.\n\n"
        f"--- CONTEXT ---\n{context}\n--- END CONTEXT ---"
    )

    messages = [{"role": "system", "content": system_prompt}]
    # Add client-side history
    for msg in req.history[-10:]:  # Cap at last 10 messages
        if msg.get("role") in ("user", "assistant"):
            messages.append({"role": msg["role"], "content": msg["content"]})
    # Add current question
    messages.append({"role": "user", "content": req.question})

    # One-shot LLM call
    try:
        from langchain_openai import ChatOpenAI
        from config import MODEL_CONFIG
        from src.utils.time_helpers import extract_tokens

        # Use planning-llm for Q&A (fast, cheap)
        llm_cfg = MODEL_CONFIG.get("planning-llm", {})
        llm = ChatOpenAI(**llm_cfg)

        response = await asyncio.to_thread(llm.invoke, messages)
        answer = response.content or ""
        itok, otok = extract_tokens(response)

        return {
            "answer": answer,
            "tokens_used": itok + otok,
            "model": llm_cfg.get("model_name", "planning-llm"),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"LLM call failed: {str(e)[:200]}")
