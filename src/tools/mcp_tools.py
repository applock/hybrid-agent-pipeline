"""
MCP Tools — calls enabled MCP servers before agent LLM invocations.

Design: Don't bind MCP tools to the LLM directly (local models don't reliably
produce function-call JSON). Instead, call MCP tools separately, inject results
as plain text context into the LLM prompt. The LLM gets the info without needing
to produce tool-call syntax.

Migrated from: tools/mcp_tools.py
"""
import datetime
import json
import logging
import subprocess
from pathlib import Path
from typing import Optional

from src.tools.baseTool import AbstractTool
from src.core.registry import register_tool

# ── MCP debug logger ──────────────────────────────────────────────────────────
# Always-on (independent of DEBUG_MODE). Writes JSON-lines to mcpDebug.log.
# Covers: server add, tool list, tool call, success, failure, resolution.

_MCP_LOG_FILE = Path(__file__).parent.parent.parent / "mcpDebug.log"
_mcp_logger = logging.getLogger("mcp.debug")
if not _mcp_logger.handlers:
    _fh = logging.FileHandler(_MCP_LOG_FILE, encoding="utf-8")
    _fh.setFormatter(logging.Formatter("%(message)s"))
    _mcp_logger.addHandler(_fh)
    _mcp_logger.setLevel(logging.DEBUG)
    _mcp_logger.propagate = False


def _mlog(event: str, server: str = "", **kwargs) -> None:
    """Write one JSON-line entry to mcpDebug.log."""
    entry = {
        "@timestamp": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
        "event": event,
        "server": server,
        **{k: v for k, v in kwargs.items() if v is not None},
    }
    _mcp_logger.debug(json.dumps(entry))


# ── DB helpers ────────────────────────────────────────────────────────────────

def _try_refresh_token(server: dict) -> bool:
    """Attempt to refresh an OAuth token using the stored refresh_token.
    Updates the server dict in-place and persists to DB. Returns True if refreshed."""
    refresh_token = server.get("oauth_refresh_token")
    token_endpoint = server.get("oauth_token_endpoint")
    if not refresh_token or not token_endpoint:
        return False
    import time as _time  # noqa: PLC0415
    # Refresh if expired or within 5 minutes of expiry
    expires_at = server.get("oauth_expires_at", 0)
    if expires_at and _time.time() < expires_at - 300:
        return False  # still valid
    try:
        import requests as _req  # noqa: PLC0415
        resp = _req.post(token_endpoint, data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": "hybrid-agent-pipeline",
        }, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=10)
        if not resp.ok:
            _mlog("oauth_refresh_failed", server=server.get("name","?"),
                  status=resp.status_code, body=resp.text[:200])
            return False
        data = resp.json()
        new_token = data.get("access_token")
        if not new_token:
            return False
        server["headers"] = server.get("headers", {})
        server["headers"]["Authorization"] = f"Bearer {new_token}"
        if data.get("refresh_token"):
            server["oauth_refresh_token"] = data["refresh_token"]
        if data.get("expires_in"):
            server["oauth_expires_at"] = _time.time() + int(data["expires_in"])
        # Persist the refreshed token to DB
        try:
            from pathlib import Path as _P  # noqa: PLC0415
            import sqlite3 as _s, json as _j  # noqa: PLC0415
            db = _P(__file__).parent.parent.parent / "sessions.db"
            conn = _s.connect(db)
            row = conn.execute("SELECT value FROM app_config WHERE key='MCP_SERVERS'").fetchone()
            if row:
                servers = _j.loads(row[0])
                for s in servers:
                    if s["name"] == server["name"]:
                        s.update({k: server[k] for k in
                                  ("headers","oauth_refresh_token","oauth_expires_at","oauth_token_endpoint")
                                  if k in server})
                        break
                conn.execute("INSERT OR REPLACE INTO app_config (key,value,updated_at) VALUES (?,?,datetime('now'))",
                             ("MCP_SERVERS", _j.dumps(servers)))
                conn.commit()
            conn.close()
        except Exception:
            pass
        _mlog("oauth_token_refreshed", server=server.get("name","?"))
        return True
    except Exception as exc:
        _mlog("oauth_refresh_exception", server=server.get("name","?"), error=str(exc)[:200])
        return False


