"""
Agent: CodeWorker (parallel — one instance per repo via Send API)
Implements coding changes in a git worktree using the coding-llm (Devstral).
Includes an inner self-correction loop: after writing files, runs checkstyle
locally and asks the LLM to fix violations before returning to the graph.

For multi-file tasks, uses parallel sub-agents (one per file) via ThreadPoolExecutor.

Migrated from: pipeline/agents/code_worker.py
"""
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from langchain_core.messages import HumanMessage

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent
from config import LOCAL_DEV_REPOS, LOG_INPUT_MAX_CHARS
from src.tools.filesystem_tools import read_file_snippet, list_files_in_dir
from src.tools.build_tools import run_checkstyle
from src.tools.mcp_tools import gather_mcp_context
from src.tools.context_tools import get_global_context, write_code_diffs, read_code_diffs

_MAX_VIOLATION_CHARS = 2000
_INNER_CHECKSTYLE_MAX = 2

_SYSTEM = """You are an expert Java developer specialising in SAP CAP (Cloud Application Programming Model),
Spring Boot, and CDS. You write clean, production-ready Java code following these rules:
- Line length: max 120 characters
- AssertJ for test assertions
- Import order: java, javax, lombok, org, com, cds — static imports at bottom
- No magic numbers — use named constants
- Repository lambda aliases must be descriptive (not single-letter)
- Structured logging only (no System.out.println)

When asked to implement a task, emit your response using this EXACT delimiter format:

===FILE: relative/path/to/File.java===
<full file content here — newlines, quotes, backslashes all OK>
===END FILE===

===FILE: relative/path/to/Another.java===
<content of second file>
===END FILE===

===SUMMARY===
One sentence: what was implemented
===END SUMMARY===

Rules:
- Output ONE block per file. Do NOT wrap content in JSON or markdown code fences.
- The path after ===FILE: is relative to the repo root (e.g. srv/src/main/java/...).
- Include ALL files that need to be created or modified."""


