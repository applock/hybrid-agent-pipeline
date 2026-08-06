"""
Context Tools — cross-platform persistent pipeline memory storage.

Layout:
  macOS/Linux:  ~/.localagent/
  Windows:      %LOCALAPPDATA%\\localagent\\  (fallback: ~\\localagent)

Files:
  global-context.md             — user-maintained cross-project knowledge
  <pipeline-id>/
    requirements.md             — extracted ACs + subtasks
    plan.md                     — task planner assignments per repo
    guidelines.md               — merged guidelines content for this run
    overseer_review.md          — overseer notes, appended each iteration
    expert_review.md            — code reviewer comments
    code_diffs.json             — all code changes per repo
    session.log                 — full log event history
    metadata.json               — token counts, timings, config snapshot

All writes are fire-and-forget (wrapped in try/except) — never block the pipeline.

Migrated from: tools/context_tools.py
"""
import json
import os
import platform
from pathlib import Path

from src.tools.baseTool import AbstractTool
from src.core.registry import register_tool


def _localagent_rootfolder() -> Path:
    """Return the cross-platform root for pipeline memory storage."""
    if platform.system() == "Windows":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        return base / "localagent"
    return Path.home() / ".localagent"


def _session_dir(pipeline_id: str) -> Path:
    return _localagent_rootfolder() / pipeline_id


