"""
Jira Integration Tool — supports two backends:

  mcp    (default) — calls mcp-atlassian via subprocess or active MCP server
  client           — calls Jira REST API directly via Bearer token

Both backends return the same normalised dict so callers are backend-agnostic.

Migrated from: tools/jira_mcp.py
"""
import json
import time
from functools import lru_cache

from src.tools.baseTool import AbstractTool
from src.core.registry import register_tool
from src.core.exceptions import ToolError
from config import JIRA_URL, JIRA_USER, JIRA_TOKEN, JIRA_BACKEND, MCP_JIRA_PORT


@register_tool("jira_mcp")
class JiraMcpTool(AbstractTool):
    """Jira issue fetching, searching, and updating via MCP or direct REST."""

    name = "jira_mcp"

    def execute(self, action: str = "get_issue", **kwargs) -> dict:
        """Dispatch to the appropriate Jira action."""
        if action == "get_issue":
            return self.get_jira_issue(**kwargs)
        elif action == "is_available":
            return {"available": self.is_jira_available()}
        elif action == "search":
            return {"results": self.search_jira_issues(**kwargs)}
        elif action == "update":
            self.update_jira_issue(**kwargs)
            return {"updated": True}
        else:
            raise ToolError(message=f"Unknown jira action: {action}", tool=self.name)

    # ── Public API ────────────────────────────────────────────────────────────

    def get_jira_issue(self, ticket_id: str = "", **kwargs) -> dict:
        """Fetch a Jira issue and return a normalised dict."""
        if JIRA_BACKEND == "client":
            return self._fetch_via_direct_client(ticket_id)
        # mcp backend — prefer active sap-jira MCP server, fall back to mcp-atlassian
        server = self.get_active_jira_mcp_server()
        if server:
            try:
                return self._fetch_via_sap_jira_mcp(ticket_id, server)
            except Exception as e:
                print(f"[jira] sap-jira MCP fetch failed ({e}) — falling back to mcp-atlassian")
        return self._fetch_via_mcp(ticket_id)

    def is_jira_available(self, **kwargs) -> bool:
        """Quick connectivity check."""
        backend = JIRA_BACKEND
        if backend == "mcp":
            try:
                import sqlite3
                from pathlib import Path
                db = Path(__file__).parent.parent.parent / "sessions.db"
                if not db.exists():
                    return False
                row = sqlite3.connect(str(db)).execute(
                    "SELECT value FROM app_config WHERE key='MCP_SERVERS'"
                ).fetchone()
                if not row:
                    return False
                servers = json.loads(row[0])
                return any(
                    s.get("enabled") and "jira" in s.get("name", "").lower()
                    and s.get("last_status") == "live"
                    for s in servers
                )
            except Exception:
                return False
        # client backend — direct REST check
        try:
            import requests
            if not JIRA_URL or not JIRA_TOKEN:
                return False
            url = f"{JIRA_URL.rstrip('/')}/rest/api/2/myself"
            resp = requests.get(url, headers={"Authorization": f"Bearer {JIRA_TOKEN}"},
                                timeout=5)
            return resp.status_code == 200
        except Exception:
            return False

    def search_jira_issues(self, query: str = "", max_results: int = 8, **kwargs) -> list[dict]:
        """Search Jira by ticket ID prefix or summary text."""
        try:
            import re
            import requests
            if not JIRA_URL or not JIRA_TOKEN:
                return []
            headers = {"Authorization": f"Bearer {JIRA_TOKEN}", "Accept": "application/json"}
            q = query.strip()
            if re.match(r'^[A-Z][A-Z0-9]+-\d*$', q.upper()):
                jql = f'key = "{q.upper()}" OR key ~ "{q.upper()}*" ORDER BY updated DESC'
            else:
                jql = f'summary ~ "{q}*" OR text ~ "{q}" ORDER BY updated DESC'
            url = f"{JIRA_URL.rstrip('/')}/rest/api/2/search"
            resp = requests.get(url, headers=headers, timeout=10,
                                params={"jql": jql, "maxResults": max_results,
                                        "fields": "summary,status,priority,assignee"})
            if not resp.ok:
                return []
            issues = resp.json().get("issues", [])
            return [
                {
                    "id": i["key"],
                    "summary": i["fields"].get("summary", ""),
                    "status": (i["fields"].get("status") or {}).get("name", ""),
                    "priority": (i["fields"].get("priority") or {}).get("name", ""),
                }
                for i in issues
            ]
        except Exception:
            return []

    def update_jira_issue(self, ticket_id: str = "", comment: str = "",
                          transition_name: str | None = None, **kwargs) -> None:
        """Post a comment and optionally transition a Jira issue."""
        if JIRA_BACKEND == "client":
            self._update_via_direct_client(ticket_id, comment, transition_name)
        else:
            self._update_via_mcp(ticket_id, comment, transition_name)

    # ── MCP backend ───────────────────────────────────────────────────────────

    def get_active_jira_mcp_server(self) -> dict | None:
        """Return the first enabled live Jira MCP server config from DB, or None."""
        try:
            import sqlite3
            from pathlib import Path
            db = Path(__file__).parent.parent.parent / "sessions.db"
            if not db.exists():
                return None
            row = sqlite3.connect(str(db)).execute(
                "SELECT value FROM app_config WHERE key='MCP_SERVERS'"
            ).fetchone()
            if not row:
                return None
            servers = json.loads(row[0])
            return next(
                (s for s in servers
                 if s.get("enabled") and "jira" in s.get("name", "").lower()
                 and s.get("last_status") == "live"),
                None,
            )
        except Exception:
            return None

    def _fetch_via_sap_jira_mcp(self, ticket_id: str, server: dict) -> dict:
        """Call jira_get_issue tool on the active sap-jira MCP server."""
        from src.tools.mcp_tools import call_mcp_tool
        result = call_mcp_tool(server, "jira_get_issue", {"issue_key": ticket_id}, timeout=15)
        if not result:
            raise RuntimeError(f"jira_get_issue returned no content for {ticket_id}")
        try:
            raw = json.loads(result)
        except Exception:
            raw = {"summary": result, "id": ticket_id}
        if isinstance(raw, str):
            raw = json.loads(raw)
        fields = raw.get("fields", raw)
        description = fields.get("description") or raw.get("description") or ""
        if isinstance(description, dict):
            description = self._adf_to_text(description)
        return {
            "id": raw.get("key", ticket_id),
            "summary": raw.get("summary") or fields.get("summary", ""),
            "description": description,
            "components": [c.get("name", c) if isinstance(c, dict) else c
                           for c in (raw.get("components") or fields.get("components", []))],
            "labels": raw.get("labels") or fields.get("labels", []),
            "priority": (raw.get("priority") or fields.get("priority") or {}).get("name", ""),
            "status": (raw.get("status") or fields.get("status") or {}).get("name", ""),
            "assignee": ((raw.get("assignee") or fields.get("assignee") or {}).get("displayName", "")),
            "subtasks": [
                {"id": s.get("key", ""), "summary": (s.get("fields", {}) or {}).get("summary", s.get("summary", ""))}
                for s in (fields.get("subtasks") or raw.get("subtasks") or [])
            ],
        }

    def _fetch_via_mcp(self, ticket_id: str) -> dict:
        """Call mcp-atlassian via subprocess."""
        try:
            payload = json.dumps({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "jira_get_issue", "arguments": {"issue_key": ticket_id}},
            })
            result = self._run_subprocess(
                ["uvx", "mcp-atlassian",
                 "--jira-url", JIRA_URL,
                 "--jira-username", JIRA_USER,
                 "--jira-api-token", JIRA_TOKEN],
                input_data=payload, timeout=30
            )
            if result.returncode != 0 or not result.stdout.strip():
                raise RuntimeError(f"mcp-atlassian error: {result.stderr[:200]}")

            response = json.loads(result.stdout)
            content = response.get("result", {}).get("content", [{}])
            raw_text = content[0].get("text", "{}") if content else "{}"
            raw = json.loads(raw_text)
            return self._normalise_mcp_response(ticket_id, raw)

        except (ToolError, json.JSONDecodeError, RuntimeError) as e:
            print(f"[jira] MCP fetch failed ({e}) — falling back to stub")
            return self._fetch_stub(ticket_id)

    def _update_via_mcp(self, ticket_id: str, comment: str, transition_name: str | None) -> None:
        """Post a comment via mcp-atlassian."""
        try:
            payload = json.dumps({
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "jira_add_comment",
                           "arguments": {"issue_key": ticket_id, "comment": comment}},
            })
            self._run_subprocess(
                ["uvx", "mcp-atlassian",
                 "--jira-url", JIRA_URL,
                 "--jira-username", JIRA_USER,
                 "--jira-api-token", JIRA_TOKEN],
                input_data=payload, timeout=30
            )
        except Exception as e:
            print(f"[jira] MCP update failed for {ticket_id}: {e}")

    def _normalise_mcp_response(self, ticket_id: str, raw: dict) -> dict:
        """Map mcp-atlassian response to normalised schema."""
        description = raw.get("description") or raw.get("fields", {}).get("description") or ""
        if isinstance(description, dict):
            description = self._adf_to_text(description)
        fields = raw.get("fields", raw)
        return {
            "id": raw.get("key", ticket_id),
            "summary": raw.get("summary") or fields.get("summary", ""),
            "description": description,
            "components": [c.get("name", c) if isinstance(c, dict) else c
                           for c in (raw.get("components") or fields.get("components", []))],
            "labels": raw.get("labels") or fields.get("labels", []),
            "priority": (raw.get("priority") or fields.get("priority") or {}).get("name", ""),
            "status": (raw.get("status") or fields.get("status") or {}).get("name", ""),
            "assignee": ((raw.get("assignee") or fields.get("assignee") or {}).get("displayName", "")),
        }

    # ── Direct client backend ─────────────────────────────────────────────────

    def _fetch_via_direct_client(self, ticket_id: str) -> dict:
        """Use direct REST (Bearer token) to fetch a Jira issue."""
        try:
            return self._fetch_via_rest(ticket_id)
        except Exception as e:
            msg = str(e)
            if not msg and hasattr(e, 'response') and e.response is not None:
                msg = f"HTTP {e.response.status_code}: {e.response.text[:200]}"
            elif not msg:
                msg = type(e).__name__
            raise RuntimeError(f"Jira fetch failed for {ticket_id}: {msg}") from e

    def _update_via_direct_client(self, ticket_id: str, comment: str,
                                  transition_name: str | None) -> None:
        try:
            from atlassian import Jira
            jira = self._get_jira_client()
            jira.issue_add_comment(ticket_id, comment)
            if transition_name:
                for t in jira.get_issue_transitions(ticket_id):
                    if t["name"].lower() == transition_name.lower():
                        jira.issue_transition(ticket_id, t["id"])
                        break
        except ImportError:
            print(f"[jira] atlassian-python-api not installed — skipping update for {ticket_id}")
        except Exception as e:
            print(f"[jira] direct client update failed for {ticket_id}: {e}")

    @staticmethod
    @lru_cache(maxsize=1)
    def _get_jira_client():
        from atlassian import Jira
        if not JIRA_URL:
            raise ValueError("JIRA_URL not set in .env")
        if not JIRA_TOKEN:
            raise ValueError("JIRA_TOKEN not set in .env")
        return Jira(url=JIRA_URL, token=JIRA_TOKEN)

    def _fetch_via_rest(self, ticket_id: str) -> dict:
        """Direct REST call with retry on 429."""
        import requests
        if not JIRA_URL or not JIRA_TOKEN:
            raise ValueError("JIRA_URL and JIRA_TOKEN must be set in .env")
        url = f"{JIRA_URL.rstrip('/')}/rest/api/2/issue/{ticket_id}"
        headers = {"Authorization": f"Bearer {JIRA_TOKEN}", "Accept": "application/json"}

        for attempt in range(3):
            resp = requests.get(url, headers=headers, timeout=15)
            if resp.status_code == 429:
                try:
                    wait = min(int(resp.headers.get("Retry-After", "10")), 60)
                except (ValueError, OverflowError):
                    wait = 10
                if attempt < 2:
                    time.sleep(wait)
                    continue
            if resp.status_code == 403:
                raise RuntimeError(
                    f"Jira 403 — Basic Auth is disabled. "
                    f"Ensure JIRA_TOKEN is a PAT. Body: {resp.text[:200]}"
                )
            resp.raise_for_status()
            issue = resp.json()
            fields = issue.get("fields", {})
            description = fields.get("description") or ""
            if isinstance(description, dict):
                description = self._adf_to_text(description)
            return {
                "id": issue["key"],
                "summary": fields.get("summary", ""),
                "description": description,
                "components": [c["name"] for c in fields.get("components", [])],
                "labels": fields.get("labels", []),
                "priority": (fields.get("priority") or {}).get("name", ""),
                "status": (fields.get("status") or {}).get("name", ""),
                "assignee": (fields.get("assignee") or {}).get("displayName", ""),
            }
        raise RuntimeError(f"Jira rate-limited after 3 attempts for {ticket_id}")

    # ── Shared helpers ────────────────────────────────────────────────────────

    @staticmethod
    def _adf_to_text(node: dict) -> str:
        """Recursively extract plain text from Atlassian Document Format."""
        if node.get("type") == "text":
            return node.get("text", "")
        return " ".join(JiraMcpTool._adf_to_text(child) for child in node.get("content", []) if child)

    @staticmethod
    def _fetch_stub(ticket_id: str) -> dict:
        """Fallback stub when no Jira backend is reachable."""
        print(f"[jira] WARNING: returning stub data for {ticket_id}")
        return {
            "id": ticket_id,
            "summary": f"[STUB] Ticket {ticket_id}",
            "description": "Stub data — Jira backend not reachable.",
            "components": [], "labels": [], "priority": "Medium",
            "status": "In Progress", "assignee": "",
        }


# ── Backward-compatible function API ──────────────────────────────────────────
_tool = JiraMcpTool()


def get_jira_issue(ticket_id: str) -> dict:
    return _tool.get_jira_issue(ticket_id=ticket_id)


def is_jira_available() -> bool:
    return _tool.is_jira_available()


def search_jira_issues(query: str, max_results: int = 8) -> list[dict]:
    return _tool.search_jira_issues(query=query, max_results=max_results)


def update_jira_issue(ticket_id: str, comment: str, transition_name: str | None = None) -> None:
    _tool.update_jira_issue(ticket_id=ticket_id, comment=comment, transition_name=transition_name)