def _get_enabled_servers() -> list[dict]:
    """Load enabled MCP servers from DB."""
    try:
        import sqlite3  # noqa: PLC0415
        db = Path(__file__).parent.parent.parent / "sessions.db"
        if not db.exists():
            return []
        conn = sqlite3.connect(db)
        row = conn.execute("SELECT value FROM app_config WHERE key='MCP_SERVERS'").fetchone()
        conn.close()
        if not row or not row[0]:
            return []
        servers = json.loads(row[0])
        return [s for s in servers if s.get("enabled", True)]
    except Exception:
        return []


# ── Command resolution ────────────────────────────────────────────────────────

def _resolve_cmd(server: dict) -> list[str]:
    """
    Build the subprocess command list from server config.
    Handles two storage formats:
      - command="uvx --from git+..." args=[]  (legacy: whole command in one string)
      - command="uvx" args=["--from", "git+...", "server-name"]  (correct split)
    Also resolves tool names like 'uvx', 'npx', 'cds-mcp' to their full PATH so
    subprocess can find them even when running inside a Python venv with a restricted PATH.
    Falls back to known Node/Homebrew binary dirs when shutil.which returns None.
    """
    import shlex, shutil  # noqa: PLC0415
    raw_cmd = server.get("command", "")
    stored_args = server.get("args", [])
    name = server.get("name", "?")

    # If command contains spaces and no args → split it (legacy format)
    if " " in raw_cmd and not stored_args:
        parts = shlex.split(raw_cmd)
    else:
        parts = [raw_cmd] + list(stored_args)

    if not parts:
        _mlog("resolve_cmd_empty", server=name, raw_cmd=raw_cmd)
        return []

    exe = parts[0]
    full_exe = shutil.which(exe)

    if not full_exe:
        # shutil.which misses binaries in nvm/Homebrew dirs not on the venv PATH
        search_dirs = [
            Path.home() / ".nvm/versions/node",
            Path("/opt/homebrew/bin"),
            Path("/usr/local/bin"),
        ]
        candidates = []
        for d in search_dirs:
            if d.name == "node" and d.is_dir():
                for ver_dir in sorted(d.iterdir(), reverse=True):
                    candidate = ver_dir / "bin" / exe
                    if candidate.exists():
                        candidates.append(candidate)
            else:
                candidate = d / exe
                if candidate.exists():
                    candidates.append(candidate)
        if candidates:
            full_exe = str(candidates[0])
            _mlog("resolve_cmd_fallback", server=name, exe=exe, resolved=full_exe,
                  note="not on venv PATH, found via nvm/Homebrew search")
        else:
            _mlog("resolve_cmd_not_found", server=name, exe=exe,
                  searched=[str(d) for d in search_dirs])

    if full_exe:
        parts[0] = full_exe

    _mlog("resolve_cmd", server=name, exe=exe, full_exe=full_exe or "NOT_FOUND",
          cmd=" ".join(parts[:4]) + ("..." if len(parts) > 4 else ""))
    return parts


# ── Tool call helpers ─────────────────────────────────────────────────────────

def call_mcp_tool(server: dict, tool_name: str, arguments: dict,
                  timeout: int = 8) -> Optional[str]:
    """Call a single MCP tool. Supports stdio and HTTP transports."""
    transport = server.get("transport", "stdio")
    name = server.get("name", "?")
    _mlog("tool_call_start", server=name, tool=tool_name, transport=transport,
          arguments_keys=list(arguments.keys()))
    if transport == "http":
        return _call_mcp_http(server, tool_name, arguments, timeout)
    return _call_mcp_stdio(server, tool_name, arguments, timeout)