@register_tool("context_tools")
class ContextTools(AbstractTool):
    """Pipeline memory — session files, global context, token tracking."""

    name = "context_tools"

    def execute(self, action: str = "read_global", **kwargs) -> dict:
        """Dispatch to the appropriate context action."""
        if action == "read_global":
            return {"content": self.get_global_context()}
        elif action == "save_global":
            self.save_global_context(**kwargs)
            return {"saved": True}
        elif action == "write_session":
            self.write_session_file(**kwargs)
            return {"written": True}
        elif action == "read_session":
            return {"content": self.read_session_file(**kwargs)}
        elif action == "write_diffs":
            self.write_code_diffs(**kwargs)
            return {"written": True}
        elif action == "read_diffs":
            return {"diffs": self.read_code_diffs(**kwargs)}
        else:
            return {"error": f"Unknown context action: {action}"}

    def get_global_context(self, **kwargs) -> str:
        """Read global-context.md. Returns empty string if file doesn't exist."""
        path = _localagent_rootfolder() / "global-context.md"
        try:
            return path.read_text(encoding="utf-8") if path.exists() else ""
        except Exception:
            return ""

    def save_global_context(self, content: str = "", **kwargs) -> None:
        """Write global-context.md, creating parent dirs as needed."""
        path = _localagent_rootfolder() / "global-context.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def write_session_file(self, pipeline_id: str = "", filename: str = "",
                           content: str = "", **kwargs) -> None:
        """Write a session file, creating dirs as needed. Silent on error."""
        try:
            d = _session_dir(pipeline_id)
            d.mkdir(parents=True, exist_ok=True)
            (d / filename).write_text(content, encoding="utf-8")
        except Exception:
            pass

    def append_log_line(self, pipeline_id: str = "", line: str = "", **kwargs) -> None:
        """Append one log line to session.log. Fire-and-forget."""
        try:
            d = _session_dir(pipeline_id)
            d.mkdir(parents=True, exist_ok=True)
            with open(d / "session.log", "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass

    def append_session_file(self, pipeline_id: str = "", filename: str = "",
                            content: str = "", **kwargs) -> None:
        """Append to a session file (creates it if missing). Silent on error."""
        try:
            d = _session_dir(pipeline_id)
            d.mkdir(parents=True, exist_ok=True)
            path = d / filename
            existing = path.read_text(encoding="utf-8") if path.exists() else ""
            separator = "\n\n---\n\n" if existing else ""
            path.write_text(existing + separator + content, encoding="utf-8")
        except Exception:
            pass

    def read_session_file(self, pipeline_id: str = "", filename: str = "", **kwargs) -> str:
        """Read a session file. Returns empty string if not found."""
        try:
            path = _session_dir(pipeline_id) / filename
            return path.read_text(encoding="utf-8") if path.exists() else ""
        except Exception:
            return ""

    def write_code_diffs(self, pipeline_id: str = "", code_diffs: dict = None, **kwargs) -> None:
        """Write code_diffs dict to code_diffs.json. Fire-and-forget."""
        if code_diffs is None:
            code_diffs = {}
        try:
            d = _session_dir(pipeline_id)
            d.mkdir(parents=True, exist_ok=True)
            (d / "code_diffs.json").write_text(json.dumps(code_diffs, indent=2), encoding="utf-8")
        except Exception:
            pass

    def read_code_diffs(self, pipeline_id: str = "", **kwargs) -> dict:
        """Read code_diffs from code_diffs.json. Returns {} on missing/error."""
        try:
            path = _session_dir(pipeline_id) / "code_diffs.json"
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except Exception:
            return {}

    def read_session_log(self, pipeline_id: str = "", **kwargs) -> list:
        """Read session.log as list of lines. Returns [] on missing."""
        try:
            path = _session_dir(pipeline_id) / "session.log"
            if not path.exists():
                return []
            return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        except Exception:
            return []

    def write_metadata(self, pipeline_id: str = "", metadata: dict = None, **kwargs) -> None:
        """Write metadata.json for a pipeline session. Silent on error."""
        if metadata is None:
            metadata = {}
        try:
            d = _session_dir(pipeline_id)
            d.mkdir(parents=True, exist_ok=True)
            (d / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        except Exception:
            pass

    def update_token_totals(self, local_in: int = 0, local_out: int = 0,
                            expert_in: int = 0, expert_out: int = 0, **kwargs) -> None:
        """Accumulate token counts into token-totals.json (never resets)."""
        try:
            path = _localagent_rootfolder() / "token-totals.json"
            _localagent_rootfolder().mkdir(parents=True, exist_ok=True)
            try:
                totals = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            except Exception:
                totals = {}
            totals["local_input_tokens"] = totals.get("local_input_tokens", 0) + local_in
            totals["local_output_tokens"] = totals.get("local_output_tokens", 0) + local_out
            totals["expert_input_tokens"] = totals.get("expert_input_tokens", 0) + expert_in
            totals["expert_output_tokens"] = totals.get("expert_output_tokens", 0) + expert_out
            totals["session_count"] = totals.get("session_count", 0) + 1
            path.write_text(json.dumps(totals, indent=2), encoding="utf-8")
        except Exception:
            pass

    def global_context_path(self, **kwargs) -> str:
        """Return the string path of global-context.md for display in the UI."""
        return str(_localagent_rootfolder() / "global-context.md")


    # ── Stage snapshot persistence ─────────────────────────────────────────────

    def write_stage_snapshot(
        self,
        pipeline_id: str = "",
        stage: str = "",
        seq: int = 0,
        input_summary: dict = None,
        output: dict = None,
        duration_ms: int = 0,
        llm_alias: str = "",
        token_usage: dict = None,
        iteration: int = 1,
        repo: str = "",
        **kwargs,
    ) -> str:
        """
        Write a JSON snapshot for one stage execution.

        File path: ~/.localagent/<pid>/stages/<seq>_<stage>[__<repo>][_iter<N>].json
        Returns the file path as a string, or "" on failure.
        """
        import datetime as _dt

        try:
            stages_dir = _session_dir(pipeline_id) / "stages"
            stages_dir.mkdir(parents=True, exist_ok=True)

            # Build filename: <seq>_<stage>[__<repo>][_iter<N>].json
            parts = [f"{seq:03d}_{stage}"]
            if repo:
                parts.append(f"__{repo}")
            if iteration > 1:
                parts.append(f"_iter{iteration}")
            filename = "".join(parts) + ".json"

            snapshot = {
                "stage": stage,
                "seq": seq,
                "iteration": iteration,
                "timestamp": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds"),
                "duration_ms": duration_ms,
                "llm_alias": llm_alias,
                "input_summary": input_summary or {},
                "output": output or {},
                "token_usage": token_usage or {},
            }
            if repo:
                snapshot["repo"] = repo

            path = stages_dir / filename
            path.write_text(json.dumps(snapshot, indent=2, default=str), encoding="utf-8")
            return str(path)
        except Exception:
            return ""

    def read_stage_snapshots(self, pipeline_id: str = "", **kwargs) -> list[dict]:
        """
        Read all stage snapshots for a pipeline, ordered by seq number.
        Returns a list of snapshot dicts, sorted by (seq, repo, iteration).
        """
        try:
            stages_dir = _session_dir(pipeline_id) / "stages"
            if not stages_dir.exists():
                return []

            snapshots = []
            for f in sorted(stages_dir.glob("*.json")):
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                    data["_filename"] = f.name
                    snapshots.append(data)
                except (json.JSONDecodeError, OSError):
                    continue

            # Sort by seq, then repo, then iteration
            snapshots.sort(key=lambda s: (s.get("seq", 0), s.get("repo", ""), s.get("iteration", 1)))
            return snapshots
        except Exception:
            return []


# ── Backward-compatible function API ──────────────────────────────────────────
_tool = ContextTools()

get_global_context = _tool.get_global_context
save_global_context = _tool.save_global_context
write_session_file = _tool.write_session_file
append_log_line = _tool.append_log_line
append_session_file = _tool.append_session_file
read_session_file = _tool.read_session_file
write_code_diffs = _tool.write_code_diffs
read_code_diffs = _tool.read_code_diffs
read_session_log = _tool.read_session_log
write_metadata = _tool.write_metadata
update_token_totals = _tool.update_token_totals
global_context_path = _tool.global_context_path
write_stage_snapshot = _tool.write_stage_snapshot
read_stage_snapshots = _tool.read_stage_snapshots