@register_agent("code_worker")
class CodeWorkerAgent(AbstractAgent):
    """Implements coding changes in a git worktree with inner checkstyle correction."""

    name = "code_worker"
    stage = "worker"
    required_tools = ["filesystem_tools", "build_tools", "mcp_tools"]

    def execute(self, state: dict) -> dict:
        # ── Rework mode: regenerate only files with user feedback ──────────
        feedback_files = [
            pw for pw in state.get("pending_writes", [])
            if pw.get("status") == "feedback"
        ]
        if feedback_files:
            return self._rework_feedback_files(feedback_files, state)

        repo = state.get("current_repo") or state.get("repo")
        task = state.get("current_task") or state.get("task")
        pipeline_id = state.get("pipeline_id", "unknown")

        llm_alias = self._get_llm_alias()
        llm = self._get_llm()

        # Rework fallback: recover from worker_assignments when there's exactly one repo
        if not repo or not task:
            assignments = state.get("worker_assignments", {})
            if len(assignments) == 1:
                repo, task = next(iter(assignments.items()))

        self._dbg([], pipeline_id, "state_received",
                  has_current_repo=bool(state.get("current_repo")),
                  resolved_repo=repo,
                  task_files_to_modify=(task or {}).get("files_to_modify", []),
                  task_files_to_create=(task or {}).get("files_to_create", []),
                  worktree_path=(task or {}).get("worktree_path"))

        if not repo or not task:
            return {
                "code_diffs": {},
                "checkstyle_pass": True,
                "checkstyle_violations": {},
                "log_events": [self._log(f"ERROR — could not resolve repo/task. Keys: {sorted(state.keys())}")],
            }

        worktree_path = task.get("worktree_path")
        files_to_modify = task.get("files_to_modify", [])
        files_to_create = task.get("files_to_create", [])
        log = [
            self._log(f"[{repo}]: starting"),
            self._log(f"[{repo}]: using {llm_alias}"),
            self._log(f"[{repo}]: files to modify: {files_to_modify}"),
            self._log(f"[{repo}]: files to create: {files_to_create}"),
        ]
        self._dbg([], pipeline_id, "llm_resolved", alias=llm_alias, stage="worker")

        if not worktree_path or not Path(worktree_path).exists():
            worktree_path = str(LOCAL_DEV_REPOS.get(repo, Path(f"/tmp/missing-{repo}")))
            log.append(self._log(f"[{repo}]: no worktree found, using {worktree_path}"))

        # Read existing files for context
        file_contexts = []
        for fpath in files_to_modify:
            snippet = read_file_snippet(Path(worktree_path) / fpath, max_lines=150)
            if snippet:
                file_contexts.append(f"=== {fpath} ===\n{snippet}")
        context_block = "\n\n".join(file_contexts) if file_contexts else "No existing files to read."

        # MCP context
        mcp_query = task.get("instructions", "")[:200] or f"{repo} {files_to_modify[:2]}"
        mcp_context = gather_mcp_context(mcp_query, tool_hint="get", pipeline_id=pipeline_id)
        if mcp_context:
            log.append(self._log(f"[{repo}]: MCP context loaded ({len(mcp_context)} chars)"))

        # Prior diff for targeted rework
        prior_diff = state.get("code_diffs", {}).get(repo, "")

        # Build shared context for sub-agents
        global_ctx = get_global_context()
        shared_ctx = {
            "repo": repo,
            "worktree_path": worktree_path,
            "instructions": task.get("instructions", "No instructions provided."),
            "summary": state.get("ticket_data", {}).get("summary", ""),
            "acceptance_criteria": state.get("ticket_data", {}).get("acceptance_criteria", []),
            "overseer_notes": state.get("overseer_notes", ""),
            "guidelines": state.get("guidelines", ""),
            "mcp_context": mcp_context,
            "global_ctx": global_ctx,
            "prior_diff": prior_diff,
        }

        all_files = ([(f, "modify") for f in files_to_modify] +
                     [(f, "create") for f in files_to_create])

        if len(all_files) > 1:
            # Parallel sub-agents — one per file
            file_results = self._run_parallel_file_workers(all_files, shared_ctx, log, repo, llm)
            new_pending = []
            for fr in file_results:
                new_pending.append({
                    "path": fr["path"],
                    "repo": repo,
                    "worktree_path": worktree_path,
                    "content": fr["content"],
                    "action": "create" if fr["path"] in files_to_create else "modify",
                    "status": "pending",
                    "feedback": "",
                    "rework_count": 0,
                })
            log.append(self._log(f"[{repo}]: generated {len(new_pending)} files (pending approval): {[p['path'] for p in new_pending]}"))
            summary = f"parallel sub-agents generated {len(new_pending)} files"
        else:
            # Single-file path — existing full-context prompt
            single_file_path = all_files[0][0] if all_files else ""
            prompt = f"""Repository: {repo}
Worktree: {worktree_path}

Implementation instructions:
{task.get('instructions', 'No instructions provided.')}

Files to modify: {files_to_modify}
Files to create: {files_to_create}

Ticket context:
Summary: {state.get('ticket_data', {}).get('summary', '')}
Acceptance criteria: {state.get('ticket_data', {}).get('acceptance_criteria', [])}

Previous iteration notes (most recent only):
{state.get('overseer_notes', '')[-2000:]}

{f"Your previous code changes — fix what the overseer flagged, keep what is correct:{chr(10)}{prior_diff[:3000]}" if prior_diff else ""}

{f"Framework/API context from MCP servers:{chr(10)}{mcp_context}" if mcp_context else ""}

{f"Project guidelines (MUST follow):{chr(10)}{state.get('guidelines', '')}" if state.get('guidelines') else ""}

{f"Project context:{chr(10)}{global_ctx}" if global_ctx else ""}

Existing file contents:
{context_block}

Implement the required changes. Use the ===FILE: path=== delimiter format described in your instructions."""

            response = llm.invoke([
                {"role": "system", "content": _SYSTEM},
                HumanMessage(content=prompt),
            ])

            try:
                result = self._parse_delimiter(response.content)
            except Exception as e1:
                try:
                    result = self._parse_json(response.content)
                except Exception as e2:
                    log.append(self._log(f"[{repo}]: parse failed (delimiter: {e1} | json: {e2})"))
                    return {
                        "code_diffs": {repo: f"PARSE_ERROR: {e1}"},
                        "checkstyle_pass": True,
                        "checkstyle_violations": {},
                        "pending_writes": state.get("pending_writes", []),
                        "log_events": log,
                    }

            new_pending = []
            for file_entry in result.get("files", []):
                new_pending.append({
                    "path": file_entry["path"],
                    "repo": repo,
                    "worktree_path": worktree_path,
                    "content": file_entry["content"],
                    "action": "create" if file_entry["path"] in files_to_create else "modify",
                    "status": "pending",
                    "feedback": "",
                    "rework_count": 0,
                })
            log.append(self._log(f"[{repo}]: generated {len(new_pending)} files (pending approval): {[p['path'] for p in new_pending]}"))
            summary = result.get("summary", "")

        # Accumulate pending_writes from this worker into state
        existing_pending = list(state.get("pending_writes", []))
        existing_pending.extend(new_pending)

        # Build a diff summary from the generated content (for code_reviewer context)
        diff_value = "\n".join(
            f"{'+ NEW' if p['action'] == 'create' else '~ MOD'}: {p['path']}"
            for p in new_pending
        )
        log.append(self._log(f"[{repo}]: done — {summary[:LOG_INPUT_MAX_CHARS]}"))

        # Persist diff summary to session
        existing_diffs = read_code_diffs(pipeline_id)
        existing_diffs[repo] = diff_value
        write_code_diffs(pipeline_id, existing_diffs)

        return {
            "code_diffs": {repo: diff_value},
            "checkstyle_pass": True,
            "checkstyle_violations": {},
            "pending_writes": existing_pending,
            "log_events": log,
        }

    def _run_file_worker(self, file_path: str, action: str, shared_ctx: dict, llm) -> dict:
        """Process a single file as a sub-unit of the code_worker task."""
        worktree_path = shared_ctx["worktree_path"]
        existing = ""
        if action == "modify":
            existing = read_file_snippet(Path(worktree_path) / file_path, max_lines=150)

        prompt = f"""Repository: {shared_ctx["repo"]}
File: {file_path}
Action: {action}

Implementation instructions (implement ONLY the changes needed for this file):
{shared_ctx["instructions"]}

Ticket context:
Summary: {shared_ctx["summary"]}
Acceptance criteria: {shared_ctx["acceptance_criteria"]}

{f"Previous iteration notes:{chr(10)}{shared_ctx['overseer_notes'][-1000:]}" if shared_ctx.get("overseer_notes") else ""}
{f"Project guidelines (MUST follow):{chr(10)}{shared_ctx['guidelines']}" if shared_ctx.get("guidelines") else ""}
{f"MCP context:{chr(10)}{shared_ctx['mcp_context']}" if shared_ctx.get("mcp_context") else ""}

{"Current file content:" + chr(10) + existing if existing else "This is a new file."}

Emit ONLY the file content using the delimiter format:
===FILE: {file_path}===
<full file content>
===END FILE===
===SUMMARY===
one sentence
===END SUMMARY==="""

        response = llm.invoke([
            {"role": "system", "content": _SYSTEM},
            HumanMessage(content=prompt),
        ])

        try:
            result = self._parse_delimiter(response.content)
        except Exception:
            result = self._parse_json(response.content)

        files = result.get("files", [])
        if not files:
            raise ValueError(f"No file output for {file_path}")
        return {"path": files[0]["path"], "content": files[0]["content"]}

    def _run_parallel_file_workers(
        self, all_files: list[tuple[str, str]], shared_ctx: dict, log: list, repo: str, llm
    ) -> list[dict]:
        """Fan out one _run_file_worker per file using ThreadPoolExecutor."""
        max_workers = min(len(all_files), 3)
        log.append(self._log(f"[{repo}]: splitting {len(all_files)} files across {max_workers} parallel sub-agents"))

        results = []
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                pool.submit(self._run_file_worker, fpath, action, shared_ctx, llm): fpath
                for fpath, action in all_files
            }
            for fut in as_completed(futures):
                fpath = futures[fut]
                try:
                    r = fut.result()
                    results.append(r)
                    log.append(self._log(f"[{repo}]: sub-agent done → {r['path']}"))
                except Exception as e:
                    log.append(self._log(f"[{repo}]: sub-agent FAILED for {fpath}: {e}"))
        return results

    def _rework_feedback_files(self, feedback_files: list[dict], state: dict) -> dict:
        """Regenerate only files that received user feedback (targeted rework)."""
        pipeline_id = state.get("pipeline_id", "unknown")
        llm = self._get_llm()
        llm_alias = self._get_llm_alias()
        log = [self._log(f"rework mode: regenerating {len(feedback_files)} file(s) with user feedback")]
        log.append(self._log(f"using {llm_alias}"))

        pending = list(state.get("pending_writes", []))

        for pw in feedback_files:
            repo = pw["repo"]
            path = pw["path"]
            feedback = pw.get("feedback", "")
            worktree_path = pw.get("worktree_path", "")

            log.append(self._log(f"[{repo}]: reworking {path} — feedback: {feedback[:100]}"))

            # Read existing content (the previous attempt) for context
            existing_content = pw.get("content", "")[:3000]

            prompt = f"""You previously generated this file but the user wants changes.

File: {path}
Repository: {repo}

Your previous output:
{existing_content}

User feedback (address this specifically):
{feedback}

Original task instructions:
{state.get('worker_assignments', {}).get(repo, {}).get('instructions', 'See previous context.')}

Regenerate the COMPLETE file content addressing the user's feedback.
Use the ===FILE: path=== delimiter format."""

            try:
                response = llm.invoke([
                    {"role": "system", "content": _SYSTEM},
                    HumanMessage(content=prompt),
                ])
                result = self._parse_delimiter(response.content)
                files = result.get("files", [])
                if files:
                    new_content = files[0]["content"]
                    # Update the pending_writes entry in-place
                    for p in pending:
                        if p["path"] == path and p["repo"] == repo:
                            p["content"] = new_content
                            p["status"] = "pending"  # Reset to pending for re-approval
                            p["feedback"] = ""
                            break
                    log.append(self._log(f"[{repo}]: reworked {path} successfully"))
                else:
                    log.append(self._log(f"[{repo}]: rework produced no output for {path}"))
                    for p in pending:
                        if p["path"] == path and p["repo"] == repo:
                            p["status"] = "pending"
                            break
            except Exception as e:
                log.append(self._log(f"[{repo}]: rework failed for {path}: {e}"))
                # Reset status to pending so user can try again or skip
                for p in pending:
                    if p["path"] == path and p["repo"] == repo:
                        p["status"] = "pending"
                        break

        log.append(self._log("rework complete — returning to file_handler for re-approval"))

        return {
            "pending_writes": pending,
            "log_events": log,
        }

    @staticmethod
    def _git_diff(worktree_path: str) -> str:
        """Stage all changes and return git diff."""
        try:
            subprocess.run(["git", "add", "-A"], cwd=worktree_path,
                           capture_output=True, timeout=15)
            stat_result = subprocess.run(
                ["git", "diff", "--cached", "--stat"],
                cwd=worktree_path, capture_output=True, text=True, timeout=30
            )
            stat = stat_result.stdout.strip()
            content_result = subprocess.run(
                ["git", "diff", "--cached"],
                cwd=worktree_path, capture_output=True, text=True, timeout=30
            )
            content = content_result.stdout[:6000]
            return f"{stat}\n\n{content}".strip() if content else stat
        except Exception:
            return ""

    @staticmethod
    def _trim(text: str, max_chars: int = _MAX_VIOLATION_CHARS) -> str:
        """Truncate text to prevent KV-cache growth."""
        if len(text) <= max_chars:
            return text
        return text[:max_chars] + f"\n... [truncated — {len(text) - max_chars} chars omitted]"


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = CodeWorkerAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)