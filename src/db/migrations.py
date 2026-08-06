"""
Idempotent database schema migrations.
Extracted from main.py's _init_db() function.
"""
import json
import os
import sqlite3
from pathlib import Path

from src.db.connection import get_db
from src.db.schema import SESSIONS_TABLE, APP_CONFIG_TABLE, SETTINGS_SCHEMA
from src.utils.time_helpers import now_iso


def run_migrations() -> None:
    """Run all idempotent schema migrations. Safe to call on every startup."""
    db = get_db()

    with db.transaction() as conn:
        # Create tables
        conn.execute(SESSIONS_TABLE)
        conn.execute(APP_CONFIG_TABLE)

        # Add localagent_path column if missing
        try:
            conn.execute("ALTER TABLE sessions ADD COLUMN localagent_path TEXT")
        except Exception:
            pass  # column already exists

        # Drop heavy blob columns if they exist (SQLite 3.35+)
        if sqlite3.sqlite_version_info >= (3, 35, 0):
            for col in ("log_events", "code_diffs"):
                try:
                    conn.execute(f"ALTER TABLE sessions DROP COLUMN {col}")
                except Exception:
                    pass

        # Seed settings from .env on first run (INSERT OR IGNORE — never overwrite)
        ts = now_iso()
        for s in SETTINGS_SCHEMA:
            key = s["key"]
            env_val = os.getenv(key, "")
            conn.execute(
                "INSERT OR IGNORE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                (key, env_val or s["default"], ts),
            )

        # Seed REPO_LIST
        existing = conn.execute(
            "SELECT value FROM app_config WHERE key = 'REPO_LIST'"
        ).fetchone()
        if not existing or not existing[0] or existing[0] == "[]":
            base = Path(os.getenv("LOCAL_DEV_CODE_BASE", str(Path.home() / "nexusdev"))).expanduser()
            repos: dict[str, str] = {
                n: str(base / n)
                for n in ["sourcing-event-service", "onesourcing-lib", "sourcing-event-ui",
                          "sourcing-supplier-ui", "sourcing-template-ui"]
            }
            # Merge any REPO_<name>=<path> entries from environment
            for key, val in os.environ.items():
                if key.startswith("REPO_") and val and not key.startswith("REPO_LIST"):
                    name = key[5:].lower().replace("_", "-")
                    repos[name] = val
            repo_list = [{"name": n, "path": p} for n, p in repos.items()]
            all_names = [r["name"] for r in repo_list]
            conn.execute(
                "INSERT OR REPLACE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                ("REPO_LIST", json.dumps(repo_list), ts),
            )
            conn.execute(
                "INSERT OR IGNORE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
                ("ACTIVE_REPOS", json.dumps(all_names), ts),
            )

        # Seed MCP_SERVERS
        mcp_json = os.getenv("MCP_SERVERS_JSON", "[]")
        conn.execute(
            "INSERT OR IGNORE INTO app_config (key, value, updated_at) VALUES (?, ?, ?)",
            ("MCP_SERVERS", mcp_json, ts),
        )