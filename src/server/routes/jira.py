"""
Jira proxy routes — /jira/status, /jira/ticket, /jira/search
Extracted from main.py.
"""
from fastapi import APIRouter, Query, HTTPException

router = APIRouter(prefix="/jira", tags=["jira"])


@router.get("/status")
async def jira_status():
    """Check Jira connectivity and return backend type."""
    from src.tools.jira_mcp import is_jira_available, JIRA_BACKEND
    return {
        "available": is_jira_available(),
        "backend": JIRA_BACKEND,
    }


@router.get("/ticket")
async def jira_ticket(id: str = Query(...)):
    """Fetch a single Jira ticket by ID. Returns normalized ticket data."""
    from src.tools.jira_mcp import get_jira_issue
    try:
        ticket = get_jira_issue(id)
        # Add subtasks if available
        return ticket
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.get("/search")
async def jira_search(q: str = Query(default=""), limit: int = Query(default=8, le=20)):
    """Search Jira issues by ID prefix or summary text."""
    from src.tools.jira_mcp import search_jira_issues
    if not q or len(q) < 3:
        return []
    return search_jira_issues(q, max_results=limit)