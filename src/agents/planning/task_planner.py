"""
Agent: TaskPlanner
Converts feasible subtasks into concrete per-repo coding assignments,
then fans out to parallel code workers via the LangGraph Send API.

Includes routing functions (route_task_planner, route_to_workers, etc.)
that graph.yaml references by dotpath for conditional edge resolution.
"""
import datetime
import json
import re as _re
import time

from langgraph.types import Send

from langchain_core.messages import HumanMessage

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent
from src.core.state import PipelineState
from src.utils.time_helpers import extract_tokens, token_update_for_stage
from config import LOCAL_DEV_REPOS, ACTIVE_REPOS, LOG_INPUT_MAX_CHARS
from src.tools.git_tools import setup_worker_worktree
from src.tools.filesystem_tools import expand_at_refs
from src.tools.context_tools import get_global_context, write_session_file
from src.tools.web_tools import web_search

_SYSTEM = """You are a tech lead. Given feasible subtasks with affected files, produce a concrete
implementation plan grouped by repository.

Respond with your plan wrapped in <plan_json> tags:
<plan_json>
{
  "reasoning": "1-3 sentences explaining which repos need changes and why, based on the feasibility analysis.",
  "assignments": {
    "repo-name": {
      "why": "One sentence explaining why this repo needs to change for this task.",
      "changes": [
        {
          "file": "path/to/File.java",
          "action": "modify",
          "what": "One-line description of the change",
          "why": "Why this change is needed (ties to acceptance criteria)",
          "risk": "low",
          "depends_on": [],
          "approach": "Step-by-step implementation approach (max 5 lines)"
        }
      ],
      "test_strategy": "How to verify these changes work (unit tests, integration tests, manual checks)",
      "test_files": ["path/to/FileTest.java"]
    }
  },
  "questions": [
    {
      "question": "Clarifying question about uncertain file paths or approach",
      "suggestions": ["Option A path or approach", "Option B path or approach"],
      "context": "repo/file that is uncertain"
    }
  ]
}
</plan_json>

Rules:
- action: "modify" for existing files, "create" for new files, "delete" for removals.
- risk: "low" (safe refactor), "medium" (logic change), "high" (breaking change or shared API).
- depends_on: list file paths that must be changed first (empty if independent).
- approach: be specific about method names, field names, CDS entity names. Max 5 lines.
- If unsure of exact path for new files, use "UNKNOWN:<description>" (e.g. "UNKNOWN:design document for PIR").
- questions: include ONLY for genuine uncertainties (max 5). Omit if plan is clear.
- Only include repos that actually need changes."""

_UNCERTAIN_PATH_RE = _re.compile(
    r'^path/to/|^/path/|<[^>]+>|^UNKNOWN:|your[-_]?\w+\.', _re.I
)


def _is_uncertain_path(p: str) -> bool:
    return bool(_UNCERTAIN_PATH_RE.search(p))


