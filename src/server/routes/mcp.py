"""
MCP server management routes — /mcp-servers CRUD, status, test, OAuth flow.
Extracted from main.py (~250 lines).
"""
import json
import shlex
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse

from src.db.connection import get_db
from src.utils.time_helpers import now_iso

router = APIRouter(tags=["mcp"])


# ── Helpers ───────────────────────────────────────────────────────────────────


def _load_mcp_servers() -> list[dict]:
    """Load MCP servers from DB."""
    db = get_db()
    row = db.fetchone("SELECT value FROM app_config WHERE key = 'MCP_SERVERS'")
    if not row or not row[0]:
        return []
    try:
        return json.loads(row[0]) or []
    except Exception:
        return []


def _save_mcp_servers(servers: list[dict]) -> None:
    """Save MCP servers to DB."""
    db = get_db()
    with db.transaction() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
            ("MCP_SERVERS", json.dumps(servers), now_iso()),
        )


def _normalize_server(raw: dict, name_hint: str = "") -> dict:
    """Normalize any MCP server config format into the pipeline's internal format."""
    s = dict(raw)

    if isinstance(s.get("command"), list):
        parts = s["command"]
        s["command"] = parts[0] if parts else ""
        s["args"] = parts[1:]

    if s.get("type") == "local" or s.get("type") == "stdio":
        s.setdefault("transport", "stdio")
        s.pop("type", None)
    elif s.get("type") == "http":
        s.setdefault("transport", "http")
        s.pop("type", None)

    s.setdefault("transport", "stdio")
    s.setdefault("enabled", False)

    if not s.get("name"):
        if name_hint:
            s["name"] = name_hint
        else:
            args = s.get("args", [])
            cmd = s.get("command", "")
            candidate = next((a for a in reversed(args) if not a.startswith("-") and "/" in a), None)
            if candidate:
                s["name"] = candidate.split("/")[-1].split("@")[0]
            else:
                s["name"] = cmd.split("/")[-1] or "mcp-server"

    return s


# ── Routes ────────────────────────────────────────────────────────────────────


@router.get("/mcp-servers")
async def get_mcp_servers():
    """List all configured MCP servers."""
    return _load_mcp_servers()


@router.post("/mcp-servers")
async def manage_mcp_server(body: dict):
    """
    Manage MCP server registry.
    action=add:    {command: str} or {url: str} or full JSON config
    action=remove: {name: str}
    action=toggle: {name: str, enabled: bool}
    action=update: {name: str, command: str}
    """
    from src.tools.mcp_tools import _mlog

    action = body.get("action")
    servers = _load_mcp_servers()

    if action == "add":
        cmd_str = body.get("command", "")
        if isinstance(cmd_str, list):
            cmd_str = ""
        else:
            cmd_str = cmd_str.strip() if cmd_str else ""
        url = body.get("url", "").strip()

        # JSON mode: full server config
        if body.get("transport") or body.get("type") or (body.get("name") and (url or cmd_str or body.get("command"))):
            server = _normalize_server({k: v for k, v in body.items() if k != "action"})
            if not server.get("name"):
                raise HTTPException(status_code=400, detail="Could not derive server name — add a 'name' field")
            if any(s["name"] == server["name"] for s in servers):
                raise HTTPException(status_code=409, detail=f"Server '{server['name']}' already exists")
            servers.append(server)
            _save_mcp_servers(servers)
            _mlog("server_added", server=server["name"], transport=server.get("transport"))
            return {"added": server["name"], "server": server}

        if not cmd_str and not url:
            raise HTTPException(status_code=400, detail="command, url, or full JSON config required")

        if url:
            parsed = urlparse(url)
            name = body.get("name") or parsed.netloc.split(".")[0]
            server = {
                "name": name,
                "transport": "http",
                "url": url,
                "headers": body.get("headers", {}),
                "enabled": False,
            }
        else:
            parts = shlex.split(cmd_str)
            name = body.get("name")
            if not name:
                for p in parts:
                    if p.startswith("mcp-"):
                        name = p[4:]
                        break
            if not name:
                name = parts[-1].split("/")[-1].replace("-", "_").split()[0]
            server = {
                "name": name,
                "transport": "stdio",
                "command": parts[0],
                "args": parts[1:],
                "enabled": False,
            }

        if any(s["name"] == server["name"] for s in servers):
            raise HTTPException(status_code=409, detail=f"Server '{server['name']}' already exists")
        servers.append(server)
        _save_mcp_servers(servers)
        _mlog("server_added", server=server["name"], transport=server.get("transport"))
        return {"added": server["name"], "server": server}

    elif action == "remove":
        name = body.get("name", "")
        servers = [s for s in servers if s["name"] != name]
        _save_mcp_servers(servers)
        _mlog("server_removed", server=name)
        return {"removed": name}

    elif action == "toggle":
        name = body.get("name", "")
        enabled = body.get("enabled", True)
        for s in servers:
            if s["name"] == name:
                s["enabled"] = enabled
                break
        _save_mcp_servers(servers)
        _mlog("server_toggled", server=name, enabled=enabled)
        return {"toggled": name, "enabled": enabled}

    elif action == "update":
        name = body.get("name", "")
        cmd_str = body.get("command", "").strip()
        for s in servers:
            if s["name"] == name:
                if cmd_str:
                    parts = shlex.split(cmd_str)
                    s["command"] = parts[0]
                    s["args"] = parts[1:]
                break
        _save_mcp_servers(servers)
        _mlog("server_updated", server=name)
        return {"updated": name}

    raise HTTPException(status_code=400, detail=f"Unknown action: {action}")


