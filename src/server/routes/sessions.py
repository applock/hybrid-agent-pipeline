"""
Session history routes — /sessions CRUD
Extracted from main.py.
"""
import json
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from src.server.models import SessionSummary
from src.db.connection import get_db

router = APIRouter(tags=["sessions"])


@router.get("/sessions", response_model=list[SessionSummary])
async def list_sessions(
    limit: int = Query(default=50, le=200),
    offset: int = Query(default=0, ge=0),
    q: str = Query(default=""),
):
    """List past pipeline sessions, newest first. Optional full-text search via `q`."""
    db = get_db()
    if q:
        pattern = f"%{q}%"
        rows = db.fetchall(
            "SELECT id, label, input_mode, status, quality_score, started_at, finished_at "
            "FROM sessions WHERE label LIKE ? OR ticket_data LIKE ? "
            "ORDER BY finished_at DESC, started_at DESC LIMIT ? OFFSET ?",
            (pattern, pattern, limit, offset),
        )
    else:
        rows = db.fetchall(
            "SELECT id, label, input_mode, status, quality_score, started_at, finished_at, localagent_path "
            "FROM sessions ORDER BY finished_at DESC, started_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
    result = []
    for r in rows:
        d = dict(r)
        lpath = d.get("localagent_path")
        d["files_missing"] = not bool(lpath and Path(lpath).exists())
        result.append(SessionSummary(**d))
    return result


@router.get("/sessions/{sid}")
async def get_session(sid: str):
    """Get full session detail. log_events and code_diffs are read from ~/.localagent/ files."""
    from src.tools.context_tools import read_session_log, read_code_diffs, _session_dir

    db = get_db()
    row = db.fetchone("SELECT * FROM sessions WHERE id = ?", (sid,))
    if not row:
        raise HTTPException(status_code=404, detail="Session not found")
    d = dict(row)
    localagent_path = d.get("localagent_path") or str(_session_dir(sid))
    files_missing = not Path(localagent_path).exists()
    d["log_events"] = read_session_log(sid) if not files_missing else []
    d["code_diffs"] = read_code_diffs(sid) if not files_missing else {}
    d["ticket_data"] = json.loads(d.get("ticket_data") or "{}")
    d["subtasks"] = json.loads(d.get("subtasks") or "[]")
    d["localagent_path"] = localagent_path
    d["files_missing"] = files_missing
    return d


@router.delete("/sessions/{sid}")
async def delete_session(sid: str):
    """Remove a session from history — clears DB row, in-memory state, and ~/.localagent/<sid>/."""
    import shutil
    from src.tools.context_tools import _session_dir

    db = get_db()
    with db.transaction() as conn:
        conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
    d = _session_dir(sid)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    return {"deleted": sid}