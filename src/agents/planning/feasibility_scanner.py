"""
Agent: FeasibilityScanner
Scans ~/nexusdev repos and H2 schema to determine which modules are affected
and whether the subtasks are implementable with the current codebase.

Uses ThreadPoolExecutor for parallel I/O (repo scan, grep, H2, MCP, web search).

Migrated from: pipeline/agents/feasibility_scanner.py
"""
import json
import time
from concurrent.futures import ThreadPoolExecutor

from langchain_core.messages import HumanMessage

from src.agents.baseAgent import AbstractAgent
from src.core.registry import register_agent
from src.utils.time_helpers import extract_tokens, token_update_for_stage
from config import LOCAL_DEV_REPOS, ACTIVE_REPOS
from src.tools.filesystem_tools import grep_codebase, list_java_packages, read_file_snippet
from src.tools.build_tools import get_h2_schema_summary
from src.tools.mcp_tools import gather_mcp_context
from src.tools.context_tools import get_global_context
from src.tools.web_tools import web_search

_SYSTEM = """You are a senior software engineer. Given a list of subtasks and codebase information,
assess feasibility and identify exactly which files/packages need to change.

Respond ONLY with valid JSON:
{
  "feasible_subtasks": [
    {
      "id": 1,
      "description": "...",
      "affected_repos": ["sourcing-event-service"],
      "affected_packages": ["com.sap.sourcing.event.events.handlers"],
      "affected_files": ["srv/src/main/java/.../SourcingEventItemsDraftHandler.java"],
      "notes": "..."
    }
  ],
  "blocked_subtasks": [
    {"id": 2, "description": "...", "reason": "..."}
  ],
  "overall_feasible": true
}"""