def _suggest_paths(repo: str, desc: str, state: dict) -> list[str]:
    """Resolve the most likely file path for a new file based on project conventions.

    Strategy:
    1. Detect file type from description (doc/test/code)
    2. For docs: scan for docs/, doc/, design/ directories → suggest best match
    3. For tests: scan for src/test/java → suggest with PascalCase name
    4. Fallback: scan 50 files, score by keyword overlap, suggest in best-matching dir
    """
    from pathlib import Path as _P
    from src.tools.filesystem_tools import list_files_in_dir

    repo_path = LOCAL_DEV_REPOS.get(repo)
    if not repo_path or not repo_path.exists():
        return []

    desc_lower = desc.lower()

    # ── Detect file type from description ──────────────────────────────────
    if any(w in desc_lower for w in ("doc", "report", "design", "analysis", "readme", "spec", "guide")):
        ext = ".md"
        # Look for existing docs directories
        doc_dir_names = {"docs", "doc", "documentation", "design"}
        doc_dirs = [
            d for d in repo_path.rglob("*")
            if d.is_dir() and d.name.lower() in doc_dir_names
            and ".git" not in str(d) and "node_modules" not in str(d)
        ]
        if doc_dirs:
            # Prefer deeper/more-specific directories (e.g., docs/design/ over docs/)
            best_dir = sorted(doc_dirs, key=lambda d: len(d.parts), reverse=True)[0]
            name = _slugify(desc) + ext
            return [str(best_dir.relative_to(repo_path) / name)]
        # No docs dir found — suggest creating one at root
        name = _slugify(desc) + ext
        return [f"docs/{name}"]

    elif any(w in desc_lower for w in ("test", "spec", "unit test", "integration test")):
        ext = ".java"
        # Look in test directories
        test_dirs = list(repo_path.rglob("src/test/java"))
        if test_dirs:
            name = _pascal_case(desc) + "Test.java"
            return [str(test_dirs[0].relative_to(repo_path) / name)]
        # Fallback: suggest standard Maven test path
        name = _pascal_case(desc) + "Test.java"
        return [f"src/test/java/{name}"]

    else:
        ext = ".java"

    # ── Fallback: keyword-scored directory matching ────────────────────────
    candidates = list_files_in_dir(repo_path, extension=ext, max_files=50)
    if not candidates:
        name = _slugify(desc) + ext
        return [f"src/{name}"]

    # Score candidates by description keyword overlap
    keywords = set(desc_lower.replace("-", " ").replace("_", " ").split())
    scored = []
    for c in candidates:
        path_words = set(c.lower().replace("/", " ").replace("_", " ").replace("-", " ").replace(".", " ").split())
        overlap = len(keywords & path_words)
        scored.append((overlap, c))
    scored.sort(reverse=True)

    # Take parent dir of best-matching file, suggest new file there
    suggestions = []
    seen_dirs: set[str] = set()
    for _, c in scored[:10]:
        parent = str(_P(c).parent)
        if parent not in seen_dirs:
            seen_dirs.add(parent)
            name = _slugify(desc) + ext if ext == ".md" else _pascal_case(desc) + ext
            suggestions.append(f"{parent}/{name}")
        if len(suggestions) >= 2:
            break

    return suggestions if suggestions else [f"src/{_slugify(desc)}{ext}"]


def _slugify(text: str) -> str:
    """Convert description to a filename-safe slug."""
    slug = _re.sub(r'[^a-z0-9]+', '-', text.lower().strip())
    return slug.strip('-')[:40]


def _pascal_case(text: str) -> str:
    """Convert description to PascalCase for Java class names."""
    words = _re.sub(r'[^a-zA-Z0-9]+', ' ', text).split()
    return ''.join(w.capitalize() for w in words[:4])


def _parse_enriched_plan(raw_content: str) -> dict:
    """
    Parse plan from LLM response with graceful fallback.

    Strategy:
    1. Try to extract <plan_json>...</plan_json> tags
    2. Parse JSON inside tags
    3. If "changes" array present in assignments → enriched format ✓
    4. If old format (files_to_modify + instructions) → auto-convert to changes[]
    5. If no tags found → try parse_llm_json() on raw content → apply same fallback
    """
    from src.utils.formatting import parse_llm_json

    content = raw_content

    # 1. Try to extract <plan_json>...</plan_json>
    tag_match = _re.search(r'<plan_json>\s*(.*?)\s*</plan_json>', content, _re.DOTALL)
    if tag_match:
        content = tag_match.group(1)

    # 2. Parse JSON
    try:
        parsed = parse_llm_json(content)
    except (json.JSONDecodeError, ValueError):
        # If tag extraction failed, try the full raw content
        if tag_match:
            parsed = parse_llm_json(raw_content)
        else:
            raise

    # 3/4. Normalize assignments — convert old format to enriched if needed
    assignments = parsed.get("assignments", {})
    for repo, task in assignments.items():
        if isinstance(task, dict) and not task.get("changes"):
            # Old format detected — auto-convert files_to_modify/create to changes[]
            changes = []
            for f in task.get("files_to_modify", []):
                changes.append({
                    "file": f,
                    "action": "modify",
                    "what": task.get("instructions", "")[:100],
                    "why": task.get("why", ""),
                    "risk": "low",
                    "depends_on": [],
                    "approach": task.get("instructions", ""),
                })
            for f in task.get("files_to_create", []):
                changes.append({
                    "file": f,
                    "action": "create",
                    "what": task.get("instructions", "")[:100],
                    "why": task.get("why", ""),
                    "risk": "low",
                    "depends_on": [],
                    "approach": task.get("instructions", ""),
                })
            if changes:
                task["changes"] = changes
            # Ensure backward-compat fields are populated from changes
        elif isinstance(task, dict) and task.get("changes"):
            # Enriched format — populate backward-compat fields for downstream consumers
            if not task.get("files_to_modify"):
                task["files_to_modify"] = [
                    c["file"] for c in task["changes"] if c.get("action") == "modify"
                ]
            if not task.get("files_to_create"):
                task["files_to_create"] = [
                    c["file"] for c in task["changes"] if c.get("action") == "create"
                ]
            if not task.get("instructions"):
                # Synthesize instructions from approaches
                approaches = [
                    f"[{c['file']}] {c.get('approach', c.get('what', ''))}"
                    for c in task["changes"] if c.get("approach") or c.get("what")
                ]
                task["instructions"] = "\n".join(approaches)

    parsed["assignments"] = assignments
    return parsed