@router.get("/mcp-servers/status")
async def mcp_servers_status(force: bool = Query(default=False)):
    """Test all MCP servers and return their status."""
    import asyncio
    from src.tools.mcp_tools import list_mcp_tools

    servers = _load_mcp_servers()
    results = {}

    async def _test_one(server: dict) -> dict:
        tools, error = list_mcp_tools(server, timeout=8)
        status = "live" if tools else "error"
        return {
            "name": server["name"],
            "status": status if server.get("enabled", True) else "disabled",
            "tools": tools,
            "tool_count": len(tools),
            "error": error or "",
        }

    # Test all in parallel
    tasks = [asyncio.to_thread(_test_one_sync, s) for s in servers]
    if tasks:
        done = await asyncio.gather(*tasks, return_exceptions=True)
        for r in done:
            if isinstance(r, dict):
                results[r["name"]] = r
            elif isinstance(r, Exception):
                pass

    # Update last_status in DB
    for s in servers:
        if s["name"] in results:
            s["last_status"] = results[s["name"]]["status"]
            s["last_tools"] = results[s["name"]]["tools"]
    _save_mcp_servers(servers)

    return results


def _test_one_sync(server: dict) -> dict:
    """Synchronous test helper for asyncio.to_thread."""
    from src.tools.mcp_tools import list_mcp_tools
    tools, error = list_mcp_tools(server, timeout=8)
    status = "live" if tools else "error"
    return {
        "name": server["name"],
        "status": status if server.get("enabled", True) else "disabled",
        "tools": tools,
        "tool_count": len(tools),
        "error": error or "",
    }


@router.get("/mcp-servers/test")
async def mcp_server_test(name: str = Query(...)):
    """Test a single MCP server by name."""
    import asyncio
    servers = _load_mcp_servers()
    server = next((s for s in servers if s["name"] == name), None)
    if not server:
        raise HTTPException(status_code=404, detail=f"Server '{name}' not found")

    result = await asyncio.to_thread(_test_one_sync, server)

    # Update last_status
    for s in servers:
        if s["name"] == name:
            s["last_status"] = result["status"]
            s["last_tools"] = result["tools"]
            if result["status"] == "live":
                s["enabled"] = True
            break
    _save_mcp_servers(servers)

    return result