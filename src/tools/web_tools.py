"""
Web Search Tool — pre-prompt context gathering via DuckDuckGo.

Uses DuckDuckGo Instant Answer API (free, no API key required).
Controlled by ENABLE_WEB_SEARCH in config (default: false).

Migrated from: tools/web_tools.py
"""
from src.tools.baseTool import AbstractTool
from src.core.registry import register_tool
from src.core.exceptions import ToolError


@register_tool("web_search")
class WebSearchTool(AbstractTool):
    """Searches DuckDuckGo for context to inject into agent prompts."""

    name = "web_search"

    def execute(self, query: str = "", max_results: int = 3, **kwargs) -> str:
        """
        Search DuckDuckGo Instant Answer API.
        Returns a plain-text summary of results, or "" if disabled or failed.
        """
        if not query:
            return ""

        # Check if web search is enabled
        try:
            from config import ENABLE_WEB_SEARCH
            if not ENABLE_WEB_SEARCH:
                return ""
        except Exception:
            return ""

        try:
            import requests
            resp = requests.get(
                "https://api.duckduckgo.com/",
                params={"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"},
                timeout=8,
                headers={"User-Agent": "hybrid-agent-pipeline/1.0"},
            )
            data = resp.json()
            results = []
            if data.get("AbstractText"):
                results.append(f"**{data.get('Heading', query)}:** {data['AbstractText']}")
            for r in data.get("RelatedTopics", [])[:max_results]:
                if isinstance(r, dict) and r.get("Text"):
                    results.append(r["Text"])
            return "\n\n".join(results[:max_results]) if results else ""
        except Exception:
            return ""


# ── Backward-compatible function API ──────────────────────────────────────────
_tool = WebSearchTool()


def web_search(query: str, max_results: int = 3) -> str:
    """Backward-compatible function wrapper."""
    return _tool.execute(query=query, max_results=max_results)