@register_agent("task_planner")
class TaskPlannerAgent(AbstractAgent):
    """Converts feasible subtasks into per-repo coding assignments."""

    name = "task_planner"
    stage = "planner"
    required_tools = ["git_tools", "filesystem_tools", "web_tools"]

    def execute(self, state: dict) -> dict:
        llm_alias = self._get_llm_alias()
        llm = self._get_llm()

        # If plan was approved, skip re-planning — routing will fan-out to workers
        if state.get("plan_approved") and state.get("worker_assignments"):
            pipeline_id = state["pipeline_id"]
            log = [self._log(f"plan approved — fanning out to {len(state['worker_assignments'])} worker(s)")]
            log.append(self._log(f"using {llm_alias}"))
            self._dbg(log, pipeline_id, "fan_out_approved",
                      repos=list(state["worker_assignments"].keys()))
            return {"log_events": log}

        # If replanning with feedback, clear plan_approved so interrupt fires again
        if state.get("plan_feedback"):
            plan_approved_override = False
        else:
            plan_approved_override = None

        feasible = state["feasibility_report"].get("feasible_subtasks", [])
        overseer_notes = state.get("overseer_notes", "")
        iteration = state.get("iteration_count", 0)
        pipeline_id = state["pipeline_id"]
        log = [self._log(f"planning {len(feasible)} subtasks (iteration {iteration + 1})")]
        log.append(self._log(f"using {llm_alias}"))
        self._dbg(log, pipeline_id, "llm_resolved", alias=llm_alias, stage="planner")

        plan_feedback = state.get("plan_feedback", "")
        self._dbg(log, pipeline_id, "plan_start",
                  iteration=iteration + 1,
                  feasible_subtask_count=len(feasible),
                  has_overseer_notes=bool(overseer_notes),
                  overseer_notes_chars=len(overseer_notes),
                  has_plan_feedback=bool(plan_feedback),
                  plan_approved=state.get("plan_approved", False))

        # Log plan feedback visibly in the UI log
        if plan_feedback:
            log.append(self._log(f"re-planning with user feedback: {plan_feedback[:LOG_INPUT_MAX_CHARS]}"))

        rework_context = (
            f"\n\nOverseer feedback from previous attempt (most recent):\n{overseer_notes[-2000:]}"
            if overseer_notes else ""
        )

        # Plan feedback from planning_approval gate
        plan_refs = state.get("plan_refs") or []
        if plan_feedback and plan_refs:
            active_repos = {k: v for k, v in LOCAL_DEV_REPOS.items() if k in ACTIVE_REPOS}
            plan_feedback = expand_at_refs(plan_feedback, plan_refs, active_repos, max_lines=150)
        plan_feedback_context = (
            f"\n\nUser feedback on the previous plan — address this specifically:\n{plan_feedback}"
            if plan_feedback else ""
        )

        global_ctx = get_global_context()
        web_ctx = web_search(" ".join(t.get("description", "") for t in feasible[:3]), max_results=2)

        prompt = f"""Feasible subtasks:
{json.dumps(feasible, indent=2)}

Ticket summary: {state['ticket_data'].get('summary', '')}
Acceptance criteria: {json.dumps(state['ticket_data'].get('acceptance_criteria', []), indent=2)}
{rework_context}{plan_feedback_context}

Available repos: {list(LOCAL_DEV_REPOS.keys())}

{f"Project guidelines (MUST follow):{chr(10)}{state.get('guidelines', '')}" if state.get('guidelines') else ""}

{f"Project context (global knowledge):{chr(10)}{global_ctx}" if global_ctx else ""}

{f"Web search results:{chr(10)}{web_ctx}" if web_ctx else ""}

Create a concrete per-repo implementation plan."""

        self._dbg(log, pipeline_id, "llm_call_start",
                  model=llm_alias, prompt_chars=len(prompt),
                  prompt_lines=prompt.count("\n"),
                  rework_iteration=iteration,
                  has_plan_feedback=bool(plan_feedback))

        t0 = time.monotonic()
        response = llm.invoke([
            {"role": "system", "content": _SYSTEM},
            HumanMessage(content=prompt),
        ])
        llm_ms = int((time.monotonic() - t0) * 1000)

        raw_content = response.content
        self._dbg(log, pipeline_id, "llm_call_done",
                  llm_ms=llm_ms, response_chars=len(raw_content),
                  response_preview=raw_content[:300].replace("\n", " "))

        try:
            parsed = _parse_enriched_plan(raw_content)
            assignments = parsed.get("assignments", {})
            reasoning = parsed.get("reasoning", "")
            for repo, task in assignments.items():
                if reasoning and not task.get("why"):
                    task["why"] = reasoning
            # Detect if enriched format was used
            has_changes = any(
                task.get("changes") for task in assignments.values() if isinstance(task, dict)
            )
            self._dbg(log, pipeline_id, "json_parse_ok",
                      repos_assigned=list(assignments.keys()),
                      reasoning_chars=len(reasoning),
                      enriched_format=has_changes)
        except Exception as e:
            self._dbg(log, pipeline_id, "json_parse_failed",
                      error=str(e), raw_preview=raw_content[:400].replace("\n", " "))
            assignments = {}
            reasoning = ""

        log.append(self._log(f"{len(assignments)} repos assigned: {list(assignments.keys())}"))
        log.append(self._reasoning(reasoning[:300]))

        # Set up git worktrees for each assigned repo
        for repo_name in assignments:
            if repo_name in LOCAL_DEV_REPOS and LOCAL_DEV_REPOS[repo_name].exists():
                try:
                    t0 = time.monotonic()
                    worktree = setup_worker_worktree(
                        LOCAL_DEV_REPOS[repo_name],
                        state["pipeline_id"],
                        repo_name,
                    )
                    wt_ms = int((time.monotonic() - t0) * 1000)
                    assignments[repo_name]["worktree_path"] = str(worktree)
                    log.append(self._log(f"worktree ready for {repo_name} at {worktree}"))
                    self._dbg(log, pipeline_id, "worktree_created",
                              repo=repo_name, worktree_path=str(worktree), setup_ms=wt_ms)
                except Exception as e:
                    log.append(self._log(f"worktree setup failed for {repo_name}: {e}"))
                    self._dbg(log, pipeline_id, "worktree_failed",
                              repo=repo_name, error=str(e))
            else:
                self._dbg(log, pipeline_id, "repo_not_found",
                          repo=repo_name,
                          expected_path=str(LOCAL_DEV_REPOS.get(repo_name, "unknown")))

        _itok, _otok = extract_tokens(response)

        # Persist plan to session file
        plan_md = f"# Implementation Plan (iteration {iteration + 1})\n\n"
        plan_md += f"**Reasoning:** {reasoning}\n\n"
        for repo_name, task in assignments.items():
            plan_md += f"## {repo_name}\n"
            plan_md += f"**Why:** {task.get('why', '')}\n\n"
            plan_md += f"**Files to modify:** {task.get('files_to_modify', [])}\n\n"
            plan_md += f"**Files to create:** {task.get('files_to_create', [])}\n\n"
            plan_md += f"**Instructions:**\n{task.get('instructions', '')}\n\n"
        write_session_file(pipeline_id, "plan.md", plan_md)

        # Build clarifying questions
        raw_questions = parsed.get("questions", []) if 'parsed' in dir() else []
        plan_questions = [
            {**q, "id": f"plan_q{i}", "stage": "plan", "user_answer": None,
             "allows_custom": True}
            for i, q in enumerate(raw_questions[:5])
        ]
        # Detect uncertain paths in files_to_create
        for repo_name, task in assignments.items():
            for fpath in task.get("files_to_create", []):
                if len(plan_questions) >= 5:
                    break
                if _is_uncertain_path(fpath):
                    desc = fpath.replace("UNKNOWN:", "").strip()
                    suggestions = _suggest_paths(repo_name, desc, state)
                    qid = f"plan_q{len(plan_questions)}_path"
                    plan_questions.append({
                        "id": qid,
                        "stage": "plan",
                        "question": f"Where should '{desc}' be created in {repo_name}?",
                        "suggestions": [{"label": s, "value": s} for s in suggestions],
                        "allows_custom": True,
                        "user_answer": None,
                        "context": f"files_to_create in {repo_name}",
                        "_repo": repo_name,
                        "_original_path": fpath,
                    })
        if plan_questions:
            log.append(self._log(f"{len(plan_questions)} clarifying question(s) for user"))

        result = {
            "worker_assignments": assignments,
            "plan_reasoning": reasoning,
            "plan_feedback": "",
            "plan_questions": plan_questions,
            "iteration_count": iteration + 1,
            "log_events": log,
            **token_update_for_stage(state, "planner", _itok, _otok),
        }
        if state.get("plan_feedback"):
            result["plan_approved"] = False
        return result


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = TaskPlannerAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)


