"""
System routes — health, stats, file search, cache stats.
Extracted from main.py.
"""
from fastapi import APIRouter, Query

router = APIRouter(tags=["system"])


@router.get("/system/stats")
async def system_stats():
    """CPU and memory usage for topbar sparklines."""
    try:
        import psutil
        return {
            "cpu": psutil.cpu_percent(interval=None),
            "memory": psutil.virtual_memory().percent,
        }
    except ImportError:
        return {"cpu": 0, "memory": 0}


@router.get("/cache/stats")
async def cache_stats():
    """Return semantic cache and config cache statistics."""
    from src.cache.semantic_cache import get_semantic_cache
    from src.cache.config_cache import get_config_cache

    semantic = get_semantic_cache()
    try:
        config_cache = get_config_cache()
        config_stats = config_cache.stats
    except Exception:
        config_stats = {"error": "not initialized"}

    return {
        "semantic_cache": semantic.stats,
        "config_cache": config_stats,
    }


@router.post("/cache/clear")
async def cache_clear():
    """Clear all caches (for debugging)."""
    from src.cache.semantic_cache import get_semantic_cache
    from src.cache.config_cache import get_config_cache

    get_semantic_cache().clear()
    try:
        get_config_cache().invalidate_all()
    except Exception:
        pass
    return {"cleared": True}


@router.get("/files/search")
async def search_files(q: str = Query(default=""), limit: int = Query(default=12, le=30)):
    """Search files by name across active repos (for @-mention picker)."""
    from src.core.baseConfig import get_settings
    from src.tools.filesystem_tools import search_files_by_name

    if not q or len(q) < 2:
        return []

    settings = get_settings()
    active_repos = {
        k: v for k, v in settings.LOCAL_DEV_REPOS.items()
        if k in settings.ACTIVE_REPOS
    }
    return search_files_by_name(active_repos, q, limit=limit)