def _call_mcp_stdio(server: dict, tool_name: str, arguments: dict,
                    timeout: int = 8) -> Optional[str]:
    """Call MCP tool via stdio subprocess with proper MCP initialize handshake."""
    name = server.get("name", "?")
    cmd = _resolve_cmd(server)
    if not cmd:
        _mlog("tool_call_error", server=name, tool=tool_name, error="empty command after resolution")
        return None

    init_msg = json.dumps({
        "jsonrpc": "2.0", "id": 0, "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "hybrid-agent-pipeline", "version": "1.0"},
        }
    })
    initialized_notif = json.dumps({
        "jsonrpc": "2.0", "method": "notifications/initialized", "params": {}
    })
    call_msg = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    })
    input_data = init_msg + "\n" + initialized_notif + "\n" + call_msg + "\n"

    try:
        _mlog("tool_call_stdio_spawn", server=name, tool=tool_name,
              cmd=cmd[0], timeout=timeout)
        result = subprocess.run(
            cmd, input=input_data, capture_output=True, text=True, timeout=timeout
        )
        if result.returncode != 0 or not result.stdout.strip():
            _mlog("tool_call_stdio_bad_exit", server=name, tool=tool_name,
                  returncode=result.returncode,
                  stderr=result.stderr.strip()[:200] if result.stderr else "",
                  stdout=result.stdout.strip()[:100] if result.stdout else "")
            return None
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                if data.get("id") == 1:
                    content = data.get("result", {}).get("content", [])
                    if content:
                        text = "\n".join(
                            c.get("text", "") for c in content if isinstance(c, dict)
                        ).strip()
                        _mlog("tool_call_success", server=name, tool=tool_name,
                              result_chars=len(text))
                        return text
            except json.JSONDecodeError:
                pass
        _mlog("tool_call_no_result", server=name, tool=tool_name,
              stdout_lines=len(result.stdout.splitlines()))
        return None
    except subprocess.TimeoutExpired:
        _mlog("tool_call_timeout", server=name, tool=tool_name, timeout=timeout)
        return None
    except Exception as exc:
        _mlog("tool_call_exception", server=name, tool=tool_name, error=str(exc)[:200])
        return None