@register_agent("feasibility_scanner")
class FeasibilityScannerAgent(AbstractAgent):
    """Scans repos and assesses subtask feasibility with parallel I/O."""

    name = "feasibility_scanner"
    stage = "planner"
    required_tools = ["filesystem_tools", "build_tools", "mcp_tools", "web_tools"]

    def execute(self, state: dict) -> dict:
        subtasks = state["subtasks"]
        pipeline_id = state["pipeline_id"]
        log = [self._log(f"scanning {len(subtasks)} subtasks")]

        llm_alias = self._get_llm_alias()
        llm = self._get_llm()
        log.append(self._log(f"using {llm_alias} ({'☁ cloud' if llm_alias == 'expert-llm' else '🖥 local'})"))
        self._dbg(log, pipeline_id, "llm_resolved", alias=llm_alias, stage="planner")

        self._dbg(log, pipeline_id, "scan_start",
                  subtask_count=len(subtasks),
                  subtask_descriptions=[t.get("description", "")[:60] for t in subtasks[:5]])

        affected_components = state["ticket_data"].get("affected_components", [])
        search_terms = [t["description"][:60] for t in subtasks[:5]]
        task_description = " ".join(t.get("description", "") for t in subtasks[:3])
        active_repo_paths = [p for n, p in LOCAL_DEV_REPOS.items() if n in ACTIVE_REPOS]
        skipped_inactive = [n for n in LOCAL_DEV_REPOS if n not in ACTIVE_REPOS]

        # ── Parallel I/O — all independent sources fetched concurrently ──────
        def _scan_repos():
            t0 = time.monotonic()
            info = {}
            exists = {}
            for repo_name, repo_path in LOCAL_DEV_REPOS.items():
                if repo_name not in ACTIVE_REPOS:
                    continue
                e = repo_path.exists()
                exists[repo_name] = e
                if e:
                    info[repo_name] = {"packages": list_java_packages(repo_path)[:30]}
            return info, exists, int((time.monotonic() - t0) * 1000)

        def _grep():
            t0 = time.monotonic()
            results = {}
            for term in search_terms:
                hits = grep_codebase(term, active_repo_paths)
                if hits:
                    results[term] = hits[:5]
            return results, int((time.monotonic() - t0) * 1000)

        with ThreadPoolExecutor(max_workers=5) as pool:
            fut_repos = pool.submit(_scan_repos)
            fut_grep = pool.submit(_grep)
            fut_h2 = pool.submit(get_h2_schema_summary)
            fut_mcp = pool.submit(gather_mcp_context, task_description, "search", pipeline_id)
            fut_global = pool.submit(get_global_context)
            fut_web = pool.submit(web_search, task_description, 3)

            repo_info, repo_exists, repo_scan_ms = fut_repos.result()
            grep_results, grep_ms = fut_grep.result()
            h2_summary = fut_h2.result()
            mcp_context = fut_mcp.result()
            global_ctx = fut_global.result()
            web_context = fut_web.result()

        self._dbg(log, pipeline_id, "repo_scan_done",
                  repo_scan_ms=repo_scan_ms,
                  repos_found=[k for k, v in repo_exists.items() if v],
                  repos_missing=[k for k, v in repo_exists.items() if not v],
                  repos_skipped_inactive=skipped_inactive,
                  total_packages=sum(len(v["packages"]) for v in repo_info.values()))
        if skipped_inactive:
            log.append(self._log(f"skipping inactive repos: {skipped_inactive}"))

        self._dbg(log, pipeline_id, "grep_done",
                  grep_ms=grep_ms,
                  terms_searched=len(search_terms),
                  terms_with_hits=len(grep_results),
                  hit_summary={t: len(h) for t, h in grep_results.items()})

        self._dbg(log, pipeline_id, "h2_schema",
                  h2_chars=len(h2_summary),
                  h2_available=not h2_summary.startswith("H2"))

        if mcp_context:
            log.append(self._log(f"MCP context gathered ({len(mcp_context)} chars from enabled servers)"))
        else:
            log.append(self._log("no MCP servers active"))
        if web_context:
            log.append(self._log(f"web search results loaded ({len(web_context)} chars)"))

        prompt = f"""Subtasks to analyse:
{json.dumps(subtasks, indent=2)}

Affected components mentioned in ticket: {affected_components}

Available repos and Java packages:
{json.dumps(repo_info, indent=2)}

Grep hits for key terms:
{json.dumps(grep_results, indent=2)}

H2 schema summary:
{h2_summary}

{f"Additional context from MCP servers:{chr(10)}{mcp_context}" if mcp_context else ""}

{f"Web search results:{chr(10)}{web_context}" if web_context else ""}

{f"Project guidelines (MUST follow):{chr(10)}{state.get('guidelines', '')}" if state.get('guidelines') else ""}

{f"Project context (global knowledge):{chr(10)}{global_ctx}" if global_ctx else ""}

Assess feasibility and identify affected files for each subtask."""

        self._dbg(log, pipeline_id, "llm_call_start",
                  model=llm_alias, prompt_chars=len(prompt),
                  prompt_lines=prompt.count("\n"))

        t0 = time.monotonic()
        response = llm.invoke([
            {"role": "system", "content": _SYSTEM},
            HumanMessage(content=prompt),
        ])
        llm_ms = int((time.monotonic() - t0) * 1000)

        raw_content = response.content
        self._dbg(log, pipeline_id, "llm_call_done",
                  llm_ms=llm_ms, response_chars=len(raw_content),
                  response_preview=raw_content[:200].replace("\n", " "))

        try:
            report = self._parse_json(raw_content)
            feasible_count = len(report.get("feasible_subtasks", []))
            blocked_count = len(report.get("blocked_subtasks", []))
            self._dbg(log, pipeline_id, "json_parse_ok",
                      feasible_count=feasible_count,
                      blocked_count=blocked_count,
                      overall_feasible=report.get("overall_feasible"),
                      feasible_repos=list({
                          r for st in report.get("feasible_subtasks", [])
                          for r in st.get("affected_repos", [])
                      }),
                      blocked_reasons=[st.get("reason", "")[:80]
                                       for st in report.get("blocked_subtasks", [])])
        except Exception as e:
            self._dbg(log, pipeline_id, "json_parse_failed",
                      error=str(e), raw_preview=raw_content[:400].replace("\n", " "))
            report = {"feasible_subtasks": subtasks, "blocked_subtasks": [],
                      "overall_feasible": True, "parse_error": str(e)}
            feasible_count = len(subtasks)
            blocked_count = 0

        log.append(self._log(f"{feasible_count} feasible, {blocked_count} blocked"))
        blocked_summary = "; ".join(b.get("reason", "") for b in report.get("blocked_subtasks", [])[:2])
        log.append(self._reasoning(
            f"{feasible_count} feasible, {blocked_count} blocked" +
            (f" — blocked: {blocked_summary}" if blocked_summary else "")
        ))

        _itok, _otok = extract_tokens(response)
        return {
            "feasibility_report": report,
            "log_events": log,
            **token_update_for_stage(state, "planner", _itok, _otok),
        }


# ── Backward-compatible shim ──────────────────────────────────────────────────
_agent = FeasibilityScannerAgent()


def run(state: dict) -> dict:
    return _agent.execute(state)