"""
App configuration routes — /app-config, /config, /repos, /models, /global-context/*
Extracted from main.py.
"""
import json
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from src.db.connection import get_db
from src.db.schema import SETTINGS_SCHEMA, SETTINGS_KEYS
from src.utils.time_helpers import now_iso

router = APIRouter(tags=["config"])


# ── App Config (settings panel) ───────────────────────────────────────────────


@router.get("/app-config")
async def get_app_config():
    """Return all app settings with schema (label, section, type, description, current value)."""
    db = get_db()
    rows = db.fetchall("SELECT key, value FROM app_config")
    cfg = {r["key"]: r["value"] for r in rows}
    result = []
    for s in SETTINGS_SCHEMA:
        result.append({
            **s,
            "value": cfg.get(s["key"], s["default"]),
            "env_override": bool(os.getenv(s["key"], "")),
        })
    return result


@router.post("/app-config")
async def update_app_config(body: dict):
    """
    Update one or more config values. Persists to DB.
    Body: {"KEY": "value", ...}
    """
    ts = now_iso()
    db = get_db()
    with db.transaction() as conn:
        for key, value in body.items():
            if key in SETTINGS_KEYS:
                conn.execute(
                    "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, str(value), ts),
                )
    # Invalidate config cache
    try:
        from src.cache.config_cache import get_config_cache
        get_config_cache().invalidate_all()
    except Exception:
        pass
    # Apply to running process env
    import importlib
    import config as cfg_module
    for k, v in body.items():
        if k in SETTINGS_KEYS:
            os.environ[k] = str(v)
    importlib.reload(cfg_module)
    return {"updated": list(body.keys()), "at": ts}


# ── Coding folder config ──────────────────────────────────────────────────────


@router.get("/config")
async def get_config_status():
    """Check current LOCAL_DEV_CODE_BASE and which repos are found."""
    from src.core.baseConfig import get_settings
    settings = get_settings()
    base = settings.LOCAL_DEV_CODE_BASE
    repos_found = []
    repos_missing = []
    for name, path in settings.LOCAL_DEV_REPOS.items():
        if path.exists():
            repos_found.append(name)
        else:
            repos_missing.append(name)
    return {
        "is_set": bool(str(base) != str(Path.home() / "nexusdev") or base.exists()),
        "local_dev_code_base": str(base),
        "repos_found": repos_found,
        "repos_missing": repos_missing,
    }


@router.post("/config")
async def update_config(body: dict):
    """Update LOCAL_DEV_CODE_BASE."""
    val = body.get("local_dev_code_base", "").strip()
    if not val:
        raise HTTPException(status_code=400, detail="local_dev_code_base is required")
    expanded = str(Path(val).expanduser())
    path_exists = Path(expanded).exists()

    # Save to DB
    db = get_db()
    ts = now_iso()
    with db.transaction() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
            ("LOCAL_DEV_CODE_BASE", val, ts),
        )
    os.environ["LOCAL_DEV_CODE_BASE"] = val

    # Check repos
    base = Path(expanded)
    from src.core.baseConfig import get_settings, reset_settings
    reset_settings()
    settings = get_settings()
    repos_found = [n for n, p in settings.LOCAL_DEV_REPOS.items() if p.exists()]
    repos_missing = [n for n, p in settings.LOCAL_DEV_REPOS.items() if not p.exists()]

    return {
        "local_dev_code_base": val,
        "expanded": expanded,
        "path_exists": path_exists,
        "repos_found": repos_found,
        "repos_missing": repos_missing,
        "is_set": True,
    }


# ── Repos management ──────────────────────────────────────────────────────────


@router.get("/repos")
async def list_repos():
    """List all configured repos with their status."""
    from src.core.baseConfig import get_settings
    settings = get_settings()
    active = settings.ACTIVE_REPOS
    result = []
    for name, path in settings.LOCAL_DEV_REPOS.items():
        result.append({
            "name": name,
            "path": str(path),
            "exists": path.exists(),
            "active": name in active,
        })
    return result


@router.post("/repos")
async def manage_repos(body: dict):
    """Add, remove, or toggle repos. Actions: add, remove, toggle."""
    action = body.get("action")
    db = get_db()
    ts = now_iso()

    if action == "add":
        path = body.get("path", "").strip()
        if not path:
            raise HTTPException(status_code=400, detail="path is required")
        p = Path(path).expanduser()
        name = body.get("name") or p.name
        # Load current list
        row = db.fetchone("SELECT value FROM app_config WHERE key = 'REPO_LIST'")
        repos = json.loads(row[0]) if row and row[0] else []
        if any(r["name"] == name for r in repos):
            raise HTTPException(status_code=409, detail=f"Repo '{name}' already exists")
        repos.append({"name": name, "path": str(p)})
        with db.transaction() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                ("REPO_LIST", json.dumps(repos), ts),
            )
        return {"added": name, "path": str(p), "exists": p.exists()}

    elif action == "remove":
        name = body.get("name", "")
        row = db.fetchone("SELECT value FROM app_config WHERE key = 'REPO_LIST'")
        repos = json.loads(row[0]) if row and row[0] else []
        repos = [r for r in repos if r["name"] != name]
        with db.transaction() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                ("REPO_LIST", json.dumps(repos), ts),
            )
        return {"removed": name}

    elif action == "toggle":
        name = body.get("name", "")
        active = body.get("active", True)
        row = db.fetchone("SELECT value FROM app_config WHERE key = 'ACTIVE_REPOS'")
        active_list = json.loads(row[0]) if row and row[0] else []
        if active and name not in active_list:
            active_list.append(name)
        elif not active and name in active_list:
            active_list.remove(name)
        with db.transaction() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                ("ACTIVE_REPOS", json.dumps(active_list), ts),
            )
        return {"toggled": name, "active": active}

    raise HTTPException(status_code=400, detail=f"Unknown action: {action}")


# ── Models info ───────────────────────────────────────────────────────────────


@router.get("/models")
async def get_models():
    """Return current model names from MODEL_CONFIG (for Pro tab display)."""
    from src.core.baseConfig import get_settings
    settings = get_settings()
    return {
        alias: cfg.get("model_name", alias)
        for alias, cfg in settings.MODEL_CONFIG.items()
    }


# ── Global context ────────────────────────────────────────────────────────────


@router.get("/global-context")
async def get_global_context():
    """Return global-context.md content and path."""
    from src.tools.context_tools import get_global_context, global_context_path
    return {
        "content": get_global_context(),
        "path": global_context_path(),
    }


@router.post("/global-context/upload")
async def upload_global_context(file: UploadFile):
    """Upload a file as global-context.md."""
    from src.tools.context_tools import save_global_context, global_context_path
    content = (await file.read()).decode("utf-8")
    save_global_context(content)
    return {"saved": True, "chars": len(content), "path": global_context_path()}


@router.get("/global-context/download")
async def download_global_context():
    """Download global-context.md as a file."""
    from src.tools.context_tools import global_context_path
    path = Path(global_context_path())
    if not path.exists():
        raise HTTPException(status_code=404, detail="global-context.md not found")
    return FileResponse(path, filename="global-context.md", media_type="text/markdown")