def _call_mcp_http(server: dict, tool_name: str, arguments: dict,
                   timeout: int = 8) -> Optional[str]:
    """Call MCP tool via HTTP transport."""
    name = server.get("name", "?")
    try:
        import requests  # noqa: PLC0415
        _try_refresh_token(server)  # auto-refresh if token near expiry
        url = server.get("url", "").rstrip("/")
        headers = {"Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream",
                   **server.get("headers", {})}
        payload = {
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
        _mlog("tool_call_http_send", server=name, tool=tool_name, url=url, timeout=timeout)
        resp = requests.post(url, json=payload, headers=headers, timeout=timeout)
        _mlog("tool_call_http_recv", server=name, tool=tool_name,
              status=resp.status_code, content_type=resp.headers.get("Content-Type",""),
              body_preview=resp.text[:200])
        if not resp.ok:
            _mlog("tool_call_http_error", server=name, tool=tool_name,
                  status=resp.status_code, body=resp.text[:200])
            return None

        # Parse response — handle both plain JSON and SSE (event: message\ndata: {...})
        body = resp.text.strip()
        data = None
        ct = resp.headers.get("Content-Type", "")
        if "text/event-stream" in ct or body.startswith("event:"):
            for line in body.splitlines():
                if line.startswith("data:"):
                    try:
                        data = json.loads(line[5:].strip())
                        break
                    except json.JSONDecodeError:
                        pass
        else:
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                for line in body.splitlines():
                    if line.startswith("data:"):
                        try:
                            data = json.loads(line[5:].strip())
                            break
                        except json.JSONDecodeError:
                            pass

        if data is None:
            _mlog("tool_call_no_result", server=name, tool=tool_name, body=body[:200])
            return None

        content = data.get("result", {}).get("content", [])
        if content:
            text = "\n".join(
                c.get("text", "") for c in content if isinstance(c, dict)
            ).strip()
            _mlog("tool_call_success", server=name, tool=tool_name, result_chars=len(text))
            return text
        _mlog("tool_call_no_result", server=name, tool=tool_name, response=str(data)[:200])
        return None
    except Exception as exc:
        _mlog("tool_call_exception", server=name, tool=tool_name, error=str(exc)[:200])
        return None


# ── Tool list ─────────────────────────────────────────────────────────────────

def list_mcp_tools(server: dict, timeout: int = 5) -> tuple[list[str], Optional[str]]:
    """Return (tool_names, error_or_None) for a server."""
    transport = server.get("transport", "stdio")
    name = server.get("name", "?")
    _mlog("list_tools_start", server=name, transport=transport, timeout=timeout)

    if transport == "http":
        _try_refresh_token(server)  # auto-refresh if token near expiry
        try:
            import requests  # noqa: PLC0415
            url = server.get("url", "").rstrip("/")
            headers = {"Content-Type": "application/json",
                       "Accept": "application/json, text/event-stream",
                       **server.get("headers", {})}
            payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
            _mlog("list_tools_http_send", server=name, url=url)
            resp = requests.post(url, json=payload, headers=headers, timeout=timeout)
            _mlog("list_tools_http_recv", server=name, status=resp.status_code,
                  content_type=resp.headers.get("Content-Type", ""),
                  body_preview=resp.text[:200])
            if resp.status_code == 401:
                err = "401 Unauthorized — re-authenticate via 🔑 button"
                _mlog("list_tools_error", server=name, status=401, error=err, body=resp.text[:200])
                return [], err
            if resp.status_code == 403:
                err = "403 Forbidden — check token permissions"
                _mlog("list_tools_error", server=name, status=403, error=err)
                return [], err
            if not resp.ok:
                err = f"HTTP {resp.status_code}: {resp.text[:100]}"
                _mlog("list_tools_error", server=name, status=resp.status_code, error=err)
                return [], err

            # Parse response — may be plain JSON or SSE (event: message\ndata: {...})
            body = resp.text.strip()
            data = None
            content_type = resp.headers.get("Content-Type", "")
            if "text/event-stream" in content_type or body.startswith("event:"):
                # SSE: extract JSON from `data:` lines
                for line in body.splitlines():
                    if line.startswith("data:"):
                        try:
                            data = json.loads(line[5:].strip())
                            break
                        except json.JSONDecodeError:
                            pass
            else:
                try:
                    data = json.loads(body)
                except json.JSONDecodeError:
                    # Last resort: try finding data: in mixed response
                    for line in body.splitlines():
                        if line.startswith("data:"):
                            try:
                                data = json.loads(line[5:].strip())
                                break
                            except json.JSONDecodeError:
                                pass

            if data is None:
                err = f"Could not parse response (content-type: {content_type}): {body[:100]}"
                _mlog("list_tools_parse_error", server=name, error=err)
                return [], err

            if "error" in data:
                err = data["error"].get("message", str(data["error"]))[:150]
                _mlog("list_tools_jsonrpc_error", server=name, error=err)
                return [], err

            tools = [t["name"] for t in data.get("result", {}).get("tools", []) if isinstance(t, dict)]
            _mlog("list_tools_success", server=name, transport="http", tools=tools)
            return tools, None
        except Exception as exc:
            err = str(exc)[:100]
            _mlog("list_tools_exception", server=name, transport="http", error=err)
            return [], err

    # stdio — MCP handshake: initialize → notifications/initialized → tools/list
    cmd = _resolve_cmd(server)
    if not cmd:
        err = "empty command after resolution"
        _mlog("list_tools_error", server=name, error=err)
        return [], err

    try:
        init_msg = json.dumps({
            "jsonrpc": "2.0", "id": 0, "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "hybrid-agent-pipeline", "version": "1.0"},
            }
        })
        initialized_notif = json.dumps({
            "jsonrpc": "2.0", "method": "notifications/initialized", "params": {}
        })
        list_msg = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        input_data = init_msg + "\n" + initialized_notif + "\n" + list_msg + "\n"

        _mlog("list_tools_stdio_spawn", server=name, cmd=cmd[0],
              full_cmd=" ".join(cmd[:4]) + ("..." if len(cmd) > 4 else ""))
        result = subprocess.run(
            cmd, input=input_data, capture_output=True, text=True, timeout=timeout
        )

        if result.returncode != 0:
            err = (result.stderr or result.stdout or "non-zero exit")[:150]
            _mlog("list_tools_bad_exit", server=name, returncode=result.returncode,
                  stderr=result.stderr.strip()[:200] if result.stderr else "",
                  error=err)
            return [], err

        stdout = result.stdout.strip()
        if not stdout:
            err = f"No response from server — {result.stderr.strip()[:100] if result.stderr else 'empty response'}"
            _mlog("list_tools_empty_response", server=name, error=err,
                  stderr=result.stderr.strip()[:100] if result.stderr else "")
            return [], err

        tools = []
        for line in stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                result_data = data.get("result", {})
                if "tools" in result_data:
                    tools = [t["name"] for t in result_data["tools"] if isinstance(t, dict)]
            except json.JSONDecodeError:
                pass

        _mlog("list_tools_success", server=name, transport="stdio", tools=tools,
              stdout_lines=len(stdout.splitlines()))
        return tools, None

    except subprocess.TimeoutExpired:
        err = f"Timed out after {timeout}s — run '{' '.join(cmd[:3])}...' manually first to pre-install"
        _mlog("list_tools_timeout", server=name, timeout=timeout, cmd=cmd[0], error=err)
        return [], err
    except FileNotFoundError:
        err = f"Executable not found: '{cmd[0] if cmd else '?'}' — is it installed and on PATH?"
        _mlog("list_tools_not_found", server=name, exe=cmd[0] if cmd else "?", error=err)
        return [], err
    except Exception as exc:
        err = str(exc)[:120]
        _mlog("list_tools_exception", server=name, error=err)
        return [], err