# ── Routing functions (referenced by graph.yaml dotpath) ──────────────────────


def _now() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S")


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
    """Pass-through node: logs dispatch info, resets plan_approved to avoid re-triggering gate on rework."""
    repos = list(state.get("worker_assignments", {}).keys())
    log = [
        f"[{_now()}] start_workers: ── DISPATCHING WORKERS ──",
        f"[{_now()}] start_workers: sending code-worker agents to {len(repos)} repo(s): {repos}",
    ]
    for repo, task in state.get("worker_assignments", {}).items():
        files_modify = task.get("files_to_modify", [])
        files_create = task.get("files_to_create", [])
        if files_modify:
            log.append(f"[{_now()}] start_workers[{repo}]: modify: {files_modify}")
        if files_create:
            log.append(f"[{_now()}] start_workers[{repo}]: create: {files_create}")
    return {
        "log_events": log,
        "plan_approved": False,
    }


def route_to_workers(state: PipelineState) -> list[Send]:
    """Send API router — dispatches one code_worker per assigned repo in parallel."""
    return [
        Send("code_worker", {
            "pipeline_id": state["pipeline_id"],
            "current_repo": repo,
            "current_task": task,
            "ticket_data": state["ticket_data"],
            "overseer_notes": state.get("overseer_notes", ""),
        })
        for repo, task in state["worker_assignments"].items()
    ]


def route_to_test_agents(state: PipelineState) -> list[Send]:
    """Send API router — dispatches one test_agent per assigned repo in parallel."""
    return [
        Send("test_agent", {
            "pipeline_id": state["pipeline_id"],
            "current_repo": repo,
            "current_task": task,
            "ticket_data": state["ticket_data"],
            "code_diffs": state.get("code_diffs", {}),
            "overseer_notes": state.get("overseer_notes", ""),
            "guidelines": state.get("guidelines", ""),
        })
        for repo, task in state.get("worker_assignments", {}).items()
    ]


def route_task_planner(state: PipelineState):
    """
    Single router from task_planner that handles both paths:
    - plan NOT yet approved → return "planning_approval" (interrupt fires, user reviews)
    - plan approved         → return list[Send] to fan out workers
    """
    if state.get("plan_approved") and state.get("worker_assignments"):
        return [
            Send("code_worker", {
                "pipeline_id": state["pipeline_id"],
                "current_repo": repo,
                "current_task": task,
                "ticket_data": state["ticket_data"],
                "overseer_notes": state.get("overseer_notes", ""),
            })
            for repo, task in state["worker_assignments"].items()
        ]
    return "planning_approval"
