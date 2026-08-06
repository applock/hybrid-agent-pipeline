"""
FastAPI application factory — creates and configures the app.

This replaces the monolithic main.py with a clean factory pattern.
The root main.py becomes a thin entrypoint that calls create_app().
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from src.db.migrations import run_migrations
from src.utils.logger import init_loggers


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan — startup and shutdown."""
    # ── Startup ───────────────────────────────────────────────────────────────
    init_loggers()
    run_migrations()

    # Initialize shared state on app.state (replaces global variables)
    app.state.pipelines = {}          # Active pipeline runs (was global `pipelines` dict)
    app.state.oauth_state = {}        # OAuth PKCE state store
    app.state.graph = None            # LangGraph compiled graph

    print("[startup] Building LangGraph from graph.yaml...")
    from src.core.graph_loader import build_graph
    app.state.graph = build_graph("graph.yaml")
    print("[startup] Graph ready.")

    # Warm up psutil CPU counter
    try:
        import psutil
        psutil.cpu_percent(interval=None)
    except Exception:
        pass

    # Initialize semantic cache (lazy — embedding model loads on first use)
    from src.cache.semantic_cache import get_semantic_cache
    get_semantic_cache()

    print("[startup] Server ready.")
    yield

    # ── Shutdown ──────────────────────────────────────────────────────────────
    from src.db.connection import DatabasePool
    DatabasePool.reset_instance()


def create_app() -> FastAPI:
    """
    Create and configure the FastAPI application.

    This is the main entry point — called by root main.py.
    """
    app = FastAPI(
        title="Agent Pipeline",
        version="3.0.0",
        lifespan=lifespan,
    )

    # Mount static UI files
    ui_dir = Path(__file__).parent.parent.parent / "ui"
    if ui_dir.exists():
        app.mount("/ui", StaticFiles(directory=str(ui_dir)), name="ui")

    # Register route modules
    _register_routes(app)

    return app


def _register_routes(app: FastAPI) -> None:
    """
    Register all route modules.

    Migrated routes are registered here as APIRouter includes.
    Routes still in main.py continue to work via the original app instance.
    """
    from src.server.routes.system import router as system_router
    from src.server.routes.landing import router as landing_router
    from src.server.routes.jira import router as jira_router
    from src.server.routes.sessions import router as sessions_router
    from src.server.routes.config import router as config_router
    from src.server.routes.mcp import router as mcp_router

    app.include_router(landing_router)
    app.include_router(system_router)
    app.include_router(jira_router)
    app.include_router(sessions_router)
    app.include_router(config_router)
    app.include_router(mcp_router)

    from src.server.routes.pipeline import router as pipeline_router
    app.include_router(pipeline_router)