# ── Agent context gathering ───────────────────────────────────────────────────

def gather_mcp_context(query: str, tool_hint: str = "",
                       pipeline_id: str = "unknown") -> str:
    """
    Call all enabled MCP servers and gather relevant context for the query.
    Returns a formatted string to append to LLM prompts, or "" if nothing found.

    tool_hint: prefix to prefer when selecting tools (e.g. "search", "get", "query")
    """
    servers = _get_enabled_servers()
    _mlog("gather_context_start", server="*", pipeline_id=pipeline_id,
          enabled_servers=[s["name"] for s in servers], query=query[:100],
          tool_hint=tool_hint)

    if not servers:
        return ""

    from src.utils.logger import dbg  # noqa: PLC0415
    results = []

    for server in servers:
        tools, error = list_mcp_tools(server)
        if not tools:
            dbg([], pipeline_id, "mcp_tools", "no_tools",
                server=server["name"], error=error)
            continue

        preferred = [t for t in tools if tool_hint and t.startswith(tool_hint)]
        search_tools = [t for t in tools if any(
            k in t for k in ("search", "query", "find", "get", "lookup", "read")
        )]
        chosen = (preferred or search_tools or tools)[:1]

        for tool_name in chosen:
            dbg([], pipeline_id, "mcp_tools", "calling_tool",
                server=server["name"], tool=tool_name, query=query[:100])
            result = call_mcp_tool(server, tool_name, {"query": query, "q": query,
                                                        "path": query, "text": query})
            if result:
                results.append(f"[MCP:{server['name']}:{tool_name}]\n{result[:2000]}")
                dbg([], pipeline_id, "mcp_tools", "tool_result",
                    server=server["name"], tool=tool_name, chars=len(result))
            break  # one tool per server is enough

    _mlog("gather_context_done", server="*", pipeline_id=pipeline_id,
          servers_with_results=len(results), total_chars=sum(len(r) for r in results))

    if not results:
        return ""
    return "\n\n".join(results)
