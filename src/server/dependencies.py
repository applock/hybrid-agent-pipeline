"""
FastAPI dependency injection — shared state access via app.state.

Instead of global variables (pipelines dict, _graph, _oauth_state),
route handlers receive these via Depends() injection. This enables:
- Testability (mock dependencies in tests)
- Multiple app instances (each with own state)
- Clear ownership of shared resources
"""
from __future__ import annotations

from typing import Any

from fastapi import Request


def get_graph(request: Request):
    """Get the compiled LangGraph instance."""
    return request.app.state.graph


def get_pipelines(request: Request) -> dict[str, dict]:
    """Get the in-memory pipeline registry dict."""
    return request.app.state.pipelines


def get_oauth_state(request: Request) -> dict[str, dict]:
    """Get the OAuth PKCE state store."""
    return request.app.state.oauth_state


def get_db_pool(request: Request):
    """Get the database connection pool."""
    from src.db.connection import get_db
    return get_db()


def get_config_cache(request: Request):
    """Get the config cache instance."""
    from src.cache.config_cache import get_config_cache as _get_cache
    return _get_cache()